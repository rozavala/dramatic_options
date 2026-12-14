"""Orchestrator pre-council guard (PR2): entries_allowed + fail-closed market-open.

These are the two pure pieces of the FORWARD_ENABLED + market-open gate that decides — BEFORE
any LLM spend — whether a cycle evaluates new entries, and that fails CLOSED if the market-state
call errors. The monitor's closed-market mark-only wiring (#451) is tested in
tests/test_monitor_mark_only.py; the post-council re-check and the #558 retry/page are in tests/test_market_read_retry.py.
"""

from datetime import UTC, datetime

import orchestrator


class _Clock:
    def __init__(self, *, raises: bool = False, open_: bool = False) -> None:
        self._raises = raises
        self._open = open_

    def is_market_open(self) -> bool:
        if self._raises:
            raise RuntimeError("alpaca clock unreachable")
        return self._open

    def now(self) -> datetime:
        return datetime.now(UTC)


def test_safe_market_open_fail_closed_on_error():
    # An outage/partial failure must read as CLOSED — never act on an unconfirmed state.
    read = orchestrator._safe_market_open(_Clock(raises=True))
    assert read.open is False and read.failed and not read   # #558: still closed, and now says it FAILED


def test_safe_market_open_passthrough():
    assert orchestrator._safe_market_open(_Clock(open_=True)).open is True
    closed = orchestrator._safe_market_open(_Clock(open_=False))
    assert closed.open is False and not closed.failed


def test_entries_allowed_demo_always_runs():
    ok, _ = orchestrator.entries_allowed(forward_enabled=False, market_open=False, demo=True)
    assert ok is True


def test_entries_allowed_inert_env_blocks():
    ok, why = orchestrator.entries_allowed(forward_enabled=False, market_open=True, demo=False)
    assert ok is False
    assert "FORWARD_ENABLED" in why


def test_entries_allowed_closed_market_blocks():
    ok, why = orchestrator.entries_allowed(forward_enabled=True, market_open=False, demo=False)
    assert ok is False
    assert "closed" in why.lower()


def test_entries_allowed_open_and_enabled():
    ok, _ = orchestrator.entries_allowed(forward_enabled=True, market_open=True, demo=False)
    assert ok is True
