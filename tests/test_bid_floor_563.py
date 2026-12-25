"""#563: one sellability test on every exit path, a monitor pass one bad bid value cannot abort, honest null-book logs.

1. ``monitor._exit_position`` and ``_exit_vertical`` (the real-submit exits) carried their own inline copies of the
   bid-floor test. They agree with ``mark_bound.bid_clears_floor`` on every bid ``AlpacaQuoteProvider`` returns (None
   or a finite number ≥ 0), but ``_exit_vertical``'s negated form let a NaN long-leg bid through, so a vertical
   time-stop submitted a spread close at a NaN limit. Both now go through ``bid_clears_floor``, which NaN never clears.
2. ``mark_bound.sellable_bid`` converted the bid (``float``) outside its error handling, so a non-numeric bid on a
   profit-take raised out of ``monitor_positions`` (the real book and every null book). The conversion is inside the
   guard now: a bid that cannot be read as a number is not sellable (fail-closed for an exit), logged, never raised.
3. The null books' deferral log said "market closed" on a tick whose market read FAILED (#558). They now log the real
   book's own cause (``MarketRead.mark_only_cause``), passed by the orchestrator. Log text only.

The production provider turns a NaN or negative bid into None, so 1 and 2 are reachable only through another provider.
"""

from __future__ import annotations

import logging
import math

import pytest

import fixed_basket
import mark_bound
import monitor
import orchestrator
import shadow_book
from broker import Fill
from convexity_data import StaticQuoteProvider
from mark_bound import bid_clears_floor, sellable_bid
from tests.test_fixed_basket import _insert_fb
from tests.test_monitor import _FakeBroker
from tests.test_sellable_bid_profit_take import (
    CFG,
    CLOCK,
    ENTRY_PC,
    NEAR,
    SELLABLE,
    C,
    _open_real,
    _qp,
    _real_tick,
    _shadow,
    _shadow_tick,
)
from tests.test_shadow_book import _insert_shadow

SHORT = "FCX261218C00060000"
NEAR_SHORT = "FCX260610C00060000"
NEAR_LONG = "FCX260610C00055000"


class _Bids(StaticQuoteProvider):
    """Mids from a map; bids from a map whose values can be anything a third-party provider might hand back."""

    def __init__(self, mids, bids):
        super().__init__(mids)
        self._raw_bids = bids

    def option_bid(self, contract_symbol):
        return self._raw_bids.get(contract_symbol)


class _SpreadBroker(_FakeBroker):
    def __init__(self):
        super().__init__()
        self.spreads: list[dict] = []

    def submit_spread(self, **kw):
        self.spreads.append(kw)
        return Fill(True, 0.0, 1, "submitted (resting)", order_id="sp-1", pending=True)


# ── 1. both real exit paths use the one test ───────────────────────────────────────────────────────────────────────

def test_bid_clears_floor_never_clears_nan_and_matches_the_inline_forms_on_provider_bids():
    assert not bid_clears_floor(float("nan"), 0.05) and not bid_clears_floor(float("nan"), 0.0)
    for b in (None, 0, 0.0, 0.04, 0.049999999999999996, 0.05, 0.05000000000000001, 1, 4.0, math.inf):
        for floor in (0.0, 0.01, 0.05, 0.10):
            assert bid_clears_floor(b, floor) == (b is not None and b >= floor) == (not (b is None or b < floor))


def test_a_nan_long_leg_bid_never_submits_a_vertical_close(convexity_db):
    # A vertical in its time-stop window, real submit, long-leg bid NaN. On main ``long_bid < floor`` is False for NaN,
    # so the close went out with limit_price = round(NaN − short ask, 2) = NaN. Now it is unsellable: orphaned (§3c).
    pid = _open_real(convexity_db, expiry=NEAR, short=NEAR_SHORT)
    convexity_db.execute("UPDATE convexity_positions SET contract_symbol=? WHERE id=?", (NEAR_LONG, pid))
    qp = _Bids({NEAR_LONG: 0.15, NEAR_SHORT: 0.05}, {NEAR_LONG: float("nan"), NEAR_SHORT: 0.0})
    broker = _SpreadBroker()
    res = _real_tick(convexity_db, qp, broker=broker)
    assert broker.spreads == [], f"a spread close was submitted at {broker.spreads[0]['limit_price']}"
    assert res.orphaned == 1 and res.closing == 0 and res.time_stopped == 0


def test_a_nan_short_leg_ask_never_submits_a_vertical_close(convexity_db, caplog):
    # #564 review F1, reachable through AlpacaQuoteProvider: its option_mid lets a NaN ask through, so the short leg's
    # mid is NaN, its ask 2·NaN − bid is NaN and the natural credit is NaN. ``credit <= 0`` is False for NaN, so on the
    # first #563 commit the close went out at limit_price=nan. A non-finite credit is now refused: orphaned (§3c).
    pid = _open_real(convexity_db, expiry=NEAR, short=NEAR_SHORT)
    convexity_db.execute("UPDATE convexity_positions SET contract_symbol=? WHERE id=?", (NEAR_LONG, pid))
    qp = _qp((0.10, 0.20), contract=NEAR_LONG, **{NEAR_SHORT: (0.0, float("nan"))})
    broker = _SpreadBroker()
    with caplog.at_level(logging.WARNING, logger="monitor"):
        res = _real_tick(convexity_db, qp, broker=broker)
    assert broker.spreads == [], f"a spread close was submitted at {broker.spreads[0]['limit_price']}"
    assert res.orphaned == 1 and res.closing == 0 and res.time_stopped == 0
    assert any("not finite" in r.getMessage() and f"#{pid}" in r.getMessage() for r in caplog.records)


def test_a_nan_single_leg_bid_is_orphaned_as_before(convexity_db):
    # Unchanged by #563 (``nan >= floor`` was already False): pinned so the single-leg path stays fail-closed.
    pid = _open_real(convexity_db, expiry=NEAR)
    convexity_db.execute("UPDATE convexity_positions SET contract_symbol=? WHERE id=?", (NEAR_LONG, pid))
    qp = _Bids({NEAR_LONG: 0.15}, {NEAR_LONG: float("nan")})
    broker = _SpreadBroker()
    res = _real_tick(convexity_db, qp, broker=broker)
    assert broker.sells == [] and res.orphaned == 1 and res.time_stopped == 0


@pytest.mark.parametrize("short", [None, NEAR_SHORT], ids=["single-leg", "vertical"])
def test_both_real_exit_paths_apply_bid_clears_floor(convexity_db, monkeypatch, short):
    # The one definition (#537/#558): the open-market exit reads its floor through mark_bound.bid_clears_floor.
    seen: list = []
    real = mark_bound.bid_clears_floor
    monkeypatch.setattr(monitor, "bid_clears_floor", lambda b, f: seen.append((b, f)) or real(b, f))
    pid = _open_real(convexity_db, expiry=NEAR, short=short)
    convexity_db.execute("UPDATE convexity_positions SET contract_symbol=? WHERE id=?", (NEAR_LONG, pid))
    legs = {NEAR_SHORT: (0.0, 0.1)} if short else {}
    res = _real_tick(convexity_db, _qp((0.10, 0.20), contract=NEAR_LONG, **legs), broker=_SpreadBroker())
    assert (0.10, 0.05) in seen
    assert res.time_stopped == 1 and res.closing == 1


# ── 2. a non-numeric bid is not sellable, and never aborts the pass ────────────────────────────────────────────────

@pytest.mark.parametrize("bad", ["n/a", [1.0], object()], ids=["str", "list", "object"])
def test_sellable_bid_treats_a_non_numeric_bid_as_unsellable_and_logs_it(bad, caplog):
    pos = {"id": 7, "symbol": "FCX", "contract_symbol": C, "short_contract_symbol": None}
    with caplog.at_level(logging.WARNING, logger="mark_bound"):
        ok = sellable_bid(pos, _Bids({C: 5.0}, {C: bad}), book="t", mid=5.0, min_close_bid=0.05)
    assert ok is False
    failed = [r.getMessage() for r in caplog.records if "bid read failed #7" in r.getMessage()]
    assert len(failed) == 1 and repr(bad) in failed[0], failed   # the raw value is named, not just "none" (#564 F5)
    assert any("profit-take NOT acted on #7" in r.getMessage() for r in caplog.records)


def test_a_non_numeric_profit_take_bid_does_not_abort_the_real_monitor_pass(convexity_db):
    # Two triggered profit-takes: the first's bid is junk, the second's is sellable. On main the junk bid raised out of
    # monitor_positions before the second was evaluated.
    junk = _open_real(convexity_db)
    good = _open_real(convexity_db, short=None)
    convexity_db.execute("UPDATE convexity_positions SET contract_symbol=? WHERE id=?", (SHORT, good))
    qp = _Bids({C: 5.0, SHORT: 5.0}, {C: "n/a", SHORT: SELLABLE[0]})
    res = _real_tick(convexity_db, qp, dry_run=True)
    assert res.pt_unsellable_bid == 1 and res.profit_taken == 1
    rows = {r["id"]: r["status"] for r in convexity_db.execute("SELECT id, status FROM convexity_positions")}
    assert rows == {junk: "open", good: "closed"}


def test_a_non_numeric_profit_take_bid_does_not_abort_a_null_book_pass(convexity_db):
    pid = _shadow(convexity_db)
    res = _shadow_tick(convexity_db, _Bids({C: 5.0}, {C: "n/a"}))
    assert res.pt_unsellable_bid == 1 and res.profit_taken == 0
    assert convexity_db.execute("SELECT status FROM shadow_positions WHERE id=?", (pid,)).fetchone()["status"] == "open"


def test_a_non_numeric_profit_take_bid_does_not_abort_a_3a_3b_pass(convexity_db):
    pid = _insert_fb(convexity_db, symbol="FCX", contract=C, total_premium=60.0, contracts=2, strike=55.0)
    res = fixed_basket.mark_fixed_basket_positions(conn=convexity_db, clock=CLOCK, quote_provider=_Bids({C: 5.0}, {C: "n/a"}),
                                                   config=CFG, underlying_price_of=lambda s: 50.0)
    assert res.pt_unsellable_bid == 1 and res.profit_taken == 0
    row = convexity_db.execute("SELECT status FROM fixed_basket_positions WHERE id=?", (pid,)).fetchone()
    assert row["status"] == "open"


# ── 3. the null books log the real cause ───────────────────────────────────────────────────────────────────────────

FAILED = "market-state read FAILED"


def _deferrals(caplog):
    return [r.getMessage() for r in caplog.records if "exit deferred" in r.getMessage()]


@pytest.mark.parametrize("cause", [None, FAILED], ids=["default", "read-failed"])
def test_null_book_deferrals_name_the_mark_only_cause(convexity_db, caplog, cause):
    # Each book holds a triggered profit-take (far expiry, mark 5.00 ≥ 10× 0.30) and a triggered time-stop (9 DTE, mark
    # 0.15, no profit-take): all four deferrals name the cause.
    _shadow(convexity_db)
    _insert_shadow(convexity_db, contract=NEAR_LONG, entry_pc=ENTRY_PC, contracts=2, expiry=NEAR, strike=55.0)
    _insert_fb(convexity_db, symbol="FCX", contract=C, total_premium=60.0, contracts=2, strike=55.0)
    _insert_fb(convexity_db, symbol="FCX", contract=NEAR_LONG, total_premium=60.0, contracts=2, strike=55.0,
               expiry=NEAR)
    kw = {} if cause is None else {"mark_only_cause": cause}
    qp = _qp(SELLABLE, **{NEAR_LONG: (0.10, 0.20)})
    with caplog.at_level(logging.INFO):
        assert _shadow_tick(convexity_db, qp, mark_only=True, **kw).deferred == 2
        assert fixed_basket.mark_fixed_basket_positions(conn=convexity_db, clock=CLOCK, quote_provider=qp, config=CFG,
                                                        underlying_price_of=lambda s: 50.0, mark_only=True,
                                                        **kw).deferred == 2
    want = f": {cause or 'market closed'} (mark-only) — left open"
    msgs = _deferrals(caplog)
    assert len(msgs) == 4 and all(want in m for m in msgs), msgs
    assert [m.split(" exit deferred")[0] for m in msgs] == ["Shadow(null)"] * 2 + ["3A/3B(null)"] * 2
    assert sum("(profit_take_10x)" in m for m in msgs) == 2 and sum("(time_stop_21dte)" in m for m in msgs) == 2


def test_the_orchestrator_passes_the_market_read_cause_to_both_null_books(monkeypatch):
    monkeypatch.delenv("KILL", raising=False)
    seen: dict[str, object] = {}
    real_sb, real_fb = shadow_book.mark_shadow_positions, fixed_basket.mark_fixed_basket_positions

    def _sb(**kw):
        seen["shadow"] = kw.get("mark_only_cause")
        return real_sb(**kw)

    def _fb(**kw):
        seen["fixed_basket"] = kw.get("mark_only_cause")
        return real_fb(**kw)

    monkeypatch.setattr(shadow_book, "mark_shadow_positions", _sb)
    monkeypatch.setattr(fixed_basket, "mark_fixed_basket_positions", _fb)
    monkeypatch.setattr(orchestrator, "_safe_market_open",
                        lambda clock: orchestrator.MarketRead(open=False, error="RuntimeError: clock endpoint down"))
    monkeypatch.setattr(orchestrator, "monitor_mode", lambda **kw: (True, True))
    assert orchestrator.run_once(demo=True) == 0
    assert seen == {"shadow": FAILED, "fixed_basket": FAILED}


def test_no_stamp_moves():
    # #586: + corporate_action_settlement_v1 (the 2027-01-04 boundary)
    assert shadow_book.NULL_EXITS_STAMP == "closed_tick_mark_only_v1+sellable_bid_pt_v1+corporate_action_settlement_v1"
