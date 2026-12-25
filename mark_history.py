"""Mark history for every book (#593): one ``position_marks`` row per position per mark pass (migration 0025).

Each book keeps only a position's latest mark on its own row (``mark``, ``marked_at``). This module appends every
mark the pass stored, so a later read (``scripts/probe_mark_peaks.py``) can measure a position's peak mark and date
against what it realized, in all four books (real, shadow, 3A ``union_nogate``, 3B ``basket_nogate``).

**Telemetry only, and inert.** Each book's mark pass calls ``MarkRecorder.record`` right AFTER its own mark write
(so a mark is recorded exactly when, and in every mode where, the book writes ``mark``/``marked_at``: DRY_RUN,
mark-only and open-market passes alike; never for a position left unmarked or a mark rejected above its no-arbitrage
bound). ``record`` never raises and returns nothing: a failed write cannot block or alter a mark, an exit, a
reconcile or a null-book booking. A DB-level failure (``sqlite3.OperationalError``) logs a WARNING and stops history
writes for the rest of that pass (a missing table or a locked DB costs one attempt per pass, not one per position, the
``BoundedMarker`` spot-lookup precedent); any other failure (a non-finite mark, a caller's open transaction, which the
writer never commits or rolls back) fails that row alone: the first such failure in a pass logs a WARNING, the rest
are counted. ``log_cycle_tally`` then logs the cycle's written/failed counts, a WARNING when any write failed
(fail-soft, not fail-silent).

Nothing that decides anything reads ``position_marks``: this module only INSERTs, and
``tests/test_mark_history.py`` pins that no other runtime module names the table and only the mark passes and the
orchestrator import this module.

No market-data call and no quote-provider read: bid and ask come from ``AlpacaQuoteProvider.cached_quote`` (a peek at
the chain pull that produced the mid; it never pulls; a provider without it records NULL), the spot only if the pass
already fetched it (``BoundedMarker.held_spot``), the feed from the provider's own setting.
"""

from __future__ import annotations

import logging
import math
import sqlite3

import verticals

log = logging.getLogger("mark_history")

_INSERT = ("INSERT INTO position_marks (book, position_id, marked_at, mark, bid, ask, spot, feed) "
           "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")

# This cycle's counts by book: {book: [written, failed]}. One process runs one cycle; ``log_cycle_tally`` drains it.
_TALLY: dict[str, list[int]] = {}


def _num(x) -> float | None:
    """A finite float, else None (a quote field is recorded only when it is a real number)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _feed_of(quote_provider) -> str | None:
    """The mark provider's option feed (``AlpacaQuoteProvider``'s alpaca ``OptionsFeed``: ``indicative``/``opra``),
    or None when it names none (a client default, a static/synthetic provider)."""
    try:
        feed = getattr(quote_provider, "_option_feed", None)
        return None if feed is None else str(getattr(feed, "value", feed))
    except Exception:  # noqa: BLE001 — an unknown feed is recorded as unknown
        return None


class MarkRecorder:
    """One mark pass's history writer for ``book``. Build one per pass, beside the pass's ``BoundedMarker``.

    ``book`` is the label for a single-book pass (``real``, ``shadow``); ``None`` takes each row's own ``book``
    column (the 3A/3B table holds both books)."""

    def __init__(self, conn, *, book: str | None, as_of: str, quote_provider, marker=None) -> None:
        self._conn = conn
        self._book = book
        self._as_of = as_of
        self._qp = quote_provider
        self._marker = marker
        self._feed = _feed_of(quote_provider)
        self._down = False
        self._row_warned = False   # a non-DB row failure WARNs once per pass; the cycle tally carries the count
        self.written = 0
        self.failed = 0

    def record(self, pos, mark: float) -> None:
        """Append ``pos``'s just-stored ``mark``. Never raises; returns nothing (nothing may act on it).

        A DB-level error (``sqlite3.OperationalError``: locked, no such table, disk) stops history writes for the rest
        of the pass. Any other error (a non-finite mark, a bad row, a caller's open transaction) fails that row only."""
        book = self._book
        try:
            book = book or str(pos["book"])
            if self._down:
                raise _Stopped("history writes stopped for this pass after a DB error")
            if getattr(self._conn, "in_transaction", False):
                # ``with conn:`` below would commit (or roll back) the caller's pending work: write nothing instead.
                raise RuntimeError("the connection has an open transaction; history write skipped, left untouched")
            value = _num(mark)
            if value is None:
                raise ValueError(f"mark {mark!r} is not a finite number")
            bid = ask = None
            peek = getattr(self._qp, "cached_quote", None)
            if callable(peek) and not verticals.is_vertical(pos):
                quote = peek(pos["contract_symbol"])   # the quote the mark came from, from the provider's cache
                if quote is not None:
                    bid, ask = _num(quote[0]), _num(quote[1])
            spot = _num(self._marker.held_spot(pos["symbol"])) if self._marker is not None else None
            with self._conn:
                self._conn.execute(_INSERT, (book, int(pos["id"]), self._as_of, value, bid, ask, spot, self._feed))
        except _Stopped:
            self.failed += 1
            _count(book or "?", failed=1)
            return
        except sqlite3.OperationalError as e:   # the DB itself: stop for the pass (one attempt, not one per position)
            self.failed += 1
            _count(book or "?", failed=1)
            self._down = True
            log.warning("mark history write FAILED for %s #%s (%s) — history writes stop for the rest of this pass; "
                        "marks and exits are unaffected", book, _id(pos), str(e)[:300])
            return
        except Exception as e:  # noqa: BLE001 — telemetry: never a reason to block or change a mark or an exit
            self.failed += 1
            _count(book or "?", failed=1)
            if not self._row_warned:
                self._row_warned = True
                log.warning("mark history write FAILED for %s #%s (%s) — this row only (further row failures this pass "
                            "are counted in the cycle tally, not logged); marks and exits are unaffected",
                            book, _id(pos), str(e)[:300])
            return
        self.written += 1
        _count(book, written=1)


class _Stopped(Exception):
    """A row skipped because an earlier DB error stopped this pass's history writes (counted, not re-logged)."""


def _id(pos):
    try:
        return pos["id"]
    except Exception:  # noqa: BLE001 — only feeds the log line
        return "?"


def _count(book: str, *, written: int = 0, failed: int = 0) -> None:
    w_f = _TALLY.setdefault(book, [0, 0])
    w_f[0] += written
    w_f[1] += failed


def drain_tally() -> dict[str, tuple[int, int]]:
    """This cycle's ``{book: (written, failed)}``, and reset it."""
    out = {b: (w, f) for b, (w, f) in sorted(_TALLY.items())}
    _TALLY.clear()
    return out


def log_cycle_tally() -> dict[str, tuple[int, int]]:
    """Log this cycle's history counts once (after every book's mark pass) and reset them: INFO when every write
    landed, a WARNING with the counts when any failed. Never raises. Returns the drained tally."""
    try:
        tally = drain_tally()
        failed = sum(f for _w, f in tally.values())
        text = " ".join(f"{b}={w}" + (f"(failed {f})" if f else "") for b, (w, f) in tally.items()) or "none"
        if failed:
            log.warning("mark history: %d write(s) FAILED this cycle — written %s; marks and exits unaffected",
                        failed, text)
        else:
            log.info("mark history: written %s", text)
        return tally
    except Exception as e:  # noqa: BLE001 — a log line, never a reason to stop the cycle
        log.warning("mark history tally failed: %s", e)
        return {}
