"""READ-ONLY per-position peak marks from ``position_marks`` (#593, migration 0025).

    PYTHONPATH=. venv/bin/python scripts/probe_mark_peaks.py              # table, every book
    PYTHONPATH=. venv/bin/python scripts/probe_mark_peaks.py --book real  # one book (real|shadow|union_nogate|basket_nogate)
    PYTHONPATH=. venv/bin/python scripts/probe_mark_peaks.py --rth-only   # only marks taken in the regular session
    PYTHONPATH=. venv/bin/python scripts/probe_mark_peaks.py --json

Per position with recorded marks:

* **peak** (the headline): the highest mark whose recorded bid clears ``convexity_exits.min_close_bid`` (the books'
  own #537 sellability test, ``mark_bound.bid_clears_floor``), when, its bid/ask, and its multiple of entry. A mid with
  no sellable bid behind it (a 0 / 8 opening quote marks 4.00) is not a peak anyone could have sold.
* **mid peak**: the highest recorded mark regardless of bid, and its multiple, printed beside it.
* **bid peak multiple**: the highest recorded bid ÷ entry (the best price a sell could have crossed to).
* A vertical records no bid/ask (its mark is long mid − short mid), so its sellable peak is "quote unknown"; its mid
  peak is still shown.
* The current (open: latest stored mark) or realized (closed) multiple, and the ``bounded`` flag: a long put whose
  strike ÷ premium, or a debit vertical whose width ÷ debit, is STRICTLY under ``convexity_exits.profit_take_multiple``
  (it cannot reach the profit-take, so it leaves by the 21-DTE time-stop or at expiry; #590 Decision 6 reports it as its
  own class; a position at exactly the multiple, the CCJ shape, can reach it and is counted separately).

Closed-market and holiday ticks are recorded (the books mark on them) and are included unless ``--rth-only``, which
keeps marks taken on an NYSE trading day from 09:30 ET to the session close (``nyse_calendar``; closed-market quotes
are stale). Both config values are read from config.json (``convexity_exits``), as the books read them.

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
from mark_bound import bid_clears_floor, min_close_bid_of  # noqa: E402
from nyse_calendar import session_close  # noqa: E402
from options_tradability import parse_osi  # noqa: E402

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


def _multiple(value, entry_pc: float) -> float | None:
    return float(value) * 100.0 / entry_pc if value is not None and entry_pc > 0 else None


def _sellable(m, min_close_bid: float) -> bool:
    try:
        return bid_clears_floor(m["bid"], min_close_bid)
    except (TypeError, ValueError):
        return False


def report(conn, *, min_close_bid: float, profit_take_multiple: float, book: str | None = None,
           rth_only: bool = False) -> dict:
    """Per-position peak rows for ``book`` (None: every book). Reads only. ``min_close_bid`` and
    ``profit_take_multiple`` are ``convexity_exits``' (``main`` reads them from config)."""
    base = {"rth_only": rth_only, "min_close_bid": min_close_bid, "profit_take_multiple": profit_take_multiple}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='position_marks'").fetchone() is None:
        return {**base, "error": "no position_marks table (migration 0025 not applied)", "positions": []}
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
            # max() keeps the FIRST row at the top value: ms is in time order, so the first time it was reached.
            mid_peak = max(ms, key=lambda m: float(m["mark"]))
            sellable = [m for m in ms if _sellable(m, min_close_bid)]
            peak = max(sellable, key=lambda m: float(m["mark"])) if sellable else None
            bids = [float(m["bid"]) for m in ms if m["bid"] is not None]
            kind, outcome = _outcome_multiple(name, pos)
            mm = max_multiple(pos)
            rows.append({
                "book": name, "position_id": pid, "symbol": pos["symbol"], "contract": pos["contract_symbol"],
                "status": pos["status"], "entry_premium": entry_pc / 100.0,
                "quote_known": any(m["bid"] is not None or m["ask"] is not None for m in ms),
                "peak_mark": float(peak["mark"]) if peak else None,
                "peak_marked_at": peak["marked_at"] if peak else None,
                "peak_bid": peak["bid"] if peak else None, "peak_ask": peak["ask"] if peak else None,
                "peak_multiple": _multiple(peak["mark"], entry_pc) if peak else None,
                "mid_peak_mark": float(mid_peak["mark"]), "mid_peak_marked_at": mid_peak["marked_at"],
                "mid_peak_multiple": _multiple(mid_peak["mark"], entry_pc),
                "bid_peak_multiple": _multiple(max(bids), entry_pc) if bids else None,
                "outcome": kind, "outcome_multiple": outcome,
                "max_multiple": mm, "bounded": mm is not None and mm < profit_take_multiple,
                "marks": len(ms), "first_marked_at": ms[0]["marked_at"], "last_marked_at": ms[-1]["marked_at"],
            })
    return {**base, "positions": rows}


def _f(x, fmt: str = "{:.2f}") -> str:
    return "-" if x is None else fmt.format(x)


def render(rep: dict) -> str:
    if rep.get("error"):
        return rep["error"]
    rows = rep["positions"]
    if not rows:
        return "no recorded marks" + (" in the regular session" if rep.get("rth_only") else "")
    head = (f"{'book':<13} {'id':>5} {'contract':<22} {'status':<7} {'entry':>6} | {'peak':>6} {'peak_x':>6} "
            f"{'bid':>6} {'ask':>6} {'peak_at':<25} | {'mid_peak':>8} {'mid_x':>6} {'bid_x':>6} | {'out_x':>6} "
            f"{'':<8} {'max_x':>6} {'bounded':<7} {'marks':>5}")
    lines = [head]
    for r in rows:
        if not r["quote_known"]:
            sell = f"{'quote unknown':<57}"
        elif r["peak_mark"] is None:
            sell = f"{'no sellable bid':<57}"
        else:
            sell = (f"{_f(r['peak_mark']):>6} {_f(r['peak_multiple']):>6} {_f(r['peak_bid']):>6} "
                    f"{_f(r['peak_ask']):>6} {r['peak_marked_at']:<25}")
        lines.append(f"{r['book']:<13} {r['position_id']:>5} {r['contract']:<22} {r['status']:<7} "
                     f"{_f(r['entry_premium']):>6} | {sell} | {_f(r['mid_peak_mark']):>8} "
                     f"{_f(r['mid_peak_multiple']):>6} {_f(r['bid_peak_multiple']):>6} | "
                     f"{_f(r['outcome_multiple']):>6} {r['outcome']:<8} {_f(r['max_multiple'], '{:.1f}'):>6} "
                     f"{'yes' if r['bounded'] else 'no':<7} {r['marks']:>5}")
    return "\n".join(lines)


def _load_config() -> dict:
    from config_loader import load_config

    return load_config()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only per-position peak marks (#593)")
    ap.add_argument("--book", choices=sorted(BOOKS), help="one book (default: every book)")
    ap.add_argument("--rth-only", action="store_true", help="only marks taken in the NYSE regular session")
    ap.add_argument("--json", action="store_true", help="print the report as JSON instead of the table")
    args = ap.parse_args(argv)

    os.environ.setdefault("DRAMATIC_SKIP_DOTENV", "1")
    from dashboard_data import connect_ro, resolve_paths

    config = _load_config()
    paths = resolve_paths(config)
    if not paths["db_exists"]:
        print(f"no database at {paths['db_path']}", file=sys.stderr)
        return 2
    conn = connect_ro(paths["db_path"])
    try:
        rep = report(conn, min_close_bid=min_close_bid_of(config),
                     profit_take_multiple=float(config["convexity_exits"]["profit_take_multiple"]),
                     book=args.book, rth_only=args.rth_only)
    finally:
        conn.close()
    print(json.dumps(rep, indent=2, sort_keys=True, default=str) if args.json else render(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
