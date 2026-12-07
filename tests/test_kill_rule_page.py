"""#561: the per-L1 "Kill rule tripped" page is sent where the L1 entry pass detects the trip, before the council and
the post-council market re-check, once per ET day.

It used to be sent only after ``run_paper_cycle`` halted, inside the re-check's open branch: a re-check that read
closed (genuinely, or because the read failed, #558) skipped it, and the dry leg has no drawdown latch (#370), so a
dry-leg trip could be learned one L1 late. The halt itself is unchanged and not exercised here beyond the wiring.
No network, no sleeps.
"""

from __future__ import annotations

import inspect
from datetime import timedelta

import pytest

import orchestrator
import state
import tests.test_market_read_retry as _mrr
from clock import LiveClock
from paper_loop import KillRuleStatus
from tests.test_market_read_retry import T0, _run, _timeout

live, pages = _mrr.live, _mrr.pages   # #558's fixtures: the live-branch run_once harness and the page spy

DRY = "book dry since 2026-03-01 (>= 9 months, no realized payoff)"
DD = "book drawdown 21% >= 20%"


def _status(*reasons: str) -> KillRuleStatus:
    return KillRuleStatus(tripped=bool(reasons), book_drawdown=0.0, months_dry=9.0, reasons=tuple(reasons))


@pytest.fixture
def rule(monkeypatch):
    """The kill rule's verdict, set per test (default: tripped on the dry leg)."""
    box = {"status": _status(DRY), "reads": 0}

    def read(conn, config, clock):
        box["reads"] += 1
        if isinstance(box["status"], BaseException):
            raise box["status"]
        return box["status"]

    monkeypatch.setattr(orchestrator, "kill_rule_status", read)
    return box


class _Clock:
    def __init__(self, now):
        self._now = now

    def now(self):
        return self._now


def _kill_pages(sent):
    return [(t, p) for t, _, p in sent if t == orchestrator.KILL_RULE_PAGE]


def _note(conn, run_id):
    return conn.execute("SELECT note FROM runs WHERE id = ?", (run_id,)).fetchone()["note"]


# ── the helper ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_trip_pages_once_and_notes_the_run(convexity_db, pages, rule):
    sent, _ = pages
    run_id = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, run_id, {}, _Clock(T0), dd_paged=False)
    assert _kill_pages(sent) == [(orchestrator.KILL_RULE_PAGE, 1)]
    assert sent[0][1] == f"kill rule tripped: {DRY}"
    assert _note(convexity_db, run_id).endswith(f"kill_rule: TRIPPED ({DRY}); paged 2026-12-01")


def test_a_second_run_the_same_et_day_does_not_page_again(convexity_db, pages, rule):
    sent, _ = pages
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_paged=False)
    second = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, second, {}, _Clock(T0 + timedelta(hours=5)), dd_paged=False)
    assert len(_kill_pages(sent)) == 1                            # 01:50 UTC 12-02 is still 2026-12-01 ET (#480)
    assert _note(convexity_db, second).endswith("paged 2026-12-01 earlier")


def test_the_next_et_day_pages_again(convexity_db, pages, rule):
    sent, _ = pages
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_paged=False)
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0 + timedelta(days=1)),
                                      dd_paged=False)
    assert len(_kill_pages(sent)) == 2


def test_not_tripped_never_pages_or_notes(convexity_db, pages, rule):
    sent, _ = pages
    rule["status"] = _status()
    run_id = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, run_id, {}, _Clock(T0), dd_paged=False)
    assert sent == [] and "kill_rule" not in _note(convexity_db, run_id)


def test_an_undelivered_page_is_noted_and_resent_by_the_next_l1_that_day(convexity_db, pages, rule):
    sent, delivered = pages
    delivered["ok"] = False
    first = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, first, {}, _Clock(T0), dd_paged=False)
    assert _note(convexity_db, first).endswith("page NOT delivered 2026-12-01")
    delivered["ok"] = True
    second = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, second, {}, _Clock(T0), dd_paged=False)
    assert len(_kill_pages(sent)) == 2 and _note(convexity_db, second).endswith("paged 2026-12-01")


def test_the_drawdown_latch_page_is_this_trip_when_the_drawdown_leg_alone_tripped(convexity_db, pages, rule):
    """#370: 1d paged this cycle and only the drawdown leg is tripped → that page was this trip; noted, not re-sent."""
    sent, _ = pages
    rule["status"] = _status(DD)
    run_id = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, run_id, {}, _Clock(T0), dd_paged=True)
    assert sent == []
    assert _note(convexity_db, run_id).endswith(f"({DD}; the drawdown latch paged it); paged 2026-12-01")
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_paged=False)
    assert sent == []                                             # counts as the day's page


def test_a_dry_leg_trip_still_pages_when_the_drawdown_latch_paged(convexity_db, pages, rule):
    """The latch's page names the drawdown only (or was the 10% warn): a dry-leg trip is still paged."""
    sent, _ = pages
    for status in (_status(DRY), _status(DD, DRY)):
        rule["status"] = status
        orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_paged=True)
        convexity_db.execute("UPDATE runs SET note = 'x'")      # forget the day's page between the two cases
    assert len(_kill_pages(sent)) == 2


def test_a_failing_state_read_or_page_never_raises(convexity_db, monkeypatch, rule):
    rule["status"] = RuntimeError("db locked")
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_paged=False)

    def boom(*a, **k):
        raise RuntimeError("pushover down")

    rule["status"] = _status(DRY)
    monkeypatch.setattr(orchestrator.notify, "send", boom)
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_paged=False)


# ── through run_once (live branch, fake Alpaca client, council off) ───────────────────────────────────────────

def test_run_once_tripped_with_a_failed_post_council_read_pages_once(live, rule):
    live.run([True, _timeout(), _timeout()], monitor_only=False)   # open at start; the re-check fails twice
    assert _kill_pages(live.sent) == [(orchestrator.KILL_RULE_PAGE, 1)]


def test_run_once_tripped_with_a_genuinely_closed_re_check_pages_once(live, rule):
    live.run([True, False], monitor_only=False)
    assert _kill_pages(live.sent) == [(orchestrator.KILL_RULE_PAGE, 1)]


def test_run_once_tripped_with_an_open_re_check_pages_once(live, rule):
    live.run([True, True], monitor_only=False)                     # stops at run_paper_cycle (stubbed)
    assert _kill_pages(live.sent) == [(orchestrator.KILL_RULE_PAGE, 1)]


def test_run_once_a_second_l1_the_same_et_day_does_not_page_again(live, rule):
    live.run([True, False], monitor_only=False)
    live.run([True, _timeout(), _timeout()], monitor_only=False)
    assert len(_kill_pages(live.sent)) == 1


def test_run_once_the_next_et_day_pages_again(live, rule, monkeypatch):
    live.run([True, False], monitor_only=False)

    class _NextDay(LiveClock):
        def now(self):
            return T0 + timedelta(days=1)

    monkeypatch.setattr(orchestrator, "LiveClock", _NextDay)
    live.run([True, False], monitor_only=False)
    assert len(_kill_pages(live.sent)) == 2


def test_run_once_not_tripped_never_pages(live, rule):
    rule["status"] = _status()
    live.run([True, False], monitor_only=False)
    assert _kill_pages(live.sent) == []


def test_run_once_a_monitor_tick_never_sends_the_kill_rule_page(live, rule):
    """L2 --monitor ticks never sent it (the send sat in the L1 entry pass); the drawdown latch (1d) covers L2."""
    for _ in range(2):
        live.run([True], monitor_only=True)
    assert _kill_pages(live.sent) == [] and rule["reads"] == 0


def test_run_once_no_entry_pass_no_kill_page(live, rule):
    """As before: a closed market at cycle start or an inert env skips the entry pass, and the page with it."""
    live.run([False], monitor_only=False)
    live.cfg["forward_enabled"] = False
    live.run([True], monitor_only=False)
    assert _kill_pages(live.sent) == []


def test_the_page_is_sent_before_the_council_and_the_re_check():
    src = inspect.getsource(orchestrator.run_once)
    call = "_page_kill_rule_once(conn, run_id, config, clock, dd_paged=dd_paged)"
    assert src.count(call) == 1
    assert (src.index("dd_paged = _page_drawdown_warn(") < src.index("if not allowed:") < src.index(call)
            < src.index('if config.get("council", {}).get("enabled", False):')
            < src.index("if _confirm_open_after_council("))


def test_the_post_cycle_halt_page_still_covers_every_other_halt():
    src = inspect.getsource(orchestrator.run_once)
    guard = 'kill_rule_halt = any(n.startswith("kill rule tripped") for n in result.notes)'
    assert guard in src and "if result.halted and not kill_rule_halt:" in src


def test_the_halt_guard_matches_the_note_the_kill_rule_halt_writes(convexity_db):
    """The post-cycle guard keys on ``run_paper_cycle``'s note; it must stay the note the kill-rule halt writes."""
    from datetime import UTC, datetime

    from clock import FixedClock
    from paper_loop import run_paper_cycle

    cfg = {"convexity_book": {"account_equity": 100_000.0, "book_fraction": 0.10},
           "kill_rule": {"book_drawdown_halt": 0.20}}
    pid = state.record_convexity_position(
        convexity_db, run_id=None, opened_at="2026-01-01T00:00:00+00:00", theme="t", symbol="FCX",
        direction="bullish", structure_kind="long_call", contract_symbol="FCXC", expiry="2026-12-18", strike=80.0,
        dte=270, moneyness=0.25, contracts=1, entry_premium_per_contract=10_000.0, total_premium=10_000.0)
    state.mark_convexity_position(convexity_db, pid, mark=79.0, as_of="2026-06-01T00:00:00+00:00")
    res = run_paper_cycle(config=cfg, conn=convexity_db, clock=FixedClock(datetime(2026, 6, 1, tzinfo=UTC)),
                          provider=None, broker=None, themes=[])
    assert res.halted and any(n.startswith("kill rule tripped") for n in res.notes)
