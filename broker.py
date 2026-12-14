"""Execution seam — brokers (T1.5 paper + the T4 real-money path).

Brokers behind one ``Broker`` protocol:
  - ``PaperBroker`` — simulated fill at the supplied mid, no I/O (offline demo + tests).
  - ``_AlpacaBrokerBase`` — the shared real-Alpaca submit/reconcile logic (own ``TradingClient``;
    the read-only ``AlpacaClient`` stays submit-free, a Phase-0 guardrail). **Sending is gated by
    DRY_RUN (guardrail §1):** ``dry_run`` true (default) logs the intended order + returns a
    *simulated* fill (nothing transmitted); only ``dry_run=false`` calls ``submit_order``.
  - ``AlpacaPaperBroker`` — the base fixed to the **paper** endpoint (``paper=True``).
  - ``AlpacaLiveBroker`` — the base fixed to the **real-money** endpoint (``paper=False``),
    constructed ONLY under the triple-gate (``config_loader.live_allowed``); adds a fail-closed
    per-order notional ceiling. This is the last T4 build — see ``PREREG_REAL_MONEY_BROKER.md``.

A real far-OTM limit may rest unfilled, so the base also exposes ``order_status``/``cancel_order``
for the monitor's reconciliation pass.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger("broker")

# Shared live account (issue #279): at real money this project shares ONE Alpaca account with the
# operator's stocks, Finance and alpha_options. Alpaca nets positions per OCC contract across the whole
# account, so two projects holding the same contract cannot tell whose leg is whose.
#
# Every order this project transmits carries this prefix, so its orders are identifiable in the shared
# account (alpha_options uses ``ao-``).
CLIENT_ORDER_ID_PREFIX = "do-"
# Option roots RESERVED for alpha_options (operator decision 2026-09-30, issue #279). Blocked on BOTH
# sides: a buy would net into alpha_options' legs, and a sell could close one of them. SPXW is the SPX
# weekly root. Hard-coded on purpose — a reservation must not be deletable by a config edit.
RESERVED_OPTION_ROOTS = frozenset({"SPY", "XSP", "SPX", "SPXW"})


def _option_root(contract_symbol: str) -> str:
    """The OCC root (everything before the fixed 15-char date/right/strike tail); local so the broker
    module keeps no dependency on the gate."""
    return str(contract_symbol)[:-15].upper()


def shared_account_reject(contract_symbol: str, *, is_buy: bool) -> str | None:
    """The order-layer guard for the shared account (issue #279). Returns a rejection note, or ``None``.

    - A RESERVED root (alpha_options' SPY/XSP/SPX) is rejected on either side.
    - A buy-to-open of a RESTRICTED-list underlying is rejected (``restricted.json`` — the insider rule is
      enforced upstream at the union too; this is the last layer before transmission). An unreadable list
      rejects the buy (fail-closed: a broken list is never an empty one). Closes are not blocked by the
      restricted list, so a defect can never trap an open position.
    """
    root = _option_root(contract_symbol)
    if root in RESERVED_OPTION_ROOTS:
        return (f"rejected {contract_symbol}: option root {root} is reserved for alpha_options in the shared "
                f"account (issue #279, fail-closed)")
    if is_buy:
        import restricted as restricted_list
        try:
            restricted = restricted_list.load_restricted()
        except restricted_list.RestrictedListError as e:
            return f"rejected {contract_symbol}: restricted list unreadable — {e}"
        if restricted_list.is_restricted(root, restricted):
            return f"rejected {contract_symbol}: underlying {root} is on the restricted list (fail-closed)"
    return None


def make_client_order_id(action: str, contract_symbol: str, trade_date: str, *, attempt: int = 0) -> str:
    """Deterministic, idempotent order id keyed on the STABLE trade identity (T2.5).

    ``action`` is "open" | "close"; ``trade_date`` is the ET date string. Keyed on
    ``do-{action}-{contract}-{date}`` — NOT the run_id — so a timer re-fire after a crash submits
    the *same* id, Alpaca rejects the duplicate (idempotent), and reconciliation can recompute
    the expected id to detect a DB-less orphan. Per-(contract, date) is safe given the per-name
    dedup + caps. Sanitized to Alpaca's id charset. The ``do-`` project prefix (issue #279) makes every
    order identifiable in the shared live account.

    ``attempt`` (#554 round 3): a close passes the row's close-attempt number (``state.close_attempts``), so each
    close attempt has its own id (``-a{n}`` for n ≥ 1) and an id names exactly one order. The same attempt re-fired
    by a timer still reuses its id (idempotent), but a retry after a resolved attempt can never be refused — and then
    looked up — as a duplicate of the previous, already-settled close.
    """
    raw = f"{CLIENT_ORDER_ID_PREFIX}{action}-{contract_symbol}-{trade_date}" + (f"-a{int(attempt)}" if attempt else "")
    return re.sub(r"[^A-Za-z0-9._-]", "", raw)[:128]


@dataclass(frozen=True)
class Fill:
    filled: bool
    price: float            # per share
    qty: int
    note: str
    order_id: str | None = None
    pending: bool = False   # real order accepted but not yet confirmed filled
    # #554 review: a submit whose outcome the venue could not confirm (it timed out or lost its connection and the
    # order could not be found, or the lookup failed too). Returned as a PENDING fill keyed by its client_order_id
    # (``order_id``), so it is journalled, counted at risk, never placed again while unknown, and resolved by that id
    # on a later tick (``order_status``/``cancel_order`` accept a client_order_id).
    unknown: bool = False
    # #554 review: the venue id of an order found by client_order_id after a lost or refused submit — set whether the
    # order was adopted (``filled``/``pending``) or refused because it had ended. ``guard_found_order`` checks it
    # against the journal before the caller books anything.
    found_order_id: str | None = None
    ended_with_fills: bool = False   # a found order that ended (cancelled/expired/…) after filling some contracts


def _api_status(e: Exception) -> int | None:
    from alpaca.common.exceptions import APIError

    if not isinstance(e, APIError):
        return None
    try:
        return int(e.status_code) if e.status_code is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


_DUPLICATE_COID_MESSAGE = "client_order_id must be unique"   # Alpaca's wording (not yet observed on our account)


def _duplicate_client_order_id(e: Exception) -> bool:
    """The venue refused the order because its client_order_id already exists (an earlier send of this order —
    alpaca-py's own 504 resend, or a re-fired timer after a crash — may have landed). Only an ``APIError`` with a 4xx
    status whose parsed JSON ``message`` is the venue's unique-id wording; never a substring of anything else."""
    status = _api_status(e)
    if status is None or not 400 <= status < 500:
        return False
    try:
        message = e.message   # APIError parses the JSON body
    except Exception:  # noqa: BLE001 — an unparseable body is not the duplicate refusal
        return False
    return isinstance(message, str) and message.strip().lower() == _DUPLICATE_COID_MESSAGE


def _definite_refusal(e: Exception) -> bool:
    """Only a venue 4xx answer (other than the duplicate-id refusal) proves the order was NOT placed. Everything else
    — a timeout, a dropped connection, a persisting 5xx/504, a broken body on a 200 — may have placed it."""
    status = _api_status(e)
    return status is not None and 400 <= status < 500 and not _duplicate_client_order_id(e)


def _not_found(e: Exception) -> bool:
    return _api_status(e) == 404   # anything else (a 5xx, a timeout) is NOT an answer


# Venue order states (Alpaca). LIVE: still working or settling. ENDED: finished without (more) fills. Any other state
# is not recognised, so a found order in it is treated as an unknown outcome.
_LIVE = frozenset({"new", "accepted", "pending_new", "partially_filled", "accepted_for_bidding", "pending_cancel",
                   "pending_replace", "held", "calculated", "stopped"})
_ENDED = frozenset({"canceled", "cancelled", "expired", "rejected", "done_for_day", "replaced", "suspended"})


def _side(v) -> str:  # noqa: ANN001
    return str(getattr(v, "value", v) or "").lower()


def guard_found_order(conn, fill: Fill, *, what: str) -> Fill:  # noqa: ANN001 — sqlite3.Connection
    """#554 review: before booking a Fill built from a lookup by client_order_id, check it against the journal.

    - an ADOPTED order (filled/pending) whose venue id the journal already references is refused: the duplicate
      refusal that found it was a same-day re-fire of an order this journal already settled (state.revert_closing_
      to_open relies on that refusal); adopting it would book it again;
    - a found order that ENDED after filling some contracts is paged priority 1 when the journal does not hold it
      (contracts at the venue the book doesn't know). Never raises on the page."""
    if not fill.found_order_id:
        return fill
    import state

    known = state.order_id_referenced(conn, fill.found_order_id)
    if fill.filled and known:
        note = (f"refused {what}: the venue order {fill.found_order_id} found by client_order_id is already in this "
                f"journal (a re-fire of a settled order) — {fill.note}")
        log.error(note)
        return Fill(False, 0.0, 0, note)
    if fill.ended_with_fills and not known:
        _page("ORDER ENDED WITH FILLS NOT IN THE JOURNAL",
              f"{what}: venue order {fill.found_order_id} ended after filling contracts this journal does not hold. "
              f"Reconcile by hand. {fill.note}")
    return fill


def _page(title: str, message: str) -> None:
    try:
        import notify

        notify.send(title, message, priority=1)
    except Exception:  # noqa: BLE001 — paging never breaks the cycle
        log.warning("page %r failed to send", title)


class Broker(Protocol):
    def account_equity(self) -> float: ...

    def submit_paper(
        self, *, contract_symbol: str, qty: int, side: str, limit_price: float,
        client_order_id: str | None = None,
    ) -> Fill: ...


class PaperBroker:
    """Simulated paper broker — fills at the supplied limit (mid). No I/O."""

    def __init__(self, account_equity: float) -> None:
        self._equity = float(account_equity)

    def account_equity(self) -> float:
        return self._equity

    def submit_paper(
        self, *, contract_symbol: str, qty: int, side: str, limit_price: float,
        client_order_id: str | None = None,
    ) -> Fill:
        if qty < 1 or limit_price <= 0:
            return Fill(False, 0.0, 0, f"rejected: qty={qty} px={limit_price}")
        return Fill(
            True, float(limit_price), int(qty),
            f"paper-sim {side} {qty}x {contract_symbol} @ {limit_price:.2f}",
        )

    def submit_spread(
        self, *, long_symbol: str, short_symbol: str, qty: int, action: str, limit_price: float,
        client_order_id: str | None = None,
    ) -> Fill:
        """Simulated vertical (PREREG §5 amendment 2026-11-03b): fills at the supplied NET price."""
        if qty < 1 or limit_price <= 0:
            return Fill(False, 0.0, 0, f"rejected: qty={qty} px={limit_price}")
        return Fill(True, float(limit_price), int(qty),
                    f"paper-sim {action} vertical {qty}x +{long_symbol}/-{short_symbol} @ {limit_price:.2f}")


class _AlpacaBrokerBase:
    """Shared Alpaca order broker (own ``TradingClient``; the read-only ``AlpacaClient`` stays
    submit-free, a Phase-0 guardrail). **DRY_RUN gates transmission (guardrail §1):** ``dry_run``
    true (the default) logs the exact intended order + returns a SIMULATED fill — nothing is sent;
    only ``dry_run=false`` calls ``submit_order``. The ``_paper`` class attribute fixes the endpoint
    per subclass, so a paper broker can NEVER transmit real money (the real-money type is a distinct,
    auditable class). ``submit_paper`` is the ``Broker`` protocol method name — legacy, kept stable
    to avoid churning the protocol + monitor + paper_loop callers; the venue is in the class + logs.

    A real far-OTM limit may rest unfilled, so ``order_status``/``cancel_order`` back the monitor's
    reconciliation pass.
    """

    _paper: bool = True         # subclass fixes the endpoint (paper vs real-money)
    _venue: str = "paper"       # log tag ("paper" | "LIVE — REAL MONEY")

    def __init__(self, api_key: str, secret_key: str, *, dry_run: bool = True, equity: float | None = None,
                 timeout: tuple[float, float] | None = None) -> None:
        from alpaca.trading.client import TradingClient

        from data.alpaca_client import with_request_timeout

        # #554: every request bounded. A submit that times out lands in submit_*'s except → an unfilled Fill. It is
        # never resent (it may have reached the venue); the existing venue/journal checks own what happens next.
        self._trading = with_request_timeout(TradingClient(api_key, secret_key, paper=self._paper), timeout)
        self._dry_run = bool(dry_run)
        self._equity_override = equity

    def account_equity(self) -> float:
        if self._equity_override is not None:
            return float(self._equity_override)
        return float(self._trading.get_account().equity)

    def _reject_precheck(self, *, contract_symbol: str, qty: int, limit: float,
                         is_buy: bool = True) -> Fill | None:
        """Subclass hook for a pre-transmit rejection (a real-money safeguard). Returns a rejecting
        ``Fill`` to block the order (nothing transmitted, even under DRY_RUN), or ``None`` to proceed."""
        return None

    def venue_quantity(self, contract_symbol: str) -> int | None:
        """The account's signed quantity in ONE contract (issue #279 / finance#947 §3) — never a listing of
        the account's positions. 0 when the venue holds none; ``None`` when the read fails (the caller
        fails closed)."""
        try:
            pos = self._trading.get_open_position(contract_symbol)
        except Exception as e:  # noqa: BLE001 — classify: "no position" is a value, anything else unknown
            if getattr(e, "status_code", None) == 404 or "position does not exist" in str(e).lower():
                return 0
            log.warning("venue_quantity(%s) failed: %s", contract_symbol, e)
            return None
        try:
            return int(round(float(getattr(pos, "qty", None))))
        except (TypeError, ValueError):
            return None

    def submit_paper(
        self, *, contract_symbol: str, qty: int, side: str, limit_price: float,
        client_order_id: str | None = None,
    ) -> Fill:
        if qty < 1 or limit_price <= 0:
            return Fill(False, 0.0, 0, f"rejected: qty={qty} px={limit_price}")
        limit = round(float(limit_price), 2)
        if str(side).lower() not in ("buy", "sell"):
            # fail-closed (#490 review): an unexpected side must never be read as a close, which skips the §3b ceiling
            return Fill(False, 0.0, 0, f"rejected: unknown side {side!r} (expected 'buy' or 'sell')")
        is_buy = str(side).lower() == "buy"
        intent_label = "buy_to_open" if is_buy else "sell_to_close"

        # Shared-account guard (issue #279) — BEFORE the DRY_RUN branch, so a reserved or restricted
        # contract is rejected in every mode, paper included (a defect surfaces before real money).
        shared = shared_account_reject(contract_symbol, is_buy=is_buy)
        if shared is not None:
            log.error(shared)
            return Fill(False, 0.0, 0, shared)

        # Real-money safeguard (§3) — checked BEFORE the DRY_RUN branch so a ceiling breach / missing
        # config rejects in every mode (surfaces a sizing bug even in simulation).
        rejected = self._reject_precheck(contract_symbol=contract_symbol, qty=int(qty), limit=limit,
                                         is_buy=is_buy)
        if rejected is not None:
            log.error(rejected.note)
            return rejected

        if self._dry_run:
            note = f"DRY_RUN (not sent): {intent_label} {qty}x {contract_symbol} LIMIT {limit:.2f} [{self._venue}]"
            log.info(note)
            return Fill(True, limit, int(qty), note)  # simulated fill, nothing transmitted

        # Real submission (BUY_TO_OPEN entries, SELL_TO_CLOSE exits) to the _paper/_live endpoint.
        try:   # building the request sends nothing: a failure here is a plain failure
            from alpaca.trading.enums import OrderSide, OrderType, PositionIntent, TimeInForce
            from alpaca.trading.requests import LimitOrderRequest

            req = LimitOrderRequest(
                symbol=contract_symbol,
                qty=int(qty),
                side=OrderSide.BUY if is_buy else OrderSide.SELL,
                type=OrderType.LIMIT,
                time_in_force=TimeInForce.DAY,
                limit_price=limit,
                position_intent=PositionIntent.BUY_TO_OPEN if is_buy else PositionIntent.SELL_TO_CLOSE,
                client_order_id=client_order_id,
            )
        except Exception as e:  # noqa: BLE001 — fail-closed: never crash the cycle
            note = f"alpaca {intent_label} FAILED for {contract_symbol}: {e}"
            log.error(note)
            return Fill(False, 0.0, 0, note)
        try:
            order = self._trading.submit_order(req)
        except Exception as e:  # noqa: BLE001 — fail-closed: never crash the cycle
            if not _definite_refusal(e):   # #554 review: it may have been placed — look it up, never resend
                return self._resolve_submit(e, client_order_id=client_order_id, label=intent_label,
                                            what=contract_symbol, qty=int(qty), limit=limit,
                                            expect={(contract_symbol, "buy" if is_buy else "sell")})
            note = f"alpaca {intent_label} FAILED for {contract_symbol}: {e}"
            log.error(note)
            return Fill(False, 0.0, 0, note)

        oid = str(getattr(order, "id", "") or "")
        filled_price = getattr(order, "filled_avg_price", None)
        if filled_price:  # immediate fill
            return Fill(True, float(filled_price), int(qty),
                        f"alpaca {self._venue} FILLED {intent_label} {qty}x {contract_symbol} @ {float(filled_price):.2f}",
                        order_id=oid)
        # Accepted but resting → pending, reconciled by the monitor.
        return Fill(True, limit, int(qty),
                    f"alpaca {self._venue} SUBMITTED {intent_label} {qty}x {contract_symbol} LIMIT {limit:.2f} (resting)",
                    order_id=oid, pending=True)

    def submit_spread(
        self, *, long_symbol: str, short_symbol: str, qty: int, action: str, limit_price: float,
        client_order_id: str | None = None,
    ) -> Fill:
        """One ATOMIC multi-leg limit order for a debit call vertical (PREREG §5 amendment 2026-11-03b); never legged.

        ``action="open"``: buy-to-open ``long_symbol`` + sell-to-open ``short_symbol``, ``limit_price`` = the NET
        debit. ``action="close"``: sell-to-close the long + buy-to-close the short, ``limit_price`` = the NET credit.
        The price is sent POSITIVE either way. Alpaca's documented mleg examples are positive debits; whether a
        positive close price is read as "receive ≥ X" (intended) or "pay ≤ X" (then simply marketable on a long
        spread worth ≥ 0) could not be confirmed from the docs, and neither reading costs more than the natural
        price. Verify with the paper smoke round-trip before enabling (records/2026-11-03 vertical plan).

        Guards, every mode: the shared-account rejection on BOTH legs (an open is an opening trade on each leg), the
        subclass real-money precheck on the NET notional. DRY_RUN simulates. A venue that refuses multi-leg orders
        (options approval level) returns an unfilled Fill (fail-closed)."""
        if qty < 1 or limit_price <= 0:
            return Fill(False, 0.0, 0, f"rejected: qty={qty} px={limit_price}")
        limit = round(float(limit_price), 2)
        if str(action).lower() not in ("open", "close"):
            return Fill(False, 0.0, 0, f"rejected: unknown spread action {action!r} (expected 'open' or 'close')")
        opening = str(action).lower() == "open"
        label = f"{'open' if opening else 'close'}_vertical"
        for leg in (long_symbol, short_symbol):
            shared = shared_account_reject(leg, is_buy=opening)
            if shared is not None:
                log.error(shared)
                return Fill(False, 0.0, 0, shared)
        rejected = self._reject_precheck(contract_symbol=long_symbol, qty=int(qty), limit=limit, is_buy=opening)
        if rejected is not None:
            log.error(rejected.note)
            return rejected
        if self._dry_run:
            note = (f"DRY_RUN (not sent): {label} {qty}x +{long_symbol}/-{short_symbol} LIMIT {limit:.2f} "
                    f"[{self._venue}]")
            log.info(note)
            return Fill(True, limit, int(qty), note)
        try:   # building the request sends nothing: a failure here is a plain failure
            from alpaca.trading.enums import (
                OrderClass,
                OrderSide,
                OrderType,
                PositionIntent,
                TimeInForce,
            )
            from alpaca.trading.requests import LimitOrderRequest, OptionLegRequest

            if opening:
                legs = [OptionLegRequest(symbol=long_symbol, ratio_qty=1, side=OrderSide.BUY,
                                         position_intent=PositionIntent.BUY_TO_OPEN),
                        OptionLegRequest(symbol=short_symbol, ratio_qty=1, side=OrderSide.SELL,
                                         position_intent=PositionIntent.SELL_TO_OPEN)]
            else:
                legs = [OptionLegRequest(symbol=long_symbol, ratio_qty=1, side=OrderSide.SELL,
                                         position_intent=PositionIntent.SELL_TO_CLOSE),
                        OptionLegRequest(symbol=short_symbol, ratio_qty=1, side=OrderSide.BUY,
                                         position_intent=PositionIntent.BUY_TO_CLOSE)]
            req = LimitOrderRequest(qty=int(qty), order_class=OrderClass.MLEG, type=OrderType.LIMIT,
                                    time_in_force=TimeInForce.DAY, limit_price=limit, legs=legs,
                                    client_order_id=client_order_id)
        except Exception as e:  # noqa: BLE001 — fail-closed: never crash the cycle
            note = f"alpaca {label} FAILED for +{long_symbol}/-{short_symbol}: {e}"
            log.error(note)
            return Fill(False, 0.0, 0, note)
        try:
            order = self._trading.submit_order(req)
        except Exception as e:  # noqa: BLE001 — fail-closed: never crash the cycle
            if not _definite_refusal(e):   # #554 review: it may have been placed — look it up, never resend
                return self._resolve_submit(
                    e, client_order_id=client_order_id, label=label, what=f"+{long_symbol}/-{short_symbol}",
                    qty=int(qty), limit=limit, mleg=True,
                    expect={(long_symbol, "sell" if not opening else "buy"),
                            (short_symbol, "buy" if not opening else "sell")})
            note = f"alpaca {label} FAILED for +{long_symbol}/-{short_symbol}: {e}"
            log.error(note)
            return Fill(False, 0.0, 0, note)
        oid = str(getattr(order, "id", "") or "")
        filled_price = getattr(order, "filled_avg_price", None)
        if filled_price:
            return Fill(True, abs(float(filled_price)), int(qty),
                        f"alpaca {self._venue} FILLED {label} {qty}x +{long_symbol}/-{short_symbol} "
                        f"@ {abs(float(filled_price)):.2f}", order_id=oid)
        return Fill(True, limit, int(qty),
                    f"alpaca {self._venue} SUBMITTED {label} {qty}x +{long_symbol}/-{short_symbol} LIMIT "
                    f"{limit:.2f} (resting)", order_id=oid, pending=True)

    def _resolve_submit(self, cause: Exception, *, client_order_id: str | None, label: str, what: str, qty: int,
                        limit: float, expect: set[tuple[str, str]], mleg: bool = False) -> Fill:
        """#554 review: a submit that may have been placed (any error but a definite venue 4xx refusal, or the venue's
        duplicate-client_order_id refusal). The submit itself is never resent; the venue is asked by client_order_id:

        - found ENDED (cancelled, expired, rejected, …) → never adopted: the refusal as it came (``FAILED``), with
          ``ended_with_fills`` when it had filled contracts (paged by the guard if the journal lacks them);
        - found, but its symbol/side (a vertical: its legs) or quantity differ from the request → never adopted:
          ``FAILED`` and paged priority 1 (that send was refused or never arrived; journalling it under the id would
          let a later lookup adopt the other order);
        - found ``filled`` → a filled Fill; found live (resting, partly filled) → a pending Fill with the venue id.
          Both carry ``found_order_id`` — the caller runs ``guard_found_order`` (refuses an id the journal holds).
          A vertical found without its legs (a by-client-id read doesn't nest them) is re-read nested by venue id;
          legs still unreadable → OUTCOME UNKNOWN under the venue id (not a mismatch);
        - not found (404), or the lookup fails, or the found order is in an unrecognised state → OUTCOME UNKNOWN: a
          pending Fill keyed by the client_order_id. Not paged here — the caller dates it at the send and pages it
          once per position per ET day. A 404 the instant a read times out is no proof: a slow venue may still
          place it. A later tick's lookup decides (found → re-keyed to the venue id and reconciled; still absent
          ≥ ``carry.NOT_FOUND_GRACE`` after the send, on this venue → ended, nothing filled).
        A duplicate refusal whose order then can't be found is reported as the refusal it was (``FAILED``).
        """
        if not client_order_id:
            note = f"alpaca {label} OUTCOME UNKNOWN for {what}: {cause} (no client_order_id to look it up)"
            log.error(note)
            self._page_unknown(note)
            return Fill(False, 0.0, 0, note, unknown=True)
        duplicate = _duplicate_client_order_id(cause)
        try:
            o = self._trading.get_order_by_client_id(client_order_id)
        except Exception as e:  # noqa: BLE001 — every lookup failure, a 404 included, leaves the outcome unknown
            if duplicate and _not_found(e):
                note = f"alpaca {label} FAILED for {what}: {cause} (and no order {client_order_id} found)"
                log.error(note)
                return Fill(False, 0.0, 0, note)
            why = ("the venue does not show it yet (404)" if _not_found(e)
                   else f"the lookup of client_order_id {client_order_id} failed too ({e})")
            return self._unknown(label, what, qty, limit, client_order_id, f"{cause}; {why}")
        oid = str(getattr(o, "id", "") or "")
        if mleg and oid and not getattr(o, "legs", None):
            # a by-client-id read does not nest the legs (alpaca-py: `legs` is null unless queried nested): re-read by
            # the venue id, nested; without legs it can't be compared, which is not a mismatch — unknown, under its id
            try:
                from alpaca.trading.requests import GetOrderByIdRequest

                o = self._trading.get_order_by_id(oid, filter=GetOrderByIdRequest(nested=True))
            except Exception as e:  # noqa: BLE001 — unread legs leave it unknown
                log.warning("nested re-read of %s failed: %s", oid, e)
            if not getattr(o, "legs", None):
                return self._unknown(label, what, qty, limit, oid,
                                     f"{cause}; venue order {oid} found by client_order_id {client_order_id}, but its "
                                     "legs can't be read to compare", found_order_id=oid)
        status = getattr(o, "status", "")
        st = str(getattr(status, "value", status)).lower()
        found = f"found by client_order_id {client_order_id} after: {cause}"
        try:
            filled_q = float(getattr(o, "filled_qty", None) or 0)
        except (TypeError, ValueError):
            filled_q = -1.0
        if st in _ENDED:   # never adopted: a same-day re-fire of a settled order is refused exactly like this
            note = f"alpaca {label} FAILED for {what}: {cause} (the venue's order {oid} is {st}; {found})"
            log.error(note)
            return Fill(False, 0.0, 0, note, found_order_id=oid or None, ended_with_fills=filled_q != 0)
        mismatch = self._mismatch(o, expect=expect, qty=qty, mleg=mleg) if oid else "no venue id"
        if mismatch:
            # The order under this client_order_id is not the one just sent, so that send was refused or never
            # arrived. Never adopted, and never journalled under the id either (a later lookup would adopt it).
            note = (f"alpaca {label} FAILED for {what}: {cause}; the venue order {oid or '?'} under client_order_id "
                    f"{client_order_id} does not match the request ({mismatch}) — not adopted")
            log.error(note)
            _page("ORDER MISMATCH UNDER CLIENT_ORDER_ID", note)
            return Fill(False, 0.0, 0, note)
        filled_price = getattr(o, "filled_avg_price", None)
        if st == "filled" and filled_price:
            q = int(filled_q) if filled_q > 0 else qty
            note = f"alpaca {self._venue} FILLED {label} {q}x {what} @ {abs(float(filled_price)):.2f} ({found})"
            log.warning(note)
            return Fill(True, abs(float(filled_price)), q, note, order_id=oid, found_order_id=oid)
        if st in _LIVE:
            note = f"alpaca {self._venue} SUBMITTED {label} {qty}x {what} LIMIT {limit:.2f} (resting; {found})"
            log.warning(note)
            return Fill(True, limit, qty, note, order_id=oid, pending=True, found_order_id=oid)
        return self._unknown(label, what, qty, limit, client_order_id,
                             f"{cause}; the venue order {oid} found by that id is in an unrecognised state {st!r}")

    def _unknown(self, label: str, what: str, qty: int, limit: float, ref: str, why: str,
                 found_order_id: str | None = None) -> Fill:
        """OUTCOME UNKNOWN: a pending Fill keyed by ``ref`` (the client_order_id, or the venue id when the order was
        found but can't be compared). Not paged here: the caller pages it once per position per ET day."""
        note = (f"alpaca {label} OUTCOME UNKNOWN for {what} {qty}x LIMIT {limit:.2f}: {why}. Journalled pending "
                f"under {ref}; resolved by it on a later tick, never placed again while unknown")
        log.error(note)
        return Fill(True, limit, qty, note, order_id=ref, pending=True, unknown=True, found_order_id=found_order_id)

    @staticmethod
    def _mismatch(o, *, expect: set[tuple[str, str]], qty: int, mleg: bool) -> str | None:  # noqa: ANN001
        try:
            if float(getattr(o, "qty", None) or 0) != float(qty):
                return f"qty {getattr(o, 'qty', None)} vs {qty}"
        except (TypeError, ValueError):
            return f"qty {getattr(o, 'qty', None)!r} unreadable"
        if mleg:
            got = {(str(getattr(leg, "symbol", "")), _side(getattr(leg, "side", None)))
                   for leg in (getattr(o, "legs", None) or [])}
        else:
            got = {(str(getattr(o, "symbol", "")), _side(getattr(o, "side", None)))}
        return None if got == expect else f"{sorted(got)} vs {sorted(expect)}"

    @staticmethod
    def _page_unknown(note: str) -> None:
        _page("ORDER OUTCOME UNKNOWN", note)

    # ── reconciliation surface (used by monitor.reconcile_pending) ─────────────
    # An order reference is the venue's order id, or — for a submit whose outcome was unknown (#554 review) — this
    # project's client_order_id (``CLIENT_ORDER_ID_PREFIX``…), looked up by that id.
    def _get_order(self, ref: str):  # noqa: ANN202
        if str(ref).startswith(CLIENT_ORDER_ID_PREFIX):
            return self._trading.get_order_by_client_id(ref)
        return self._trading.get_order_by_id(ref)

    def order_status(self, order_id: str) -> dict | None:
        try:
            o = self._get_order(order_id)
        except Exception as e:  # noqa: BLE001
            if str(order_id).startswith(CLIENT_ORDER_ID_PREFIX) and _not_found(e):
                # a submit of unknown outcome that never reached the venue: it ended unfilled
                log.warning("order_status(%s): no such order at the venue — it was never placed", order_id)
                return {"state": "not_found", "filled_qty": 0}
            log.warning("order_status(%s) failed: %s", order_id, e)
            return None
        # alpaca-py returns an ``OrderStatus`` enum whose ``str()`` is "OrderStatus.FILLED",
        # NOT "filled". The monitor's reconcilers compare against the lowercase VALUE
        # ("filled" / "canceled" / …), so emit the enum value (a plain string passes through).
        # Without this, reconcile_pending / _reconcile_closing never match a real order.
        status = getattr(o, "status", "")
        return {
            "order_id": str(getattr(o, "id", "") or "") or None,   # the venue id (a client_order_id ref resolves to it)
            "state": getattr(status, "value", str(status)),
            "filled_avg_price": getattr(o, "filled_avg_price", None),
            "filled_qty": getattr(o, "filled_qty", None),
        }

    def cancel_order(self, order_id: str) -> None:
        try:
            ref = str(order_id)
            if ref.startswith(CLIENT_ORDER_ID_PREFIX):
                ref = str(self._trading.get_order_by_client_id(ref).id)
            self._trading.cancel_order_by_id(ref)
        except Exception as e:  # noqa: BLE001
            log.warning("cancel_order(%s) failed: %s", order_id, e)


class AlpacaPaperBroker(_AlpacaBrokerBase):
    """Real Alpaca **paper**-order broker. DRY_RUN gates transmission. Public surface byte-unchanged
    from T1.5 (paper endpoint; ``_venue='paper'`` renders the historical log strings verbatim)."""

    _paper = True
    _venue = "paper"


class AlpacaLiveBroker(_AlpacaBrokerBase):
    """Real Alpaca **REAL-MONEY** broker (``paper=False``). Constructed ONLY under the triple-gate
    (``config_loader.live_allowed``; PREREG_REAL_MONEY_BROKER §2). DRY_RUN still simulates.

    **The SOLE broker-level real-money safeguard (§3): a hard per-order NOTIONAL CEILING on OPENING orders (§3b,
    2026-11-12; a close is never refused for its notional).** Any opening order whose premium
    (``qty × limit × 100``) exceeds ``max_order_notional`` is rejected fail-closed; an ABSENT ceiling (``None``)
    rejects every opening order (fail-closed — the operator must set
    ``safety.live_max_order_notional`` before arming real money). Bounds a sizing/pricing bug
    independently of the upstream book/cluster caps."""

    _paper = False
    _venue = "LIVE — REAL MONEY"

    def __init__(self, api_key: str, secret_key: str, *, dry_run: bool = True,
                 equity: float | None = None, max_order_notional: float | None = None,
                 shared_reserve: float | None = None, timeout: tuple[float, float] | None = None) -> None:
        super().__init__(api_key, secret_key, dry_run=dry_run, equity=equity, timeout=timeout)
        self._max_order_notional = max_order_notional
        # Shared-account buying-power reserve (PREREG_REAL_MONEY_BROKER §3a, 2026-10-03; finance#947 §4):
        # what this project must leave untouched for the other projects (alpha_options' declared max risk).
        self._shared_reserve = shared_reserve

    def _reject_precheck(self, *, contract_symbol: str, qty: int, limit: float,
                         is_buy: bool = True) -> Fill | None:
        if not is_buy:
            # PREREG_REAL_MONEY_BROKER §3b (operator word 2026-11-12, #473): the ceiling bounds OPENING orders only.
            # A 10x profit-take is worth ~10x the per-name cap; a ceiling near that cap would refuse the book's
            # largest winner on every cycle. A close needs no buying power, so the reserve never applies either.
            return None
        notional = float(qty) * float(limit) * 100.0
        if self._max_order_notional is None:
            return Fill(False, 0.0, 0,
                        f"LIVE rejected {contract_symbol}: no safety.live_max_order_notional configured "
                        f"(fail-closed — set the ceiling before arming real money)")
        if notional > float(self._max_order_notional):
            return Fill(False, 0.0, 0,
                        f"LIVE rejected {contract_symbol}: order notional ${notional:,.0f} exceeds the "
                        f"${float(self._max_order_notional):,.0f} per-order ceiling (fail-closed)")
        return self._reserve_precheck(contract_symbol, notional)

    def _reserve_precheck(self, contract_symbol: str, notional: float) -> Fill | None:
        """§3a: a buy may not take the shared account's options buying power below the reserve declared for
        the other projects. Unset reserve or unreadable account → reject (fail-closed)."""
        if self._shared_reserve is None:
            return Fill(False, 0.0, 0,
                        f"LIVE rejected {contract_symbol}: no safety.shared_account_reserve_usd configured "
                        f"(fail-closed — the shared account's reserve for other projects must be set)")
        try:
            acct = self._trading.get_account()
            bp = getattr(acct, "options_buying_power", None)
            available = float(bp if bp is not None else acct.cash)
        except Exception as e:  # noqa: BLE001 — unknown buying power is never "enough"
            return Fill(False, 0.0, 0, f"LIVE rejected {contract_symbol}: account read failed ({e}) — fail-closed")
        if available - notional < float(self._shared_reserve):
            return Fill(False, 0.0, 0,
                        f"LIVE rejected {contract_symbol}: ${notional:,.0f} would leave options buying power "
                        f"${available - notional:,.0f} < the ${float(self._shared_reserve):,.0f} reserve for the "
                        f"other projects in the shared account (fail-closed)")
        return None
