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
    evals = []
    for e in conn.execute("SELECT * FROM convexity_eval ORDER BY id").fetchall():
        d = dict(e)
        d.pop("created_at", None)   # wall clock
        d["reasons"] = _strip_switch(d["reasons"])
        evals.append(d)
    return venue.submitted, venue.cancelled, evals, rows


def _strip_switch(raw):
    """An eval row's reasons cell without ``selection.carry_switch`` (#546 review F1), restored to the exact shape
    it has without one: the bare list when nothing else was nested, no ``selection`` key when it held nothing else."""
    try:
        v = json.loads(raw)
    except (TypeError, ValueError):
        return raw
    if not isinstance(v, dict) or not isinstance(v.get("selection"), dict):
        return v
    v["selection"].pop("carry_switch", None)
    if not v["selection"]:
        v.pop("selection")
    return v["reasons"] if set(v) == {"reasons"} else v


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


# ── #567 review ─────────────────────────────────────────────────────────────────────────────────────────────────

W_BIG = (date(2027, 9, 17), 60.0, 15.0)     # $1,500 a contract: over the $1,000 per-name cap ⇒ veto-sizing


def _smci_carried(conn, venue, l1_wing=L1_WING):
    clock = FixedClock(_utc("2026-11-20T15:45:00-05:00"))
    assert paper_loop.run_paper_cycle(config=CFG, conn=conn, clock=clock, broker=venue, run_id=None,
                                      provider=Scripted(as_of=clock.now().date(), wing=l1_wing),
                                      themes=[Theme("ai-servers", "SMCI", "bullish", "racks")]).opened == 1
    l1 = conn.execute("SELECT * FROM convexity_positions ORDER BY id DESC LIMIT 1").fetchone()
    reconcile_pending(conn=conn, broker=venue, clock=FixedClock(_utc("2026-11-20T16:00:05-05:00")), config=CFG)
    return l1


def _step(conn, venue, at_et, wing, cfg=CFG, provider=None):
    clock = FixedClock(_utc(at_et))
    reconcile_pending(conn=conn, broker=venue, clock=clock, config=cfg)
    return carry.work_carried(conn, config=cfg, clock=clock, broker=venue, run_id=None, market_open=True,
                              entries_ok=True, provider=provider or Scripted(as_of=clock.now().date(), wing=wing))


def _last_eval(conn, symbol):
    r = conn.execute("SELECT * FROM convexity_eval WHERE symbol = ? ORDER BY id DESC LIMIT 1", (symbol,)).fetchone()
    return r["decision"], json.loads(r["reasons"])


def test_a_re_selection_that_ends_in_a_veto_is_on_file_in_the_eval_row(env, caplog):
    conn, venue, _ = env
    caplog.set_level(logging.INFO)
    l1 = _smci_carried(conn, venue)
    n = len(venue.submitted)
    assert _step(conn, venue, "2026-11-23T10:00:05-05:00", W_BIG) == 0
    assert len(venue.submitted) == n                                              # the veto is unchanged
    assert conn.execute("SELECT exit_reason FROM convexity_positions WHERE id=?",
                        (l1["id"],)).fetchone()[0] == "carry_veto:veto-sizing"
    decision, payload = _last_eval(conn, "SMCI")
    assert decision == "veto-sizing"
    assert payload["selection"]["carry_switch"] == {
        "of": l1["id"], "step": 0, "contract": "SMCI270917C00060000", "short": None,
        "switched_from": {"id": l1["id"], "contract": "SMCI270521C00062000", "qty": 2,
                          "limit": venue.submitted[0]["limit"], "reason": "tenor floor: 179d < 180d"}}
    (line,) = _switch_lines(caplog)
    assert line == (f"carry switch #{l1['id']} step 0: SMCI270521C00062000 2x@3.95 → SMCI270917C00060000 "
                    f"(tenor floor: 179d < 180d) [vetoed: veto-sizing, from #{l1['id']}]")


def test_a_switch_vetoed_before_the_vertical_step_records_the_long_contract_only(env, caplog, monkeypatch):
    conn, venue, _ = env
    caplog.set_level(logging.INFO)
    l1 = _smci_carried(conn, venue)

    class NotCheap:
        cheap, iv_rv_ratio, otm_skew_volpts, reasons, rv, atm_iv, wing_iv = False, 1.5, 2.0, ["iv/rv 1.50"], .5, .6, .6
    monkeypatch.setattr(paper_loop, "is_cheap_convexity", lambda *a, **k: NotCheap())
    _step(conn, venue, "2026-11-23T10:00:05-05:00", STEP0_WING)
    decision, payload = _last_eval(conn, "SMCI")
    sw = payload["selection"]["carry_switch"]
    assert decision == "veto-iv-gate" and sw["contract"] == "SMCI270917C00066000" and "short" not in sw
    assert sw["switched_from"]["id"] == l1["id"]
    assert len(_switch_lines(caplog)) == 1 and "[vetoed: veto-iv-gate" in _switch_lines(caplog)[0]


def test_a_veto_on_the_same_contract_records_and_logs_no_switch(env, caplog, monkeypatch):
    conn, venue, _ = env
    caplog.set_level(logging.INFO)
    _smci_carried(conn, venue, l1_wing=STEP0_WING)                                # in window on both days

    class NotCheap:
        cheap, iv_rv_ratio, otm_skew_volpts, reasons, rv, atm_iv, wing_iv = False, 1.5, 2.0, ["iv/rv 1.50"], .5, .6, .6
    monkeypatch.setattr(paper_loop, "is_cheap_convexity", lambda *a, **k: NotCheap())
    _step(conn, venue, "2026-11-23T10:00:05-05:00", STEP0_WING)
    decision, payload = _last_eval(conn, "SMCI")
    assert decision == "veto-iv-gate" and isinstance(payload, list)              # the bare shape, as before
    assert _switch_lines(caplog) == []


def test_prev_is_the_latest_attempt_even_after_the_venue_ended_it(env):
    conn, venue, _ = env
    l1 = _smci_carried(conn, venue)
    _step(conn, venue, "2026-11-23T10:00:05-05:00", STEP0_WING)
    (a0,) = _attempts(conn, l1["id"])
    venue.orders[a0["order_id"]] = {"state": "canceled"}                         # the venue ends it mid-step
    assert _step(conn, venue, "2026-11-23T10:30:05-05:00", STEP1_WING) == 1     # step 0 placed again, re-selected
    assert conn.execute("SELECT status FROM convexity_positions WHERE id=?", (a0["id"],)).fetchone()[0] == "cancelled"
    a0b = _attempts(conn, l1["id"])[-1]
    assert a0b["id"] != a0["id"] and _rat(a0b)["carry"]["step"] == 0
    assert _rat(a0b)["carry"]["switched_from"]["id"] == a0["id"]                 # the ended attempt, not the L1
    assert _rat(a0b)["carry"]["switched_from"]["contract"] == "SMCI270917C00066000"


def test_the_switch_line_follows_the_submitted_line_and_both_limits_read_2dp(env, caplog):
    conn, venue, _ = env
    caplog.set_level(logging.INFO, logger="paper_loop")
    l1 = _smci(conn, venue)
    msgs = [r.getMessage() for r in caplog.records]
    i = next(i for i, m in enumerate(msgs) if m.startswith("carry switch") and "step 0" in m)
    assert msgs[i - 1].startswith("SUBMITTED #")
    a0 = _attempts(conn, l1["id"])[0]
    assert msgs[i] == (f"carry switch #{l1['id']} step 0: SMCI270521C00062000 2x@3.95 → SMCI270917C00066000 1x@5.97 "
                       f"(tenor floor: 179d < 180d) [attempt #{a0['id']}, from #{l1['id']}]")


def test_switched_from_values_are_plain_and_serializable():
    sw = paper_loop._carry_switch({"id": "7", "contract": "A", "short": "", "qty": "2", "limit": "3.95",
                                   "expiry": "2027-06-18"}, "B", None, date(2027, 6, 18), date(2026, 12, 1), {})
    assert sw == {"id": 7, "contract": "A", "qty": 2, "limit": 3.95, "reason": "re-selection (strike)"}
    assert json.loads(json.dumps(sw)) == sw
    sw = paper_loop._carry_switch({"id": None, "contract": "A", "qty": "two", "limit": object(), "expiry": None},
                                  "B", None, date(2027, 6, 18), date(2026, 12, 1), {})
    assert sw["qty"] is None and sw["limit"] is None and json.dumps(sw)


def test_vertical_to_naked_and_back_are_structure_switches():
    v = {"id": 5, "contract": "L", "short": "S", "qty": 1, "limit": 2.0, "expiry": "2027-06-18"}
    n = {"id": 6, "contract": "L", "qty": 1, "limit": 2.0, "expiry": "2027-06-18"}
    args = (date(2027, 6, 18), date(2026, 12, 1), {})
    assert paper_loop._carry_switch(v, "L", None, *args)["reason"] == "structure: vertical → naked"
    assert paper_loop._carry_switch(n, "L", "S", *args)["reason"] == "structure: naked → vertical"
    assert paper_loop._carry_switch(v, "L", None, *args, short_known=False) is None   # not settled yet: long only


# ── a vertical carry (the over-cap call vertical, #2c) ──────────────────────────────────────────────────────────

import copy  # noqa: E402
from datetime import timedelta  # noqa: E402

from broker import Fill  # noqa: E402
from convexity_gate import Contract  # noqa: E402

VNOW_ET = "2026-11-03T15:45:00-05:00"
VEXP = _utc(VNOW_ET).date() + timedelta(days=270)
VCFG = copy.deepcopy(CFG)
VCFG["convexity_gate"].update({"otm_side_guard": True, "vertical_for_over_cap": {"enabled": True}})


class SpreadVenue(Venue):
    def submit_spread(self, *, long_symbol, short_symbol, qty, action, limit_price, client_order_id=None):
        oid = f"o{len(self.submitted) + 1}"
        self.submitted.append({"oid": oid, "contract": long_symbol, "short": short_symbol, "qty": qty,
                               "limit": round(limit_price, 2), "coid": client_order_id})
        self.orders[oid] = {"state": "new"}
        return Fill(True, float(limit_price), int(qty), "SUBMITTED mleg (resting)", order_id=oid, pending=True)


def _k(k, kind, bid, ask, iv):
    return Contract(symbol=f"BIG{VEXP:%y%m%d}{kind}{int(k * 1000):08d}", expiry=VEXP, kind=kind, strike=k,
                    bid=bid, ask=ask, iv=iv, oi=500)


class OverCap:
    """A $100 name whose 25%-OTM call costs ~$1,400 (over the cap) unless ``long`` says otherwise."""

    def __init__(self, *, long=(13.8, 14.2), shorts=(150, 175)):
        self._rv = SyntheticChainProvider(as_of=_utc(VNOW_ET).date(), profiles={"BIG": (100.0, 0.50, 0.50, 0.52)})
        self.rows = [_k(100, "C", 19.8, 20.2, 0.50), _k(100, "P", 17.8, 18.2, 0.50), _k(125, "C", *long, 0.52)]
        self.rows += [_k(150, "C", 9.0, 9.4, 0.55)] if 150 in shorts else []
        self.rows += [_k(175, "C", 5.6, 6.0, 0.60)] if 175 in shorts else []

    def underlying_price(self, symbol):
        return 100.0

    def closes(self, symbol, *, window):
        return self._rv.closes(symbol, window=window)

    def chain(self, symbol):
        return list(self.rows)


LONG, S150, S175 = (f"BIG{VEXP:%y%m%d}C{k * 1000:08d}" for k in (125, 150, 175))


def _vertical_carry(conn, venue):
    clock = FixedClock(_utc(VNOW_ET))
    assert paper_loop.run_paper_cycle(config=VCFG, conn=conn, clock=clock, provider=OverCap(), broker=venue,
                                      themes=[Theme("t-big", "BIG", "bullish", "x")], run_id=None).opened == 1
    l1 = conn.execute("SELECT * FROM convexity_positions ORDER BY id DESC LIMIT 1").fetchone()
    reconcile_pending(conn=conn, broker=venue, clock=FixedClock(_utc("2026-11-03T16:00:05-05:00")), config=VCFG)
    for at, prov in (("2026-11-04T10:00:05-05:00", OverCap()),                 # the same vertical
                     ("2026-11-04T11:00:05-05:00", OverCap(shorts=(150,))),    # short leg 175 → 150
                     ("2026-11-04T12:00:05-05:00", OverCap(long=(9.6, 10.0))),  # the naked contract fits
                     ("2026-11-04T13:00:05-05:00", OverCap())):                 # a vertical again
        assert _step(conn, venue, at, None, cfg=VCFG, provider=prov) == 1
    return l1


def test_a_vertical_carry_records_short_leg_and_structure_switches(env, caplog):
    conn, venue, _ = env
    venue = SpreadVenue()
    caplog.set_level(logging.INFO, logger="paper_loop")
    l1 = _vertical_carry(conn, venue)
    assert (l1["contract_symbol"], l1["short_contract_symbol"]) == (LONG, S175)
    a0, a1, a2, a3 = _attempts(conn, l1["id"])
    assert "switched_from" not in _rat(a0)["carry"]                               # _prior read the L1's short leg
    s1, s2, s3 = (_rat(a)["carry"]["switched_from"] for a in (a1, a2, a3))
    assert (s1["id"], s1["short"], s1["reason"]) == (a0["id"], S175, "re-selection (short leg)")
    assert a1["short_contract_symbol"] == S150
    assert (s2["id"], s2["short"], s2["reason"]) == (a1["id"], S150, "structure: vertical → naked")
    assert a2["short_contract_symbol"] is None
    assert (s3["id"], "short" in s3, s3["reason"]) == (a2["id"], False, "structure: naked → vertical")
    lines = _switch_lines(caplog)
    assert len(lines) == 3
    assert f": +{LONG}/-{S175} " in lines[0] and f"→ +{LONG}/-{S150} " in lines[0]
    assert f": +{LONG}/-{S150} " in lines[1] and f"→ {LONG} " in lines[1]
    assert f": {LONG} " in lines[2] and f"→ +{LONG}/-{S175} " in lines[2]


def test_a_vertical_carry_trades_identically_with_or_without_the_switch_record(convexity_db, tmp_path, monkeypatch):
    import sqlite3

    import notify
    import risk
    monkeypatch.delenv("KILL", raising=False)
    monkeypatch.setattr(risk, "KILL_FILE", tmp_path / "nonexistent-KILL")
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    conn_b = sqlite3.connect(tmp_path / "b.db")
    convexity_db.commit()
    convexity_db.backup(conn_b)
    conn_b.row_factory = sqlite3.Row

    va = SpreadVenue()
    _vertical_carry(convexity_db, va)
    with_record = _trade_record(convexity_db, va)
    real_run = paper_loop.run_paper_cycle

    def no_prev(**kw):
        for w in (kw.get("walk") or {}).values():
            w.pop("prev", None)
        return real_run(**kw)
    monkeypatch.setattr(paper_loop, "run_paper_cycle", no_prev)
    vb = SpreadVenue()
    _vertical_carry(conn_b, vb)
    assert with_record == _trade_record(conn_b, vb)
    assert [s.get("short") for s in va.submitted] == [S175, S175, S150, None, S175]


def test_the_switch_line_reads_2dp_whatever_the_stored_limits():
    line = paper_loop.switch_line(14, 1, {"id": 15, "contract": "A", "qty": 1, "limit": 5.969999,
                                          "reason": "re-selection (strike)"}, "B", "S", 1, 6.4333333, "attempt #16")
    assert line == "carry switch #14 step 1: A 1x@5.97 → +B/-S 1x@6.43 (re-selection (strike)) [attempt #16, from #15]"


def test_a_vetoed_step_logs_only_its_own_switch(caplog):
    caplog.set_level(logging.INFO, logger="carry")
    sw = {"of": 14, "step": 0, "contract": "B", "switched_from": {"id": 14, "contract": "A", "qty": 2, "limit": 3.95,
                                                                  "reason": "r"}}
    row = ("veto-sizing", json.dumps({"reasons": [], "selection": {"carry_switch": sw}}))
    carry._log_vetoed_switch({"id": 14}, 1, row, "veto-sizing")                 # an earlier step's record: silent
    carry._log_vetoed_switch({"id": 99}, 0, row, "veto-sizing")                 # another intent's: silent
    assert _switch_lines(caplog) == []
    carry._log_vetoed_switch({"id": 14}, 0, row, "veto-sizing")
    assert _switch_lines(caplog) == ["carry switch #14 step 0: A 2x@3.95 → B (r) [vetoed: veto-sizing, from #14]"]


def test_a_malformed_reasons_cell_never_keeps_a_vetoed_intent_alive(env, monkeypatch, caplog):
    """The vetoed-switch line is read from the last eval row after the intent is dropped: an unreadable cell costs
    the line (a WARNING), never the ``carry_veto`` end."""
    import state
    conn, venue, pages = env
    caplog.set_level(logging.INFO)
    l1 = _smci_carried(conn, venue)

    def vetoes(**kw):
        state.record_convexity_eval(conn, run_id=None, as_of="2026-11-23T15:00:05+00:00", theme="ai-servers",
                                    symbol="SMCI", direction="bullish", decision="veto-sizing", reasons="{not json")
        return paper_loop.CycleResult(evaluated=1, vetoed=1)
    monkeypatch.setattr(paper_loop, "run_paper_cycle", vetoes)
    assert _step(conn, venue, "2026-11-23T10:00:05-05:00", STEP0_WING) == 0
    row = conn.execute("SELECT status, exit_reason FROM convexity_positions WHERE id=?", (l1["id"],)).fetchone()
    assert (row["status"], row["exit_reason"]) == ("cancelled", "carry_veto:veto-sizing")
    assert any(p[0] == "REAL-BOOK ORDER NOT FILLED" and "veto-sizing" in p[1] for p in pages)
    assert _switch_lines(caplog) == []
    assert any("vetoed-switch line failed" in r.getMessage() for r in caplog.records)
