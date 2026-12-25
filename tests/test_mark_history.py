"""#593: every book's mark pass appends each stored mark to ``position_marks`` (migration 0025), and nothing else changes.

On main each book keeps only a position's LATEST mark, so a peak that was given back leaves no trace. These tests
drive each book's real mark pass (the real monitor, the shadow null book, the 3A/3B no-gate books) through the real
quote path (``AlpacaQuoteProvider`` over a fake chain client) and pin:

* one row per position per pass, written exactly when the book writes ``mark``/``marked_at`` (every mode: DRY_RUN,
  mark-only, open-market submit), and never for an unmarked, bound-rejected or expiry-closed position;
* bid/ask from the mark pass's cached chain, spot only when the pass already fetched it: no extra chain pull or price
  lookup;
* fail-soft: with every history write failing, marks, exits, results and the books' rows are identical, and the failure
  is a WARNING with a count (one attempt per pass);
* inert: no decision path reads the table (an AST/grep guard over the runtime modules).
"""

from __future__ import annotations

import ast
import dataclasses
import importlib.util
import logging
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

import fixed_basket
import mark_history
import shadow_book
import state
from clock import FixedClock
from convexity_data import AlpacaQuoteProvider
from monitor import monitor_positions
from tests.test_mark_bound import _Chain

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 6, 1, 15, 0, tzinfo=UTC)           # Mon 11:00 ET
AS_OF = NOW.isoformat()
CLOCK = FixedClock(NOW, market_open=True)
CFG = {"convexity_exits": {"profit_take_multiple": 10.0, "time_stop_dte": 21, "min_close_bid": 0.05}}
CALL, PUT = "FCX261218C00055000", "FCX261218P00030000"
SHORT = "FCX261218C00065000"
FAR, NEAR, TODAY = "2026-12-18", "2026-06-10", "2026-06-01"
SPOT = 50.0


class _Feed:
    value = "indicative"   # the alpaca OptionsFeed surface ``mark_history`` reads (``.value``)


INDICATIVE = _Feed()


def _qp(quotes: dict, feed=INDICATIVE) -> tuple[AlpacaQuoteProvider, _Chain]:
    chain = _Chain(quotes)
    return AlpacaQuoteProvider(chain, option_feed=feed), chain


def _spot_counter():
    calls: list[str] = []

    def price(sym: str) -> float:
        calls.append(sym)
        return SPOT
    return price, calls


def _book(conn, book: str, *, contract=CALL, kind="C", strike=55.0, expiry=FAR, entry_pc=30.0, short=None) -> int:
    kw = dict(run_id=None, opened_at="2026-01-02T00:00:00+00:00", theme="t", symbol="FCX",
              direction="bearish" if kind == "P" else "bullish", structure_kind=kind, contract_symbol=contract,
              expiry=expiry, strike=strike, dte=200, moneyness=0.10, contracts=2,
              entry_premium_per_contract=entry_pc, total_premium=2 * entry_pc,
              short_contract_symbol=short, short_strike=65.0 if short else None)
    if book == "real":
        return state.record_convexity_position(conn, **kw)
    if book == "shadow":
        return state.record_shadow_position(conn, origin="sentinel", entry_spot=SPOT, **kw)
    return state.record_fixed_basket_position(conn, book=book, origin="sentinel", entry_spot=SPOT, **kw)


def _pass(conn, book: str, qp, *, price=None, **kw):
    if book == "real":
        return monitor_positions(conn=conn, clock=CLOCK, quote_provider=qp, config=CFG, underlying_price_of=price,
                                 **kw)
    if book == "shadow":
        return shadow_book.mark_shadow_positions(conn=conn, clock=CLOCK, quote_provider=qp, config=CFG,
                                                 underlying_price_of=price, **kw)
    return fixed_basket.mark_fixed_basket_positions(conn=conn, clock=CLOCK, quote_provider=qp, config=CFG,
                                                    underlying_price_of=price, **kw)


def _hist(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT book, position_id, marked_at, mark, bid, ask, spot, feed "
                                          "FROM position_marks ORDER BY id")]


BOOKS = ["real", "shadow", "union_nogate", "basket_nogate"]


@pytest.fixture(autouse=True)
def _fresh_tally():
    mark_history.drain_tally()
    yield
    mark_history.drain_tally()


# ── one row per stored mark, in every book ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("book", BOOKS)
def test_each_book_records_the_mark_it_stored(convexity_db, book):
    pid = _book(convexity_db, book)
    qp, chain = _qp({CALL: (0.40, 0.60)})
    price, _calls = _spot_counter()
    res = _pass(convexity_db, book, qp, price=price)
    assert res.marked == 1
    assert _hist(convexity_db) == [{"book": book, "position_id": pid, "marked_at": AS_OF, "mark": 0.5, "bid": 0.40,
                                    "ask": 0.60, "spot": SPOT, "feed": "indicative"}]
    assert chain.pulls == 1                                  # the bid came from the mark's own chain pull
    assert mark_history.drain_tally() == {book: (1, 0)}
    assert not convexity_db.in_transaction                   # the writer leaves no transaction behind


@pytest.mark.parametrize("book", BOOKS)
def test_a_second_pass_appends_a_second_row(convexity_db, book):
    pid = _book(convexity_db, book)
    for quote in ((0.40, 0.60), (0.90, 1.10)):
        _pass(convexity_db, book, _qp({CALL: quote})[0])
    assert [(r["position_id"], r["mark"]) for r in _hist(convexity_db)] == [(pid, 0.5), (pid, pytest.approx(1.0))]


def test_a_put_records_no_spot_and_costs_no_price_lookup(convexity_db):
    pid = _book(convexity_db, "real", contract=PUT, kind="P", strike=30.0)
    price, calls = _spot_counter()
    qp, chain = _qp({PUT: (0.20, 0.30)})
    monitor_positions(conn=convexity_db, clock=CLOCK, quote_provider=qp, config=CFG, underlying_price_of=price)
    (row,) = _hist(convexity_db)
    assert (row["position_id"], row["mark"], row["bid"], row["spot"]) == (pid, 0.25, 0.20, None)
    assert calls == [] and chain.pulls == 1


def test_the_spot_is_the_passs_own_fetch_once_per_underlying(convexity_db):
    a, b = _book(convexity_db, "shadow"), _book(convexity_db, "shadow")
    price, calls = _spot_counter()
    qp, chain = _qp({CALL: (0.40, 0.60)})
    shadow_book.mark_shadow_positions(conn=convexity_db, clock=CLOCK, quote_provider=qp, config=CFG,
                                      underlying_price_of=price)
    assert [(r["position_id"], r["spot"]) for r in _hist(convexity_db)] == [(a, SPOT), (b, SPOT)]
    assert calls == ["FCX"] and chain.pulls == 1             # the #533 bound's one lookup; history added none


def test_a_vertical_records_its_spread_mark_without_a_bid(convexity_db):
    pid = _book(convexity_db, "real", short=SHORT, entry_pc=100.0)
    qp, _chain = _qp({CALL: (1.90, 2.10), SHORT: (0.45, 0.55)})
    monitor_positions(conn=convexity_db, clock=CLOCK, quote_provider=qp, config=CFG)
    (row,) = _hist(convexity_db)
    assert (row["position_id"], row["mark"], row["bid"], row["ask"]) == (pid, pytest.approx(1.5), None, None)


def test_no_feed_named_is_recorded_as_unknown(convexity_db):
    _book(convexity_db, "real")
    monitor_positions(conn=convexity_db, clock=CLOCK, quote_provider=_qp({CALL: (0.4, 0.6)}, feed=None)[0], config=CFG)
    assert _hist(convexity_db)[0]["feed"] is None


# ── only when a mark was stored ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("book", BOOKS)
def test_no_row_for_an_unmarked_rejected_or_expired_position(convexity_db, book):
    _book(convexity_db, book)                                          # no quote: unmarked
    _book(convexity_db, book, contract=PUT, kind="P", strike=30.0)     # mid 40 above the $30 put bound: rejected
    _book(convexity_db, book, contract="FCX260601C00055000", expiry=TODAY)   # expires today: closed at intrinsic
    qp, _chain = _qp({PUT: (0.0, 80.0)})
    res = _pass(convexity_db, book, qp, price=lambda _s: SPOT)
    assert (res.marked, res.unmarked, res.expired) == (0, 2, 1)
    assert _hist(convexity_db) == []


@pytest.mark.parametrize("book", BOOKS)
def test_a_profit_take_tick_records_its_mark(convexity_db, book):
    pid = _book(convexity_db, book)
    _pass(convexity_db, book, _qp({CALL: (4.0, 6.0)})[0])              # 5.00 ≥ 10 × 0.30: closes this tick
    assert [(r["position_id"], r["mark"]) for r in _hist(convexity_db)] == [(pid, 5.0)]


def test_mark_only_and_dry_run_passes_record_like_they_write_mark(convexity_db):
    pid = _book(convexity_db, "real", expiry=NEAR)                     # 9 DTE: a time-stop triggers
    closed = FixedClock(datetime(2026, 6, 1, 21, 0, tzinfo=UTC), market_open=False)
    res = monitor_positions(conn=convexity_db, clock=closed, quote_provider=_qp({CALL: (0.4, 0.6)})[0], config=CFG,
                            broker=object(), dry_run=False, mark_only=True)
    assert res.deferred == 1 and res.marked == 1
    res = monitor_positions(conn=convexity_db, clock=CLOCK, quote_provider=_qp({CALL: (0.4, 0.6)})[0], config=CFG,
                            dry_run=True)
    assert res.time_stopped == 1
    assert [r["position_id"] for r in _hist(convexity_db)] == [pid, pid]


# ── fail-soft: a failing history write changes nothing ──────────────────────────────────────────────────────────────

def _scenario(conn, book: str) -> tuple:
    """A pass with a plain mark, a profit-take, a time-stop, an unmarked row and an expiry; returns everything a book
    decides or stores (the result, and every row of its table)."""
    _book(conn, book)                                                   # plain mark
    _book(conn, book, contract="FCX261218C00060000", strike=60.0)       # profit-take
    _book(conn, book, contract="FCX260610C00055000", expiry=NEAR)       # time-stop
    _book(conn, book, contract="FCX261218C00070000", strike=70.0)       # no quote: unmarked
    _book(conn, book, contract="FCX260601C00055000", expiry=TODAY)      # expiry
    qp, _chain = _qp({CALL: (0.40, 0.60), "FCX261218C00060000": (4.0, 6.0), "FCX260610C00055000": (0.4, 0.6)})
    res = _pass(conn, book, qp, price=lambda _s: SPOT)
    table = {"real": "convexity_positions", "shadow": "shadow_positions"}.get(book, "fixed_basket_positions")
    rows = [{k: r[k] for k in r.keys() if k != "created_at"}   # a wall-clock default, not a decision
            for r in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
    return dataclasses.asdict(res), rows


@pytest.mark.parametrize("book", BOOKS)
def test_a_failing_history_write_leaves_marks_exits_and_counts_identical(convexity_db, tmp_path, caplog, book):
    expected = _scenario(convexity_db, book)
    assert len(_hist(convexity_db)) == 3
    mark_history.drain_tally()

    broken = state.connect(tmp_path / "broken.db")
    for p in sorted((ROOT / "scripts" / "migrations").glob("0*.py")):
        if p.name.startswith(("0019", "0024")):                         # data repairs: not part of the fixture schema
            continue
        _load(p).apply(broken)
    broken.execute("DROP TABLE position_marks")                         # every history write now raises
    broken.commit()
    with caplog.at_level(logging.WARNING, logger="mark_history"):
        got = _scenario(broken, book)
    assert got == expected
    fails = [r for r in caplog.records if "mark history write FAILED" in r.getMessage()]
    assert len(fails) == 1                                              # one WARNING; writes stop for the pass
    assert mark_history.drain_tally() == {book: (0, 3)}                 # every stored mark counted as failed


def test_a_raising_cache_peek_is_a_counted_failure_not_a_lost_mark(convexity_db, caplog):
    pid = _book(convexity_db, "real")
    qp, _chain = _qp({CALL: (0.40, 0.60)})

    def boom(_c):
        raise RuntimeError("cache peek broke")
    qp.cached_quote = boom
    with caplog.at_level(logging.WARNING, logger="mark_history"):
        res = monitor_positions(conn=convexity_db, clock=CLOCK, quote_provider=qp, config=CFG)
    assert res.marked == 1
    assert convexity_db.execute("SELECT mark FROM convexity_positions WHERE id=?", (pid,)).fetchone()[0] == 0.5
    assert _hist(convexity_db) == [] and mark_history.drain_tally() == {"real": (0, 1)}
    assert any("cache peek broke" in r.getMessage() for r in caplog.records)


class _Counting(AlpacaQuoteProvider):
    """Counts the quote reads the pass makes (a provider whose reads have side effects, like #565's scripted one)."""

    def __init__(self, chain):
        super().__init__(chain, option_feed=INDICATIVE)
        self.reads: list[str] = []

    def option_mid(self, c):
        self.reads.append(f"mid:{c}")
        return super().option_mid(c)

    def option_bid(self, c):
        self.reads.append(f"bid:{c}")
        return super().option_bid(c)


@pytest.mark.parametrize("book", BOOKS)
def test_recording_makes_no_quote_read(convexity_db, book):
    _book(convexity_db, book)
    _book(convexity_db, book, contract=PUT, kind="P", strike=30.0)
    qp = _Counting(_Chain({CALL: (0.40, 0.60), PUT: (0.20, 0.30)}))
    _pass(convexity_db, book, qp, price=lambda _s: SPOT)
    assert len(_hist(convexity_db)) == 2 and _hist(convexity_db)[1]["bid"] == 0.20
    assert qp.reads == [f"mid:{CALL}", f"mid:{PUT}"]          # the marks' own reads; history added none


def test_a_provider_without_a_cache_records_no_quote(convexity_db):
    from convexity_data import StaticQuoteProvider

    _book(convexity_db, "shadow")
    shadow_book.mark_shadow_positions(conn=convexity_db, clock=CLOCK, quote_provider=StaticQuoteProvider({CALL: 0.5}),
                                      config=CFG)
    (row,) = _hist(convexity_db)
    assert (row["mark"], row["bid"], row["ask"], row["feed"]) == (0.5, None, None, None)


def test_after_one_failure_the_pass_stops_trying(caplog):
    """A missing table or a locked DB (busy_timeout 5 s) costs one attempt per pass, not one per position."""
    class _Conn:
        attempts = 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, *_a):
            _Conn.attempts += 1
            raise sqlite3.OperationalError("database is locked")

    rec = mark_history.MarkRecorder(_Conn(), book="shadow", as_of=AS_OF, quote_provider=None)
    with caplog.at_level(logging.WARNING, logger="mark_history"):
        for pid in (1, 2, 3):
            assert rec.record({"id": pid, "contract_symbol": CALL, "symbol": "FCX"}, 1.0) is None
    assert _Conn.attempts == 1 and (rec.written, rec.failed) == (0, 3)
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING][0].startswith(
        "mark history write FAILED for shadow #1 (database is locked)")


@pytest.mark.parametrize("book", BOOKS)
@pytest.mark.parametrize("bad_tick", ["junk", "no_quote"])
def test_a_rejected_or_unquoted_tick_does_not_write_the_old_mark_as_fresh(convexity_db, book, bad_tick):
    """One good tick, then a tick whose mark is rejected (a $30 put quoted 0/80: mid 40 above its strike) or absent:
    exactly one row, the good one. The stored mark stays (the book's own rule); history does not repeat it."""
    pid = _book(convexity_db, book, contract=PUT, kind="P", strike=30.0)
    _pass(convexity_db, book, _qp({PUT: (0.20, 0.30)})[0])
    res = _pass(convexity_db, book, _qp({PUT: (0.0, 80.0)} if bad_tick == "junk" else {})[0])
    assert (res.marked, res.unmarked) == (0, 1)
    assert [(r["position_id"], r["mark"]) for r in _hist(convexity_db)] == [(pid, 0.25)]


@pytest.mark.parametrize("path, write", [("monitor.py", "state.mark_convexity_position(conn, pid, mark=mid"),
                                         ("shadow_book.py", "state.mark_shadow_position(conn, pid, mark=mid"),
                                         ("fixed_basket.py", "state.mark_fixed_basket_position(conn, pid, mark=mid")])
def test_record_follows_the_books_own_mark_write(path, write):
    """The row is written only after (so only when) the book stored the mark: the record call is the first statement
    after ``res.marked += 1``, which follows the mark write."""
    src = (ROOT / path).read_text()
    at = src.index(write)
    assert src.count("history.record(pos, mid)") == 1
    tail = src[at:].splitlines()
    assert tail[1].strip() == "res.marked += 1" and tail[2].strip().startswith("history.record(pos, mid)")


def test_a_caller_with_an_open_transaction_keeps_it_untouched(convexity_db, caplog):
    """The writer's ``with conn:`` would commit (or roll back) a caller's pending work. With a transaction open it does
    not write at all: a counted failure, the caller's transaction still open and its uncommitted row still there."""
    pid = _book(convexity_db, "real")
    convexity_db.execute("UPDATE convexity_positions SET mark = 9.99 WHERE id = ?", (pid,))   # opens a transaction
    assert convexity_db.in_transaction
    rec = mark_history.MarkRecorder(convexity_db, book="real", as_of=AS_OF, quote_provider=None)
    with caplog.at_level(logging.WARNING, logger="mark_history"):
        rec.record(convexity_db.execute("SELECT * FROM convexity_positions WHERE id=?", (pid,)).fetchone(), 0.5)
    assert convexity_db.in_transaction and (rec.written, rec.failed) == (0, 1)
    assert convexity_db.execute("SELECT COUNT(*) FROM position_marks").fetchone()[0] == 0
    convexity_db.rollback()                                             # the caller still owns it
    assert convexity_db.execute("SELECT mark FROM convexity_positions WHERE id=?", (pid,)).fetchone()[0] is None
    assert any("open transaction" in r.getMessage() for r in caplog.records)


def test_a_non_db_error_is_counted_per_row_and_the_pass_goes_on(convexity_db, caplog):
    """Only a DB-level error (sqlite3.OperationalError: locked, no table, disk) stops the pass's writes. A bad value (a
    non-finite mark: NaN, inf, -inf; inf would otherwise be stored) fails that row alone; the good marks between and
    after them are still recorded. One WARNING per pass for these, not one per row (the cycle tally has the count)."""
    marks = (float("nan"), 0.5, float("inf"), float("-inf"), 0.6)
    rows = [convexity_db.execute("SELECT * FROM convexity_positions WHERE id=?", (_book(convexity_db, "real"),))
            .fetchone() for _ in marks]
    rec = mark_history.MarkRecorder(convexity_db, book="real", as_of=AS_OF, quote_provider=None)
    with caplog.at_level(logging.WARNING, logger="mark_history"):
        for row, mark in zip(rows, marks, strict=True):
            rec.record(row, mark)
    assert (rec.written, rec.failed) == (2, 3)
    assert [r["mark"] for r in _hist(convexity_db)] == [0.5, 0.6]
    assert not convexity_db.in_transaction
    warns = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warns) == 1 and "is not a finite number" in warns[0] and "further row failures" in warns[0]
    assert mark_history.drain_tally() == {"real": (2, 3)}


def test_the_cycle_tally_warns_with_counts_on_failure_and_informs_otherwise(caplog):
    with caplog.at_level(logging.INFO, logger="mark_history"):
        mark_history._count("real", written=3)
        mark_history._count("shadow", written=10)
        assert mark_history.log_cycle_tally() == {"real": (3, 0), "shadow": (10, 0)}
        mark_history._count("real", written=2, failed=1)
        assert mark_history.log_cycle_tally() == {"real": (2, 1)}
        assert mark_history.log_cycle_tally() == {}
    msgs = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert msgs[0] == ("INFO", "mark history: written real=3 shadow=10")
    assert msgs[1][0] == "WARNING" and "1 write(s) FAILED" in msgs[1][1] and "real=2(failed 1)" in msgs[1][1]
    assert msgs[2] == ("INFO", "mark history: written none")


def test_the_orchestrator_logs_the_tally_after_every_books_mark_pass():
    src = (ROOT / "orchestrator.py").read_text()
    at = src.index("mark_history.log_cycle_tally()")
    assert src.index("fixed_basket.mark_fixed_basket_positions(") < at < src.index("# 1d. Drawdown pages")
    assert src.index("shadow_book.mark_shadow_positions(") < at and src.index("mres = monitor_positions(") < at


# ── the migration ───────────────────────────────────────────────────────────────────────────────────────────────────

def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_0025_is_idempotent_and_indexed():
    conn = sqlite3.connect(":memory:")
    mig = _load(ROOT / "scripts" / "migrations" / "0025_position_marks.py")
    mig.apply(conn)
    conn.execute("INSERT INTO position_marks (book, position_id, marked_at, mark) VALUES ('real', 1, 't', 1.0)")
    mig.apply(conn)                                                     # a re-run neither fails nor drops data
    assert conn.execute("SELECT COUNT(*) FROM position_marks").fetchone()[0] == 1
    (idx,) = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='position_marks'").fetchall()
    assert "(book, position_id, marked_at)" in idx[0]


def test_migration_0025_converges_after_a_kill_between_its_statements():
    """Killed after CREATE TABLE, before CREATE INDEX: the re-run creates the index (no early return on the table)."""
    conn = sqlite3.connect(":memory:")
    mig = _load(ROOT / "scripts" / "migrations" / "0025_position_marks.py")
    mig.apply(conn)
    conn.execute("DROP INDEX ix_position_marks_pos")
    mig.apply(conn)
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name='ix_position_marks_pos'"
                        ).fetchone()[0] == 1


def test_migration_0025_converges_when_two_units_apply_it(tmp_path):
    """Two units starting at once: both see 25 pending, one applies it first; the second's apply must not fail."""
    path = tmp_path / "two.db"
    mig = _load(ROOT / "scripts" / "migrations" / "0025_position_marks.py")
    a, b = sqlite3.connect(path), sqlite3.connect(path)

    class _Interleaved:
        """``b``, with unit ``a``'s whole apply landing right after ``b``'s first statement (the race window)."""
        first = True

        def execute(self, *args):
            cur = b.execute(*args)
            if _Interleaved.first:
                _Interleaved.first = False
                with a:
                    mig.apply(a)
            return cur

    with b:
        mig.apply(_Interleaved())                                       # an existence check then CREATE raises here
    assert b.execute("SELECT COUNT(*) FROM sqlite_master WHERE tbl_name='position_marks'").fetchone()[0] == 2


def test_the_deploy_runner_applies_0025_once_on_an_empty_db(tmp_path, monkeypatch, capsys):
    """``deploy.sh`` (DEV and PROD) runs ``scripts/run_migrations.py``; PROD's inert DB is the empty case."""
    path = tmp_path / "inert.db"
    runner = _load(ROOT / "scripts" / "run_migrations.py")
    monkeypatch.setattr(runner, "load_config", lambda: {"database": {"path": str(path)}})
    monkeypatch.setattr("sys.argv", ["run_migrations.py"])
    assert runner.main() == 0 and "Applying 0025_position_marks.py" in capsys.readouterr().out
    assert runner.main() == 0 and "0025" not in capsys.readouterr().out
    conn = state.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM position_marks").fetchone()[0] == 0
    assert 25 in {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    conn.close()


# ── inert: nothing that decides anything reads it ───────────────────────────────────────────────────────────────────

# The only runtime files that may name the table: its writer, its migration, its read-only report.
TABLE_ALLOWED = {"mark_history.py", "scripts/migrations/0025_position_marks.py", "scripts/probe_mark_peaks.py"}
# The only runtime modules that may import the writer: the four books' mark passes and the cycle's tally line.
IMPORT_ALLOWED = {"monitor.py", "shadow_book.py", "fixed_basket.py", "orchestrator.py"}
WRITER_API = {"MarkRecorder", "log_cycle_tally"}


def _runtime_py() -> list[Path]:
    skip = ("tests", "venv", ".venv", "node_modules", ".git")
    return [p for p in ROOT.rglob("*.py") if not any(part in skip for part in p.relative_to(ROOT).parts)
            and not p.name.startswith("test_") and p.name != "conftest.py"]


def test_no_runtime_module_but_the_writer_and_the_report_names_the_table():
    offenders = sorted(str(p.relative_to(ROOT)) for p in _runtime_py()
                       if "position_marks" in p.read_text() and str(p.relative_to(ROOT)) not in TABLE_ALLOWED)
    assert offenders == []


def test_the_writer_only_inserts():
    tree = ast.parse((ROOT / "mark_history.py").read_text())
    sql = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
           and "position_marks" in n.value and n.value.lstrip().upper().startswith(("SELECT", "INSERT", "UPDATE",
                                                                                    "DELETE", "WITH"))]
    assert sql and all(s.lstrip().upper().startswith("INSERT INTO POSITION_MARKS") for s in sql)


def test_only_the_mark_passes_import_the_writer_and_only_to_write():
    importers = set()
    for p in _runtime_py():
        tree = ast.parse(p.read_text())
        rel = str(p.relative_to(ROOT))
        imports = any((isinstance(n, ast.Import) and any(a.name == "mark_history" for a in n.names))
                      or (isinstance(n, ast.ImportFrom) and n.module == "mark_history") for n in ast.walk(tree))
        if not imports or rel == "mark_history.py":
            continue
        importers.add(rel)
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                and isinstance(n.value, ast.Name) and n.value.id == "mark_history"}
        assert used <= WRITER_API, (rel, used)
        # Nor may the pass read the recorder's own counts.
        counts = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                  and n.attr in ("written", "failed") and isinstance(n.value, ast.Name) and n.value.id == "history"]
        assert counts == [], (rel, counts)
        # A recorder's ``record`` is only ever a bare statement: its (None) result can't feed a decision.
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "record" \
                    and isinstance(n.func.value, ast.Name) and n.func.value.id == "history":
                parents = [s for s in ast.walk(tree) if isinstance(s, ast.Expr) and s.value is n]
                assert parents, (rel, ast.unparse(n))
    assert importers == IMPORT_ALLOWED


# Text-level tripwires (not proof: a determined indirection can evade any text check). They catch the plain ways a
# decision module could reach the writer or the table: an aliased or from-import, getattr / importlib by name, and a
# name pieced together from string literals ("mark_" + "history").
ALLOWED_TOKENS = ("import mark_history\n", "mark_history.MarkRecorder(", "mark_history.log_cycle_tally(")


def _squash(text: str) -> str:
    """Drop quotes, ``+``, whitespace and parentheses, so a name split across string literals joins back up."""
    return re.sub(r"""["'+\s()\\]""", "", text)


def test_the_four_mark_pass_files_name_the_writer_only_to_import_build_and_tally():
    for rel in sorted(IMPORT_ALLOWED):
        text = (ROOT / rel).read_text()
        assert "position_marks" not in _squash(text), rel
        rest = text
        for tok in ALLOWED_TOKENS:
            rest = rest.replace(tok, "")
        assert "mark_history" not in rest and "mark_history" not in _squash(rest), rel
        assert text.count("import mark_history\n") == 1, rel


def test_no_other_runtime_file_names_the_writer_or_the_table_at_all():
    offenders = []
    for p in _runtime_py():
        rel = str(p.relative_to(ROOT))
        if rel in IMPORT_ALLOWED or rel in TABLE_ALLOWED:
            continue
        squashed = _squash(p.read_text())
        offenders += [(rel, name) for name in ("mark_history", "position_marks") if name in squashed]
    assert offenders == []
