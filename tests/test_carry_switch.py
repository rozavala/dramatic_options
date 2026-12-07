"""#546 (operator's option A, 2026-12-07): a carried entry may re-select its contract at any walk step, exactly as
before; every re-selection is now recorded (``rationale.carry.switched_from``: the previous attempt's, or the L1's,
contract / qty / limit) and logged once. Nothing about WHICH contract is chosen, its size or its limit changes."""
from __future__ import annotations

import json
import logging
from datetime import date

import pytest

import carry
import paper_loop
from clock import FixedClock
from convexity_data import SyntheticChainProvider, _synth_contract
from monitor import reconcile_pending
from tests.test_carry import CFG, Venue, _l1_entry, _tick, _utc
from themes import Theme


@pytest.fixture
def env(convexity_db, monkeypatch):
    """As tests/test_carry.py: no KILL, pages captured."""
    from pathlib import Path

    import notify
    import risk
    monkeypatch.delenv("KILL", raising=False)
    monkeypatch.setattr(risk, "KILL_FILE", Path("/nonexistent/KILL"))
    pages: list[tuple] = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: pages.append(a))
    return convexity_db, Venue(), pages


def _rat(row) -> dict:
    return json.loads(row["rationale"])


def _switch_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("carry switch")]


def _attempts(conn, l1_id) -> list:
    rows = conn.execute("SELECT * FROM convexity_positions WHERE id > ? ORDER BY id", (l1_id,)).fetchall()
    return [r for r in rows if (_rat(r).get("carry") or {}).get("of") == l1_id]


# ── the synthetic chain: its expiry moves with the date, so the next session's step 0 re-selects ─────────────────

def test_a_step_0_contract_that_differs_from_the_l1_records_switched_from_and_logs_once(env, caplog):
    conn, venue, _ = env
    caplog.set_level(logging.INFO, logger="paper_loop")
    l1 = _l1_entry(conn, venue)
    _tick(conn, venue, "2026-01-02T16:00:05-05:00", market_open=False, entries_ok=False)
    assert _tick(conn, venue, "2026-01-05T10:00:05-05:00") == 1
    (a0,) = _attempts(conn, l1["id"])
    assert a0["contract_symbol"] != l1["contract_symbol"]          # re-selected on the moved chain (as before)
    sw = _rat(a0)["carry"]["switched_from"]
    assert sw["id"] == l1["id"] and sw["contract"] == l1["contract_symbol"] and sw["qty"] == l1["contracts"]
    assert sw["limit"] == pytest.approx(l1["entry_premium_per_contract"] / 100.0)
    assert sw["limit"] == venue.submitted[0]["limit"]               # the L1's submitted limit
    assert sw["reason"] == "re-selection (expiry)" and "short" not in sw
    (line,) = _switch_lines(caplog)
    assert line.startswith(f"carry switch #{l1['id']} step 0: {l1['contract_symbol']} ")
    assert f"→ {a0['contract_symbol']} " in line and "re-selection (expiry)" in line


def test_a_step_on_the_same_contract_as_the_previous_attempt_records_nothing(env, caplog):
    conn, venue, _ = env
    caplog.set_level(logging.INFO, logger="paper_loop")
    l1 = _l1_entry(conn, venue)
    _tick(conn, venue, "2026-01-02T16:00:05-05:00", market_open=False, entries_ok=False)
    _tick(conn, venue, "2026-01-05T10:00:05-05:00")
    assert _tick(conn, venue, "2026-01-05T11:00:05-05:00") == 1                # step 1, same day ⇒ same chain
    a0, a1 = _attempts(conn, l1["id"])
    assert a1["contract_symbol"] == a0["contract_symbol"]
    assert "switched_from" not in _rat(a1)["carry"]
    assert _rat(a1)["carry"]["step"] == 1
    assert len(_switch_lines(caplog)) == 1                                       # step 0's switch only


# ── the SMCI 11-23 shape: L1 May-27 C27 → step 0 Sep-27 C33 → step 1 Sep-27 C30 ────────────────────────────────

class Scripted(SyntheticChainProvider):
    """The synthetic chain with its OTM call wing replaced by one scripted contract (expiry, strike, mid)."""

    def __init__(self, *, as_of: date, wing: tuple[date, float, float]):
        super().__init__(as_of=as_of)
        self.wing = wing

    def chain(self, symbol):
        exp, k, mid = self.wing
        rows = [c for c in super().chain(symbol) if not (c.kind == "C" and c.strike > self.underlying_price(symbol) * 1.1)]
        c = _synth_contract(symbol, exp, "C", k, 0.45)
        return rows + [type(c)(symbol=c.symbol, expiry=exp, kind="C", strike=k, bid=round(mid * 0.98, 2),
                               ask=round(mid * 1.02, 2), iv=0.45, oi=500, delta=None)]


L1_WING = (date(2027, 5, 21), 62.0, 3.95)       # 182d at the L1 (11-20), 179d at the carry (11-23): under the floor
STEP0_WING = (date(2027, 9, 17), 66.0, 5.97)
STEP1_WING = (date(2027, 9, 17), 60.0, 6.40)


def _smci(conn, venue, *, prior=None, monkeypatch=None):
    """Run the SMCI shape end to end; ``prior`` replaces ``carry._prior`` (None = the real one)."""
    if prior is not None:
        monkeypatch.setattr(carry, "_prior", prior)
    clock = FixedClock(_utc("2026-11-20T15:45:00-05:00"))
    res = paper_loop.run_paper_cycle(config=CFG, conn=conn, clock=clock, broker=venue, run_id=None,
                                     provider=Scripted(as_of=clock.now().date(), wing=L1_WING),
                                     themes=[Theme("ai-servers", "SMCI", "bullish", "racks")])
    assert res.opened == 1
    l1 = conn.execute("SELECT * FROM convexity_positions ORDER BY id DESC LIMIT 1").fetchone()
    reconcile_pending(conn=conn, broker=venue, clock=FixedClock(_utc("2026-11-20T16:00:05-05:00")), config=CFG)
    for at, wing in (("2026-11-23T10:00:05-05:00", STEP0_WING), ("2026-11-23T11:30:05-05:00", STEP1_WING)):
        clock = FixedClock(_utc(at))
        reconcile_pending(conn=conn, broker=venue, clock=clock, config=CFG)
        assert carry.work_carried(conn, config=CFG, clock=clock, provider=Scripted(as_of=clock.now().date(), wing=wing),
                                  broker=venue, run_id=None, market_open=True, entries_ok=True) == 1
    return l1


def test_a_two_switch_carry_records_each_switch_against_its_predecessor(env, caplog):
    conn, venue, _ = env
    caplog.set_level(logging.INFO, logger="paper_loop")
    l1 = _smci(conn, venue)
    a0, a1 = _attempts(conn, l1["id"])
    assert (l1["contract_symbol"], a0["contract_symbol"], a1["contract_symbol"]) == (
        "SMCI270521C00062000", "SMCI270917C00066000", "SMCI270917C00060000")
    assert (l1["contracts"], a0["contracts"], a1["contracts"]) == (2, 1, 1)   # the pricier contract fits once
    s0, s1 = _rat(a0)["carry"]["switched_from"], _rat(a1)["carry"]["switched_from"]
    assert s0 == {"id": l1["id"], "contract": "SMCI270521C00062000", "qty": 2,
                  "limit": venue.submitted[0]["limit"], "reason": "tenor floor: 179d < 180d"}
    assert s1 == {"id": a0["id"], "contract": "SMCI270917C00066000", "qty": 1,
                  "limit": _rat(a0)["carry"]["limit"], "reason": "re-selection (strike)"}
    assert s1["limit"] == venue.submitted[1]["limit"]
    lines = _switch_lines(caplog)
    assert len(lines) == 2
    assert lines[0].startswith(f"carry switch #{l1['id']} step 0: SMCI270521C00062000 2x@")
    assert "→ SMCI270917C00066000 1x@" in lines[0] and "(tenor floor: 179d < 180d)" in lines[0]
    assert lines[1].startswith(f"carry switch #{l1['id']} step 1: SMCI270917C00066000 1x@")
    assert "→ SMCI270917C00060000 1x@" in lines[1] and "(re-selection (strike))" in lines[1]


def _trade_record(conn, venue) -> tuple:
    """Everything the trade path decides: the orders sent, every eval decision, every row minus the switch record."""
    rows = []
    for r in conn.execute("SELECT * FROM convexity_positions ORDER BY id").fetchall():
        d = dict(r)
        rat = json.loads(d.pop("rationale"))
        (rat.get("carry") or {}).pop("switched_from", None)
        rows.append((d, rat))
    evals = [tuple(e) for e in conn.execute("SELECT symbol, decision, position_id, iv_rv, otm_skew FROM convexity_eval "
                                            "ORDER BY id")]
    return venue.submitted, venue.cancelled, evals, rows


def test_selection_size_limit_and_decision_are_identical_with_or_without_the_switch_record(
        convexity_db, tmp_path, monkeypatch):
    """The record is additive: a run with ``prev`` withheld (main's behaviour, no ``prev`` key at all) sends the same
    orders, records the same decisions and writes the same rows, byte for byte, except ``carry.switched_from``."""
    import sqlite3

    import notify
    import risk
    monkeypatch.delenv("KILL", raising=False)
    monkeypatch.setattr(risk, "KILL_FILE", tmp_path / "nonexistent-KILL")
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    conn_b = sqlite3.connect(tmp_path / "b.db")   # the same (empty, migrated) schema for the second run
    convexity_db.commit()
    convexity_db.backup(conn_b)
    conn_b.row_factory = sqlite3.Row

    va = Venue()
    _smci(convexity_db, va)
    with_record = _trade_record(convexity_db, va)

    seen = []
    real_run = paper_loop.run_paper_cycle

    def no_prev(**kw):   # main: the walk dict carries no "prev"
        for w in (kw.get("walk") or {}).values():
            seen.append(w.pop("prev", "absent"))
        return real_run(**kw)
    monkeypatch.setattr(paper_loop, "run_paper_cycle", no_prev)
    vb = Venue()
    _smci(conn_b, vb)
    without = _trade_record(conn_b, vb)

    assert len(seen) == 2 and all(isinstance(p, dict) for p in seen)   # both steps did carry a prev in the first run
    assert with_record == without
    assert [(s["contract"], s["qty"], s["limit"]) for s in va.submitted] == [
        ("SMCI270521C00062000", 2, 3.95), ("SMCI270917C00066000", 1, 5.97),
        ("SMCI270917C00060000", 1, round(6.40 + (6.53 - 6.40) / 3, 2))]
    assert "switched_from" in json.dumps([json.loads(r["rationale"]) for r in convexity_db.execute(
        "SELECT rationale FROM convexity_positions")])
    assert "switched_from" not in json.dumps([json.loads(r["rationale"]) for r in conn_b.execute(
        "SELECT rationale FROM convexity_positions")])


def test_an_unreadable_previous_row_or_a_bad_prev_never_blocks_the_attempt(env, monkeypatch, caplog):
    conn, venue, _ = env
    caplog.set_level(logging.INFO, logger="paper_loop")
    l1 = _l1_entry(conn, venue)
    _tick(conn, venue, "2026-01-02T16:00:05-05:00", market_open=False, entries_ok=False)
    real = carry._prior
    monkeypatch.setattr(carry, "_prior", lambda intent, attempts: {"contract": "GONE", "expiry": "not-a-date",
                                                                   "qty": None, "limit": None, "id": None})
    assert _tick(conn, venue, "2026-01-05T10:00:05-05:00") == 1                 # still placed
    (a0,) = _attempts(conn, l1["id"])
    assert _rat(a0)["carry"]["switched_from"]["reason"] == "re-selection"        # an unknown expiry: the plain label
    monkeypatch.setattr(carry, "_prior", real)
    assert carry._prior({"id": 9}, [{"id": 1}]) is None                           # a row it can't read: None, no raise
    assert paper_loop._carry_switch({"contract": "X", "expiry": "2027-01-01"}, "Y", None, None, date(2026, 1, 1),
                                    gate=None) is None                           # a broken input: None, no raise


def test_a_vertical_short_leg_switch_is_recorded():
    sw = paper_loop._carry_switch({"id": 5, "contract": "L", "short": "S1", "qty": 1, "limit": 2.0,
                                   "expiry": "2027-06-18"}, "L", "S2", date(2027, 6, 18), date(2026, 12, 1), {})
    assert sw == {"id": 5, "contract": "L", "qty": 1, "limit": 2.0, "short": "S1", "reason": "re-selection (short leg)"}
    assert paper_loop._carry_switch({"id": 5, "contract": "L", "short": "S1", "qty": 1, "limit": 2.0,
                                     "expiry": "2027-06-18"}, "L", "S1", date(2027, 6, 18), date(2026, 12, 1), {}) is None
    assert paper_loop._carry_switch(None, "L", None, date(2027, 6, 18), date(2026, 12, 1), {}) is None


def test_a_later_switch_is_recorded_against_the_latest_attempt_not_the_first(env):
    conn, venue, _ = env
    l1 = _smci(conn, venue)
    clock = FixedClock(_utc("2026-11-23T12:30:05-05:00"))                       # step 2: back to the C66
    reconcile_pending(conn=conn, broker=venue, clock=clock, config=CFG)
    assert carry.work_carried(conn, config=CFG, clock=clock, provider=Scripted(as_of=clock.now().date(), wing=STEP0_WING),
                              broker=venue, run_id=None, market_open=True, entries_ok=True) == 1
    a0, a1, a2 = _attempts(conn, l1["id"])
    s2 = _rat(a2)["carry"]["switched_from"]
    assert (s2["id"], s2["contract"], s2["limit"]) == (a1["id"], "SMCI270917C00060000", _rat(a1)["carry"]["limit"])
    assert a2["contract_symbol"] == a0["contract_symbol"]
