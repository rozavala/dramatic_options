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
THEMES = ["copper", "grid", "uranium"]            # three council-approved themes, pending submit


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
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, clock, demo=False, themes=THEMES) is True
    assert clock.reads == 2 and sent == []
    assert _note(convexity_db, run_id) == "paper cycle"


def test_post_council_two_errors_drop_the_entries_page_once_and_note_the_run(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    clock = _ScriptedClock([_timeout(), _timeout()])
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, clock, demo=False, themes=THEMES) is False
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
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, clock, demo=False, themes=THEMES) is False
    assert clock.reads == 1 and sent == []
    assert _note(convexity_db, run_id) == "paper cycle"


def test_post_council_non_transport_error_is_not_retried_fails_closed_and_pages(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    clock = _ScriptedClock([RuntimeError("forbidden"), True])
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, clock, demo=False, themes=THEMES) is False
    assert clock.reads == 1
    assert [t for t, _, _ in sent] == [orchestrator.ENTRIES_DROPPED_PAGE]


def test_the_page_is_once_per_et_day(convexity_db, pages):
    sent, _ = pages
    first, second = _run(convexity_db), _run(convexity_db)
    for run_id in (first, second):   # a re-run the same ET day
        orchestrator._confirm_open_after_council(convexity_db, run_id, _ScriptedClock([_timeout(), _timeout()]),
                                                 demo=False, themes=THEMES)
    assert len(sent) == 1
    assert "paged 2026-12-01 earlier" in _note(convexity_db, second)   # still noted on the run that dropped
    # 00:30 UTC on 12-02 is still 12-01 in New York: the same ET day, no page
    third = _run(convexity_db)
    orchestrator._confirm_open_after_council(
        convexity_db, third, _ScriptedClock([_timeout(), _timeout()], now=T0 + timedelta(hours=3, minutes=40)),
        demo=False, themes=THEMES)
    assert len(sent) == 1
    # the next ET day pages again
    fourth = _run(convexity_db)
    orchestrator._confirm_open_after_council(
        convexity_db, fourth, _ScriptedClock([_timeout(), _timeout()], now=T0 + timedelta(days=1)), demo=False, themes=THEMES)
    assert len(sent) == 2 and "paged 2026-12-02" in _note(convexity_db, fourth)


def test_an_undelivered_page_is_retried_by_the_next_run_that_day(convexity_db, pages):
    sent, delivered = pages
    delivered["ok"] = False
    first = _run(convexity_db)
    orchestrator._confirm_open_after_council(convexity_db, first, _ScriptedClock([_timeout(), _timeout()]),
                                             demo=False, themes=THEMES)
    assert "page NOT delivered" in _note(convexity_db, first)
    delivered["ok"] = True
    second = _run(convexity_db)
    orchestrator._confirm_open_after_council(convexity_db, second, _ScriptedClock([_timeout(), _timeout()]),
                                             demo=False, themes=THEMES)
    assert len(sent) == 2 and "paged 2026-12-01" in _note(convexity_db, second)


def test_a_failing_page_or_note_never_breaks_the_cycle(convexity_db, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("pushover down")

    monkeypatch.setattr(notify, "send", boom)
    run_id = _run(convexity_db)
    assert orchestrator._confirm_open_after_council(convexity_db, run_id, _ScriptedClock([_timeout(), _timeout()]),
                                                    demo=False, themes=THEMES) is False


def test_demo_always_proceeds_without_reading_the_clock(convexity_db, pages):
    clock = _ScriptedClock([])
    assert orchestrator._confirm_open_after_council(convexity_db, _run(convexity_db), clock, demo=True, themes=THEMES) is True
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
                        lambda conn, run_id, clock, *, demo, themes: checks.append(demo) or False)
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


def _held(n: int, sellable: int | None = None):
    from monitor import MonitorResult

    return MonitorResult(deferred=n, deferred_sellable=n if sellable is None else sellable)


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
                                             _ScriptedClock([_timeout(), _timeout()]), demo=False, themes=THEMES)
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


def test_post_council_page_counts_the_dropped_themes(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    orchestrator._confirm_open_after_council(convexity_db, run_id, _ScriptedClock([_timeout(), _timeout()]),
                                             demo=False, themes=THEMES)
    assert "3 council-approved theme(s)" in sent[0][1] and "the council ran" not in sent[0][1]
    assert "3 council-approved theme(s); ReadTimeout" in _note(convexity_db, run_id)


def test_post_council_failure_with_no_pending_themes_is_not_paged(convexity_db, pages):
    """themes == [] — the kill state, a cost cap or a fail-closed council (each pages on its own), or no survivors:
    nothing was dropped, so no ENTRIES DROPPED page. Still fail-closed, and still noted on the run (review N4)."""
    sent, _ = pages
    run_id = _run(convexity_db)
    assert orchestrator._confirm_open_after_council(
        convexity_db, run_id, _ScriptedClock([_timeout(), _timeout()]), demo=False, themes=[]) is False
    assert sent == []
    assert _note(convexity_db, run_id).endswith("market_read: FAILED after the council (ReadTimeout: Read timed out. "
                                                "(read timeout=30)) — no themes pending, nothing dropped")


def test_post_council_failure_with_the_council_off_pages_the_themes_json_pass(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    assert orchestrator._confirm_open_after_council(
        convexity_db, run_id, _ScriptedClock([_timeout(), _timeout()]), demo=False, themes=None) is False
    assert [t for t, _, _ in sent] == [orchestrator.ENTRIES_DROPPED_PAGE]
    assert "themes.json (council off)" in sent[0][1]


def test_entries_skipped_page_says_the_monitor_pass_ran_mark_only(convexity_db, pages):
    sent, _ = pages
    orchestrator._on_cycle_start_read_failure(convexity_db, _run(convexity_db), _failed(), T0, entry_cycle=True)
    assert "monitor pass ran mark-only" in sent[0][1]


# ── F1: exits held by a FAILED read are paged ─────────────────────────────────────────────────────────────

def test_exits_deferred_by_a_failed_read_page_once_per_et_day(convexity_db, pages):
    sent, _ = pages
    first, second = _run(convexity_db), _run(convexity_db)
    orchestrator._page_exits_deferred(convexity_db, first, _failed(), _held(2), T0)
    orchestrator._page_exits_deferred(convexity_db, second, _failed(), _held(3), T0 + timedelta(minutes=30))
    assert [(t, p) for t, _, p in sent] == [(f"{orchestrator.EXIT_DEFERRED_PAGE} (2 exit(s) held)", 1)]
    assert "exits DEFERRED: market-state read failed (2 exit(s) held; ReadTimeout" in _note(convexity_db, first)
    orchestrator._page_exits_deferred(convexity_db, _run(convexity_db), _failed(), _held(1), T0 + timedelta(days=1))
    assert len(sent) == 2


def test_a_deferral_logs_the_failed_read_as_its_cause(convexity_db, caplog):
    """The monitor's per-exit deferral line names the cause the orchestrator passes, not always 'market closed'."""
    from tests.test_monitor_mark_only import CLOSED, TS_CONTRACT, TS_EXP, _FakeBroker, _open, _ts_qp
    from tests.test_monitor_mark_only import CONFIG as MCONFIG

    _open(convexity_db, contract=TS_CONTRACT, entry_pc=200.0, expiry=TS_EXP)
    caplog.set_level("INFO", logger="monitor")
    res = orchestrator.monitor_positions(
        conn=convexity_db, clock=CLOSED, quote_provider=_ts_qp(), config=MCONFIG, broker=_FakeBroker(),
        dry_run=True, mark_only=True, underlying_price_of=lambda s: 100.0,
        mark_only_cause="market-state read FAILED")
    assert res.deferred == 1
    assert any("EXIT DEFERRED" in r.message and "market-state read FAILED (mark-only)" in r.message
               for r in caplog.records)


# ── F2: an undelivered page is re-sent by a later run that day ────────────────────────────────────────────

def test_an_undelivered_page_is_resent_by_a_later_run_whatever_it_reads(convexity_db, pages):
    sent, delivered = pages
    delivered["ok"] = False
    first = _run(convexity_db)
    orchestrator._on_cycle_start_read_failure(convexity_db, first, _failed(), T0, entry_cycle=True)
    assert _note(convexity_db, first).endswith("page NOT delivered 2026-12-01")
    tick = _run(convexity_db)                                    # an L2 tick 30 min later: its own read is fine
    assert orchestrator._resend_undelivered_read_pages(convexity_db, tick, T0 + timedelta(minutes=30)) == 0
    delivered["ok"] = True                                       # still undelivered → the next tick tries again
    tick2 = _run(convexity_db)
    assert orchestrator._resend_undelivered_read_pages(convexity_db, tick2, T0 + timedelta(hours=1)) == 1
    assert sent[-1][0] == orchestrator.ENTRIES_SKIPPED_PAGE and f"Run #{first}:" in sent[-1][1]
    assert _note(convexity_db, tick2).endswith(f"(re-sent run #{first}'s page); paged 2026-12-01")
    n = len(sent)
    assert orchestrator._resend_undelivered_read_pages(convexity_db, _run(convexity_db),
                                                       T0 + timedelta(hours=2)) == 0   # delivered: never again
    assert len(sent) == n


def test_an_undelivered_page_from_an_earlier_et_day_is_not_resent(convexity_db, pages):
    sent, delivered = pages
    delivered["ok"] = False
    orchestrator._on_cycle_start_read_failure(convexity_db, _run(convexity_db), _failed(), T0, entry_cycle=True)
    delivered["ok"] = True
    assert orchestrator._resend_undelivered_read_pages(convexity_db, _run(convexity_db), T0 + timedelta(days=1)) == 0
    assert len(sent) == 1


def test_resend_reads_each_kind_in_its_own_note_segment(convexity_db, pages):
    """One run's note can hold two kinds (an L1 whose cycle-start read failed AND held exits): a delivered
    EXIT DEFERRED must not count as a delivered ENTRIES SKIPPED, and the reverse."""
    sent, delivered = pages
    run_id = _run(convexity_db)
    delivered["ok"] = False
    orchestrator._on_cycle_start_read_failure(convexity_db, run_id, _failed(), T0, entry_cycle=True)
    delivered["ok"] = True
    orchestrator._page_exits_deferred(convexity_db, run_id, _failed(), _held(1), T0)
    assert orchestrator._resend_undelivered_read_pages(convexity_db, _run(convexity_db),
                                                       T0 + timedelta(minutes=30)) == 1
    assert [t for t, _, _ in sent][-1] == orchestrator.ENTRIES_SKIPPED_PAGE


# ── the real (non-demo) run_once on a fake Alpaca client, clock pinned ───────────────────────────────────

class _StopCycle(BaseException):   # BaseException: passes through the cycle's fail-soft ``except Exception``
    pass


@pytest.fixture
def live(tmp_path, monkeypatch, pages):
    """``run_once`` through the live branch on a fake Alpaca client, with the clock pinned to T0 (no wall clock).
    The monitor pass is a spy returning ``deferred`` held exits; the null books, drawdown, carry and venue check are
    stubbed; the council is off. Stops at the entry submit (``run_paper_cycle``) or at the end-of-cycle summary.
    Returns ``run(outcomes, monitor_only, deferred=0)`` → (market reads, monitor_mode's market_open)."""
    import json as _json
    from pathlib import Path
    from types import SimpleNamespace

    import carry
    import data.alpaca_client as ac
    import listing_guard
    import venue_check
    from clock import LiveClock
    from monitor import MonitorResult

    class _PinnedLiveClock(LiveClock):
        def now(self):
            return T0

    path = tmp_path / "l1.db"
    cfg = _json.loads((Path(orchestrator.__file__).parent / "config.json").read_text())
    cfg["safety"] = {"dry_run": True, "paper": True}
    cfg["alpaca"] = {"paper": True}
    cfg["forward_enabled"] = True
    cfg.setdefault("council", {})["enabled"] = False
    cfg["cache"] = {"dir": str(tmp_path / "cache")}
    monkeypatch.setattr(orchestrator, "LiveClock", _PinnedLiveClock)
    monkeypatch.setattr(orchestrator, "kill_switch_active", lambda: False)
    monkeypatch.setattr(orchestrator, "load_config", lambda: cfg)
    monkeypatch.setattr(orchestrator, "get_db", lambda c: state.connect(path))
    monkeypatch.setattr(orchestrator, "require_alpaca_credentials", lambda c: ("k", "s"))
    monkeypatch.setattr(orchestrator, "_select_broker", lambda config, **kw: object())
    monkeypatch.setattr(orchestrator, "reconcile_pending", lambda **kw: 0)
    # The null books' real (empty) result types, so the orchestrator's log line reads every field it reads (#526).
    monkeypatch.setattr(orchestrator.shadow_book, "mark_shadow_positions",
                        lambda **kw: orchestrator.shadow_book.ShadowMonitorResult())
    monkeypatch.setattr(orchestrator.fixed_basket, "mark_fixed_basket_positions",
                        lambda **kw: orchestrator.fixed_basket.FixedBasketMonitorResult())
    monkeypatch.setattr(orchestrator, "_page_drawdown_warn", lambda *a, **k: False)
    monkeypatch.setattr(carry, "work_carried", lambda *a, **k: 0)
    monkeypatch.setattr(venue_check, "run_tick", lambda *a, **k: None)
    monkeypatch.setattr(listing_guard, "run_nightly", lambda *a, **k: None)

    def stop(*a, **k):
        raise _StopCycle

    monkeypatch.setattr(orchestrator, "run_paper_cycle", stop)
    monkeypatch.setattr(orchestrator, "_print_book_summary", stop)
    seen = {"market_open": [], "cause": [], "entries": []}
    real_mode = orchestrator.monitor_mode
    monkeypatch.setattr(orchestrator, "monitor_mode",
                        lambda **kw: seen["market_open"].append(kw["market_open"]) or real_mode(**kw))
    real_allowed = orchestrator.entries_allowed
    monkeypatch.setattr(orchestrator, "entries_allowed",
                        lambda **kw: seen["entries"].append(real_allowed(**kw)) or seen["entries"][-1])
    held = {"n": 0}

    def monitor(**kw):
        seen["cause"].append(kw.get("mark_only_cause"))
        n = held["n"] if kw["mark_only"] else 0
        seen.setdefault("order", []).append("monitor")
        return MonitorResult(deferred=n, deferred_sellable=n)

    monkeypatch.setattr(orchestrator, "monitor_positions", monitor)

    def run(outcomes, *, monitor_only, deferred=0):
        reads = []
        held["n"] = deferred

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
        with pytest.raises(_StopCycle):
            orchestrator.run_once(monitor_only=monitor_only)
        return len(reads), seen["market_open"][-1]

    return SimpleNamespace(run=run, sent=pages[0], delivered=pages[1], cfg=cfg, seen=seen, path=path)


def _live_not_dry(live):
    """mark_only needs DRY_RUN off (monitor_mode): the deferral pages are about real exits."""
    live.cfg["safety"] = {"dry_run": False, "paper": True}


def test_run_once_l1_cycle_start_double_failure_pages_once(live):
    assert live.run([_timeout(), _conn_error()], monitor_only=False) == (2, False)
    assert live.run([_timeout(), _timeout()], monitor_only=False) == (2, False)    # a re-run the same ET day
    assert [(t, p) for t, _, p in live.sent] == [(orchestrator.ENTRIES_SKIPPED_PAGE, 1)]


def test_run_once_l1_failed_read_names_it_as_the_entries_skipped_reason(live):
    """#558 F5: run_once passes market_read_failed into entries_allowed (the logged reason)."""
    live.run([_timeout(), _timeout()], monitor_only=False)
    assert live.seen["entries"][-1] == (False, "market-state read failed (fail-closed) — no entries, no LLM spend.")


def test_run_once_monitor_tick_double_failure_never_pages(live):
    for _ in range(2):
        assert live.run([_timeout(), _conn_error()], monitor_only=True) == (2, False)
    assert live.sent == []


def test_run_once_l1_cycle_start_retry_then_open_does_not_page(live):
    assert live.run([_timeout(), True, True], monitor_only=False) == (3, True)   # 3rd read: the post-council check
    assert live.sent == []


def test_run_once_inert_env_cycle_start_failure_never_pages(live):
    """FORWARD_ENABLED=false: the env never enters, so a failed read skipped nothing — noted, not paged."""
    live.cfg["forward_enabled"] = False
    assert live.run([_timeout(), _timeout()], monitor_only=False) == (2, False)
    assert live.sent == []


def test_run_once_l1_post_council_double_failure_pages_entries_dropped(live):
    assert live.run([True, _timeout(), _timeout()], monitor_only=False) == (3, True)   # stops at the summary
    assert [t for t, _, _ in live.sent] == [orchestrator.ENTRIES_DROPPED_PAGE]
    assert "themes.json (council off)" in live.sent[0][1]


def test_run_once_monitor_tick_held_exits_after_a_failed_read_page_once(live):
    _live_not_dry(live)
    live.run([_timeout(), _timeout()], monitor_only=True, deferred=2)
    live.run([_timeout(), _timeout()], monitor_only=True, deferred=2)                # the next tick, same ET day
    assert [t for t, _, _ in live.sent] == [f"{orchestrator.EXIT_DEFERRED_PAGE} (2 exit(s) held)"]
    assert live.seen["cause"] == ["market-state read FAILED"] * 2


def test_run_once_held_exits_on_a_genuine_close_are_not_paged(live):
    _live_not_dry(live)
    live.run([False], monitor_only=True, deferred=2)
    assert live.sent == [] and live.seen["cause"] == ["market closed"]


def test_run_once_failed_read_with_nothing_held_does_not_page_deferred(live):
    _live_not_dry(live)
    live.run([_timeout(), _timeout()], monitor_only=True, deferred=0)
    assert live.sent == []


def test_run_once_a_later_tick_resends_an_undelivered_page(live):
    live.delivered["ok"] = False
    live.run([_timeout(), _timeout()], monitor_only=False)                           # L1: ENTRIES SKIPPED undelivered
    live.delivered["ok"] = True
    live.run([True], monitor_only=True)                                               # an L2 tick that reads fine
    assert [t for t, _, _ in live.sent] == [orchestrator.ENTRIES_SKIPPED_PAGE] * 2


# ── delta review N1–N4 ───────────────────────────────────────────────────────────────────────────────────

_HTML_503 = "<html>\n<head><title>503 Service Temporarily Unavailable</title></head>\n" + (
    "<body>  upstream · gateway   \t error  </body>\n" * 70)   # ~3 KB, with the note separator " · " inside


def test_a_raw_error_body_is_sanitised_for_the_note_and_the_page():
    read = orchestrator._safe_market_open(_ScriptedClock([RuntimeError(_HTML_503)]))
    assert len(_HTML_503) > 3000
    assert read.failed and read.error.startswith("RuntimeError: <html> <head><title>503")
    assert len(read.error) <= 200 and "·" not in read.error and "\n" not in read.error and "  " not in read.error
    assert read.error.endswith("…")


def test_an_error_with_the_note_separator_still_debounces(convexity_db, pages):
    """Before N1 the separator inside the error split the note segment, 'paged' was never recognised, and EXIT
    DEFERRED paged on every tick."""
    sent, _ = pages
    read = orchestrator._safe_market_open(_ScriptedClock([RuntimeError("bad gateway · retry later")]))
    for k in range(3):
        orchestrator._page_exits_deferred(convexity_db, _run(convexity_db), read, _held(1),
                                          T0 + timedelta(minutes=30 * k))
    assert len(sent) == 1


def test_a_3kb_error_keeps_the_page_and_the_note_short(convexity_db, pages):
    sent, _ = pages
    run_id = _run(convexity_db)
    read = orchestrator._safe_market_open(_ScriptedClock([RuntimeError(_HTML_503)]))
    orchestrator._page_exits_deferred(convexity_db, run_id, read, _held(1), T0)
    assert len(sent[0][1]) < 600 and _note(convexity_db, run_id).endswith("paged 2026-12-01")
    assert len(_note(convexity_db, run_id)) < 400


def test_an_unsellable_time_stop_does_not_spend_the_days_page_before_a_profit_take(convexity_db, pages):
    """N2: 09:00, the read fails and an unsellable time-stop (bid under min_close_bid) is held: no page — it
    re-triggers every tick until expiry and could not have sold. 11:00, the read fails again and a sellable
    profit-take is held: paged, counting only that one."""
    from convexity_data import StaticQuoteProvider
    from tests.test_monitor_mark_only import CONFIG as MCONFIG
    from tests.test_monitor_mark_only import NOW, TS_CONTRACT, TS_EXP, _FakeBroker, _open

    sent, _ = pages
    pt = "FCX261218C00080000"
    _open(convexity_db, contract=TS_CONTRACT, entry_pc=500.0, expiry=TS_EXP)
    nine = NOW.replace(hour=13)                  # 09:00 ET (EDT)
    read = _failed()

    def tick(at, qp):
        res = orchestrator.monitor_positions(
            conn=convexity_db, clock=FixedClock(at), quote_provider=qp, config=MCONFIG, broker=_FakeBroker(),
            dry_run=True, mark_only=True, underlying_price_of=lambda s: 100.0, mark_only_cause=read.mark_only_cause)
        orchestrator._page_exits_deferred(convexity_db, _run(convexity_db), read, res, at)
        return res

    res = tick(nine, StaticQuoteProvider({TS_CONTRACT: 2.0}, bids={TS_CONTRACT: 0.0}))
    assert res.deferred == 1 and res.deferred_sellable == 0 and sent == []
    _open(convexity_db, contract=pt, entry_pc=200.0)                         # $900 ≥ 4× $200 → profit-take
    res = tick(nine + timedelta(hours=2),
               StaticQuoteProvider({TS_CONTRACT: 2.0, pt: 9.0}, bids={TS_CONTRACT: 0.0, pt: 8.9}))
    assert res.deferred == 2 and res.deferred_sellable == 1
    assert [t for t, _, _ in sent] == [f"{orchestrator.EXIT_DEFERRED_PAGE} (1 exit(s) held)"]


def test_a_deferral_whose_bid_read_fails_counts_as_sellable(convexity_db):
    """Unknown sellability errs toward the page, never toward silence."""
    import monitor

    class _Boom:
        def option_bid(self, c):
            raise RuntimeError("quote gone")

    assert monitor._sellable({"contract_symbol": "X"}, _Boom(), 0.05) is True
    assert monitor._sellable({"contract_symbol": "X"}, type("Q", (), {"option_bid": lambda s, c: None})(), 0.05) \
        is False


def test_a_non_numeric_bid_counts_as_sellable_and_never_raises(convexity_db):
    """The conversion sits inside the guard too: a provider returning a non-numeric bid must not raise out of
    monitor_positions ("never raises"); unknown sellability errs toward the page."""
    import monitor

    for bad in ("n/a", object(), [1.0]):
        q = type("Q", (), {"option_bid": lambda s, c, _b=bad: _b})()
        assert monitor._sellable({"contract_symbol": "X"}, q, 0.05) is True


def test_run_once_resends_after_the_monitor_pass(live, monkeypatch):
    """N3: the re-send runs after the monitor pass, so a stalled Pushover never delays the exits."""
    order = live.seen.setdefault("order", [])
    real = orchestrator._resend_undelivered_read_pages
    monkeypatch.setattr(orchestrator, "_resend_undelivered_read_pages",
                        lambda *a, **k: order.append("resend") or real(*a, **k))
    live.run([True], monitor_only=True)
    assert order == ["monitor", "resend"]
