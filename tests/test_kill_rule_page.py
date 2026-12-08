"""#561: the per-L1 "Kill rule tripped" page is sent on every entry-eligible L1, once per ET day, before the market
read gates the entry pass and before the council and the post-council market re-check.

It used to be sent only after ``run_paper_cycle`` halted, inside the re-check's open branch: a re-check that read
closed (genuinely, or because the read failed, #558) skipped it, and the dry leg has no drawdown latch (#370), so a
dry-leg trip could be learned one L1 late. An undelivered page is re-sent by the L2 ticks, as the #558 pages are.
The halt itself is unchanged. No network, no sleeps.
"""

from __future__ import annotations

import inspect
from datetime import timedelta

import pytest

import dashboard_data
import dualread_executor
import gate_dualread
import orchestrator
import paper_loop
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
    orchestrator._page_kill_rule_once(convexity_db, run_id, {}, _Clock(T0), dd_trip_paged=False)
    assert _kill_pages(sent) == [(orchestrator.KILL_RULE_PAGE, 1)]
    assert sent[0][1] == f"kill rule tripped: {DRY}"
    assert _note(convexity_db, run_id).endswith(f"kill_rule: TRIPPED ({DRY}); paged 2026-12-01")


def test_a_second_run_the_same_et_day_does_not_page_again(convexity_db, pages, rule):
    sent, _ = pages
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_trip_paged=False)
    second = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, second, {}, _Clock(T0 + timedelta(hours=5)), dd_trip_paged=False)
    assert len(_kill_pages(sent)) == 1                            # 01:50 UTC 12-02 is still 2026-12-01 ET (#480)
    assert _note(convexity_db, second).endswith("paged 2026-12-01 earlier")


def test_the_next_et_day_pages_again(convexity_db, pages, rule):
    sent, _ = pages
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_trip_paged=False)
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0 + timedelta(days=1)),
                                      dd_trip_paged=False)
    assert len(_kill_pages(sent)) == 2


def test_not_tripped_never_pages_or_notes(convexity_db, pages, rule):
    sent, _ = pages
    rule["status"] = _status()
    run_id = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, run_id, {}, _Clock(T0), dd_trip_paged=False)
    assert sent == [] and "kill_rule" not in _note(convexity_db, run_id)


def test_an_undelivered_page_is_noted_and_resent_by_the_next_l1_that_day(convexity_db, pages, rule):
    sent, delivered = pages
    delivered["ok"] = False
    first = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, first, {}, _Clock(T0), dd_trip_paged=False)
    assert _note(convexity_db, first).endswith("page NOT delivered 2026-12-01")
    delivered["ok"] = True
    second = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, second, {}, _Clock(T0), dd_trip_paged=False)
    assert len(_kill_pages(sent)) == 2 and _note(convexity_db, second).endswith("paged 2026-12-01")


def test_the_drawdown_latch_page_is_this_trip_when_the_drawdown_leg_alone_tripped(convexity_db, pages, rule):
    """#370: 1d paged this cycle and only the drawdown leg is tripped → that page was this trip; noted, not re-sent."""
    sent, _ = pages
    rule["status"] = _status(DD)
    run_id = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, run_id, {}, _Clock(T0), dd_trip_paged=True)
    assert sent == []
    assert _note(convexity_db, run_id).endswith(f"({DD}; the drawdown latch paged it); paged 2026-12-01")
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_trip_paged=False)
    assert sent == []                                             # counts as the day's page


def test_a_dry_leg_trip_still_pages_when_the_drawdown_latch_paged(convexity_db, pages, rule):
    """The latch's page names the drawdown only (or was the 10% warn): a dry-leg trip is still paged."""
    sent, _ = pages
    for status in (_status(DRY), _status(DD, DRY)):
        rule["status"] = status
        orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_trip_paged=True)
        convexity_db.execute("UPDATE runs SET note = 'x'")      # forget the day's page between the two cases
    assert len(_kill_pages(sent)) == 2


def test_a_failing_state_read_or_page_never_raises(convexity_db, monkeypatch, rule):
    rule["status"] = RuntimeError("db locked")
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_trip_paged=False)

    def boom(*a, **k):
        raise RuntimeError("pushover down")

    rule["status"] = _status(DRY)
    monkeypatch.setattr(orchestrator.notify, "send", boom)
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(T0), dd_trip_paged=False)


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


def test_run_once_a_failed_or_closed_cycle_start_read_still_pages(live, rule):
    """F3: no market read can skip the page, at cycle start either (the entry pass itself is skipped, as before)."""
    live.run([_timeout(), _timeout()], monitor_only=False)
    assert _kill_pages(live.sent) == [(orchestrator.KILL_RULE_PAGE, 1)]
    live.sent.clear()
    live.run([False], monitor_only=False)
    assert _kill_pages(live.sent) == []


def test_run_once_a_genuinely_closed_cycle_start_read_pages(live, rule):
    live.run([False], monitor_only=False)
    assert _kill_pages(live.sent) == [(orchestrator.KILL_RULE_PAGE, 1)]


def test_run_once_an_inert_env_never_pages(live, rule):
    live.cfg["forward_enabled"] = False
    live.run([True], monitor_only=False)
    assert _kill_pages(live.sent) == [] and rule["reads"] == 0


def test_run_once_an_undelivered_l1_page_is_resent_by_the_next_l2_tick(live, rule):
    """F2: one L1 a day, so the L2 ticks are the retrier (the #558 re-send)."""
    live.delivered["ok"] = False
    live.run([True, False], monitor_only=False)
    live.delivered["ok"] = True
    live.run([True], monitor_only=True)
    live.run([True], monitor_only=True)
    titles = [t for t, _, _ in live.sent if t == orchestrator.KILL_RULE_PAGE]
    assert len(titles) == 2                                       # the undelivered try, then one re-send


def test_run_once_a_drawdown_trip_the_latch_pages_on_the_tick_is_not_resent(live, rule, monkeypatch):
    """F2: after an outage both the latch page and the kill page retry; one trip ends in one page."""
    rule["status"] = _status(DD)
    live.delivered["ok"] = False
    live.run([True, False], monitor_only=False)                   # latch stubbed False: kill page undelivered
    live.delivered["ok"] = True
    monkeypatch.setattr(orchestrator, "_page_drawdown_warn", lambda *a, **k: "tripped")   # the latch delivers
    live.run([True], monitor_only=True)
    assert len(_kill_pages(live.sent)) == 1                       # only the undelivered L1 try
    note = state.connect(live.path).execute("SELECT note FROM runs ORDER BY id DESC LIMIT 1").fetchone()["note"]
    assert note.endswith("the drawdown latch paged it); paged 2026-12-01")


# ── the re-send and the debounce read (F2, F4) ──────────────────────────────────────────────────────────────────

def _undelivered(conn, pages_):
    sent, delivered = pages_
    delivered["ok"] = False
    first = _run(conn)
    orchestrator._page_kill_rule_once(conn, first, {}, _Clock(T0), dd_trip_paged=False)
    delivered["ok"] = True
    return first


def test_resend_skips_a_drawdown_only_trip_the_latch_paged_but_resends_a_dry_trip(convexity_db, pages, rule):
    sent, _ = pages
    rule["status"] = _status(DD)
    _undelivered(convexity_db, pages)
    tick = _run(convexity_db)
    assert orchestrator._resend_undelivered_read_pages(convexity_db, tick, T0, dd_trip_paged=True) == 0
    assert _note(convexity_db, tick).endswith("the drawdown latch paged it); paged 2026-12-01")
    assert orchestrator._resend_undelivered_read_pages(convexity_db, _run(convexity_db), T0) == 0   # stays paged
    assert len(_kill_pages(sent)) == 1

    convexity_db.execute("UPDATE runs SET note = 'x'")
    sent.clear()
    rule["status"] = _status(DD, DRY)
    _undelivered(convexity_db, pages)
    assert orchestrator._resend_undelivered_read_pages(convexity_db, _run(convexity_db), T0, dd_trip_paged=True) == 1
    assert len(_kill_pages(sent)) == 2


def test_resend_without_the_latch_resends_a_drawdown_trip(convexity_db, pages, rule):
    sent, _ = pages
    rule["status"] = _status(DD)
    _undelivered(convexity_db, pages)
    assert orchestrator._resend_undelivered_read_pages(convexity_db, _run(convexity_db), T0) == 1
    assert len(_kill_pages(sent)) == 2


def test_a_failed_debounce_read_pages_rather_than_stay_silent(convexity_db, pages, rule, monkeypatch):
    sent, _ = pages

    def boom(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(orchestrator, "_read_failure_status", boom)
    run_id = _run(convexity_db)
    orchestrator._page_kill_rule_once(convexity_db, run_id, {}, _Clock(T0), dd_trip_paged=False)
    assert _kill_pages(sent) == [(orchestrator.KILL_RULE_PAGE, 1)]
    assert _note(convexity_db, run_id).endswith("paged 2026-12-01")


def test_the_drawdown_prefix_matches_the_reason_kill_rule_status_writes(convexity_db):
    """``_drawdown_only`` keys on the drawdown leg's reason text: pin it to the real ``kill_rule_status``."""
    from datetime import UTC, datetime

    from clock import FixedClock

    cfg = {"convexity_book": {"account_equity": 100_000.0, "book_fraction": 0.10},
           "kill_rule": {"book_drawdown_halt": 0.20, "dry_months_halt": 1}}
    pid = state.record_convexity_position(
        convexity_db, run_id=None, opened_at="2026-01-01T00:00:00+00:00", theme="t", symbol="FCX",
        direction="bullish", structure_kind="long_call", contract_symbol="FCXC", expiry="2026-12-18", strike=80.0,
        dte=270, moneyness=0.25, contracts=1, entry_premium_per_contract=10_000.0, total_premium=10_000.0)
    state.mark_convexity_position(convexity_db, pid, mark=79.0, as_of="2026-06-01T00:00:00+00:00")
    krs = paper_loop.kill_rule_status(convexity_db, cfg, FixedClock(datetime(2026, 6, 1, tzinfo=UTC)))
    dd = [r for r in krs.reasons if "drawdown" in r]
    assert dd and orchestrator._drawdown_only(dd)
    assert len(krs.reasons) == 2 and not orchestrator._drawdown_only(krs.reasons)   # the dry leg's is not
    assert not orchestrator._drawdown_only([DRY]) and not orchestrator._drawdown_only([])


# ── behavioural: the real run_paper_cycle halt and the post-cycle site (review of #568) ──────────────────────────

def _through_the_real_halt(monkeypatch):
    """Let run_paper_cycle really run (it halts on the scripted rule) and stop right after the post-cycle halt page."""
    def stop(*a, **k):
        raise _mrr._StopCycle

    monkeypatch.setattr(paper_loop, "kill_rule_status", lambda *a, **k: orchestrator.kill_rule_status(*a, **k))
    monkeypatch.setattr(orchestrator, "run_paper_cycle", paper_loop.run_paper_cycle)
    monkeypatch.setattr(gate_dualread, "sweep_universe", lambda *a, **k: {})
    monkeypatch.setattr(dashboard_data, "gate_dualread_report", lambda *a, **k: {"sessions": []})
    monkeypatch.setattr(dualread_executor, "run_executor", lambda *a, **k: {
        "delta": {"tripped": False}, "material_flip": {"tripped": False}, "gap_structural": {"tripped": False},
        "entitlement": {"active": True}})
    monkeypatch.setattr(orchestrator, "_print_survivorship", stop)


def test_behavioural_a_kill_rule_halt_through_the_open_re_check_pages_exactly_once(live, rule, monkeypatch):
    _through_the_real_halt(monkeypatch)
    live.run([True, True], monitor_only=False)
    assert [(t, m, p) for t, m, p in live.sent if t == orchestrator.KILL_RULE_PAGE] == [
        (orchestrator.KILL_RULE_PAGE, f"kill rule tripped: {DRY}", 1)]
    assert [t for t, _, _ in live.sent if t.startswith("Entries halted")] == []


def test_behavioural_a_second_l1_through_the_open_re_check_the_same_day_is_silent(live, rule, monkeypatch):
    _through_the_real_halt(monkeypatch)
    live.run([True, True], monitor_only=False)
    live.run([True, True], monitor_only=False)
    assert len(_kill_pages(live.sent)) == 1


def test_behavioural_a_kill_switch_halt_pages_at_the_post_cycle_site_every_l1(live, rule, monkeypatch):
    """KILL switch engaged mid-cycle (run_paper_cycle's own check): paged each L1, no debounce, as on main; N1: the
    title names the cause."""
    rule["status"] = _status()
    _through_the_real_halt(monkeypatch)
    monkeypatch.setattr(paper_loop, "kill_switch_active", lambda: True)
    live.run([True, True], monitor_only=False)
    live.run([True, True], monitor_only=False)
    assert [(t, m, p) for t, m, p in live.sent if t.startswith(("Entries halted", "Kill rule"))] == [
        ("Entries halted — KILL switch engaged", "KILL switch engaged — no entries this cycle.", 1)] * 2


class _Router:
    class ledger:  # noqa: N801
        @staticmethod
        def summary():
            return "ledger"


def test_behavioural_unset_equity_pages_at_the_post_cycle_site(live, rule, monkeypatch):
    rule["status"] = _status()
    _through_the_real_halt(monkeypatch)
    live.cfg["convexity_book"]["account_equity"] = 0.0
    live.cfg["council"]["enabled"] = True
    monkeypatch.setattr(orchestrator, "_build_council_io", lambda *a, **k: (_Router(), None, None, None, None))
    monkeypatch.setattr(orchestrator, "council_to_themes", lambda *a, **k: [])
    monkeypatch.setattr(orchestrator, "_stamp_council_health", lambda *a, **k: None)
    live.cfg["council"]["direction_coherence"] = {"enabled": False}
    live.cfg["council"]["fundamentals_staleness"] = {"enabled": False}
    live.run([True, True], monitor_only=False)
    kp = [(t, m, p) for t, m, p in live.sent if t.startswith(("Entries halted", "Kill rule"))]
    assert len(kp) == 1 and kp[0][0] == "Entries halted — account equity unset" and kp[0][2] == 1
    assert "account_equity is not configured" in kp[0][1]


def test_behavioural_the_latch_result_reaches_the_helper(live, rule, monkeypatch):
    """1d paged this cycle + drawdown-only trip → run_once sends no second page."""
    monkeypatch.setattr(orchestrator, "_page_drawdown_warn", lambda *a, **k: "tripped")
    rule["status"] = _status(DD)
    live.run([True, False], monitor_only=False)
    assert _kill_pages(live.sent) == []
    note = state.connect(live.path).execute("SELECT note FROM runs ORDER BY id DESC LIMIT 1").fetchone()["note"]
    assert note.endswith("the drawdown latch paged it); paged 2026-12-01")


def test_the_halt_page_title_names_the_cause():
    assert orchestrator._halt_page_title(["KILL switch engaged — no entries this cycle."]) == \
        "Entries halted — KILL switch engaged"
    assert orchestrator._halt_page_title(["convexity_book.account_equity is not configured — no entries"]) == \
        "Entries halted — account equity unset"
    assert orchestrator._halt_page_title([]) == "Entries halted"


# ── wiring ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_page_is_sent_before_the_entry_gate_the_council_and_the_re_check():
    src = inspect.getsource(orchestrator.run_once)
    call = "_page_kill_rule_once(conn, run_id, config, clock, dd_trip_paged=dd_trip_paged)"
    assert src.count(call) == 1
    assert (src.index("dd_trip_paged = _page_drawdown_warn(") < src.index("if not monitor_only:") < src.index(call)
            < src.index("allowed, why = entries_allowed(")
            < src.index('if config.get("council", {}).get("enabled", False):')
            < src.index("if _confirm_open_after_council("))


def test_the_resend_runs_after_the_drawdown_latch():
    src = inspect.getsource(orchestrator.run_once)
    resend = "_resend_undelivered_read_pages(conn, run_id, clock.now(), dd_trip_paged=dd_trip_paged)"
    assert src.count("_resend_undelivered_read_pages(") == 1
    assert src.index("dd_trip_paged = _page_drawdown_warn(") < src.index(resend) < src.index("if not monitor_only:")
    assert orchestrator._READ_FAILURE_PAGES[orchestrator._KILL_NOTE] == orchestrator.KILL_RULE_PAGE


# ── delta review of #568: D1 (only the latch's TRIP page dedupes), D4 (NYSE trading days only) ─────────────────

def test_the_latch_reports_which_level_it_paged(convexity_db, tmp_path, pages):
    """D1: ``_page_drawdown_warn`` names the level whose page went out; only "tripped" is the kill rule's page."""
    cfg = {"convexity_book": {"account_equity": 100_000.0, "book_fraction": 0.10},
           "kill_rule": {"book_drawdown_halt": 0.20}, "database": {"path": str(tmp_path / "real.db")}}
    pid = state.record_convexity_position(
        convexity_db, run_id=None, opened_at="2026-01-01T00:00:00+00:00", theme="t", symbol="FCX",
        direction="bullish", structure_kind="long_call", contract_symbol="FCXC", expiry="2026-12-18", strike=80.0,
        dte=270, moneyness=0.25, contracts=1, entry_premium_per_contract=10_000.0, total_premium=10_000.0)
    state.mark_convexity_position(convexity_db, pid, mark=88.0, as_of="2026-06-01T00:00:00+00:00")   # 12%
    assert orchestrator._page_drawdown_warn(convexity_db, cfg, demo=False) == "warn"
    state.mark_convexity_position(convexity_db, pid, mark=79.0, as_of="2026-06-02T00:00:00+00:00")   # 21%
    assert orchestrator._page_drawdown_warn(convexity_db, cfg, demo=False) == "tripped"
    pages[1]["ok"] = False
    state.mark_convexity_position(convexity_db, pid, mark=95.0, as_of="2026-06-03T00:00:00+00:00")   # re-arm
    orchestrator._page_drawdown_warn(convexity_db, cfg, demo=False)
    state.mark_convexity_position(convexity_db, pid, mark=79.0, as_of="2026-06-04T00:00:00+00:00")
    assert orchestrator._page_drawdown_warn(convexity_db, cfg, demo=False) is None                     # undelivered


def test_run_once_a_warn_page_does_not_stand_in_for_the_kill_page_in_cycle(live, rule, monkeypatch):
    """D1: a drawdown-only trip whose cycle delivered only the 10% WARN page still gets the kill page."""
    monkeypatch.setattr(orchestrator, "_page_drawdown_warn", lambda *a, **k: "warn")
    rule["status"] = _status(DD)
    live.run([True, False], monitor_only=False)
    assert _kill_pages(live.sent) == [(orchestrator.KILL_RULE_PAGE, 1)]


def test_run_once_a_warn_page_on_a_later_tick_does_not_swallow_the_resend(live, rule, monkeypatch):
    """D1, the reviewer's sequence: a drawdown-only trip at L1 with both pages undelivered; by the next tick the book
    recovered to 12% and the latch delivers "Book drawdown warning" — the kill page is still re-sent."""
    rule["status"] = _status(DD)
    live.delivered["ok"] = False
    live.run([True, False], monitor_only=False)
    live.delivered["ok"] = True
    monkeypatch.setattr(orchestrator, "_page_drawdown_warn", lambda *a, **k: "warn")
    live.run([True], monitor_only=True)
    assert len(_kill_pages(live.sent)) == 2                       # the undelivered L1 try, then the re-send


def test_no_page_on_a_weekend_or_an_nyse_holiday(convexity_db, pages, rule):
    """D4: a Persistent=true catch-up (or any run) on a non-trading ET day never pages."""
    from datetime import UTC, datetime

    sent, _ = pages
    for when in (datetime(2026, 12, 5, 20, 50, tzinfo=UTC),      # Saturday
                 datetime(2026, 12, 25, 20, 50, tzinfo=UTC),     # Christmas Day
                 datetime(2026, 12, 8, 1, 0, tzinfo=UTC)):       # 20:00 ET Monday 12-07 is a trading day…
        orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(when), dd_trip_paged=False)
    assert len(_kill_pages(sent)) == 1                            # …so only that one pages (the ET date decides)


def test_a_trading_day_catch_up_pages_that_days_page_once(convexity_db, pages, rule):
    """D4: a catch-up at 02:00 ET on a trading day sends that day's page; that day's L1 is then debounced."""
    from datetime import UTC, datetime

    sent, _ = pages
    catch_up = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)          # Wed 2026-12-02 02:00 ET
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(catch_up), dd_trip_paged=False)
    orchestrator._page_kill_rule_once(convexity_db, _run(convexity_db), {}, _Clock(catch_up + timedelta(hours=13, minutes=50)),
                                      dd_trip_paged=False)
    assert len(_kill_pages(sent)) == 1


def test_run_once_on_a_weekend_never_pages(live, rule, monkeypatch):
    class _Saturday(LiveClock):
        def now(self):
            return T0 + timedelta(days=4)                         # Sat 2026-12-05

    monkeypatch.setattr(orchestrator, "LiveClock", _Saturday)
    live.run([False], monitor_only=False)
    assert _kill_pages(live.sent) == [] and rule["reads"] == 0
