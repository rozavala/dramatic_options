"""#558: the market-state read gets one retry on a transport error, and a FAILED read after the council is paged.

``orchestrator._safe_market_open`` used to be one ``clock.is_market_open()`` read: any error read as closed, with one
WARNING and no page. At the post-council re-check (PR2 R7) that silently dropped the day's council-approved entries.
Now a timeout or connection error is read once more (the classification #554 uses for the opening equity read); a
second failure, or any other error, still fails closed, and the read says whether it FAILED or the market is
genuinely closed. A failed post-council read pages once per ET day and is noted on the run; a genuine close is not.
No network, no sleeps.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import requests

import notify
import orchestrator
import state
from clock import FixedClock

T0 = datetime(2026, 12, 1, 20, 50, tzinfo=UTC)   # 15:50 ET: the L1's council has just run


class _ScriptedClock(FixedClock):
    """``is_market_open`` returns or raises each scripted outcome in turn and counts the reads."""

    def __init__(self, outcomes, now: datetime = T0) -> None:
        super().__init__(now)
        self.outcomes = list(outcomes)
        self.reads = 0

    def is_market_open(self) -> bool:
        self.reads += 1
        o = self.outcomes[self.reads - 1]
        if isinstance(o, BaseException):
            raise o
        return o


def _timeout():
    return requests.exceptions.ReadTimeout("Read timed out. (read timeout=30)")


def _conn_error():
    return requests.exceptions.ConnectionError("Connection aborted.")


@pytest.fixture
def pages(monkeypatch):
    sent: list[tuple[str, str, int]] = []
    delivered = {"ok": True}

    def send(title, message, *, priority=0):
        sent.append((title, message, priority))
        return delivered["ok"]

    monkeypatch.setattr(notify, "send", send)
    return sent, delivered


def _run(conn) -> int:
    return state.record_run(conn, mode="PAPER", equity=100000.0, note="paper cycle")


def _note(conn, run_id: int) -> str:
    return conn.execute("SELECT note FROM runs WHERE id = ?", (run_id,)).fetchone()["note"]


# ── the read itself ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("err", [_timeout, _conn_error])
def test_a_transport_error_then_success_reads_open(err):
    clock = _ScriptedClock([err(), True])
    read = orchestrator._safe_market_open(clock)
    assert read.open and not read.failed and bool(read) is True
    assert clock.reads == 2


def test_two_transport_errors_fail_closed_and_say_failed():
    clock = _ScriptedClock([_timeout(), _conn_error()])
    read = orchestrator._safe_market_open(clock)
    assert not read.open and read.failed and bool(read) is False
    assert read.error.startswith("ConnectionError:")
    assert clock.reads == 2


def test_a_genuine_close_is_not_retried_and_is_not_a_failure():
    clock = _ScriptedClock([False, True])
    read = orchestrator._safe_market_open(clock)
    assert not read.open and not read.failed and bool(read) is False
    assert clock.reads == 1


def test_a_non_transport_error_is_not_retried_and_fails_closed():
    clock = _ScriptedClock([RuntimeError("forbidden"), True])
    read = orchestrator._safe_market_open(clock)
    assert not read.open and read.failed and read.error == "RuntimeError: forbidden"
    assert clock.reads == 1


def test_the_equity_read_and_the_market_read_share_one_classification(monkeypatch):
    """#554's opening equity read goes through the same helper (one classification, not two copies)."""
    seen = []
    real = orchestrator._read_once_more_on_transport_error
    monkeypatch.setattr(orchestrator, "_read_once_more_on_transport_error",
                        lambda read, what: seen.append(what) or real(read, what))

    class _Client:
        def get_equity(self):
            return 1.0

    orchestrator._read_opening_equity(_Client())
    orchestrator._safe_market_open(_ScriptedClock([True]))
    assert seen == ["equity", "market-state"]


# ── the post-council re-check ───────────────────────────────────────────────────────────────────────────────

def test_post_council_error_then_success_lets_the_entries_proceed(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    clock = _ScriptedClock([_timeout(), True])
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, clock, demo=False) is True
    assert clock.reads == 2 and sent == []
    assert _note(convexity_db, run_id) == "paper cycle"


def test_post_council_two_errors_drop_the_entries_page_once_and_note_the_run(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    clock = _ScriptedClock([_timeout(), _timeout()])
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, clock, demo=False) is False
    assert clock.reads == 2
    assert len(sent) == 1
    title, message, priority = sent[0]
    assert title == orchestrator.ENTRIES_DROPPED_PAGE and priority == 1
    assert "ReadTimeout" in message and f"#{run_id}" in message
    note = _note(convexity_db, run_id)
    assert "market-state read failed after the council" in note and "paged 2026-12-01" in note


def test_post_council_genuine_close_drops_the_entries_silently(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    clock = _ScriptedClock([False])
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, clock, demo=False) is False
    assert clock.reads == 1 and sent == []
    assert _note(convexity_db, run_id) == "paper cycle"


def test_post_council_non_transport_error_is_not_retried_fails_closed_and_pages(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    clock = _ScriptedClock([RuntimeError("forbidden"), True])
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, clock, demo=False) is False
    assert clock.reads == 1
    assert [t for t, _, _ in sent] == [orchestrator.ENTRIES_DROPPED_PAGE]


def test_the_page_is_once_per_et_day(convexity_db, pages):
    sent, _ = pages
    first, second = _run(convexity_db), _run(convexity_db)
    for run_id in (first, second):   # a re-run the same ET day
        orchestrator._confirm_open_after_council(convexity_db, run_id, _ScriptedClock([_timeout(), _timeout()]),
                                                 demo=False)
    assert len(sent) == 1
    assert "paged 2026-12-01 earlier" in _note(convexity_db, second)   # still noted on the run that dropped
    # 00:30 UTC on 12-02 is still 12-01 in New York: the same ET day, no page
    third = _run(convexity_db)
    orchestrator._confirm_open_after_council(
        convexity_db, third, _ScriptedClock([_timeout(), _timeout()], now=T0 + timedelta(hours=3, minutes=40)),
        demo=False)
    assert len(sent) == 1
    # the next ET day pages again
    fourth = _run(convexity_db)
    orchestrator._confirm_open_after_council(
        convexity_db, fourth, _ScriptedClock([_timeout(), _timeout()], now=T0 + timedelta(days=1)), demo=False)
    assert len(sent) == 2 and "paged 2026-12-02" in _note(convexity_db, fourth)


def test_an_undelivered_page_is_retried_by_the_next_run_that_day(convexity_db, pages):
    sent, delivered = pages
    delivered["ok"] = False
    first = _run(convexity_db)
    orchestrator._confirm_open_after_council(convexity_db, first, _ScriptedClock([_timeout(), _timeout()]),
                                             demo=False)
    assert "page NOT delivered" in _note(convexity_db, first)
    delivered["ok"] = True
    second = _run(convexity_db)
    orchestrator._confirm_open_after_council(convexity_db, second, _ScriptedClock([_timeout(), _timeout()]),
                                             demo=False)
    assert len(sent) == 2 and "paged 2026-12-01" in _note(convexity_db, second)


def test_a_failing_page_or_note_never_breaks_the_cycle(convexity_db, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("pushover down")

    monkeypatch.setattr(notify, "send", boom)
    run_id = _run(convexity_db)
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, _ScriptedClock([_timeout(), _timeout()]),
                                                    demo=False) is False


def test_demo_always_proceeds_without_reading_the_clock(convexity_db, pages):
    clock = _ScriptedClock([])
    assert orchestrator._confirm_open_after_council(convexity_db, _run(convexity_db), clock, demo=True) is True
    assert clock.reads == 0


# ── wiring through run_once (the offline demo cycle) ───────────────────────────────────────────────────────

@pytest.fixture
def demo_run(monkeypatch):
    import risk

    monkeypatch.delenv("KILL", raising=False)
    monkeypatch.setattr(risk, "KILL_FILE", risk.Path("/nonexistent/KILL"))
    cycles = []
    real_cycle = orchestrator.run_paper_cycle
    monkeypatch.setattr(orchestrator, "run_paper_cycle", lambda **kw: cycles.append(kw) or real_cycle(**kw))
    notes = []
    real_note = orchestrator.append_run_note
    monkeypatch.setattr(orchestrator, "append_run_note",
                        lambda conn, run_id, suffix: notes.append(suffix) or real_note(conn, run_id, suffix))
    return cycles, notes


def test_run_once_submits_no_entries_when_the_post_council_check_says_no(demo_run, monkeypatch):
    cycles, _ = demo_run
    checks = []
    monkeypatch.setattr(orchestrator, "_confirm_open_after_council",
                        lambda conn, run_id, clock, *, demo: checks.append(demo) or False)
    assert orchestrator.run_once(demo=True) == 0
    assert checks == [True] and cycles == []


def test_run_once_cycle_start_read_failure_is_noted_and_retried(demo_run, monkeypatch):
    """The cycle-start read goes through the same retry; in demo a second failure is a WARNING plus a run note, not a
    page (demo entries always evaluate, so nothing was skipped)."""
    cycles, notes = demo_run
    clocks = []

    def scripted(now):
        clocks.append(_ScriptedClock([_timeout(), _conn_error()], now=now))
        return clocks[-1]

    monkeypatch.setattr(orchestrator, "FixedClock", scripted)
    cfg = orchestrator.load_config()
    monkeypatch.setattr(orchestrator, "load_config", lambda: {**cfg, "forward_enabled": True})  # demo never pages
    modes = []
    real_mode = orchestrator.monitor_mode
    monkeypatch.setattr(orchestrator, "monitor_mode", lambda **kw: modes.append(kw) or real_mode(**kw))
    sent = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: sent.append(a) or True)
    assert orchestrator.run_once(demo=True) == 0
    assert clocks[0].reads == 2
    assert [m["market_open"] for m in modes] == [False]   # the monitor saw a closed (failed) market: fail-closed
    assert any(n.startswith("market_read: FAILED at cycle start (ConnectionError") for n in notes)
    assert not [a for a in sent if a and a[0] in (orchestrator.ENTRIES_DROPPED_PAGE, orchestrator.ENTRIES_SKIPPED_PAGE)]


def test_entries_allowed_names_a_failed_read():
    ok, why = orchestrator.entries_allowed(forward_enabled=True, market_open=False, demo=False,
                                           market_read_failed=True)
    assert ok is False and why.startswith("market-state read failed")
    ok, why = orchestrator.entries_allowed(forward_enabled=True, market_open=False, demo=False)
    assert ok is False and why.startswith("market closed")


# ── the cycle-start read (#558 follow-up: the L1 pages, a --monitor tick does not) ──────────────────────────

def _failed():
    return orchestrator.MarketRead(open=False, error="ReadTimeout: Read timed out.")


def test_an_l1_cycle_start_failure_pages_once_per_et_day(convexity_db, pages):
    sent, _ = pages
    first, second = _run(convexity_db), _run(convexity_db)
    for run_id in (first, second):
        orchestrator._on_cycle_start_read_failure(convexity_db, run_id, _failed(), T0, entry_cycle=True)
    assert [(t, p) for t, _, p in sent] == [(orchestrator.ENTRIES_SKIPPED_PAGE, 1)]
    assert _note(convexity_db, first).endswith("market_read: FAILED at cycle start (ReadTimeout: Read timed out.); "
                                               "paged 2026-12-01")
    assert "paged 2026-12-01 earlier" in _note(convexity_db, second)
    third = _run(convexity_db)
    orchestrator._on_cycle_start_read_failure(convexity_db, third, _failed(), T0 + timedelta(days=1), entry_cycle=True)
    assert len(sent) == 2 and "paged 2026-12-02" in _note(convexity_db, third)


def test_the_two_pages_debounce_separately(convexity_db, pages):
    """A post-council page today does not swallow a cycle-start page (or the reverse): one debounce per kind."""
    sent, _ = pages
    orchestrator._confirm_open_after_council(convexity_db, _run(convexity_db),
                                             _ScriptedClock([_timeout(), _timeout()]), demo=False)
    orchestrator._on_cycle_start_read_failure(convexity_db, _run(convexity_db), _failed(), T0, entry_cycle=True)
    assert [t for t, _, _ in sent] == [orchestrator.ENTRIES_DROPPED_PAGE, orchestrator.ENTRIES_SKIPPED_PAGE]


def test_a_monitor_tick_cycle_start_failure_is_noted_never_paged(convexity_db, pages):
    sent, _ = pages
    for _ in range(3):
        run_id = _run(convexity_db)
        orchestrator._on_cycle_start_read_failure(convexity_db, run_id, _failed(), T0, entry_cycle=False)
        assert _note(convexity_db, run_id).endswith("market_read: FAILED at cycle start (ReadTimeout: Read timed out.) "
                                                    "— mark-only, no entries")
    assert sent == []


class _StopAtMonitor(Exception):
    pass


@pytest.fixture
def live_cycle_start(tmp_path, monkeypatch, pages):
    """The real (non-demo) ``run_once`` path up to the cycle-start market read, on a fake Alpaca client: stopped at
    ``monitor_mode``, the first thing after the read. Returns ``run(outcomes, monitor_only)`` and the pages."""
    import json as _json
    from pathlib import Path

    import data.alpaca_client as ac

    path = tmp_path / "l1.db"
    cfg = _json.loads((Path(orchestrator.__file__).parent / "config.json").read_text())
    cfg["safety"] = {"dry_run": True, "paper": True}
    cfg["alpaca"] = {"paper": True}
    cfg["forward_enabled"] = True
    monkeypatch.setattr(orchestrator, "kill_switch_active", lambda: False)
    monkeypatch.setattr(orchestrator, "load_config", lambda: cfg)
    monkeypatch.setattr(orchestrator, "get_db", lambda c: state.connect(path))
    monkeypatch.setattr(orchestrator, "require_alpaca_credentials", lambda c: ("k", "s"))
    monkeypatch.setattr(orchestrator, "_select_broker", lambda config, **kw: object())
    seen = []

    def stop(**kw):
        seen.append(kw["market_open"])
        raise _StopAtMonitor

    monkeypatch.setattr(orchestrator, "monitor_mode", stop)

    def run(outcomes, *, monitor_only):
        reads = []

        class FakeClient:
            def __init__(self, *a, **k):
                pass

            def get_equity(self):
                return 100000.0

            def is_market_open(self):
                reads.append(1)
                o = outcomes[len(reads) - 1]
                if isinstance(o, BaseException):
                    raise o
                return o

        monkeypatch.setattr(ac, "AlpacaClient", FakeClient)
        with pytest.raises(_StopAtMonitor):
            orchestrator.run_once(monitor_only=monitor_only)
        return len(reads), seen[-1]

    return run, pages[0], cfg


def test_run_once_l1_cycle_start_double_failure_pages_once(live_cycle_start):
    run, sent, _ = live_cycle_start
    assert run([_timeout(), _conn_error()], monitor_only=False) == (2, False)
    assert run([_timeout(), _timeout()], monitor_only=False) == (2, False)    # a re-run the same ET day
    assert [(t, p) for t, _, p in sent] == [(orchestrator.ENTRIES_SKIPPED_PAGE, 1)]


def test_run_once_monitor_tick_double_failure_never_pages(live_cycle_start):
    run, sent, _ = live_cycle_start
    for _ in range(2):
        assert run([_timeout(), _conn_error()], monitor_only=True) == (2, False)
    assert sent == []


def test_run_once_l1_cycle_start_retry_then_open_does_not_page(live_cycle_start):
    run, sent, _ = live_cycle_start
    assert run([_timeout(), True], monitor_only=False) == (2, True)
    assert sent == []


def test_run_once_inert_env_cycle_start_failure_never_pages(live_cycle_start):
    """FORWARD_ENABLED=false: the env never enters, so a failed read skipped nothing — noted, not paged."""
    run, sent, cfg = live_cycle_start
    cfg["forward_enabled"] = False
    assert run([_timeout(), _timeout()], monitor_only=False) == (2, False)
    assert sent == []
