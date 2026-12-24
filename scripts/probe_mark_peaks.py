"""READ-ONLY per-position peak marks from ``position_marks`` (#593, migration 0025).

    PYTHONPATH=. venv/bin/python scripts/probe_mark_peaks.py              # table, every book
    PYTHONPATH=. venv/bin/python scripts/probe_mark_peaks.py --book real  # one book (real|shadow|union_nogate|basket_nogate)
    PYTHONPATH=. venv/bin/python scripts/probe_mark_peaks.py --rth-only   # only marks taken in the regular session
    PYTHONPATH=. venv/bin/python scripts/probe_mark_peaks.py --json

Per position with recorded marks: entry premium (per share), peak mark and when, peak multiple, the current (open:
latest stored mark) or realized (closed) multiple, and the ``bounded`` flag: a long put whose strike ÷ premium ≤ 10,
or a debit vertical whose width ÷ debit ≤ 10 (it cannot reach the frozen 10× profit-take, so it leaves by the 21-DTE
time-stop or at expiry; #590 Decision 6 reports it as its own class). ``--rth-only`` keeps marks taken on an NYSE
trading day between 09:30 ET and the session close (the closed-market L2 ticks mark on stale quotes).

Opens the journal with ``dashboard_data.connect_ro`` (a write raises). No network, no LLM, no file writes; stdout
only. Keyless: never loads ``.env``. Paths come from config.json (run from the live checkout) or ``DRAMATIC_DB``.
Measurement only: nothing here, and nothing that decides anything, acts on these numbers.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from clock import ET  # noqa: E402
from nyse_calendar import session_close  # noqa: E402
from options_tradability import parse_osi  # noqa: E402

BOUND_MULTIPLE = 10.0   # the frozen profit-take multiple (PREREG_THEMATIC_CONVEXITY §6a); bounded = max multiple ≤ it
SESSION_OPEN = time(9, 30)

# book → (table, the book filter on that table or None)
BOOKS: dict[str, tuple[str, str | None]] = {
    "real": ("convexity_positions", None),
    "shadow": ("shadow_positions", None),
    "union_nogate": ("fixed_basket_positions", "union_nogate"),
    "basket_nogate": ("fixed_basket_positions", "basket_nogate"),
}


def in_session(marked_at: str) -> bool:
    """True when ``marked_at`` (ISO, tz-aware) falls in the NYSE regular session (ET open 09:30 to the close)."""
    try:
        et = datetime.fromisoformat(marked_at).astimezone(ET)
    except (TypeError, ValueError):
        return False
    close = session_close(et.date())
    return close is not None and SESSION_OPEN <= et.time() < close


def max_multiple(pos) -> float | None:
    """The most the position can be worth ÷ its entry premium, when bounded by its own terms: a long put (strike) or
    a debit vertical (width). None for a single-leg call (unbounded)."""
    entry_ps = float(pos["entry_premium_per_contract"]) / 100.0
    if entry_ps <= 0:
        return None
    if pos["short_contract_symbol"]:
        return abs(float(pos["short_strike"]) - float(pos["strike"])) / entry_ps
    info = parse_osi(str(pos["contract_symbol"]))
    if (info["kind"] if info else str(pos["structure_kind"]).upper()[:1]) == "P":
        return float(pos["strike"]) / entry_ps
    return None


def _outcome_multiple(book: str, pos) -> tuple[str, float | None]:
    """(``realized`` | ``current``, multiple): a closed position's realized multiple (each book's own definition),
    else the latest stored mark ÷ entry."""
    entry_pc = float(pos["entry_premium_per_contract"])
    if pos["status"] == "closed":
        if book == "real":
            tp, pnl = pos["total_premium"], pos["realized_pnl"]
            if tp and float(tp) > 0 and pnl is not None:
                return "realized", (float(tp) + float(pnl)) / float(tp)
            return "realized", None
        rm = pos["realized_multiple"]
        return "realized", (float(rm) if rm is not None else None)
    if pos["mark"] is None or entry_pc <= 0:
        return "current", None
    return "current", float(pos["mark"]) * 100.0 / entry_pc


def report(conn, *, book: str | None = None, rth_only: bool = False) -> dict:
    """Per-position peak rows for ``book`` (None: every book). Reads only."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='position_marks'").fetchone() is None:
        return {"error": "no position_marks table (migration 0025 not applied)", "positions": []}
    rows = []
    for name, (table, book_filter) in BOOKS.items():
        if book is not None and name != book:
            continue
        marks: dict[int, list] = {}
        for m in conn.execute("SELECT position_id, marked_at, mark, bid, ask FROM position_marks WHERE book = ? "
                              "ORDER BY position_id, marked_at, id", (name,)):
            if rth_only and not in_session(m["marked_at"]):
                continue
            marks.setdefault(int(m["position_id"]), []).append(m)
        if not marks:
            continue
        where = " WHERE book = ?" if book_filter else ""
        positions = {int(p["id"]): p for p in conn.execute(f"SELECT * FROM {table}{where}",   # noqa: S608 — fixed names
                                                           (book_filter,) if book_filter else ())}
        for pid, ms in sorted(marks.items()):
            pos = positions.get(pid)
            if pos is None:
                continue
            entry_pc = float(pos["entry_premium_per_contract"])
            peak = max(ms, key=lambda m: float(m["mark"]))   # the first time the peak was reached (ordered by time)
            kind, outcome = _outcome_multiple(name, pos)
            mm = max_multiple(pos)
            rows.append({
                "book": name, "position_id": pid, "symbol": pos["symbol"], "contract": pos["contract_symbol"],
                "status": pos["status"], "entry_premium": entry_pc / 100.0,
                "peak_mark": float(peak["mark"]), "peak_marked_at": peak["marked_at"],
                "peak_bid": peak["bid"], "peak_ask": peak["ask"],
                "peak_multiple": (float(peak["mark"]) * 100.0 / entry_pc) if entry_pc > 0 else None,
                "outcome": kind, "outcome_multiple": outcome,
                "max_multiple": mm, "bounded": mm is not None and mm <= BOUND_MULTIPLE,
                "marks": len(ms), "first_marked_at": ms[0]["marked_at"], "last_marked_at": ms[-1]["marked_at"],
            })
    return {"rth_only": rth_only, "positions": rows}


def _f(x, fmt: str = "{:.2f}") -> str:
    return "-" if x is None else fmt.format(x)


def render(rep: dict) -> str:
    if rep.get("error"):
        return rep["error"]
    rows = rep["positions"]
    if not rows:
        return "no recorded marks" + (" in the regular session" if rep.get("rth_only") else "")
    head = (f"{'book':<13} {'id':>5} {'contract':<22} {'status':<7} {'entry':>7} {'peak':>7} {'peak_x':>7} "
            f"{'peak_at':<25} {'out_x':>6} {'':<8} {'max_x':>6} {'bounded':<7} {'marks':>5}")
    lines = [head]
    for r in rows:
        lines.append(f"{r['book']:<13} {r['position_id']:>5} {r['contract']:<22} {r['status']:<7} "
                     f"{_f(r['entry_premium']):>7} {_f(r['peak_mark']):>7} {_f(r['peak_multiple']):>7} "
                     f"{r['peak_marked_at']:<25} {_f(r['outcome_multiple']):>6} {r['outcome']:<8} "
                     f"{_f(r['max_multiple'], '{:.1f}'):>6} {'yes' if r['bounded'] else 'no':<7} {r['marks']:>5}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only per-position peak marks (#593)")
    ap.add_argument("--book", choices=sorted(BOOKS), help="one book (default: every book)")
    ap.add_argument("--rth-only", action="store_true", help="only marks taken in the NYSE regular session")
    ap.add_argument("--json", action="store_true", help="print the report as JSON instead of the table")
    args = ap.parse_args(argv)

    os.environ.setdefault("DRAMATIC_SKIP_DOTENV", "1")
    from config_loader import load_config
    from dashboard_data import connect_ro, resolve_paths

    paths = resolve_paths(load_config())
    if not paths["db_exists"]:
        print(f"no database at {paths['db_path']}", file=sys.stderr)
        return 2
    conn = connect_ro(paths["db_path"])
    try:
        rep = report(conn, book=args.book, rth_only=args.rth_only)
    finally:
        conn.close()
    print(json.dumps(rep, indent=2, sort_keys=True, default=str) if args.json else render(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
