"""Brain-off NULL shadow book (T3 PR3b) — the forward "does the LLM layer add value?" control.

A parallel, **simulated-only** book that runs the SAME deterministic pipeline the real book uses
(eligibility → IV/cheap-convexity gate → defined-risk structure → sizing → exits) over the SAME
candidate union the council sees (hand-seed ∪ active sentinels), but **BRAIN-OFF**: it books EVERY
gate-passer — no council include/exclude, no framer drop. Every deterministic gate and cap is held
IDENTICAL to the real book — EXCEPT the sentinel slot reservation, relieved for the null books by
the FBN §4 dated amendment (2026-07-02): cap-parity broke parity-of-observation (the arm censored
to week-one gate-passers). The ONLY other difference is the brain-off selection. So the gap between this book's forward payoff **tail** (per origin) and the real book's is
exactly the council/framer's marginal contribution — the forward analog of the FSSD null≈signal test,
at the book level (guardrail §6: validated forward, never backtested).

**SAFETY — never the broker.** This module imports no broker and every entry point takes NO broker
argument: a shadow "fill" is booked directly at the chain mid, and exits close in-DB at the
mark/intrinsic. Physical isolation (its own table, no broker import, no submit path) makes "a shadow
position can never be submitted" structurally true, not merely intended. The orchestrator runs both
passes **fail-soft** — a shadow bug logs/pages but never halts the real trade cycle (a measurement
control must not be able to stop trading).

Reuses the real book's PURE decision functions (``select_structure`` / ``is_cheap_convexity`` /
``convexity_position_size`` / ``realized_vol``), so the GATE LOGIC cannot drift from the real book;
only the orchestration shell + the never-broker booking differ.

Scope: this isolates the **LLM layer** (does the council's include/exclude beat trading everything
surfaced). It does NOT answer "does the apparatus beat a fixed thematic basket" — that cheaper
fixed-basket null (the one the T4 real-money call hinges on) is a separate sibling on the near list.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime

import clusters
import corporate_actions
import mark_history
import restricted as restricted_list
import state
import verticals
from clock import Clock, et_date
from convexity_data import ChainProvider, QuoteProvider
from convexity_gate import is_cheap_convexity, realized_vol
from convexity_sizing import convexity_position_size
from mark_bound import BoundedMarker, min_close_bid_of, sellable_bid
from risk import kill_switch_active
from sentinels import active_sentinel_candidates, union_candidates
from structure import contract_eligible, select_structure
from themes import Theme, active_themes, load_themes

log = logging.getLogger("shadow_book")

# runs.model_mix["null_exits"]: the null books' exit-execution rules, record-segmenting. closed_tick_mark_only_v1
# (#477): they follow the real monitor's #451 mark_only (mark + settle expiry; profit-take/time-stop wait for an
# open-market tick). sellable_bid_pt_v1 (#537): a profit-take needs a sellable bid (≥ convexity_exits.min_close_bid)
# at its triggering tick, in every book. Both land together at boundary B (2026-12-07) as one stamp move.
# corporate_action_settlement_v1 (#586; PREREG_FIXED_BASKET_NULL conformance note 2026-12-25): a row on a name delisted
# through an acquisition settles at the deal consideration on the delisting date (``corporate_actions``); lands at the
# Mon 2027-01-04 boundary.
NULL_EXITS_STAMP = "closed_tick_mark_only_v1+sellable_bid_pt_v1+" + corporate_actions.STAMP

CONTRACT_MULTIPLIER = 100.0


@dataclass
class ShadowBookResult:
    booked: int = 0
    vetoed: int = 0
    skipped: int = 0
    errors: int = 0
    halted: bool = False
    by_origin: dict[str, int] = field(default_factory=dict)
    # Per-reason veto counts ("restricted" | "sentinel_slots" | "no_structure" | "not_cheap" |
    # "cluster_cap" | "sizing") — a booked=0 cycle is indistinguishable from a dead arm without them
    # (the 2026-06/07 three-week silent-zero window).
    veto_reasons: dict[str, int] = field(default_factory=dict)


@dataclass
class ShadowMonitorResult:
    marked: int = 0
    closed: int = 0
    expired: int = 0
    profit_taken: int = 0
    time_stopped: int = 0
    unmarked: int = 0
    deferred: int = 0   # #477: a triggered profit-take/time-stop left open on a mark-only (closed-market) tick
    pt_unsellable_bid: int = 0   # #537: a profit-take triggered with its bid under min_close_bid, not acted on (open)
    ca_settled: int = 0     # #586: closed at a corporate-action settlement (the deal consideration)
    ca_unsettled: int = 0   # #586: a settlement due whose consideration could not be read (left open)
    ca_notes: list[str] = field(default_factory=list)   # #586: one run-note text per settlement
    expiry_held: int = 0    # #586: an expiry close held because the corporate-action register could not be read


def _origin_of(theme: Theme) -> str:
    """hand_seed vs sentinel — refinement #1, so the comparison can be decomposed by origin."""
    return "sentinel" if theme.sentinel_id is not None else "hand_seed"


def candidate_union(conn, config: dict) -> list[Theme]:
    """The SAME union the council sees: hand-seed (themes.json) ∪ active sentinels. Self-contained so
    the shadow pass is independent of the council branch's control flow (it runs even with the council
    disabled — it IS the brain-off book)."""
    hand_seed = active_themes(load_themes(config.get("themes_path", "themes.json")))
    return union_candidates(hand_seed, active_sentinel_candidates(conn))


def run_shadow_cycle(
    *,
    config: dict,
    conn,
    clock: Clock,
    provider: ChainProvider,
    run_id: int | None = None,
    candidates: list[Theme] | None = None,
) -> ShadowBookResult:
    """Brain-OFF booking: book a SIM position for EVERY candidate that clears the same deterministic
    gates the real book uses, over the SAME candidate union — no council, no framer. NEVER touches the
    broker (no broker arg, no broker import, no submit path). Mirrors run_paper_cycle's gate sequence
    (kill switch → slot reservation → eligibility → IV gate → sizing; since #465 a tripped kill RULE halts only the real
    book, so this control keeps booking) so the only
    difference is the selection."""
    result = ShadowBookResult()
    if kill_switch_active():  # a kill-RULE trip halts the real book only; the null books keep booking (§6, 2026-11-12)
        result.halted = True
        return result

    # Restricted list, belt-and-suspenders (records/2026-07-14_restricted_list_RATIFIED.md,
    # enforcement (c) — the null-book clause is deliberate). union_candidates already drops
    # restricted names; this catches an explicitly-passed candidate list too. FAIL-CLOSED: an
    # absent/malformed list raises (the orchestrator's fail-soft wrapper then books nothing).
    restricted = restricted_list.load_restricted()

    if candidates is None:
        candidates = candidate_union(conn, config)

    as_of_dt = clock.now()
    as_of = as_of_dt.date()
    as_of_iso = as_of_dt.isoformat()

    book = config.get("convexity_book", {})
    gate = config.get("convexity_gate", {})
    elig = config.get("eligibility", {}).get("live", {})
    account_equity = float(book.get("account_equity") or 0.0)
    # Null-book cap knobs (2026-07-02, BEHAVIOR-NEUTRAL by default — absent keys INHERIT the
    # frozen frame unchanged). They exist so the operator's pin of the book-cap re-censor fork
    # (records/2026-07-02_burst_prediction_PINNED.md addendum: keep / book-relief /
    # book+cluster-relief) is a config line + dated FBN amendment, not a code deploy. Null
    # books only; the real frame (paper_loop.py) is untouched.
    disc = config.get("discovery", {})
    if disc.get("null_book_fraction") is not None:
        book = {**book, "book_fraction": float(disc["null_book_fraction"])}
    if disc.get("null_max_open_positions") is not None:
        book = {**book, "max_open_positions": int(disc["null_max_open_positions"])}
    if disc.get("null_cluster_fraction") is not None:
        cluster_fraction = float(disc["null_cluster_fraction"])
    else:
        cluster_fraction = float(book.get("cluster_fraction") or 0.0)
    cluster_map = clusters.load_cluster_map(config) if cluster_fraction > 0 else {}
    # FBN §4 amendment (2026-07-02): the null books do NOT apply the real book's sentinel slot
    # reservation — cap-parity broke parity-of-OBSERVATION (the arm censored to week-one
    # gate-passers while the empty real book kept free slots). `null_sentinel_max_slots`
    # re-enables a null-book-only reservation if ever needed. The real book's reservation
    # (paper_loop.py, `sentinel_max_slots`) is untouched.
    max_slots = disc.get("null_sentinel_max_slots")
    rv_window = int(gate.get("rv_window_days", 252))
    open_syms = state.shadow_open_symbols(conn)

    def _eligibility(c):
        return contract_eligible(
            c, max_spread_pct=float(elig.get("max_bid_ask_pct", 0.25)),
            min_contract_price=0.10, max_contract_price=100.0,
            min_oi=elig.get("min_option_open_interest"),
        )

    # Per-name attempt telemetry (migration 0018) — the replay substrate for the cap-bundled
    # real−shadow read (walk order + terminal outcome + premium-at-attempt). Fail-soft: a
    # telemetry write failure logs WARNING and never blocks the booking pass.
    attempt_idx = 0

    def _note(theme, origin, outcome, premium=None):
        nonlocal attempt_idx
        try:
            state.record_null_attempt(
                conn, run_id=run_id, book="shadow", attempt_idx=attempt_idx,
                symbol=theme.symbol, direction=theme.direction, origin=origin,
                outcome=outcome, entry_premium_per_contract=premium, as_of=as_of_iso,
            )
        except Exception as e:  # noqa: BLE001 — telemetry never breaks the pass
            log.warning("shadow attempt-telemetry write failed for %s: %s", theme.symbol, e)
        attempt_idx += 1

    for theme in candidates:
        if not theme.active:
            continue
        origin = _origin_of(theme)
        if restricted_list.is_restricted(theme.symbol, restricted):
            log.warning("restricted-list veto: %s never books in the shadow book — %s",
                        theme.symbol, restricted_list.RECORD)
            result.vetoed += 1
            result.veto_reasons["restricted"] = result.veto_reasons.get("restricted", 0) + 1
            _note(theme, origin, "restricted")
            continue
        if theme.symbol in open_syms:
            result.skipped += 1
            _note(theme, origin, "skip_open")
            continue
        # Null-book slot reservation (FBN §4 amendment 2026-07-02): applies ONLY when
        # discovery.null_sentinel_max_slots is set — the real book's sentinel_max_slots no
        # longer caps the null books (parity-of-observation over parity-of-caps).
        if (origin == "sentinel" and max_slots is not None
                and state.count_open_shadow_sentinel_positions(conn) >= int(max_slots)):
            result.vetoed += 1
            result.veto_reasons["sentinel_slots"] = result.veto_reasons.get("sentinel_slots", 0) + 1
            _note(theme, origin, "sentinel_slots")
            continue
        try:
            reason, premium_pc = _eval_and_book(
                theme, origin=origin, conn=conn, provider=provider, eligibility=_eligibility,
                account_equity=account_equity, gate=gate, book=book, as_of=as_of,
                as_of_iso=as_of_iso, rv_window=rv_window, run_id=run_id,
                cluster_map=cluster_map, cluster_fraction=cluster_fraction,
            )
        except Exception as e:  # noqa: BLE001 — per-candidate fail-soft: never break the pass, but
            result.errors += 1  # log LOUDLY (WARNING) — debug-level here hid a class of dead-arm failures
            log.warning("shadow eval errored for %s: %s", theme.symbol, e)
            _note(theme, origin, "error")
            continue
        _note(theme, origin, reason, premium_pc)
        if reason == "booked":
            result.booked += 1
            result.by_origin[origin] = result.by_origin.get(origin, 0) + 1
            open_syms.add(theme.symbol)
        else:
            result.vetoed += 1
            result.veto_reasons[reason] = result.veto_reasons.get(reason, 0) + 1
    return result


def _eval_and_book(
    theme, *, origin, conn, provider, eligibility, account_equity, gate, book,
    as_of, as_of_iso, rv_window, run_id, cluster_map, cluster_fraction,
) -> str:
    """Deterministic pipeline for one candidate; book a SIM position at the chain mid if it passes.
    No broker — the real book's paper sim-fill uses this same mid, so entry premia are
    apples-to-apples. Returns ``(reason, premium_per_contract)`` — reason is "booked" iff a
    position was booked, else the veto ("no_structure" | "not_cheap" | "cluster_cap" |
    "sizing"); premium is the selected structure's per-contract entry premium at attempt time
    (None before structure selection) — the migration-0018 replay substrate."""
    underlying_price = provider.underlying_price(theme.symbol)
    chain = provider.chain(theme.symbol)
    closes = provider.closes(theme.symbol, window=rv_window)
    rv = realized_vol(closes, window=rv_window)

    structure, _ = select_structure(
        chain, direction=theme.direction, as_of=as_of, underlying_price=underlying_price,
        tenor_min_days=int(gate.get("tenor_min_days", 180)),
        tenor_max_days=int(gate.get("tenor_max_days", 365)),
        target_moneyness=float(gate.get("target_moneyness", 0.25)), eligibility=eligibility,
        underlying_symbol=theme.symbol, require_otm_side=bool(gate.get("otm_side_guard", False)), min_otm_moneyness=float(gate.get("min_otm_moneyness", 0.0) or 0.0), max_otm_moneyness=float(gate.get("max_otm_moneyness", 0.0) or 0.0),
    )
    if structure is None:
        return "no_structure", None
    premium_pc = structure.entry_premium * CONTRACT_MULTIPLIER
    verdict = is_cheap_convexity(
        chain, underlying_price=underlying_price, wing=structure.contract, rv=rv,
        iv_rv_max=float(gate.get("iv_rv_max", 1.2)),
        otm_skew_max_volpts=float(gate.get("otm_skew_max_volpts", 10.0)),
    )
    if not verdict.cheap:
        return "not_cheap", premium_pc
    # The SAME over-cap vertical rule the real book applies (PREREG §5 amendment 2026-11-03b; inert when off).
    vert, vwhy = verticals.maybe_vertical(
        chain, structure, config={"convexity_gate": gate}, direction=theme.direction,
        underlying_price=underlying_price, eligibility=eligibility, symbol=theme.symbol,
        per_name_cap=account_equity * float(book.get("per_name_fraction", 0.01)))
    if vwhy is not None:
        return "no_vertical", premium_pc
    entry_ps = round(vert.net_debit, 2) if vert is not None else structure.entry_premium
    premium_pc = entry_ps * CONTRACT_MULTIPLIER
    # The SAME deterministic cluster cap the real book applies (only the council selection differs).
    # Shadow books 'open' immediately (no broker → no 'pending'), so the open-only basis already counts
    # within-cycle cluster-mates — the real book's committed/pending fix (#12) isn't needed here.
    cluster = clusters.cluster_of(theme.symbol, cluster_map)
    cluster_remaining = None
    if cluster is not None:
        cluster_remaining = account_equity * cluster_fraction - state.shadow_cluster_open_premium(
            conn, clusters.members_of(cluster, cluster_map))
        if cluster_remaining < premium_pc:
            return "cluster_cap", premium_pc
    sizing = convexity_position_size(
        account_equity=account_equity,
        book_fraction=float(book.get("book_fraction", 0.10)),
        per_name_fraction=float(book.get("per_name_fraction", 0.01)),
        max_open_positions=int(book.get("max_open_positions", 15)),
        open_positions_count=state.count_open_shadow_positions(conn),
        open_premium_total=state.shadow_book_open_premium(conn),
        entry_premium_per_share=entry_ps,
        cluster_remaining=cluster_remaining,
    )
    if sizing.contracts < 1:
        return "sizing", premium_pc
    state.record_shadow_position(
        conn, run_id=run_id, origin=origin, opened_at=as_of_iso, theme=theme.name,
        symbol=theme.symbol, direction=theme.direction, structure_kind=structure.kind,
        contract_symbol=structure.contract.symbol, expiry=structure.contract.expiry.isoformat(),
        strike=structure.contract.strike, dte=structure.dte, moneyness=structure.moneyness,
        contracts=sizing.contracts, entry_premium_per_contract=premium_pc,
        total_premium=premium_pc * sizing.contracts, entry_spot=underlying_price,
        short_contract_symbol=(vert.short.symbol if vert is not None else None),
        short_strike=(vert.short.strike if vert is not None else None),
    )
    return "booked", premium_pc


def _intrinsic_value(kind: str, strike: float, underlying_price: float | None) -> float:
    """Per-share intrinsic at expiry. Local (not imported) to keep this module broker-import-free."""
    if underlying_price is None:
        return 0.0
    return max(0.0, underlying_price - strike) if kind == "C" else max(0.0, strike - underlying_price)


def mark_shadow_positions(
    *, conn, clock: Clock, quote_provider: QuoteProvider, config: dict, underlying_price_of=None,
    mark_only: bool = False, mark_only_cause: str = "market closed", settler: corporate_actions.Settler | None = None,
) -> ShadowMonitorResult:
    """Mark + apply the SAME deterministic exits (profit-take / time-stop / expiry) to the shadow book.

    Always books in-DB at the mark/intrinsic — there is no broker (no real sell order, no proposal/
    sentinel resolution; those belong to the real book). Mirrors monitor.monitor_positions' exit rules
    and reads the same ``convexity_exits`` thresholds, so exits cannot drift from the real book.

    ``mark_only`` (#477; PREREG_FIXED_BASKET_NULL conformance note 2026-11-18): the orchestrator passes the real
    monitor's own #451 decision (``orchestrator.monitor_mode``: a closed or unconfirmed market outside DRY_RUN), so
    the null book counts the same ticks as the real book — it marks and settles expiry, but a triggered profit-take
    or time-stop is left open (counted as deferred) for the next open-market tick. ``mark_only_cause`` is what each
    deferral logs as the reason, the real book's own (#563; ``orchestrator.MarketRead.mark_only_cause``).

    A profit-take needs a sellable bid (#537, ``mark_bound.sellable_bid``: bid ≥ ``convexity_exits.min_close_bid``):
    one triggered on an unsellable quote is not booked that tick (counted ``pt_unsellable_bid``, row left open) — the
    real book's own rule, so a null book never books a profit-take the real book could not sell.

    ``settler`` (#586): a row on a corporate-action register name past its delisting date settles first, at the deal
    consideration (``corporate_actions.settle_null_row``; exit reason ``corporate_action_settlement``), in every mode
    (it is a settlement, not a sale, like expiry); one whose value cannot be read stays open (``ca_unsettled``). It
    writes no mark history."""
    exits = config.get("convexity_exits", {})
    profit_mult = float(exits.get("profit_take_multiple", 10.0))
    time_stop_dte = int(exits.get("time_stop_dte", 21))
    min_close_bid = min_close_bid_of(config)
    now = clock.now()
    today = et_date(now)  # the ET trading date, not the UTC date (#480)
    as_of_iso = now.isoformat()
    res = ShadowMonitorResult()
    marker = BoundedMarker(quote_provider, underlying_price_of, book="shadow")   # #533: no mark above its bound
    history = mark_history.MarkRecorder(conn, book="shadow", as_of=as_of_iso, quote_provider=quote_provider,
                                        marker=marker)   # #593: telemetry only, never raises, nothing reads it

    for pos in state.open_shadow_positions(conn):
        pid = int(pos["id"])
        kind = pos["structure_kind"]
        contracts = int(pos["contracts"])
        entry_pc = float(pos["entry_premium_per_contract"])
        total_premium = float(pos["total_premium"])
        expiry = _parse_date(pos["expiry"])
        dte = (expiry - today).days if expiry else None

        # 0. Corporate action (#586): a name delisted through an acquisition settles at the deal consideration.
        ca = corporate_actions.settle_null_row(conn, pos, table="shadow_positions", settler=settler,
                                               booked_at=as_of_iso, label="shadow")
        if ca.outcome == "settled":
            res.ca_settled += 1
            res.closed += 1
            res.ca_notes.append(ca.note)
            continue
        if ca.outcome == "unsettled":
            res.ca_unsettled += 1
            res.ca_notes.append(ca.note)
            continue
        if ca.outcome == "gone":   # an overlapping run closed it: write nothing else to it
            continue

        # 1. Expiry → close at intrinsic.
        if expiry is not None and today >= expiry:
            if corporate_actions.holds_expiry(settler):   # #586: a broken register must not turn a settlement into expiry
                res.expiry_held += 1
                continue
            try:
                up = underlying_price_of(pos["symbol"]) if underlying_price_of else None
            except Exception as e:  # noqa: BLE001 — #440: per-POSITION, like the mark below; never an invented close
                log.warning("shadow expiry price lookup failed for %s (%s) — left open, retried next cycle: %s",
                            pos["symbol"], pos["contract_symbol"], e)
                res.unmarked += 1
                continue
            intrinsic = (verticals.position_intrinsic(pos, up) if verticals.is_vertical(pos)
                         else _intrinsic_value(kind, float(pos["strike"]), up))
            _close(conn, pid, exit_price=intrinsic, entry_pc=entry_pc, contracts=contracts,
                   total_premium=total_premium, reason="expiry", as_of=as_of_iso)
            res.expired += 1
            res.closed += 1
            continue

        # 2. Mark to current mid, rejected above its no-arbitrage bound (#533).
        try:
            mid = marker.mark(pos)
        except Exception as e:  # noqa: BLE001 — per-POSITION fail-soft (the 2026-07-06 CDE2
            # lesson): one unquotable row must not abort the pass tail or page every cycle.
            log.warning("shadow mark failed for %s (%s): %s", pos["symbol"],
                        pos["contract_symbol"], e)
            res.unmarked += 1
            continue
        if mid is None:
            res.unmarked += 1
            continue
        state.mark_shadow_position(conn, pid, mark=mid, as_of=as_of_iso)
        res.marked += 1
        history.record(pos, mid)   # #593

        # 3. Profit-take, then 4. time-stop — identical thresholds to the real monitor.
        if entry_pc > 0 and mid * CONTRACT_MULTIPLIER >= profit_mult * entry_pc:
            # #537: an unsellable bid → not acted on this tick
            if not sellable_bid(pos, quote_provider, book="shadow", mid=mid, min_close_bid=min_close_bid):
                res.pt_unsellable_bid += 1
                continue
            if mark_only:
                _defer(res, pos, f"profit_take_{profit_mult:g}x", mark_only_cause)
                continue
            _close(conn, pid, exit_price=mid, entry_pc=entry_pc, contracts=contracts,
                   total_premium=total_premium, reason=f"profit_take_{profit_mult:g}x", as_of=as_of_iso)
            res.profit_taken += 1
            res.closed += 1
            continue
        if dte is not None and dte <= time_stop_dte:
            if mark_only:
                _defer(res, pos, f"time_stop_{time_stop_dte}dte", mark_only_cause)
                continue
            _close(conn, pid, exit_price=mid, entry_pc=entry_pc, contracts=contracts,
                   total_premium=total_premium, reason=f"time_stop_{time_stop_dte}dte", as_of=as_of_iso)
            res.time_stopped += 1
            res.closed += 1
    if corporate_actions.holds_expiry(settler):   # WARNING once per ET day (settler.warn_register), else INFO
        log.log(logging.WARNING if settler.warn_register else logging.INFO,
                "%s: corporate-action register unreadable (%s) — %d expiry close(s) HELD this cycle, rows left "
                "open (fix corporate_actions.json)", "Shadow(null)", settler.register_error, res.expiry_held)
    return res


def _defer(res, pos, reason: str, cause: str) -> None:
    """Mark-only (#477): a null-book exit that triggers on a closed-market tick waits for an open one, as the real
    book's does (#451) — so the null books never book a closed-tick mark the real book could not sell at.
    ``cause`` is why the tick is mark-only, as the real book logs it (#558/#563): "market closed" or "market-state
    read FAILED"."""
    res.deferred += 1
    log.info("Shadow(null) exit deferred #%d %s (%s): %s (mark-only) — left open",
             int(pos["id"]), pos["contract_symbol"], reason, cause)


def _close(conn, pid, *, exit_price, entry_pc, contracts, total_premium, reason, as_of) -> None:
    pnl = (exit_price * CONTRACT_MULTIPLIER - entry_pc) * contracts
    mult = (exit_price * CONTRACT_MULTIPLIER * contracts) / total_premium if total_premium > 0 else 0.0
    state.close_shadow_position(conn, pid, exit_price=exit_price, realized_pnl=pnl,
                                realized_multiple=mult, reason=reason, as_of=as_of)


def tail_summary(multiples: list[float]) -> dict:
    """Per-position multiple TAIL stats (refinement #2 — the convex value is in the tail). Empty → zeros."""
    if not multiples:
        return {"n": 0, "mean": 0.0, "p50": 0.0, "p90": 0.0, "max": 0.0}
    xs = sorted(multiples)

    def _pct(p: float) -> float:
        i = min(len(xs) - 1, int(round(p * (len(xs) - 1))))
        return xs[i]

    return {"n": len(xs), "mean": sum(xs) / len(xs), "p50": _pct(0.5), "p90": _pct(0.9), "max": xs[-1]}


def tail_report(conn) -> dict[str, dict]:
    """Brain-off-vs-brain-on TAIL comparison: per-origin shadow multiples + the real book's, each
    summarized on the tail. The substrate for "does the LLM layer add value?" — read forward, never as
    a pass/fail (guardrail §6 / IMPLEMENTATION_PLAN §6)."""
    shadow = state.shadow_realized_multiples(conn)
    report = {f"shadow_{origin}": tail_summary(ms) for origin, ms in shadow.items()}
    report["shadow_all"] = tail_summary([m for ms in shadow.values() for m in ms])
    report["real"] = tail_summary(state.convexity_realized_multiples(conn))
    # Issue #276: the same reads WITHOUT the tagged wrong-side (ITM/ATM) positions, always beside the "with".
    in_frame = state.shadow_realized_multiples(conn, in_frame_only=True)
    report["shadow_all_in_frame"] = tail_summary([m for ms in in_frame.values() for m in ms])
    report["real_in_frame"] = tail_summary(state.convexity_realized_multiples(conn, in_frame_only=True))
    # #586: the shadow tail again WITHOUT the corporate-action settlements (the real book books none).
    excl = state.shadow_realized_multiples(conn, without_corporate_action=True)
    report["shadow_all_excl_corporate_action"] = tail_summary([m for ms in excl.values() for m in ms])
    return report


def _parse_date(value) -> date | None:
    if not value:
        return None
    try:
        s = str(value)
        return datetime.fromisoformat(s).date() if "T" in s else date.fromisoformat(s)
    except ValueError:
        return None
