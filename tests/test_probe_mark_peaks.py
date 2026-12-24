"""#593: ``scripts/probe_mark_peaks.py`` — per-position peak mark vs realized/current multiple, read-only.

A synthetic DB (the real migrations) holds positions in every book with hand-written ``position_marks`` rows, so each
number below is checkable by hand: entry 0.50/share, a peak of 2.00 (4×) given back to 0.75 (1.5×), and so on.
"""

from __future__ import annotations

import hashlib
import importlib.util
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


def _marks(conn, book, pid, marks) -> None:
    with conn:
        for at, m in marks:
            conn.execute("INSERT INTO position_marks (book, position_id, marked_at, mark, bid, ask) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (book, pid, at, m, m - 0.05, m + 0.05))


@pytest.fixture
def db(convexity_db):
    c = convexity_db
    # real: a $4 put bought at 0.50 → max 8× (bounded); peak 2.00 at IN2 (4×), now 0.75 (1.5×).
    real_put = _pos(c, "real", contract="FCX270618P00004000", kind="P", strike=4.0)
    _marks(c, "real", real_put, [(IN1, 1.0), (IN2, 2.0), (IN3, 0.75)])
    state.mark_convexity_position(c, real_put, mark=0.75, as_of=IN3)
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
    # 3A: a debit vertical 60/64 for 0.50 → width 4 ÷ 0.50 = 8× (bounded).
    v = _pos(c, "union_nogate", contract="FCX270618C00060000", kind="C", strike=60.0,
             short="FCX270618C00064000", short_strike=64.0)
    _marks(c, "union_nogate", v, [(IN1, 0.9), (HOLIDAY, 3.0)])
    # 3B: a position with no recorded marks is not listed; a mark whose position row is missing is skipped.
    _pos(c, "basket_nogate", contract="FCX270618C00070000", kind="C", strike=70.0)
    _marks(c, "basket_nogate", 999, [(IN1, 1.0)])
    return c, {"real_put": real_put, "real_call": real_call, "shadow": sh, "vertical": v}


def _by(rep, book, pid):
    (row,) = [r for r in rep["positions"] if r["book"] == book and r["position_id"] == pid]
    return row


def test_peak_vs_current_and_realized_per_book(db):
    conn, ids = db
    rep = probe.report(conn)
    assert len(rep["positions"]) == 4
    put = _by(rep, "real", ids["real_put"])
    assert (put["entry_premium"], put["peak_mark"], put["peak_marked_at"], put["peak_multiple"]) == (0.5, 2.0, IN2, 4.0)
    assert (put["outcome"], put["outcome_multiple"]) == ("current", 1.5)
    assert (put["max_multiple"], put["bounded"], put["marks"]) == (8.0, True, 3)
    assert (put["peak_bid"], put["peak_ask"]) == (pytest.approx(1.95), pytest.approx(2.05))
    call = _by(rep, "real", ids["real_call"])
    assert (call["peak_multiple"], call["outcome"], call["outcome_multiple"]) == (2.0, "realized", 0.6)
    assert (call["max_multiple"], call["bounded"]) == (None, False)
    sh = _by(rep, "shadow", ids["shadow"])
    assert (sh["peak_marked_at"], sh["outcome_multiple"], sh["max_multiple"], sh["bounded"]) == (IN1, 3.0, 40.0, False)
    v = _by(rep, "union_nogate", ids["vertical"])
    assert (v["max_multiple"], v["bounded"], v["peak_mark"]) == (8.0, True, 3.0)


def test_rth_only_drops_closed_market_marks(db):
    conn, ids = db
    rep = probe.report(conn, rth_only=True)
    call = _by(rep, "real", ids["real_call"])
    assert (call["peak_mark"], call["marks"]) == (0.6, 1)           # the 08:30 ET 1.00 is not a session mark
    v = _by(rep, "union_nogate", ids["vertical"])
    assert (v["peak_mark"], v["marks"]) == (0.9, 1)                 # Christmas is not a session
    assert probe.in_session(IN1) and not probe.in_session(PRE) and not probe.in_session(POST)


def test_one_book_and_the_table_render(db):
    conn, ids = db
    rep = probe.report(conn, book="shadow")
    assert [(r["book"], r["position_id"]) for r in rep["positions"]] == [("shadow", ids["shadow"])]
    text = probe.render(probe.report(conn))
    assert "FCX270618P00004000" in text and "yes" in text and len(text.splitlines()) == 5


def test_a_db_without_the_table_says_so():
    import sqlite3

    rep = probe.report(sqlite3.connect(":memory:"))
    assert rep["positions"] == [] and "migration 0025" in rep["error"]


def test_main_reads_the_db_read_only(db, monkeypatch, capsys, tmp_path):
    conn, _ids = db
    path = Path(conn.execute("PRAGMA database_list").fetchone()["file"])
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setenv("DRAMATIC_DB", str(path))
    assert probe.main(["--json"]) == 0
    assert '"peak_multiple": 4.0' in capsys.readouterr().out
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
