"""Migration 0025 — ``position_marks``: every book's mark history (#593).

One row per position per mark pass, in every book that marks: the real book (``convexity_positions``), the shadow null
book (``shadow_positions``) and the 3A/3B no-gate books (``fixed_basket_positions``). Each book keeps only a
position's LATEST mark on its own row, so without this table the record cannot say whether a position ever traded
well above its current mark and gave the gain back (the #590 Decision 6 question for the capped puts).

Append-only telemetry, written by ``mark_history`` right after the book's own mark write and only then. Nothing that
decides anything reads it (exits, the gate, sizing, caps, the kill rule, stamps, frame_version, model_mix;
``tests/test_mark_history.py`` pins this). The read-only reader is ``scripts/probe_mark_peaks.py``.

* ``book``: the row's book as the books already name it: ``real`` | ``shadow`` | ``union_nogate`` (3A) |
  ``basket_nogate`` (3B). ``position_id`` is the id in that book's own table (ids are per table).
* ``mark``: the per-share mark the book stored (a vertical: long mid − short mid).
* ``bid`` / ``ask``: the single leg's quote the mark came from, peeked from the mark pass's cached chain
  (``AlpacaQuoteProvider.cached_quote``); NULL for a vertical and for a provider without that cache.
* ``spot``: the underlying price, only when the pass already fetched it (a call's no-arbitrage bound); else NULL.
* ``feed``: the mark provider's option feed when it names one (``indicative`` / ``opra``); else NULL.

No backfill: the DB holds only the latest mark. Idempotent and convergent: both statements are ``IF NOT EXISTS``
(no early return), so a run killed between them, or two units applying it at once, end in the same schema.
"""

from __future__ import annotations

import sqlite3


def apply(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS position_marks ("
        " id INTEGER PRIMARY KEY,"
        " book TEXT NOT NULL,"
        " position_id INTEGER NOT NULL,"
        " marked_at TEXT NOT NULL,"
        " mark REAL NOT NULL,"
        " bid REAL,"
        " ask REAL,"
        " spot REAL,"
        " feed TEXT)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_position_marks_pos ON position_marks(book, position_id, marked_at)")
