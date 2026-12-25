"""#586: positions on names delisted through an acquisition settle at the deal consideration (operator word 2026-12-25,
settlement option A), and an open row unmarked for 3 NYSE trading days is a WARNING in every book.

On main a null-book row on a delisted name (ATKR since 10-19, IRDM since 12-17) stays ``open`` with a frozen mark
until its own expiry closes it as ``expiry``: nothing settles it at the deal, and the only signal was an INFO
listing-guard line. Here:

- the null books (shadow, 3A, 3B) settle such a row at intrinsic against the register's consideration (cash, plus the
  acquirer's close on the delisting date), ``closed_at`` = that date's close, ``marked_at`` = the booking time, exit
  reason ``corporate_action_settlement``; nothing is booked when the value cannot be read;
- the real book flags and pages, never books;
- every read can drop these closes (``without_corporate_action``);
- a stale open row is a WARNING naming the listing guard's reason, and a run note.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime

import pytest
from alpaca.data.enums import Adjustment

import corporate_actions as ca
import dashboard_data as dd
import fixed_basket
import monitor
import orchestrator
import shadow_book
import stale_marks
import state
from clock import FixedClock
from convexity_data import StaticQuoteProvider
from tests.test_fixed_basket import CONFIG as FB_CONFIG
from tests.test_fixed_basket import _insert_fb
from tests.test_shadow_book import CONFIG as SB_CONFIG
from tests.test_shadow_book import _insert_shadow

# Mon 2027-01-04 15:00 UTC (10:00 ET): the first L2 tick after the boundary deploy.
NOW = datetime(2027, 1, 4, 15, 0, tzinfo=UTC)
CLOCK = FixedClock(NOW, market_open=True)
IRDM_CLOSE_AT = "2026-12-17T21:00:00+00:00"          # 16:00 ET on the delisting date (EST)
RKLB_1217 = 56.75                                     # the live bars cache's RKLB close dated 2026-12-17
IRDM_VALUE = 27.0 + 0.4 * RKLB_1217                   # 49.70 per IRDM share

IRDM = ca.Deal(symbol="IRDM", delisting_date=date(2026, 12, 17), cash=27.0, acquirer="RKLB", ratio=0.4,
               source="8-K 0000950103-26-019386")
CASHCO = ca.Deal(symbol="CASH", delisting_date=date(2026, 10, 19), cash=95.0, acquirer=None, ratio=0.0,
                 source="8-K test")
NO_QUOTES = StaticQuoteProvider({})
OPENED = "2026-07-01T00:00:00+00:00"


class Closes:
    """``close_on(symbol, d)`` returning a fixed close, recording every call."""

    def __init__(self, px: float | None = RKLB_1217, exc: Exception | None = None):
        self.px, self.exc, self.calls = px, exc, []

    def __call__(self, symbol, d):
        self.calls.append((symbol, d))
        if self.exc is not None:
            raise self.exc
        return self.px


def _settler(*deals, now=NOW, close_on=None):
    return ca.Settler(register={d.symbol: d for d in deals}, now=now,
                      close_on=Closes() if close_on is None else close_on)


def _shadow(conn, settler, clock=CLOCK):
    return shadow_book.mark_shadow_positions(conn=conn, clock=clock, quote_provider=NO_QUOTES, config=SB_CONFIG,
                                             underlying_price_of=lambda s: None, settler=settler)


def _fb(conn, settler, clock=CLOCK):
    return fixed_basket.mark_fixed_basket_positions(conn=conn, clock=clock, quote_provider=NO_QUOTES,
                                                    config=FB_CONFIG, underlying_price_of=lambda s: None,
                                                    settler=settler)


def _row(conn, table, pid):
    return dict(conn.execute(f"SELECT * FROM {table} WHERE id=?", (pid,)).fetchone())


# ── the null books settle at the deal consideration ──────────────────────────────────────────────────────────────

def test_shadow_mixed_deal_settles_at_cash_plus_acquirer_close_on_the_delisting_date(convexity_db):
    pid = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                         expiry="2027-01-15", entry_pc=100.0, contracts=9)
    closes = Closes()
    res = _shadow(convexity_db, _settler(IRDM, close_on=closes))
    r = _row(convexity_db, "shadow_positions", pid)
    assert res.ca_settled == 1 and res.closed == 1 and res.unmarked == 0
    assert closes.calls == [("RKLB", date(2026, 12, 17))]            # the acquirer, on the delisting date
    assert r["status"] == "closed" and r["exit_reason"] == "corporate_action_settlement"
    assert r["mark"] == pytest.approx(IRDM_VALUE - 40.0)               # 9.70 per share
    assert r["realized_pnl"] == pytest.approx(((IRDM_VALUE - 40.0) * 100 - 100.0) * 9)
    assert r["realized_multiple"] == pytest.approx((IRDM_VALUE - 40.0) * 100 * 9 / 900.0)
    assert r["closed_at"] == IRDM_CLOSE_AT                             # the event's date ...
    assert r["marked_at"] == NOW.isoformat()                           # ... booked late, visibly
    assert res.ca_notes and "booked late" in res.ca_notes[0] and "RKLB 2026-12-17 close 56.75" in res.ca_notes[0]


def test_the_live_atkr_rows_settle_at_zero_against_the_95_cash_price(convexity_db):
    """ATKR C100 (shadow #18, 3A #47, 3B #17) against $95.00 cash on 2026-10-19: worthless, no price read."""
    reg = ca.load_register()
    settler = ca.Settler(register=reg, now=NOW, close_on=Closes(exc=AssertionError("all cash reads no price")))
    s = _insert_shadow(convexity_db, symbol="ATKR", contract="ATKR270115C00100000", strike=100.0,
                       expiry="2027-01-15", entry_pc=222.5, contracts=4)
    b = _insert_fb(convexity_db, symbol="ATKR", total_premium=618.5, strike=100.0, expiry="2027-01-15",
                   book="basket_nogate")
    assert _shadow(convexity_db, settler).ca_settled == 1 and _fb(convexity_db, settler).ca_settled == 1
    for table, pid in (("shadow_positions", s), ("fixed_basket_positions", b)):
        r = _row(convexity_db, table, pid)
        assert (r["status"], r["mark"], r["realized_multiple"], r["closed_at"]) == (
            "closed", 0.0, 0.0, "2026-10-19T20:00:00+00:00")


def test_the_live_irdm_rows_settle_at_zero_out_of_the_money(convexity_db):
    """IRDM C75 (shadow #26, 3A #56) and C55 (3B #27) against $27 + 0.4 × 56.75 = $49.70: worthless, multiple 0."""
    s = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00075000", strike=75.0,
                       expiry="2027-01-15", entry_pc=102.5, contracts=9)
    a = _insert_fb(convexity_db, symbol="IRDM", total_premium=922.5, contracts=9, strike=75.0,
                   expiry="2027-01-15", book="union_nogate")
    b = _insert_fb(convexity_db, symbol="IRDM", total_premium=732.5, strike=55.0, expiry="2027-01-15",
                   book="basket_nogate")
    settler = _settler(IRDM)
    _shadow(convexity_db, settler)
    res = _fb(convexity_db, settler)
    assert res.ca_settled == 2
    for table, pid, premium in (("shadow_positions", s, 922.5), ("fixed_basket_positions", a, 922.5),
                                ("fixed_basket_positions", b, 732.5)):
        r = _row(convexity_db, table, pid)
        assert (r["status"], r["mark"], r["realized_multiple"]) == ("closed", 0.0, 0.0)
        assert r["realized_pnl"] == pytest.approx(-premium)


@pytest.mark.parametrize("kind,strike,value", [("C", 90.0, 5.0), ("C", 100.0, 0.0), ("P", 100.0, 5.0),
                                               ("P", 90.0, 0.0)])
def test_all_cash_deal_calls_and_puts_in_3a_and_3b(convexity_db, kind, strike, value):
    a = _insert_fb(convexity_db, symbol="CASH", total_premium=200.0, strike=strike, kind=kind, book="union_nogate")
    b = _insert_fb(convexity_db, symbol="CASH", total_premium=300.0, strike=strike, kind=kind, book="basket_nogate")
    closes = Closes(exc=AssertionError("an all-cash deal reads no price"))
    res = _fb(convexity_db, _settler(CASHCO, close_on=closes))
    assert res.ca_settled == 2 and closes.calls == []
    for pid, premium in ((a, 200.0), (b, 300.0)):
        r = _row(convexity_db, "fixed_basket_positions", pid)
        assert r["status"] == "closed" and r["mark"] == pytest.approx(value)
        assert r["realized_multiple"] == pytest.approx(value * 100 / premium)
        assert r["closed_at"] == "2026-10-19T20:00:00+00:00"           # 16:00 EDT


def test_a_debit_vertical_settles_at_the_leg_difference_capped_at_the_width(convexity_db):
    capped = state.record_shadow_position(
        convexity_db, run_id=None, origin="hand_seed", opened_at="2026-07-01T00:00:00+00:00", theme="t",
        symbol="IRDM", direction="bullish", structure_kind="C", contract_symbol="IRDM270115C00040000",
        expiry="2027-01-15", strike=40.0, dte=200, moneyness=0.3, contracts=2, entry_premium_per_contract=100.0,
        total_premium=200.0, entry_spot=40.0, short_contract_symbol="IRDM270115C00045000", short_strike=45.0)
    inside = state.record_shadow_position(
        convexity_db, run_id=None, origin="hand_seed", opened_at="2026-07-01T00:00:00+00:00", theme="t",
        symbol="IRDM", direction="bullish", structure_kind="C", contract_symbol="IRDM270115C00045000",
        expiry="2027-01-15", strike=45.0, dte=200, moneyness=0.3, contracts=1, entry_premium_per_contract=100.0,
        total_premium=100.0, entry_spot=40.0, short_contract_symbol="IRDM270115C00060000", short_strike=60.0)
    _shadow(convexity_db, _settler(IRDM))
    assert _row(convexity_db, "shadow_positions", capped)["mark"] == pytest.approx(5.0)              # the width
    assert _row(convexity_db, "shadow_positions", inside)["mark"] == pytest.approx(IRDM_VALUE - 45.0)  # 4.70


def test_settlement_value_floors_at_zero_and_caps_at_the_width():
    row = {"structure_kind": "C", "strike": 40.0, "short_strike": 45.0, "short_contract_symbol": "X"}
    assert ca.settlement_value(row, 30.0) == 0.0 and ca.settlement_value(row, 42.0) == pytest.approx(2.0)
    assert ca.settlement_value(row, 400.0) == pytest.approx(5.0)
    assert ca.settlement_value({"structure_kind": "P", "strike": 50.0}, 49.70) == pytest.approx(0.30)


# ── fail-closed: nothing guessed, nothing partial ────────────────────────────────────────────────────────────────

def test_no_register_entry_leaves_the_row_open_and_unsettled(convexity_db):
    pid = _insert_shadow(convexity_db, symbol="ATKR", contract="ATKR270115C00100000", strike=100.0,
                         expiry="2027-01-15")
    res = _shadow(convexity_db, _settler(IRDM))
    r = _row(convexity_db, "shadow_positions", pid)
    assert res.ca_settled == 0 and res.unmarked == 1 and r["status"] == "open" and r["exit_reason"] is None


def test_an_acquirer_price_that_cannot_be_read_books_nothing_and_warns(convexity_db, caplog):
    s = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                       expiry="2027-01-15")
    a = _insert_fb(convexity_db, symbol="IRDM", total_premium=200.0, strike=40.0, expiry="2027-01-15")
    closes = Closes(exc=LookupError("no RKLB daily bar dated 2026-12-17"))
    settler = _settler(IRDM, close_on=closes)
    with caplog.at_level(logging.WARNING):
        rs, rf = _shadow(convexity_db, settler), _fb(convexity_db, settler)
    assert (rs.ca_unsettled, rf.ca_unsettled, rs.ca_settled, rf.ca_settled) == (1, 1, 0, 0)
    assert len(closes.calls) == 1                                       # one dead read per deal per cycle
    for table, pid in (("shadow_positions", s), ("fixed_basket_positions", a)):
        r = _row(convexity_db, table, pid)
        assert (r["status"], r["mark"], r["realized_pnl"], r["exit_reason"], r["closed_at"]) == (
            "open", None, None, None, None)
    assert sum("left OPEN" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING) == 2
    assert "UNSETTLED" in rs.ca_notes[0]


@pytest.mark.parametrize("px", [0.0, -1.0, float("inf"), float("nan")])
def test_a_non_positive_or_non_finite_acquirer_close_is_not_a_price(convexity_db, px):
    pid = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                         expiry="2027-01-15")
    res = _shadow(convexity_db, _settler(IRDM, close_on=Closes(px=px)))
    assert res.ca_unsettled == 1 and _row(convexity_db, "shadow_positions", pid)["status"] == "open"


def test_no_bars_reader_leaves_a_mixed_deal_open(convexity_db):
    pid = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                         expiry="2027-01-15")
    settler = ca.Settler(register={"IRDM": IRDM}, now=NOW, close_on=None)
    assert _shadow(convexity_db, settler).ca_unsettled == 1
    assert _row(convexity_db, "shadow_positions", pid)["status"] == "open"


# ── idempotence ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_rerunning_the_cycle_never_double_books_and_never_touches_a_closed_or_voided_row(convexity_db):
    s = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                       expiry="2027-01-15")
    v = _insert_fb(convexity_db, symbol="IRDM", total_premium=200.0, strike=40.0, expiry="2027-01-15")
    convexity_db.execute("UPDATE fixed_basket_positions SET status='voided', exit_reason='x' WHERE id=?", (v,))
    convexity_db.commit()
    first = _shadow(convexity_db, _settler(IRDM))
    before = _row(convexity_db, "shadow_positions", s)
    later = FixedClock(datetime(2027, 1, 5, 15, 0, tzinfo=UTC), market_open=True)
    second = _shadow(convexity_db, _settler(IRDM, now=later.now()), clock=later)
    assert (first.ca_settled, second.ca_settled) == (1, 0)
    assert _row(convexity_db, "shadow_positions", s) == before
    assert _fb(convexity_db, _settler(IRDM)).ca_settled == 0
    assert _row(convexity_db, "fixed_basket_positions", v)["status"] == "voided"
    # the guarded UPDATE itself refuses a row that is no longer open
    assert state.settle_null_position(convexity_db, "shadow_positions", s, exit_price=9.0, realized_pnl=1.0,
                                      realized_multiple=9.0, reason="x", closed_at="c", booked_at="b") == 0
    assert _row(convexity_db, "shadow_positions", s) == before
    with pytest.raises(ValueError):
        state.settle_null_position(convexity_db, "convexity_positions", s, exit_price=0.0, realized_pnl=0.0,
                                   realized_multiple=0.0, reason="x", closed_at="c", booked_at="b")


def test_a_settlement_writes_no_mark_history(convexity_db):
    _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0, expiry="2027-01-15")
    _shadow(convexity_db, _settler(IRDM))
    assert convexity_db.execute("SELECT COUNT(*) FROM position_marks").fetchone()[0] == 0


# ── lookahead probes ─────────────────────────────────────────────────────────────────────────────────────────────

def test_a_future_dated_register_entry_settles_nothing(convexity_db):
    pid = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                         expiry="2027-01-15")
    future = ca.Deal(symbol="IRDM", delisting_date=date(2027, 1, 8), cash=27.0, acquirer="RKLB", ratio=0.4,
                     source="x")
    closes = Closes()
    res = _shadow(convexity_db, _settler(future, close_on=closes))
    assert res.ca_settled == 0 and closes.calls == [] and _row(convexity_db, "shadow_positions", pid)["status"] == "open"
    # on the delisting day itself, before its close: still nothing (the close has not happened)
    noon = datetime(2026, 12, 17, 17, 0, tzinfo=UTC)
    assert _settler(IRDM, now=noon).due({"symbol": "IRDM", "expiry": "2027-01-15", "opened_at": OPENED}) is None
    assert _settler(IRDM, now=datetime(2026, 12, 17, 21, 0, tzinfo=UTC)).due(
        {"symbol": "IRDM", "expiry": "2027-01-15", "opened_at": OPENED}) == IRDM


def test_a_position_that_expired_before_the_delisting_is_left_to_its_expiry_path():
    assert _settler(IRDM).due({"symbol": "IRDM", "expiry": "2026-12-11", "opened_at": OPENED}) is None
    assert _settler(IRDM).due({"symbol": "IRDM", "expiry": "2026-12-17", "opened_at": OPENED}) == IRDM


class _Bars:
    """``AlpacaClient.get_stock_bars`` double: the BarSet's ``.data`` mapping, daily bars stamped at 05:00 UTC (EST
    midnight), as the live cache stores them. It returns whatever it holds, including bars past ``end``, so the
    reader's own filter is what is tested."""

    def __init__(self, closes: dict[str, float]):
        self.closes, self.requests = closes, []

    def get_stock_bars(self, symbol, start, end=None, **kw):
        self.requests.append((symbol, start, end, kw))
        rows = [{"timestamp": datetime.fromisoformat(f"{d}T05:00:00+00:00"), "open": px, "high": px, "low": px,
                 "close": px, "volume": 1.0} for d, px in sorted(self.closes.items())]

        class BarSet:
            data = {symbol: rows}
        return BarSet()


def test_bars_reader_takes_the_close_dated_the_delisting_date_and_never_a_later_bar():
    client = _Bars({"2026-12-16": 53.79, "2026-12-17": RKLB_1217, "2026-12-18": 59.93})
    close_on = ca.bars_close_on(client, feed="sip")
    assert close_on("RKLB", date(2026, 12, 17)) == RKLB_1217
    _sym, _start, end, kw = client.requests[0]
    # the close that printed that day (RAW), never a later split/dividend-adjusted restatement (PIT)
    assert end == datetime(2026, 12, 17, 21, 0, tzinfo=UTC) and kw == {"feed": "sip", "adjustment": Adjustment.RAW}
    # the delisting date's bar missing: a later (or earlier) bar is never substituted
    with pytest.raises(LookupError):
        ca.bars_close_on(_Bars({"2026-12-16": 53.79, "2026-12-18": 59.93}))("RKLB", date(2026, 12, 17))


# ── the real book: flagged and paged, never booked ───────────────────────────────────────────────────────────────

def test_real_position_on_a_delisted_name_is_flagged_and_paged_never_booked(convexity_db, monkeypatch):
    sent = []
    import notify

    monkeypatch.setattr(notify, "send", lambda title, msg, **kw: sent.append((title, msg)) or True)
    pid = state.record_convexity_position(
        convexity_db, run_id=None, opened_at="2026-07-01T00:00:00+00:00", theme="t", symbol="IRDM",
        direction="bullish", structure_kind="C", contract_symbol="IRDM270115C00040000", expiry="2027-01-15",
        strike=40.0, dte=200, moneyness=0.3, contracts=1, entry_premium_per_contract=100.0, total_premium=100.0)
    for _ in range(2):   # two ticks the same ET day: one page
        res = monitor.monitor_positions(conn=convexity_db, clock=CLOCK, quote_provider=NO_QUOTES, config=SB_CONFIG,
                                        underlying_price_of=lambda s: None, settler=_settler(IRDM))
        assert res.ca_flagged == 1 and res.closed == 0 and res.unmarked == 0
    r = _row(convexity_db, "convexity_positions", pid)
    assert (r["status"], r["mark"], r["realized_pnl"], r["exit_reason"]) == ("open", None, None, None)
    assert [t for t, _ in sent] == [monitor.CORPORATE_ACTION_PAGE]
    assert json.loads(r["rationale"])["paged"][monitor.CORPORATE_ACTION_PAGE] == "2027-01-04"


# ── the readers: with and without ────────────────────────────────────────────────────────────────────────────────

def test_every_null_read_can_drop_the_corporate_action_closes(convexity_db):
    settled = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                             expiry="2027-01-15")
    other = _insert_shadow(convexity_db, symbol="FCX", contract="FCX261218C00080000")
    _insert_fb(convexity_db, symbol="IRDM", total_premium=200.0, strike=40.0, expiry="2027-01-15")
    _shadow(convexity_db, _settler(IRDM))
    _fb(convexity_db, _settler(IRDM))
    state.close_shadow_position(convexity_db, other, exit_price=0.0, realized_pnl=-600.0, realized_multiple=0.0,
                                reason="expiry", as_of=NOW.isoformat())
    assert sum(map(len, state.shadow_realized_multiples(convexity_db).values())) == 2
    assert sum(map(len, state.shadow_realized_multiples(convexity_db, without_corporate_action=True).values())) == 1
    assert state.fixed_basket_realized_multiples(convexity_db, without_corporate_action=True) == {}
    tails = shadow_book.tail_report(convexity_db)
    assert tails["shadow_all"]["n"] == 2 and tails["shadow_all_excl_corporate_action"]["n"] == 1
    assert fixed_basket.tail_report(convexity_db)["nogate_union_nogate_excl_corporate_action"]["n"] == 0
    cis = dd.performance_panel(convexity_db)["p95_ci"]
    assert cis["shadow_all_excl_corporate_action"]["n"] == 1 and cis["nogate_union_nogate_excl_corporate_action"]["n"] == 0
    detail = dd.t4_scoreboard(convexity_db, {})["conditions"][1]["detail"]
    assert "shadow=2, 3A=1; excl. corporate-action settlements: shadow=1, 3A=0" in detail
    assert _row(convexity_db, "shadow_positions", settled)["exit_reason"] == ca.EXIT_REASON


# ── stale marks (part D): NYSE trading days, the listing guard's reason ──────────────────────────────────────────

def _mark_at(conn, table, pid, iso):
    conn.execute(f"UPDATE {table} SET mark=0.5, marked_at=? WHERE id=?", (iso, pid))
    conn.commit()


def test_stale_counting_is_in_nyse_trading_days_across_the_christmas_holiday(convexity_db):
    pid = _insert_shadow(convexity_db, symbol="FCX")
    _mark_at(convexity_db, "shadow_positions", pid, "2026-12-23T20:30:00+00:00")   # Wed
    # Thu 12-24 (half day) and Mon 12-28 are sessions; Fri 12-25 and the weekend are not: 2 trading days, 5 calendar
    assert stale_marks.stale_rows(convexity_db, date(2026, 12, 28)) == []
    rows = stale_marks.stale_rows(convexity_db, date(2026, 12, 29))
    assert [(r.book, r.id, r.trading_days) for r in rows] == [("shadow", pid, 3)]


def test_every_book_is_checked_and_a_never_marked_row_counts_from_its_open(convexity_db):
    real = state.record_convexity_position(
        convexity_db, run_id=None, opened_at="2026-12-01T00:00:00+00:00", theme="t", symbol="PL",
        direction="bullish", structure_kind="C", contract_symbol="PL270115C00020000", expiry="2027-01-15",
        strike=20.0, dte=40, moneyness=0.3, contracts=1, entry_premium_per_contract=100.0, total_premium=100.0)
    convexity_db.execute("UPDATE convexity_positions SET status='open' WHERE id=?", (real,))
    convexity_db.commit()
    a = _insert_fb(convexity_db, symbol="IRDM", total_premium=200.0, book="union_nogate")
    b = _insert_fb(convexity_db, symbol="IRDM", total_premium=200.0, book="basket_nogate")
    for pid in (a, b):
        _mark_at(convexity_db, "fixed_basket_positions", pid, "2026-12-17T14:30:15+00:00")
    rows = stale_marks.stale_rows(convexity_db, date(2027, 1, 4))
    assert {(r.book, r.id) for r in rows} == {("real", real), ("3A", a), ("3B", b)}


def test_the_stale_warning_names_the_row_the_listing_guard_reason_and_the_register(convexity_db, caplog):
    run_id = state.record_run(convexity_db, mode="PAPER", equity=1.0, note="paper cycle")
    guard = ("listing_guard: checked=48 delisting=2 deal=2 venue=2 err=0 no_cik=0 venue_err=0 budget_skipped=0 "
             "window=deal365d/delist90d paged=0 register_needed=ATKR hits=ATKR(null) "
             "delisting:15-12G@2026-10-29,deal:DEFM14A@2026-09-09,venue:status=inactive tradable=False@2026-12-18; "
             "IRDM(null) delisting:25-NSE@2026-12-17,deal:DEFM14A@2026-08-26,venue:status=inactive "
             "tradable=False@2026-12-18")
    state.append_run_note(convexity_db, run_id, guard)
    atkr = _insert_shadow(convexity_db, symbol="ATKR", contract="ATKR270115C00100000")
    _mark_at(convexity_db, "shadow_positions", atkr, "2026-10-19T14:00:02+00:00")
    tick = state.record_run(convexity_db, mode="PAPER", equity=1.0, note="paper cycle")
    with caplog.at_level(logging.WARNING, logger="stale_marks"):
        rows = stale_marks.report(convexity_db, now=NOW, run_id=tick, settler=_settler(IRDM))
    assert len(rows) == 1
    msg = next(r.getMessage() for r in caplog.records if "STALE MARK" in r.getMessage())
    assert f"shadow #{atkr} ATKR ATKR270115C00100000 last marked 2026-10-19" in msg
    assert "delisting:15-12G@2026-10-29" in msg and "register: no entry" in msg
    assert any(r.getMessage().startswith("Stale marks: n=1 (real=0 shadow=1 3A=0 3B=0)") for r in caplog.records)
    note = convexity_db.execute("SELECT note FROM runs WHERE id=?", (tick,)).fetchone()["note"]
    assert "stale_marks: 1 >= 3td" in note and "ATKR" in note and "no register entry" in note


def test_a_fresh_book_logs_zero_at_info_and_writes_no_note(convexity_db, caplog):
    pid = _insert_shadow(convexity_db, symbol="FCX")
    _mark_at(convexity_db, "shadow_positions", pid, NOW.isoformat())
    run_id = state.record_run(convexity_db, mode="PAPER", equity=1.0, note="paper cycle")
    with caplog.at_level(logging.INFO, logger="stale_marks"):
        assert stale_marks.report(convexity_db, now=NOW, run_id=run_id) == []
    assert any(r.levelno == logging.INFO and r.getMessage().startswith("Stale marks: n=0") for r in caplog.records)
    assert "stale_marks" not in convexity_db.execute("SELECT note FROM runs WHERE id=?", (run_id,)).fetchone()["note"]


# ── the register and the wiring ──────────────────────────────────────────────────────────────────────────────────

def test_the_shipped_register_holds_irdm_and_atkr_as_filed():
    reg = ca.load_register()
    assert set(reg) == {"IRDM", "ATKR"}
    d = reg["IRDM"]
    assert (d.delisting_date, d.cash, d.acquirer, d.ratio) == (date(2026, 12, 17), 27.0, "RKLB", 0.4)
    assert "0000950103-26-019386" in d.source and "0001354457-26-001208" in d.source
    a = reg["ATKR"]   # all cash, Prysmian; Closing Date 2026-10-19 (halted before that day's open)
    assert (a.delisting_date, a.cash, a.acquirer, a.ratio) == (date(2026, 10, 19), 95.0, None, 0.0)
    assert "0001666138-26-000041" in a.source and "0000876661-26-000843" in a.source


def _deal(**kw):
    e = {"symbol": "X", "delisting_date": "2026-10-19", "cash_per_share": 10.0, "source": "s"}
    e.update(kw)
    return json.dumps({"deals": [{k: v for k, v in e.items() if v is not ...}]})


@pytest.mark.parametrize("body", [
    _deal(delisting_date="2028-01-03"),                       # a Monday, but past the calendar's 2026–2027 table
    _deal(extra="x"),                                         # an unknown key (a typo'd field is never ignored)
    '{"deals": [], "dels": []}',                              # an unknown top-level key
    _deal(cash_per_share=float("nan")), _deal(cash_per_share=float("inf")),
    _deal(cash_per_share=0.0),                                # all cash of nothing
    _deal(cash_per_share=-1.0), _deal(cash_per_share=True), _deal(cash_per_share="95"),
    _deal(acquirer_shares_per_share=0.4),                     # a ratio without an acquirer
    _deal(acquirer="RKLB"),                                   # an acquirer without a ratio
    _deal(acquirer="RKLB", acquirer_shares_per_share=True),
    _deal(acquirer="RKLB", acquirer_shares_per_share=float("inf")),
    _deal(acquirer="X", acquirer_shares_per_share=0.4),       # the acquirer is the symbol itself
    _deal(delisting_date="2026-10-18"),                       # a Sunday
    _deal(delisting_date="2026-12-25"),                       # a holiday
    _deal(source=""),
])
def test_register_validation_rejects_every_bad_entry(tmp_path, body):
    p = tmp_path / "corporate_actions.json"
    p.write_text(body)
    with pytest.raises(ca.CorporateActionRegisterError):
        ca.load_register(p)


def test_register_validation_accepts_an_all_stock_deal(tmp_path):
    p = tmp_path / "corporate_actions.json"
    p.write_text(_deal(cash_per_share=0.0, acquirer="rklb", acquirer_shares_per_share=0.4, record="r",
                       entered="2026-12-25"))
    assert ca.load_register(p)["X"] == ca.Deal("X", date(2026, 10, 19), 0.0, "RKLB", 0.4, "s")


@pytest.mark.parametrize("body", ["", "[]", '{"deals": [{"symbol": "X"}]}',
                                  '{"deals": [{"symbol": "X", "delisting_date": "2026-01-02", "cash_per_share": 1, '
                                  '"acquirer": "Y", "source": "s"}]}',
                                  '{"deals": [{"symbol": "X", "delisting_date": "2026-01-02", "cash_per_share": 1, '
                                  '"source": "s"}, {"symbol": "x", "delisting_date": "2026-01-02", '
                                  '"cash_per_share": 1, "source": "s"}]}'])
def test_a_malformed_register_raises_never_reads_as_empty(tmp_path, body):
    p = tmp_path / "corporate_actions.json"
    p.write_text(body)
    with pytest.raises(ca.CorporateActionRegisterError):
        ca.load_register(p)


def test_an_unreadable_register_settles_nothing_and_says_so(convexity_db, monkeypatch, caplog):
    monkeypatch.setattr(ca, "DEFAULT_PATH", ca.DEFAULT_PATH.with_name("missing_corporate_actions.json"))
    run_id = state.record_run(convexity_db, mode="PAPER", equity=1.0, note="paper cycle")
    with caplog.at_level(logging.WARNING):
        settler = orchestrator._corporate_action_settler(convexity_db, {}, client=None, now=NOW, run_id=run_id)
    assert settler.register == {} and "missing_corporate_actions.json" in settler.register_error
    assert "register UNREADABLE" in convexity_db.execute("SELECT note FROM runs WHERE id=?",
                                                         (run_id,)).fetchone()["note"]


def test_the_orchestrator_hands_one_settler_to_every_book(monkeypatch):
    seen: dict[str, object] = {}

    def spy(name, real):
        def wrapped(*a, **kw):
            seen[name] = kw.get("settler", "MISSING")
            return real(*a, **kw)
        return wrapped

    monkeypatch.setattr(orchestrator, "monitor_positions", spy("real", orchestrator.monitor_positions))
    monkeypatch.setattr(shadow_book, "mark_shadow_positions", spy("shadow", shadow_book.mark_shadow_positions))
    monkeypatch.setattr(fixed_basket, "mark_fixed_basket_positions",
                        spy("fixed_basket", fixed_basket.mark_fixed_basket_positions))
    assert orchestrator.run_once(demo=True) == 0
    assert set(seen) == {"real", "shadow", "fixed_basket"}
    assert isinstance(seen["real"], ca.Settler) and seen["real"] is seen["shadow"] is seen["fixed_basket"]


# ── #599 review: overlapping runs, an unreadable register, the opened-after rule, a half-vertical ────────────────

AFTER_EXPIRY = FixedClock(datetime(2027, 1, 20, 15, 0, tzinfo=UTC), market_open=True)   # Wed, past 01-15 expiry


def _broken():
    return ca.Settler(register={}, now=AFTER_EXPIRY.now(), close_on=None, register_error="JSONDecodeError: line 3")


@pytest.mark.parametrize("book", ["shadow", "fb"])
def test_a_stale_snapshot_never_closes_a_settled_row_a_second_time(convexity_db, monkeypatch, book):
    """Two overlapping runs: the second holds a snapshot taken before the first settled the row. Its guarded UPDATE
    touches nothing, and the pass must not fall through to expiry (whose write is not guarded)."""
    if book == "shadow":
        pid = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                             expiry="2027-01-15")
        table, lister, run = "shadow_positions", "open_shadow_positions", _shadow
    else:
        pid = _insert_fb(convexity_db, symbol="IRDM", total_premium=200.0, strike=40.0, expiry="2027-01-15")
        table, lister, run = "fixed_basket_positions", "open_fixed_basket_positions", _fb
    snapshot = list(getattr(state, lister)(convexity_db))
    assert run(convexity_db, _settler(IRDM)).ca_settled == 1
    before = _row(convexity_db, table, pid)
    monkeypatch.setattr(state, lister, lambda conn, *a, **kw: snapshot)
    res = run(convexity_db, _settler(IRDM, now=AFTER_EXPIRY.now()), clock=AFTER_EXPIRY)
    assert (res.ca_settled, res.closed, res.expired) == (0, 0, 0)
    assert _row(convexity_db, table, pid) == before                  # still the settlement, not 'expiry'


def test_an_unreadable_register_holds_every_null_expiry_and_says_so_once_per_pass(convexity_db, caplog):
    s = _insert_shadow(convexity_db, symbol="ATKR", contract="ATKR270115C00100000", strike=100.0,
                       expiry="2027-01-15")
    other = _insert_shadow(convexity_db, symbol="FCX", contract="FCX270115C00080000", expiry="2027-01-15")
    f = _insert_fb(convexity_db, symbol="ATKR", total_premium=200.0, strike=100.0, expiry="2027-01-15")
    with caplog.at_level(logging.WARNING):
        rs = _shadow(convexity_db, _broken(), clock=AFTER_EXPIRY)
        rf = _fb(convexity_db, _broken(), clock=AFTER_EXPIRY)
    assert (rs.expired, rs.closed, rf.expired, rf.closed) == (0, 0, 0, 0)
    for table, pid in (("shadow_positions", s), ("shadow_positions", other), ("fixed_basket_positions", f)):
        r = _row(convexity_db, table, pid)
        assert (r["status"], r["exit_reason"]) == ("open", None)
    held = [r.getMessage() for r in caplog.records if "register unreadable" in r.getMessage()]
    assert len(held) == 2 and all("JSONDecodeError: line 3" in m for m in held)
    # a healthy register (production always passes a Settler): the held expiries go through, as on main; they book
    # as `expiry` at the release time, valued against the latest close then
    healthy = ca.Settler(register={}, now=AFTER_EXPIRY.now())
    assert _shadow(convexity_db, healthy, clock=AFTER_EXPIRY).expired == 2
    assert _fb(convexity_db, healthy, clock=AFTER_EXPIRY).expired == 1
    r = _row(convexity_db, "shadow_positions", s)
    assert (r["status"], r["exit_reason"], r["closed_at"]) == ("closed", "expiry", AFTER_EXPIRY.now().isoformat())


def test_an_unreadable_register_leaves_the_real_book_exactly_as_main(convexity_db):
    pid = state.record_convexity_position(
        convexity_db, run_id=None, opened_at=OPENED, theme="t", symbol="ATKR", direction="bullish",
        structure_kind="C", contract_symbol="ATKR270115C00100000", expiry="2027-01-15", strike=100.0, dte=200,
        moneyness=0.3, contracts=1, entry_premium_per_contract=100.0, total_premium=100.0)
    convexity_db.execute("UPDATE convexity_positions SET status='open' WHERE id=?", (pid,))
    convexity_db.commit()
    res = monitor.monitor_positions(conn=convexity_db, clock=AFTER_EXPIRY, quote_provider=NO_QUOTES,
                                    config=SB_CONFIG, underlying_price_of=lambda s: 90.0, settler=_broken())
    r = _row(convexity_db, "convexity_positions", pid)
    assert res.ca_flagged == 0 and (r["status"], r["exit_reason"]) == ("closed", "expiry")


def test_a_row_opened_after_the_delisting_never_settles(convexity_db, caplog):
    pid = state.record_shadow_position(
        convexity_db, run_id=None, origin="hand_seed", opened_at="2026-12-18T15:00:00+00:00", theme="t",
        symbol="IRDM", direction="bullish", structure_kind="C", contract_symbol="IRDM270115C00040000",
        expiry="2027-01-15", strike=40.0, dte=30, moneyness=0.3, contracts=1, entry_premium_per_contract=100.0,
        total_premium=100.0, entry_spot=40.0)
    with caplog.at_level(logging.WARNING):
        res = _shadow(convexity_db, _settler(IRDM))
    assert (res.ca_settled, res.ca_unsettled) == (0, 1)
    assert _row(convexity_db, "shadow_positions", pid)["status"] == "open"
    assert any("opened after" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    # at or before the delisting close it is due; an unreadable opened_at is never due
    s = _settler(IRDM)
    assert s.due({"symbol": "IRDM", "expiry": "2027-01-15", "opened_at": "2026-12-17T21:00:00+00:00"}) == IRDM
    assert s.due({"symbol": "IRDM", "expiry": "2027-01-15", "opened_at": "2026-12-17T21:00:01+00:00"}) is None
    assert s.due({"symbol": "IRDM", "expiry": "2027-01-15", "opened_at": None}) is None


@pytest.mark.parametrize("short_strike,short_symbol", [(45.0, None), (None, "IRDM270115C00045000")])
def test_a_half_described_vertical_is_never_valued_as_a_naked_long(convexity_db, caplog, short_strike, short_symbol):
    row = {"structure_kind": "C", "strike": 40.0, "short_strike": short_strike, "short_contract_symbol": short_symbol}
    with pytest.raises(ValueError):
        ca.settlement_value(row, IRDM_VALUE)
    pid = state.record_shadow_position(
        convexity_db, run_id=None, origin="hand_seed", opened_at=OPENED, theme="t", symbol="IRDM",
        direction="bullish", structure_kind="C", contract_symbol="IRDM270115C00040000", expiry="2027-01-15",
        strike=40.0, dte=200, moneyness=0.3, contracts=1, entry_premium_per_contract=100.0, total_premium=100.0,
        entry_spot=40.0)
    convexity_db.execute("UPDATE shadow_positions SET short_strike=?, short_contract_symbol=? WHERE id=?",
                         (short_strike, short_symbol, pid))   # a half-written row (the writer itself never makes one)
    convexity_db.commit()
    with caplog.at_level(logging.WARNING):
        res = _shadow(convexity_db, _settler(IRDM))
    assert (res.ca_settled, res.ca_unsettled) == (0, 1)
    assert _row(convexity_db, "shadow_positions", pid)["status"] == "open"


def test_an_unsettled_row_past_its_expiry_stays_open(convexity_db):
    pid = _insert_shadow(convexity_db, symbol="IRDM", contract="IRDM270115C00040000", strike=40.0,
                         expiry="2027-01-15")
    res = _shadow(convexity_db, _settler(IRDM, now=AFTER_EXPIRY.now(), close_on=Closes(exc=LookupError("x"))),
                  clock=AFTER_EXPIRY)
    r = _row(convexity_db, "shadow_positions", pid)
    assert (res.ca_unsettled, res.expired, r["status"], r["exit_reason"]) == (1, 0, "open", None)


def test_the_orchestrator_wires_a_raw_bars_reader_for_a_live_client(convexity_db):
    client = _Bars({"2026-12-16": 53.79, "2026-12-17": RKLB_1217})
    settler = orchestrator._corporate_action_settler(convexity_db, {"data_feed": {"equity_bars": "sip"}},
                                                     client=client, now=NOW, run_id=None)
    assert settler.register_error is None and settler.close_on("RKLB", date(2026, 12, 17)) == RKLB_1217
    assert client.requests[0][3]["adjustment"] == Adjustment.RAW


def test_the_corporate_action_run_note_is_written_and_only_when_there_is_one(convexity_db):
    run_id = state.record_run(convexity_db, mode="PAPER", equity=1.0, note="paper cycle")
    orchestrator._note_corporate_actions(convexity_db, run_id, [])
    assert "corporate_action" not in convexity_db.execute("SELECT note FROM runs WHERE id=?", (run_id,)).fetchone()[0]
    orchestrator._note_corporate_actions(convexity_db, run_id, ["shadow #1 X", "3A/3B #2 Y"])
    assert "corporate_action: shadow #1 X; 3A/3B #2 Y" in convexity_db.execute(
        "SELECT note FROM runs WHERE id=?", (run_id,)).fetchone()[0]


def test_the_orchestrator_reports_stale_marks_every_cycle(monkeypatch):
    calls = []
    real = stale_marks.report
    monkeypatch.setattr(stale_marks, "report", lambda *a, **kw: calls.append(kw) or real(*a, **kw))
    assert orchestrator.run_once(demo=True) == 0
    assert len(calls) == 1 and isinstance(calls[0]["settler"], ca.Settler)


def test_stale_rows_skip_closed_rows(convexity_db):
    pid = _insert_shadow(convexity_db, symbol="FCX")
    _mark_at(convexity_db, "shadow_positions", pid, "2026-10-01T20:00:00+00:00")
    assert len(stale_marks.stale_rows(convexity_db, date(2027, 1, 4))) == 1
    convexity_db.execute("UPDATE shadow_positions SET status='closed' WHERE id=?", (pid,))
    convexity_db.commit()
    assert stale_marks.stale_rows(convexity_db, date(2027, 1, 4)) == []


def test_session_close_honours_the_early_close():
    assert ca.session_close_utc(date(2026, 11, 27)) == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)   # 13:00 EST
    assert ca.session_close_utc(date(2026, 10, 19)) == datetime(2026, 10, 19, 20, 0, tzinfo=UTC)   # 16:00 EDT


# ── #599 delta review ────────────────────────────────────────────────────────────────────────────────────────────

def test_an_unsettled_fixed_basket_row_past_its_expiry_stays_open(convexity_db):
    pid = _insert_fb(convexity_db, symbol="IRDM", total_premium=200.0, strike=40.0, expiry="2027-01-15")
    res = _fb(convexity_db, _settler(IRDM, now=AFTER_EXPIRY.now(), close_on=Closes(exc=LookupError("x"))),
              clock=AFTER_EXPIRY)
    r = _row(convexity_db, "fixed_basket_positions", pid)
    assert (res.ca_unsettled, res.expired, r["status"], r["exit_reason"]) == (1, 0, "open", None)


def test_a_reader_that_cannot_be_built_leaves_the_register_readable(convexity_db, caplog):
    with caplog.at_level(logging.WARNING):
        settler = orchestrator._corporate_action_settler(convexity_db, {"data_feed": {"equity_bars": "bogus"}},
                                                         client=_Bars({}), now=NOW, run_id=None)
    assert settler.register_error is None and settler.close_on is None and set(settler.register) == {"IRDM", "ATKR"}
    assert any("reader unavailable" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    assert not ca.holds_expiry(settler)


def test_a_stale_row_under_an_unreadable_register_says_unreadable(convexity_db, caplog):
    pid = _insert_shadow(convexity_db, symbol="ATKR", contract="ATKR270115C00100000")
    _mark_at(convexity_db, "shadow_positions", pid, "2026-10-19T14:00:02+00:00")
    tick = state.record_run(convexity_db, mode="PAPER", equity=1.0, note="paper cycle")
    broken = ca.Settler(register={}, now=NOW, register_error="JSONDecodeError: x")
    with caplog.at_level(logging.WARNING, logger="stale_marks"):
        stale_marks.report(convexity_db, now=NOW, run_id=tick, settler=broken)
    assert any("register: UNREADABLE" in r.getMessage() for r in caplog.records)
    note = convexity_db.execute("SELECT note FROM runs WHERE id=?", (tick,)).fetchone()["note"]
    assert "register UNREADABLE" in note and "no register entry" not in note


def test_a_real_row_opened_after_the_delisting_is_flagged_and_warned_never_booked(convexity_db, monkeypatch, caplog):
    sent = []
    import notify

    monkeypatch.setattr(notify, "send", lambda title, msg, **kw: sent.append((title, msg)) or True)
    pid = state.record_convexity_position(
        convexity_db, run_id=None, opened_at="2026-12-18T15:00:00+00:00", theme="t", symbol="IRDM",
        direction="bullish", structure_kind="C", contract_symbol="IRDM270115C00040000", expiry="2027-01-15",
        strike=40.0, dte=30, moneyness=0.3, contracts=1, entry_premium_per_contract=100.0, total_premium=100.0)
    with caplog.at_level(logging.WARNING):
        res = monitor.monitor_positions(conn=convexity_db, clock=CLOCK, quote_provider=NO_QUOTES, config=SB_CONFIG,
                                        underlying_price_of=lambda s: None, settler=_settler(IRDM))
    r = _row(convexity_db, "convexity_positions", pid)
    assert res.ca_flagged == 1 and (r["status"], r["exit_reason"]) == ("open", None)
    msg = next(m.getMessage() for m in caplog.records if m.levelno == logging.WARNING and "CORPORATE ACTION" in
               m.getMessage())
    assert "IRDM delisted 2026-12-17" in msg and "opened after the delisting close" in msg
    assert [t for t, _ in sent] == [monitor.CORPORATE_ACTION_PAGE]


def _warned(caplog, text):
    return sum(text in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


def test_the_opened_after_warning_is_once_per_et_day_the_note_and_count_every_cycle(convexity_db, caplog):
    state.record_shadow_position(
        convexity_db, run_id=None, origin="hand_seed", opened_at="2026-12-18T15:00:00+00:00", theme="t",
        symbol="IRDM", direction="bullish", structure_kind="C", contract_symbol="IRDM270115C00040000",
        expiry="2027-01-15", strike=40.0, dte=30, moneyness=0.3, contracts=1, entry_premium_per_contract=100.0,
        total_premium=100.0, entry_spot=40.0)
    counts, notes = [], []
    with caplog.at_level(logging.INFO):
        for now in (NOW, NOW.replace(hour=15, minute=30), NOW.replace(day=5)):   # two ticks 01-04, one 01-05
            run_id = state.record_run(convexity_db, mode="PAPER", equity=1.0, note="paper cycle")
            res = _shadow(convexity_db, _settler(IRDM, now=now), clock=FixedClock(now, market_open=True))
            orchestrator._note_corporate_actions(convexity_db, run_id, res.ca_notes)
            counts.append(res.ca_unsettled)
            notes.append(convexity_db.execute("SELECT note FROM runs WHERE id=?", (run_id,)).fetchone()["note"])
    assert counts == [1, 1, 1] and all("UNSETTLED (opened after the delisting close" in n for n in notes)
    assert _warned(caplog, "cannot settle against it") == 2                        # 01-04 once, 01-05 once


def test_the_unreadable_register_warning_is_once_per_et_day_the_note_every_cycle(convexity_db, monkeypatch, caplog):
    monkeypatch.setattr(ca, "DEFAULT_PATH", ca.DEFAULT_PATH.with_name("missing_corporate_actions.json"))
    _insert_shadow(convexity_db, symbol="FCX", contract="FCX270115C00080000", expiry="2027-01-15")
    later = AFTER_EXPIRY.now()
    with caplog.at_level(logging.INFO):
        for now in (later, later.replace(hour=15, minute=30), later.replace(day=21)):
            run_id = state.record_run(convexity_db, mode="PAPER", equity=1.0, note="paper cycle")
            settler = orchestrator._corporate_action_settler(convexity_db, {}, client=None, now=now, run_id=run_id)
            assert _shadow(convexity_db, settler, clock=FixedClock(now, market_open=True)).expiry_held == 1
            assert "register UNREADABLE" in convexity_db.execute("SELECT note FROM runs WHERE id=?",
                                                                 (run_id,)).fetchone()["note"]
    assert _warned(caplog, "nothing settles and the null books hold") == 2   # the orchestrator: 01-20, 01-21 once
    assert _warned(caplog, "expiry close(s) HELD") == 2                   # the pass: likewise
