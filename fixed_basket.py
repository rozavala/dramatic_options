"""No-gate / fixed-basket NULL books (PREREG_FIXED_BASKET_NULL.md) — test the IV GATE itself.

The existing real/shadow pair isolates the **council** (both keep the IV gate). These books drop the
gate, so `shadow − 3A` is the FSSD null≈signal control on the part that IS the claimed edge — "trade
only when convexity is *cheap*." If a book that trades the **same names with the gate OFF** earns the
same realized-multiple **tail** as the gate-ON shadow, cheapness is not an edge over eligibility.

This module ships **PR2a — book 3A** (`book='union_nogate'`): gate-OFF over the SAME candidate union
the shadow book sees (hand-seed ∪ active sentinels), **cap-ON** (the frozen frame, incl. the cluster
cap — EXCEPT the sentinel slot reservation, relieved symmetrically with the shadow book by the FBN
§4 dated amendment 2026-07-02), so it is a clean one-variable step from the shadow book — only the
gate differs. (PR2b
adds `basket_nogate` = the whole basket, equal-weight, + the shares null.)

Reuses the real book's PURE decision functions (`select_structure` — confirmed gate-INDEPENDENT —
`convexity_position_size`, `realized_vol`, the cluster cap) so the gate-off pipeline cannot drift from
the gated one; only the orchestration shell differs. Mirrors `shadow_book.py` field-for-field (PR3b),
so the eventual unification of the null books is a mechanical union.

**SAFETY — never the broker.** Imports no broker; every entry point takes NO broker argument; a "fill"
is booked directly at the chain mid; exits close in-DB at mark/intrinsic. Physical isolation (its own
table + no broker import) makes "a no-gate position can never be submitted" structurally true. The
orchestrator runs it **fail-soft** (a null bug logs/pages but never halts the real trade cycle).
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
from convexity_sizing import convexity_position_size, equal_weight_contracts
from discovery import compute_markers, direction_of
from mark_bound import BoundedMarker, min_close_bid_of, sellable_bid
from risk import kill_switch_active
from sentinels import active_sentinel_candidates, union_candidates
from shadow_book import tail_summary
from structure import contract_eligible, select_structure
from themes import Theme, active_themes, load_themes

log = logging.getLogger("fixed_basket")

CONTRACT_MULTIPLIER = 100.0
BOOK_UNION_NOGATE = "union_nogate"    # 3A — gate-off over the candidate union, cap-ON
BOOK_BASKET_NOGATE = "basket_nogate"  # 3B — gate-off, equal-weight, motion-derived dir, whole basket


@dataclass
class FixedBasketResult:
    book: str = BOOK_UNION_NOGATE
    booked: int = 0
    vetoed: int = 0
    skipped: int = 0
    errors: int = 0
    halted: bool = False
    by_origin: dict[str, int] = field(default_factory=dict)
    # Per-reason veto counts (3A: "restricted" | "sentinel_slots" | "no_structure" | "cluster_cap" |
    # "sizing"; 3B: "restricted" | "no_structure" | "sizing") — mirrors ShadowBookResult.veto_reasons
    # (dead-arm visibility).
    veto_reasons: dict[str, int] = field(default_factory=dict)


@dataclass
class FixedBasketMonitorResult:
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
    return "sentinel" if theme.sentinel_id is not None else "hand_seed"


def candidate_union(conn, config: dict) -> list[Theme]:
    """The SAME union the shadow book + council see: hand-seed (themes.json) ∪ active sentinels.
    Self-contained (replicated, not imported) so this book runs independent of the council branch."""
    hand_seed = active_themes(load_themes(config.get("themes_path", "themes.json")))
    return union_candidates(hand_seed, active_sentinel_candidates(conn))


def run_fixed_basket_3a_cycle(
    *,
    config: dict,
    conn,
    clock: Clock,
    provider: ChainProvider,
    run_id: int | None = None,
    candidates: list[Theme] | None = None,
) -> FixedBasketResult:
    """Book 3A: a SIM position for every candidate in the union that clears eligibility + sizing with
    the **IV GATE OFF** (no `is_cheap_convexity`), under the full cap-ON frame. NEVER touches the broker.
    Mirrors `shadow_book.run_shadow_cycle`'s gate sequence (KILL switch only, never the kill rule, #465 → slot reservation → eligibility →
    [GATE SKIPPED] → cluster cap → sizing) so the only difference vs the shadow book is the missing gate."""
    result = FixedBasketResult(book=BOOK_UNION_NOGATE)
    if kill_switch_active():  # a kill-RULE trip halts the real book only; the null books keep booking (§6, 2026-11-12)
        result.halted = True
        return result

    # Restricted list, belt-and-suspenders (records/2026-07-14_restricted_list_RATIFIED.md,
    # enforcement (c) — symmetric with the shadow book). FAIL-CLOSED on an absent/malformed list.
    restricted = restricted_list.load_restricted()

    if candidates is None:
        candidates = candidate_union(conn, config)

    as_of_dt = clock.now()
    as_of = as_of_dt.date()
    as_of_iso = as_of_dt.isoformat()

    book_cfg = config.get("convexity_book", {})
    gate = config.get("convexity_gate", {})
    elig = config.get("eligibility", {}).get("live", {})
    account_equity = float(book_cfg.get("account_equity") or 0.0)
    # Null-book cap knobs (2026-07-02, BEHAVIOR-NEUTRAL by default) — symmetric with
    # shadow_book.run_shadow_cycle so the shadow−3A contrast stays clean; see the comment there.
    disc = config.get("discovery", {})
    if disc.get("null_book_fraction") is not None:
        book_cfg = {**book_cfg, "book_fraction": float(disc["null_book_fraction"])}
    if disc.get("null_max_open_positions") is not None:
        book_cfg = {**book_cfg, "max_open_positions": int(disc["null_max_open_positions"])}
    if disc.get("null_cluster_fraction") is not None:
        cluster_fraction = float(disc["null_cluster_fraction"])
    else:
        cluster_fraction = float(book_cfg.get("cluster_fraction") or 0.0)
    cluster_map = clusters.load_cluster_map(config) if cluster_fraction > 0 else {}
    # FBN §4 amendment (2026-07-02): slot relief, symmetric with the shadow book (see
    # shadow_book.run_shadow_cycle) — the shadow−3A contrast stays clean.
    max_slots = disc.get("null_sentinel_max_slots")
    open_syms = state.fixed_basket_open_symbols(conn, BOOK_UNION_NOGATE)

    def _eligibility(c):
        return contract_eligible(
            c, max_spread_pct=float(elig.get("max_bid_ask_pct", 0.25)),
            min_contract_price=0.10, max_contract_price=100.0,
            min_oi=elig.get("min_option_open_interest"),
        )

    # Per-name attempt telemetry (migration 0018) — symmetric with the shadow book; see
    # shadow_book.run_shadow_cycle. Fail-soft: a write failure never blocks the pass.
    attempt_idx = 0

    def _note(theme, origin, outcome, premium=None):
        nonlocal attempt_idx
        try:
            state.record_null_attempt(
                conn, run_id=run_id, book="3A", attempt_idx=attempt_idx,
                symbol=theme.symbol, direction=theme.direction, origin=origin,
                outcome=outcome, entry_premium_per_contract=premium, as_of=as_of_iso,
            )
        except Exception as e:  # noqa: BLE001 — telemetry never breaks the pass
            log.warning("3A attempt-telemetry write failed for %s: %s", theme.symbol, e)
        attempt_idx += 1

    for theme in candidates:
        if not theme.active:
            continue
        origin = _origin_of(theme)
        if restricted_list.is_restricted(theme.symbol, restricted):
            log.warning("restricted-list veto: %s never books in the 3A book — %s",
                        theme.symbol, restricted_list.RECORD)
            result.vetoed += 1
            result.veto_reasons["restricted"] = result.veto_reasons.get("restricted", 0) + 1
            _note(theme, origin, "restricted")
            continue
        if theme.symbol in open_syms:
            result.skipped += 1
            _note(theme, origin, "skip_open")
            continue
        # Null-book slot reservation (FBN §4 amendment 2026-07-02): only when
        # discovery.null_sentinel_max_slots is set — symmetric with the shadow book.
        if (origin == "sentinel" and max_slots is not None
                and state.count_open_fixed_basket_sentinel_positions(conn, BOOK_UNION_NOGATE) >= int(max_slots)):
            result.vetoed += 1
            result.veto_reasons["sentinel_slots"] = result.veto_reasons.get("sentinel_slots", 0) + 1
            _note(theme, origin, "sentinel_slots")
            continue
        try:
            reason, premium_pc = _eval_and_book_nogate(
                theme, origin=origin, conn=conn, provider=provider, eligibility=_eligibility,
                account_equity=account_equity, gate=gate, book_cfg=book_cfg, as_of=as_of,
                as_of_iso=as_of_iso, run_id=run_id,
                cluster_map=cluster_map, cluster_fraction=cluster_fraction,
            )
        except Exception as e:  # noqa: BLE001 — per-candidate fail-soft: never break the pass, but
            result.errors += 1  # log LOUDLY (WARNING) — debug-level here hid a class of dead-arm failures
            log.warning("3A eval errored for %s: %s", theme.symbol, e)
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


def _eval_and_book_nogate(
    theme, *, origin, conn, provider, eligibility, account_equity, gate, book_cfg,
    as_of, as_of_iso, run_id, cluster_map, cluster_fraction,
):
    """The deterministic pipeline for one candidate **with the IV gate OFF** — book a SIM position at
    the chain mid if it clears eligibility + the (cap-ON) caps. The ONLY difference vs
    `shadow_book._eval_and_book` is the missing `is_cheap_convexity` veto (and the realized-vol it fed,
    now unused). Returns ``(reason, premium_per_contract)`` — reason is "booked" iff booked, else
    the veto ("no_structure" | "cluster_cap" | "sizing"); premium is the selected structure's
    per-contract entry premium at attempt time (None before structure selection) — the
    migration-0018 replay substrate, symmetric with the shadow book."""
    underlying_price = provider.underlying_price(theme.symbol)
    chain = provider.chain(theme.symbol)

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
    # >>> NO is_cheap_convexity here — that veto is exactly what 3A removes (the gate test). <<<
    # The SAME over-cap vertical rule as the real/shadow books (PREREG §5 amendment 2026-11-03b; inert when off).
    vert, vwhy = verticals.maybe_vertical(
        chain, structure, config={"convexity_gate": gate}, direction=theme.direction,
        underlying_price=underlying_price, eligibility=eligibility, symbol=theme.symbol,
        per_name_cap=account_equity * float(book_cfg.get("per_name_fraction", 0.01)))
    if vwhy is not None:
        return "no_vertical", premium_pc
    entry_ps = round(vert.net_debit, 2) if vert is not None else structure.entry_premium
    premium_pc = entry_ps * CONTRACT_MULTIPLIER

    # The SAME cap-ON cluster cap the real/shadow books apply (3A holds the full frame).
    cluster = clusters.cluster_of(theme.symbol, cluster_map)
    cluster_remaining = None
    if cluster is not None:
        cluster_remaining = account_equity * cluster_fraction - state.fixed_basket_cluster_open_premium(
            conn, clusters.members_of(cluster, cluster_map), BOOK_UNION_NOGATE)
        if cluster_remaining < premium_pc:
            return "cluster_cap", premium_pc
    sizing = convexity_position_size(
        account_equity=account_equity,
        book_fraction=float(book_cfg.get("book_fraction", 0.10)),
        per_name_fraction=float(book_cfg.get("per_name_fraction", 0.01)),
        max_open_positions=int(book_cfg.get("max_open_positions", 15)),
        open_positions_count=state.count_open_fixed_basket_positions(conn, BOOK_UNION_NOGATE),
        open_premium_total=state.fixed_basket_book_open_premium(conn, BOOK_UNION_NOGATE),
        entry_premium_per_share=entry_ps,
        cluster_remaining=cluster_remaining,
    )
    if sizing.contracts < 1:
        return "sizing", premium_pc
    state.record_fixed_basket_position(
        conn, run_id=run_id, book=BOOK_UNION_NOGATE, origin=origin, opened_at=as_of_iso, theme=theme.name,
        symbol=theme.symbol, direction=theme.direction, structure_kind=structure.kind,
        contract_symbol=structure.contract.symbol, expiry=structure.contract.expiry.isoformat(),
        strike=structure.contract.strike, dte=structure.dte, moneyness=structure.moneyness,
        contracts=sizing.contracts, entry_premium_per_contract=premium_pc,
        total_premium=premium_pc * sizing.contracts, entry_spot=underlying_price,
        short_contract_symbol=(vert.short.symbol if vert is not None else None),
        short_strike=(vert.short.strike if vert is not None else None),
    )
    return "booked", premium_pc


def basket_symbols(config: dict) -> dict[str, str]:
    """Flatten ``config.universe.themes`` → ``{symbol: basket_name}`` — the WHOLE curated basket (3B's
    universe). First basket wins on overlap; ``_comment`` keys skipped."""
    out: dict[str, str] = {}
    for basket, members in (config.get("universe", {}).get("themes", {}) or {}).items():
        if str(basket).startswith("_"):
            continue
        for s in members:
            out.setdefault(s.strip().upper(), basket)
    return out


def run_fixed_basket_3b_cycle(
    *, config: dict, conn, clock: Clock, provider: ChainProvider, market, benchmark, params,
    run_id: int | None = None,
) -> FixedBasketResult:
    """Book 3B: gate-OFF, **EQUAL-WEIGHT** over the WHOLE eligible basket (``config.universe.themes``),
    with the **MOTION-derived** direction (``discovery.direction_of`` — mechanical, no judgment) and **NO
    book/cluster/slot truncation** (PREREG_FIXED_BASKET_NULL §4). ``real − 3B`` = the bundled apparatus-
    vs-basket read. Weekly (L0 cadence). NEVER the broker. ``market``/``benchmark``/``params`` are the
    discovery context (the motion read); ``provider`` supplies the option chains."""
    result = FixedBasketResult(book=BOOK_BASKET_NOGATE)
    if kill_switch_active():  # a kill-RULE trip halts the real book only; the null books keep booking (§6, 2026-11-12)
        result.halted = True
        return result
    # Restricted list (enforcement (c)): 3B walks the RAW basket (never the union), so it needs its
    # own check — the CI merge-blocker keeps the baskets clean in-repo, this catches a live edit.
    restricted = restricted_list.load_restricted()
    as_of_dt = clock.now()
    as_of = as_of_dt.date()
    as_of_iso = as_of_dt.isoformat()
    book_cfg = config.get("convexity_book", {})
    gate = config.get("convexity_gate", {})
    elig = config.get("eligibility", {}).get("live", {})
    account_equity = float(book_cfg.get("account_equity") or 0.0)
    per_name_fraction = float(book_cfg.get("per_name_fraction", 0.01))
    open_syms = state.fixed_basket_open_symbols(conn, BOOK_BASKET_NOGATE)

    def _eligibility(c):
        return contract_eligible(
            c, max_spread_pct=float(elig.get("max_bid_ask_pct", 0.25)),
            min_contract_price=0.10, max_contract_price=100.0, min_oi=elig.get("min_option_open_interest"),
        )

    for sym, basket in basket_symbols(config).items():
        if restricted_list.is_restricted(sym, restricted):
            log.warning("restricted-list veto: %s never books in the 3B basket book — %s",
                        sym, restricted_list.RECORD)
            result.vetoed += 1
            result.veto_reasons["restricted"] = result.veto_reasons.get("restricted", 0) + 1
            continue
        if sym in open_syms:
            result.skipped += 1
            continue
        try:
            m = compute_markers(sym, as_of_dt, market=market, benchmark=benchmark, params=params, basket=basket)
            reason = _eval_and_book_3b(
                sym=sym, basket=basket, direction=direction_of(m), conn=conn, provider=provider,
                eligibility=_eligibility, account_equity=account_equity,
                per_name_fraction=per_name_fraction, gate=gate, as_of=as_of, as_of_iso=as_of_iso, run_id=run_id,
            )
        except Exception as e:  # noqa: BLE001 — per-name fail-soft: never break the pass, but
            result.errors += 1  # log LOUDLY (WARNING) — debug-level here hid a class of dead-arm failures
            log.warning("3B eval errored for %s: %s", sym, e)
            continue
        if reason == "booked":
            result.booked += 1
            result.by_origin["basket"] = result.by_origin.get("basket", 0) + 1
            open_syms.add(sym)
        else:
            result.vetoed += 1
            result.veto_reasons[reason] = result.veto_reasons.get(reason, 0) + 1
    return result


def _eval_and_book_3b(
    *, sym, basket, direction, conn, provider, eligibility, account_equity, per_name_fraction, gate,
    as_of, as_of_iso, run_id,
) -> str:
    """Gate-off, EQUAL-WEIGHT booking for one basket name (no book/cluster/slot caps). Returns
    "booked" iff booked, else the veto reason ("no_structure" | "sizing")."""
    underlying_price = provider.underlying_price(sym)
    chain = provider.chain(sym)
    structure, _ = select_structure(
        chain, direction=direction, as_of=as_of, underlying_price=underlying_price,
        tenor_min_days=int(gate.get("tenor_min_days", 180)), tenor_max_days=int(gate.get("tenor_max_days", 365)),
        target_moneyness=float(gate.get("target_moneyness", 0.25)), eligibility=eligibility,
        underlying_symbol=sym, require_otm_side=bool(gate.get("otm_side_guard", False)), min_otm_moneyness=float(gate.get("min_otm_moneyness", 0.0) or 0.0), max_otm_moneyness=float(gate.get("max_otm_moneyness", 0.0) or 0.0),
    )
    if structure is None:
        return "no_structure"
    vert, vwhy = verticals.maybe_vertical(   # the same over-cap rule (PREREG §5 amendment 2026-11-03b)
        chain, structure, config={"convexity_gate": gate}, direction=direction, underlying_price=underlying_price,
        eligibility=eligibility, symbol=sym, per_name_cap=account_equity * per_name_fraction)
    if vwhy is not None:
        return "no_vertical"
    entry_ps = round(vert.net_debit, 2) if vert is not None else structure.entry_premium
    n = equal_weight_contracts(account_equity=account_equity, per_name_fraction=per_name_fraction,
                               entry_premium_per_share=entry_ps)
    if n < 1:
        return "sizing"
    entry_pc = entry_ps * CONTRACT_MULTIPLIER
    state.record_fixed_basket_position(
        conn, run_id=run_id, book=BOOK_BASKET_NOGATE, origin="basket", opened_at=as_of_iso, theme=basket,
        symbol=sym, direction=direction, structure_kind=structure.kind,
        contract_symbol=structure.contract.symbol, expiry=structure.contract.expiry.isoformat(),
        strike=structure.contract.strike, dte=structure.dte, moneyness=structure.moneyness,
        contracts=n, entry_premium_per_contract=entry_pc, total_premium=entry_pc * n, entry_spot=underlying_price,
        short_contract_symbol=(vert.short.symbol if vert is not None else None),
        short_strike=(vert.short.strike if vert is not None else None),
    )
    return "booked"


def _intrinsic_value(kind: str, strike: float, underlying_price: float | None) -> float:
    """Per-share intrinsic at expiry. Local (not imported) to keep this module broker-import-free."""
    if underlying_price is None:
        return 0.0
    return max(0.0, underlying_price - strike) if kind == "C" else max(0.0, strike - underlying_price)


def mark_fixed_basket_positions(
    *, conn, clock: Clock, quote_provider: QuoteProvider, config: dict, underlying_price_of=None,
    book: str | None = None, mark_only: bool = False, mark_only_cause: str = "market closed",
    settler: corporate_actions.Settler | None = None,
) -> FixedBasketMonitorResult:
    """Mark + apply the SAME deterministic exits (profit-take / time-stop / expiry) as the real/shadow
    monitors (identical `convexity_exits` thresholds, so exits cannot drift). Always books in-DB at the
    mark/intrinsic — there is no broker. `book=None` marks every no-gate book.

    ``mark_only`` (#477; PREREG_FIXED_BASKET_NULL conformance note 2026-11-18): the real monitor's own #451 decision,
    passed by the orchestrator — on a closed-market tick 3A/3B mark and settle expiry, but a triggered profit-take or
    time-stop is left open (counted as deferred) for the next open-market tick. ``mark_only_cause`` is what each
    deferral logs as the reason, the real book's own (#563; ``orchestrator.MarketRead.mark_only_cause``).

    A profit-take needs a sellable bid (#537, ``mark_bound.sellable_bid``: bid ≥ ``convexity_exits.min_close_bid``):
    one triggered on an unsellable quote is not booked that tick (counted ``pt_unsellable_bid``, row left open) — the
    real book's own rule, so a null book never books a profit-take the real book could not sell.

    ``settler`` (#586): as ``shadow_book.mark_shadow_positions`` — a row on a corporate-action register name past its
    delisting date settles first at the deal consideration; one whose value cannot be read stays open."""
    exits = config.get("convexity_exits", {})
    profit_mult = float(exits.get("profit_take_multiple", 10.0))
    time_stop_dte = int(exits.get("time_stop_dte", 21))
    min_close_bid = min_close_bid_of(config)
    now = clock.now()
    today = et_date(now)  # the ET trading date, not the UTC date (#480)
    as_of_iso = now.isoformat()
    res = FixedBasketMonitorResult()
    marker = BoundedMarker(quote_provider, underlying_price_of, book=f"3A/3B({book or 'all'})")   # #533
    history = mark_history.MarkRecorder(conn, book=None, as_of=as_of_iso, quote_provider=quote_provider,
                                        marker=marker)   # #593: each row's own book; telemetry only, never raises

    for pos in state.open_fixed_basket_positions(conn, book):
        pid = int(pos["id"])
        kind = pos["structure_kind"]
        contracts = int(pos["contracts"])
        entry_pc = float(pos["entry_premium_per_contract"])
        total_premium = float(pos["total_premium"])
        expiry = _parse_date(pos["expiry"])
        dte = (expiry - today).days if expiry else None

        # Corporate action (#586): a name delisted through an acquisition settles at the deal consideration.
        ca = corporate_actions.settle_null_row(conn, pos, table="fixed_basket_positions", settler=settler,
                                               booked_at=as_of_iso, label=f"3A/3B({pos['book']})")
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

        if expiry is not None and today >= expiry:
            if corporate_actions.holds_expiry(settler):   # #586: a broken register must not turn a settlement into expiry
                res.expiry_held += 1
                continue
            try:
                up = underlying_price_of(pos["symbol"]) if underlying_price_of else None
            except Exception as e:  # noqa: BLE001 — #440: per-POSITION, like the mark below; never an invented close
                log.warning("3A/3B expiry price lookup failed for %s (%s) — left open, retried next cycle: %s",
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

        try:
            mid = marker.mark(pos)   # rejected above its no-arbitrage bound (#533)
        except Exception as e:  # noqa: BLE001 — per-POSITION fail-soft: one unquotable row (the
            # 2026-07-06 CDE2 adjusted-class defect) must not abort the pass tail or page every L2.
            log.warning("3A/3B mark failed for %s (%s): %s", pos["symbol"],
                        pos["contract_symbol"], e)
            res.unmarked += 1
            continue
        if mid is None:
            res.unmarked += 1
            continue
        state.mark_fixed_basket_position(conn, pid, mark=mid, as_of=as_of_iso)
        res.marked += 1
        history.record(pos, mid)   # #593

        if entry_pc > 0 and mid * CONTRACT_MULTIPLIER >= profit_mult * entry_pc:
            # #537: an unsellable bid → not acted on this tick
            if not sellable_bid(pos, quote_provider, book=f"3A/3B({pos['book']})", mid=mid, min_close_bid=min_close_bid):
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
                "open (fix corporate_actions.json)", "No-gate(3A/3B)", settler.register_error, res.expiry_held)
    return res


def _defer(res, pos, reason: str, cause: str) -> None:
    """Mark-only (#477): a 3A/3B exit that triggers on a closed-market tick waits for an open one (as #451).
    ``cause`` is why the tick is mark-only, as the real book logs it (#558/#563)."""
    res.deferred += 1
    log.info("3A/3B(null) exit deferred #%d %s %s (%s): %s (mark-only) — left open",
             int(pos["id"]), pos["book"], pos["contract_symbol"], reason, cause)


def _close(conn, pid, *, exit_price, entry_pc, contracts, total_premium, reason, as_of) -> None:
    pnl = (exit_price * CONTRACT_MULTIPLIER - entry_pc) * contracts
    mult = (exit_price * CONTRACT_MULTIPLIER * contracts) / total_premium if total_premium > 0 else 0.0
    state.close_fixed_basket_position(conn, pid, exit_price=exit_price, realized_pnl=pnl,
                                      realized_multiple=mult, reason=reason, as_of=as_of)


def tail_report(conn) -> dict[str, dict]:
    """Per-no-gate-book realized-multiple TAIL summaries (reuses `shadow_book.tail_summary`). Keyed
    `nogate_<book>` so the orchestrator can sit them beside the real + shadow tails for the
    `shadow − 3A` (gate) read — forward, never a pass/fail (PREREG §5 / guardrail §6)."""
    report = {f"nogate_{book}": tail_summary(ms)
              for book, ms in state.fixed_basket_realized_multiples(conn).items()}
    # Issue #276: each book again WITHOUT the tagged wrong-side positions ("with / without", never deleted).
    report.update({f"nogate_{book}_in_frame": tail_summary(ms)
                   for book, ms in state.fixed_basket_realized_multiples(conn, in_frame_only=True).items()})
    # #586: each book again WITHOUT the corporate-action settlements (a book with only those reads n=0).
    excl = state.fixed_basket_realized_multiples(conn, without_corporate_action=True)
    report.update({f"nogate_{book}_excl_corporate_action": tail_summary(excl.get(book, []))
                   for book in state.fixed_basket_realized_multiples(conn)})
    return report


def _parse_date(value) -> date | None:
    if not value:
        return None
    try:
        s = str(value)
        return datetime.fromisoformat(s).date() if "T" in s else date.fromisoformat(s)
    except ValueError:
        return None
