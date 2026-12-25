"""Read-only DATA layer for the §5b observability dashboard.

Deliberately **imports no streamlit** — this is the whole testable surface (the `st.*` shell lives in
`dashboard.py`). Every function is read-only over the SQLite journal + the PIT cache; the SAFETY contract:

  - the journal is opened STRICTLY read-only (`connect_ro` → `file:…?mode=ro`; a write RAISES — the
    never-broker analog), and connections are short-lived (the caller opens per query, closes promptly, so
    an open read txn can't block a deploy-time WAL migration);
  - market reads are NO-FETCH (`MarketData(client=None)` — a cache miss raises `CacheMiss`, surfaced as
    "accruing", never a network call);
  - every panel is fail-soft via :func:`safe` (one panel's error never blanks the page);
  - it RENDERS the existing reports (`shadow_book.tail_report`, `fixed_basket.tail_report`,
    `council_health_report.council_l1_health`, `cluster_diagnostic`, `basket_quality`,
    `scoring.agent_contribution`) and adds only read-only AGGREGATIONS — each pinned to an exact
    DEFINITION and a hand-checked value test (anti-HARK; PREREG_CONVEXITY_CALIBRATION §6).

It is observation only: it never edits clusters/themes/config, never proposes/sizes/authorizes (the hard seam).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

import breach_audit
import clusters
import direction_coherence
import drawdown_warn
import fixed_basket
import fundamentals_staleness
import nyse_calendar
import shadow_book
import state
from council.proposal import passes_floor
from council.scoring import agent_contribution
from council_health_report import council_l1_health, latest_council_run

SCHEMA_EXPECTED = 18  # the highest migration whose data a panel RENDERS — bump ONLY then (not every migration).
#                       Warns only if the DB is BEHIND this (a DB ahead is fine; see header_status schema_ok).
# Rendered through 18: 0013 runs.data_feed (regime_panel) + 0014 gate_dualread (gate_dualread_report)
#                      + 0016 council_proposals.markers_asof (council_l1_health.marker_staleness)
#                      + 0017 cheapness_watch (cheapness_watch_panel) + 0018 null_book_attempts
#                      (null_attempts_panel). 0015 is NOT rendered, but the high-water mark is the DB version.
# Staleness thresholds (hours) — documented, generous enough to not false-alarm over a normal weekend/holiday.
STALE_HOURS = {"cycle": 26.0, "council": 96.0, "discovery": 8.0 * 24.0}
MIN_CI_N = 8  # below this, a percentile bootstrap is degenerate → suppress the CI (operator R2: n=3 reads tight)
RECENT_COUNCIL_N = 4  # trailing council-run window for the Health strip + T4 cond-1 (single-sourced)

# Market-aware staleness (pure datetime — NEVER LiveClock.is_market_open, which fetches via Alpaca). The live
# cadence comes from the systemd timers: L1/council = Mon–Fri 15:45 ET; L2 monitor = every 30 min across
# 09:00–16:00 ET weekdays. Anchoring on these means a weekend (nothing scheduled) never false-alarms.
# NYSE holidays and 13:00 early closes (nyse_calendar, a pure hard-coded table; #367) are honoured: a holiday
# has nothing due, and on a half day the market is shut by the 15:45 L1 slot (no entries/council — see
# orchestrator.entries_allowed) and the L2 window ends at the early close. Dates outside the table fall back
# to weekday-only. Display logic only — nothing here feeds an order path or the drawdown kill rule.
_ET = ZoneInfo("America/New_York")
_L1_SLOT_HM = (15, 45)              # council/L1 daily slot (ET)
_L1_GRACE_MIN = 20                  # a slot counts as "due" only once now ≥ slot + this (start/record latency)
_L2_WINDOW_HM = ((9, 0), (16, 0))  # L2 monitor cadence window (ET)
_L2_STALE_MIN = 50                 # one 30-min L2 interval + 20 slack before calling an intraday stall
# The L2 timer's own slots (scripts/systemd/dramatic-options-l2.timer: Mon..Fri 09..16:00/30 America/New_York),
# i.e. 09:00, 09:30 … 16:30 ET. Used by l2_session_stale (#376), which, unlike cycle_session_stale, remembers a
# missed slot after the window closes.
_L2_SLOTS_HM = tuple((h, m) for h in range(9, 17) for m in (0, 30))
_L2_GRACE_MIN = 20                 # a slot counts as due only once now ≥ slot + this (start/record latency)


# ── connection / paths ────────────────────────────────────────────────────────────────────────
def connect_ro(db_path: str | Path) -> sqlite3.Connection:
    """Open the journal STRICTLY read-only (a write raises ``OperationalError`` — the asserted backstop).
    WAL ⇒ this reader runs concurrently with the live L1/L2 writers. Open short-lived; close promptly."""
    conn = sqlite3.connect(f"file:{Path(db_path)}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def resolve_paths(config: dict) -> dict:
    """Resolve the absolute LIVE db + cache dirs. Env overrides (``DRAMATIC_DB`` / ``DRAMATIC_CACHE_DIR``)
    WIN — so the dashboard, run from the worktree, points at the live checkout's DB, not the worktree's stale
    one (the `.env` footgun analog). Default relative paths resolve against CWD (run from ~/dramatic_options)."""
    db = os.environ.get("DRAMATIC_DB") or config.get("database", {}).get("path", "data/dramatic_options.db")
    cache = os.environ.get("DRAMATIC_CACHE_DIR") or config.get("cache", {}).get("dir", "data/cache")
    return {
        "db_path": str(Path(db).resolve()),
        "cache_dir": str(Path(cache).resolve()),
        "db_exists": Path(db).exists(),
        "from_env": bool(os.environ.get("DRAMATIC_DB")),
    }


def safe(fn: Callable, *args, **kwargs) -> Any:
    """Call a panel loader fail-soft: return its result, or ``{"error": …}`` on ANY exception (incl. a
    NO-FETCH ``CacheMiss``). The dashboard renders the error in-panel so one failure never blanks the page."""
    try:
        return fn(*args, **kwargs)
    except Exception as e:  # noqa: BLE001 — a monitoring surface must degrade, never crash
        return {"error": f"{type(e).__name__}: {e}"}


# ── small helpers ─────────────────────────────────────────────────────────────────────────────
def _rows(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _scalar(conn, sql: str, params: tuple = ()):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def _parse_dt(s: Any) -> datetime | None:
    """Parse an ISO timestamp (tz-aware or the naive ``datetime('now')`` form) → tz-aware UTC, or None."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s))
    except (ValueError, TypeError):
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def run_start_map(conn, run_ids) -> dict[str, str]:
    """``{run_id: started_at}`` for the given runs (read-only), so the UI can print an ET date beside every
    run id it shows (issue #354). Keys are strings (JSON object keys); unknown/NULL runs are omitted."""
    ids = sorted({int(i) for i in run_ids if isinstance(i, int) and not isinstance(i, bool)})
    out: dict[str, str] = {}
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT id, started_at FROM runs WHERE id IN ({marks})", tuple(chunk)):
            if r[1]:
                out[str(r[0])] = r[1]
    return out


def run_kind(mode: Any) -> str:
    """The pipeline layer a ``runs.mode`` belongs to: the PAPER/LIVE trade cycle is the L1 council run,
    DISCOVERY is the L0 framer; anything else keeps its raw mode rather than being mislabelled L1."""
    return {"PAPER": "L1", "LIVE": "L1", "DISCOVERY": "L0"}.get(str(mode), str(mode or "run"))


def run_kind_map(conn, run_ids) -> dict[str, str]:
    """``{run_id: kind}`` derived from ``runs.mode`` (read-only) — pairs with ``run_start_map`` so the UI never
    hardcodes which layer a run id belongs to (issue #354)."""
    ids = sorted({int(i) for i in run_ids if isinstance(i, int) and not isinstance(i, bool)})
    out: dict[str, str] = {}
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT id, mode FROM runs WHERE id IN ({marks})", tuple(chunk)):
            out[str(r[0])] = run_kind(r[1])
    return out


def run_label(run_id: Any, started_at: Any, kind: str) -> str:
    """``"L1 #1816 · Mon 2026-10-26 15:45 ET"`` — the SAME string ``ui/src/data/runLabel.ts`` prints, for run ids
    the backend bakes into prose (T4 details). ET always (the market's clock), never the UTC the DB stores."""
    dt = _parse_dt(started_at)
    stamp = dt.astimezone(_ET).strftime("%a %Y-%m-%d %H:%M ET") if dt else "date unavailable"
    return f"{kind} #{run_id} \u00b7 {stamp}"


def _age_hours(s: Any, *, now: datetime) -> float | None:
    dt = _parse_dt(s)
    return None if dt is None else (now - dt).total_seconds() / 3600.0


def _bootstrap_p95_ci(xs: list[float], *, iters: int = 2000, seed: int = 0, min_n: int = MIN_CI_N) -> dict:
    """Per-book p95 + a single-sample bootstrap 90% CI (the §5 descriptive read — NOT a gap verdict). Below
    ``min_n`` the CI is SUPPRESSED + flagged (a small-n percentile bootstrap reads deceptively tight; the real
    arm matures LAST). ``n`` is always shown alongside."""
    arr = np.asarray([float(x) for x in xs], dtype=float)
    n = arr.size
    if n == 0:
        return {"n": 0, "p95": None, "ci90": None, "flag": "accruing — n=0"}
    p95 = float(np.percentile(arr, 95))
    if n < min_n:
        return {"n": n, "p95": round(p95, 4), "ci90": None, "flag": f"small-n (<{min_n}) — CI suppressed"}
    rng = np.random.default_rng(seed)
    boots = [float(np.percentile(rng.choice(arr, n), 95)) for _ in range(iters)]
    lo, hi = np.percentile(boots, [5, 95])
    return {"n": n, "p95": round(p95, 4), "ci90": [round(float(lo), 4), round(float(hi), 4)], "flag": None}


# ── market-aware staleness (pure datetime; the two beats have different cadences) ───────────────
def _et_date(ts):
    """ET calendar date of a timestamp, or None."""
    dt = _parse_dt(ts)
    return None if dt is None else dt.astimezone(_ET).date()


def _most_recent_due_l1_date(now_et: datetime):
    """ET date of the most recent 15:45-ET L1 slot already DUE (now ≥ slot + grace), walking back across
    weekends, NYSE holidays and half days (the market is shut by 15:45 on an early close, so no council runs
    and none is due); None if none in the last ~8 days."""
    grace = timedelta(minutes=_L1_GRACE_MIN)
    day = now_et
    for _ in range(8):
        slot = day.replace(hour=_L1_SLOT_HM[0], minute=_L1_SLOT_HM[1], second=0, microsecond=0)
        close = nyse_calendar.session_close(day.date())
        if close is not None and slot.time() < close and now_et >= slot + grace:
            return slot.date()
        day -= timedelta(days=1)
    return None


def council_session_stale(last_council_ts, *, now: datetime | None = None) -> str:
    """Market-aware staleness for the daily L1/council cadence (15:45 ET on NYSE full trading days). OFFLINE
    if never run; STALE iff a full-day 15:45-ET slot has come DUE on a date strictly after the last council
    run's date; else ONLINE. ``last_council_ts`` is the run started_at — a same-day catch-up before the slot still counts
    (date-based), so a Persistent catch-up doesn't false-alarm. Pure datetime (no fetch)."""
    now = now or datetime.now(UTC)
    last_date = _et_date(last_council_ts)
    if last_date is None:
        return "OFFLINE"
    due_date = _most_recent_due_l1_date(now.astimezone(_ET))
    if due_date is None:
        return "ONLINE"
    return "STALE" if last_date < due_date else "ONLINE"


def cycle_session_stale(last_cycle_ts, *, now: datetime | None = None) -> str:
    """Market-aware staleness for the L1∪L2 loop liveness (L2 monitor every ~30 min across 09:00–16:00 ET
    weekdays). OFFLINE if never run; ONLINE outside the RTH cadence window / weekends (nothing scheduled);
    inside it, STALE iff the last loop run is older than one L2 interval + slack — the intraday-stall the flat
    age threshold never caught. Holidays are never due; on an early close the window ends at the close.
    Pure datetime (no fetch)."""
    now = now or datetime.now(UTC)
    last = _parse_dt(last_cycle_ts)
    if last is None:
        return "OFFLINE"
    now_et = now.astimezone(_ET)
    (oh, om), (ch, cm) = _L2_WINDOW_HM
    session_close = nyse_calendar.session_close(now_et.date())
    if session_close is None:  # weekend or NYSE holiday → nothing is expected
        return "ONLINE"
    open_dt = now_et.replace(hour=oh, minute=om, second=0, microsecond=0)
    # the window ends at the L2 cutoff or the early close, whichever is first
    close_dt = min(now_et.replace(hour=ch, minute=cm, second=0, microsecond=0),
                   now_et.replace(hour=session_close.hour, minute=session_close.minute, second=0, microsecond=0))
    # don't expect freshness in the first interval+slack of the window, or after close
    if now_et < open_dt + timedelta(minutes=_L2_STALE_MIN) or now_et >= close_dt:
        return "ONLINE"
    return "STALE" if (now - last).total_seconds() / 60.0 > _L2_STALE_MIN else "ONLINE"


def _most_recent_due_l2_slot(now_et: datetime) -> datetime | None:
    """The most recent L2 timer slot already DUE (now ≥ slot + grace) on an NYSE trading day, walking back across
    weekends and holidays; None if none in the last ~8 days. Half days keep every slot: the timer fires them all
    (the monitor runs mark-only once the market is shut), so each still records a run."""
    grace = timedelta(minutes=_L2_GRACE_MIN)
    day = now_et
    for _ in range(8):
        if nyse_calendar.session_close(day.date()) is not None:
            for h, m in reversed(_L2_SLOTS_HM):
                slot = day.replace(hour=h, minute=m, second=0, microsecond=0)
                if now_et >= slot + grace:
                    return slot
        day = (day - timedelta(days=1)).replace(hour=23, minute=59)
    return None


def l2_session_stale(last_l2_ts, *, now: datetime | None = None) -> str:
    """Market-aware staleness for the L2 monitor's OWN runs (#376). OFFLINE if never run; STALE iff its most
    recent due slot is after the last L2 run, so a monitor that died at 11:00 stays STALE overnight and over the
    weekend (``cycle_session_stale`` forgets once the window closes, and the 15:45 L1 refreshes the shared beat);
    else ONLINE. Pure datetime (no fetch)."""
    now = now or datetime.now(UTC)
    last = _parse_dt(last_l2_ts)
    if last is None:
        return "OFFLINE"
    slot = _most_recent_due_l2_slot(now.astimezone(_ET))
    if slot is None:
        return "ONLINE"
    return "STALE" if last < slot else "ONLINE"


def system_status(snap: dict) -> dict:
    """Collapse the snapshot's health signals into ONE glanceable verdict + the things that want a look.
    Defensive: a missing/errored panel is handled, and an errored panel is ITSELF flagged (a green banner
    must never sit above fail-soft error boxes). Returns {level: success|warn|error, headline, issues}."""
    issues: list[str] = []
    critical = False
    header = snap.get("header") or {}
    risk = snap.get("risk") or {}
    council = snap.get("council") or {}

    if isinstance(header, dict) and not header.get("error"):
        if header.get("kill_switch_engaged"):
            issues.append("🛑 KILL switch ENGAGED")
            critical = True
        if header.get("schema_warning"):
            issues.append(f"schema {header.get('schema_version')}≠{header.get('schema_expected')}")
        for key in ("cycle", "council", "discovery"):
            beat = header.get(key) or {}
            if beat.get("status") and beat["status"] != "ONLINE":
                issues.append(f"{key} heartbeat {beat['status']}")
    if isinstance(risk, dict) and not risk.get("error"):
        kr = risk.get("kill_rule") or {}
        if kr.get("tripped"):
            issues.append(f"🚨 kill rule TRIPPED ({', '.join(kr.get('reasons') or [])})")
            critical = True
        if (risk.get("cost_cap") or {}).get("tripped"):
            issues.append("cost-cap tripped")
    if isinstance(council, dict) and not council.get("error"):
        v = (council.get("health") or {}).get("verdict")
        if v in ("PARSE_FAIL", "ROUNDTRIP_DEGRADED"):
            issues.append(f"council {v}")
            if v == "PARSE_FAIL":
                critical = True

    errored = sorted(k for k, val in snap.items() if isinstance(val, dict) and val.get("error"))
    if errored:
        issues.append(f"{len(errored)} panel(s) unavailable (fail-soft): {', '.join(errored)}")

    if critical:
        return {"level": "error", "headline": "🔴 Attention required", "issues": issues}
    if issues:
        return {"level": "warn", "headline": "🟡 A few things to check", "issues": issues}

    bits: list[str] = []
    if isinstance(risk, dict) and not risk.get("error"):
        bk = risk.get("book") or {}
        bits.append(f"book {bk.get('open', '?')}/{bk.get('max', '?')}")
    if isinstance(header, dict) and not header.get("error"):
        age = (header.get("cycle") or {}).get("age_hours")
        bits.append("last cycle " + ("—" if age is None else f"{age:.0f}h ago"))
    if isinstance(council, dict) and not council.get("error"):
        v = (council.get("health") or {}).get("verdict")
        if v:
            bits.append(f"council {v}")
    bits.append("KILL off")
    return {"level": "success",
            "headline": "🟢 All systems nominal — " + " · ".join(bits) + " · nothing to action", "issues": []}


# ── A · header / heartbeat / op-health ──────────────────────────────────────────────────────────
# Upcoming actions (issue #306): the next fire of the systemd timer(s) each job actually runs on. The `cycle`
# heartbeat counts every PAPER/LIVE run, the L2 monitor's and the L1 cycle's alike, so its next run is whichever
# of the two timers fires first. The council deliberates only inside L1. Unit names match deploy.sh's prefix.
NEXT_RUN_TIMERS = {"cycle": ("dramatic-options-l2.timer", "dramatic-options-l1.timer"),
                   "council": ("dramatic-options-l1.timer",),
                   "discovery": ("dramatic-options-l0.timer",)}
_NEXT_ELAPSE = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC")


def timer_next_at(unit: str, *, run: Callable = subprocess.run) -> str | None:
    """The timer's next fire as ``YYYY-MM-DD HH:MM:SS`` UTC (the runs.started_at format), read from systemd.
    ``None`` when the timer is not active (PROD's disabled timers, a CI box, no systemd) or on any error —
    a monitoring read, so it degrades, never raises. The timer fires on market holidays too; the cycle then
    exits early, so ``next_at`` is when the job is scheduled, not a promise it trades."""
    try:
        out = run(["systemctl", "show", unit, "--property=ActiveState,NextElapseUSecRealtime",
                   "--timestamp=utc"], capture_output=True, text=True, timeout=3)
    except Exception:  # noqa: BLE001 — fail-soft
        return None
    if getattr(out, "returncode", 1) != 0:
        return None
    props = dict(ln.split("=", 1) for ln in str(out.stdout).splitlines() if "=" in ln)
    if props.get("ActiveState") != "active":
        return None
    m = _NEXT_ELAPSE.search(props.get("NextElapseUSecRealtime", ""))
    return m.group(1) if m else None


def header_status(conn, *, now: datetime | None = None,
                  next_at: Callable[[str], str | None] = timer_next_at) -> dict:
    """Schema + heartbeats + KILL. NOTE: L1 (full cycle) and L2 (monitor) BOTH record mode='PAPER'
    note='paper cycle' (orchestrator.py:488), so they are NOT distinguishable by mode. We surface
    ``last_cycle`` (the L1/L2 loop liveness — a runs row fires even on an empty book) separately from
    ``last_council`` (the run behind the latest council_proposals = the last L1 that actually deliberated)
    and ``mark_staleness`` (max marked_at — null on an empty book). Different questions, kept distinct."""
    now = now or datetime.now(UTC)
    from risk import kill_switch_active

    schema = state.schema_version(conn)
    last_disc = _scalar(conn, "SELECT MAX(started_at) FROM runs WHERE mode='DISCOVERY'")
    last_cycle = _scalar(conn, "SELECT MAX(started_at) FROM runs WHERE mode IN ('PAPER','LIVE')")
    last_council_run = _scalar(conn, "SELECT MAX(run_id) FROM council_proposals")
    last_council = (
        _scalar(conn, "SELECT started_at FROM runs WHERE id=?", (last_council_run,))
        if last_council_run is not None else None
    )
    last_mark = _scalar(conn, "SELECT MAX(marked_at) FROM convexity_positions WHERE marked_at IS NOT NULL")
    mark_age = _age_hours(last_mark, now=now)

    def _beat(ts, key):
        # Tri-state (borrowed from the real_options heartbeat): OFFLINE = never ran (a config/deploy
        # problem) is a DIFFERENT diagnosis from STALE = ran but the timer has gone quiet past its cadence.
        # cycle/council use MARKET-AWARE rules (weekends/holidays don't false-alarm); discovery keeps the flat
        # age threshold (weekly L0). `stale` (= not ONLINE) is kept for back-compat.
        age = _age_hours(ts, now=now)
        if key == "council":
            status = council_session_stale(ts, now=now)
        elif key == "cycle":
            status = cycle_session_stale(ts, now=now)
        elif ts is None:
            status = "OFFLINE"
        elif age is not None and age > STALE_HOURS[key]:
            status = "STALE"
        else:
            status = "ONLINE"
        return {"at": ts, "age_hours": None if age is None else round(age, 1),
                "status": status, "stale": status != "ONLINE", "next_at": nexts.get(key)}

    by_unit = {u: next_at(u) for u in sorted({u for units in NEXT_RUN_TIMERS.values() for u in units})}  # 1 read each
    nexts = {key: min((t for t in (by_unit[u] for u in units) if t), default=None)  # same-format UTC strings
             for key, units in NEXT_RUN_TIMERS.items()}

    # Run mode of the latest trading cycle (issue #302): "PAPER" or "LIVE" — the venue the loop ran on, read
    # from the journal, never inferred from config. None before any cycle.
    mode = _scalar(conn, "SELECT mode FROM runs WHERE mode IN ('PAPER','LIVE') ORDER BY id DESC LIMIT 1")
    return {
        "mode": mode,
        "schema_version": schema,
        "schema_expected": SCHEMA_EXPECTED,
        # Warn ONLY if the DB is BEHIND what a panel renders (schema < expected → the rendered data is
        # missing). A DB AHEAD is fine — a landed-but-unrendered migration doesn't break older panels.
        # (The prior `== ` over-warned on any DB-ahead, e.g. a standing false alarm at schema 15 vs 14
        # after 0015 landed unrendered — 2026-06-26 fix.)
        "schema_ok": schema >= SCHEMA_EXPECTED,
        "schema_warning": (None if schema >= SCHEMA_EXPECTED else
                           f"DB at schema {schema} is BEHIND the {SCHEMA_EXPECTED} a panel renders — "
                           "panels may be stale"),
        "kill_switch_engaged": kill_switch_active(),
        "discovery": _beat(last_disc, "discovery"),
        "cycle": _beat(last_cycle, "cycle"),
        "council": _beat(last_council, "council"),
        "mark_staleness": {"at": last_mark, "age_hours": None if mark_age is None else round(mark_age, 1),
                           "stale": mark_age is not None and mark_age > STALE_HOURS["cycle"]},
        "now": now.isoformat(),
    }


def risk_panel(conn, config: dict) -> dict:
    """Book drawdown vs the kill threshold, open slots vs the cap, per-cluster premium vs the cluster cap, and
    KILL/cost-cap TRIP state (distinct from raw threshold values). Reuses the canonical kill rule."""
    from clock import FixedClock
    from paper_loop import drawdown_since, kill_rule_status
    from risk import kill_switch_active

    book = config.get("convexity_book", {})
    equity = float(book.get("account_equity", 0.0))
    book_budget = equity * float(book.get("book_fraction", 0.0))
    krs = kill_rule_status(conn, config, FixedClock(datetime.now(UTC)))
    _dd, have_marks = state.convexity_book_drawdown(conn, book_budget, since=drawdown_since(config))

    cmap = clusters.load_cluster_map(config)
    cluster_cap = equity * float(book.get("cluster_fraction", 0.0))
    cluster_rows = [
        {"cluster": name, "premium": round(state.cluster_open_premium(conn, members), 2),
         "cap": round(cluster_cap, 2), "frac": (round(state.cluster_open_premium(conn, members) / cluster_cap, 3)
                                                if cluster_cap else None),
         "directions": sorted(state.cluster_open_directions(conn, members))}
        for name, members in sorted(cmap.items())
    ]
    last_health = _scalar(conn, "SELECT council_health FROM runs WHERE council_health IS NOT NULL ORDER BY id DESC LIMIT 1")
    return {
        "kill_switch_engaged": kill_switch_active(),
        "kill_rule": {"tripped": krs.tripped, "reasons": list(krs.reasons),
                      "book_drawdown": round(krs.book_drawdown, 4), "have_marks": have_marks,
                      "drawdown_halt": float(config.get("kill_rule", {}).get("book_drawdown_halt", 0.20)),
                      # #355: DISPLAY-ONLY ok/warn/tripped. `tripped` above stays the kill rule's own verdict.
                      "drawdown_warn": drawdown_warn.WARN_FRACTION,
                      "level": "tripped" if krs.tripped else drawdown_warn.drawdown_level(
                          krs.book_drawdown, float(config.get("kill_rule", {}).get("book_drawdown_halt", 0.20))),
                      # #465: the dry leg's clock (None until the first real fill)
                      "months_dry": krs.months_dry, "dry_since": krs.dry_since, "dry_binds_on": krs.dry_binds_on,
                      "dry_months_halt": config.get("kill_rule", {}).get("dry_months_halt")},
        "cost_cap": {"last_council_health": last_health, "tripped": last_health == "cost_cap",
                     "cap_usd": float(config.get("council", {}).get("cost_cap_usd", 0.0))},
        "book": {"open": state.count_open_convexity_positions(conn),
                 "max": int(book.get("max_open_positions", 15)),
                 "open_premium": round(state.convexity_book_open_premium(conn), 2),
                 "budget": round(book_budget, 2)},
        "clusters": cluster_rows,
    }


def account_panel(conn, config: dict, *, now: datetime | None = None) -> dict:
    """Journal-sourced account/balance visibility (PR-C). KEYLESS by design: the broker number is
    ``runs.equity`` (the live loop records ``client.get_equity()`` every L1/L2 cycle) — never a
    broker/client call from the dashboard. The risk frame is OPERATOR-FROZEN (PREREG §5):
    ``delta_vs_frame`` is informational (render with delta_color='off') and the broker number
    never resizes the frame. ``equity_series`` = per-UTC-day LAST equity (value at MAX(id) among
    that day's non-null-equity PAPER/LIVE rows), date-bounded to the trailing 120 UTC days."""
    now = now or datetime.now(UTC)
    book = config.get("convexity_book", {})
    frame_equity = float(book.get("account_equity", 0.0))
    book_budget = frame_equity * float(book.get("book_fraction", 0.0))
    latest = _rows(conn, "SELECT id, started_at, equity FROM runs WHERE mode IN ('PAPER','LIVE') "
                         "AND equity IS NOT NULL ORDER BY id DESC LIMIT 1")
    broker = latest[0] if latest else None
    series = _rows(conn,
                   "SELECT date(started_at) AS day, equity FROM runs r "
                   "WHERE mode IN ('PAPER','LIVE') AND equity IS NOT NULL "
                   "AND date(started_at) >= date(?, '-120 days') "
                   "AND id = (SELECT MAX(id) FROM runs r2 WHERE r2.mode IN ('PAPER','LIVE') "
                   "          AND r2.equity IS NOT NULL AND date(r2.started_at) = date(r.started_at)) "
                   "ORDER BY day", (now.date().isoformat(),))
    open_premium = state.convexity_book_open_premium(conn)
    age = _age_hours(broker["started_at"], now=now) if broker else None
    pnl = book_pnl(conn)    # once per snapshot: read by both "book" and book_value below
    return {
        "broker_equity": None if broker is None else round(float(broker["equity"]), 2),
        "as_of": None if broker is None else broker["started_at"],
        "run_id": None if broker is None else broker["id"],
        "age_hours": None if age is None else round(age, 1),
        "delta_vs_frame": None if broker is None else round(float(broker["equity"]) - frame_equity, 2),
        "equity_series": [{"day": r["day"], "equity": round(float(r["equity"]), 2)} for r in series],
        "frame": {"frame_equity": round(frame_equity, 2), "book_budget": round(book_budget, 2),
                  "per_name_cap": round(frame_equity * float(book.get("per_name_fraction", 0.0)), 2),
                  "cluster_cap": round(frame_equity * float(book.get("cluster_fraction", 0.0) or 0.0), 2),
                  "max_open": int(book.get("max_open_positions", 15))},
        "headroom": round(book_budget - open_premium, 2),
        # The convexity book's OWN money (issue #302). broker_equity / equity_series above are the WHOLE Alpaca
        # account — at real money it is shared with the operator's stock, Finance and alpha_options (#279), so
        # they are never this book's balance or P&L. This is computed from the book's own journal rows only.
        "book": pnl,
        # The Dramatic book VALUE the console leads with — the same figure /api/hub reports as book.value.
        "book_value": book_value(conn, config, pnl=pnl),
    }


def book_value(conn, config: dict, *, pnl: dict | None = None) -> dict:
    """Frame equity + realized + unrealized, from the book's OWN journal (never the shared broker account).

    Single source for the console (``account.book_value``) and ``/api/hub`` (``book.value``) so the two cannot
    drift. ``value`` is None with a ``note`` when it cannot be stated honestly: no cycle yet, no frame equity
    configured, or an open position with no mark. ``as_of`` is the OLDEST open mark (the value is only as fresh
    as that), or the last cycle when nothing is open — raw journal timestamps, formatted by the caller.
    ``pnl`` is an already-computed ``book_pnl(conn)`` (account_panel passes its own); omitted → computed here."""
    last_run = _scalar(conn, "SELECT MAX(started_at) FROM runs WHERE mode IN ('PAPER','LIVE')")
    if last_run is None:
        return {"value": None, "as_of": None, "note": "no cycle has run yet"}
    frame = float((config.get("convexity_book") or {}).get("account_equity") or 0.0)
    if frame <= 0:
        return {"value": None, "as_of": None, "note": "no frame equity configured"}
    pnl = pnl if pnl is not None else book_pnl(conn)
    if pnl["unmarked"]:
        return {"value": None, "as_of": None,
                "note": f"{pnl['unmarked']} open position(s) unmarked — unrealized P&L unknown"}
    oldest = _scalar(conn, "SELECT MIN(marked_at) FROM convexity_positions "
                           "WHERE status IN ('open','closing') AND marked_at IS NOT NULL")
    return {"value": round(frame + pnl["realized_usd"] + pnl["unrealized_usd"], 2),
            "as_of": oldest or last_run, "note": None}


def book_pnl(conn) -> dict:
    """The real convexity book's own P&L from its journal (issue #302) — never the shared account's equity.

    ``realized_usd`` = Σ realized_pnl over closed positions. ``unrealized_usd`` = Σ (mark × 100 − entry
    premium per contract) × contracts over open/closing positions WITH a mark (``unmarked`` counts the rest,
    so a missing mark is visible, never a silent zero). ``pnl_series`` = per close-day realized P&L with a
    running cumulative. Unrealized has NO history: marks are overwritten each monitor run, not stored per
    day — so the series is realized-only, and says so."""
    closed = _rows(conn, "SELECT date(closed_at) AS day, SUM(realized_pnl) AS pnl, COUNT(*) AS n "
                         "FROM convexity_positions WHERE status='closed' AND realized_pnl IS NOT NULL "
                         "GROUP BY date(closed_at) ORDER BY day")
    live = _rows(conn, "SELECT mark, entry_premium_per_contract AS epc, contracts, total_premium "
                       "FROM convexity_positions WHERE status IN ('open','closing')")
    marked = [r for r in live if r["mark"] is not None]
    unrealized = sum((float(r["mark"]) * 100.0 - float(r["epc"])) * int(r["contracts"]) for r in marked)
    cum = 0.0
    series = []
    for r in closed:
        cum += float(r["pnl"])
        series.append({"day": r["day"], "realized": round(float(r["pnl"]), 2), "cumulative": round(cum, 2),
                       "closed": int(r["n"])})
    return {
        "realized_usd": round(cum, 2),
        "unrealized_usd": round(unrealized, 2),
        "open_premium_usd": round(sum(float(r["total_premium"]) for r in live), 2),
        "positions_open": len(live),
        "unmarked": len(live) - len(marked),
        "positions_closed": sum(int(r["n"]) for r in closed),
        "pnl_series": series,
        "pnl_series_basis": "realized by close day (unrealized marks are not stored per day)",
        "source": "convexity_positions (this book's journal) — never the shared broker account",
    }


_MIX_ROLES = ("proposer", "adversary", "strategist")


def regime_panel(conn, config: dict, *, now: datetime | None = None) -> dict:
    """The configuration-of-record readout (the record-segmentation keys), TWO provenance anchors
    SPLIT-READ: ``feeds`` (data_feed/frame_version — stamped on EVERY run) from the latest
    PAPER/LIVE row; ``council`` (council_health/model_mix — stamped only by L1 council cycles)
    from the latest ``council_health IS NOT NULL`` row (L2 fires ~every 30min with NULL council
    fields, so a single-row read would render empty nearly all day). model_mix non-role keys pass
    through GENERICALLY (this panel owns no other PR's stamp schema). The disagree-veto boolean is
    single-sourced through the canonical ``gate_dualread.disagree_veto_active`` applied to the
    STAMPED date (inclusive end; malformed → inert); days_remaining is display-only and never
    negative. No verdicts — a readout."""
    from gate_dualread import disagree_veto_active

    now = now or datetime.now(UTC)
    feed_row = (_rows(conn, "SELECT id, started_at, frame_version, data_feed FROM runs "
                            "WHERE mode IN ('PAPER','LIVE') ORDER BY id DESC LIMIT 1") or [None])[0]
    council_row = (_rows(conn, "SELECT id, started_at, council_health, model_mix FROM runs "
                               "WHERE council_health IS NOT NULL ORDER BY id DESC LIMIT 1") or [None])[0]

    feeds = {"run_id": None, "as_of": None, "frame_version": None, "equity_bars": None,
             "option_gate": None, "option_monitor": None, "dualread_veto_until": None}
    if feed_row is not None:
        feeds["run_id"], feeds["as_of"] = feed_row["id"], feed_row["started_at"]
        feeds["frame_version"] = feed_row["frame_version"]
        try:
            df = json.loads(feed_row["data_feed"]) if feed_row["data_feed"] else {}
        except (TypeError, ValueError):
            df = {}
        if isinstance(df, dict):
            feeds["equity_bars"] = df.get("equity_bars")
            feeds["option_gate"] = df.get("option_gate")
            feeds["option_monitor"] = df.get("option_monitor")
            feeds["dualread_veto_until"] = df.get("dualread_disagree_veto_until")

    until = feeds["dualread_veto_until"]
    active = disagree_veto_active({"data_feed": {"dualread_disagree_veto_until": until}}, now.date())
    days = None
    if active and until:
        try:
            days = (date.fromisoformat(str(until)) - now.date()).days
        except ValueError:
            days = None

    council = {"run_id": None, "as_of": None, "council_health": None, "models": {}, "extras": {}}
    if council_row is not None:
        council["run_id"], council["as_of"] = council_row["id"], council_row["started_at"]
        council["council_health"] = council_row["council_health"]
        try:
            mix = json.loads(council_row["model_mix"]) if council_row["model_mix"] else {}
        except (TypeError, ValueError):
            mix = {}
        if isinstance(mix, dict):
            # str(v) tolerates a future nested per-role shape (ugly-but-rendered, never a panel error)
            council["models"] = {r: str(mix[r]) for r in _MIX_ROLES if r in mix}
            council["extras"] = {k: str(v) for k, v in mix.items() if k not in _MIX_ROLES}

    return {
        "feeds": feeds,
        "dualread_veto": {"until": until, "active": active, "days_remaining": days},
        "council": council,
        "config": {"conviction_floor": config.get("council", {}).get("conviction_floor", "MODERATE"),
                   "max_candidates": config.get("council", {}).get("max_candidates")},
    }


# ── B/C/E · performance, the null hierarchy, drivers ────────────────────────────────────────────
def _real_multiples_by_origin(conn) -> dict[str, list[float]]:
    """Real-book closed realized multiples split by ORIGIN via a LEFT join (a hand-seed predates sentinels
    and may have NO proposal row / a null sentinel_id ⇒ 'hand_seed'; only a non-null sentinel_id ⇒ 'sentinel')."""
    out: dict[str, list[float]] = {"hand_seed": [], "sentinel": [], "backfill": []}
    for r in conn.execute(
        "SELECT p.total_premium AS tp, p.realized_pnl AS pnl, cp.sentinel_id AS sid, p.rationale AS rat "
        "FROM convexity_positions p LEFT JOIN council_proposals cp ON p.proposal_id = cp.id "
        "WHERE p.status='closed' AND p.realized_pnl IS NOT NULL AND p.total_premium > 0"
    ):
        # PREREG §5 amendment 2026-11-03: a ranked-backfill entry is its own origin, whatever its provenance.
        origin = "backfill" if '"origin": "backfill"' in str(r["rat"] or "") else (
            "sentinel" if r["sid"] is not None else "hand_seed")
        out[origin].append((float(r["tp"]) + float(r["pnl"])) / float(r["tp"]))
    return out


def premium_bled(conn) -> dict:
    """Premium PAID vs BLED (PREREG §7), shown REALIZED and RUNNING — closed-only is n=0 for months, so the
    running figure (realized + mark-decay-on-open) is the live read. DEFINITIONS (hand-checked):
      paid          = Σ total_premium over booked (open/closing/closed; pending not yet paid, cancelled excluded)
      realized_bled = Σ max(0, −realized_pnl) over CLOSED      (premium lost on a closed bet)
      running_bled  = realized_bled + Σ max(0, total_premium − mark·contracts·100) over OPEN/closing (decay so far)
      running_fraction = running_bled / paid
    """
    paid = float(_scalar(conn, "SELECT COALESCE(SUM(total_premium),0) FROM convexity_positions "
                               "WHERE status IN ('open','closing','closed')") or 0.0)
    realized = 0.0
    for r in conn.execute("SELECT realized_pnl FROM convexity_positions WHERE status='closed' AND realized_pnl IS NOT NULL"):
        realized += max(0.0, -float(r["realized_pnl"]))
    running = realized
    for r in conn.execute("SELECT total_premium, mark, contracts FROM convexity_positions WHERE status IN ('open','closing')"):
        if r["mark"] is not None:
            mark_val = float(r["mark"]) * int(r["contracts"]) * 100.0
            running += max(0.0, float(r["total_premium"]) - mark_val)
    return {
        "paid": round(paid, 2),
        "realized_bled": round(realized, 2),
        "running_bled": round(running, 2),
        "running_fraction": (round(running / paid, 4) if paid > 0 else None),
        "realized_fraction": (round(realized / paid, 4) if paid > 0 else None),
    }


def hit_rate(conn) -> dict:
    """Fraction of CLOSED real positions with realized_pnl > 0 (cheap; pairs with the calibration break-even p*)."""
    closed = int(_scalar(conn, "SELECT COUNT(*) FROM convexity_positions WHERE status='closed' AND realized_pnl IS NOT NULL") or 0)
    hits = int(_scalar(conn, "SELECT COUNT(*) FROM convexity_positions WHERE status='closed' AND realized_pnl > 0") or 0)
    return {"closed": closed, "hits": hits, "hit_rate": (round(hits / closed, 4) if closed else None)}


def performance_panel(conn) -> dict:
    """Per-book realized-multiple tails (REUSE) + per-book p95+CI + per-origin real split + bled + hit-rate.
    All accruing-aware (empty → n=0). The null GAP VERDICT is NOT computed here — deferred to the blind/mature
    null layer (PREREG §5); this surfaces the substrate (per-book p95+CI side-by-side) the eye reads."""
    tails = shadow_book.tail_report(conn)        # {real, shadow_<origin>, shadow_all}
    tails.update(fixed_basket.tail_report(conn))  # {nogate_union_nogate, nogate_basket_nogate}
    cis = {
        "real": _bootstrap_p95_ci(state.convexity_realized_multiples(conn)),
        "shadow_all": _bootstrap_p95_ci([m for ms in state.shadow_realized_multiples(conn).values() for m in ms]),
    }
    fb_all = state.fixed_basket_realized_multiples(conn)
    for book, ms in fb_all.items():
        cis[f"nogate_{book}"] = _bootstrap_p95_ci(ms)
    # Issue #352 (display of #276): the same p95s read WITHOUT the tagged wrong-side positions, so the UI can
    # show the in-frame figure first and the with-legacy one beside it. A book with no in-frame rows is n=0.
    cis["real_in_frame"] = _bootstrap_p95_ci(state.convexity_realized_multiples(conn, in_frame_only=True))
    cis["shadow_all_in_frame"] = _bootstrap_p95_ci(
        [m for ms in state.shadow_realized_multiples(conn, in_frame_only=True).values() for m in ms])
    fb_in = state.fixed_basket_realized_multiples(conn, in_frame_only=True)
    for book in fb_all:
        cis[f"nogate_{book}_in_frame"] = _bootstrap_p95_ci(fb_in.get(book, []))
    # #586: the null-book p95s again WITHOUT the corporate-action settlements (with / without, never deleted).
    cis["shadow_all_excl_corporate_action"] = _bootstrap_p95_ci(
        [m for ms in state.shadow_realized_multiples(conn, without_corporate_action=True).values() for m in ms])
    fb_ex = state.fixed_basket_realized_multiples(conn, without_corporate_action=True)
    for book in fb_all:
        cis[f"nogate_{book}_excl_corporate_action"] = _bootstrap_p95_ci(fb_ex.get(book, []))
    return {
        "tails": tails,
        "p95_ci": cis,  # the §5 "see the overlap" substrate; no gap verdict
        "real_by_origin": {o: shadow_book.tail_summary(ms) for o, ms in _real_multiples_by_origin(conn).items()},
        "premium_bled": premium_bled(conn),
        "hit_rate": hit_rate(conn),
        # Issue #276: the tagged wrong-side positions; the tails carry `*_in_frame` twins read WITHOUT them.
        "outside_frame": state.outside_frame_positions(conn),
        "caveat": "Tails/CIs are FORWARD calibration substrate, never a pass-gate (§6). "
                  "parse_fail runs are censored from the council-marginal (real−shadow) read.",
    }


def null_hierarchy(conn) -> dict:
    """The inferential chain made legible (PREREG_FIXED_BASKET_NULL §2): which contrasts are CLEAN one-variable
    steps vs BUNDLED — rendered as side-by-side per-book p95+CIs + resolved counts + the censored-run count, so
    the operator sees maturity and which step is clean. No gap is computed."""
    real_ms = state.convexity_realized_multiples(conn)
    shadow_ms = [m for ms in state.shadow_realized_multiples(conn).values() for m in ms]
    fb = state.fixed_basket_realized_multiples(conn)
    censored = int(_scalar(conn, "SELECT COUNT(*) FROM runs WHERE council_health='parse_fail'") or 0)
    return {
        "steps": [
            {"name": "gate (shadow − 3A)", "clean": True,
             "arms": {"shadow": _bootstrap_p95_ci(shadow_ms),
                      "3A": _bootstrap_p95_ci(fb.get("union_nogate", []))}},
            {"name": "council (real − shadow)", "clean": True, "censored_parse_fail_runs": censored,
             "arms": {"real": _bootstrap_p95_ci(real_ms), "shadow": _bootstrap_p95_ci(shadow_ms)}},
            {"name": "apparatus (real − 3B)", "clean": False, "bundled": "universe AND caps differ",
             "arms": {"real": _bootstrap_p95_ci(real_ms),
                      "3B": _bootstrap_p95_ci(fb.get("basket_nogate", []))}},
        ],
        "note": "CLEAN steps differ in ONE variable; the bundled read is descriptive. The VERDICT (significance) "
                "belongs to the blind/mature null layer — this is plumbing (T4 #2: 'plumbing, not significance').",
    }


def cheapness_watch_panel(conn, config: dict | None = None) -> dict:
    """Finding #1's cheapness-watch (PREREG_CHEAPNESS_WATCH) — the §2.1 break/window/never_cheap state
    machine + the §7.1 verdict (N-floor + rate-close) + per-name latest state. DIAGNOSTIC:
    ``insufficient_N`` is the EXPECTED reading (qualifying stale∧catchable breaks are conjunctively rare),
    interpretable only once curation gives the cohort break-CAPABLE names (the §2.1.7 precondition).

    §2.1.8: ``latest_by_name`` carries the per-row classifier **state** (cheap / not_cheap / degenerate_iv /
    unmeasurable / no_structure) beside ``iv_rv`` — so a degenerate row that still stores ``cheap=1`` does
    NOT contradict the verdict (the row and the verdict agree). Plus the new degenerate/censoring counts."""
    import cheapness_watch

    bounds = cheapness_watch.bounds_from_config(config)
    rep = cheapness_watch.cheapness_report(conn, bounds=bounds)
    latest = _rows(
        conn,
        "SELECT cw.symbol, cw.as_of, cw.cheap, cw.iv_rv, cw.atm_iv, cw.wing_iv, cw.otm_skew, "
        "cw.marker_age_days FROM cheapness_watch cw "
        "JOIN (SELECT symbol, MAX(as_of) m FROM cheapness_watch GROUP BY symbol) t "
        "ON cw.symbol = t.symbol AND cw.as_of = t.m ORDER BY cw.symbol",
    )
    for r in latest:
        r["state"] = cheapness_watch._classify(r, bounds)   # §2.1.8 — row state agrees with the verdict
    rep["latest_by_name"] = latest
    # §7.1a (2026-10-16): with the L1 marker refresh on, the council's markers are recomputed every cycle, so the
    # stale-marker race this verdict measures no longer exists for the council (#321). Say so beside the verdict.
    import marker_refresh

    refresh = marker_refresh.mode(config or {})
    rep["marker_refresh"] = refresh
    if refresh != "off":
        rep["verdict_note"] = (f"council.marker_refresh={refresh}: the council's markers are recomputed at every L1 "
                               "(PREREG_FRESH_INFLECTION_FUNNEL §7.1a), so the staleness lag this verdict compares "
                               "against is ~0 for the council — the verdict is moot as an argument about the refresh.")
    return rep


def null_attempts_panel(conn, run_id: int | None = None) -> dict:
    """Per-name booking-attempt telemetry for the capped null books (migration 0018) — the
    replay/grade surface for the cap-regime-bundled real−shadow read. Read-only: the latest
    (or given) run's walk, in attempt order, per book, plus per-reason counts. Empty before the
    first post-0018 booking cycle (deployed 2026-07-03; the first live rows arrive Mon 07-06)."""
    if run_id is None:
        row = conn.execute("SELECT MAX(run_id) AS r FROM null_book_attempts").fetchone()
        run_id = row["r"] if row and row["r"] is not None else None
    if run_id is None:
        return {"run_id": None, "books": {}, "note": "no attempt rows yet (pre-0018 or no booking cycle)"}
    books: dict[str, dict] = {}
    for r in _rows(
        conn,
        "SELECT book, attempt_idx, symbol, direction, origin, outcome, "
        "entry_premium_per_contract FROM null_book_attempts WHERE run_id = ? "
        "ORDER BY book, attempt_idx",
        (run_id,),
    ):
        b = books.setdefault(r["book"], {"rows": [], "counts": {}})
        b["rows"].append(r)
        b["counts"][r["outcome"]] = b["counts"].get(r["outcome"], 0) + 1
    return {"run_id": run_id, "books": books}


def reserve_panel(conn, run_id: int | None = None) -> dict:
    """The gate-cheap reserve's per-cycle provenance (PREREG gate_cheap_reserve §6, read-only):
    which judged names were RESERVE- vs RANK-selected (from the persisted rationale JSON) and
    whether the run carries the ``union_rank:cheap_reserve_v1`` stamp. Empty selection lists +
    absent stamp = the reserve was OFF (or the run pre-dates the deploy)."""
    if run_id is None:
        row = conn.execute("SELECT MAX(run_id) AS r FROM council_proposals").fetchone()
        run_id = row["r"] if row and row["r"] is not None else None
    if run_id is None:
        return {"run_id": None, "stamp": None, "reserve": [], "rank": [], "unlabeled": []}
    def _parse(raw):
        if isinstance(raw, dict):
            return raw
        try:
            d = json.loads(raw) if raw else {}
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001 — an unreadable cell renders as unlabeled, never raises
            return {}

    stamp = None
    run = conn.execute("SELECT model_mix FROM runs WHERE id = ?", (run_id,)).fetchone()
    if run and run["model_mix"]:
        stamp = _parse(run["model_mix"]).get("union_rank")
    reserve, rank, fairness, unlabeled = [], [], [], []
    for r in _rows(
        conn,
        "SELECT symbol, conviction, status, rationale FROM council_proposals WHERE run_id = ? "
        "ORDER BY id",
        (run_id,),
    ):
        sel = _parse(r["rationale"]).get("selection")
        entry = {"symbol": r["symbol"], "conviction": r["conviction"], "status": r["status"]}
        (reserve if sel == "reserve" else rank if sel == "rank"
         else fairness if sel == "fairness" else unlabeled).append(entry)
    return {"run_id": run_id, "stamp": stamp, "reserve": reserve, "rank": rank,
            "fairness": fairness, "unlabeled": unlabeled}


# ── curation tools (the keyless dashboard panel — DRAFTS only, never fetches/writes) ──────────────

_TICKER_RE = re.compile(r"^[A-Z][A-Z.]{0,6}$")
_THEME_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")


def _sanitize_tickers(raw: str) -> list[str]:
    """Free-text → clean uppercase tickers only (deduped, order-preserving). The rendered screen command is
    pasted into a shell, so any token that isn't a clean ticker (letters/dot) is DROPPED — no shell
    metacharacter (`;`, `|`, `$`, `/`, `-`, space, quote) can survive into the command."""
    out: list[str] = []
    seen: set[str] = set()
    for tok in re.split(r"[\s,]+", (raw or "").strip().upper()):
        if tok and _TICKER_RE.match(tok) and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def build_screen_command(raw_tickers: str) -> dict:
    """Build the box-side feasibility-screen command from free-text tickers (the keyless curation panel).
    PURE — no fetch, no write, no keys; the operator runs the returned command on the box (where keys live).
    Returns {tickers, command, dropped}."""
    tickers = _sanitize_tickers(raw_tickers)
    raw_count = len([t for t in re.split(r"[\s,]+", (raw_tickers or "").strip()) if t])
    command = ("cd ~/dramatic_options && PYTHONPATH=. venv/bin/python "
               "scripts/probe_basket_feasibility.py " + " ".join(tickers)) if tickers else ""
    return {"tickers": tickers, "command": command, "dropped": max(0, raw_count - len(tickers))}


def cluster_names(config: dict) -> list[str]:
    """The existing cluster keys (for the new-theme cluster picker). Static config map; no fetch/keys."""
    try:
        return sorted(clusters.load_cluster_map(config).keys())
    except Exception:  # noqa: BLE001 — the picker degrades to free-text on any config issue
        return []


def build_theme_entry(*, name: str, cluster: str, thesis: str, falsifier: str,
                      source: str | list[str], today: str | None = None,
                      known_clusters: list[str] | None = None, added_label: str = "dashboard draft") -> dict:
    """Draft a ``universe_register.json`` theme entry (the §11 ingestion shape) from form input. PURE; the
    dashboard DISPLAYS this JSON for a PR — it NEVER writes the register (admission runs source∩screen∩OTM
    + the gate disposes on cheapness). Returns {key, entry, json, valid, problems, warnings}.

    ``known_clusters`` (the enforcement-map keys, i.e. ``cluster_names(config)``): when given and the chosen
    ``cluster_default`` is NOT among them, a WARNING (not a blocker — a new cluster is allowed) flags that
    the names will get the $1k per-name cap, NOT the $2k cluster cap, until ``clusters.py`` is also wired —
    the silent risk-frame divergence a PR reviewer would otherwise miss because the entry *looks* correct."""
    key = (name or "").strip().lower().replace(" ", "_")
    today = today or datetime.now(UTC).date().isoformat()
    if isinstance(source, str):
        sources = [source.strip()] if source.strip() else []
    else:
        sources = [s.strip() for s in (source or []) if s and s.strip()]   # multi-ETF themes
    problems: list[str] = []
    if not _THEME_NAME_RE.match(key):
        problems.append("name must be snake_case (a-z, then a-z/0-9/_)")
    if not (thesis or "").strip():
        problems.append("thesis required")
    if not (falsifier or "").strip():
        problems.append("falsifier required (what would kill the thesis)")
    if not sources:
        problems.append("source required (the mechanical constituent source, e.g. an ETF holdings file)")
    cluster_default = (cluster or "").strip() or key
    warnings: list[str] = []
    if known_clusters is not None and cluster_default not in known_clusters:
        warnings.append(
            f"cluster '{cluster_default}' is NOT in the enforcement map (clusters.py) — its names get the "
            f"$1k per-name cap, NOT the $2k cluster correlation cap, until clusters.py is wired.")
    entry = {
        "provenance": "operator",
        "added": f"{today} ({added_label})",
        "thesis": (thesis or "").strip(),
        "falsifier": (falsifier or "").strip(),
        "sources": sources,
        "cluster_default": cluster_default,
    }
    return {"key": key, "entry": entry, "valid": not problems, "problems": problems,
            "warnings": warnings, "json": json.dumps({key: entry}, indent=2)}


def attribution_panel(conn, config: dict) -> dict:
    """Drivers (E): per-origin tails (above) + per-theme/cluster realized & RUNNING P&L + Brier (strategist
    final, REUSE the column) + per-role CONTRIBUTION Brier (REUSE scoring.agent_contribution, recomputed
    read-only). All resolved-gated ⇒ accruing."""
    cmap = clusters.load_cluster_map(config)
    by_theme: dict[str, dict] = {}
    by_cluster: dict[str, dict] = {}

    def _acc(d: dict, key: str, realized: float, running: float):
        slot = d.setdefault(key, {"realized": 0.0, "running": 0.0, "n": 0})
        slot["realized"] += realized
        slot["running"] += running
        slot["n"] += 1

    for r in conn.execute(
        "SELECT theme, symbol, status, total_premium, realized_pnl, mark, contracts FROM convexity_positions "
        "WHERE status IN ('open','closing','closed')"
    ):
        if r["status"] == "closed" and r["realized_pnl"] is not None:
            realized = float(r["realized_pnl"])
            running = realized
        else:
            realized = 0.0
            mark_val = (float(r["mark"]) * int(r["contracts"]) * 100.0) if r["mark"] is not None else float(r["total_premium"])
            running = mark_val - float(r["total_premium"])
        _acc(by_theme, r["theme"] or "?", realized, running)
        cl = clusters.cluster_of(r["symbol"], cmap) or "(unclustered)"
        _acc(by_cluster, cl, realized, running)

    for d in (by_theme, by_cluster):
        for v in d.values():
            v["realized"] = round(v["realized"], 2)
            v["running"] = round(v["running"], 2)

    # Brier: strategist FINAL conviction (the persisted column) + per-role contribution (recompute).
    proposal_briers = [float(r["brier"]) for r in conn.execute(
        "SELECT brier FROM council_proposals WHERE brier IS NOT NULL")]
    ctp = config.get("council", {}).get("conviction_to_prob")
    role_acc: dict[str, list[float]] = {}
    for p in conn.execute("SELECT id, direction, outcome FROM council_proposals WHERE outcome IS NOT NULL"):
        aos = [SimpleNamespace(role=a["role"], stance=a["stance"], confidence=a["confidence"])
               for a in conn.execute("SELECT role, stance, confidence FROM council_agent_outputs WHERE proposal_id=?", (p["id"],))]
        for role, b in agent_contribution(aos, int(p["outcome"]), p["direction"], ctp).items():
            role_acc.setdefault(role, []).append(b)
    return {
        "pnl_by_theme": by_theme,
        "pnl_by_cluster": by_cluster,
        "proposal_brier": {"n": len(proposal_briers),
                           "mean": round(sum(proposal_briers) / len(proposal_briers), 4) if proposal_briers else None},
        "role_contribution_brier": {role: {"n": len(bs), "mean": round(sum(bs) / len(bs), 4)}
                                    for role, bs in role_acc.items()},
    }


# ── F · funnel / bottleneck / cost ──────────────────────────────────────────────────────────────
_VETO_ORDER = ("veto-cluster-cap", "veto-sentinel-slots", "veto-eligibility", "veto-iv-gate",
               "veto-sizing", "veto-fill")
_OPENED = ("open", "submit-pending")


def funnel_panel(conn, *, run_id: int | None = None) -> dict:
    """The L1 DECISION funnel (the SPEC §4 bottleneck view) for the latest full cycle: proposed → evaluated →
    by veto stage → opened, plus WASTED LLM SPEND (proposals later vetoed at eligibility/iv-gate — the council
    runs BEFORE the gate, verified paper_loop.py:252-304). The L0 discovery funnel surfaces the DB-persisted
    stages (surfaced/controls/framed); scanned/cleared are journal-only (noted)."""
    if run_id is None:
        # Anchor to the latest COUNCIL session: a session whose candidates all stopped before the gate has
        # ZERO convexity_eval rows, so MAX(convexity_eval.run_id) silently pinned this card to the last run
        # that reached the gate (#508, June) for months. The gate-less fallback keeps pre-council DBs working.
        run_id = _scalar(conn, "SELECT MAX(run_id) FROM council_proposals") \
            or _scalar(conn, "SELECT MAX(run_id) FROM convexity_eval")
    decisions = {r["decision"]: r["n"] for r in conn.execute(
        "SELECT decision, COUNT(*) AS n FROM convexity_eval WHERE run_id=? GROUP BY decision", (run_id,))} if run_id else {}
    proposed = int(_scalar(conn, "SELECT COUNT(*) FROM council_proposals WHERE run_id=?", (run_id,)) or 0) if run_id else 0
    evaluated = sum(decisions.values())
    opened = sum(decisions.get(d, 0) for d in _OPENED)
    wasted_llm = int(_scalar(
        conn,
        "SELECT COUNT(*) FROM convexity_eval WHERE run_id=? AND proposal_id IS NOT NULL "
        "AND decision IN ('veto-eligibility','veto-iv-gate')", (run_id,)) or 0) if run_id else 0

    last_disc_run = _scalar(conn, "SELECT MAX(run_id) FROM sentinel_candidates")
    discovery = {
        "run_id": last_disc_run,
        "surfaced": int(_scalar(conn, "SELECT COUNT(*) FROM sentinel_candidates WHERE run_id=? AND kind='sentinel'", (last_disc_run,)) or 0) if last_disc_run else 0,
        "controls": int(_scalar(conn, "SELECT COUNT(*) FROM sentinel_candidates WHERE run_id=? AND kind='control'", (last_disc_run,)) or 0) if last_disc_run else 0,
        "note": "scanned/cleared are journal-only (not persisted) — partial funnel by design",
    }
    return {
        "l1_decision": {"run_id": run_id, "proposed": proposed, "evaluated": evaluated,
                        "by_decision": decisions, "opened": opened, "wasted_llm_spend": wasted_llm,
                        "veto_order": list(_VETO_ORDER)},
        "l0_discovery": discovery,
    }


def _rationale(raw) -> dict:
    """Parse a council_proposals.rationale JSON cell → dict, fail-soft ({} on any error — never raises)."""
    if not raw:
        return {}
    try:
        d = json.loads(raw) if isinstance(raw, str) else raw
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def council_stage_funnel(conn, config: dict, *, run_id: int | None = None) -> dict:
    """The COUNCIL-STAGE breakout — where INSIDE the 3-role debate names die (upstream of
    ``funnel_panel``'s deterministic-gate funnel; the binding constraint on a first entry). Reconstructs
    the PRE-coercion include: ``debate.run_candidate`` mutates the strategist dict in place so a
    criteria-veto persists as ``include=False ∧ criteria_veto=True`` — so the veto + floor are real,
    visible stages. Anchored on the latest COUNCIL run (NOT ``convexity_eval`` — an L2 run has no
    proposals). Read-only; never raises.

    The tri-criteria LEGS are mixed-source by design: the structural leg reads the RESOLVED
    ``structural_vs_fad`` COLUMN (matches the §10.7 enforcement's strategist-or-proposer fallback);
    ``under_narrated``/``at_inflection`` read the rationale JSON (no columns exist). Legs are counted
    OVER the deliberated set only (the booleans are meaningless on a pre-strategist drop)."""
    if run_id is None:
        run_id = latest_council_run(conn)
    if run_id is None:
        return {"run_id": None, "empty": True}
    floor = (config.get("council", {}) or {}).get("conviction_floor", "MODERATE")
    rows = _rows(conn, "SELECT conviction, structural_vs_fad, status, rationale "
                       "FROM council_proposals WHERE run_id=?", (run_id,))
    proposed = len(rows)
    ungrounded = abstained = asserted = 0
    include_raw = criteria_vetoed = post_veto_include = below_floor = to_gate = 0
    structural = under_narrated = at_inflection = 0
    for r in rows:
        rat = _rationale(r["rationale"])
        strat = rat.get("strategist")
        if isinstance(strat, dict):                     # reached the strategist (deliberated)
            asserted += 1
            inc = strat.get("include") is True
            veto = strat.get("criteria_veto") is True
            if inc or veto:
                include_raw += 1                        # the PRE-coercion include
            if veto:
                criteria_vetoed += 1
            if inc:
                post_veto_include += 1
                if passes_floor(r["conviction"], floor):
                    to_gate += 1
                else:
                    below_floor += 1
            if str(r["structural_vs_fad"]) == "structural":
                structural += 1
            if strat.get("under_narrated") is True:
                under_narrated += 1
            if strat.get("at_inflection") is True:
                at_inflection += 1
        elif rat.get("dropped") == "ungrounded (no numeric evidence)":
            ungrounded += 1
        elif rat.get("dropped") == "proposer abstained (NEUTRAL)":
            abstained += 1
    other = proposed - asserted - ungrounded - abstained
    # The TRUE consistency bridge (a self-check on the reconstruction): the reconstructed survivors must
    # equal the status-recorded survivors (both from the SAME select_for_trade call in wiring.py),
    # independent of whether the cycle ran. NOT to_gate==evaluated (that breaks on a post-council close).
    survivors_by_status = int(_scalar(
        conn, "SELECT COUNT(*) FROM council_proposals WHERE run_id=? AND status IN ('proposed','traded')",
        (run_id,)) or 0)
    return {
        "run_id": run_id, "empty": False, "floor": floor,
        "stages": {"proposed": proposed, "asserted": asserted, "ungrounded": ungrounded,
                   "proposer_abstained": abstained, "other": other,
                   "strategist_include_raw": include_raw, "criteria_vetoed": criteria_vetoed,
                   "post_veto_include": post_veto_include, "below_floor": below_floor, "to_gate": to_gate},
        "bridge": {"to_gate": to_gate, "survivors_by_status": survivors_by_status,
                   "ok": to_gate == survivors_by_status},
        "legs": {"n_deliberated": asserted, "structural": structural,
                 "under_narrated": under_narrated, "at_inflection": at_inflection},
    }


def gate_reasons(conn, *, run_id: int | None = None) -> dict:
    """Veto-reason distribution + the FAIL-CLOSED-on-missing-DATA rate, keyed on STRUCTURED columns (decision
    + iv_rv null-ness), NOT free-text reasons (robust). A veto-iv-gate row with iv_rv IS NULL = fail-closed on
    missing input; with iv_rv present = a real (too-rich) veto. Over all evals unless run_id given."""
    where = "WHERE run_id=?" if run_id is not None else ""
    params = (run_id,) if run_id is not None else ()
    iv_total = int(_scalar(conn, f"SELECT COUNT(*) FROM convexity_eval {where} {'AND' if where else 'WHERE'} decision='veto-iv-gate'", params) or 0)
    iv_failclosed = int(_scalar(conn, f"SELECT COUNT(*) FROM convexity_eval {where} {'AND' if where else 'WHERE'} decision='veto-iv-gate' AND iv_rv IS NULL", params) or 0)
    elig = int(_scalar(conn, f"SELECT COUNT(*) FROM convexity_eval {where} {'AND' if where else 'WHERE'} decision='veto-eligibility'", params) or 0)
    return {
        "by_decision": {r["decision"]: r["n"] for r in conn.execute(
            f"SELECT decision, COUNT(*) AS n FROM convexity_eval {where} GROUP BY decision", params)},
        "iv_gate": {"total": iv_total, "fail_closed_missing_data": iv_failclosed,
                    "real_veto": iv_total - iv_failclosed},
        "eligibility_vetoes": elig,
    }


def _gate_of_record_reads(conn, now: datetime, max_age_td: int = 5) -> dict[str, dict]:
    """{SYMBOL: latest FRESH gate-of-record (opra) ``gate_dualread`` row}. The SAME read, the same ≤``max_age_td``
    weekday freshness and the same most-recent-row-per-symbol rule as ``state.unexpressible_symbols`` (the
    council's expressible-first demotion), so "expressible" here is the gate's own answer, not a second opinion.
    A row with ``structured`` NULL carries no verdict and is left out.

    Ages are counted on the **ET** calendar date (``now`` and the row's ``evaluated_at`` both converted), local to
    this panel. ``state.unexpressible_symbols`` still uses ``now.date()`` (UTC), so between 20:00 and 24:00 ET at
    the 5-weekday edge one name can be fresh here and stale there (or vice versa) — a known follow-up, left alone
    because that function is in the trading path."""
    today = now.astimezone(_ET).date()
    out: dict[str, dict] = {}
    seen: set[str] = set()
    for r in conn.execute(
        "SELECT symbol, structured, iv_rv, otm_skew, cheap, note, run_id, evaluated_at FROM gate_dualread "
        "WHERE feed='opra' ORDER BY evaluated_at DESC, id DESC"
    ):
        sym = str(r["symbol"]).upper()
        if sym in seen:
            continue
        seen.add(sym)
        d = _et_date(r["evaluated_at"])
        if d is None or state._weekday_age(d, today) > max_age_td or r["structured"] is None:
            continue
        out[sym] = dict(r)
    return out


def _position_outcome(pos) -> tuple[str, str]:
    """(kind, plain-English result) of one ``convexity_positions`` row: resting / filled / not_filled."""
    status = str(pos["status"] or "")
    if status == "pending":
        return "resting", "resting at the broker (awaiting fill)"
    if status == "carried":   # #386: unfilled at the close, re-gated and resubmitted next session (no order yet)
        return "resting", "carried to the next session (re-gated and resubmitted from 10:00 ET)"
    if status == "cancelled":
        return "not_filled", "not filled — " + str(pos["exit_reason"] or "cancelled").replace("_", " ")
    return "filled", "filled" + (f" (now {status})" if status not in ("open", "") else "")


def _order_for_proposal(positions: list, proposal_id: int) -> dict | None:
    """The real order outcome for a judged name: the newest ``convexity_positions`` row whose ``proposal_id``
    is exactly this proposal's, else None. No run+symbol guess — with two proposals for one symbol in a run
    that would show one proposal another's order. ``gate_decision`` is a point-in-time stamp
    (``submit-pending`` stays that forever); this is what the order actually did."""
    hit = [p for p in positions if p["proposal_id"] == proposal_id]
    if not hit:
        return None
    pos = max(hit, key=lambda p: p["id"])
    kind, result = _position_outcome(pos)
    return {"kind": kind, "result": result, "position_id": pos["id"], "status": pos["status"],
            "contract": pos["contract_symbol"], "contracts": pos["contracts"],
            "premium": round(float(pos["total_premium"]), 2) if pos["total_premium"] is not None else None}


def _last_order_attempt(conn, now: datetime) -> dict | None:
    """The most recent real-book ENTRY order attempt and how it ended. Two sources, newest wins: the latest
    ``convexity_positions`` row (filled → open/closing/closed; resting → pending; never filled → cancelled with
    its ``exit_reason``) and the latest ``veto-fill`` eval (the broker refused/never took it, so no position row
    exists). Read-only; never places, cancels or reconciles anything."""
    pos = conn.execute(
        "SELECT id, symbol, contract_symbol, contracts, total_premium, status, exit_reason, opened_at, run_id "
        "FROM convexity_positions ORDER BY id DESC LIMIT 1").fetchone()
    vf = conn.execute(
        "SELECT id, symbol, evaluated_at, run_id, reasons FROM convexity_eval WHERE decision='veto-fill' "
        "ORDER BY id DESC LIMIT 1").fetchone()
    cand = []
    if pos is not None:
        cand.append((_parse_dt(pos["opened_at"]), 0, "position", pos))
    if vf is not None:
        cand.append((_parse_dt(vf["evaluated_at"]), 1, "veto-fill", vf))
    cand = [c for c in cand if c[0] is not None]
    if not cand:
        return None
    when, _, kind, r = max(cand, key=lambda c: (c[0], c[1]))
    out: dict[str, Any] = {"symbol": r["symbol"], "at": when.isoformat(), "run_id": r["run_id"],
                           "day": when.astimezone(_ET).date().isoformat(),
                           "days_ago": (now.astimezone(_ET).date() - when.astimezone(_ET).date()).days}
    if kind == "veto-fill":
        why = _parse_json_list(r["reasons"])
        out.update(kind="not_filled", result="not filled — " + (why[0] if why else "broker did not take the order"),
                   contract=None, contracts=None, premium=None, position_id=None)
        return out
    kind_, result = _position_outcome(r)
    out.update(kind=kind_, result=result, contract=r["contract_symbol"], contracts=r["contracts"],
               premium=round(float(r["total_premium"]), 2) if r["total_premium"] is not None else None,
               position_id=r["id"])
    return out


def _parse_json_list(raw) -> list[str]:
    """A ``convexity_eval.reasons`` cell → list[str] (it is a JSON list, or {reasons:[…], cluster_state}); soft."""
    try:
        v = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return [str(raw)] if raw else []
    if isinstance(v, dict):
        v = v.get("reasons")
    if isinstance(v, list):
        return [str(x) for x in v]
    return [str(v)] if v else []


# Council-side stage → the plain label the operator reads (the gate's own decision code replaces "to_gate").
_STAGE_LABEL = {
    "ungrounded": "council: ungrounded (no numeric evidence)",
    "proposer_abstained": "council: proposer abstained",
    "other": "council: dropped before the strategist",
    "criteria_vetoed": "council: tri-criteria veto",
    "not_included": "council: strategist excluded",
    "below_floor": "council: below the conviction floor",
}


def why_no_entry_panel(conn, config: dict, *, now: datetime | None = None) -> dict:
    """The per-name "why no entry" read of the latest council session (issue #351): ONE row per judged name —
    conviction vs the floor, the stage that stopped it (council stage, or the gate's own decision code when it
    reached the gate), iv/rv or "no structure", and whether it is expressible by the gate-of-record read — plus
    three tiles: expressible n/N, days since the last above-floor conviction, and the last order attempt.

    Anchored on the SAME run as ``funnel_panel`` / ``council_stage_funnel`` and classified with the SAME rules,
    so the rows total back to ``funnel.by_decision`` and ``council_stage.stages`` (``reconciliation`` re-checks
    both and the UI shows a warning if either drifts). Display-only: nothing here sizes, gates or trades."""
    now = now or datetime.now(UTC)
    floor = (config.get("council", {}) or {}).get("conviction_floor", "MODERATE")
    fun = funnel_panel(conn)["l1_decision"]
    stage = council_stage_funnel(conn, config)
    run_id = stage.get("run_id")
    reads = _gate_of_record_reads(conn, now)
    exp_n = sum(1 for r in reads.values() if int(r["structured"]) == 1)
    tiles: dict[str, Any] = {
        "expressible": {"n": exp_n, "of": len(reads),
                        "no_structure": sorted(s for s, r in reads.items() if int(r["structured"]) == 0),
                        "basis": "gate-of-record (opra) read, <=5 weekdays old"},
        "last_order": _last_order_attempt(conn, now),
        "last_above_floor": None,
    }
    for r in conn.execute("SELECT run_id, symbol, direction, conviction, as_of FROM council_proposals "
                          "WHERE conviction IS NOT NULL ORDER BY run_id DESC, id DESC"):
        if passes_floor(r["conviction"], floor):
            d = _et_date(r["as_of"])
            tiles["last_above_floor"] = {
                "run_id": r["run_id"], "symbol": r["symbol"], "direction": r["direction"],
                "conviction": r["conviction"], "day": d.isoformat() if d else None,
                "days_ago": (now.astimezone(_ET).date() - d).days if d else None}
            break
    if run_id is None:
        return {"run_id": None, "empty": True, "floor": floor, "rows": [], "tiles": tiles}

    gate_rows: dict[int, dict] = {}
    unattributed: dict[str, int] = {}
    pids = {r["id"] for r in conn.execute("SELECT id FROM council_proposals WHERE run_id=?", (run_id,))}
    for r in conn.execute("SELECT id, proposal_id, decision, iv_rv, otm_skew FROM convexity_eval "
                          "WHERE run_id=? ORDER BY id", (run_id,)):
        if r["proposal_id"] in pids:
            gate_rows[r["proposal_id"]] = dict(r)   # a later row for the same proposal supersedes
        else:
            unattributed[r["decision"]] = unattributed.get(r["decision"], 0) + 1

    positions = _rows(conn, "SELECT id, proposal_id, symbol, contract_symbol, contracts, total_premium, status, "
                            "exit_reason FROM convexity_positions WHERE run_id=?", (run_id,))
    rows: list[dict] = []
    for p in _rows(conn, "SELECT id, symbol, direction, conviction, as_of, status, rationale FROM council_proposals "
                         "WHERE run_id=? ORDER BY symbol, id", (run_id,)):
        rat = _rationale(p["rationale"])
        strat = rat.get("strategist")
        above = passes_floor(p["conviction"], floor)
        if isinstance(strat, dict):
            if strat.get("include") is True:
                st = "to_gate" if above else "below_floor"
            elif strat.get("criteria_veto") is True:
                st = "criteria_vetoed"
            else:
                st = "not_included"
        elif rat.get("dropped") == "ungrounded (no numeric evidence)":
            st = "ungrounded"
        elif rat.get("dropped") == "proposer abstained (NEUTRAL)":
            st = "proposer_abstained"
        else:
            st = "other"
        g = gate_rows.get(p["id"])
        read = reads.get(str(p["symbol"]).upper())
        expressible = None if read is None else int(read["structured"]) == 1
        iv_rv = skew = None
        if g is not None and g["iv_rv"] is not None:
            iv_rv, skew = g["iv_rv"], g["otm_skew"]
        elif read is not None and expressible and read["iv_rv"] is not None:
            iv_rv, skew = read["iv_rv"], read["otm_skew"]
        order = _order_for_proposal(positions, p["id"]) if st == "to_gate" else None
        veto_stage = (g["decision"] if g else "to the gate — no gate row yet") if st == "to_gate" \
            else _STAGE_LABEL[st]
        if st == "to_gate" and order is None and any(
                str(q["symbol"]).upper() == str(p["symbol"]).upper() for q in positions):
            veto_stage += " — order unmatched"   # this run has an order for the symbol, but none linked to this proposal
        rows.append({
            "proposal_id": p["id"], "symbol": p["symbol"], "direction": p["direction"],
            "conviction": p["conviction"] or "NEUTRAL", "above_floor": above, "stage": st,
            "gate_decision": g["decision"] if g else None,
            "veto_stage": veto_stage,
            "order": order,
            "iv_rv": None if iv_rv is None else round(float(iv_rv), 3),
            "otm_skew": None if skew is None else round(float(skew), 2),
            "expressible": expressible,
            "structure_note": (read.get("note") if read and not expressible else None),
            "iv_rv_source": "gate" if (g is not None and g["iv_rv"] is not None) else ("opra read" if iv_rv is not None else None),
        })

    by_stage: dict[str, int] = {}
    by_decision: dict[str, int] = dict(unattributed)
    for r in rows:
        by_stage[r["stage"]] = by_stage.get(r["stage"], 0) + 1
        if r["gate_decision"]:
            by_decision[r["gate_decision"]] = by_decision.get(r["gate_decision"], 0) + 1
    st = stage.get("stages", {})
    stages_ok = (not stage.get("empty") and len(rows) == st.get("proposed")
                 and all(by_stage.get(k, 0) == st.get(k, 0) for k in
                         ("ungrounded", "proposer_abstained", "other", "criteria_vetoed", "below_floor", "to_gate")))
    return {
        "run_id": run_id, "empty": False, "floor": floor, "rows": rows, "tiles": tiles,
        "totals": {"judged": len(rows), "reached_gate": by_stage.get("to_gate", 0), "by_stage": by_stage,
                   "by_decision": by_decision, "unattributed_gate_rows": sum(unattributed.values())},
        "reconciliation": {"by_decision_ok": by_decision == fun["by_decision"], "stages_ok": bool(stages_ok)},
    }


def cap_binding_flow(conn) -> dict:
    """How often the CLUSTER cap REJECTED an otherwise-passing candidate (eligible + cheap but cluster-full).
    Readable from decision codes. NOTE: partial-TIGHTENING on admits is NOT reconstructable from the current
    cluster_state stamp (carries cluster remaining only, not all three) — flagged as a 1-field upstream gap."""
    rejected = int(_scalar(
        conn, "SELECT COUNT(*) FROM convexity_eval WHERE decision='veto-cluster-cap' "
              "AND eligible=1 AND gate_cheap=1") or 0)
    return {"cluster_cap_rejections_of_passing": rejected,
            "tightening_note": "partial-admit tightening not reconstructable (upstream 1-field stamp gap)"}


def cost_ledger(conn) -> dict:
    """Per-stage + cumulative LLM spend: L0 framer (sentinel_candidates.cost_usd) + L1 council
    (council_proposals.cost_usd). The cost-as-argument lens (SPEC §4)."""
    framer = float(_scalar(conn, "SELECT COALESCE(SUM(cost_usd),0) FROM sentinel_candidates WHERE cost_usd IS NOT NULL") or 0.0)
    council = float(_scalar(conn, "SELECT COALESCE(SUM(cost_usd),0) FROM council_proposals WHERE cost_usd IS NOT NULL") or 0.0)
    return {"l0_framer_usd": round(framer, 4), "l1_council_usd": round(council, 4),
            "cumulative_usd": round(framer + council, 4)}


# ── D · market context (DB-only, NO-FETCH) ──────────────────────────────────────────────────────
def market_context(conn) -> dict:
    """Per-position option mark÷entry (the ROBUST live "is the thesis playing out" signal) + the IV/RV and OTM-skew
    distributions POOLED over every ``convexity_eval`` row since June (#529). Those are the gate's own evaluations of
    the names the book looked at — not the universe, and not one night (PREREG_CONVEXITY_REGIME_SERIES §2; the nightly
    universe read is ``regime_series``). Distance-to-strike from the cached snapshot is DEFERRED (caveated: a dormant
    name's spot lags; needs cache parsing) — mark÷entry is the robust one."""
    positions = []
    for r in conn.execute(
        "SELECT symbol, contract_symbol, dte, expiry, moneyness, entry_premium_per_contract AS entry, mark, marked_at, opened_at "
        "FROM convexity_positions WHERE status IN ('open','closing') ORDER BY id"
    ):
        # mark is per-SHARE, entry_premium_per_contract is per-contract dollars (=per-share·100):
        # the live multiple = (mark·100) / entry_per_contract.
        mult = (float(r["mark"]) * 100.0 / float(r["entry"])) if (r["mark"] is not None and r["entry"]) else None
        live = _live_dte(r["expiry"])  # live days-left (monitor.py's arithmetic), not the stored DTE-at-entry
        positions.append({"symbol": r["symbol"], "contract": r["contract_symbol"], "dte": r["dte"] if live is None else live,
                          "moneyness": r["moneyness"], "mark_over_entry": None if mult is None else round(mult, 3),
                          "marked_at": r["marked_at"]})
    iv = [float(r["iv_rv"]) for r in conn.execute("SELECT iv_rv FROM convexity_eval WHERE iv_rv IS NOT NULL")]
    skew = [float(r["otm_skew"]) for r in conn.execute("SELECT otm_skew FROM convexity_eval WHERE otm_skew IS NOT NULL")]

    def _dist(xs):
        if not xs:
            return {"n": 0}
        return {"n": len(xs), "p50": round(float(np.percentile(xs, 50)), 3),
                "p90": round(float(np.percentile(xs, 90)), 3), "max": round(max(xs), 3)}

    return {"open_positions": positions, "pooled_eval_iv_rv": _dist(iv), "pooled_eval_otm_skew": _dist(skew),
            "pooled_eval_basis": "every convexity_eval row since June (gate evaluations; not the universe, not one night)"}


# ── scanning / sentinels / positions / council / curation / data ────────────────────────────────
def sentinels_panel(conn) -> dict:
    """Active sentinels (ranked), recent controls, recent DISCOVERY runs, framer verdicts + markers."""
    active = [dict(r) for r in state.active_sentinel_rows(conn)]
    controls = _rows(conn, "SELECT symbol, direction, basket, discovered_at FROM sentinel_candidates "
                           "WHERE kind='control' ORDER BY id DESC LIMIT 20")
    dormant = int(_scalar(conn, "SELECT COUNT(*) FROM sentinel_candidates WHERE kind='sentinel' AND status='dormant'") or 0)
    runs = _rows(conn, "SELECT id, started_at, frame_version FROM runs WHERE mode='DISCOVERY' ORDER BY id DESC LIMIT 10")
    return {"active": active, "active_n": len(active), "controls": controls, "dormant": dormant, "discovery_runs": runs}


def _book_table(conn, sql: str, params: tuple = ()) -> list[dict]:
    return _rows(conn, sql, params)


def _live_dte(expiry: Any, today: date | None = None, now: datetime | None = None) -> int | None:
    """Calendar days from ``today`` to ``expiry``; None when expiry is unparseable. The stored ``dte`` column is
    the DTE *at entry* and never moves.

    ``today`` defaults to the America/New_York date of ``now`` (itself defaulting to the wall clock) — the
    operator's calendar day. monitor.py's exit loop does the same ``(expiry - today).days`` subtraction on the
    UTC date, so between 20:00 and 24:00 ET the monitor's count is one day lower than this display; DISPLAY
    ONLY — monitor.py is untouched. ``now``/``today`` are injectable so tests can't flake across midnight."""
    if today is None:
        today = (now or datetime.now(UTC)).astimezone(_ET).date()
    try:
        return (date.fromisoformat(str(expiry)[:10]) - today).days
    except (TypeError, ValueError):
        return None


def _time_stop_on(expiry: Any, time_stop_dte: int) -> str | None:
    """The first calendar day the L2 time-stop fires (``dte <= time_stop_dte``, monitor.py), or None.

    DISPLAY ONLY: a day the market is shut (holiday/weekend) rolls forward to the next NYSE trading day, the
    first session the monitor can actually act on it. monitor.py's trigger is ``dte <= time_stop_dte`` and is
    untouched — this never feeds an exit."""
    try:
        d = date.fromisoformat(str(expiry)[:10]) - timedelta(days=time_stop_dte)
    except (TypeError, ValueError):
        return None
    for _ in range(10):  # longest NYSE closure run is a few days; bounded so a table gap can't loop
        if nyse_calendar.is_trading_day(d):
            break
        d += timedelta(days=1)
    return d.isoformat()


def positions_panel(conn, *, stale_pending_cycles: int = 6, time_stop_dte: int = 21) -> dict:
    """All 5 books — open + recent closed. Surfaces pending/closing distinctly + STALE-PENDING (a resting limit
    unfilled across many cycles = the v2 analog of a missed order; a dedicated queue is unbuilt in v2)."""
    import verticals

    real_open = _book_table(conn, "SELECT p.id, p.symbol, p.direction, p.contract_symbol, p.status, p.dte, "
                                  "p.expiry, p.contracts, p.total_premium, p.mark, p.marked_at, p.opened_at, p.theme, "
                                  "p.strike, p.short_contract_symbol, p.short_strike, "
                                  "p.entry_premium_per_contract AS entry_per_contract, "
                                  "cp.run_id AS origin_run, cp.conviction AS origin_conviction "
                                  "FROM convexity_positions p LEFT JOIN council_proposals cp "
                                  "ON p.proposal_id = cp.id WHERE p.status IN ('open','closing','pending') "
                                  "ORDER BY p.id DESC")
    real_closed = _book_table(conn, "SELECT id, symbol, direction, status, total_premium, realized_pnl, "
                                    "exit_reason, closed_at FROM convexity_positions WHERE status='closed' "
                                    "ORDER BY closed_at DESC LIMIT 25")
    pending = _book_table(conn, "SELECT id, symbol, opened_at FROM convexity_positions WHERE status='pending'")
    for p in real_open:  # issue #306: the known exit date — the L2 time-stop closes at <= time_stop_dte days
        p["dte_at_entry"] = p["dte"]
        live = _live_dte(p.get("expiry"))
        if live is not None:  # live days-left from expiry; fall back to the entry value only if no expiry
            p["dte"] = live
        p["time_stop_on"] = _time_stop_on(p.get("expiry"), time_stop_dte)
        # #463: a debit call vertical (migration 0021) is two legs; contract_symbol/strike are the LONG leg. Its
        # entry premium is the NET debit, and its mark is the spread mark monitor stores (verticals.position_mid:
        # long mid − short mid). A single-leg row keeps short_* None and net_debit None.
        p["vertical"] = verticals.is_vertical(p)
        epc = p.pop("entry_per_contract", None)
        p["net_debit"] = round(float(epc) / 100.0, 4) if p["vertical"] and epc is not None else None
    return {
        "real_open": real_open,
        "real_closed": real_closed,
        "pending": pending,
        "stale_pending_cycles": stale_pending_cycles,
        "shadow_open": _book_table(conn, "SELECT id, origin, symbol, direction, contracts, total_premium, mark, opened_at "
                                         "FROM shadow_positions WHERE status='open' ORDER BY id DESC"),
        "nogate_3A_open": _book_table(conn, "SELECT id, origin, symbol, direction, total_premium, opened_at "
                                            "FROM fixed_basket_positions WHERE status='open' AND book='union_nogate' ORDER BY id DESC"),
        "nogate_3B_open": _book_table(conn, "SELECT id, origin, symbol, direction, total_premium, opened_at "
                                            "FROM fixed_basket_positions WHERE status='open' AND book='basket_nogate' ORDER BY id DESC"),
        "shares": _book_table(conn, "SELECT id, basket, symbol, direction, entry_spot, entry_at "
                                    "FROM shares_positions ORDER BY id DESC LIMIT 50"),
        "counts": {"real": state.count_open_convexity_positions(conn),
                   "shadow": state.count_open_shadow_positions(conn)},
    }


def recent_council_health(conn, n: int = RECENT_COUNCIL_N) -> list[dict]:
    """Trailing window of COUNCIL-deliberated runs (``council_health`` stamped — NOT the L2 monitor passes,
    which never stamp a health), OLDEST→NEWEST so ``window[-1]`` is the latest. The SINGLE source for the
    Health strip, T4 cond-1, and ``council_panel.by_provider`` — so they can't disagree at a glance. Per run:
    ``run_id``, ``started_at``, the stamped ``council_health``, the richer ``council_l1_health`` round-trip
    ``verdict`` (the stamp is proposer-parse-only and can read 'ok' on a DEGRADED run), the proposer
    parse-rate, and per-provider parse counts in the SAME shape ({calls, parse_error, parse_error_rate})."""
    rows = conn.execute(
        "SELECT id, started_at, mode, council_health FROM runs WHERE council_health IS NOT NULL "
        "ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    out: list[dict] = []
    for r in reversed(rows):  # oldest → newest, so window[-1] is the latest run
        rid = r["id"]
        by_provider: dict[str, dict] = {}
        for a in conn.execute(
            "SELECT ao.provider AS provider, ao.raw AS raw FROM council_agent_outputs ao "
            "JOIN council_proposals cp ON cp.id = ao.proposal_id WHERE cp.run_id = ? AND ao.provider IS NOT NULL",
            (rid,)):
            slot = by_provider.setdefault(a["provider"], {"calls": 0, "parse_error": 0})
            slot["calls"] += 1
            slot["parse_error"] += 1 if state._is_parse_error(a["raw"]) else 0
        for p in by_provider.values():
            p["parse_error_rate"] = round(p["parse_error"] / p["calls"], 4) if p["calls"] else None
        parse = state.council_parse_health(conn, rid)
        out.append({
            "run_id": rid, "started_at": r["started_at"], "kind": run_kind(r["mode"]),
            "council_health": r["council_health"],
            "verdict": council_l1_health(conn, run_id=rid).get("verdict"),
            "proposer_parse_rate": round(parse["rate"], 4), "proposer_called": parse["called"],
            "proposer_parse_failed": parse["parse_failed"], "by_provider": by_provider,
        })
    return out


def council_panel(conn, config: dict) -> dict:
    """Latest L1 health verdict (REUSE council_l1_health) + per-provider parse rate scoped to the LATEST run
    (via recent_council_health — so it can't show all-time #37 contamination beside a CONFIRMED verdict) +
    the recent-runs window for the strip + model_mix + cost."""
    window = recent_council_health(conn, RECENT_COUNCIL_N)
    by_provider = window[-1]["by_provider"] if window else {}
    model_mix = _scalar(conn, "SELECT model_mix FROM runs WHERE model_mix IS NOT NULL ORDER BY id DESC LIMIT 1")
    return {"health": council_l1_health(conn), "by_provider": by_provider, "recent": window,
            "model_mix": model_mix, "cost": cost_ledger(conn)}


def latest_run_deliberation(conn) -> list[dict]:
    """The latest council run's per-name reasoning (the 'why' — bounded to the FORWARD record, no §6 backtest):
    proposer direction, adversary stance, strategist final conviction. Empty list if no council has run."""
    rid = _scalar(conn, "SELECT MAX(run_id) FROM council_proposals")
    if rid is None:
        return []
    out: list[dict] = []
    for p in conn.execute(
        "SELECT id, symbol, direction, conviction FROM council_proposals WHERE run_id = ? ORDER BY symbol", (rid,)):
        roles = {a["role"]: a for a in conn.execute(
            "SELECT role, stance, confidence FROM council_agent_outputs WHERE proposal_id = ?", (p["id"],))}
        adv = roles.get("adversary")
        out.append({
            "run_id": rid, "symbol": p["symbol"], "proposer_direction": p["direction"],
            "adversary_stance": adv["stance"] if adv else None,
            "strategist_conviction": p["conviction"],
        })
    return out


def curation_panel(conn, config: dict, market=None) -> dict:
    """The two curation reports (REUSE). Market-touching → caller passes a NO-FETCH MarketData; both reports
    count a name with no cached bars as unresolved (#552), and any other failure is surfaced by :func:`safe`. ``market=None`` → skip (accruing)."""
    if market is None:
        return {"cluster": {"error": "no market (accruing)"}, "basket": {"error": "no market (accruing)"}}
    import basket_quality
    import cluster_diagnostic

    as_of = datetime.now(UTC)
    return {
        "cluster": cluster_diagnostic.cluster_curation_report(conn, config, as_of, market),
        "basket": basket_quality.basket_quality_report(conn, config, as_of, market),
    }


DATA_ACCRUING_MAX_AGE_DAYS = 7  # a chain-snapshot store older than a week is NOT "building up over time"


def data_gathered_panel(cache_dir: str | Path, *, now: datetime | None = None, conn=None) -> dict:
    """Chain-snapshot coverage + the IV baseline OF RECORD. Read-only; never fetches.

    The ``option_chain_snapshot`` store is written by ``paper_loop`` on the ENTRY-EVALUATION path — i.e.
    only for names the council sends to the gates. Under the thesis-only council (0 to gates since
    2026-06-12; last write PL 2026-07-01) it is silent BY ARCHITECTURE, not by breakage (traced
    2026-09-16). The IV baseline that actually accrues is the nightly ``gate_dualread`` sweep (both
    arms over the whole universe since 2026-06-10) — reported here as ``iv_baseline_of_record`` when a
    connection is given. ``latest_age_days`` + ``accruing`` keep the snapshot card honest."""
    now = now or datetime.now(UTC)
    root = Path(cache_dir)
    out: dict[str, Any] = {"cache_dir": str(root), "exists": root.exists()}
    snap = root / "option_chain_snapshot"
    if snap.exists():
        files = sorted(snap.glob("*.json"))
        latest = max((f.stat().st_mtime for f in files), default=None)
        out["chain_snapshots"] = {"symbols": len(files),
                                  "latest": (datetime.fromtimestamp(latest, UTC).isoformat() if latest else None),
                                  "names": [f.stem for f in files][:50]}
    else:
        out["chain_snapshots"] = {"symbols": 0, "latest": None, "names": []}
    bars = root / "alpaca_bars"
    out["bar_coverage_symbols"] = len(list(bars.glob("*.json"))) if bars.exists() else 0
    latest_dt = _parse_dt(out["chain_snapshots"]["latest"])
    age = None if latest_dt is None else max(0.0, (now - latest_dt).total_seconds() / 86400.0)
    out["latest_age_days"] = None if age is None else round(age, 1)
    out["accruing"] = age is not None and age <= DATA_ACCRUING_MAX_AGE_DAYS
    out["snapshot_writer_note"] = ("entry-path writer (paper_loop) — silent by architecture while the council "
                                   "sends 0 to gates; the dual-read sweep is the IV baseline of record")
    out["iv_baseline_of_record"] = None
    if conn is not None:
        row = conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT symbol), MIN(evaluated_at), MAX(evaluated_at), "
            "COUNT(DISTINCT substr(evaluated_at, 1, 10)) FROM gate_dualread WHERE feed='opra'"
        ).fetchone()
        n, syms, first, latest, sessions = row if row else (0, 0, None, None, 0)
        ldt = _parse_dt(latest)
        lage = None if ldt is None else max(0.0, (now - ldt).total_seconds() / 86400.0)
        out["iv_baseline_of_record"] = {
            "source": "gate_dualread (opra arm)", "rows": int(n or 0), "symbols": int(syms or 0),
            "sessions": int(sessions or 0), "first": first, "latest": latest,
            "latest_age_days": None if lage is None else round(lage, 1),
            "accruing": lage is not None and lage <= DATA_ACCRUING_MAX_AGE_DAYS,
        }
    return out


_FWD_NOTE_RE = re.compile(
    r"fwd_catalysts: rendered=(\d+) expired=(\d+) malformed=(\d+) stale_flagged=(\d+)")
FWD_M_TARGET = 8  # PREREG_FORWARD_CATALYST_GROUNDING §8 — M=8 eligible pairs (frozen, not config)


def forward_catalyst_panel(conn, config: dict | None = None,
                           pairs_csv: str | Path = "records/forward_catalyst_pairs.csv") -> dict:
    """The forward-catalyst channel's observability (frozen prereg §4/§6/§8, read-only):
    the capability stamp + the latest cycle's anti-silent-dormancy counters (parsed from
    ``runs.note`` — journald rotates, the runs row doesn't), the operator's pinned items
    (local pin-file read, NO-FETCH), and the M-sample ledger tally (the git-tracked pairs CSV).
    Renders the record; the M=8 disposition read stays the OPERATOR's — no verdict computed here."""
    out: dict[str, Any] = {"stamp": None, "counters": None, "counters_run_id": None,
                           "pins": [], "pins_file_missing": False,
                           "ledger": None, "ledger_missing": False, "m_target": FWD_M_TARGET}
    row = conn.execute(
        "SELECT id, note, model_mix FROM runs WHERE note LIKE '%fwd_catalysts:%' "
        "ORDER BY id DESC LIMIT 1").fetchone()
    if row:
        m = _FWD_NOTE_RE.search(row["note"] or "")
        if m:
            out["counters"] = {"rendered": int(m.group(1)), "expired": int(m.group(2)),
                               "malformed": int(m.group(3)), "stale_flagged": int(m.group(4))}
            out["counters_run_id"] = row["id"]
        try:
            mix = json.loads(row["model_mix"]) if row["model_mix"] else {}
            out["stamp"] = mix.get("forward_catalysts")
        except Exception:  # noqa: BLE001 — an unreadable stamp renders None, never raises
            out["stamp"] = None

    fc_cfg = (config or {}).get("forward_catalysts", {}) or {}
    pin_path = Path(fc_cfg.get("path", "forward_catalysts.json"))
    if pin_path.exists():
        try:
            items = (json.loads(pin_path.read_text()) or {}).get("items", [])
            out["pins"] = [{"symbol": i.get("symbol"), "class": i.get("class"),
                            "event_date": i.get("event_date"), "as_of": i.get("as_of"),
                            "expires": i.get("expires")} for i in items if isinstance(i, dict)]
        except Exception:  # noqa: BLE001 — a bad pin file renders empty pins (file present)
            out["pins"] = []
    else:
        out["pins_file_missing"] = True

    csv_path = Path(pairs_csv)
    if not csv_path.exists():
        out["ledger_missing"] = True
        return out
    try:
        import csv as _csv
        rows = list(_csv.DictReader(csv_path.open()))
    except Exception:  # noqa: BLE001
        out["ledger_missing"] = True
        return out

    def _t(v) -> bool:
        return str(v).strip().lower() == "true"

    by_symbol: dict[str, int] = {}
    for r in rows:
        by_symbol[r.get("symbol", "?")] = by_symbol.get(r.get("symbol", "?"), 0) + 1
    out["ledger"] = {
        "rows": len(rows),
        "eligible": sum(1 for r in rows if _t(r.get("eligible"))),
        "void": sum(1 for r in rows if _t(r.get("void"))),
        "flips": sum(1 for r in rows if _t(r.get("flip"))),
        "cites": sum(1 for r in rows if _t(r.get("cite"))),
        "reverse_conversions": sum(1 for r in rows if _t(r.get("reverse_conversion"))),
        "last_as_of": rows[-1].get("as_of") if rows else None,
        "by_symbol": by_symbol,
    }
    return out


# ── the T4-readiness scoreboard (the spine) ─────────────────────────────────────────────────────
def t4_scoreboard(conn, config: dict, *, recent_council: int = RECENT_COUNCIL_N) -> dict:
    """Map the pre-committed unlock conditions → live state. ASYMMETRY IS STRUCTURAL: only (1),(3) can be
    binary; (2),(4) render state with NO verdict (deferred to the blind/mature null layer + the human); (5) is a
    MANUAL operator checklist (#355: no longer a hardcoded IN_PROGRESS). (1) is
    re-derived LIVE from trailing council_health (NOT frozen — it flips if the council regresses). (3) reports
    breaches over N admissions (0/0 = vacuous, not a pass)."""
    # cond-1: censor the pre-fix parse_fail (bug) runs, then require ≥2 remaining AND all ROUNDTRIP_CONFIRMED
    # (the prereg "adversary+strategist firing, ≥2 clean L1s" + the parse-fix censoring discipline). The
    # stamped 'ok' is proposer-parse-only — a run can be 'ok'-but-DEGRADED, so we key on the round-trip verdict.
    window = recent_council_health(conn, recent_council)
    non_bug = [w for w in window if w["council_health"] != "parse_fail"]
    c1_confirmed = [w for w in non_bug if w["verdict"] == "ROUNDTRIP_CONFIRMED"]
    c1_ok = len(non_bug) >= 2 and len(c1_confirmed) == len(non_bug)
    c1_detail = " · ".join(
        f"{run_label(w['run_id'], w['started_at'], w['kind'])} {w['verdict']}" + (" (pre-fix, censored)" if w["council_health"] == "parse_fail" else "")
        for w in window) or "no council runs yet"
    # Legibility: cond-1 reads NOT_OK at 3-of-4 confirmed because the rule is WHOLE-window-confirmed, NOT "≥2
    # confirmed exist" — so name what blocks it (a non-censored run that isn't a round-trip, else too-few-clean).
    c1_blockers = [f"{run_label(w['run_id'], w['started_at'], w['kind'])} {w['verdict']}" for w in non_bug if w["verdict"] != "ROUNDTRIP_CONFIRMED"]
    c1_why = ("" if c1_ok
              else f"; blocked by {', '.join(c1_blockers)}" if c1_blockers
              else f"; only {len(non_bug)} clean run(s) so far (need ≥2)")

    breach = breach_audit.audit_cluster_breaches(conn, config)

    real_n = len(state.convexity_realized_multiples(conn))
    shadow_n = sum(len(v) for v in state.shadow_realized_multiples(conn).values())
    fb = state.fixed_basket_realized_multiples(conn)
    fb3a_n = len(fb.get("union_nogate", []))
    # #586: the null counts again without the corporate-action settlements, shown beside (never instead of) them.
    shadow_x = sum(len(v) for v in state.shadow_realized_multiples(conn, without_corporate_action=True).values())
    fb3a_x = len(state.fixed_basket_realized_multiples(conn, without_corporate_action=True).get("union_nogate", []))
    ca_note = (f"; excl. corporate-action settlements: shadow={shadow_x}, 3A={fb3a_x}"
               if (shadow_x, fb3a_x) != (shadow_n, fb3a_n) else "")

    return {
        "conditions": [
            {"id": 1, "name": "council healthy (live, ≥2 round-trips confirmed)", "checkable": True,
             "verdict": "MET" if c1_ok else "NOT_OK",
             "detail": (f"need the last {recent_council} council runs ALL ROUNDTRIP_CONFIRMED "
                        f"(≥2, parse_fail censored){c1_why} — {c1_detail}")},
            {"id": 2, "name": "null reads live-plumbed (resolved counts + CIs)", "checkable": False,
             "verdict": None, "detail": f"resolved — real={real_n}, shadow={shadow_n}, 3A={fb3a_n}{ca_note} "
                                        "(accruing; verdict deferred to the null layer)"},
            {"id": 3, "name": "cluster-cap breach audit (zero breaches)", "checkable": True,
             "verdict": ("VACUOUS" if breach["vacuous"] else ("PASS" if breach["n_breaches"] == 0 else "BREACH")),
             "detail": f"{breach['n_breaches']} breaches over {breach['n_clustered_admissions']} clustered admissions"},
            {"id": 4, "name": "payoff shape vs calibration venture profile", "checkable": False,
             "verdict": None, "detail": f"resolved real positions={real_n} (accruing; descriptive sanity)"},
            # #355: no code can derive "pre-T4 items done" — it is an operator checklist. Say so instead of a
            # hardcoded IN_PROGRESS: non-checkable + no verdict, flagged `manual` so the UI labels it MANUAL.
            {"id": 5, "name": "pre-T4 items (incl. this dashboard)", "checkable": False, "manual": True,
             "verdict": None, "detail": "manual — operator-attested checklist, not computed "
                                        "(status: records/STANDING_STATE.md)"},
        ],
        "note": "A scoreboard, NOT a graduation verdict. Conditions 2/4 are plumbing/accruing (no checkmark); "
                "T4 is the operator's process decision (IMPLEMENTATION_PLAN.md).",
        "breach_audit": breach,
    }


GATE_FLIP_MATERIALITY_FLOOR = 0.02  # §5 amendment 2026-06-12: a flip trips only at |Δ iv/rv| ≥ this


def _gap_note_class(note: str | None) -> str:
    """Classify an OPRA ``¬structured`` row's ``note`` into the §5 coverage-gap partition class
    (#72 / the 2026-07-10 close-out). The sweep stores a CLASSIFIED prefix on a fetch error
    (``gate_dualread.classify_error_note``); a structural ``select_structure`` reason has no prefix.

      - ``entitlement`` — a subscription/permission lapse (``feeds.classify_feed_error``) ⇒ feed-wide.
      - ``transient``   — a per-name fetch blip ⇒ log/escalate.
      - ``structural``  — OPRA legitimately has no tradeable wing (``no_eligible_contract_in_tenor_window``,
                          ``empty_chain`` (#437) and the other selection reasons, deliberately including the band's
                          ``no_eligible_contract_beyond_min_moneyness`` (#416) and
                          ``no_eligible_contract_within_max_moneyness`` (#504): the frame admits no wing, which is
                          OPRA-correct, never a feed outage), OR an unrecognized/empty note (fail-safe:
                          an unknown absence is treated as OPRA-correct, never as a feed outage)."""
    msg = (note or "").strip().lower()
    if msg.startswith("entitlement:"):
        return "entitlement"
    if msg.startswith("transient:"):
        return "transient"
    return "structural"


def _flip_detail(o: dict, i: dict, iv_rv_max: float, skew_max: float) -> str:
    """Which gate test(s) the OPRA and INDICATIVE reads land on opposite sides of — display only (the flip
    wire itself is unchanged). E.g. ``skew: OPRA 10.58 vs INDICATIVE 8.80 (limit 10.0)``."""
    parts = []
    for label, key, limit in (("iv/rv", "iv_rv", iv_rv_max), ("skew", "otm_skew", skew_max)):
        a, b = o.get(key), i.get(key)
        if a is None or b is None:
            continue
        if (float(a) <= limit) != (float(b) <= limit):
            parts.append(f"{label}: OPRA {float(a):.2f} vs INDICATIVE {float(b):.2f} (limit {limit:g})")
    return "; ".join(parts) or "same side of both limits — another gate input differs"


def gate_dualread_report(conn, config: dict | None = None) -> dict:
    """The §5 named surface (PREREG_DATA_FEED_OPRA_SEQUENCING): per-session dual-read stats,
    both-arms coverage (a silently-empty shadow arm must not read as agreement), the rolling-5
    tripwire status against the PINNED thresholds (|Δ iv/rv| median>0.05 OR max>0.10 in ≥3 of 5;
    coverage-gap or cheap-flip in ≥2 of 5 — per the dated 2026-06-12 §5 amendment a flip COUNTS
    only when the flipped name's |Δ iv/rv| ≥ GATE_FLIP_MATERIALITY_FLOOR; sub-floor flips stay
    reported, an uncomputable delta counts fail-closed), and the disagree-veto's dated auto-lapse."""
    import statistics

    rows = _rows(conn, "SELECT run_id, symbol, feed, source, structured, iv_rv, otm_skew, cheap, wing, note "
                       "FROM gate_dualread ORDER BY run_id, symbol, feed")
    gate_cfg = (config or {}).get("convexity_gate", {}) or {}
    iv_rv_max = float(gate_cfg.get("iv_rv_max", 1.2))
    skew_max = float(gate_cfg.get("otm_skew_max_volpts", 10.0))
    sessions: dict[int, dict[str, dict[str, dict]]] = {}
    for r in rows:
        sessions.setdefault(r["run_id"], {}).setdefault(r["symbol"], {})[r["feed"]] = r
    out_sessions: list[dict] = []
    for rid, by_sym in sorted(sessions.items()):
        n = len(by_sym)
        deltas: list[float] = []
        flips: list[str] = []
        material_flips: list[str] = []
        flip_detail: dict[str, str] = {}  # which gate test the two feeds read differently (display only)
        gaps: list[str] = []
        gap_structural: list[str] = []   # §5 coverage-gap split (#72): OPRA-correct absence
        gap_transient: list[str] = []    #   per-name fetch instability
        entitlement = False              #   feed-wide OPRA-trust failure (any ¬structured note)
        opra_wing: list[str] = []        #   names with a durable OPRA wing (the debounce re-arm)
        wing_mismatch: list[str] = []    #   both arms structured but on DIFFERENT wings (sparse-chain
        #   caveat, 2026-07-17: a flip there compares different instruments, not one instrument's IV
        #   across feeds — report-only, feeds NO wire; the UROY $1.00-vs-$2.50 shape)
        opra_ok = ind_ok = 0
        for sym, arms in sorted(by_sym.items()):
            o, i = arms.get("opra"), arms.get("indicative")
            if o and o.get("structured"):
                opra_ok += 1
                opra_wing.append(sym)
            if i and i.get("structured"):
                ind_ok += 1
            # The §5 coverage-gap class is read off the OPRA ¬structured row's NOTE (#72 / the
            # 2026-07-10 close-out): entitlement is FEED-WIDE (a subscription lapse fails every
            # OPRA fetch — detect per session, not per name, and decoupled from the gap subset);
            # structural-absence / transient classify the GAP names (INDICATIVE structures, OPRA
            # cannot) by whether the absence is OPRA-correct vs a per-name fetch blip.
            if o is not None and not o.get("structured") and _gap_note_class(o.get("note")) == "entitlement":
                entitlement = True
            if i and i.get("structured") and (not o or not o.get("structured")):
                gaps.append(sym)  # INDICATIVE structures, OPRA cannot — the §5 coverage gap
                cls = _gap_note_class(o.get("note") if o else None)
                if cls == "transient":
                    gap_transient.append(sym)
                elif cls != "entitlement":
                    gap_structural.append(sym)  # structural / unknown ⇒ OPRA-correct absence
            if o and i and o.get("structured") and i.get("structured"):
                d = None
                if o.get("iv_rv") is not None and i.get("iv_rv") is not None:
                    d = abs(o["iv_rv"] - i["iv_rv"])
                    deltas.append(d)
                if o.get("wing") and i.get("wing") and o["wing"] != i["wing"]:
                    wing_mismatch.append(sym)
                if int(o.get("cheap") or 0) != int(i.get("cheap") or 0):
                    flips.append(sym)
                    flip_detail[sym] = _flip_detail(o, i, iv_rv_max, skew_max)
                    # only a MEASURED-small disagreement is exempt from the wire
                    if d is None or d >= GATE_FLIP_MATERIALITY_FLOOR:
                        material_flips.append(sym)
        out_sessions.append({
            "run_id": rid, "names": n,
            "median_d_ivrv": round(statistics.median(deltas), 4) if deltas else None,
            "max_d_ivrv": round(max(deltas), 4) if deltas else None,
            "flips": flips, "material_flips": material_flips, "flip_detail": flip_detail, "coverage_gaps": gaps,
            "gap_structural": gap_structural, "gap_transient": gap_transient,
            "entitlement": entitlement, "opra_wing": opra_wing, "wing_mismatch": wing_mismatch,
            "opra_coverage": round(opra_ok / n, 3) if n else None,
            "indicative_coverage": round(ind_ok / n, 3) if n else None,
        })
    last5 = out_sessions[-5:]
    delta_breaches = sum(1 for s in last5
                         if (s["median_d_ivrv"] or 0) > 0.05 or (s["max_d_ivrv"] or 0) > 0.10)
    flip_sessions = sum(1 for s in last5 if s["material_flips"])
    gap_sessions = sum(1 for s in last5 if s["coverage_gaps"])
    # The §5 coverage-gap partition (#72 / the 2026-07-10 close-out): the legacy gap wire splits by
    # breach MECHANISM. Each class trips on its OWN per-class rolling-5 count — heterogeneous reasons
    # do NOT aggregate (1 structural + 1 transient + 1 entitlement-session trips nothing on
    # absence/transient). structural-absence ⇒ feasibility page (no revert); transient ≥2/5 ⇒ per-name
    # escalate; entitlement ⇒ feed-wide hold + one page/session (no rolling threshold, never debounced).
    structural_sessions = sum(1 for s in last5 if s["gap_structural"])
    transient_sessions = sum(1 for s in last5 if s["gap_transient"])
    entitlement_sessions = sum(1 for s in last5 if s["entitlement"])
    gap_partition = {
        "window": len(last5),
        "structural_sessions": structural_sessions, "structural_tripped": structural_sessions >= 2,
        "transient_sessions": transient_sessions, "transient_escalate": transient_sessions >= 2,
        "entitlement_sessions": entitlement_sessions,
        "entitlement_active": bool(last5 and last5[-1]["entitlement"]),
    }
    until = ((config or {}).get("data_feed", {}) or {}).get("dualread_disagree_veto_until")
    veto_active = None
    if until:
        try:
            from datetime import date

            veto_active = date.today() <= date.fromisoformat(str(until))
        except ValueError:
            veto_active = False
    return {
        "sessions": out_sessions[-10:],
        "n_sessions_total": len(out_sessions),
        "tripwires": {
            "window": len(last5),
            "delta_breach_sessions": delta_breaches, "delta_tripped": delta_breaches >= 3,
            "flip_sessions": flip_sessions, "flip_tripped": flip_sessions >= 2,
            "flip_floor": GATE_FLIP_MATERIALITY_FLOOR,
            "gap_sessions": gap_sessions, "gap_tripped": gap_sessions >= 2,
        },
        "gap_partition": gap_partition,
        "disagree_veto": {"until": until, "active": veto_active},
        "note": "shadow arm = INDICATIVE; it never authorizes (veto-only, date-gated). "
                "A tripped wire ⇒ the §5 fail-closed response (investigate / revert+page).",
    }


def dualread_runtime_panel(conn, config: dict | None = None) -> dict:
    """The #72 RUNTIME view of the now-live ``dualread_executor`` — the per-class §5 VERDICT, the
    Phase-3 revert-latch state, and the page/debounce summary, made legible alongside the existing
    soak surface (which shows the rolling sessions). READ-ONLY: it derives nothing of its own; it
    SINGLE-SOURCES ``gate_dualread_report`` (the rolling-5 / gap-partition math) and runs the
    executor's PURE ``dualread_executor.evaluate`` over that report — so the dashboard shows EXACTLY
    the branch the live post-cycle hook would take (the executor's single-source-of-truth discipline,
    mirrored here). No paging, no sentinel write — observation only.

    Shape (every count hand-checked in the tests):
      • ``classes`` — the five §5 wires, each {tripped, sessions (rolling-5 count where applicable),
        pages (names on the rising edge this session), revert (does THIS class ever revert?)}. Only
        the Δ wire can revert; structural/transient/flip/entitlement never do (the safety invariant).
      • ``revert_latch`` — {enabled (``config.data_feed.dualread_revert_enabled``, Phase-3 default
        false), latched (the ``OPRA_REVERTED`` sentinel is present ⇒ next cycle forced indicative),
        authorized (Δ-tripped ∧ enabled — what the executor WOULD write), sentinel_path}.
      • ``debounce`` — the ≥4-consecutive re-arm in effect: the names PAGING this session (rising
        edge) vs SUPPRESSED (currently tripped but already alerted), per debounced class.
      • ``window`` / ``last_run`` — the rolling window length + the latest session's run_id."""
    import dualread_executor as dx

    report = gate_dualread_report(conn, config)
    verdict = dx.evaluate(report, config or {})
    tw = report.get("tripwires", {}) or {}
    gp = report.get("gap_partition", {}) or {}
    sessions = report.get("sessions", []) or []
    window = gp.get("window", tw.get("window", 0))

    # Per-class debounce split: the names that are TRIPPED in the latest session, partitioned into
    # those PAGING now (rising edge — in the executor's page set) vs SUPPRESSED (tripped but already
    # alerted under the ≥4-consecutive re-arm). Single-sourced from the report's last session + the
    # executor's page sets; no re-derivation of the rolling math.
    last = sessions[-1] if sessions else {}

    def _split(active_names: list, page_names: list) -> dict:
        active = sorted(active_names or [])
        paging = sorted(n for n in active if n in set(page_names or []))
        return {"active": active, "paging": paging,
                "suppressed": sorted(n for n in active if n not in set(page_names or []))}

    classes = {
        # the SOLE revert trigger — feed-wide |Δ iv/rv| breach (no per-name page list; it's a session wire)
        "delta": {"tripped": verdict["delta"]["tripped"], "sessions": tw.get("delta_breach_sessions"),
                  "pages": [], "revert": True},
        # material cheap-flip — investigate + page (debounced); NEVER reverts
        "material_flip": {"tripped": verdict["material_flip"]["tripped"], "sessions": tw.get("flip_sessions"),
                          "pages": verdict["material_flip"]["pages"], "revert": False},
        # coverage-gap · structural absence — feasibility page (debounced); NEVER reverts
        "gap_structural": {"tripped": verdict["gap_structural"]["tripped"], "sessions": gp.get("structural_sessions"),
                           "pages": verdict["gap_structural"]["pages"], "revert": False},
        # coverage-gap · transient — per-name page once it recurs to ≥2/5 (escalate); NEVER reverts
        "gap_transient": {"tripped": bool(gp.get("transient_escalate")), "sessions": gp.get("transient_sessions"),
                          "pages": verdict["gap_transient"]["pages"], "revert": False},
        # entitlement — feed-wide OPRA-trust failure, per-session (never debounced, never reverts)
        "entitlement": {"tripped": verdict["entitlement"]["active"], "sessions": gp.get("entitlement_sessions"),
                        "pages": [], "revert": False},
    }

    return {
        "window": window,
        "last_run": last.get("run_id"),
        "classes": classes,
        "revert_latch": {
            "enabled": verdict["delta"]["revert_enabled"],
            "latched": dx.revert_latched(),
            "authorized": verdict["delta"]["revert_authorized"],
            "sentinel_path": str(dx.REVERT_SENTINEL),
        },
        "debounce": {
            "rearm_consecutive": dx.DEBOUNCE_REARM,
            "material_flip": _split(last.get("material_flips", []), verdict["material_flip"]["pages"]),
            "gap_structural": _split(last.get("gap_structural", []), verdict["gap_structural"]["pages"]),
            "gap_transient": _split(last.get("gap_transient", []), verdict["gap_transient"]["pages"]),
        },
        "note": "Single-sources gate_dualread_report + dualread_executor.evaluate (the live hook's "
                "branch). Phase 3 (revert) is default-OFF; only the Δ wire can ever revert. "
                "Observation only — no paging, no sentinel write.",
    }


# ── E · the operator's nightly-grade read: session · spend · canary ─────────────────────────────
SESSION_HISTORY_N = 5  # trailing council sessions for the LOW-count history + per-name streaks
CONVICTION_LEVELS = ("NEUTRAL", "LOW", "MODERATE", "HIGH", "EXTREME")


def _council_run_ids(conn, n: int) -> list[int]:
    """The last ``n`` council-deliberated run ids (runs that recorded proposals), oldest → newest."""
    rows = conn.execute(
        "SELECT DISTINCT run_id FROM council_proposals WHERE run_id IS NOT NULL ORDER BY run_id DESC LIMIT ?",
        (n,)).fetchall()
    return [int(r["run_id"]) for r in reversed(rows)]


def council_session_panel(conn, config: dict | None = None, *, history_n: int = SESSION_HISTORY_N) -> dict:
    """The latest council SESSION as the operator grades it every night (read-only, forward record only —
    never a §6 backtest): per-name proposer → adversary → strategist with the strategist's WEAKEST-POINT
    line (recorded every session, never rendered before), the slate provenance (``selection`` =
    reserve | rank | fairness from the rationale JSON), a per-name conviction STREAK over the trailing
    ``history_n`` reads (the "MRK LOW 4 of 5" signal — a thesis inching without crossing), the conviction
    PROFILE, the LOW-count history over the trailing sessions, provider drops (the 08-26 incident class)
    and whether the strategist UNDERSTUDY fired. Judgment-only telemetry: nothing here sizes or trades."""
    run_ids = _council_run_ids(conn, history_n)
    if not run_ids:
        return {"run_id": None, "rows": [], "profile": {k: 0 for k in CONVICTION_LEVELS},
                "low_history": [], "provider_drops": 0, "understudy": {"configured": None, "fired": 0}}
    rid = run_ids[-1]
    run = conn.execute("SELECT started_at, model_mix FROM runs WHERE id = ?", (rid,)).fetchone()
    mix = _parse_json(run["model_mix"]) if run else {}
    fallback = mix.get("roles_fallback")  # e.g. "strategist:openai/gpt-5.2-2025-12-11"
    fallback_provider = None
    if isinstance(fallback, str) and ":" in fallback:
        fallback_provider = fallback.split(":", 1)[1].split("/", 1)[0]

    rows: list[dict] = []
    profile = {k: 0 for k in CONVICTION_LEVELS}
    for p in _rows(conn,
                   "SELECT id, symbol, direction, conviction, structural_vs_fad, weakest_point, status, rationale "
                   "FROM council_proposals WHERE run_id = ? ORDER BY symbol", (rid,)):
        agents = {a["role"]: a for a in conn.execute(
            "SELECT role, stance, provider FROM council_agent_outputs WHERE proposal_id = ?", (p["id"],))}
        adv = agents.get("adversary")
        conv = p["conviction"] or "NEUTRAL"
        profile[conv] = profile.get(conv, 0) + 1
        hist = [r["conviction"] or "NEUTRAL" for r in conn.execute(
            "SELECT conviction FROM council_proposals WHERE symbol = ? AND run_id <= ? "
            "ORDER BY run_id DESC LIMIT ?", (p["symbol"], rid, history_n))]
        rows.append({
            "symbol": p["symbol"], "direction": p["direction"],
            "adversary_stance": adv["stance"] if adv else None,
            "conviction": conv, "structural_vs_fad": p["structural_vs_fad"],
            "weakest_point": p["weakest_point"], "status": p["status"],
            "selection": (_parse_json(p["rationale"]).get("selection") or None),
            "proposer_abstained": conv == "NEUTRAL" and adv is None,
            "streak": {"reads": len(hist), "low": sum(1 for c in hist if c == "LOW"),
                       "prev": hist[1] if len(hist) > 1 else None},
        })
    low_history = []
    for r in run_ids:
        judged = int(_scalar(conn, "SELECT COUNT(*) FROM council_proposals WHERE run_id=?", (r,)) or 0)
        low = int(_scalar(conn, "SELECT COUNT(*) FROM council_proposals WHERE run_id=? AND conviction='LOW'", (r,)) or 0)
        started = _scalar(conn, "SELECT started_at FROM runs WHERE id=?", (r,))
        low_history.append({"run_id": r, "started_at": started, "judged": judged, "low": low})
    fired = 0
    if fallback_provider:
        fired = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM council_agent_outputs ao JOIN council_proposals cp ON cp.id = ao.proposal_id "
            "WHERE cp.run_id = ? AND ao.role = 'strategist' AND ao.provider = ?", (rid, fallback_provider)) or 0)
    return {
        "run_id": rid, "started_at": run["started_at"] if run else None,
        "rows": rows, "profile": profile, "low_history": low_history,
        "provider_drops": state.council_provider_drops(conn, rid)["provider_drops"],
        "understudy": {"configured": fallback, "fired": fired},
    }


def _parse_json(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        d = json.loads(raw) if raw else {}
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


SPEND_PAGE_FRACTION = 0.8  # the orchestrator pages at 80% of a provider's monthly cap (crossing-debounced)


def spend_panel(conn, config: dict, *, now: datetime | None = None) -> dict:
    """Month-to-date COUNCIL spend per provider against ``council.monthly_spend_page_usd`` (the tripwire that
    would have surfaced the 2026-08-26 cap exhaustion days early) + the all-time ledger. MTD includes the #456
    repeat-read probe's spend (``state.provider_month_spend``); the all-time ledger is the council's only. Our side
    only, stated honestly: a shared key's external usage is invisible here."""
    now = now or datetime.now(UTC)
    council = (config or {}).get("council", {}) or {}
    caps = council.get("monthly_spend_page_usd", {}) or {}
    providers: set[str] = set(caps)
    for role_model in (council.get("roles", {}) or {}).values():
        if isinstance(role_model, str) and "/" in role_model:
            providers.add(role_model.split("/", 1)[0])
        elif isinstance(role_model, dict) and role_model.get("provider"):
            providers.add(str(role_model["provider"]))
    for fb in (council.get("roles_fallback", {}) or {}).values():
        if isinstance(fb, dict) and fb.get("provider"):
            providers.add(str(fb["provider"]))
    rows = []
    for prov in sorted(providers):
        mtd = round(state.provider_month_spend(conn, prov, now=now), 4)
        cap = caps.get(prov)
        rows.append({"provider": prov, "mtd_usd": mtd, "cap_usd": cap,
                     "frac": (round(mtd / float(cap), 4) if cap else None),
                     "page_would_fire": bool(cap) and mtd + 1e-9 >= SPEND_PAGE_FRACTION * float(cap)})
    return {
        "month": now.strftime("%Y-%m"), "providers": rows,
        "total_mtd_usd": round(sum(r["mtd_usd"] for r in rows), 4),
        "total_cap_usd": round(sum(float(c) for c in caps.values()), 2) if caps else None,
        "page_fraction": SPEND_PAGE_FRACTION,
        "per_cycle_cap_usd": council.get("cost_cap_usd"),
        "cumulative": cost_ledger(conn),
    }


CANARY_SERIES_N = 8


def canary_panel(conn, *, n: int = CANARY_SERIES_N) -> dict:
    """The gate-rich CANARY names (hand-seed themes named ``*canary*`` — NVDA today): the trailing OPRA
    iv/rv reads from ``gate_dualread`` so the regime datum ("compressing toward parity" / "off the floor")
    is a line, not a number the operator carries in their head. Regime read only — never a gate."""
    syms = [r["symbol"] for r in conn.execute(
        "SELECT DISTINCT symbol FROM council_proposals WHERE theme LIKE '%canary%' ORDER BY symbol")]
    out = []
    for sym in syms:
        series = [dict(r) for r in conn.execute(
            "SELECT run_id, iv_rv, otm_skew, cheap FROM gate_dualread WHERE symbol = ? AND feed = 'opra' "
            "AND iv_rv IS NOT NULL ORDER BY run_id DESC LIMIT ?", (sym, n))]
        series.reverse()
        for pt in series:
            pt["iv_rv"] = round(float(pt["iv_rv"]), 4)
            pt["otm_skew"] = None if pt["otm_skew"] is None else round(float(pt["otm_skew"]), 2)
        out.append({"symbol": sym, "series": series, "latest": series[-1] if series else None})
    return {"gate_line": 1.2, "canaries": out}


DIRCOHERENCE_RUNS_N = 5


def direction_coherence_panel(conn, *, n: int = DIRCOHERENCE_RUNS_N) -> dict:
    """PREREG_DIRECTION_COHERENCE observability (issue #264): per recent L1, what the union filter withheld,
    what it examined and let through, and what it kept for lack of a filed acceleration — parsed from
    ``runs.note``, the durable record (a withheld name has no proposal row). Plus the one-number wiring check
    (F2): how many withheld lineages still reached the council that run. It must be 0; the panel reports,
    it never decides. Read-only; never fetches."""
    latest = conn.execute("SELECT MAX(run_id) FROM council_proposals").fetchone()[0]
    stamp_row = conn.execute("SELECT model_mix FROM runs WHERE id = ?", (latest,)).fetchone() if latest else None
    stamp = (_parse_json(stamp_row["model_mix"]) or {}).get("union_rank") if stamp_row else None
    rows = conn.execute(
        "SELECT id, started_at, note FROM runs WHERE note LIKE '%direction-coherence:%' "
        "ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    runs = []
    for r in rows:
        parsed = direction_coherence.parse_summary(r["note"])
        if parsed is None:
            continue
        withheld = {i["symbol"] for i in parsed["withheld"]}
        reached = [x["symbol"] for x in conn.execute(
            "SELECT symbol FROM council_proposals WHERE run_id = ? AND direction = 'bearish' "
            "AND sentinel_id IS NOT NULL", (r["id"],)) if x["symbol"] in withheld]
        runs.append({"run_id": r["id"], "started_at": r["started_at"], **parsed,
                     "reached_despite_withheld": reached})
    return {
        "active": bool(stamp and direction_coherence.STAMP in stamp),
        "stamp": stamp,
        "runs": runs,
        "f2_clean": all(not x["reached_despite_withheld"] for x in runs) if runs else None,
    }


STALENESS_RUNS_N = 5


def fundamentals_staleness_panel(conn, *, n: int = STALENESS_RUNS_N) -> dict:
    """Issue #269 — names the council or the direction rule judged on an older quarter than their latest filed
    report, parsed from ``runs.note`` (the durable record). Telemetry only; read-only; never fetches."""
    rows = conn.execute(
        "SELECT id, started_at, note FROM runs WHERE note LIKE ? ORDER BY id DESC LIMIT ?",
        (f"%{fundamentals_staleness.PREFIX}%", n)).fetchall()
    runs = []
    for r in rows:
        parsed = fundamentals_staleness.parse_summary(r["note"])
        if parsed is not None:
            runs.append({"run_id": r["id"], "started_at": r["started_at"], **parsed})
    return {"runs": runs, "latest_lagging": runs[0]["lagging"] if runs else []}



# ── 2026-11-03 profit-program telemetry (records/2026-11-03_profit_program_DRAFTS.md) ────────────────────────
def execution_panel(conn) -> dict:
    """D0: every council approval followed to the broker (fill rate, overall and under carry-over)."""
    import execution_ledger

    return execution_ledger.panel(conn)


def slippage_panel(conn) -> dict:
    """#467 step 3: each booked real-book entry as filled and at a conservative fill, with the P&L twin. An
    estimate, display only (nothing is re-booked); an entry with no stored quote or walk above the fill is unknown."""
    import execution_ledger

    return execution_ledger.haircut(conn)


def iv_history_panel(conn, cache_dir: str | Path) -> dict:
    """D4: own-history IV/RV + skew percentiles, term slope, 21-session ATM call/put dIV. Read-only, no fetch."""
    import iv_history
    from data.cache import PointInTimeCache

    return iv_history.panel(conn, PointInTimeCache(cache_dir, offline=True))


def regime_series_panel(conn, cache_dir: str | Path, config: dict, *, as_of=None) -> dict:
    """#462 §8: the market-wide convexity regime series card. Read-only, no fetch, derived at read time from the nightly
    term records (no writer). Measurement only: nothing here is read by a gate, a size, an exit or a quota."""
    import regime_series
    from data.cache import PointInTimeCache

    day = as_of or datetime.now(_ET).date()
    return regime_series.panel(conn, PointInTimeCache(cache_dir, offline=True), config, as_of=day)


def falsifier_panel(config: dict) -> dict:
    """D3b: the forward falsifier-accuracy ledger (sealed reads + specs still waiting for their quarter)."""
    import falsifier_ledger

    return falsifier_ledger.panel(symbols_of=falsifier_ledger.basket_symbols_of(config))


def capex_cycle_panel(cache_dir: str | Path) -> dict:
    """D5 step 1: per-cluster TTM capex YoY and acceleration (latest daily record). Read-only, no fetch."""
    import capex_cycle
    from data.cache import PointInTimeCache

    return capex_cycle.panel(PointInTimeCache(cache_dir, offline=True))


def attention_panel(cache_dir: str | Path) -> dict:
    """D6 step 1: analyst-coverage history of judged names, the ~90-day change and a descriptive label."""
    import attention
    from data.cache import PointInTimeCache

    return attention.panel(PointInTimeCache(cache_dir, offline=True))


# ── §10.13 held-name reads: the per-position timeline (#508; PREREG §3) ────────────────────────────────────────────
HELD_READS_NOTE = "measurement only — never acted on (§10.13)"
# #511: held_reads rows written before the fix (the first post-L1 run, 2026-11-16, run #2073) stored mark_multiple
# without the ×100 contract multiplier. The timeline shows them corrected (×100) and flags them.
HELD_MARK_FIX_BEFORE = "2026-11-17"
HELD_SEATINGS_SHOWN = 10   # the most recent N of-record seatings per position; the rest are counted ("+K earlier")


def _tf(v) -> bool | None:
    """A stored criterion as True / False / None (not asserted)."""
    if v is None:
        return None
    if isinstance(v, str):
        return {"1": True, "0": False, "true": True, "false": False}.get(v.strip().lower())
    return bool(v)


def _structural(v) -> bool | None:
    """structural_vs_fad as True ("structural") / False ("fad") / None (absent, "unclear" or anything else — not a
    False: the council did not call it a fad)."""
    s = str(v).strip().lower() if v is not None else ""
    return True if s == "structural" else False if s == "fad" else None


def _criteria(structural_vs_fad, under_narrated, at_inflection) -> dict:
    return {"structural": _structural(structural_vs_fad),
            "under_narrated": _tf(under_narrated), "at_inflection": _tf(at_inflection)}


def _proposal_verdict(row: dict) -> dict:
    """An of-record proposal as the timeline shows it (conviction, include, the three criteria)."""
    try:
        rat = json.loads(row.get("rationale") or "{}") or {}
    except (TypeError, ValueError):
        rat = {}
    st = rat.get("strategist") or {}
    d = _et_date(row.get("as_of"))
    return {"proposal_id": row["id"], "run_id": row.get("run_id"), "day": d.isoformat() if d else None,
            "conviction": row.get("conviction"), "include": None if "include" not in st else bool(st.get("include")),
            **_criteria(row.get("structural_vs_fad"), st.get("under_narrated"), st.get("at_inflection")),
            "status": row.get("status"),
            "source": ("sentinel" if row.get("sentinel_id") is not None else "hand-seed")
            + (f" · {rat['selection']}" if rat.get("selection") else "")}


def held_reads_panel(conn, *, ledger_path=None) -> dict:
    """§10.13 §3: per open/closing real position, the entry verdict (its of-record proposal), every held read, the
    of-record seatings of the same (symbol, direction) after entry (labelled by source), the falsifier-ledger reads
    for the symbol, and the current mark multiple. Read-only and display-only: **no trend, no "thesis broken" badge,
    no colour keyed to exit** (pinned); nothing here (or anywhere) acts on a held read (§5)."""
    import backfill as _backfill
    import falsifier_ledger

    has_table = _scalar(conn, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='held_reads'") is not None
    fals_status, fals_rows = "ok", []
    try:
        path = Path(ledger_path) if ledger_path is not None else falsifier_ledger.LEDGER_PATH
        if not path.exists():
            fals_status = "no ledger file"
        else:
            fals_rows = falsifier_ledger._read_ledger(path)
    except Exception as e:  # noqa: BLE001 — the timeline degrades to "unreadable", never fails on the ledger
        fals_status = f"unreadable: {type(e).__name__}"
    positions = []
    for p in _rows(conn, "SELECT * FROM convexity_positions WHERE status IN ('open', 'closing') ORDER BY id"):
        entry_pc, mark = p.get("entry_premium_per_contract"), p.get("mark")
        try:
            mult = round(float(mark) * 100.0 / float(entry_pc), 4) if mark is not None and entry_pc else None
        except (TypeError, ValueError):
            mult = None
        prop = None
        if p.get("proposal_id") is not None:
            r = _rows(conn, "SELECT * FROM council_proposals WHERE id = ?", (p["proposal_id"],))
            prop = r[0] if r else None
        reads = []
        if has_table:
            for h in _rows(conn, "SELECT * FROM held_reads WHERE position_id = ? ORDER BY run_id, id", (p["id"],)):
                old = str(h.get("created_at") or "") < HELD_MARK_FIX_BEFORE
                mm = h.get("mark_multiple")
                d = _et_date(h.get("as_of"))
                reads.append({"run_id": h.get("run_id"), "day": d.isoformat() if d else None,
                              "conviction": h.get("conviction"), "include": _tf(h.get("include")),
                              **_criteria(h.get("structural_vs_fad"), h.get("under_narrated"), h.get("at_inflection")),
                              "dropped": h.get("dropped"), "lineage_status": h.get("lineage_status"),
                              "mark_multiple": None if mm is None else round(float(mm) * (100.0 if old else 1.0), 4),
                              "mark_corrected": bool(old and mm is not None)})
        opened = _parse_dt(p.get("opened_at"))
        seatings = []
        for s in _rows(conn, "SELECT * FROM council_proposals WHERE symbol = ? AND direction = ? AND id != ? "
                             "ORDER BY run_id, id", (p["symbol"], p["direction"], p.get("proposal_id") or -1)):
            t = _parse_dt(s.get("as_of"))
            if opened is not None and t is not None and t > opened:
                seatings.append(_proposal_verdict(s))
        earlier = max(len(seatings) - HELD_SEATINGS_SHOWN, 0)
        seatings = seatings[earlier:]
        sym = str(p["symbol"]).upper()
        fals = [{"read_at": f.get("read_at"), "spec_id": f.get("spec_id"), "direction": f.get("direction") or None,
                 "metric": f.get("metric"),
                 "value": f.get("value"), "threshold": f.get("threshold"), "period_end": f.get("period_end"),
                 "fired": _tf(f.get("fired"))}
                for f in fals_rows if str(f.get("symbol", "")).upper() == sym]
        positions.append({
            "position_id": p["id"], "symbol": p["symbol"], "direction": p["direction"], "status": p["status"],
            "opened_day": _et_date(p.get("opened_at")).isoformat() if _et_date(p.get("opened_at")) else None,
            "origin": _backfill._origin(p.get("rationale")), "mark_multiple": mult,
            "entry": _proposal_verdict(prop) if prop else None,
            "reads": reads, "seatings": seatings, "seatings_earlier": earlier, "falsifiers": fals})
    return {"note": HELD_READS_NOTE, "held_reads_table": has_table, "falsifier_status": fals_status,
            "mark_fix_note": f"held reads written before {HELD_MARK_FIX_BEFORE} stored the mark multiple 100x too "
                             "small (#511); shown corrected (x100) and flagged",
            "positions": positions}
