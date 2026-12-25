"""Corporate-action settlement (#586; operator word 2026-12-25, settlement option A): a position on a name delisted
through an acquisition settles on the delisting date at intrinsic value against the deal consideration.

**The deal terms are DATA, not inference.** ``corporate_actions.json`` (repo root, beside ``restricted.json``) is a
small dated register the operator reviews: per acquired symbol, the delisting date, the cash per share, the acquirer
and its shares per share (mixed consideration), and the source filings. Nothing here scrapes, reads a filing or asks
an LLM; the listing guard (``listing_guard.py``, #458) only signals that an entry is needed (a held name that is
delisted or venue-inactive with no entry is a WARNING) and the position stays open and flagged, never guessed.

The rule (PREREG_FIXED_BASKET_NULL conformance note 2026-12-25):

- **consideration** per share = cash + ratio × the acquirer's close ON the delisting date (the existing bars adapter,
  ``AlpacaClient.get_stock_bars``, read as of that date's session close: no bar after it is ever requested or used).
  All cash (ratio 0, no acquirer) needs no price read.
- **value** per share: call ``max(0, consideration − strike)``, put ``max(0, strike − consideration)``, a debit
  vertical the long leg's intrinsic minus the short leg's, floored at 0 and capped at the width. Per contract ×100,
  as every other close (``realized_pnl`` / ``realized_multiple``).
- **closed_at** = the delisting date's session close (16:00 ET, or the early close). Booking happens at the first
  cycle after the register entry is on the box, so it is usually a LATE booking of a past event: the row's
  ``marked_at`` carries the booking time (``marked_at > closed_at`` marks a late booking) and the run note names it.
- **Exit reason** ``corporate_action_settlement`` (``EXIT_REASON``), so every read can show results with and without
  these closes.

**Scope.** The null books (shadow, 3A, 3B) settle in-DB, as they settle expiry. The REAL book never books one here:
a real position on a register name past its delisting date is left open, logged at WARNING and paged once per ET day
(``monitor.CORPORATE_ACTION_PAGE``), because the journal must never claim a close the venue has not made (deferral in
the #586 PR). A settlement is not a mark: nothing here writes the mark-history table, and no gate, sizing
or cap reads anything it computes.

**Fail-closed per position.** A missing register entry, a delisting date whose close has not happened yet, an
expiry before the delisting date (the normal expiry path owns it), a row opened after the delisting close, a
half-described vertical or an acquirer price that cannot be read leaves the row OPEN and counted; never a partial or
guessed booking. A row the guarded UPDATE no longer finds open (an overlapping run closed it) is ``gone``: the pass
moves on and writes nothing else to it.

**An unreadable register** (absent, unparseable, or any entry failing validation: unknown key, non-finite / boolean /
negative cash, nothing paid, a ratio without an acquirer or the reverse, the acquirer being the symbol itself, a
delisting date that is not an NYSE session, a duplicate symbol) raises ``CorporateActionRegisterError``. The
orchestrator then builds a ``Settler`` with an empty register and ``register_error`` set: no row settles, and the null
passes also HOLD every expiry close that cycle (``holds_expiry``; rows stay open, one WARNING per pass naming the
error), so a typo in the register can never turn a settlement into an ``expiry`` with another date. The real book's
expiry is exactly as on main (its pass reads only ``due``, which an empty register never satisfies).
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import nyse_calendar
from clock import ET, et_date

log = logging.getLogger("corporate_actions")

DEFAULT_PATH = Path(__file__).resolve().parent / "corporate_actions.json"
EXIT_REASON = "corporate_action_settlement"
# The null_exits stamp's new component (shadow_book.NULL_EXITS_STAMP): record-segmenting for the null-book records.
STAMP = "corporate_action_settlement_v1"
CONTRACT_MULTIPLIER = 100.0


class CorporateActionRegisterError(RuntimeError):
    """``corporate_actions.json`` is absent or malformed. The orchestrator settles nothing that cycle and the null
    passes hold their expiry closes (``holds_expiry``); the real book runs as on main."""


@dataclass(frozen=True)
class Deal:
    """One register entry: the per-share consideration of an acquisition that delisted ``symbol``."""

    symbol: str
    delisting_date: date
    cash: float
    acquirer: str | None
    ratio: float          # acquirer shares per share (0 for all cash)
    source: str

    def describe(self) -> str:
        stock = f" + {self.ratio:.4f}×{self.acquirer}" if self.acquirer else ""
        return f"{self.symbol} delisted {self.delisting_date} at ${self.cash:.2f}{stock}"


_ENTRY_KEYS = frozenset({"symbol", "delisting_date", "cash_per_share", "acquirer", "acquirer_shares_per_share",
                         "source", "record", "entered"})
_TOP_KEYS = frozenset({"_comment", "deals"})


def _number(sym: str, name: str, value: Any) -> float:
    """A finite, non-negative JSON number (a boolean, a string, NaN or ±inf is a defect, never coerced)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{sym}: {name} {value!r} is not a finite non-negative number")
    return float(value)


def _entry(raw: Any) -> Deal:
    if not isinstance(raw, dict):
        raise ValueError(f"entry is not an object: {raw!r}")
    sym = raw.get("symbol")
    if not isinstance(sym, str) or not sym.strip():
        raise ValueError(f"entry without a symbol: {raw!r}")
    sym = sym.strip().upper()
    unknown = set(raw) - _ENTRY_KEYS
    if unknown:
        raise ValueError(f"{sym}: unknown key(s) {sorted(unknown)}")
    d = date.fromisoformat(str(raw["delisting_date"]))
    if not nyse_calendar.covers(d):   # outside the table only the weekend rule applies: a holiday would pass
        raise ValueError(f"{sym}: delisting date {d} is outside the NYSE calendar's covered years "
                         f"{nyse_calendar.COVERED_YEARS} (extend nyse_calendar first)")
    if not nyse_calendar.is_trading_day(d):
        raise ValueError(f"{sym}: delisting date {d} is not an NYSE session")
    cash = _number(sym, "cash_per_share", raw["cash_per_share"])
    ratio = _number(sym, "acquirer_shares_per_share", raw.get("acquirer_shares_per_share", 0))
    acquirer = raw.get("acquirer")
    if acquirer is not None and (not isinstance(acquirer, str) or not acquirer.strip()):
        raise ValueError(f"{sym}: acquirer is not a symbol")
    acquirer = acquirer.strip().upper() if acquirer is not None else None
    if (acquirer is None) != (ratio == 0.0):
        raise ValueError(f"{sym}: an acquirer needs a positive ratio and a ratio needs an acquirer")
    if acquirer == sym:
        raise ValueError(f"{sym}: the acquirer is the symbol itself")
    if cash == 0.0 and ratio == 0.0:
        raise ValueError(f"{sym}: the deal pays nothing")
    source = raw.get("source")
    if not isinstance(source, str) or not source.strip():
        raise ValueError(f"{sym}: no source filing")
    return Deal(symbol=sym, delisting_date=d, cash=cash, acquirer=acquirer, ratio=ratio, source=source.strip())


def load_register(path: str | Path | None = None) -> dict[str, Deal]:
    """``symbol -> Deal``. Absent or malformed (a bad field, a duplicate symbol) raises
    ``CorporateActionRegisterError``: the file ships in-repo, so a broken one is a defect, never an empty register."""
    p = Path(path) if path is not None else DEFAULT_PATH
    try:
        raw = json.loads(p.read_text())
        deals = raw.get("deals") if isinstance(raw, dict) else None
        if not isinstance(deals, list):
            raise ValueError("expected {'deals': [...]}")
        if set(raw) - _TOP_KEYS:
            raise ValueError(f"unknown top-level key(s) {sorted(set(raw) - _TOP_KEYS)}")
        out: dict[str, Deal] = {}
        for e in deals:
            deal = _entry(e)
            if deal.symbol in out:
                raise ValueError(f"duplicate entry for {deal.symbol}")
            out[deal.symbol] = deal
        return out
    except Exception as e:
        raise CorporateActionRegisterError(f"corporate_actions.json at {p} is absent or malformed: "
                                           f"{type(e).__name__}: {e}") from e


def session_close_utc(d: date) -> datetime:
    """``d``'s session close in UTC: ``nyse_calendar.session_close`` (16:00 ET, 13:00 ET on an early close). A
    non-session ``d`` (never a register date: ``load_register`` rejects one) falls back to 16:00 ET."""
    t = nyse_calendar.session_close(d) or time(16, 0)
    return datetime.combine(d, t, tzinfo=ET).astimezone(UTC)


def bars_close_on(client: Any, *, feed: Any | None = None) -> Callable[[str, date], float]:
    """``close_on(symbol, d)``: ``symbol``'s daily close dated ``d`` (ET) through the existing bars adapter
    (``AlpacaClient.get_stock_bars``), requested with ``end`` = ``d``'s session close so no later bar is read, and
    UNADJUSTED (``Adjustment.RAW``: the close that printed that day, never one restated by a later split or
    dividend). Raises ``LookupError`` when that day's bar is absent. Reads only; writes no cache (a narrow window must
    never replace the shared bars cache)."""
    from alpaca.data.enums import Adjustment

    from data.market import _bar_records

    def close_on(symbol: str, d: date) -> float:
        end = session_close_utc(d)
        kw: dict[str, Any] = {"adjustment": Adjustment.RAW}
        if feed is not None:
            kw["feed"] = feed
        barset = client.get_stock_bars(symbol, start=end - timedelta(days=10), end=end, **kw)
        for r in reversed(_bar_records(barset, symbol)):
            ts = datetime.fromisoformat(r["ts"])
            ts = ts if ts.tzinfo else ts.replace(tzinfo=UTC)
            if ts > end:
                continue   # belt and braces: nothing after the delisting date's close
            if ts.astimezone(ET).date() == d:
                return float(r["close"])
        raise LookupError(f"no {symbol} daily bar dated {d}")

    return close_on


def settlement_value(row: Any, consideration: float) -> float:
    """Per-share value of the position's structure against ``consideration`` (a vertical: long − short, which lies
    in [0, width] by construction). ``row`` is a position row (``structure_kind``, ``strike``, optional
    ``short_strike`` + ``short_contract_symbol``). Exactly one of the two short fields raises ``ValueError``: a
    half-described vertical is never valued as a naked long."""
    kind = str(row["structure_kind"]).upper()
    k = float(row["strike"])

    def intrinsic(strike: float) -> float:
        return max(0.0, consideration - strike) if kind == "C" else max(0.0, strike - consideration)

    short = _get(row, "short_strike")
    short_symbol = _get(row, "short_contract_symbol")
    if (short is None) != (not short_symbol):
        raise ValueError(f"half-described vertical: short_strike={short!r} short_contract_symbol={short_symbol!r}")
    if short is None:
        return intrinsic(k)
    # Long minus short, floored at 0; it cannot exceed the width |short − long| (both legs are the same kind).
    return max(0.0, intrinsic(k) - intrinsic(float(short)))


def _get(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def _parse_ts(value: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        s = str(value)
        return datetime.fromisoformat(s).date() if "T" in s else date.fromisoformat(s)
    except ValueError:
        return None


@dataclass
class Settler:
    """One cycle's view of the register at ``now``. ``close_on(symbol, d)`` reads an acquirer's close (None: no
    reader, so a mixed deal cannot be valued and stays open). The consideration is read once per deal per cycle.
    ``register_error``: the register could not be read (the register is then empty; see ``holds_expiry``)."""

    register: dict[str, Deal]
    now: datetime
    close_on: Callable[[str, date], float] | None = None
    register_error: str | None = None
    # False when an earlier run this ET day already warned that the register is unreadable (the orchestrator reads
    # its run notes): the passes then log the held expiries at INFO; the count and the run note stay every cycle.
    warn_register: bool = True
    _values: dict[str, float | Exception] = field(default_factory=dict)

    @classmethod
    def from_register(cls, *, now: datetime, close_on: Callable[[str, date], float] | None = None,
                      path: str | Path | None = None) -> Settler:
        return cls(register=load_register(path), now=now, close_on=close_on)

    def entry(self, symbol: str) -> Deal | None:
        return self.register.get(str(symbol or "").upper())

    def check(self, pos: Any) -> tuple[Deal | None, str | None]:
        """``(deal, None)`` when ``deal`` settles ``pos`` now; ``(None, why)`` when an entry's delisting close has
        passed but the row can never settle against it (opened after that close, or an unreadable ``opened_at``);
        else ``(None, None)``: no entry, a delisting close still ahead of ``now`` (a future-dated entry settles
        nothing), or a position expired before the delisting date (expiry owns those)."""
        deal = self.entry(pos["symbol"])
        if deal is None:
            return None, None
        close = session_close_utc(deal.delisting_date)
        if self.now < close:
            return None, None
        expiry = _parse_date(pos["expiry"])
        if expiry is not None and expiry < deal.delisting_date:
            return None, None
        opened = _parse_ts(_get(pos, "opened_at"))
        if opened is None:
            return None, f"opened_at {_get(pos, 'opened_at')!r} unreadable"
        if opened > close:
            return None, f"opened after the delisting close ({opened.isoformat()} > {close.isoformat()})"
        return deal, None

    def due(self, pos: Any) -> Deal | None:
        """The deal that settles ``pos`` now, or None (``check``)."""
        return self.check(pos)[0]

    def consideration(self, deal: Deal) -> float:
        """Cash + ratio × the acquirer's close on the delisting date. Raises (LookupError / anything the reader
        raises) when it cannot be read; the failure is remembered for the cycle so a dead read is tried once."""
        if deal.symbol not in self._values:
            try:
                if deal.acquirer is None:
                    value: float | Exception = deal.cash
                elif self.close_on is None:
                    value = LookupError(f"no bars reader for {deal.acquirer}")
                else:
                    px = float(self.close_on(deal.acquirer, deal.delisting_date))
                    if not (math.isfinite(px) and px > 0):
                        raise ValueError(f"{deal.acquirer} close {px!r} on {deal.delisting_date} is not a price")
                    value = deal.cash + deal.ratio * px
            except Exception as e:  # noqa: BLE001 — remembered, raised to the caller below
                value = e
            self._values[deal.symbol] = value
        v = self._values[deal.symbol]
        if isinstance(v, Exception):
            raise v
        return v

    def consideration_text(self, deal: Deal) -> str:
        v = self._values.get(deal.symbol)
        if deal.acquirer is None or not isinstance(v, float):
            return f"${deal.cash:.2f} cash"
        px = (v - deal.cash) / deal.ratio
        return (f"${deal.cash:.2f} + {deal.ratio:.4f}×{deal.acquirer} {deal.delisting_date} close {px:.2f} "
                f"= {v:.4f}")


@dataclass
class NullSettlement:
    """What ``settle_null_row`` did with one row: 'settled'; 'unsettled' (due, but the value could not be read or the
    row can never settle against its entry; left open); 'gone' (due, but the guarded UPDATE found the row no longer
    open: an overlapping run closed it, so the caller must write nothing else to it); 'none' (not due). ``note`` is
    the run-note text."""

    outcome: str
    note: str = ""


def settle_null_row(conn, pos: Any, *, table: str, settler: Settler | None, booked_at: str,
                    label: str) -> NullSettlement:
    """Settle one OPEN null-book row on a register name (``table``: ``shadow_positions`` / ``fixed_basket_positions``).
    Books nothing unless the whole value is known; idempotent (the UPDATE is guarded by ``status = 'open'``)."""
    import state

    if settler is None:
        return NullSettlement("none")
    deal, why = settler.check(pos)
    pid = int(pos["id"])
    if why is not None:
        entry = settler.entry(pos["symbol"])
        note = f"{label} #{pid} {pos['symbol']} UNSETTLED ({why.split(' (')[0]}; {et_date(settler.now)})"
        # once per ET day per row at WARNING (the debounce is the run note, which the caller writes every cycle)
        level = logging.INFO if noted(conn, note) else logging.WARNING
        log.log(level, "%s #%d %s %s: register entry (%s) but the row cannot settle against it: %s — left OPEN, "
                "never marked or expired; resolve it by hand", label, pid, pos["symbol"], pos["contract_symbol"],
                entry.describe() if entry else "?", why)
        return NullSettlement("unsettled", note)
    if deal is None:
        return NullSettlement("none")
    try:
        c = settler.consideration(deal)
        value = settlement_value(pos, c)
    except Exception as e:  # noqa: BLE001 — per position: never a partial or guessed booking
        log.warning("%s #%d %s %s: corporate action due (%s) but it could not be valued — left OPEN, "
                    "retried next cycle: %s", label, pid, pos["symbol"], pos["contract_symbol"], deal.describe(), e)
        return NullSettlement("unsettled", f"{label} #{pid} {pos['symbol']} UNSETTLED ({type(e).__name__})")
    contracts = int(pos["contracts"])
    entry_pc = float(pos["entry_premium_per_contract"])
    total = float(pos["total_premium"])
    pnl = (value * CONTRACT_MULTIPLIER - entry_pc) * contracts
    mult = (value * CONTRACT_MULTIPLIER * contracts) / total if total > 0 else 0.0
    closed_at = session_close_utc(deal.delisting_date).isoformat()
    n = state.settle_null_position(conn, table, pid, exit_price=value, realized_pnl=pnl, realized_multiple=mult,
                                   reason=EXIT_REASON, closed_at=closed_at, booked_at=booked_at)
    if n != 1:   # no longer open (an overlapping run settled or closed it): the caller writes nothing else to it
        log.info("%s #%d %s: no longer open at settlement — left as it is", label, pid, pos["symbol"])
        return NullSettlement("gone")
    text = (f"{label} #{pid} {pos['contract_symbol']} ×{contracts} @ {value:.2f} ({pos['structure_kind']} "
            f"{float(pos['strike']):g} vs {settler.consideration_text(deal)}) multiple {mult:.2f} "
            f"closed_at {closed_at} (booked late {booked_at[:16]})")
    log.info("CORPORATE ACTION SETTLED %s — %s; source %s", text, deal.describe(), deal.source)
    return NullSettlement("settled", text)


def noted(conn, text: str) -> bool:
    """True when any run note already holds ``text`` (the once-per-ET-day debounce: ``text`` carries the ET date, as
    the orchestrator's read-failure pages do). A failed read counts as not noted: a duplicate WARNING beats none."""
    try:
        return conn.execute("SELECT 1 FROM runs WHERE instr(note, ?) > 0 LIMIT 1", (text,)).fetchone() is not None
    except Exception:  # noqa: BLE001
        return False


def holds_expiry(settler: Settler | None) -> bool:
    """True when the register could not be read this cycle: the null passes then close no row at expiry (it might
    be a register name whose settlement the broken register hides). The real book never asks."""
    return settler is not None and settler.register_error is not None
