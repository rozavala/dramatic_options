#!/usr/bin/env python3
"""Venue-behaviour probe (#557, drill plan §4 / D10): what the Alpaca PAPER venue actually does. OUT OF BAND.

PR #557's lost-submit lookup rests on venue behaviours no test here could observe (no network). This probe observes
them on DEV's paper account, with orders that cannot fill, and writes what it saw to the record:

  1. a duplicate ``client_order_id`` is refused with a 4xx whose parsed JSON ``message`` is exactly
     "client_order_id must be unique" (``broker._duplicate_client_order_id``), and ``AlpacaPaperBroker.submit_paper``,
     sent the same id again, ADOPTS the resting original (a pending Fill with ``found_order_id``), placing nothing new;
  2. ``get_order_by_client_id`` answers 404 for an id the account does not hold (``broker._not_found``), and
     ``order_status`` reads that as ``not_found``;
  3. a multi-leg order read by client id has ``legs`` null; read by venue id with ``nested=True`` it has both legs
     (symbol, side), and ``broker._mismatch`` finds no mismatch;
  4. (proxy) the submit-to-visible latency of a by-client-id read, against the 5-minute grace;
  5. every status string seen, classified against ``broker._LIVE`` / ``broker._ENDED``.
It also records what the venue does with an id reused AFTER its order was cancelled (#557 fix B's premise).

Steps:
  A  read only, always (also without --send): the 404 for an absent ``do-probe-absent-<uuid>``.
  B  --send: BUY 1 --contract LIMIT 0.01 DAY under ``do-probe-dup-…`` (it rests) → read it back by id → the
     identical request again through the raw client (the refusal, status + body) → the same id through
     ``AlpacaPaperBroker.submit_paper`` (adoption) → cancel, polled to terminal → the same request once more after
     the cancel → cancel.
  C  --send with --vertical-long/--vertical-short: a BUY debit vertical (mleg) LIMIT 0.01 DAY under
     ``do-probe-mleg-…`` → by-client-id read (legs) → nested by-venue-id read (legs) → cancel → nested read again.
  --read-coid ID (read only, any mode): a nested read of one of this project's own orders (``do-…``), e.g. D9's
     filled vertical, to record its raw ``filled_avg_price`` sign.

Safety (each refusal exits 2 and places nothing; every block, refusals included, is appended to --out):
  * PAPER ONLY. Any ``ALPACA_LIVE_*`` key, ``LIVE_TRADING_ENABLED=true`` or ``PAPER=false`` in the environment
    refuses (checked before and after ``load_config`` reads ``.env``), as does config ``safety.paper`` not true. The
    broker is ``AlpacaPaperBroker`` and its trading URL must be paper-api.alpaca.markets (the drill's guards, reused).
  * Plan by default: without ``--send`` the broker is DRY_RUN and nothing is submitted or cancelled; only step A's
    lookup, the quotes and each contract's venue quantity are read. ``--send`` needs ``--out``, the market open and
    no KILL.
  * Names: no underlying in config.json's universe, themes.json or universe_register.json; no root that
    ``broker.shared_account_reject`` refuses (``RESERVED_OPTION_ROOTS`` SPY/XSP/SPX/SPXW, or the restricted list).
  * Orders cannot fill: qty 1, BUY LIMIT 0.01, on contracts expiring more than 7 days out whose bid is ≥ 0.20. A
    vertical's long leg too; its short leg must be two-sided (bid ≥ 0.05), its natural debit (long ask − short bid)
    ≥ 0.10 and its natural BID (long bid − short ask) ≥ 0.10, so even the spread's bid is far above the 0.01 buy.
    The worst case is $1 an order; a hard budget (``--budget``, ≤ $10) is checked before every submit.
  * Before any order, ``broker.venue_quantity`` of every contract must be 0 (a held contract refuses).
  * Every id is ``do-probe-…`` with a random suffix. The account is never listed. The probe cancels only venue ids
    it placed in this run (or resolved from its own client ids), through ``AlpacaPaperBroker.cancel_order``.
  * A ``SENDING <client id>`` line is appended to --out BEFORE every submit, so even a SIGKILL leaves the ids to check.
  * Cleanup is in a ``finally`` (Ctrl-C, SIGTERM and SIGHUP all reach it; once it runs, SIGTERM and SIGHUP are ignored
    but a Ctrl-C ABORTS it, the way out on a stalled venue, and names the unconfirmed ids): everything placed is cancelled and re-read
    until terminal. A client id whose submit failed without a definite 4xx is re-polled for ~30 s (a late-landing
    order is found and cancelled); a 404 that persists is printed ``OPEN?:`` with the client id. Anything not
    confirmed terminal is printed loudly as OPEN with its id (``CANCEL BY HAND IN THE PAPER DASHBOARD``), exit 3.
  * No journal: the probe opens no database.

Exit codes: 0 every behaviour as #557 assumes and everything cleaned up; 2 refused (nothing placed); 3 a behaviour
DIFFERS or was NOT OBSERVED (step C not asked for is not a failure), a duplicate was accepted, the mleg order was refused, or an order is not confirmed
terminal; 130 Ctrl-C, 143 SIGTERM, 129 SIGHUP (each after the cleanup).

Run (drill plan §3.7; DEV's checkout, the scrubbed paper-only env of §3.1, 10:05–10:25 ET):
  dox scripts/probe_venue_behaviours.py --contract <IWM OCC, bid ≥ 0.20> $R                     # step A + the plan
  dox scripts/probe_venue_behaviours.py --contract <IWM OCC> --vertical-long <L> --vertical-short <S> $R --send  # GO
"""

from __future__ import annotations

import argparse
import json
import re
import signal
import sys
import time
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import broker as broker_mod  # noqa: E402
from broker import AlpacaPaperBroker, shared_account_reject  # noqa: E402
from scripts import drill_exit_paths as drill  # noqa: E402 — the drill's guards, reused (no copies)

ET = drill.ET
PROBE_PREFIX = broker_mod.CLIENT_ORDER_ID_PREFIX + "probe-"
PROBE_LIMIT = 0.01            # every probe order: BUY LIMIT 0.01, qty 1
PROBE_QTY = 1
MIN_BID = 0.20                # a single-leg contract's bid floor (0.01 is then far below the ask)
MIN_NET_DEBIT = 0.10          # a vertical's natural debit AND natural bid floor (0.01 far below both)
MIN_SHORT_BID = 0.05          # a vertical's short leg must be two-sided
MIN_DTE = 8                   # a contract expiring within 7 days refuses
LATE_LANDING_S = 30.0         # cleanup re-polls an uncertain client id this long before calling it OPEN?
BUDGET_CEILING = 10.0         # --budget can never exceed this, $
GRACE_S = 300                 # carry.NOT_FOUND_GRACE (5 min): behaviour 4's bar
DUPLICATE_MESSAGE = broker_mod._DUPLICATE_COID_MESSAGE
OCC = re.compile(r"^[A-Z][A-Z0-9]{0,5}\d{6}[CP]\d{8}$")
TICKER = re.compile(r"^[A-Z][A-Z0-9.]{0,9}$")
MAX_BODY = 16384               # raw body cap; a longer body is marked, never cut silently


# Every behaviour the summary reports, one line each, in this order.
BEHAVIOURS = {
    "1": "duplicate client_order_id refused",
    "1b": "the broker adopts the original, no new order",
    "1c": "an ended order's client_order_id stays unique",
    "2": "404 for an absent client_order_id",
    "3": "legs null by client id, present nested by id",
    "4": "visible within the grace; proxy",
    "5": "status vocabulary",
}


class Refused(Exception):
    """A fail-closed refusal before anything was placed."""


class Terminated(BaseException):
    """SIGTERM / SIGHUP (a dropped SSH session): routed to the same cleanup as Ctrl-C."""

    def __init__(self, signum: int) -> None:
        super().__init__(signal.Signals(signum).name)
        self.signum = signum


# ── names ────────────────────────────────────────────────────────────────────────────────────────

def _tickers(node, out: set[str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            _tickers(k, out)     # a register window keys its names (admitted / excluded / near-miss) by ticker
            _tickers(v, out)
    elif isinstance(node, list):
        for v in node:
            _tickers(v, out)
    elif isinstance(node, str) and TICKER.match(node.strip()):
        out.add(node.strip())


def universe_names(config: dict, repo: Path = REPO) -> set[str]:
    """Every ticker-shaped string (dict keys included) in config.json ``universe``, themes.json and universe_register.json. Deliberately
    over-inclusive (fail-closed); an unreadable file raises (the caller refuses)."""
    out: set[str] = set()
    _tickers(config.get("universe", {}), out)
    for name in (config.get("themes_path", "themes.json"), "universe_register.json"):
        p = Path(name)
        p = p if p.is_absolute() else repo / p
        _tickers(json.loads(p.read_text()), out)
    return out


def name_refusal(contracts: list[str], config: dict, repo: Path = REPO) -> str | None:
    for c in contracts:
        if not OCC.match(c):
            return f"REFUSED: {c!r} is not an OCC option symbol (fail-closed)."
    try:
        names = universe_names(config, repo)
    except Exception as e:  # noqa: BLE001 — an unreadable universe is never an empty one
        return f"REFUSED: the universe files cannot be read ({e}) (fail-closed)."
    for c in contracts:
        root = broker_mod._option_root(c)
        if root in names:
            return (f"REFUSED: {c}: {root} is in the universe (config.json / themes.json / universe_register.json); "
                    "the probe runs only on names DEV's loop never trades (fail-closed).")
        why = shared_account_reject(c, is_buy=True)
        if why:
            return f"REFUSED: {why}"
    return None


def vertical_refusal(long_symbol: str, short_symbol: str) -> str | None:
    from options_tradability import parse_osi

    a, b = parse_osi(long_symbol), parse_osi(short_symbol)
    if a is None or b is None or long_symbol == short_symbol:
        return "REFUSED: the vertical's legs must be two different OCC symbols (fail-closed)."
    if (a["root"], a["expiry"], a["kind"]) != (b["root"], b["expiry"], b["kind"]):
        return "REFUSED: the vertical's legs must share root, expiry and right (fail-closed)."
    debit = a["strike"] < b["strike"] if a["kind"] == "C" else a["strike"] > b["strike"]
    if not debit:
        return "REFUSED: --vertical-long/--vertical-short must make a DEBIT vertical (fail-closed)."
    return None


# ── order requests (the broker's own shapes, at the probe's price) ──────────────────────────────────

def single_request(contract: str, client_order_id: str):
    """``submit_paper``'s BUY_TO_OPEN shape, at LIMIT 0.01."""
    from alpaca.trading.enums import OrderSide, OrderType, PositionIntent, TimeInForce
    from alpaca.trading.requests import LimitOrderRequest

    return LimitOrderRequest(symbol=contract, qty=PROBE_QTY, side=OrderSide.BUY, type=OrderType.LIMIT,
                             time_in_force=TimeInForce.DAY, limit_price=PROBE_LIMIT,
                             position_intent=PositionIntent.BUY_TO_OPEN, client_order_id=client_order_id)


def vertical_request(long_symbol: str, short_symbol: str, client_order_id: str):
    """``submit_spread(action="open")``'s mleg shape, at a NET LIMIT of 0.01."""
    from alpaca.trading.enums import OrderClass, OrderSide, OrderType, PositionIntent, TimeInForce
    from alpaca.trading.requests import LimitOrderRequest, OptionLegRequest

    legs = [OptionLegRequest(symbol=long_symbol, ratio_qty=1, side=OrderSide.BUY,
                             position_intent=PositionIntent.BUY_TO_OPEN),
            OptionLegRequest(symbol=short_symbol, ratio_qty=1, side=OrderSide.SELL,
                             position_intent=PositionIntent.SELL_TO_OPEN)]
    return LimitOrderRequest(qty=PROBE_QTY, order_class=OrderClass.MLEG, type=OrderType.LIMIT,
                             time_in_force=TimeInForce.DAY, limit_price=PROBE_LIMIT, legs=legs,
                             client_order_id=client_order_id)


def expiry_refusal(contracts: list[str], today: date) -> str | None:
    """A contract expiring within 7 days refuses: the probe wants a calm, liquid, far-from-expiry book."""
    from options_tradability import parse_osi

    for c in contracts:
        info = parse_osi(c)
        if info is None:
            return f"REFUSED: {c!r} is not an OCC option symbol (fail-closed)."
        dte = (info["expiry"] - today).days
        if dte < MIN_DTE:
            return f"REFUSED: {c} expires in {dte} day(s); the probe needs ≥ {MIN_DTE} (fail-closed)."
    return None


# ── the record ───────────────────────────────────────────────────────────────────────────────────

def _v(x) -> str:
    return str(getattr(x, "value", x))


def _clip(text) -> str:
    """A raw body, whole up to ``MAX_BODY`` characters; beyond it, cut WITH a marker naming what was dropped."""
    t = str(text)
    if len(t) <= MAX_BODY:
        return t
    return t[:MAX_BODY] + f" [truncated {len(t) - MAX_BODY} bytes]"


def _exc_lines(e: BaseException) -> list[str]:
    """An exception as the record shows it: type, HTTP status, the raw body, the parsed JSON message and code."""
    lines = [f"exception {type(e).__module__}.{type(e).__name__}", f"status_code {getattr(e, 'status_code', None)}",
             f"raw body {_clip(e)!r}"]
    for attr in ("message", "code"):
        try:
            lines.append(f"parsed {attr} {getattr(e, attr)!r}")
        except Exception as pe:  # noqa: BLE001 — an unparseable body is itself the observation
            lines.append(f"parsed {attr}: unparseable ({type(pe).__name__})")
    return lines


def _order_line(o) -> str:
    legs = getattr(o, "legs", None)
    return (f"id {getattr(o, 'id', None)} · client_order_id {getattr(o, 'client_order_id', None)} · symbol "
            f"{getattr(o, 'symbol', None)} · status {_v(getattr(o, 'status', None))} · qty {getattr(o, 'qty', None)} "
            f"· filled_qty {getattr(o, 'filled_qty', None)} · filled_avg_price {getattr(o, 'filled_avg_price', None)!r}"
            f" · order_class {_v(getattr(o, 'order_class', None))} · legs "
            + ("null" if legs is None else f"{len(legs)} leg(s)"))


def _leg_lines(o) -> list[str]:
    return [f"  leg symbol {getattr(leg, 'symbol', None)} · side {_v(getattr(leg, 'side', None))} · position_intent "
            f"{_v(getattr(leg, 'position_intent', None))} · ratio_qty {getattr(leg, 'ratio_qty', None)} · status "
            f"{_v(getattr(leg, 'status', None))} · filled_qty {getattr(leg, 'filled_qty', None)} · filled_avg_price "
            f"{getattr(leg, 'filled_avg_price', None)!r}" for leg in (getattr(o, "legs", None) or [])]


def classify_status(st: str | None) -> str:
    if st is None:
        return "UNREADABLE"
    s = st.lower()
    if s == "filled":
        return "filled"
    if s in broker_mod._LIVE:
        return "_LIVE"
    if s in broker_mod._ENDED:
        return "_ENDED"
    return "UNRECOGNISED (broker treats it as unknown)"


def _terminal(st: str | None) -> bool:
    """Filled or ``_ENDED``. An unrecognised status (e.g. alpaca-py's ``pending_review``) is NOT terminal."""
    return st is not None and (st.lower() == "filled" or st.lower() in broker_mod._ENDED)


def _answered(e: Exception | None) -> bool:
    """The venue ANSWERED with a 4xx. A timeout, a dropped connection or a 5xx observed nothing."""
    status = None if e is None else broker_mod._api_status(e)
    return status is not None and 400 <= status < 500


def _cents(x: float) -> int:
    return round(x * 100)


def _ended(st: str | None) -> bool:
    return st is not None and st.lower() in broker_mod._ENDED


class ResponseTap:
    """Every raw HTTP response on the trading client's ``requests.Session`` (method, path, status, body), through a
    session response hook. Request headers (the keys) are never read. A client without a session (a test double)
    records nothing here; the exception details are recorded directly either way."""

    def __init__(self, trading) -> None:
        self.seen: list[str] = []
        session = getattr(trading, "_session", None)
        self._hooks = getattr(session, "hooks", None)
        if isinstance(self._hooks, dict):
            self._hooks.setdefault("response", []).append(self._hook)

    def _hook(self, r, *args, **kwargs) -> None:
        try:
            u = urlsplit(str(r.url))
            path = u.path + (f"?{u.query}" if u.query else "")
            method = getattr(getattr(r, "request", None), "method", "?")
            self.seen.append(f"{method} {path} → {r.status_code} {_clip(r.text)}")
        except Exception:  # noqa: BLE001 — the tap must never break a request
            pass

    def mark(self) -> int:
        return len(self.seen)

    def since(self, mark: int) -> list[str]:
        return self.seen[mark:]

    def close(self) -> None:
        if isinstance(self._hooks, dict) and self._hook in self._hooks.get("response", []):
            self._hooks["response"].remove(self._hook)


def header(step: str, mode: str, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return (f"### #557 venue probe · {step} · {now.astimezone(ET):%Y-%m-%d %H:%M:%S} ET / "
            f"{now.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ} · {mode}")


def _note(text: str, out: str | None) -> None:
    """``_emit`` for a line that must never raise into the cleanup (a signal handler's write can: print() is not
    re-entrant)."""
    try:
        _emit(text, out)
    except Exception:  # noqa: BLE001 — the cleanup matters more than this line
        pass


def _emit(text: str, out: str | None) -> None:
    """The record first, the terminal second: a dropped SSH session (SIGHUP, then EIO on stdout) never costs a line
    of the record."""
    if out:
        with open(Path(out).expanduser(), "a", encoding="utf-8") as f:
            f.write(text + "\n")
    try:
        print(text, flush=True)
    except (OSError, ValueError):
        pass


# ── the probe ────────────────────────────────────────────────────────────────────────────────────

class Probe:
    def __init__(self, broker: AlpacaPaperBroker, *, send: bool, budget: float, poll_s: float, sleep,
                 out: str | None, today: str, monotonic=time.monotonic) -> None:
        self.broker, self.trading = broker, broker._trading
        self.send, self.budget, self.poll_s, self.sleep, self.out = send, float(budget), float(poll_s), sleep, out
        self.monotonic = monotonic
        self.today = today
        self.spent = 0.0
        self.placed: set[str] = set()        # venue ids this run placed, or resolved from its own client ids
        self.coids_sent: list[str] = []      # every client id a submit was attempted under (resolved at cleanup)
        self.uncertain: set[str] = set()     # client ids whose submit failed without a definite 4xx (may land late)
        self.contracts: list[str] = []
        self.verdicts: dict[str, str] = {}   # one line per behaviour (BEHAVIOURS' keys)
        self.statuses: list[str] = []        # every order status string seen (behaviour 5)
        self.failed = False                  # any DIFFERS / NOT OBSERVED / accepted duplicate / refused probe order
        self.stop_sending = False
        self.cleaning = False
        self.tap = ResponseTap(self.trading)

    # -- plumbing
    def mode(self) -> str:
        return "SENT (paper)" if self.send else "PLAN: nothing sent (read-only)"

    def emit(self, step: str, lines: list[str], mark: int | None = None, mode: str | None = None) -> None:
        body = [header(step, mode or self.mode()), "", *[f"- {ln}" for ln in lines]]
        raw = self.tap.since(mark) if mark is not None else []
        if raw:
            body.append("- raw responses:")
            body += [f"    {r}" for r in raw]
        _emit("\n".join(body) + "\n", self.out)

    def verdict(self, behaviour: str, ok: bool | None, what: str) -> str:
        """CONFIRMED (ok), DIFFERS (not ok) or NOT OBSERVED (None). Only CONFIRMED leaves the exit code at 0."""
        word = "CONFIRMED" if ok else ("NOT OBSERVED" if ok is None else "DIFFERS")
        line = f"behaviour {behaviour} ({BEHAVIOURS[behaviour]}): {word}: {what}"
        self.verdicts[behaviour] = line
        if not ok:
            self.failed = True
        return line

    def saw(self, st: str | None) -> None:
        if st is not None:
            self.statuses.append(st)

    def new_id(self, kind: str, symbol: str) -> str:
        raw = f"{PROBE_PREFIX}{kind}-{symbol}-{self.today}-{uuid.uuid4().hex[:6]}"
        return re.sub(r"[^A-Za-z0-9._-]", "", raw)[:128]

    def note_sending(self, what: str, coid: str) -> None:
        """Appended to the record BEFORE the send: a SIGKILL mid-run still leaves every id there is to check."""
        _emit(f"SENDING {what} · client_order_id {coid} · {datetime.now(UTC):%Y-%m-%dT%H:%M:%S.%fZ}", self.out)

    def charge(self, what: str, lines: list[str]) -> bool:
        cost = PROBE_LIMIT * 100 * PROBE_QTY
        if self.spent + cost > self.budget + 1e-9:
            lines.append(f"{what}: NOT SENT: ${self.spent + cost:.2f} would exceed the ${self.budget:.2f} budget")
            self.failed = True
            return False
        self.spent += cost
        return True

    def submit(self, req, coid: str, lines: list[str], what: str):
        """One raw submit, budget-checked. Returns (order, exception); the coid is recorded (in memory and in --out)
        BEFORE the send so the cleanup can find an order whose reply was lost."""
        if not self.send or self.stop_sending:
            lines.append(f"{what}: NOT SENT ({'plan' if not self.send else 'stopped after an earlier finding'})")
            return None, None
        if not self.charge(what, lines):
            return None, None
        self.coids_sent.append(coid)
        self.note_sending(what, coid)
        self.uncertain.add(coid)     # until the venue answers: a signal mid-POST leaves it uncertain too
        t0 = self.monotonic()
        try:
            o = self.trading.submit_order(req)
        except Exception as e:  # noqa: BLE001 — every answer is an observation
            if broker_mod._definite_refusal(e) or broker_mod._duplicate_client_order_id(e):
                self.uncertain.discard(coid)   # anything else may have been placed: the cleanup re-polls this id
            lines.append(f"{what}: REFUSED or failed after {1000 * (self.monotonic() - t0):.0f} ms")
            lines += [f"  {x}" for x in _exc_lines(e)]
            return None, e
        oid = str(getattr(o, "id", "") or "")
        if oid:
            self.placed.add(oid)
            self.uncertain.discard(coid)
        lines.append(f"{what}: ACCEPTED after {1000 * (self.monotonic() - t0):.0f} ms · {_order_line(o)}")
        self.saw(_v(getattr(o, "status", None)))
        return o, None

    def cancel(self, oid: str) -> None:
        """The probe's one cancel path: only a venue id it placed (or resolved from its own client id)."""
        if not self.send or oid not in self.placed:
            raise RuntimeError(f"refused cancel {oid}: not an order this probe placed")
        self.broker.cancel_order(oid)

    def state(self, oid: str) -> str | None:
        s = self.broker.order_status(oid)
        st = None if s is None else str(s.get("state"))
        self.saw(st)
        return st

    def wait_terminal(self, oid: str, interval: float = 0.5) -> list[str]:
        """Re-read ``oid`` until terminal or ``poll_s`` WALL-CLOCK seconds pass (at least one read)."""
        seen: list[str] = []
        deadline = self.monotonic() + self.poll_s
        while True:
            st = self.state(oid)
            label = "UNREADABLE" if st is None else st
            if not seen or seen[-1] != label:
                seen.append(label)
            if _terminal(st) or self.monotonic() >= deadline:
                return seen
            self.sleep(interval)

    def read_by_coid(self, coid: str, interval: float = 0.25, window: float | None = None):
        """Poll a by-client-id read until it answers (the order is visible) or ``window`` wall-clock seconds pass
        (default ``poll_s``, at most 30). Returns (order, ms, last exception)."""
        t0, last = self.monotonic(), None
        deadline = t0 + (min(self.poll_s, 30.0) if window is None else window)
        while True:
            try:
                o = self.trading.get_order_by_client_id(coid)
                self.saw(_v(getattr(o, "status", None)))
                return o, 1000 * (self.monotonic() - t0), None
            except Exception as e:  # noqa: BLE001 — not visible yet, or a failed read
                last = e
            if self.monotonic() >= deadline:
                return None, None, last
            self.sleep(interval)

    # -- steps
    def step_a(self) -> None:
        mark, lines = self.tap.mark(), []
        try:
            coid = f"{PROBE_PREFIX}absent-{uuid.uuid4().hex}"
            lines.append(f"get_order_by_client_id({coid}) — an id this account never used")
            try:
                o = self.trading.get_order_by_client_id(coid)
            except Exception as e:  # noqa: BLE001
                lines += [f"  {x}" for x in _exc_lines(e)]
                nf = broker_mod._not_found(e)
                lines.append(f"broker._not_found(e) → {nf}")
                st = self.broker.order_status(coid)
                lines.append(f"broker.order_status({coid}) → {st}")
                ok = (getattr(e, "status_code", None) == 404 and nf and isinstance(st, dict)
                      and st.get("state") == "not_found")
                lines.append(self.verdict("2", ok if _answered(e) else None,
                                          "APIError 404 → order_status not_found" if ok else
                                          f"status {getattr(e, 'status_code', None)}, _not_found {nf}, "
                                          f"order_status {st}"))
            else:
                lines.append(f"ANSWERED 200: {_order_line(o)}")
                lines.append(self.verdict("2", False,
                                          "the venue answered an id never used (not a 404)"))
        finally:
            self.emit("A · 404 for an absent client_order_id (read only)", lines, mark, mode="READ-ONLY")

    def step_b(self, contract: str) -> None:
        mark, lines = self.tap.mark(), []
        try:
            self._step_b(contract, lines)
        finally:   # a mid-step exception still records what was seen (B3's status and body included)
            self.emit("B · duplicate client_order_id", lines, mark)

    def _step_b(self, contract: str, lines: list[str]) -> None:
        c1 = self.new_id("dup", contract)
        lines.append(f"request: BUY {PROBE_QTY}x {contract} LIMIT {PROBE_LIMIT:.2f} DAY BUY_TO_OPEN, "
                     f"client_order_id {c1}")
        o1, err = self.submit(single_request(contract, c1), c1, lines, "B1 first submit")
        if o1 is None:
            if self.send and err is not None:
                self.failed = True
                if not broker_mod._definite_refusal(err):
                    self.stop_sending = True      # it may be live: like an unconfirmed cancel, nothing follows it
                lines.append("B stops: the first single-leg order was "
                             + ("refused" if broker_mod._definite_refusal(err) else "not confirmed: OUTCOME UNKNOWN")
                             + " (recorded above)")
            return
        oid1 = str(o1.id)

        found, ms, last = self.read_by_coid(c1)
        if found is None:
            lines.append(f"B2 read back by client id: NOT VISIBLE within the poll ({last})")
            lines.append(self.verdict("4", False if _answered(last) else None, "not visible within the poll"))
        else:
            st = _v(getattr(found, "status", None))
            lines.append(f"B2 read back by client id after {ms:.0f} ms: {_order_line(found)}")
            lines.append(f"  status {st!r}: {classify_status(st)}")
            lines.append(self.verdict("4", ms < GRACE_S * 1000,
                                      f"visible {ms:.0f} ms after the POST returned (grace {GRACE_S} s)"))

        dup, err = self.submit(single_request(contract, c1), c1, lines, "B3 identical request again (raw client)")
        if dup is not None:
            lines.append(f"COID NOT UNIQUE: #557's assumption fails — the venue accepted a second order {dup.id} "
                         "under the same client_order_id; cancelling it now")
            lines.append(self.verdict("1", False, "the duplicate was ACCEPTED"))
            self.stop_sending = True
            self._cancel_now(str(dup.id), lines)
        elif err is not None:
            is_dup, definite = broker_mod._duplicate_client_order_id(err), broker_mod._definite_refusal(err)
            lines.append(f"broker._duplicate_client_order_id(e) → {is_dup} · broker._definite_refusal(e) → {definite}")
            lines.append(self.verdict("1", is_dup if _answered(err) else None,
                                      f"4xx with message {DUPLICATE_MESSAGE!r}" if is_dup else
                                      f"status {getattr(err, 'status_code', None)}, body {_clip(err)[:300]!r}"))

        if not self.stop_sending and self.charge("B4 broker submit", lines):
            self.coids_sent.append(c1)
            self.note_sending("B4 AlpacaPaperBroker.submit_paper", c1)
            fill = self.broker.submit_paper(contract_symbol=contract, qty=PROBE_QTY, side="buy",
                                            limit_price=PROBE_LIMIT, client_order_id=c1)
            lines.append(f"B4 AlpacaPaperBroker.submit_paper, same id: filled {fill.filled} · pending "
                         f"{fill.pending} · unknown {fill.unknown} · order_id {fill.order_id} · found_order_id "
                         f"{fill.found_order_id} · note {fill.note!r}")
            if fill.order_id and fill.order_id != oid1 and not str(fill.order_id).startswith(PROBE_PREFIX):
                self.placed.add(str(fill.order_id))    # a NEW order: cancel it with the rest
            adopted = (fill.pending and not fill.unknown and fill.order_id == oid1 and fill.found_order_id == oid1)
            lines.append(self.verdict("1b", None if fill.unknown else adopted,
                                      f"pending Fill adopting {oid1}" if adopted else
                                      "the broker did not adopt the resting original"))

        seen = self._cancel_now(oid1, lines)
        lines.append(f"B5 statuses seen on {oid1}: " + ", ".join(f"{s} ({classify_status(s)})" for s in seen))

        if not _ended(seen[-1] if seen else None):
            # B6 asks what the venue does with an ENDED order's id. Sent while the order may still be live, a refusal
            # would only re-observe B3 and read as a false "1c CONFIRMED".
            lines.append(f"B6 NOT SENT: {oid1} is not confirmed ended ({seen[-1] if seen else 'no read'})")
            lines.append(self.verdict("1c", None,
                                      f"the cancel of {oid1} was not confirmed ended, so the reuse was not tried"))
            return
        after, err = self.submit(single_request(contract, c1), c1, lines, "B6 same id after the cancel (raw client)")
        if after is not None:
            lines.append(f"COID NOT UNIQUE AFTER CANCEL: the venue accepted {after.id} under the cancelled order's "
                         "client_order_id; cancelling it now")
            lines.append(self.verdict("1c", False,
                                      "a reused id was ACCEPTED after the cancel"))
            self.stop_sending = True
            self._cancel_now(str(after.id), lines)
        elif err is not None:
            is_dup = broker_mod._duplicate_client_order_id(err)
            lines.append(f"broker._duplicate_client_order_id(e) → {is_dup} · broker._definite_refusal(e) → "
                         f"{broker_mod._definite_refusal(err)}")
            lines.append(self.verdict("1c", is_dup if _answered(err) else None,
                                      "refused as a duplicate" if is_dup else
                                      f"refused, but not as the duplicate (status {err.status_code})"
                                      if _answered(err) else f"no answer from the venue ({type(err).__name__})"))

    def step_c(self, long_symbol: str, short_symbol: str) -> None:
        mark, lines = self.tap.mark(), []
        try:
            self._step_c(long_symbol, short_symbol, lines)
        finally:
            self.emit("C · multi-leg legs", lines, mark)

    def _step_c(self, long_symbol: str, short_symbol: str, lines: list[str]) -> None:
        c2 = self.new_id("mleg", long_symbol)
        lines.append(f"request: mleg BUY {PROBE_QTY}x +{long_symbol} (BUY_TO_OPEN) / -{short_symbol} (SELL_TO_OPEN) "
                     f"NET LIMIT {PROBE_LIMIT:.2f} DAY, client_order_id {c2}")
        o, err = self.submit(vertical_request(long_symbol, short_symbol, c2), c2, lines, "C1 mleg submit")
        if o is None:
            if self.send and err is not None:
                self.failed = True
                if broker_mod._definite_refusal(err):
                    lines.append("MLEG REFUSED (a definite 4xx, recorded verbatim above): this also answers the paper "
                                 "options approval level for #463; behaviour 3 not observed")
                else:
                    lines.append("MLEG OUTCOME UNKNOWN: no definite answer from the venue, so this says nothing about "
                                 "multi-leg approval; the cleanup re-polls the client id")
            return
        oid = str(o.id)
        by_coid, ms, last = self.read_by_coid(c2)
        if by_coid is None:
            lines.append(f"C2 by-client-id read: NOT VISIBLE within the poll ({last})")
        else:
            lines.append(f"C2 by-client-id read after {ms:.0f} ms: {_order_line(by_coid)}")
            if getattr(by_coid, "legs", None):
                lines.append("INFO: the by-client-id read CARRIES the legs (the benign direction: the broker's nested "
                             "re-read is then simply not needed)")
                lines += _leg_lines(by_coid)
        nested = self._nested(oid, lines, "C3 nested by-id read")
        expect = {(long_symbol, "buy"), (short_symbol, "sell")}
        mismatch = broker_mod._AlpacaBrokerBase._mismatch(nested, expect=expect, qty=PROBE_QTY, mleg=True) \
            if nested is not None else "nested read failed"
        lines.append(f"broker._mismatch(nested, expect={sorted(expect)}) → {mismatch!r}")
        ok = by_coid is not None and mismatch is None
        legs_word = ("unread" if by_coid is None else
                     "null by client id" if not getattr(by_coid, "legs", None) else "present by client id (INFO)")
        lines.append(self.verdict("3", ok if by_coid is not None and nested is not None else None,
                                  f"legs {legs_word}; both legs nested, matching" if ok else
                                  f"by-client-id legs {legs_word}; nested mismatch {mismatch!r}"))
        seen = self._cancel_now(oid, lines)
        lines.append(f"C5 statuses seen on {oid}: " + ", ".join(f"{s} ({classify_status(s)})" for s in seen))
        self._nested(oid, lines, "C6 nested by-id read after the cancel")

    def read_coid(self, coid: str) -> None:
        mark, lines = self.tap.mark(), []
        try:
            o = self.trading.get_order_by_client_id(coid)
            lines.append(f"by-client-id read: {_order_line(o)}")
            self._nested(str(o.id), lines, "nested by-id read")
        except Exception as e:  # noqa: BLE001
            lines += [f"read of {coid} failed:"] + [f"  {x}" for x in _exc_lines(e)]
        finally:
            self.emit(f"read-coid {coid} (read only)", lines, mark, mode="READ-ONLY")

    def _nested(self, oid: str, lines: list[str], what: str):
        from alpaca.trading.requests import GetOrderByIdRequest

        try:
            o = self.trading.get_order_by_id(oid, filter=GetOrderByIdRequest(nested=True))
        except Exception as e:  # noqa: BLE001
            lines.append(f"{what}: FAILED")
            lines += [f"  {x}" for x in _exc_lines(e)]
            return None
        lines.append(f"{what}: {_order_line(o)}")
        lines += _leg_lines(o)
        return o

    def _cancel_now(self, oid: str, lines: list[str]) -> list[str]:
        self.cancel(oid)
        seen = self.wait_terminal(oid)
        lines.append(f"cancel {oid} → " + " → ".join(seen) + ("" if _terminal(seen[-1] if seen else None)
                                                             else "  (NOT CONFIRMED TERMINAL)"))
        if not _ended(seen[-1] if seen else None):
            self.stop_sending = True      # still live, unreadable, or FILLED: nothing more is sent after it
        return seen

    def missing_verdicts(self, *, vertical: bool) -> None:
        """One line per behaviour in the summary: whatever was never reached is NOT OBSERVED (a failure, unless step C
        was simply not asked for)."""
        for b in BEHAVIOURS:
            if b in self.verdicts:
                continue
            failed = self.failed
            if b == "3" and not vertical:
                self.verdict(b, None, "step C was not requested")
                self.failed = failed
            else:
                self.verdict(b, None, "the run never reached it (see the steps above)")

    def status_verdict(self) -> None:
        """Behaviour 5: every status string seen is one ``broker._LIVE`` / ``_ENDED`` (or ``filled``) knows."""
        seen = list(dict.fromkeys(s.lower() for s in self.statuses))
        odd = [s for s in seen if classify_status(s).startswith("UNRECOGNISED")]
        if not seen:
            self.verdict("5", None, "no order status was read")
        else:
            self.verdict("5", not odd,
                         "seen: " + ", ".join(f"{s} ({classify_status(s)})" for s in seen)
                         + (f"; UNRECOGNISED: {', '.join(odd)}" if odd else ""))

    # -- cleanup (always, in main's finally)
    def cleanup(self) -> list[str]:
        """Cancel everything this run placed and confirm each is terminal. Returns the ids NOT confirmed."""
        self.cleaning = True
        _note("CLEANUP starting: cancelling what this run placed. Ctrl-C ABORTS it (the way out on a stalled venue; the "
              "unconfirmed ids are then printed); SIGTERM and SIGHUP are ignored until it finishes.", self.out)
        mark, lines, unresolved, maybe = self.tap.mark(), [], [], []
        try:
            for coid in dict.fromkeys(self.coids_sent):
                window = LATE_LANDING_S if coid in self.uncertain else 0.0
                o, _ms, err = self.read_by_coid(coid, interval=2.0, window=window)
                if o is not None:
                    self.placed.add(str(o.id))
                    if coid in self.uncertain:
                        lines.append(f"client id {coid}: a submit under it got no definite answer; the id resolves to "
                                     f"venue order {o.id} (the lookup cannot tell which send placed it)")
                elif err is not None and not broker_mod._not_found(err):
                    unresolved.append(coid)
                    lines.append(f"client id {coid}: lookup FAILED ({err}); its order cannot be confirmed")
                elif coid in self.uncertain:
                    # #557 delta fix A's race: a 404 shortly after a lost submit is no proof it was never placed
                    maybe.append(coid)
                    lines.append(f"OPEN?: client id {coid}: its submit's outcome is unknown and the venue still answers "
                                 f"404 after {LATE_LANDING_S:.0f} s; UNCONFIRMED: check it by hand in the paper dashboard")
            still_open = []
            for oid in sorted(self.placed):
                st = self.state(oid)
                if not _terminal(st):
                    try:
                        self.cancel(oid)
                    except Exception as e:  # noqa: BLE001 — the re-read below decides
                        lines.append(f"cancel {oid} raised {e}")
                    seen = self.wait_terminal(oid)
                    st = seen[-1] if seen else None
                    lines.append(f"cancel {oid} → " + " → ".join(seen))
                else:
                    lines.append(f"{oid}: {st} (terminal)")
                if not _terminal(st):
                    still_open.append(oid)
            for c in dict.fromkeys(self.contracts):
                q = self.broker.venue_quantity(c)
                lines.append(f"venue quantity {c}: {q}")
                if q != 0:
                    lines.append(f"HELD: the venue holds {q} of {c} after the probe (a probe order filled, or the "
                                 "read failed); CLOSE BY HAND in the paper dashboard")
                    self.failed = True
            bad = still_open + unresolved
            if bad:
                lines.append("OPEN: CANCEL BY HAND IN THE PAPER DASHBOARD: " + ", ".join(bad))
            elif maybe:
                lines.append(f"{len(self.placed)} known venue order(s) terminal; {len(maybe)} client id(s) UNCONFIRMED "
                             "(OPEN? above)")
            elif self.placed or self.coids_sent:
                lines.append(f"every probe order is terminal ({len(self.placed)} venue order(s))")
            else:
                lines.append("nothing was placed")
            return bad + maybe
        finally:
            self.emit("cleanup", lines, mark)


# ── CLI ──────────────────────────────────────────────────────────────────────────────────────────

def _venue_and_quote_refusal(broker, market, contracts: list[str], vertical: tuple[str, str] | None) -> str | None:
    for c in contracts:
        q = broker.venue_quantity(c)
        if q is None:
            return f"REFUSED: the venue quantity of {c} cannot be read (fail-closed)."
        if q != 0:
            return f"REFUSED: the account already holds {q} of {c}; the probe trades only contracts it holds none of."
    quotes = market.quotes()

    def bid_ask(sym):
        mid, bid = quotes.option_mid(sym), quotes.option_bid(sym)
        if mid is None or bid is None:
            return None, None
        return float(bid), round(2 * float(mid) - float(bid), 2)
    for c in (contracts[0], *(vertical[:1] if vertical else ())):   # the single and the vertical's long leg
        bid, _ask = bid_ask(c)
        if bid is None or bid < MIN_BID:
            return (f"REFUSED: {c} bid {bid} < {MIN_BID:.2f} (or no quote); a LIMIT {PROBE_LIMIT} buy must be far "
                    "below the market (fail-closed).")
    if vertical:
        (lb, la), (sb, sa) = bid_ask(vertical[0]), bid_ask(vertical[1])
        if None in (lb, la, sb, sa):
            return "REFUSED: no quote for a vertical leg (fail-closed)."
        if sb < MIN_SHORT_BID or sa <= sb:
            return (f"REFUSED: the short leg {vertical[1]} is not two-sided (bid {sb:.2f} / ask {sa:.2f}; bid must be "
                    f"≥ {MIN_SHORT_BID:.2f}) (fail-closed).")
        if _cents(la) - _cents(sb) < _cents(MIN_NET_DEBIT):   # cents: 0.35 - 0.25 < 0.10 in floats
            return (f"REFUSED: the vertical's natural debit {la - sb:.2f} < {MIN_NET_DEBIT:.2f}; a NET LIMIT "
                    f"{PROBE_LIMIT} must be far below it (fail-closed).")
        if _cents(lb) - _cents(sa) < _cents(MIN_NET_DEBIT):
            return (f"REFUSED: the vertical's natural bid {lb - sa:.2f} < {MIN_NET_DEBIT:.2f}; a NET LIMIT "
                    f"{PROBE_LIMIT} must be far below even the spread's bid (fail-closed).")
    return None


def main(argv=None, *, config: dict | None = None, market=None, credentials: tuple[str, str] | None = None,
         sleep=time.sleep, monotonic=time.monotonic) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--contract", required=True, help="OCC symbol for step B (not a universe name; bid ≥ 0.20)")
    ap.add_argument("--vertical-long", help="step C: the long leg (with --vertical-short)")
    ap.add_argument("--vertical-short", help="step C: the short leg (a debit vertical)")
    ap.add_argument("--read-coid", help="read only: a nested read of one of this project's orders (do-…)")
    ap.add_argument("--budget", type=float, default=5.0, help=f"hard cap on premium at risk, $ (≤ {BUDGET_CEILING:.0f})")
    ap.add_argument("--poll-s", type=float, default=20.0, help="wall-clock seconds to wait for a read or a cancel")
    ap.add_argument("--out", default=None, help="the record: every block is appended here (required with --send)")
    ap.add_argument("--send", action="store_true", help="actually place the paper orders (else PLAN only)")
    args = ap.parse_args(argv)
    out: str | None = None

    def refuse(msg: str) -> int:
        _emit(header("refused", msg) + "\n", out)
        return 2

    why = drill.out_refusal(args.out, None, config if config is not None else drill._raw_config())
    if why:
        return refuse(why)
    out = args.out
    why = drill.live_env_refusal()
    if why:
        return refuse(why)
    if args.send and not args.out:
        return refuse("REFUSED: --send needs --out (the record every block is appended to)")
    if not 0 < args.budget <= BUDGET_CEILING:
        return refuse(f"REFUSED: --budget must be in (0, {BUDGET_CEILING:.0f}] (fail-closed)")
    if not 0 < args.poll_s <= 120:
        return refuse("REFUSED: --poll-s must be in (0, 120] seconds")
    if bool(args.vertical_long) != bool(args.vertical_short):
        return refuse("REFUSED: pass both --vertical-long and --vertical-short, or neither")
    if args.read_coid and not args.read_coid.startswith(broker_mod.CLIENT_ORDER_ID_PREFIX):
        return refuse(f"REFUSED: --read-coid reads only this project's orders ({broker_mod.CLIENT_ORDER_ID_PREFIX}…)")
    vertical = (args.vertical_long, args.vertical_short) if args.vertical_long else None
    contracts = [args.contract, *(vertical or ())]
    if config is None:
        from config_loader import ConfigError, load_config
        try:
            config = load_config()
        except ConfigError as e:
            return refuse(f"REFUSED: {e}")
    why = drill.live_env_refusal() or drill.config_refusal(config)   # again: load_config has read .env
    if why:
        return refuse(why)
    why = drill.out_refusal(args.out, None, config)
    if why:
        out = None
        return refuse(why)
    why = name_refusal(contracts, config) or (vertical_refusal(*vertical) if vertical else None)
    if why:
        return refuse(why)
    if args.send:
        from risk import kill_switch_active
        if kill_switch_active():
            return refuse("REFUSED: the KILL switch is engaged")
    if credentials is None:
        from config_loader import ConfigError, require_alpaca_credentials
        try:
            credentials = require_alpaca_credentials(config)
        except ConfigError as e:
            return refuse(f"REFUSED: {e}")
    from data.alpaca_client import alpaca_timeout
    broker = AlpacaPaperBroker(*credentials, dry_run=not args.send, timeout=alpaca_timeout(config))
    why = drill.endpoint_refusal(broker)
    if why:
        return refuse(why)
    if market is None:
        market = drill.AlpacaMarket(config, *credentials)
    today = market.clock.now().astimezone(ET).date()
    why = expiry_refusal(contracts, today)
    if why:
        return refuse(why)
    if args.send and not market.clock.is_market_open():
        return refuse("REFUSED: the market is closed; --send runs in session (drill plan §3.7: 10:05–10:25 ET)")
    why = _venue_and_quote_refusal(broker, market, contracts, vertical)
    if why:
        return refuse(why)

    probe = Probe(broker, send=args.send, budget=args.budget, poll_s=args.poll_s, sleep=sleep, out=out,
                  today=today.isoformat(), monotonic=monotonic)
    probe.contracts = contracts
    rc = 0

    def on_signal(signum, frame):  # noqa: ANN001
        if probe.cleaning:     # never abandon the cleanup half-way: note it and carry on
            _note(f"{signal.Signals(signum).name} received during the cleanup: ignored until it finishes", out)
            return
        probe.cleaning = True  # a second signal (SIGHUP then SIGTERM) must not interrupt what this one starts
        raise Terminated(signum)
    saved = {s: signal.signal(s, on_signal) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        try:
            probe.step_a()
            if args.read_coid:
                probe.read_coid(args.read_coid)
            if not args.send:
                plan = [f"B: BUY {PROBE_QTY}x {args.contract} LIMIT {PROBE_LIMIT:.2f} DAY under do-probe-dup-…; the same "
                        "id again (raw), again (AlpacaPaperBroker), cancel, once more after the cancel, cancel"]
                if vertical:
                    plan.append(f"C: mleg BUY +{vertical[0]}/-{vertical[1]} NET LIMIT {PROBE_LIMIT:.2f} DAY under "
                                "do-probe-mleg-…; by-client-id read, nested by-id read, cancel")
                plan += [f"budget ${args.budget:.2f} (worst case $1 an order); venue quantity 0 for "
                         + ", ".join(contracts), "re-run with --send (operator's go) to place them"]
                probe.emit("plan", plan)
            else:
                probe.step_b(args.contract)
                if vertical:
                    probe.step_c(*vertical)    # submit() sends nothing once stop_sending is set, and records that
        except KeyboardInterrupt:
            rc = 130
            probe.emit("interrupted", ["INTERRUPTED (Ctrl-C): the cleanup below cancels what was placed"])
        except Terminated as t:
            rc = 128 + t.signum
            probe.emit("interrupted", [f"INTERRUPTED ({t}): the cleanup below cancels what was placed"])
        except Exception as e:  # noqa: BLE001 — record it; the cleanup still runs
            probe.failed = True
            probe.emit("error", [f"UNEXPECTED {type(e).__name__}: {e}; the cleanup below cancels what was placed"])
        finally:
            probe.cleaning = True
            try:
                if args.send:
                    try:
                        bad = probe.cleanup()
                    except BaseException as e:  # noqa: BLE001 — never lose the loud line
                        if isinstance(e, KeyboardInterrupt):
                            rc = 130
                        bad = sorted(probe.placed) + list(dict.fromkeys(probe.coids_sent))
                        _emit(header("cleanup", "FAILED") + f"\n\n- cleanup raised {type(e).__name__}: {e}\n- OPEN: "
                              "CANCEL BY HAND IN THE PAPER DASHBOARD (unconfirmed): " + ", ".join(bad) + "\n", out)
                    if bad:
                        probe.failed = True
            finally:
                probe.tap.close()
                for s, h in saved.items():
                    signal.signal(s, h)
    except Terminated as t:      # a signal landed inside an except handler above; the cleanup has run
        rc = 128 + t.signum
    except KeyboardInterrupt:
        rc = 130
    if args.send:
        probe.status_verdict()
        probe.missing_verdicts(vertical=vertical is not None)
    if rc == 0:
        rc = 3 if probe.failed else 0
    probe.emit("summary", [*(probe.verdicts[b] for b in BEHAVIOURS if b in probe.verdicts), f"premium budgeted ${probe.spent:.2f} of ${args.budget:.2f}",
                           f"exit code {rc}"])
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
