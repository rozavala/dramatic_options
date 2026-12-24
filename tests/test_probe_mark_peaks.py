"""#593: ``scripts/probe_mark_peaks.py`` — per-position peak mark vs realized/current multiple, read-only.

A synthetic DB (the real migrations) holds positions in every book with hand-written ``position_marks`` rows, so each
number below is checkable by hand: entry 0.50/share, a peak of 2.00 (4×) given back to 0.75 (1.5×), and so on.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

import state

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("probe_mark_peaks", ROOT / "scripts" / "probe_mark_peaks.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

# 2026-12-21 is a Monday: 15:00Z = 10:00 ET (in session); 13:30Z = 08:30 ET and 21:30Z = 16:30 ET (closed).
IN1, IN2, IN3 = "2026-12-21T15:00:00+00:00", "2026-12-21T17:00:00+00:00", "2026-12-21T19:00:00+00:00"
PRE, POST = "2026-12-21T13:30:00+00:00", "2026-12-21T21:30:00+00:00"
HOLIDAY = "2026-12-25T16:00:00+00:00"   # Christmas, 11:00 ET: no session


def _pos(conn, book, *, contract, kind, strike, entry_pc=50.0, short=None, short_strike=None) -> int:
    kw = dict(run_id=None, opened_at="2026-12-01T00:00:00+00:00", theme="t", symbol="FCX",
              direction="bearish" if kind == "P" else "bullish", structure_kind=kind, contract_symbol=contract,
              expiry="2027-06-18", strike=strike, dte=180, moneyness=0.2, contracts=2,
              entry_premium_per_contract=entry_pc, total_premium=2 * entry_pc,
              short_contract_symbol=short, short_strike=short_strike)
    if book == "real":
        return state.record_convexity_position(conn, **kw)
    if book == "shadow":
        return state.record_shadow_position(conn, origin="sentinel", entry_spot=40.0, **kw)
    return state.record_fixed_basket_position(conn, book=book, origin="sentinel", entry_spot=40.0, **kw)


CFG = {"min_close_bid": 0.05, "profit_take_multiple": 10.0}   # convexity_exits, as config.json has them


def _marks(conn, book, pid, marks) -> None:
    """``marks``: (marked_at, mark) with a 0.05-wide quote around it, or (marked_at, mark, bid, ask) as recorded."""
    with conn:
        for m in marks:
            at, mark, bid, ask = m if len(m) == 4 else (m[0], m[1], m[1] - 0.05, m[1] + 0.05)
            conn.execute("INSERT INTO position_marks (book, position_id, marked_at, mark, bid, ask) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (book, pid, at, mark, bid, ask))


@pytest.fixture
def db(convexity_db):
    c = convexity_db
    # real: a $4 put bought at 0.50 → max 8× (bounded). IN2 is a 0 / 8 opening quote (mid 4.00 = 8×) nobody could sell;
    # the sellable peak is 2.00 (4×) at IN3; the best bid ever was 1.95 (3.9×); now 0.75 (1.5×).
    real_put = _pos(c, "real", contract="FCX270618P00004000", kind="P", strike=4.0)
    _marks(c, "real", real_put, [(IN1, 1.0), (IN2, 4.0, 0.0, 8.0), (IN3, 2.0), (POST, 0.75)])
    state.mark_convexity_position(c, real_put, mark=0.75, as_of=POST)
    # real: a call, closed: realized_pnl = (0.30·100 − 50)·2 = −40 on 100 → 0.6×; peak 1.00 (2×) at a pre-open tick.
    real_call = _pos(c, "real", contract="FCX270618C00060000", kind="C", strike=60.0)
    _marks(c, "real", real_call, [(IN1, 0.6), (PRE, 1.0)])
    with c:
        c.execute("UPDATE convexity_positions SET status='closed', realized_pnl=-40.0 WHERE id=?", (real_call,))
    # shadow: a $20 put at 0.50 → 40× (not bounded); closed at realized_multiple 3.0.
    sh = _pos(c, "shadow", contract="FCX270618P00020000", kind="P", strike=20.0)
    _marks(c, "shadow", sh, [(IN1, 1.5), (IN2, 1.5)])               # a tie: the FIRST time the peak was reached
    with c:
        c.execute("UPDATE shadow_positions SET status='closed', realized_multiple=3.0 WHERE id=?", (sh,))
    # shadow: the CCJ shape, a $5 put at 0.50 → exactly 10.0×: it CAN reach the profit-take, so it is not bounded.
    ccj = _pos(c, "shadow", contract="FCX270618P00005000", kind="P", strike=5.0)
    _marks(c, "shadow", ccj, [(IN1, 0.6)])
    # 3A: a debit vertical 60/64 for 0.50 → width 4 ÷ 0.50 = 8× (bounded); no bid/ask is recorded for a spread.
    v = _pos(c, "union_nogate", contract="FCX270618C00060000", kind="C", strike=60.0,
             short="FCX270618C00064000", short_strike=64.0)
    _marks(c, "union_nogate", v, [(IN1, 0.9, None, None), (HOLIDAY, 3.0, None, None)])
    # 3B: a position with no recorded marks is not listed; a mark whose position row is missing is skipped.
    _pos(c, "basket_nogate", contract="FCX270618C00070000", kind="C", strike=70.0)
    _marks(c, "basket_nogate", 999, [(IN1, 1.0)])
    return c, {"real_put": real_put, "real_call": real_call, "shadow": sh, "ccj": ccj, "vertical": v}


def _by(rep, book, pid):
    (row,) = [r for r in rep["positions"] if r["book"] == book and r["position_id"] == pid]
    return row


def test_the_headline_peak_is_the_highest_mark_with_a_sellable_bid(db):
    conn, ids = db
    rep = probe.report(conn, **CFG)
    put = _by(rep, "real", ids["real_put"])
    assert (put["peak_mark"], put["peak_marked_at"], put["peak_multiple"]) == (2.0, IN3, 4.0)
    assert (put["peak_bid"], put["peak_ask"]) == (pytest.approx(1.95), pytest.approx(2.05))
    assert (put["mid_peak_mark"], put["mid_peak_marked_at"], put["mid_peak_multiple"]) == (4.0, IN2, 8.0)
    assert put["bid_peak_multiple"] == pytest.approx(3.9) and put["quote_known"] is True
    assert (put["outcome"], put["outcome_multiple"], put["marks"]) == ("current", 1.5, 4)


def test_the_sellable_floor_is_the_configured_min_close_bid(db):
    conn, ids = db
    put = _by(probe.report(conn, min_close_bid=1.0, profit_take_multiple=10.0), "real", ids["real_put"])
    assert put["peak_mark"] == 2.0                                   # bid 1.95 clears 1.0; bid 0.95 at IN1 does not
    put = _by(probe.report(conn, min_close_bid=2.0, profit_take_multiple=10.0), "real", ids["real_put"])
    assert put["peak_mark"] is None and put["mid_peak_mark"] == 4.0  # no bid ever cleared 2.00


def test_a_vertical_shows_quote_unknown_not_a_peak(db):
    conn, ids = db
    rep = probe.report(conn, **CFG)
    v = _by(rep, "union_nogate", ids["vertical"])
    assert (v["quote_known"], v["peak_mark"], v["bid_peak_multiple"]) == (False, None, None)
    assert (v["mid_peak_mark"], v["max_multiple"], v["bounded"]) == (3.0, 8.0, True)
    line = next(ln for ln in probe.render(rep).splitlines() if ln.startswith("union_nogate"))
    assert "quote unknown" in line


def test_bounded_means_strictly_under_the_configured_profit_take(db):
    conn, ids = db
    rep = probe.report(conn, **CFG)
    assert _by(rep, "real", ids["real_put"])["bounded"] is True               # 8×
    ccj = _by(rep, "shadow", ids["ccj"])
    assert (ccj["max_multiple"], ccj["bounded"]) == (10.0, False)              # exactly 10× can reach the take
    assert (_by(rep, "real", ids["real_call"])["bounded"], _by(rep, "shadow", ids["shadow"])["bounded"]) == (False, False)
    rep12 = probe.report(conn, min_close_bid=0.05, profit_take_multiple=12.0)
    assert _by(rep12, "shadow", ids["ccj"])["bounded"] is True                 # read from config, not a constant


def test_realized_and_current_multiples_per_book(db):
    conn, ids = db
    rep = probe.report(conn, **CFG)
    call = _by(rep, "real", ids["real_call"])
    assert (call["peak_multiple"], call["outcome"], call["outcome_multiple"]) == (2.0, "realized", 0.6)
    sh = _by(rep, "shadow", ids["shadow"])
    assert (sh["peak_marked_at"], sh["outcome_multiple"], sh["max_multiple"]) == (IN1, 3.0, 40.0)


def test_rth_only_drops_closed_market_marks(db):
    conn, ids = db
    rep = probe.report(conn, rth_only=True, **CFG)
    call = _by(rep, "real", ids["real_call"])
    assert (call["mid_peak_mark"], call["marks"]) == (0.6, 1)       # the 08:30 ET 1.00 is not a session mark
    v = _by(rep, "union_nogate", ids["vertical"])
    assert (v["mid_peak_mark"], v["marks"]) == (0.9, 1)             # Christmas is not a session


@pytest.mark.parametrize("at, inside", [
    ("2026-12-21T14:29:59+00:00", False), ("2026-12-21T14:30:00+00:00", True),     # 09:30 ET open (EST)
    ("2026-12-21T20:59:59+00:00", True), ("2026-12-21T21:00:00+00:00", False),     # 16:00 ET close
    ("2026-12-24T17:59:59+00:00", True), ("2026-12-24T18:00:00+00:00", False),     # Christmas Eve: 13:00 close
    ("2026-06-01T13:30:00+00:00", True), ("2026-06-01T13:29:59+00:00", False),     # EDT open
    ("2026-12-26T16:00:00+00:00", False), ("not a time", False),                    # Saturday; unparseable
])
def test_in_session_boundaries(at, inside):
    assert probe.in_session(at) is inside


def test_one_book_and_the_table_render(db):
    conn, ids = db
    rep = probe.report(conn, book="shadow", **CFG)
    assert [(r["book"], r["position_id"]) for r in rep["positions"]] == [("shadow", ids["shadow"]),
                                                                          ("shadow", ids["ccj"])]
    text = probe.render(probe.report(conn, **CFG))
    lines = text.splitlines()
    assert len(lines) == 6 and all(h in lines[0] for h in ("bid", "ask", "mid_peak", "bid_x"))
    put = next(ln for ln in lines if "FCX270618P00004000" in ln)
    assert "1.95" in put and "2.05" in put and "yes" in put


def test_a_db_without_the_table_says_so():
    import sqlite3

    rep = probe.report(sqlite3.connect(":memory:"), **CFG)
    assert rep["positions"] == [] and "migration 0025" in rep["error"]


def test_main_reads_the_db_read_only_with_the_configs_floor_and_take(db, monkeypatch, capsys):
    conn, _ids = db
    path = Path(conn.execute("PRAGMA database_list").fetchone()["file"])
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setenv("DRAMATIC_DB", str(path))
    monkeypatch.setattr(probe, "_load_config", lambda: {"convexity_exits": {"min_close_bid": 2.0,
                                                                             "profit_take_multiple": 12.0}})
    assert probe.main(["--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["min_close_bid"], out["profit_take_multiple"]) == (2.0, 12.0)
    put = next(r for r in out["positions"] if r["contract"] == "FCX270618P00004000")
    assert put["peak_mark"] is None and put["mid_peak_multiple"] == 8.0
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
