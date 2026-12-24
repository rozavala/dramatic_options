"""The no-arbitrage mark bound every book's mark goes through (#533).

On 2026-11-18 a broken opening quote (bid 0, ask ≈20.2) marked the real book's $6-strike RDW put at 10.10. A put
cannot be worth more than its strike, yet ``option_mid`` accepted it (bid ≥ 0, ask ≥ bid), the mark crossed the 10×
profit-take, and the journal booked a phantom +$9,150 close. This module is the one place a position's mark is
taken from a quote provider and checked against the most the option can be worth:

* a **put** (single leg) — its strike, read from the OSI symbol (``parse_osi``); needs nothing else;
* a **vertical** (the debit spreads in ``verticals``) — its strike width; needs nothing else;
* a **call** (single leg) — the underlying price, from the monitor's own ``underlying_price_of``. It is fetched only
  for a call that has a quote, once per underlying per mark pass (memoized), and never for an adjusted OCC class
  (root ≠ ticker: a non-standard deliverable, which the ticker's price doesn't bound). When the price is not
  available (no ``underlying_price_of``, a failed or non-positive lookup) the call is marked exactly as before the
  bound existed — no bound is invented. The first failed lookup in a pass stops further lookups for that pass, so
  a data outage costs one timeout per pass, not one per name (the 2026-09-11 mark-budget lesson).

A mark above its bound is **rejected**: ``BoundedMarker.mark`` returns None, so the caller counts the position
unmarked, leaves its stored mark untouched and fires no exit on it this tick; a WARNING names the bid, ask and bound.
Every book (the real monitor, the shadow null book, the 3A/3B no-gate books) marks through ``BoundedMarker``.

**A profit-take needs a sellable bid** (#537; PREREG_FIXED_BASKET_NULL conformance note 2026-11-19, tightened the same
day from bid > 0). The bound cannot catch a junk quote whose mid lands between 10× entry and the bound (a $0.30 call
on a $50 stock quoted bid 0 / ask 10 marks 5.00, and bid 0.01 / ask 10 marks 5.005), and the null books book a
profit-take at the mark. ``sellable_bid`` is the one test every book applies at the tick a profit-take triggers: the
bid must be at least ``convexity_exits.min_close_bid`` (0.05), the real book's own sell floor — for a vertical, the
LONG leg's bid (the leg whose value makes the spread's gain, and the leg ``monitor._exit_vertical`` tests against the
same floor). Without one, the book does not act on the profit-take that tick (it re-evaluates next tick); so the real
book no longer orphans a profit-take, and the null books never book one the real book could not sell. The mark,
expiry and the time-stop rule (and its #444 orphan) are unchanged; the one tick where an unsellable quote triggers the
profit-take, the book acts on nothing (as on a #451 deferral), so that quote's mark is never booked as a time-stop
either.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import verticals
from convexity_gate import occ_root
from options_tradability import parse_osi

log = logging.getLogger(__name__)


class BoundedMarker:
    """One mark pass's marker for ``book`` (a label for the log). Build one per pass; it memoizes underlying prices."""

    def __init__(self, quote_provider, underlying_price_of: Callable[[str], Any] | None = None, *,
                 book: str) -> None:
        self._qp = quote_provider
        self._price_of = underlying_price_of
        self._book = book
        self._spots: dict[str, float | None] = {}
        self._spot_down = False
        self.rejected = 0

    def mark(self, pos) -> float | None:
        """The position's per-share mark, or None (no quote, or a quote above its no-arbitrage bound).

        Quote-provider exceptions propagate unchanged (each monitor already handles them per position)."""
        if verticals.is_vertical(pos):
            mid = verticals.position_mid(pos, self._qp)
            if mid is None:
                return None
            bound = abs(float(pos["short_strike"]) - float(pos["strike"]))
            return self._checked(pos, mid, bound, "spread width")
        contract = pos["contract_symbol"]
        mid = self._qp.option_mid(contract)
        if mid is None:
            return None
        info = parse_osi(contract)
        if info is None:
            return mid
        if info["kind"] == "P":
            return self._checked(pos, mid, float(info["strike"]), "put strike")
        if occ_root(contract) != str(pos["symbol"]).upper():
            return mid    # adjusted class: the ticker's price is not its deliverable's value
        spot = self._spot(str(pos["symbol"]))
        if spot is None:
            return mid    # no underlying price: no bound invented (the pre-#533 behaviour for this call)
        return self._checked(pos, mid, spot, "underlying price")

    def held_spot(self, symbol: str) -> float | None:
        """The underlying price this pass already fetched for ``symbol`` (a call's bound), else None. Never fetches:
        it is what ``mark_history`` records beside a mark at no extra call (#593)."""
        return self._spots.get(str(symbol))

    def _checked(self, pos, mid: float, bound: float, what: str) -> float | None:
        if float(mid) <= bound:
            return mid
        self.rejected += 1
        bid = ask = None
        if not verticals.is_vertical(pos):
            try:
                bid = self._qp.option_bid(pos["contract_symbol"])
            except Exception:  # noqa: BLE001 — only feeds the log line
                bid = None
            ask = (2.0 * float(mid) - float(bid)) if bid is not None else None
        log.warning("%s mark REJECTED #%s %s: mid %.2f (bid %s, ask %s) is above its no-arbitrage bound %.2f (%s) — "
                    "left unmarked this tick, stored mark kept, no exit evaluated", self._book, pos["id"],
                    pos["contract_symbol"], float(mid), _fmt(bid), _fmt(ask), bound, what)
        return None

    def _spot(self, symbol: str) -> float | None:
        if symbol in self._spots:
            return self._spots[symbol]
        if self._price_of is None or self._spot_down:
            return None
        try:
            p = self._price_of(symbol)
        except Exception as e:  # noqa: BLE001 — the bound is a guard on marks, never a reason to stop marking
            self._spot_down = True
            log.warning("%s mark bound: underlying price lookup failed for %s (%s) — calls in the rest of this pass "
                        "are marked without the underlying-price bound", self._book, symbol, e)
            return None
        spot = float(p) if isinstance(p, int | float) and p > 0 else None
        self._spots[symbol] = spot
        return spot


DEFAULT_MIN_CLOSE_BID = 0.05   # convexity_exits.min_close_bid's default, the same in every book (monitor.py's too)


def min_close_bid_of(config: dict) -> float:
    """The book's sell floor: ``convexity_exits.min_close_bid`` (default 0.05) — one read for every book."""
    return float(config.get("convexity_exits", {}).get("min_close_bid", DEFAULT_MIN_CLOSE_BID))


def bid_clears_floor(bid, min_close_bid: float) -> bool:
    """The one sellability test (#537; #558 reuses it; #563 routes both real exit paths through it): a bid present
    and at/above ``min_close_bid``. A NaN bid never clears (every comparison with NaN is False). A non-numeric bid
    raises (``float``); each caller decides what an error means."""
    return bid is not None and float(bid) >= min_close_bid


def sellable_bid(pos, quote_provider, *, book: str, mid: float, min_close_bid: float) -> bool:
    """#537: True when the quote that triggered ``pos``'s profit-take has a sellable bid (≥ ``min_close_bid``), else
    False (logged).

    The bid read is the single leg's, or a vertical's long leg's. A missing bid, a bid under the floor, a failing bid
    read or a non-numeric bid (#563) is not sellable, so the profit-take waits (fail-closed: the rule only ever
    withholds an exit, never makes one). Never raises."""
    contract = pos["contract_symbol"]
    try:
        bid = quote_provider.option_bid(contract)
    except Exception as e:  # noqa: BLE001 — a bid we cannot read is not a sellable bid
        log.warning("%s bid read failed #%s %s: %s", book, pos["id"], contract, e)
        bid = None
    try:
        clears = bid_clears_floor(bid, min_close_bid)   # its float() is inside a guard (#563)
    except Exception as e:  # noqa: BLE001 — a bid we cannot read as a number is not a sellable bid
        log.warning("%s bid read failed #%s %s: non-numeric bid %r (%s)", book, pos["id"], contract, bid, e)
        bid, clears = None, False
    if clears:
        return True
    leg = "long-leg " if verticals.is_vertical(pos) else ""
    log.warning("%s profit-take NOT acted on #%s %s: mark %.2f triggered it but the %sbid %s is below min_close_bid "
                "%g (unsellable quote, #537) — left open, re-evaluated next tick", book, pos["id"], contract,
                float(mid), leg, _fmt(bid), min_close_bid)
    return False


def _fmt(x: float | None) -> str:
    return "none" if x is None else f"{float(x):.2f}"
