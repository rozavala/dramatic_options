"""#554 review — a submit that times out (or is refused as a duplicate client_order_id) may still be live at the venue.

The broker never resends it: it asks the venue by client_order_id. Found → journalled and reconciled as usual. Not
there → nothing was placed, a retryable error (not a veto; a carry retries). The lookup fails too → OUTCOME UNKNOWN:
journalled pending under the client_order_id, paged priority 1, never placed again while unknown, and resolved by that
id on the next tick.

No network: ``HttpVenue`` replaces requests' transport (``HTTPAdapter.send``) with an in-memory Alpaca that holds
orders, answers the endpoints the broker uses, and injects faults: ``drop`` (the request never arrives, then a read
timeout) and ``lost_reply`` (the venue processes it, the reply never comes back).
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from requests.adapters import HTTPAdapter

import carry
import paper_loop
import risk
from broker import AlpacaPaperBroker
from clock import FixedClock
from convexity_data import SyntheticChainProvider
from monitor import reconcile_pending
from themes import Theme

COID = "do-open-AG270716P00009000-2026-11-30"
DUP = {"code": 40010001, "message": "client_order_id must be unique"}
NOT_FOUND = {"code": 40410000, "message": "order not found"}


class HttpVenue:
    def __init__(self):
        self.orders: dict[str, dict] = {}          # venue id → order JSON
        self.log: list[tuple[str, str]] = []       # (method, path) of every request that REACHED the venue
        self.faults: list[tuple[str, str, str]] = []   # (method, path substring, "drop" | "lost_reply" | "504")

    def fault(self, method, path, kind):
        self.faults.append((method, path, kind))

    def by_coid(self, coid):
        return next((o for o in self.orders.values() if o["client_order_id"] == coid), None)

    def set(self, coid, **fields):
        self.by_coid(coid).update(fields)

    def _take(self, method, path):
        for i, (m, p, kind) in enumerate(self.faults):
            if m == method and p in path:
                del self.faults[i]
                return kind
        return None

    def send(self, request, timeout):
        assert timeout is not None, "every request must be bounded (#554)"
        u = urlparse(request.url)
        kind = self._take(request.method, u.path)
        if kind == "drop":
            raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=30.0)", request=request)
        self.log.append((request.method, u.path))
        if kind == "504":
            return _resp(request, 504, {})
        status, body = self._handle(request.method, u.path, parse_qs(u.query), request.body)
        if kind == "lost_reply":
            raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=30.0)", request=request)
        return _resp(request, status, body)

    def _handle(self, method, path, query, raw):
        if method == "POST" and path == "/v2/orders":
            body = json.loads(raw)
            if self.by_coid(body["client_order_id"]):
                return 422, DUP
            mleg = body.get("order_class") == "mleg"
            oid = str(uuid.uuid4())
            self.orders[oid] = {
                "id": oid, "client_order_id": body["client_order_id"], "created_at": "2026-11-30T20:45:00Z",
                "updated_at": "2026-11-30T20:45:00Z", "submitted_at": "2026-11-30T20:45:00Z",
                "symbol": None if mleg else body["symbol"], "asset_class": None if mleg else "us_option",
                "qty": str(body["qty"]), "filled_qty": "0", "order_type": "limit", "type": "limit",
                "side": None if mleg else body["side"], "time_in_force": "day", "limit_price": str(body["limit_price"]),
                "status": "accepted", "extended_hours": False, "order_class": "mleg" if mleg else "simple",
                "asset_id": None if mleg else "22222222-2222-2222-2222-222222222222"}
            return 200, self.orders[oid]
        if method == "GET" and path == "/v2/orders:by_client_order_id":
            o = self.by_coid(query["client_order_id"][0])
            return (200, o) if o else (404, NOT_FOUND)
        if path.startswith("/v2/orders/"):
            o = self.orders.get(path.rsplit("/", 1)[1])
            if o is None:
                return 404, NOT_FOUND
            if method == "DELETE":
                if o["status"] in ("accepted", "new", "partially_filled"):
                    o["status"] = "canceled"
                return 204, None
            return 200, o
        if method == "GET" and path.startswith("/v2/positions/"):
            return 404, {"code": 40410000, "message": "position does not exist"}
        raise AssertionError(f"unexpected {method} {path}")


def _resp(request, status, body):
    r = requests.Response()
    r.status_code, r.request, r.url = status, request, request.url
    r._content = b"" if body is None else json.dumps(body).encode()
    r.headers["Content-Type"] = "application/json"
    return r


@pytest.fixture
def venue(monkeypatch):
    import alpaca.common.rest as rest

    import notify

    v = HttpVenue()
    monkeypatch.setattr(HTTPAdapter, "send", lambda self, request, stream=False, timeout=None, **kw:
                        v.send(request, timeout))
    monkeypatch.setattr(rest.time, "sleep", lambda s: None)       # alpaca-py's 504 retry wait
    v.pages = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: v.pages.append((a, k)))
    monkeypatch.delenv("KILL", raising=False)
    monkeypatch.setattr(risk, "KILL_FILE", Path("/nonexistent/KILL"))
    return v


def _broker():
    return AlpacaPaperBroker("k", "s", dry_run=False, equity=100_000.0)


def _buy(b, coid=COID):
    return b.submit_paper(contract_symbol="AG270716P00009000", qty=2, side="buy", limit_price=0.9,
                          client_order_id=coid)


def _methods(v):
    return [f"{m} {p.split('/v2')[-1]}" for m, p in v.log]


# ── the broker ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_lost_reply_is_found_by_client_order_id_and_returned_pending(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    fill = _buy(_broker())
    live = venue.by_coid(COID)
    assert fill.filled and fill.pending and fill.order_id == live["id"] and not fill.unknown
    assert _methods(venue) == ["POST /orders", "GET /orders:by_client_order_id"]     # never resent


def test_a_lost_reply_already_filled_is_returned_filled(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    b = _broker()
    orig = venue._handle

    def handle(method, path, query, raw):     # the venue fills it on arrival
        st, body = orig(method, path, query, raw)
        if method == "POST":
            body.update(status="filled", filled_qty="2", filled_avg_price="0.85")
        return st, body

    venue._handle = handle
    fill = _buy(b)
    assert fill.filled and not fill.pending and fill.price == 0.85 and fill.qty == 2


def test_a_found_order_that_ended_unfilled_is_a_definite_failure(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")   # first lookup lost → unknown
    b = _broker()
    assert _buy(b).unknown
    venue.set(COID, status="rejected")
    fill = _buy(b)                                  # the next tick's resend is refused as a duplicate → looked up
    assert not fill.filled and not fill.retryable and "rejected" in fill.note


def test_a_request_that_never_arrived_is_retryable_not_a_failure(venue):
    venue.fault("POST", "/v2/orders", "drop")
    fill = _buy(_broker())
    assert not fill.filled and fill.retryable and not fill.unknown
    assert venue.orders == {} and _methods(venue) == ["GET /orders:by_client_order_id"]


def test_lookup_failure_is_outcome_unknown_pending_under_the_client_order_id(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    fill = _buy(_broker())
    assert fill.filled and fill.pending and fill.unknown and fill.order_id == COID
    (title, msg), kw = venue.pages[-1]
    assert title == "ORDER OUTCOME UNKNOWN" and kw == {"priority": 1} and COID in msg


def test_a_504_resend_refused_as_duplicate_is_found_not_failed(venue):
    """alpaca-py resends a POST after a 504; if the first landed, the venue refuses the copy as a duplicate."""
    orig = venue.send

    def first_lands_then_504(request, timeout):
        if request.method == "POST" and not venue.orders:
            orig(request, timeout)                  # processed …
            return _resp(request, 504, {})          # … but the gateway answers 504
        return orig(request, timeout)

    venue.send = first_lands_then_504
    fill = _buy(_broker())
    assert fill.filled and fill.pending and fill.order_id == venue.by_coid(COID)["id"]
    assert len(venue.orders) == 1


def test_an_unrelated_refusal_is_still_a_plain_failure(venue):
    venue._handle = lambda *a: (403, {"code": 40310000, "message": "insufficient options buying power"})
    fill = _buy(_broker())
    assert not fill.filled and not fill.retryable and not fill.unknown and "FAILED" in fill.note
    assert _methods(venue) == ["POST /orders"]      # no lookup for a definite refusal


def test_the_mleg_twin(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    coid = "do-open-UUUU270716C00030000-2026-11-30"
    fill = _broker().submit_spread(long_symbol="UUUU270716C00030000", short_symbol="UUUU270716C00050000", qty=1,
                                   action="open", limit_price=1.0, client_order_id=coid)
    assert fill.filled and fill.pending and fill.order_id == venue.by_coid(coid)["id"]
    venue.fault("POST", "/v2/orders", "drop")
    coid2 = "do-close-UUUU270716C00030000-2026-11-30"
    again = _broker().submit_spread(long_symbol="UUUU270716C00030000", short_symbol="UUUU270716C00050000", qty=1,
                                    action="close", limit_price=1.0, client_order_id=coid2)
    assert not again.filled and again.retryable


def test_order_status_and_cancel_accept_a_client_order_id(venue):
    b = _broker()
    assert b.order_status(COID) == {"state": "not_found", "filled_qty": 0}     # never placed
    _buy(b)
    assert b.order_status(COID)["state"] == "accepted"
    b.cancel_order(COID)
    assert b.order_status(COID)["state"] == "canceled"
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    assert b.order_status(COID) is None                                        # unreadable stays unknown


# ── the L1 entry and the carry ──────────────────────────────────────────────────────────────────────────────

CFG = {"convexity_book": {"account_equity": 100_000.0, "book_fraction": 0.10, "per_name_fraction": 0.01,
                          "max_open_positions": 15},
       "convexity_gate": {"iv_rv_max": 1.2, "otm_skew_max_volpts": 10.0, "rv_window_days": 252,
                          "tenor_min_days": 180, "tenor_max_days": 365, "target_moneyness": 0.25},
       "eligibility": {"live": {"min_option_open_interest": 50, "max_bid_ask_pct": 0.25}},
       "kill_rule": {"book_drawdown_halt": 0.20, "dry_months_halt": 9},
       "execution": {"cancel_unfilled": True, "carry_unfilled": True}}


def _clock(et):
    return FixedClock(datetime.fromisoformat(et).astimezone(UTC))


def _l1(conn, b, et="2026-01-02T15:45:00-05:00"):
    c = _clock(et)
    return paper_loop.run_paper_cycle(config=CFG, conn=conn, clock=c, provider=SyntheticChainProvider(
        as_of=c.now().date()), broker=b, themes=[Theme("copper", "FCX", "bullish", "cheap")], run_id=None)


def _tick(conn, b, et, *, market_open=True, entries_ok=True):
    c = _clock(et)
    reconcile_pending(conn=conn, broker=b, clock=c, config=CFG)
    return carry.work_carried(conn, config=CFG, clock=c, provider=SyntheticChainProvider(as_of=c.now().date()),
                              broker=b, run_id=None, market_open=market_open, entries_ok=entries_ok)


def _rows(conn):
    return [dict(r) for r in conn.execute("SELECT id, status, exit_reason, order_id FROM convexity_positions "
                                          "ORDER BY id")]


def _last_decision(conn):
    return conn.execute("SELECT decision FROM convexity_eval ORDER BY id DESC LIMIT 1").fetchone()[0]


def _posts(v):
    return sum(1 for m, p in v.log if m == "POST")


def test_l1_entry_never_arrived_is_an_error_not_a_veto(venue, convexity_db):
    venue.fault("POST", "/v2/orders", "drop")
    res = _l1(convexity_db, _broker())
    assert res.errors == 1 and res.vetoed == 0 and res.opened == 0
    assert _last_decision(convexity_db) == "error" and _rows(convexity_db) == []


def test_l1_entry_outcome_unknown_is_journalled_and_reconciled_by_client_order_id(venue, convexity_db):
    b = _broker()
    venue.fault("POST", "/v2/orders", "lost_reply")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    assert _l1(convexity_db, b).opened == 1
    (row,) = _rows(convexity_db)
    assert row["status"] == "pending" and row["order_id"].startswith("do-open-FCX")
    assert any(p[0][0] == "ORDER OUTCOME UNKNOWN" for p in venue.pages)
    venue.set(row["order_id"], status="filled", filled_qty="1", filled_avg_price="1.0")
    _tick(convexity_db, b, "2026-01-02T15:55:00-05:00")
    assert _rows(convexity_db)[0]["status"] == "open" and _posts(venue) == 1


def test_l1_entry_unknown_that_never_arrived_ends_at_the_next_reconcile(venue, convexity_db):
    b = _broker()
    venue.fault("POST", "/v2/orders", "drop")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    assert _l1(convexity_db, b).opened == 1 and venue.orders == {}
    _tick(convexity_db, b, "2026-01-02T15:55:00-05:00")
    (row,) = _rows(convexity_db)
    assert row["status"] == "cancelled" and row["exit_reason"] == "order_not_found"


def _carried(conn, b, venue):
    """An L1 entry resting at the close → carried to Monday."""
    assert _l1(conn, b).opened == 1
    _tick(conn, b, "2026-01-02T16:00:05-05:00", market_open=False, entries_ok=False)
    (intent,) = _rows(conn)
    assert intent["status"] == "carried"
    return intent


def test_carry_attempt_lost_reply_is_journalled_not_vetoed(venue, convexity_db):
    """The reviewer's repro: on 00c9c62 this ended the intent `carry_veto:veto-fill` with the order live at the
    venue and no journal row holding it."""
    b = _broker()
    intent = _carried(convexity_db, b, venue)
    venue.fault("POST", "/v2/orders", "lost_reply")
    _tick(convexity_db, b, "2026-01-05T13:00:05-05:00")
    rows = _rows(convexity_db)
    live = [o for o in venue.orders.values() if o["status"] == "accepted"]
    assert len(live) == 1 and [r for r in rows if r["order_id"] == live[0]["id"] and r["status"] == "pending"]
    assert next(r for r in rows if r["id"] == intent["id"])["status"] == "carried"
    posts = _posts(venue)
    _tick(convexity_db, b, "2026-01-05T13:30:05-05:00")
    assert _posts(venue) == posts                    # this step's order is working: nothing new placed


def test_carry_attempt_never_arrived_retries_next_tick(venue, convexity_db):
    b = _broker()
    intent = _carried(convexity_db, b, venue)
    venue.fault("POST", "/v2/orders", "drop")
    _tick(convexity_db, b, "2026-01-05T13:00:05-05:00")
    assert next(r for r in _rows(convexity_db) if r["id"] == intent["id"])["status"] == "carried"
    assert _last_decision(convexity_db) == "error"
    _tick(convexity_db, b, "2026-01-05T13:30:05-05:00")
    assert len([o for o in venue.orders.values() if o["status"] == "accepted"]) == 1


def test_carry_attempt_unknown_keeps_the_intent_and_never_places_again_while_unknown(venue, convexity_db):
    b = _broker()
    intent = _carried(convexity_db, b, venue)
    venue.fault("POST", "/v2/orders", "lost_reply")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    _tick(convexity_db, b, "2026-01-05T13:00:05-05:00")
    att = [r for r in _rows(convexity_db) if r["status"] == "pending"]
    assert len(att) == 1 and att[0]["order_id"].startswith("do-open-FCX")
    assert any(p[0][0] == "ORDER OUTCOME UNKNOWN" and p[1] == {"priority": 1} for p in venue.pages)
    posts = _posts(venue)
    for _ in range(3):                               # the lookup keeps failing: nothing is placed again
        venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    _tick(convexity_db, b, "2026-01-05T13:30:05-05:00")
    assert _posts(venue) == posts
    assert next(r for r in _rows(convexity_db) if r["id"] == intent["id"])["status"] == "carried"
    venue.faults.clear()
    venue.set(att[0]["order_id"], status="filled", filled_qty="1", filled_avg_price="1.1")
    _tick(convexity_db, b, "2026-01-05T14:00:05-05:00")
    assert next(r for r in _rows(convexity_db) if r["id"] == att[0]["id"])["status"] == "open"
    assert _posts(venue) == posts


def test_kill_settles_an_unknown_entry_the_venue_never_received(venue, convexity_db, monkeypatch):
    """KILL-time cancel of a pending row journalled under a client_order_id the venue never got: `not_found` is an
    end with nothing filled (carry.cancel_and_settle), so the row is cancelled — not 'unconfirmed' every tick."""
    import orchestrator
    import state

    b = _broker()
    venue.fault("POST", "/v2/orders", "drop")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    assert _l1(convexity_db, b).opened == 1
    (row,) = _rows(convexity_db)
    path = convexity_db.execute("PRAGMA database_list").fetchone()[2]
    monkeypatch.setattr(orchestrator, "kill_switch_active", lambda: True)
    monkeypatch.setattr(orchestrator, "load_config", lambda: {"safety": {"dry_run": False}})
    monkeypatch.setattr(orchestrator, "get_db", lambda cfg: state.connect(path))
    monkeypatch.setattr(orchestrator, "require_alpaca_credentials", lambda cfg: ("k", "s"))
    assert orchestrator.run_once() == 0
    after = _rows(convexity_db)[0]
    assert after["status"] == "cancelled" and after["exit_reason"] == "kill_cancelled" and venue.orders == {}
