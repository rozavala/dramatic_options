"""Stale-mark visibility (#586, part D): an open position in ANY book left unmarked for ``STALE_TRADING_DAYS`` NYSE
trading days is a WARNING naming the row and the listing guard's latest reason for its symbol.

Why: the null books kept six rows on delisted ATKR and IRDM open for weeks with a frozen mark and nothing louder than
an INFO listing-guard line (#586). The mark passes count ``unmarked`` per tick, but a count that resets every tick
says nothing about a row that never marks again. Fail-soft is not fail-silent.

``STALE_TRADING_DAYS = 3``: the L2 marks every 30 minutes through the session, so one session without a single mark
is already unusual, but a one-day feed lapse (the indicative feed, the mark budget) should not page the record. Three
sessions is the issue's own "verify" threshold, and it is counted in NYSE trading days
(``venue_check.trading_days_between`` over ``nyse_calendar.is_trading_day``), so a
weekend or a holiday never makes a row stale: a row last marked Wed 12-23 is 2 trading days old on Mon 12-28, not 5.

Each cycle (L1 and every L2 tick), after the mark passes: one line ``Stale marks: n=… (real=… shadow=… 3A=… 3B=…)``
(INFO at zero, WARNING otherwise), a WARNING per stale row, and a ``stale_marks:`` run note when any row is stale (the
nightly grade reads run notes). Telemetry only: it reads the books and the runs notes and writes only that note. It
changes no row, decides nothing and is not record-segmenting.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from clock import et_date
from venue_check import trading_days_between

log = logging.getLogger("stale_marks")

STALE_TRADING_DAYS = 3
NOTE_MAX = 10

# (label, table, extra filter). The real book's 'open' rows only: a 'closing' row is mid-sell, a 'pending' one unfilled.
_BOOKS: tuple[tuple[str, str, str], ...] = (
    ("real", "convexity_positions", ""),
    ("shadow", "shadow_positions", ""),
    ("3A", "fixed_basket_positions", " AND book = 'union_nogate'"),
    ("3B", "fixed_basket_positions", " AND book = 'basket_nogate'"),
)


@dataclass(frozen=True)
class StaleRow:
    book: str
    id: int
    symbol: str
    contract_symbol: str
    last_marked: str | None   # marked_at, or None (never marked: counted from opened_at)
    trading_days: int

    def describe(self) -> str:
        last = self.last_marked[:10] if self.last_marked else "never"
        return (f"{self.book} #{self.id} {self.symbol} {self.contract_symbol} last marked {last} "
                f"({self.trading_days} trading days)")


def _et(value: Any) -> date | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return et_date(dt if dt.tzinfo else dt.replace(tzinfo=UTC))


def stale_rows(conn, today: date, *, n: int = STALE_TRADING_DAYS) -> list[StaleRow]:
    """Open rows whose last mark (else their open) is ``n`` or more NYSE trading days before ``today`` (ET)."""
    out: list[StaleRow] = []
    for label, table, extra in _BOOKS:
        for r in conn.execute(f"SELECT id, symbol, contract_symbol, marked_at, opened_at FROM {table} "
                              f"WHERE status = 'open'{extra} ORDER BY id"):
            since = _et(r["marked_at"]) or _et(r["opened_at"])
            if since is None:
                continue
            td = trading_days_between(since, today)
            if td >= n:
                out.append(StaleRow(label, int(r["id"]), str(r["symbol"]), str(r["contract_symbol"]),
                                    r["marked_at"], td))
    return out


_HIT = re.compile(r"(?:hits=|; )([A-Z][A-Z0-9.\-]*)\(([^)]*)\) ([^;·]*)")


def listing_reasons(conn) -> tuple[dict[str, str], str | None]:
    """``symbol -> reason`` from the newest run note that carries a listing-guard line, and that line's run started_at
    (None when no run has one). The guard runs once per L1 and notes every held or universe name it hit."""
    row = conn.execute("SELECT note, started_at FROM runs WHERE note LIKE '%listing_guard: checked=%' "
                       "ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return {}, None
    note = str(row["note"] or "")
    seg = note[note.rfind("listing_guard: checked="):]
    return {m.group(1): m.group(3).strip() for m in _HIT.finditer(seg)}, str(row["started_at"])


def report(conn, *, now: datetime, run_id: int | None, settler: Any = None,
           n: int = STALE_TRADING_DAYS) -> list[StaleRow]:
    """Log the cycle line and a WARNING per stale row; append a ``stale_marks:`` run note when any. Returns the rows."""
    rows = stale_rows(conn, et_date(now), n=n)
    by_book = {label: sum(1 for r in rows if r.book == label) for label, _, _ in _BOOKS}
    counts = " ".join(f"{k}={v}" for k, v in by_book.items())
    if not rows:
        log.info("Stale marks: n=0 (%s) — none unmarked for >= %d trading days", counts, n)
        return rows
    log.warning("Stale marks: n=%d (%s) — open rows unmarked for >= %d NYSE trading days", len(rows), counts, n)
    reasons, guard_at = listing_reasons(conn)
    parts = []
    for r in rows:
        why = reasons.get(r.symbol.upper())
        guard = (f"listing guard {str(guard_at)[:10]}: {why}" if why
                 else "listing guard: no hit on record")
        entry = settler.entry(r.symbol) if settler is not None else None
        unreadable = getattr(settler, "register_error", None) is not None
        reg = (f"register: {entry.describe()}" if entry is not None
               else "register: UNREADABLE" if unreadable else "register: no entry")
        log.warning("STALE MARK %s — %s; %s", r.describe(), guard, reg)
        parts.append(f"{r.book} #{r.id} {r.symbol} {r.trading_days}td ({why or 'no listing-guard hit'}; "
                     f"{'register' if entry is not None else 'register UNREADABLE' if unreadable else 'no register entry'})")
    if run_id is not None:
        import state

        more = len(parts) - NOTE_MAX
        note = (f"stale_marks: {len(rows)} >= {n}td ({counts}): " + "; ".join(parts[:NOTE_MAX])
                + (f"; +{more}" if more > 0 else ""))
        state.append_run_note(conn, run_id, note)
    return rows
