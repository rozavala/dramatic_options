"""L2 position monitor (T1.5) — deterministic, no LLM (the fast reflex, SPEC §3).

Marks open convexity positions to their current option mid and applies the frozen exit
rules (PREREG_THEMATIC_CONVEXITY §6a): **profit-take** at a configured multiple of entry
premium, **time-stop** near expiry, and **expiry** close at intrinsic. The intelligence was
front-loaded at entry; this loop only watches and fires deterministic exits. It also
**reconciles** real (non-dry) Alpaca orders that were left 'pending'.

Pure-ish: all I/O is injected (a ``QuoteProvider`` for marks, a ``Clock`` for now, the DB
conn). No network here — the providers own that. Offline-testable with ``StaticQuoteProvider``
and ``FixedClock``.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from datetime import date, datetime

import sentinel_scoring
import state
import verticals
from broker import CLIENT_ORDER_ID_PREFIX, guard_found_order, make_client_order_id
from clock import Clock, et_date
from convexity_data import QuoteProvider
from council import scoring
from mark_bound import BoundedMarker, bid_clears_floor, min_close_bid_of, sellable_bid
from options_tradability import parse_osi

log = logging.getLogger("monitor")
# An order that ended at the venue. "not_found": a submit of unknown outcome, journalled under its client_order_id
# (#554 review), that the venue never received — it ended with nothing filled.
_ENDED = ("canceled", "cancelled", "expired", "rejected", "not_found")

CONTRACT_MULTIPLIER = 100.0


def _partial_closes(conn, pid: int) -> list[dict]:
    """The sold parts of earlier partial closes (#449), from the row's rationale; [] if none or unreadable."""
    import json

    row = conn.execute("SELECT rationale FROM convexity_positions WHERE id = ?", (pid,)).fetchone()
    try:
        rat = json.loads(row["rationale"]) if row and row["rationale"] else {}
    except (TypeError, ValueError):
        return []
    return list(rat.get("partial_closes") or []) if isinstance(rat, dict) else []


def _close_and_resolve(conn, pos, *, exit_price, realized_pnl, reason, as_of, conv_map,
                       intrinsic=None, exit_spot=None) -> None:
    """Book a position closed (in-DB) and resolve its council proposal at the actual exit. A row an earlier partial
    close reduced (#449) is closed as the whole bet: contracts and premium restored, the P&L of every sold part added,
    and the exit price blended over all contracts."""
    contracts = total_premium = None
    parts = _partial_closes(conn, int(pos["id"]))
    if parts:
        n_rest, q_sold = int(pos["contracts"]), sum(int(p["qty"]) for p in parts)
        contracts = n_rest + q_sold
        total_premium = float(pos["total_premium"]) + sum(float(p["premium"]) for p in parts)
        exit_price = (exit_price * n_rest + sum(int(p["qty"]) * float(p["price"]) for p in parts)) / contracts
        realized_pnl = realized_pnl + sum(float(p["realized"]) for p in parts)
    state.close_convexity_position(conn, int(pos["id"]), exit_price=exit_price, realized_pnl=realized_pnl,
                                   reason=reason, as_of=as_of, contracts=contracts, total_premium=total_premium)
    _maybe_resolve_proposal(conn, pos, reason=reason, as_of=as_of, conviction_to_prob=conv_map,
                            intrinsic=intrinsic, exit_spot=exit_spot)
    _maybe_resolve_sentinel(conn, pos, reason=reason, as_of=as_of, conviction_to_prob=conv_map,
                            intrinsic=intrinsic, exit_spot=exit_spot, realized_pnl=realized_pnl,
                            entry_premium=total_premium)


def _maybe_resolve_sentinel(
    conn, pos, *, reason: str, as_of: str, conviction_to_prob, intrinsic=None, exit_spot=None,
    realized_pnl=None, entry_premium=None,
) -> None:
    """Resolve a TRADED sentinel's forward outcome at close (T3): outcome + Brier + the realized
    **multiple** (the tail-aware magnitude binary Brier discards). No-op unless the position's
    proposal originated from a sentinel discovery. None outcome (unresolved) recorded, not faked."""
    pid = pos["proposal_id"]
    if not pid:
        return
    prop = state.council_proposal_by_id(conn, int(pid))
    if prop is None or prop["sentinel_id"] is None:
        return
    outcome, b, mult = sentinel_scoring.resolve_traded_sentinel(
        reason=reason, direction=pos["direction"], conviction=prop["conviction"],
        intrinsic=intrinsic, exit_spot=exit_spot, entry_spot=pos["entry_spot"],
        # the whole bet's premium when an earlier partial close reduced the row (#449 review)
        entry_premium=pos["total_premium"] if entry_premium is None else entry_premium, realized_pnl=realized_pnl,
        conviction_to_prob=conviction_to_prob,
    )
    state.resolve_sentinel(conn, int(prop["sentinel_id"]), resolved_at=as_of, outcome=outcome,
                           brier=b, realized_multiple=mult, terminal_event="traded")


def _maybe_resolve_proposal(
    conn, pos, *, reason: str, as_of: str, conviction_to_prob, intrinsic=None, exit_spot=None
) -> None:
    """Resolve a council proposal's forward outcome when its position closes (T2 substrate).

    No-op for hand-seeded positions (no ``proposal_id``). Outcome is favorable/unfavorable/None;
    None (genuinely unresolved — spot unavailable on a time-stop) is recorded, never fabricated.
    """
    pid = pos["proposal_id"]
    if not pid:
        return
    prop = state.council_proposal_by_id(conn, int(pid))
    if prop is None:
        return
    outcome, b = scoring.resolve(
        reason, direction=pos["direction"], conviction=prop["conviction"],
        intrinsic=intrinsic, exit_spot=exit_spot, entry_spot=pos["entry_spot"],
        conviction_to_prob=conviction_to_prob,
    )
    state.resolve_proposal(conn, int(pid), outcome=outcome, brier=b, resolved_at=as_of)


def fallback_kinds_text(kinds: dict[str, int]) -> str:
    """``exit_feed_fallback`` by reason kind for a log line or run note (#584): ``"earlier_session:1, read_failed:2"``,
    sorted; ``"-"`` when none."""
    return ", ".join(f"{k}:{n}" for k, n in sorted(kinds.items())) or "-"


@dataclass
class MonitorResult:
    marked: int = 0
    closed: int = 0
    closing: int = 0          # real SELL_TO_CLOSE submitted, awaiting fill (T2.5 two-sided)
    expired: int = 0
    profit_taken: int = 0
    time_stopped: int = 0
    deferred: int = 0         # mark-only (#451): a triggered exit left open for the next open-market tick
    deferred_sellable: int = 0   # of ``deferred``: those with a bid at/above min_close_bid (could have sold; #558)
    mark_only_cause: str = "market closed"   # why this pass is mark-only, for the deferral log (#558)
    orphaned: int = 0         # §3c (#444): a triggered exit with no sellable bid, left OPEN and tagged orphaned
    pt_unsellable_bid: int = 0   # #537: a profit-take triggered with its bid under min_close_bid, not acted on (open)
    read_errors: int = 0      # #565: a triggered real exit whose quote read raised or was non-numeric: open, paged
    exit_feed_fallback: int = 0   # #583: exit quotes read from the mark feed because the exit feed's was unusable
    exit_feed_fallback_mark_only: int = 0   # #584 N1: the same on a mark-only pass (stale by construction; not a finding)
    # #584: ``exit_feed_fallback`` by reason kind (convexity_data.FALLBACK_KINDS); a position counts once per kind
    exit_feed_fallback_kinds: dict[str, int] = field(default_factory=dict)
    unmarked: int = 0
    realized_pnl: float = 0.0
    notes: list[str] = field(default_factory=list)


def _exit_spot(underlying_price_of, symbol: str) -> float | None:
    """The underlying's price recorded beside a close (``exit_spot``), or None. Never raises (#440). Used only after a
    real sell has FILLED: the close must be booked, so a failing price lookup records an unknown spot instead."""
    if not underlying_price_of:
        return None
    try:
        return underlying_price_of(symbol)
    except Exception as e:  # noqa: BLE001 — informational field; the close itself is already decided
        log.warning("exit-spot lookup failed for %s (recorded as unknown): %s", symbol, e)
        return None


def intrinsic_value(kind: str, strike: float, underlying_price: float | None) -> float:
    """Per-share intrinsic value of an option at expiry. 0 if underlying unknown."""
    if underlying_price is None:
        return 0.0
    if kind == "C":
        return max(0.0, underlying_price - strike)
    return max(0.0, strike - underlying_price)


def _realized(exit_mid: float, entry_per_contract: float, contracts: int) -> float:
    """Realized P&L = (exit_mid·100 − entry_per_contract)·contracts."""
    return (exit_mid * CONTRACT_MULTIPLIER - entry_per_contract) * contracts


def monitor_positions(
    *,
    conn,
    clock: Clock,
    quote_provider: QuoteProvider,
    config: dict,
    underlying_price_of=None,
    broker=None,
    dry_run: bool = True,
    mark_only: bool = False,
    mark_only_cause: str = "market closed",
    exit_quote_provider: QuoteProvider | None = None,
) -> MonitorResult:
    """Mark + apply exits to every open position. Returns a MonitorResult.

    Exits are **two-sided** when ``broker`` is supplied and ``dry_run`` is False (T2.5): a
    profit-take or time-stop on a **marketable** name transmits a real SELL_TO_CLOSE (booked at
    the *actual* fill on reconcile — an honest exit price, not the mid); an **un-sellable** far-OTM
    (bid below ``min_close_bid``) stays OPEN, tagged ``orphaned`` (PREREG_REAL_MONEY_BROKER §3c, #444): nothing
    is sent and nothing is booked, every open-market tick re-evaluates it (a real sell once the bid allows), and
    expiry settles it through the expiry branch (which the #481 venue check covers); the journal never shows a
    position closed while the contract is still held at the broker. Expiry books intrinsic. In DRY_RUN / sim (no
    broker) every exit books in-DB at mark, as before.
    ``underlying_price_of(symbol)`` is used at expiry (intrinsic) + to resolve time-stops.

    ``mark_only`` (#451; the orchestrator sets it on a closed-market tick outside DRY_RUN): mark every position and
    settle expiries at intrinsic, but transmit nothing and book no triggered profit-take or time-stop. Nothing was
    sold, so booking one would close the journal row while the contract stays at the broker. Each is logged as
    deferred and stays open; the next open-market tick re-evaluates it through the normal path (a real sell if it
    still triggers and is sellable; left open as ``orphaned`` if its bid is below ``min_close_bid``).
    ``mark_only_cause`` is what each deferral logs as the reason: "market closed", or (#558) "market-state read
    FAILED" when the orchestrator could not read the market state.

    A profit-take needs a sellable bid (#537, ``mark_bound.sellable_bid``: bid ≥ ``min_close_bid``; a vertical's long
    leg): one that triggers on an unsellable quote is not acted on that tick (counted ``pt_unsellable_bid``; no sell,
    no orphan tag) and is re-evaluated next tick. It applies in every mode (real submit, DRY_RUN, mark-only) and in
    every null book. A triggered TIME-STOP with no sellable bid is still orphaned (§3c, #444).
    So a deferred profit-take has already passed ``sellable_bid`` and counts in ``deferred_sellable`` (#558); a
    deferred time-stop counts there when its bid clears the same floor (``mark_bound.bid_clears_floor``).
    A real exit whose quote read raises or is not a number (#565) is left open and counted ``read_errors``; the pass
    goes on to the next position.

    #583: ``quote_provider`` marks (the mark, its no-arbitrage bound, and so the profit-take/time-stop triggers);
    ``exit_quote_provider`` (default: ``quote_provider``) is what every exit DECISION and sell price reads: the
    deferred time-stop's ``_sellable``, the single leg's bid test and SELL_TO_CLOSE limit, and the vertical's long-leg
    bid test and close credit. The L2 passes the ``data_feed.option_exit`` feed (OPRA) there, falling back per position
    to the mark feed (``convexity_data.FallbackQuoteProvider``). A PROFIT-TAKE needs BOTH bids to clear
    ``min_close_bid``: the mark feed's (#537's junk-quote test on the quote that triggered it, kept) and the exit
    feed's (the price it sells at). Each fallback, and a vertical close priced off the mark for want of a usable
    credit, is counted in ``exit_feed_fallback``. Every triggered real exit records its evaluation (the exit feed
    used, both feeds' bid/ask/timestamp) in ``rationale.exit_quote`` and the log.
    """
    exit_qp = quote_provider if exit_quote_provider is None else exit_quote_provider
    if hasattr(exit_qp, "mark_only_pass"):
        exit_qp.mark_only_pass = bool(mark_only)   # #584 N1: closed-market quotes are stale by construction
    fallbacks_before = int(getattr(exit_qp, "fallbacks", 0) or 0)
    fallbacks_mo_before = int(getattr(exit_qp, "fallbacks_mark_only", 0) or 0)
    kinds_before = dict(getattr(exit_qp, "fallback_kinds", None) or {})
    exits = config.get("convexity_exits", {})
    profit_mult = float(exits.get("profit_take_multiple", 4.0))
    time_stop_dte = int(exits.get("time_stop_dte", 21))
    min_close_bid = min_close_bid_of(config)
    conv_map = config.get("council", {}).get("conviction_to_prob")
    now = clock.now()
    today = et_date(now)  # the ET trading date, not the UTC date (#480)
    as_of_iso = now.isoformat()
    res = MonitorResult(mark_only_cause=mark_only_cause)
    real_submit = broker is not None and not dry_run and not mark_only
    marker = BoundedMarker(quote_provider, underlying_price_of, book="real")   # #533: no mark above its bound

    # 0. Reconcile in-flight SELL_TO_CLOSE orders first (fill → closed at the real fill, terminal →
    #    reopen, expiry-while-closing → cancel + intrinsic). Closing positions are NOT re-evaluated
    #    for exit below (they're not in open_convexity_positions).
    if real_submit:
        _reconcile_closing(conn, broker=broker, today=today, as_of_iso=as_of_iso,
                           underlying_price_of=underlying_price_of, conv_map=conv_map, res=res)

    for pos in state.open_convexity_positions(conn):
        pid = int(pos["id"])
        contracts = int(pos["contracts"])
        entry_pc = float(pos["entry_premium_per_contract"])
        expiry = _parse_date(pos["expiry"])
        dte = (expiry - today).days if expiry else None

        # 1. Expiry → close at intrinsic (a vertical: long intrinsic − short intrinsic).
        if expiry is not None and today >= expiry:
            try:
                up = underlying_price_of(pos["symbol"]) if underlying_price_of else None
            except Exception as e:  # noqa: BLE001 — #440: per-POSITION; never book an invented intrinsic
                log.warning("expiry price lookup failed #%d %s — left open, retried next cycle: %s",
                            pid, pos["symbol"], e)
                _page_once(conn, pos, today, "EXPIRY PRICE LOOKUP FAILED",
                           f"#{pid} {pos['contract_symbol']} expired but its underlying price lookup raised ({e}). "
                           "Left open in the journal and retried every cycle; the venue has expired or exercised it.")
                res.unmarked += 1
                continue
            intrinsic = _intrinsic_of(pos, up)
            pnl = _realized(intrinsic, entry_pc, contracts)
            _close_and_resolve(conn, pos, exit_price=intrinsic, realized_pnl=pnl, reason="expiry",
                               as_of=as_of_iso, conv_map=conv_map, intrinsic=intrinsic, exit_spot=up)
            res.expired += 1
            res.closed += 1
            res.realized_pnl += pnl
            log.info("EXPIRED #%d %s @ intrinsic %.2f → P&L $%.0f", pid, pos["contract_symbol"], intrinsic, pnl)
            continue

        if callable(getattr(exit_qp, "group", None)):   # one exit-feed decision per position, both legs (#583, L3)
            exit_qp.group([pos["contract_symbol"]]
                          + ([pos["short_contract_symbol"]] if verticals.is_vertical(pos) else []))

        # 2. Mark to current mid (a vertical: long mid − short mid), rejected above its no-arbitrage bound (#533).
        try:
            mid = marker.mark(pos)
        except Exception as e:  # noqa: BLE001 — per-POSITION fail-soft (the 2026-07-06 CDE2
            # lesson, applied to the REAL book too): one unquotable row must not abort the
            # monitor pass over every other real position.
            log.warning("mark failed for #%d %s: %s", pid, pos["contract_symbol"], e)
            res.unmarked += 1
            continue
        if mid is None:
            res.unmarked += 1
            log.warning("no usable quote to mark #%d %s — left unmarked", pid, pos["contract_symbol"])
            continue
        state.mark_convexity_position(conn, pid, mark=mid, as_of=as_of_iso)
        res.marked += 1

        # 3. Profit-take: mark ≥ profit_mult × entry (per-contract basis), on a sellable bid (#537: bid ≥ min_close_bid;
        #    a vertical's long leg). An unsellable trigger is not acted on this tick — no sell, no orphan, and no
        #    time-stop at its mark — and the next tick re-evaluates it.
        #    #583: the mark feed's bid (the triggering quote, #537) AND the exit feed's bid must both clear the floor.
        if entry_pc > 0 and mid * CONTRACT_MULTIPLIER >= profit_mult * entry_pc:
            reason = f"profit_take_{profit_mult:g}x"
            try:
                if not (sellable_bid(pos, quote_provider, book="real", mid=mid, min_close_bid=min_close_bid)
                        and (exit_qp is quote_provider
                             or sellable_bid(pos, exit_qp, book=f"real (exit feed {_feed_name(exit_qp)})", mid=mid,
                                             min_close_bid=min_close_bid))):
                    res.pt_unsellable_bid += 1
                    continue
                if mark_only:   # it passed both sellable_bid tests just above, so it could have sold (#558)
                    _defer(res, pos, reason, sellable=True)
                    continue
                _exit_position(conn, pos, mid=mid, entry_pc=entry_pc, contracts=contracts,
                               reason=reason, real_submit=real_submit,
                               broker=broker, quote_provider=exit_qp, min_close_bid=min_close_bid,
                               today=today, as_of_iso=as_of_iso, underlying_price_of=underlying_price_of,
                               conv_map=conv_map, res=res, counter="profit_taken", clock=clock)
                continue
            finally:
                _record_exit_quotes(conn, pos, exit_qp, trigger=reason, as_of=as_of_iso)

        # 4. Time-stop: close when ≤ time_stop_dte days to expiry (avoid the theta/gamma endgame).
        if dte is not None and dte <= time_stop_dte:
            reason = f"time_stop_{time_stop_dte}dte"
            try:
                if mark_only:
                    _defer(res, pos, reason, sellable=_sellable(pos, exit_qp, min_close_bid))
                    continue
                _exit_position(conn, pos, mid=mid, entry_pc=entry_pc, contracts=contracts,
                               reason=reason, real_submit=real_submit,
                               broker=broker, quote_provider=exit_qp, min_close_bid=min_close_bid,
                               today=today, as_of_iso=as_of_iso, underlying_price_of=underlying_price_of,
                               conv_map=conv_map, res=res, counter="time_stopped", clock=clock)
            finally:
                _record_exit_quotes(conn, pos, exit_qp, trigger=reason, as_of=as_of_iso)

    res.exit_feed_fallback += int(getattr(exit_qp, "fallbacks", 0) or 0) - fallbacks_before
    res.exit_feed_fallback_mark_only = int(getattr(exit_qp, "fallbacks_mark_only", 0) or 0) - fallbacks_mo_before
    for kind, n in dict(getattr(exit_qp, "fallback_kinds", None) or {}).items():
        if n - kinds_before.get(kind, 0) > 0:
            res.exit_feed_fallback_kinds[kind] = res.exit_feed_fallback_kinds.get(kind, 0) + n - kinds_before.get(kind, 0)
    return res


def _feed_name(qp) -> str:
    """The exit feed's name for a log line (the provider's primary), or "mark feed" for a plain provider."""
    return str(getattr(qp, "primary_name", "mark feed"))


def _feed_tag(qp, contract: str) -> str:
    """" [feed opra]" — the feed that priced this exit (#583), or "" for a plain provider."""
    feed_of = getattr(qp, "feed_of", None)
    feed = feed_of(contract) if callable(feed_of) else None
    return f" [feed {feed}]" if feed else ""


def _record_exit_quotes(conn, pos, exit_qp, *, trigger: str, as_of: str) -> None:
    """#583: record a triggered real exit's evaluation in ``rationale.exit_quote`` and the log: the feed used and both
    feeds' bid/ask/timestamp per leg, so the record can size the gap between the feeds (and a wide OPRA quote) from
    01-04. Only for an exit-feed provider (``snapshot``); never raises, never changes the exit."""
    snap = getattr(exit_qp, "snapshot", None)
    if not callable(snap):
        return
    try:
        legs = [pos["contract_symbol"]] + ([pos["short_contract_symbol"]] if verticals.is_vertical(pos) else [])
        note = {"at": as_of, "trigger": trigger, **snap(legs)}
        state.note_exit_quote(conn, int(pos["id"]), note)
        log.info("EXIT QUOTES #%s %s (%s): feed %s · %s", pos["id"], pos["contract_symbol"], trigger,
                 note.get("feed"), json.dumps(note.get("legs"), default=str, sort_keys=True))
    except Exception as e:  # noqa: BLE001 — a record of the evaluation, never a reason to change or stop an exit
        log.warning("exit quote record failed #%s %s: %s", pos["id"], pos["contract_symbol"], str(e)[:300])


def _defer(res, pos, reason: str, *, sellable: bool = True) -> None:
    """Mark-only (#451): a triggered exit on a closed-market tick is left open, never booked without a sale.
    ``sellable`` (#558): whether its bid would have let it sell, counted in ``res.deferred_sellable``."""
    res.deferred += 1
    if sellable:
        res.deferred_sellable += 1
    log.info("EXIT DEFERRED #%d %s (%s): %s (mark-only)%s — left open; the next open-market tick re-evaluates it",
             int(pos["id"]), pos["contract_symbol"], reason, res.mark_only_cause,
             "" if sellable else " [no sellable bid]")


def _sellable(pos, quote_provider, min_close_bid: float) -> bool:
    """Whether a held TIME-STOP could have sold (#558 review N2), for the ``deferred_sellable`` page count only: the
    (long-leg) bid clears ``min_close_bid`` by ``mark_bound.bid_clears_floor``, the one test #537's ``sellable_bid``
    applies and the first the open-market exit applies (``_exit_position`` / ``_exit_vertical``). Read from the quote
    the mark just pulled (the Alpaca provider caches the chain per underlying). An error counts as sellable, so the
    page errs toward being sent; that reading never reaches an exit decision. Never raises."""
    try:
        return bid_clears_floor(quote_provider.option_bid(pos["contract_symbol"]), min_close_bid)
    except Exception:  # noqa: BLE001 — unknown (a read error or a non-numeric bid) ⇒ sellable: page, not silence
        return True


class _ExitReadError(Exception):
    """#565: an exit-path quote read raised, or returned a value that is not a number. Raised only before anything is
    sent or written, and caught in ``_exit_position``, which leaves that row open."""


def _read_quote(read, contract: str):
    """``read(contract)`` (an ``option_bid`` / ``option_mid``), with any error raised as ``_ExitReadError`` (#565)."""
    try:
        return read(contract)
    except Exception as e:  # noqa: BLE001 — never sell or book on a quote we could not read
        raise _ExitReadError(f"{contract} quote read raised: {e!r}") from e


def _clears(bid, min_close_bid: float, contract: str) -> bool:
    """``bid_clears_floor``, with a non-numeric bid raised as ``_ExitReadError`` (#565)."""
    try:
        return bid_clears_floor(bid, min_close_bid)
    except Exception as e:  # noqa: BLE001 — a bid that is not a number is an unreadable bid, not an unsellable one
        raise _ExitReadError(f"{contract} bid {bid!r} is not a number: {e!r}") from e


def _exit_position(
    conn, pos, *, mid, entry_pc, contracts, reason, real_submit, broker, quote_provider,
    min_close_bid, today, as_of_iso, underlying_price_of, conv_map, res, counter, clock=None,
) -> None:
    """Exit a triggered position. Two-sided real submit when marketable; with no sellable bid, the row stays open
    as ``orphaned`` (§3c, #444); in DRY_RUN / sim (``real_submit`` False), book in-DB at mark.

    ``counter`` is the trigger counter to bump ('profit_taken'/'time_stopped'). Realized P&L only
    accrues when the position is actually *booked closed* (an immediate fill, an in-DB book, or —
    later — a reconciled sell); a resting SELL_TO_CLOSE bumps ``res.closing`` and waits.

    #565: a real-submit quote read that raises, or a bid that is not a number, leaves the row OPEN — nothing sent,
    nothing booked, no orphan tag — counted in ``res.read_errors``, logged, and paged once per position per ET day
    ("EXIT READ FAILED"; the only write is that page's ``paged`` stamp); the pass goes on to the next position and the
    next tick re-evaluates this one. Broker and journalling errors are not caught here: they still propagate.
    """
    pid = int(pos["id"])
    contract = pos["contract_symbol"]
    setattr(res, counter, getattr(res, counter) + 1)
    try:
        _exit_real_or_sim(conn, pos, mid=mid, entry_pc=entry_pc, contracts=contracts, reason=reason,
                          real_submit=real_submit, broker=broker, quote_provider=quote_provider,
                          min_close_bid=min_close_bid, today=today, as_of_iso=as_of_iso,
                          underlying_price_of=underlying_price_of, conv_map=conv_map, res=res, counter=counter,
                          clock=clock)
    except _ExitReadError as e:
        setattr(res, counter, getattr(res, counter) - 1)    # nothing exited
        res.read_errors += 1
        log.warning("EXIT READ FAILED #%d %s (%s): %s — left open, nothing sent or booked; re-evaluated next tick",
                    pid, contract, reason, e)
        # main's crash paged via the unit's OnFailure every tick; a row left open on a persistently unreadable quote
        # must not sit silently to expiry (#569 review F1). Once per position per ET day, stamped on delivery.
        _page_once(conn, pos, today, "EXIT READ FAILED",
                   f"#{pid} {contract} {reason}: {e}. Left open, nothing sent; re-evaluated each tick.")


def _exit_real_or_sim(
    conn, pos, *, mid, entry_pc, contracts, reason, real_submit, broker, quote_provider,
    min_close_bid, today, as_of_iso, underlying_price_of, conv_map, res, counter, clock=None,
) -> None:
    """The body of ``_exit_position`` (#565 split it out so a read error can leave the row open). Raises
    ``_ExitReadError`` only before anything is sent or written."""
    pid = int(pos["id"])
    contract = pos["contract_symbol"]

    if real_submit and verticals.is_vertical(pos):
        if _exit_vertical(conn, pos, mid=mid, entry_pc=entry_pc, contracts=contracts, reason=reason, broker=broker,
                          quote_provider=quote_provider, min_close_bid=min_close_bid, today=today,
                          as_of_iso=as_of_iso, underlying_price_of=underlying_price_of, conv_map=conv_map, res=res,
                          clock=clock):
            return
        # both legs near worthless: orphaned, as a single leg would be
        _orphan(conn, pos, trigger=reason, why=f"no sellable spread (long bid under min_close_bid {min_close_bid:g} "
                                               "or no positive credit)",
                mid=mid, today=today, as_of_iso=as_of_iso, res=res, counter=counter)
        return
    elif real_submit:
        bid = _read_quote(quote_provider.option_bid, contract)
        if _clears(bid, min_close_bid, contract):   # the one sellability test (#563: NaN never clears)
            coid = make_client_order_id("close", contract, str(today), attempt=state.close_attempts(pos))
            fill = broker.submit_paper(contract_symbol=contract, qty=contracts, side="sell",
                                       limit_price=round(float(bid), 2), client_order_id=coid)
            fill = guard_found_order(conn, fill, what=f"#{pid} close {contract}")   # #554 review
            if not fill.filled:
                log.warning("SELL_TO_CLOSE submit failed #%d %s — left open to retry: %s", pid, contract, fill.note)
                # #473: a refused close (our pre-check or the venue) is retried every L2 with the same result, so it
                # pages once per position per ET day, as the vertical close does (#412). It moves no order.
                _page_once(conn, pos, today, "CLOSE REFUSED",
                           f"#{pid} {contract} {reason} ×{contracts} @ {float(bid):.2f}: {fill.note}. Left open; "
                           "retried each cycle.")
                return  # stays 'open' → re-evaluated next cycle
            if getattr(fill, "pending", False):
                state.begin_close_convexity_position(conn, pid, close_order_id=(fill.order_id or coid),
                                                     reason=reason, as_of=as_of_iso)
                if getattr(fill, "unknown", False):
                    _note_unknown(conn, pos, fill, coid, clock, as_of_iso, today)
                res.closing += 1
                log.info("SELL_TO_CLOSE submitted #%d %s @ %.2f%s (resting) → closing", pid, contract, float(bid),
                         _feed_tag(quote_provider, contract))
                return
            up = _exit_spot(underlying_price_of, pos["symbol"])
            pnl = _realized(fill.price, entry_pc, contracts)
            _close_and_resolve(conn, pos, exit_price=fill.price, realized_pnl=pnl, reason=reason,
                               as_of=as_of_iso, conv_map=conv_map, exit_spot=up)
            res.closed += 1
            res.realized_pnl += pnl
            log.info("SELL_TO_CLOSE FILLED #%d %s @ %.2f (bid %.2f%s) → P&L $%.0f", pid, contract, fill.price,
                     float(bid), _feed_tag(quote_provider, contract), pnl)
            return
        # Non-marketable (worthless/illiquid): nothing can be sold, so nothing is booked (§3c, #444). Before it, this
        # booked an in-DB close at the mark while the contract stayed at the broker.
        _orphan(conn, pos, trigger=reason, why=f"bid {'none' if bid is None else f'{float(bid):.2f}'}"
                                               f"{_feed_tag(quote_provider, contract)} below "
                                               f"min_close_bid {min_close_bid:g}",
                mid=mid, today=today, as_of_iso=as_of_iso, res=res, counter=counter)
        return

    # DRY_RUN / sim only from here (#444): nothing is ever sent on this path and no contract is held at a broker, so
    # the in-DB close at the mark IS the simulated exit. A failing price lookup leaves the row open for the next cycle
    # rather than booking a close whose forward outcome could never be scored (#440 review).
    try:
        up = underlying_price_of(pos["symbol"]) if underlying_price_of else None
    except Exception as e:  # noqa: BLE001 — per-POSITION
        log.warning("exit price lookup failed #%d %s — in-DB %s left open, retried next cycle: %s",
                    pid, contract, reason, e)
        setattr(res, counter, getattr(res, counter) - 1)
        return
    pnl = _realized(mid, entry_pc, contracts)
    _close_and_resolve(conn, pos, exit_price=mid, realized_pnl=pnl, reason=reason, as_of=as_of_iso,
                       conv_map=conv_map, exit_spot=up)
    res.closed += 1
    res.realized_pnl += pnl
    log.info("EXIT(in-DB) #%d %s @ %.2f (%s) → P&L $%.0f", pid, contract, mid, reason, pnl)


ORPHAN_PAGE = "REAL POSITION ORPHANED (UNSELLABLE)"


def _orphan(conn, pos, *, trigger, why, mid, today, as_of_iso, res, counter) -> None:
    """PREREG_REAL_MONEY_BROKER §3c (#444): a triggered real exit with no sellable bid stays OPEN, tagged ``orphaned``
    in its rationale (the trigger, the reason, the first-orphaned ET date). Nothing is sent and nothing is booked: the
    row is re-evaluated every open-market tick through the normal path (a real sell the moment the bid allows) and
    otherwise settles at expiry through the expiry branch. Logged every tick; paged once per position, the first
    time (retried next tick until delivered), since the re-tries can last until expiry."""
    pid = int(pos["id"])
    setattr(res, counter, getattr(res, counter) - 1)    # nothing exited
    res.orphaned += 1
    tag, paged = state.tag_orphaned_position(conn, pid, trigger=trigger, reason=why, today=str(today),
                                             as_of=as_of_iso)
    log.info("EXIT UNSELLABLE #%d %s (%s): %s — left OPEN, orphaned since %s (mark %.2f); re-tried each open-market "
             "tick, settles at expiry", pid, pos["contract_symbol"], trigger, why, tag["since"], float(mid))
    if ORPHAN_PAGE not in paged:
        _page_once(conn, pos, today, ORPHAN_PAGE,
                   f"#{pid} {pos['symbol']} {int(pos['contracts'])}x {pos['contract_symbol']}: {trigger} triggered but "
                   f"{why}. Nothing sent; the journal keeps it OPEN (orphaned) and re-tries each open-market tick; it "
                   f"settles at expiry {pos['expiry']} through the venue-checked expiry path.")


def _exit_vertical(
    conn, pos, *, mid, entry_pc, contracts, reason, broker, quote_provider, min_close_bid, today, as_of_iso,
    underlying_price_of, conv_map, res, clock=None,
) -> bool:
    """Real-submit exit of a debit call vertical (PREREG §5 amendment 2026-11-03b, close-price note 2026-11-03c).

    ONE atomic multi-leg close at the NATURAL credit (long bid − short ask), the two-leg equivalent of a single leg
    selling at the bid, so a time-stopped spread actually closes before expiry (a resting mid order can sit to
    expiry, where an in-the-money long is exercised or the short assigned). Returns True when handled (closed,
    closing, or left open for retry); False when both legs are near worthless (long bid under ``min_close_bid`` or
    no positive credit) or the credit is not finite (a NaN/inf leg quote, #563), and the caller books it at mark like
    an unsellable single leg. A broker without a
    multi-leg path, or a refused order, leaves the position OPEN and pages once per position per day."""
    pid, contract, short = int(pos["id"]), pos["contract_symbol"], pos["short_contract_symbol"]
    long_bid = _read_quote(quote_provider.option_bid, contract)   # #565: a read error leaves it open (the caller)
    if not _clears(long_bid, min_close_bid, contract):   # #563: a NaN long bid must never price a close at NaN
        return False
    s_mid, s_bid = _read_quote(quote_provider.option_mid, short), _read_quote(quote_provider.option_bid, short)
    try:
        s_ask = (2.0 * float(s_mid) - float(s_bid)) if (s_mid is not None and s_bid is not None) else None
    except Exception as e:  # noqa: BLE001 — #565: a short-leg quote that is not a number
        raise _ExitReadError(f"{short} short-leg mid {s_mid!r} / bid {s_bid!r} is not a number: {e!r}") from e
    credit = round(float(long_bid) - s_ask, 2) if s_ask is not None else None
    if credit is None or credit <= 0:
        legs_credit = credit
        credit = round(float(mid), 2) if mid and mid > 0 else None
        if credit is not None:   # #583: priced off the mark, not the legs' quotes: counted and warned as a fallback
            res.exit_feed_fallback += 1
            res.exit_feed_fallback_kinds["vertical_mark_credit"] = (
                res.exit_feed_fallback_kinds.get("vertical_mark_credit", 0) + 1)
            log.warning("vertical close #%d +%s/-%s: no usable credit from the%s leg quotes (long bid %s, short ask %s, "
                        "credit %s) — priced off the mark %.2f (exit_feed_fallback)", pid, contract, short,
                        _feed_tag(quote_provider, contract), long_bid, s_ask, legs_credit, credit)
    if credit is not None and not math.isfinite(credit):   # #563 review F1: a NaN/inf leg quote never prices a close
        log.warning("vertical close #%d +%s/-%s: credit %s is not finite (long bid %s, short ask %s) — not submitted",
                    pid, contract, short, credit, long_bid, s_ask)
        return False
    if credit is None or credit <= 0:
        return False
    if not callable(getattr(broker, "submit_spread", None)):
        _page_once(conn, pos, today, "VERTICAL CLOSE NOT PLACEABLE",
                   f"#{pid} {pos['symbol']} +{contract}/-{short}: this broker has no multi-leg path; left open.")
        return True
    coid = make_client_order_id("close", contract, str(today), attempt=state.close_attempts(pos))
    fill = broker.submit_spread(long_symbol=contract, short_symbol=short, qty=contracts, action="close",
                                limit_price=credit, client_order_id=coid)
    fill = guard_found_order(conn, fill, what=f"#{pid} close +{contract}/-{short}")   # #554 review
    if not fill.filled:
        log.warning("vertical close refused #%d +%s/-%s — left open to retry: %s", pid, contract, short, fill.note)
        _page_once(conn, pos, today, "VERTICAL CLOSE REFUSED",
                   f"#{pid} {pos['symbol']} +{contract}/-{short} @ {credit:.2f}: {fill.note}. Left open; retried "
                   "each cycle.")
        return True
    if getattr(fill, "pending", False):
        state.begin_close_convexity_position(conn, pid, close_order_id=(fill.order_id or coid), reason=reason,
                                             as_of=as_of_iso)
        if getattr(fill, "unknown", False):
            _note_unknown(conn, pos, fill, coid, clock, as_of_iso, today)
        res.closing += 1
        log.info("VERTICAL CLOSE submitted #%d +%s/-%s @ %.2f credit%s (resting) → closing", pid, contract, short,
                 credit, _feed_tag(quote_provider, contract))
        return True
    up = _exit_spot(underlying_price_of, pos["symbol"])
    pnl = _realized(fill.price, entry_pc, contracts)
    _close_and_resolve(conn, pos, exit_price=fill.price, realized_pnl=pnl, reason=reason, as_of=as_of_iso,
                       conv_map=conv_map, exit_spot=up)
    res.closed += 1
    res.realized_pnl += pnl
    log.info("VERTICAL CLOSE FILLED #%d +%s/-%s @ %.2f → P&L $%.0f", pid, contract, short, fill.price, pnl)
    return True


def _page_once(conn, pos, today, title: str, message: str) -> None:
    """Page at most once per position per ET day for ``title`` (the L2 runs every 30 minutes). The stamp lives in
    the position's rationale (``paged.<title>`` = the date) and is written only after a DELIVERED send (#479):
    ``notify.send`` returns False on a failed push and never raises, so stamping first lost a page to a one-tick
    Pushover failure for the rest of the day; now the next tick retries it. Never raises."""
    import json

    try:
        row = conn.execute("SELECT rationale FROM convexity_positions WHERE id = ?", (int(pos["id"]),)).fetchone()
        rat = json.loads(row["rationale"]) if row and row["rationale"] else {}
        rat = rat if isinstance(rat, dict) else {}
        paged = rat.setdefault("paged", {})
        if paged.get(title) == str(today):
            return
        import notify

        if not notify.send(title, message, priority=1):
            log.warning("page %r for #%s not delivered — retried next tick", title, pos["id"])
            return
        paged[title] = str(today)
        with conn:
            conn.execute("UPDATE convexity_positions SET rationale = ? WHERE id = ?",
                         (json.dumps(rat, default=str), int(pos["id"])))
    except Exception:  # noqa: BLE001 — paging never breaks the monitor
        log.warning("page %r failed to send", title)


def _page_unknown_ref(conn, pos, ref, today) -> None:
    """#554 review: a row journalled under a client_order_id (a submit of unknown outcome) whose order still can't be
    read: re-paged once per ET day while it stays unknown."""
    import carry

    if str(ref).startswith(CLIENT_ORDER_ID_PREFIX):
        of = carry.attempt_of(pos)   # a carry attempt pages on its intent: one page a day per carry, not per attempt
        _page_once(conn, {"id": of, "contract_symbol": pos["contract_symbol"]} if of else pos, today,
                   "ORDER OUTCOME UNKNOWN",
                   f"#{pos['id']} {pos['contract_symbol']}: order {ref} (a submit of unknown outcome) still can't be "
                   "read at the venue. Left as journalled (counted at risk, nothing placed again); retried every "
                   "tick.")


def _note_unknown(conn, pos, fill, coid, clock, as_of_iso, today) -> None:
    """A close journalled 'closing' under a submit of unknown outcome: date it at the wall-clock time the submit
    returned (the grace runs from the send, not the cycle start), and page it once per position per ET day."""
    sent = clock.now().isoformat() if clock is not None else as_of_iso
    state.note_unknown_submit(conn, int(pos["id"]), ref=fill.order_id or coid, at=sent)
    _page_once(conn, pos, today, "ORDER OUTCOME UNKNOWN", f"#{pos['id']} {pos['contract_symbol']}: {fill.note}")


def _resolved_ref(conn, pos, oid, info, column: str, today) -> str | None:
    """#554 round 3: a row journalled under a client order id, now shown by the venue, is re-keyed to the venue order
    id (so a partial close records the venue id, and the journal can recognise it). If another journal entry —
    another row, or this row's own partial closes — already references that venue order, it is a settled order
    re-found by its id: None, and the caller refuses to book from it (paged)."""
    vid = (info or {}).get("order_id")
    if not str(oid).startswith(CLIENT_ORDER_ID_PREFIX) or not vid:
        return oid
    if state.order_id_referenced(conn, vid):
        _page_once(conn, pos, today, "ORDER ALREADY IN THE JOURNAL",
                   f"#{pos['id']} {pos['contract_symbol']}: {oid} resolves to venue order {vid}, which this journal "
                   "already holds. Not booked again; reconcile by hand.")
        return None
    with conn:
        conn.execute(f"UPDATE convexity_positions SET {column} = ? WHERE id = ?", (vid, int(pos["id"])))
    return vid


def _not_found_ends(conn, pos, broker, now, today) -> bool:
    """#554 review: may a ``not_found`` read end this row? Not when it was placed on the other venue (the current
    one can't see it: page once per day, leave it), nor before ``carry.NOT_FOUND_GRACE`` since its submit."""
    import carry

    if carry.other_venue(conn, pos, broker):
        _page_once(conn, pos, today, "ORDER ON ANOTHER VENUE",
                   f"#{pos['id']} {pos['contract_symbol']}: placed on the other venue than the current config reaches; "
                   "its order can't be read here. Left as journalled — reconcile by hand.")
        return False
    return carry.not_found_is_final(pos, now)


def _reconcile_closing(
    conn, *, broker, today, as_of_iso, underlying_price_of, conv_map, res,
) -> None:
    """Reconcile in-flight SELL_TO_CLOSE orders. Closes are left resting until they fill (NOT
    cancel_unfilled'd — that would re-use the single-use per-day id); a terminal order reopens the
    position to retry next cycle; expiry-while-closing cancels the sell, reads the order (``carry.cancel_and_settle``,
    #445), and books its fill, intrinsic, or a blend of the two for a partial fill."""
    import carry

    for pos in state.closing_positions(conn):
        pid = int(pos["id"])
        contracts = int(pos["contracts"])
        entry_pc = float(pos["entry_premium_per_contract"])
        oid = pos["close_order_id"]
        reason = pos["exit_reason"] or "close"
        expiry = _parse_date(pos["expiry"])

        if expiry is not None and today >= expiry:  # expiry while closing → cancel, READ the order, then book
            sold, sold_price = 0, 0.0
            if oid:
                # #445: cancel_and_settle, as reconcile_pending does. A sell that filled before or during the cancel
                # books its fill (a partial one blends with intrinsic); an unknown outcome waits for the next cycle.
                settled = carry.cancel_and_settle(broker, oid, pos=pos, now=datetime.fromisoformat(as_of_iso),
                                                  conn=conn)
                if settled is None:
                    log.warning("expiry while closing #%d %s: cancel outcome not known yet — retried next cycle",
                                pid, pos["contract_symbol"])
                    _page_once(conn, pos, today, "EXPIRY CANCEL OUTCOME UNKNOWN",
                               f"#{pid} {pos['contract_symbol']} expired while closing; its sell {oid} was cancelled but "
                               "the order can't be read back yet. Left 'closing' and retried every cycle.")
                    res.unmarked += 1
                    continue
                if str(settled.get("state", "")).lower() == "filled":
                    sold = min(carry.filled_qty(settled) or contracts, contracts)
                    # no reported price: the reconciled-fill branch's fallback (the entry price), never 0
                    sold_price = abs(float(settled.get("filled_avg_price") or (entry_pc / CONTRACT_MULTIPLIER)))
            if sold == contracts:
                up = _exit_spot(underlying_price_of, pos["symbol"])
                pnl = _realized(sold_price, entry_pc, contracts)
                _close_and_resolve(conn, pos, exit_price=sold_price, realized_pnl=pnl, reason=reason,
                                   as_of=as_of_iso, conv_map=conv_map, exit_spot=up)
                res.closed += 1
                res.realized_pnl += pnl
                log.info("CLOSE FILLED at expiry #%d %s @ %.2f → P&L $%.0f", pid, pos["contract_symbol"], sold_price, pnl)
                continue
            try:
                up = underlying_price_of(pos["symbol"]) if underlying_price_of else None
            except Exception as e:  # noqa: BLE001 — #440: per-POSITION; stays 'closing', retried next cycle
                log.warning("expiry price lookup failed #%d %s (closing) — retried next cycle: %s",
                            pid, pos["symbol"], e)
                _page_once(conn, pos, today, "EXPIRY PRICE LOOKUP FAILED",
                           f"#{pid} {pos['contract_symbol']} expired while closing and its underlying price lookup "
                           f"raised ({e}). Left 'closing' in the journal and retried every cycle.")
                res.unmarked += 1
                continue
            intrinsic = _intrinsic_of(pos, up)
            exit_price = intrinsic if sold == 0 else (sold * sold_price + (contracts - sold) * intrinsic) / contracts
            pnl = _realized(exit_price, entry_pc, contracts)
            _close_and_resolve(conn, pos, exit_price=exit_price, realized_pnl=pnl, reason="expiry",
                               as_of=as_of_iso, conv_map=conv_map, intrinsic=intrinsic, exit_spot=up)
            res.expired += 1
            res.closed += 1
            res.realized_pnl += pnl
            continue

        if not oid or not hasattr(broker, "order_status"):
            continue
        info = broker.order_status(oid)
        if info is None:
            _page_unknown_ref(conn, pos, oid, today)
            continue
        st = str(info.get("state", "")).lower()
        if st == "not_found" and not _not_found_ends(conn, pos, broker, datetime.fromisoformat(as_of_iso), today):
            continue
        if st != "not_found":
            oid = _resolved_ref(conn, pos, oid, info, "close_order_id", today)
            if oid is None:
                state.revert_closing_to_open(conn, pid, reason="close_ref_already_journalled")
                continue
        if st in _ENDED and carry.filled_qty(info) > 0:
            st, info = "filled", carry.settle_terminal(info)   # #449: it sold some before it ended — never reopen at full
        sold = min(carry.filled_qty(info) or contracts, contracts) if st == "filled" else 0
        if st == "filled" and sold < contracts:
            price = abs(float(info.get("filled_avg_price") or (entry_pc / CONTRACT_MULTIPLIER)))
            part = state.record_partial_close(conn, pid, sold_qty=sold, exit_price=price,
                                              reason=f"{reason}_partial", as_of=as_of_iso, order_id=oid)
            res.realized_pnl += part
            log.warning("CLOSE PARTIAL (reconciled) #%d %s: %d of %d sold @ %.2f (P&L $%.0f); the rest reopened to retry",
                        pid, pos["contract_symbol"], sold, contracts, price, part)
            continue
        if st == "filled":
            price = abs(float(info.get("filled_avg_price") or (entry_pc / CONTRACT_MULTIPLIER)))  # mleg: net, maybe signed
            up = _exit_spot(underlying_price_of, pos["symbol"])
            pnl = _realized(price, entry_pc, contracts)
            _close_and_resolve(conn, pos, exit_price=price, realized_pnl=pnl, reason=reason,
                               as_of=as_of_iso, conv_map=conv_map, exit_spot=up)
            res.closed += 1
            res.realized_pnl += pnl
            log.info("CLOSE FILLED (reconciled) #%d %s @ %.2f → P&L $%.0f", pid, pos["contract_symbol"], price, pnl)
        elif st in _ENDED:
            state.revert_closing_to_open(conn, pid, reason=f"close_{st}")  # retry next cycle (fresh id)
            log.info("CLOSE %s (reconciled) #%d %s — reopened to retry", st, pid, pos["contract_symbol"])
            if st != "not_found":   # a close the venue accepted and then ended: re-sent each tick, so say so (#554)
                _page_once(conn, pos, today, "CLOSE ENDED BY VENUE — retrying",
                           f"#{pid} {pos['contract_symbol']} {reason}: close order {oid} (attempt "
                           f"{state.close_attempts(pos)}) is {st} at the venue. Reopened; a fresh close is sent on "
                           "the next open-market tick, every tick until it fills. Use KILL to stop selling.")
        # resting (new/accepted/partially_filled) → leave it working; no cancel_unfilled for closes


def reconcile_pending(*, conn, broker, clock: Clock, config: dict) -> int:
    """Reconcile real (non-dry) Alpaca orders left 'pending': fill→open, terminal→cancel.

    ``broker`` must expose ``order_status(order_id) -> dict|None`` with at least
    ``{state, filled_avg_price, filled_qty}``. DRY_RUN positions are never pending, so this is
    a no-op in the default path. Returns the number of positions reconciled.

    A cancel is always followed by a status read (``carry.cancel_and_settle``): an order that filled between the
    status check and the cancel is confirmed, never dropped as "unfilled" (that would leave a real position the
    journal doesn't hold), and an unknown outcome leaves the row pending for the next tick. With
    ``execution.carry_unfilled`` on (#386), an unfilled L1 entry becomes a carry intent instead of being dropped,
    and a carry attempt is left working (``carry.work_carried`` owns it until its cancel time).
    """
    import carry

    if not hasattr(broker, "order_status"):
        return 0
    cancel_unfilled = bool(config.get("execution", {}).get("cancel_unfilled", True))
    now = clock.now()
    now_iso = now.isoformat()
    n = 0
    for pos in state.pending_convexity_positions(conn):
        oid = pos["order_id"]
        if not oid:
            continue
        info = broker.order_status(oid)
        if info is None:
            _page_unknown_ref(conn, pos, oid, et_date(now))
            continue
        st = str(info.get("state", "")).lower()
        if st == "not_found" and not _not_found_ends(conn, pos, broker, now, et_date(now)):
            continue
        if st != "not_found":
            oid = _resolved_ref(conn, pos, oid, info, "order_id", et_date(now))
            if oid is None:
                state.drop_convexity_position(conn, int(pos["id"]), reason="order_ref_already_journalled")
                n += 1
                continue
        is_attempt = carry.settings(config) is not None and carry.live_attempt(conn, pos)
        if st in _ENDED and carry.filled_qty(info) > 0:
            st, info = "filled", carry.settle_terminal(info)   # partly filled before it ended: open what filled
        if st == "filled":
            carry.confirm_fill(conn, pos, info, now_iso)
            n += 1
        elif st == "expired" and not is_attempt and carry.make_intent(conn, pos, config, now):
            n += 1                                   # the DAY order lapsed at the close: carry it to the next session
        elif st in _ENDED:
            state.drop_convexity_position(conn, int(pos["id"]), reason=f"order_{st}")
            n += 1
            if not is_attempt:   # a carry attempt's ending is paged once, by the carry worker
                _page_unfilled(pos, f"order {st} at the broker")
        elif st in ("new", "accepted", "pending_new", "partially_filled"):
            if is_attempt:
                continue                             # a carry attempt keeps working until its own cancel time
            if not cancel_unfilled:
                continue
            settled = carry.cancel_and_settle(broker, oid, pos=pos, now=now, conn=conn)
            if settled is None:
                continue                             # outcome unknown: leave it pending, never drop a live order
            if settled["state"] == "filled":
                carry.confirm_fill(conn, pos, settled, now_iso)
                n += 1
            elif carry.make_intent(conn, pos, config, now):
                n += 1
            else:
                state.drop_convexity_position(conn, int(pos["id"]), reason="cancelled_unfilled")
                n += 1
                _page_unfilled(pos, f"cancelled unfilled (was {st})")
    return n


def _intrinsic_of(pos, underlying_price) -> float:
    """Per-share expiry value: a vertical's spread intrinsic, else the single leg's."""
    if verticals.is_vertical(pos):
        return verticals.position_intrinsic(pos, underlying_price)
    return intrinsic_value(pos["structure_kind"], float(pos["strike"]), underlying_price)


def _page_unfilled(pos, what: str) -> None:
    """Page a real-book entry that ended without a fill (2026-10-27: HL's order died silently). Never raises."""
    try:
        import notify

        notify.send("REAL-BOOK ORDER NOT FILLED",
                    f"#{pos['id']} {pos['symbol']} {pos['contracts']}x {pos['contract_symbol']} "
                    f"(${float(pos['total_premium']):,.0f}): {what}.")
    except Exception:  # noqa: BLE001 — paging must never break the reconcile
        log.warning("unfilled page failed to send")


def _parse_date(value) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).date() if "T" in str(value) else date.fromisoformat(str(value))
    except ValueError:
        info = parse_osi(str(value))
        return info["expiry"] if info else None
