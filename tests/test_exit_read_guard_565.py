"""#565 (part 1): an exit-path quote read that raises, or a bid that is not a number, leaves THAT row open and the
monitor pass goes on.

``monitor._exit_position`` / ``_exit_vertical`` read the bid (and a vertical's short-leg mid and bid) with no guard, so
one bad read raised out of ``monitor_positions``: every later position went unmarked and unexited, and the orchestrator
skipped the null books and that tick's entries. Now the row is left open (nothing sent, nothing booked, no orphan
tag), counted in ``MonitorResult.read_errors``, logged at WARNING, and the next position is evaluated. Decisions on a
read that succeeds are unchanged. ``AlpacaQuoteProvider`` reads the bid from the chain the mark just cached, so this is
reachable only through another provider.
"""

from __future__ import annotations

import logging

import pytest

from tests.test_bid_floor_563 import NEAR_LONG, NEAR_SHORT, _Bids, _SpreadBroker
from tests.test_sellable_bid_profit_take import CFG, SELLABLE, C, _open_real, _real_tick

TODAY = "2026-06-01"                 # the shared CLOCK's ET date: a row expiring today settles at intrinsic
SECOND = "FCX260610C00056000"        # a second single leg in the time-stop window
EXPIRING = "FCX260601C00050000"      # expires today: settles at intrinsic, no quote read


class _Raising(_Bids):
    """``_Bids``, except ``option_bid`` / ``option_mid`` raise for the contracts named (after ``skip`` good reads)."""

    def __init__(self, mids, bids, *, bid_raises=(), mid_raises=(), skip=0):
        super().__init__(mids, bids)
        self._bid_raises, self._mid_raises, self._skip = set(bid_raises), set(mid_raises), skip
        self.bid_reads: list[str] = []
        self.mid_reads: list[str] = []

    def option_bid(self, contract_symbol):
        self.bid_reads.append(contract_symbol)
        if contract_symbol in self._bid_raises:
            if self.bid_reads.count(contract_symbol) > self._skip:
                raise RuntimeError(f"quote feed down for {contract_symbol}")
        return super().option_bid(contract_symbol)

    def option_mid(self, contract_symbol):
        self.mid_reads.append(contract_symbol)
        if contract_symbol in self._mid_raises and self.mid_reads.count(contract_symbol) > self._skip:
            raise RuntimeError(f"mid feed down for {contract_symbol}")
        return super().option_mid(contract_symbol)


def _set(conn, pid, **cols):
    for k, v in cols.items():
        conn.execute(f"UPDATE convexity_positions SET {k}=? WHERE id=?", (v, pid))


def _three(conn, *, first_short=None):
    """Position 1 (time-stop, its exit read is the bad one), 2 (time-stop, sellable), 3 (expires today)."""
    p1 = _open_real(conn, expiry="2026-06-10", short=first_short)
    _set(conn, p1, contract_symbol=NEAR_LONG)
    p2 = _open_real(conn, expiry="2026-06-10")
    _set(conn, p2, contract_symbol=SECOND)
    p3 = _open_real(conn, expiry=TODAY)
    _set(conn, p3, contract_symbol=EXPIRING)
    return p1, p2, p3


def _status(conn):
    return {r["id"]: (r["status"], r["rationale"]) for r in conn.execute("SELECT id, status, rationale "
                                                                        "FROM convexity_positions")}


def _assert_rest_ran(conn, res, broker, p1, p2, p3, caplog):
    rows = _status(conn)
    assert rows[p1][0] == "open" and "orphaned" not in (rows[p1][1] or "")   # left open, not orphan-tagged
    assert rows[p2][0] == "closing" and rows[p3][0] == "closed"             # the pass went on to 2 and 3
    assert [s["contract"] for s in broker.sells] == [SECOND]                 # nothing sent for position 1
    assert getattr(broker, "spreads", []) == []
    assert res.read_errors == 1 and res.time_stopped == 1 and res.expired == 1 and res.orphaned == 0
    assert res.marked == 2 and res.closing == 1
    warned = [r for r in caplog.records if r.levelno == logging.WARNING and "EXIT READ FAILED" in r.getMessage()]
    assert len(warned) == 1 and f"#{p1} " in warned[0].getMessage()


def test_a_raising_single_leg_bid_leaves_that_row_open_and_the_pass_goes_on(convexity_db, caplog):
    p1, p2, p3 = _three(convexity_db)
    qp = _Raising({NEAR_LONG: 0.15, SECOND: 0.15, EXPIRING: 0.15}, {SECOND: 0.10}, bid_raises={NEAR_LONG})
    broker = _SpreadBroker()
    with caplog.at_level(logging.WARNING, logger="monitor"):
        res = _real_tick(convexity_db, qp, broker=broker)
    _assert_rest_ran(convexity_db, res, broker, p1, p2, p3, caplog)
    assert "quote feed down" in next(r.getMessage() for r in caplog.records if "EXIT READ FAILED" in r.getMessage())


@pytest.mark.parametrize("bad", ["n/a", [0.10], object()], ids=["str", "list", "object"])
def test_a_non_numeric_time_stop_bid_leaves_that_row_open_and_the_pass_goes_on(convexity_db, caplog, bad):
    p1, p2, p3 = _three(convexity_db)
    qp = _Bids({NEAR_LONG: 0.15, SECOND: 0.15, EXPIRING: 0.15}, {NEAR_LONG: bad, SECOND: 0.10})
    broker = _SpreadBroker()
    with caplog.at_level(logging.WARNING, logger="monitor"):
        res = _real_tick(convexity_db, qp, broker=broker)
    _assert_rest_ran(convexity_db, res, broker, p1, p2, p3, caplog)


@pytest.mark.parametrize("leg", ["long_bid", "long_bid_junk", "short_mid", "short_bid", "short_bid_junk"])
def test_a_failed_vertical_leg_read_leaves_that_spread_open_and_the_pass_goes_on(convexity_db, caplog, leg):
    p1, p2, p3 = _three(convexity_db, first_short=NEAR_SHORT)
    mids = {NEAR_LONG: 0.15, NEAR_SHORT: 0.05, SECOND: 0.15, EXPIRING: 0.15}
    bids = {NEAR_LONG: ("n/a" if leg == "long_bid_junk" else 0.10),
            NEAR_SHORT: ("n/a" if leg == "short_bid_junk" else 0.0), SECOND: 0.10}
    raises = {"long_bid": {NEAR_LONG}, "short_bid": {NEAR_SHORT}}.get(leg, set())
    # the short leg's mid is read once by the mark (which must succeed to reach the exit), then again by the exit
    qp = _Raising(mids, bids, bid_raises=raises, mid_raises={NEAR_SHORT} if leg == "short_mid" else (),
                  skip=1 if leg == "short_mid" else 0)
    broker = _SpreadBroker()
    with caplog.at_level(logging.WARNING, logger="monitor"):
        res = _real_tick(convexity_db, qp, broker=broker)
    _assert_rest_ran(convexity_db, res, broker, p1, p2, p3, caplog)


def test_a_profit_take_whose_second_bid_read_raises_is_left_open(convexity_db, caplog):
    # sellable_bid's read succeeds (the trigger is acted on), then the exit's own read raises.
    pid = _open_real(convexity_db)
    qp = _Raising({C: sum(SELLABLE) / 2}, {C: SELLABLE[0]}, bid_raises={C}, skip=1)
    broker = _SpreadBroker()
    with caplog.at_level(logging.WARNING, logger="monitor"):
        res = _real_tick(convexity_db, qp, broker=broker)
    assert qp.bid_reads == [C, C]
    assert broker.sells == [] and res.read_errors == 1 and res.profit_taken == 0 and res.closing == 0
    assert _status(convexity_db)[pid][0] == "open"
    assert any("EXIT READ FAILED" in r.getMessage() and f"#{pid} " in r.getMessage() for r in caplog.records)


def test_a_clean_tick_counts_no_read_errors(convexity_db):
    p1, p2, p3 = _three(convexity_db)
    qp = _Bids({NEAR_LONG: 0.15, SECOND: 0.15, EXPIRING: 0.15}, {NEAR_LONG: 0.10, SECOND: 0.10})
    broker = _SpreadBroker()
    res = _real_tick(convexity_db, qp, broker=broker)
    assert res.read_errors == 0 and res.time_stopped == 2 and res.closing == 2 and res.expired == 1
    assert CFG["convexity_exits"]["min_close_bid"] == 0.05
