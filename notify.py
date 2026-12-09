"""Pushover notifier (T2.5 PR2) — best-effort operational paging.

Two call paths, one sender:

  • **In-app** (orchestrator, monitor and the other lanes): the soft, exit-0 conditions that
    systemd ``OnFailure`` can NEVER catch because the process exits cleanly — among them a
    kill-rule trip, a fail-closed council, a cost-cap trip, and (#558) a market-state read that
    failed twice and cost entries or held exits (ENTRIES DROPPED / ENTRIES SKIPPED / EXIT
    DEFERRED). ``send()`` is imported and called directly.
  • **systemd ``OnFailure``** (the ``dramatic-options-notify@.service`` template): a hard,
    NON-zero exit (no creds, broker unreachable, a hang killed by ``TimeoutStartSec``). The
    unit runs ``python notify.py --systemd-failure <failed-unit>``.

**Guarantees (load-bearing):**
  • ``send()`` NEVER raises — a paging failure must never break a trade cycle.
  • No ``PUSHOVER_API_TOKEN`` / ``PUSHOVER_USER_KEY`` → it **no-ops** (returns False, logs a
    debug line). So the offline demo, the tests, and CI need no keys and no network.

Keys are read from the environment (``config_loader`` calls ``load_dotenv`` for the in-app
path; the systemd unit injects them via ``EnvironmentFile``). A defensive ``load_dotenv`` is
attempted so a bare ``python notify.py`` from a checkout also works.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys

log = logging.getLogger("notify")

PUSHOVER_URL = "https://api.pushover.net/1/messages.json"
_TITLE_PREFIX = "Dramatic Options"
_BODY_CAP = 1024  # Pushover caps the body at 1024 chars
_LOG_HEADER = "\n\nrecent log:\n"


def _load_env() -> None:
    """Best-effort .env load for the standalone CLI path; never fatal."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:  # noqa: BLE001 — dotenv missing/unreadable is fine; env may already be set
        pass


def _title_prefix() -> str:
    """``Dramatic Options [PROD]`` / ``[DEV]`` when the unit says which box it runs on (``DRAMATIC_ENV``, rendered
    from the deploy's ENV_NAME into every unit), else the bare prefix (cron, the CLI, tests).

    DEV and PROD share one Pushover app, so without the tag a page cannot say which box sent it (the PROD paper
    rehearsal, and T4 after it, run both boxes at once). Only DEV and PROD are named; any other value is ignored, so a
    typo never invents an environment."""
    env = os.getenv("DRAMATIC_ENV", "").strip().upper()
    return f"{_TITLE_PREFIX} [{env}]" if env in ("DEV", "PROD") else _TITLE_PREFIX


def send(title: str, message: str, *, priority: int = 0) -> bool:
    """Send a Pushover push. Returns True on a 2xx, False otherwise. NEVER raises.

    No-ops (returns False) when the Pushover credentials are unset — this is the normal state
    for demo/tests/CI. ``priority`` follows the Pushover scale (-2..2); we use 0 for normal and
    1 for the kill-rule trip (bypasses quiet hours).
    """
    token = os.getenv("PUSHOVER_API_TOKEN")
    user = os.getenv("PUSHOVER_USER_KEY")
    if not token or not user:
        log.debug("notify: PUSHOVER_* unset — skipping push (%s)", title)
        return False

    prefix = _title_prefix()
    full_title = f"{prefix} — {title}" if title else prefix
    body = (message or "")[:_BODY_CAP]
    try:
        import requests

        resp = requests.post(
            PUSHOVER_URL,
            data={
                "token": token,
                "user": user,
                "title": full_title[:250],
                "message": body or "(no message)",
                "priority": int(priority),
            },
            timeout=10,
        )
        if resp.status_code // 100 == 2:
            # The journal's only proof a page went out (#430): the title, never the body or a key.
            log.info("notify: sent %r", title)
            return True
        log.warning("notify: Pushover returned %s — %s", resp.status_code, resp.text[:200])
        return False
    except Exception as e:  # noqa: BLE001 — paging is best-effort, never fatal to the caller
        log.warning("notify: push failed (%s): %s", title, e)
        return False


def _run(cmd: list[str]) -> str | None:
    """Run a read-only helper command; its stdout (stripped) on rc 0, else None. Never raises."""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
        if out.returncode != 0:
            return None
        return (out.stdout or "").strip()
    except Exception:  # noqa: BLE001 — journal/systemd may be unreadable; the title alone still pages
        return None


def _journal_tail(unit: str, lines: int = 20) -> str:
    """Best-effort recent journal for a failed unit (empty string on any error).

    Reads only the failing invocation's own lines (``_SYSTEMD_INVOCATION_ID``, #555) so an older run's output never
    fills the excerpt; falls back to the unit's last ``lines`` lines when the id is unavailable, or that call fails or comes back
    empty.
    """
    inv = _run(["systemctl", "show", "-p", "InvocationID", "--value", unit])
    if inv:
        # The app's own lines (_SYSTEMD_INVOCATION_ID) OR'd with PID 1's lines about the run (INVOCATION_ID: "Main
        # process exited", "Failed with result 'timeout'", "Consumed ..."), which are the cause of a timeout kill.
        scoped = _run(["journalctl", f"_SYSTEMD_INVOCATION_ID={inv}", "+", f"INVOCATION_ID={inv}",
                       "-n", "40", "--no-pager", "-o", "cat"])
        if scoped:
            return scoped
    return _run(["journalctl", "-u", unit, "-n", str(lines), "--no-pager", "-o", "cat"]) or ""


def _failure_message(unit: str, tail: str, cap: int = _BODY_CAP) -> str:
    """The failure page body, fitted to ``cap`` keeping the header and the END of the excerpt (#555).

    ``send`` cuts from the front of the body, which dropped the failing run's newest lines — the error. Here the
    excerpt is trimmed from its start instead, at a line boundary when one is available, behind a "…" marker."""
    header = f"{unit} entered a failed state on the forward loop host."
    if not tail:
        return header
    message = header + _LOG_HEADER + tail
    if len(message) <= cap:
        return message
    prefix = header + _LOG_HEADER + "…\n"
    room = cap - len(prefix)
    if room <= 0:
        return message[:cap]
    kept = tail[-room:]
    if tail[-room - 1] != "\n" and "\n" in kept:
        kept = kept.split("\n", 1)[1]  # drop the partial first line
    return prefix + kept


def main(argv: list[str] | None = None) -> int:
    _load_env()
    # The OnFailure unit runs this file alone, without the orchestrator's root handler: without one, INFO (the
    # "sent" line, #430) would be dropped by logging.lastResort. A no-op when the process already has a handler.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Pushover notifier (best-effort).")
    parser.add_argument("--systemd-failure", metavar="UNIT",
                        help="Page that the given systemd unit failed (OnFailure target).")
    parser.add_argument("--priority", type=int, default=0, help="Pushover priority (-2..2).")
    parser.add_argument("title", nargs="?", help="Notification title.")
    parser.add_argument("message", nargs="?", default="", help="Notification message.")
    args = parser.parse_args(argv)

    if args.systemd_failure:
        unit = args.systemd_failure
        tail = _journal_tail(unit)
        title = f"UNIT FAILED: {unit}"
        message = _failure_message(unit, tail)
        # A non-zero exit deserves to bypass quiet hours.
        send(title, message, priority=max(args.priority, 1))
        return 0

    if not args.title:
        parser.error("a title is required (or use --systemd-failure UNIT)")
    send(args.title, args.message, priority=args.priority)
    return 0


if __name__ == "__main__":
    sys.exit(main())
