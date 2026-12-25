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
expiry before the delisting date (the normal expiry path owns it) or an acquirer price that cannot be read leaves
the row OPEN and counted; never a partial or guessed booking. An unreadable register raises
``CorporateActionRegisterError``; the orchestrator then runs the cycle with no settlement (every row stays open).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import nyse_calendar
from clock import ET

log = logging.getLogger("corporate_actions")

DEFAULT_PATH = Path(__file__).resolve().parent / "corporate_actions.json"
EXIT_REASON = "corporate_action_settlement"
# The null_exits stamp's new component (shadow_book.NULL_EXITS_STAMP): record-segmenting for the null-book records.
STAMP = "corporate_action_settlement_v1"
CONTRACT_MULTIPLIER = 100.0


class CorporateActionRegisterError(RuntimeError):
    """``corporate_actions.json`` is absent or malformed. The caller settles nothing (every row stays open)."""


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


def _entry(raw: Any) -> Deal:
    if not isinstance(raw, dict):
        raise ValueError(f"entry is not an object: {raw!r}")
    sym = raw.get("symbol")
    if not isinstance(sym, str) or not sym.strip():
        raise ValueError(f"entry without a symbol: {raw!r}")
    d = date.fromisoformat(str(raw["delisting_date"]))
    cash = float(raw["cash_per_share"])
    acquirer = raw.get("acquirer")
    ratio = float(raw.get("acquirer_shares_per_share") or 0.0)
    if cash < 0 or ratio < 0:
        raise ValueError(f"{sym}: negative consideration")
    if (acquirer is None) != (ratio == 0.0):
        raise ValueError(f"{sym}: an acquirer needs a positive ratio and a ratio needs an acquirer")
    if acquirer is not None and (not isinstance(acquirer, str) or not acquirer.strip()):
        raise ValueError(f"{sym}: acquirer is not a symbol")
    source = raw.get("source")
    if not isinstance(source, str) or not source.strip():
        raise ValueError(f"{sym}: no source filing")
    return Deal(symbol=sym.strip().upper(), delisting_date=d, cash=cash,
                acquirer=acquirer.strip().upper() if acquirer else None, ratio=ratio, source=source.strip())


def load_register(path: str | Path | None = None) -> dict[str, Deal]:
    """``symbol -> Deal``. Absent or malformed (a bad field, a duplicate symbol) raises
    ``CorporateActionRegisterError``: the file ships in-repo, so a broken one is a defect, never an empty register."""
    p = Path(path) if path is not None else DEFAULT_PATH
    try:
        raw = json.loads(p.read_text())
        deals = raw.get("deals") if isinstance(raw, dict) else None
        if not isinstance(deals, list):
            raise ValueError("expected {'deals': [...]}")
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
    """``d``'s session close (ET; the early close on a half day; 16:00 when ``d`` is not a session) in UTC."""
    t = nyse_calendar.session_close(d) or time(16, 0)
    return datetime.combine(d, t, tzinfo=ET).astimezone(UTC)


def bars_close_on(client: Any, *, feed: Any | None = None) -> Callable[[str, date], float]:
    """``close_on(symbol, d)``: ``symbol``'s daily close dated ``d`` (ET) through the existing bars adapter
    (``AlpacaClient.get_stock_bars``), requested with ``end`` = ``d``'s session close so no later bar is read. Raises
    ``LookupError`` when that day's bar is absent. Reads only; writes no cache (a narrow window must never replace
    the shared bars cache)."""
    from data.market import _bar_records

    def close_on(symbol: str, d: date) -> float:
        end = session_close_utc(d)
        kw = {} if feed is None else {"feed": feed}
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
    in [0, width] by construction). ``row`` is a position row (``structure_kind``, ``strike``, optional ``short_strike``)."""
    kind = str(row["structure_kind"]).upper()
    k = float(row["strike"])

    def intrinsic(strike: float) -> float:
        return max(0.0, consideration - strike) if kind == "C" else max(0.0, strike - consideration)

    short = _get(row, "short_strike")
    if short is None or not _get(row, "short_contract_symbol"):
        return intrinsic(k)
    # Long minus short, floored at 0; it cannot exceed the width |short − long| (both legs are the same kind).
    return max(0.0, intrinsic(k) - intrinsic(float(short)))


def _get(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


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
    reader, so a mixed deal cannot be valued and stays open). The consideration is read once per deal per cycle."""

    register: dict[str, Deal]
    now: datetime
    close_on: Callable[[str, date], float] | None = None
    _values: dict[str, float | Exception] = field(default_factory=dict)

    @classmethod
    def from_register(cls, *, now: datetime, close_on: Callable[[str, date], float] | None = None,
                      path: str | Path | None = None) -> Settler:
        return cls(register=load_register(path), now=now, close_on=close_on)

    def entry(self, symbol: str) -> Deal | None:
        return self.register.get(str(symbol or "").upper())

    def due(self, pos: Any) -> Deal | None:
        """The deal that settles ``pos`` now, or None: an entry for its symbol whose delisting date's close is at or
        before ``now`` (a future-dated entry settles nothing), on a position not expired before that date (expiry
        owns those)."""
        deal = self.entry(pos["symbol"])
        if deal is None or self.now < session_close_utc(deal.delisting_date):
            return None
        expiry = _parse_date(pos["expiry"])
        if expiry is not None and expiry < deal.delisting_date:
            return None
        return deal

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
                    if not px > 0:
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
    """What ``settle_null_row`` did with one row: 'settled', 'unsettled' (due, but the value could not be read;
    left open) or 'none' (not due). ``note`` is the run-note text."""

    outcome: str
    note: str = ""


def settle_null_row(conn, pos: Any, *, table: str, settler: Settler | None, booked_at: str,
                    label: str) -> NullSettlement:
    """Settle one OPEN null-book row on a register name (``table``: ``shadow_positions`` / ``fixed_basket_positions``).
    Books nothing unless the whole value is known; idempotent (the UPDATE is guarded by ``status = 'open'``)."""
    import state

    if settler is None:
        return NullSettlement("none")
    deal = settler.due(pos)
    if deal is None:
        return NullSettlement("none")
    pid = int(pos["id"])
    try:
        c = settler.consideration(deal)
    except Exception as e:  # noqa: BLE001 — per position: never a partial or guessed booking
        log.warning("%s #%d %s %s: corporate action due (%s) but its consideration could not be read — left OPEN, "
                    "retried next cycle: %s", label, pid, pos["symbol"], pos["contract_symbol"], deal.describe(), e)
        return NullSettlement("unsettled", f"{label} #{pid} {pos['symbol']} UNSETTLED ({type(e).__name__})")
    value = settlement_value(pos, c)
    contracts = int(pos["contracts"])
    entry_pc = float(pos["entry_premium_per_contract"])
    total = float(pos["total_premium"])
    pnl = (value * CONTRACT_MULTIPLIER - entry_pc) * contracts
    mult = (value * CONTRACT_MULTIPLIER * contracts) / total if total > 0 else 0.0
    closed_at = session_close_utc(deal.delisting_date).isoformat()
    n = state.settle_null_position(conn, table, pid, exit_price=value, realized_pnl=pnl, realized_multiple=mult,
                                   reason=EXIT_REASON, closed_at=closed_at, booked_at=booked_at)
    if n != 1:
        return NullSettlement("none")   # no longer open (settled or closed elsewhere): nothing to do
    text = (f"{label} #{pid} {pos['contract_symbol']} ×{contracts} @ {value:.2f} ({pos['structure_kind']} "
            f"{float(pos['strike']):g} vs {settler.consideration_text(deal)}) multiple {mult:.2f} "
            f"closed_at {closed_at} (booked late {booked_at[:16]})")
    log.info("CORPORATE ACTION SETTLED %s — %s; source %s", text, deal.describe(), deal.source)
    return NullSettlement("settled", text)
