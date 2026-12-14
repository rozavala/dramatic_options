"""#554 — a submit that may have been placed is looked up by client_order_id, never resent, never booked twice.

"May have been placed" is anything but a definite venue 4xx refusal (a timeout, a dropped connection, a persisting
5xx/504, a broken or unparseable reply), or the venue's duplicate-client_order_id refusal. The broker asks the venue:
- found ENDED → never adopted (the refusal as it came; paged if it filled contracts the journal lacks);
- found but its symbol/side/legs/qty differ → never adopted (FAILED, paged);
- found live/filled and matching → journalled and reconciled as usual, unless the journal already holds that venue id
  (``broker.guard_found_order``); a vertical's legs are re-read nested by venue id;
- not there (404), the lookup fails, an unrecognised state, or legs that can't be read → OUTCOME UNKNOWN: journalled
  pending/closing under its reference, dated at the send, paged once per position per ET day, never placed again
  while unknown. A later tick's lookup decides: found → re-keyed to the venue id and reconciled (refused if the
  journal already holds it); still absent once the send is past ``carry.NOT_FOUND_GRACE`` and on this venue → ended.
Each close attempt has its own client_order_id (``-a{n}``), so an id names one order (round 3).

No network: ``HttpVenue`` replaces requests' transport (``HTTPAdapter.send``) with an in-memory Alpaca that holds
orders, answers the endpoints the broker uses (legs nested only on a nested by-id read), and injects faults (see
``HttpVenue.faults``).
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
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
        # (method, path substring, kind): "drop" (never arrives), "lost_reply" (processed, reply lost), "late" (in
        # flight at the venue when the read times out; processed only at land()), "504" (gateway: not processed),
        # "chunked" (processed, the body breaks), "garbage" (processed, a 200 with an unparseable body)
        self.faults: list[tuple[str, str, str]] = []
        self.in_flight: list = []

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
        if kind == "late":
            self.in_flight.append((request.method, u.path, parse_qs(u.query), request.body))
            raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=30.0)", request=request)
        self.log.append((request.method, u.path))
        if kind == "504":
            return _resp(request, 504, {})
        status, body = self._handle(request.method, u.path, parse_qs(u.query), request.body)
        if kind == "lost_reply":
            raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=30.0)", request=request)
        if kind == "chunked":
            raise requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead", request=request)
        if kind == "garbage":
            r = _resp(request, 200, None)
            r._content = b'{"id": '
            return r
        return _resp(request, status, body)

    def land(self):
        """The in-flight requests finally reach the venue's order book."""
        for method, path, query, raw in self.in_flight:
            self.log.append((method, path))
            self._handle(method, path, query, raw)
        self.in_flight = []

    def live(self):
        return [o for o in self.orders.values() if o["status"] in ("accepted", "new", "partially_filled")]

    def _handle(self, method, path, query, raw):
        if method == "POST" and path == "/v2/orders":
            body = json.loads(raw)
            if self.by_coid(body["client_order_id"]):
                return 422, DUP
            mleg = body.get("order_class") == "mleg"
            oid = str(uuid.uuid4())
            legs = [_leg(oid, leg) for leg in body.get("legs") or []] or None
            self.orders[oid] = {"legs": legs,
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
            return (200, {**o, "legs": None}) if o else (404, NOT_FOUND)   # Alpaca nests legs only on request
        if path.startswith("/v2/orders/"):
            o = self.orders.get(path.rsplit("/", 1)[1])
            if o is None:
                return 404, NOT_FOUND
            if method == "GET" and str((query.get("nested") or [""])[0]).lower() != "true":
                return 200, {**o, "legs": None}
            if method == "DELETE":
                if o["status"] in ("accepted", "new", "partially_filled"):
                    o["status"] = "canceled"
                return 204, None
            return 200, o
        if method == "GET" and path.startswith("/v2/positions/"):
            return 404, {"code": 40410000, "message": "position does not exist"}
        raise AssertionError(f"unexpected {method} {path}")


def _leg(parent, leg):
    return {"id": str(uuid.uuid4()), "client_order_id": f"{parent}-leg", "created_at": "2026-11-30T20:45:00Z",
            "updated_at": "2026-11-30T20:45:00Z", "submitted_at": "2026-11-30T20:45:00Z", "symbol": leg["symbol"],
            "asset_class": "us_option", "qty": "1", "filled_qty": "0", "order_type": "limit", "type": "limit",
            "side": leg["side"], "time_in_force": "day", "status": "accepted", "extended_hours": False,
            "order_class": "mleg", "asset_id": "22222222-2222-2222-2222-222222222222", "ratio_qty": "1"}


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
    monkeypatch.setattr(notify, "send", lambda *a, **k: v.pages.append((a, k)) or True)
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
    assert not fill.filled and not fill.unknown and "rejected" in fill.note and not fill.ended_with_fills


def test_a_404_right_after_a_timeout_is_outcome_unknown_not_not_placed(venue):
    """Delta review A: a 404 the instant a read times out is no proof — a slow venue may still place it."""
    venue.fault("POST", "/v2/orders", "late")
    fill = _buy(_broker())
    assert fill.filled and fill.pending and fill.unknown and fill.order_id == COID
    assert venue.pages == []                        # the caller pages it, once per position per ET day (round 3)
    venue.land()                                    # … and it does land
    assert _broker().order_status(COID)["state"] == "accepted"     # the next tick's lookup adopts it


def test_a_request_that_never_arrived_is_also_unknown(venue):
    venue.fault("POST", "/v2/orders", "drop")
    fill = _buy(_broker())
    assert fill.unknown and fill.pending and venue.orders == {}
    assert _methods(venue) == ["GET /orders:by_client_order_id"]


def test_lookup_failure_is_outcome_unknown_pending_under_the_client_order_id(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    fill = _buy(_broker())
    assert fill.filled and fill.pending and fill.unknown and fill.order_id == COID and COID in fill.note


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
    assert not fill.filled and not fill.unknown and "FAILED" in fill.note
    assert _methods(venue) == ["POST /orders"]      # a definite 4xx refusal: no lookup


@pytest.mark.parametrize("kind, n", [("504", 4), ("chunked", 1), ("garbage", 1)])
def test_anything_but_a_definite_refusal_is_looked_up(venue, kind, n):
    """A persisting 504 (alpaca-py's retries exhausted), a broken body, an unparseable 200: it may have been placed."""
    for _ in range(n):
        venue.fault("POST", "/v2/orders", kind)
    fill = _buy(_broker())
    assert _methods(venue)[-1] == "GET /orders:by_client_order_id"
    if kind == "504":                               # the gateway never passed it on: unknown, journalled pending
        assert fill.unknown and fill.pending
    else:                                           # processed: found and adopted
        assert fill.pending and not fill.unknown and fill.order_id == venue.by_coid(COID)["id"]


def test_a_request_that_cannot_be_built_is_a_plain_failure_without_lookup(venue, monkeypatch):
    import alpaca.trading.requests as areq

    def refuse(**kw):
        raise ValueError("bad request")             # building it fails before anything is sent

    monkeypatch.setattr(areq, "LimitOrderRequest", refuse)
    fill = _buy(_broker())
    assert not fill.filled and not fill.unknown and venue.log == []


def test_duplicate_detection_is_the_parsed_4xx_message_only():
    from alpaca.common.exceptions import APIError

    import broker as bm

    def api(status, body):
        resp = requests.Response()
        resp.status_code = status
        return APIError(json.dumps(body), requests.exceptions.HTTPError(response=resp))

    assert bm._duplicate_client_order_id(api(422, DUP))
    assert not bm._duplicate_client_order_id(api(500, DUP))                                   # not a 4xx
    assert not bm._duplicate_client_order_id(api(422, {"code": 1, "message": "client_order_id is too long"}))
    assert not bm._duplicate_client_order_id(api(422, {"code": 1, "message": "x", "detail": DUP["message"]}))
    assert not bm._duplicate_client_order_id(ValueError("client_order_id must be unique"))   # not an APIError
    assert bm._definite_refusal(api(403, {"code": 1, "message": "forbidden"}))
    assert not bm._definite_refusal(api(422, DUP)) and not bm._definite_refusal(api(504, {}))


def test_a_found_order_that_does_not_match_is_never_adopted_and_paged(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    orig = venue._handle

    def handle(method, path, query, raw):
        st, body = orig(method, path, query, raw)
        if method == "POST":
            body["qty"] = "7"                       # the venue holds a different quantity under this id
        return st, body

    venue._handle = handle
    fill = _buy(_broker())
    assert not fill.filled and not fill.unknown and "does not match" in fill.note
    assert venue.pages[-1][0][0] == "ORDER MISMATCH UNDER CLIENT_ORDER_ID" and venue.pages[-1][1] == {"priority": 1}


def test_a_found_order_in_an_unrecognised_state_is_unknown(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    orig = venue._handle
    def handle(method, path, query, raw):
        st, body = orig(method, path, query, raw)
        if method == "POST":
            body["status"] = "pending_review"        # a state this code does not know
        return st, body

    venue._handle = handle
    fill = _buy(_broker())
    assert fill.unknown


def test_the_mleg_twin(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    coid = "do-open-UUUU270716C00030000-2026-11-30"
    fill = _broker().submit_spread(long_symbol="UUUU270716C00030000", short_symbol="UUUU270716C00050000", qty=1,
                                   action="open", limit_price=1.0, client_order_id=coid)
    assert fill.filled and fill.pending and fill.order_id == venue.by_coid(coid)["id"] and not fill.unknown
    venue.fault("POST", "/v2/orders", "drop")
    coid2 = "do-close-UUUU270716C00030000-2026-11-30"
    again = _broker().submit_spread(long_symbol="UUUU270716C00030000", short_symbol="UUUU270716C00050000", qty=1,
                                    action="close", limit_price=1.0, client_order_id=coid2)
    assert again.unknown and again.order_id == coid2


def test_the_mleg_legs_are_compared(venue):
    venue.fault("POST", "/v2/orders", "lost_reply")
    orig = venue._handle

    def handle(method, path, query, raw):
        st, body = orig(method, path, query, raw)
        if method == "POST":
            body["legs"][1]["symbol"] = "UUUU270716C00060000"     # a different short leg under this id
        return st, body

    venue._handle = handle
    fill = _broker().submit_spread(long_symbol="UUUU270716C00030000", short_symbol="UUUU270716C00050000", qty=1,
                                   action="open", limit_price=1.0, client_order_id="do-open-UUUU-x")
    assert not fill.filled and not fill.unknown and "does not match" in fill.note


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


def test_l1_entry_late_landing_is_journalled_and_adopted(venue, convexity_db):
    """Delta review A2: on 03f501a this left a live buy at the venue with only an `error` row."""
    b = _broker()
    venue.fault("POST", "/v2/orders", "late")
    assert _l1(convexity_db, b).opened == 1
    (row,) = _rows(convexity_db)
    assert row["status"] == "pending" and row["order_id"].startswith("do-open-FCX")
    rat = json.loads(convexity_db.execute("SELECT rationale FROM convexity_positions").fetchone()[0])
    assert rat["unknown_submit"]["ref"] == row["order_id"] and rat["unknown_submit"]["at"].startswith("2026-01-02T")
    venue.land()
    venue.set(row["order_id"], status="filled", filled_qty="1", filled_avg_price="1.0")
    _tick(convexity_db, b, "2026-01-02T15:55:00-05:00")
    assert _rows(convexity_db)[0]["status"] == "open" and len(venue.orders) == 1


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


def test_l1_entry_unknown_that_never_arrived_ends_only_after_the_grace(venue, convexity_db):
    b = _broker()
    venue.fault("POST", "/v2/orders", "drop")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    assert _l1(convexity_db, b).opened == 1 and venue.orders == {}
    _tick(convexity_db, b, "2026-01-02T15:48:00-05:00")      # 3 min after the submit: a slow venue may yet place it
    assert _rows(convexity_db)[0]["status"] == "pending"
    _tick(convexity_db, b, "2026-01-02T15:55:00-05:00")
    (row,) = _rows(convexity_db)
    assert row["status"] == "cancelled" and row["exit_reason"] == "order_not_found"


def test_an_unknown_row_is_re_paged_once_per_et_day(venue, convexity_db):
    b = _broker()
    venue.fault("POST", "/v2/orders", "drop")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    _l1(convexity_db, b)
    n0 = len(venue.pages)
    for hhmm in ("10:00", "10:30", "11:00"):                 # unreadable every tick of Monday
        venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
        _tick(convexity_db, b, f"2026-01-05T{hhmm}:05-05:00", market_open=False, entries_ok=False)
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    _tick(convexity_db, b, "2026-01-06T10:00:05-05:00", market_open=False, entries_ok=False)
    titles = [p[0][0] for p in venue.pages[n0:]]
    assert titles == ["ORDER OUTCOME UNKNOWN", "ORDER OUTCOME UNKNOWN"]   # Monday once, Tuesday once


def test_not_found_never_ends_a_row_placed_on_the_other_venue(venue, convexity_db):
    b = _broker()                                             # the paper venue
    venue.fault("POST", "/v2/orders", "drop")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    _l1(convexity_db, b)
    rid = convexity_db.execute("INSERT INTO runs (started_at, mode) VALUES ('2026-01-02T20:45:00+00:00', 'LIVE')"
                               ).lastrowid
    convexity_db.execute("UPDATE convexity_positions SET run_id = ?", (rid,))
    convexity_db.commit()
    _tick(convexity_db, b, "2026-01-02T16:30:00-05:00", market_open=False, entries_ok=False)
    assert _rows(convexity_db)[0]["status"] == "pending"
    assert any(p[0][0] == "ORDER ON ANOTHER VENUE" for p in venue.pages)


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


def test_carry_attempt_never_arrived_is_retried_after_the_next_lookup(venue, convexity_db):
    b = _broker()
    intent = _carried(convexity_db, b, venue)
    venue.fault("POST", "/v2/orders", "drop")
    _tick(convexity_db, b, "2026-01-05T13:00:05-05:00")
    assert next(r for r in _rows(convexity_db) if r["id"] == intent["id"])["status"] == "carried"
    assert [r["order_id"][:6] for r in _rows(convexity_db) if r["status"] == "pending"] == ["do-ope"]
    _tick(convexity_db, b, "2026-01-05T13:30:05-05:00")      # not found 30 min on → ended; the carry places again
    assert len(venue.live()) == 1
    live_rows = [r for r in _rows(convexity_db) if r["status"] == "pending"]
    assert len(live_rows) == 1


def test_carry_late_landing_never_leaves_two_live_orders(venue, convexity_db):
    """Delta review A3: on 03f501a the carry placed its next step under a new coid → two live buys, one row."""
    b = _broker()
    _carried(convexity_db, b, venue)
    venue.fault("POST", "/v2/orders", "drop")
    _tick(convexity_db, b, "2026-01-05T12:00:05-05:00")
    venue.fault("POST", "/v2/orders", "late")
    _tick(convexity_db, b, "2026-01-05T12:30:05-05:00")
    venue.land()
    _tick(convexity_db, b, "2026-01-05T13:00:05-05:00")
    live = venue.live()
    rows = [r for r in _rows(convexity_db) if r["status"] == "pending"]
    assert len(live) == 1 and len(rows) == 1
    ref = rows[0]["order_id"]
    assert ref in (live[0]["id"], live[0]["client_order_id"])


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


# ── B: a duplicate refusal never adopts an order this journal already settled ───────────────────────────────

C = "AG270716P00009000"
MCFG = {"convexity_exits": {"profit_take_multiple": 2.0, "time_stop_dte": 21, "min_close_bid": 0.05}}


def _open_position(conn, contracts=10):
    import state

    return state.record_convexity_position(
        conn, run_id=None, opened_at="2026-11-02T20:45:00+00:00", theme="silver", symbol="AG", direction="bearish",
        structure_kind="P", contract_symbol=C, expiry="2027-07-16", strike=9.0, dte=250, moneyness=0.2,
        contracts=contracts, entry_premium_per_contract=20.0, total_premium=20.0 * contracts, status="open",
        order_id="11111111-1111-1111-1111-111111111111", rationale={})


def _mon(conn, b, et):
    import monitor
    from convexity_data import StaticQuoteProvider

    qp = StaticQuoteProvider({C: 0.50}, {C: 0.50})      # 0.50 vs entry 0.20 → the 2x profit-take fires
    return monitor.monitor_positions(conn=conn, clock=_clock(et), quote_provider=qp, config=MCFG, broker=b,
                                     dry_run=False)


def _booked_sold(conn, pid):
    r = conn.execute("SELECT status, contracts, rationale FROM convexity_positions WHERE id = ?", (pid,)).fetchone()
    parts = json.loads(r["rationale"]).get("partial_closes", [])
    return r, parts, sum(p["qty"] for p in parts) + (int(r["contracts"]) if r["status"] == "closed" else 0)


def _venue_sold(v):
    return sum(int(float(o["filled_qty"])) for o in v.orders.values())


def test_B_a_part_filled_then_cancelled_close_is_never_rebooked(venue, convexity_db):
    """Delta review B (the reviewer's repro through the monitor). On 03f501a the duplicate refusal of the same-day
    re-fire was looked up and the old, ended order adopted: 4 sold contracts booked 3x and the row closed while the
    venue still held 6. Now the 4 are booked once, recorded under the VENUE id, and the retry is a fresh close attempt
    with its own id (round 3) selling the 6 the venue still holds."""
    conn, b = convexity_db, _broker()
    pid = _open_position(conn)
    _mon(conn, b, "2026-11-30T10:00:05-05:00")                   # sell 10 @ 0.50 → resting
    (o1,) = venue.orders.values()
    o1.update(status="canceled", filled_qty="4", filled_avg_price="0.5")   # 4 fill, then the order is cancelled
    for hhmm in ("10:30", "11:00", "11:30"):
        _mon(conn, b, f"2026-11-30T{hhmm}:05-05:00")
    r, parts, booked = _booked_sold(conn, pid)
    assert [(p["qty"], p["order_id"]) for p in parts] == [(4, o1["id"])]
    assert r["status"] == "closing" and r["contracts"] == 6 and booked == _venue_sold(venue) == 4
    (o2,) = [o for o in venue.orders.values() if o["id"] != o1["id"]]
    assert o2["client_order_id"].endswith("-a1") and float(o2["qty"]) == 6


@pytest.mark.parametrize("bad_ticks", [1, 2])
def test_R1_an_unknown_close_retry_never_resolves_to_the_settled_attempt(venue, convexity_db, bad_ticks):
    """Round 3 item 1 (the reviewer's repro): the retry after a part-filled-then-cancelled close is lost (POST and
    lookup time out) on one or two ticks. On b684a2c its row, keyed by the REUSED client order id, resolved to the
    settled first attempt and re-booked its fills (8 of 10 sold on one bad tick; the row closed, +$300, on two).
    Each attempt now has its own id, so the journal never books more than the venue sold."""
    conn, b = convexity_db, _broker()
    pid = _open_position(conn)
    _mon(conn, b, "2026-11-30T10:00:05-05:00")
    (o1,) = venue.orders.values()
    o1.update(status="canceled", filled_qty="4", filled_avg_price="0.5")
    for i, hhmm in enumerate(("10:30", "11:00", "11:30", "12:00")):
        orig = venue.send
        if i < bad_ticks:          # this tick's retry: its POST and its lookup both time out (the reconcile read works)
            armed = {"post": False}

            def send(request, timeout, _orig=orig, _a=armed):
                if request.method == "POST":
                    _a["post"] = True
                    raise requests.exceptions.ReadTimeout("Read timed out.", request=request)
                if _a["post"] and request.method == "GET" and ":by_client_order_id" in request.url:
                    _a["post"] = False
                    raise requests.exceptions.ReadTimeout("Read timed out.", request=request)
                return _orig(request, timeout)

            venue.send = send
        _mon(conn, b, f"2026-11-30T{hhmm}:05-05:00")
        venue.send = orig
        r, parts, booked = _booked_sold(conn, pid)
        assert booked <= _venue_sold(venue) == 4, (hhmm, booked)
    assert r["status"] in ("open", "closing") and int(r["contracts"]) + booked == 10


def test_an_adopted_order_the_journal_already_holds_is_refused(venue, convexity_db):
    """A live order found by client_order_id whose venue id a journal row already references is never booked again."""
    import broker as bm

    b = _broker()
    first = _buy(b)                                              # resting at the venue
    _open_position(convexity_db)
    convexity_db.execute("UPDATE convexity_positions SET order_id = ?", (first.order_id,))
    convexity_db.commit()
    again = _buy(b)                                              # a re-fire: refused as a duplicate → looked up
    assert again.filled and again.found_order_id == first.order_id
    guarded = bm.guard_found_order(convexity_db, again, what=C)
    assert not guarded.filled and "already in this journal" in guarded.note


def test_an_ended_order_with_fills_the_journal_lacks_is_paged(venue, convexity_db):
    import broker as bm

    venue.fault("POST", "/v2/orders", "lost_reply")
    orig = venue._handle

    def handle(method, path, query, raw):
        st, body = orig(method, path, query, raw)
        if method == "POST":
            body.update(status="canceled", filled_qty="1", filled_avg_price="0.9")
        return st, body

    venue._handle = handle
    fill = bm.guard_found_order(convexity_db, _buy(_broker()), what=C)
    assert not fill.filled and not fill.unknown
    assert venue.pages[-1][0][0] == "ORDER ENDED WITH FILLS NOT IN THE JOURNAL" and venue.pages[-1][1] == {"priority": 1}


def test_the_smoke_and_drill_scripts_treat_not_found_as_terminal():
    """A submit of unknown outcome is referenced by its client_order_id; `not_found` ends it in the operator scripts."""
    root = Path(__file__).resolve().parents[1]
    smoke = (root / "scripts" / "smoke_order_roundtrip.py").read_text()
    drill = (root / "scripts" / "drill_exit_paths.py").read_text()
    assert smoke.count('("canceled", "cancelled", "expired", "rejected", "not_found")') == 2
    assert 'TERMINAL = ("filled", "canceled", "cancelled", "expired", "rejected", "not_found")' in drill


def test_cancel_and_settle_believes_not_found_only_after_the_grace(convexity_db):
    from datetime import timedelta

    class Gone:
        def cancel_order(self, oid):
            pass

        def order_status(self, oid):
            return {"state": "not_found", "filled_qty": 0}

    now = datetime(2026, 1, 5, 18, 0, tzinfo=UTC)
    young = {"opened_at": "2025-12-01T00:00:00+00:00",
             "rationale": json.dumps({"unknown_submit": {"ref": COID, "at": (now - timedelta(minutes=2)).isoformat()}})}
    old = {**young, "rationale": json.dumps({"unknown_submit": {"ref": COID,
                                                                "at": (now - timedelta(minutes=6)).isoformat()}})}
    assert carry.cancel_and_settle(Gone(), COID, pos=young, now=now, conn=convexity_db) is None
    assert carry.cancel_and_settle(Gone(), COID, pos=old, now=now, conn=convexity_db) == {"state": "canceled"}
    assert carry.cancel_and_settle(Gone(), COID) is None          # no row to date it: never believed


def test_an_unknown_close_is_dated_and_ends_only_after_the_grace(venue, convexity_db):
    """A close's row was opened long ago: the grace runs from the close's own submit (rationale.unknown_submit)."""
    conn, b = convexity_db, _broker()
    pid = _open_position(conn)
    venue.fault("POST", "/v2/orders", "drop")
    venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
    _mon(conn, b, "2026-11-30T10:00:05-05:00")
    r = conn.execute("SELECT status, close_order_id, rationale FROM convexity_positions WHERE id=?", (pid,)).fetchone()
    assert r["status"] == "closing" and r["close_order_id"].startswith("do-close-")
    assert json.loads(r["rationale"])["unknown_submit"]["ref"] == r["close_order_id"]
    _mon(conn, b, "2026-11-30T10:03:05-05:00")                   # 404, 3 min after the submit: not yet believed
    assert conn.execute("SELECT status FROM convexity_positions WHERE id=?", (pid,)).fetchone()[0] == "closing"
    _mon(conn, b, "2026-11-30T10:30:05-05:00")                   # still absent 30 min on: ended → reopened, re-fired
    assert len(venue.orders) == 1                                # the re-fire under the same coid now landed once


def test_a_close_never_adopts_a_live_order_another_row_already_holds(venue, convexity_db):
    """The monitor runs guard_found_order: a same-day re-fire refused as a duplicate whose live order is already a
    journal row's close order is CLOSE REFUSED, never a second 'closing' on it."""
    import state

    conn, b = convexity_db, _broker()
    held = b.submit_paper(contract_symbol=C, qty=10, side="sell", limit_price=0.5,
                          client_order_id="do-close-AG270716P00009000-2026-11-30")   # live at the venue
    other = _open_position(conn)
    state.begin_close_convexity_position(conn, other, close_order_id=held.order_id, reason="profit_take",
                                         as_of="2026-11-30T14:00:00+00:00")
    pid = _open_position(conn)
    _mon(conn, b, "2026-11-30T10:00:05-05:00")
    r = conn.execute("SELECT status, close_order_id FROM convexity_positions WHERE id=?", (pid,)).fetchone()
    assert r["status"] == "open" and r["close_order_id"] is None
    assert any(p[0][0] == "CLOSE REFUSED" for p in venue.pages)


def test_order_id_referenced_sees_partial_closes_and_carry_intents(convexity_db):
    import state

    pid = _open_position(convexity_db)
    assert not state.order_id_referenced(convexity_db, "aaaa-1")
    convexity_db.execute("UPDATE convexity_positions SET rationale = ? WHERE id = ?",
                         (json.dumps({"partial_closes": [{"qty": 4, "order_id": "aaaa-1"}],
                                      "carry_intent": {"l1_order_id": "bbbb-2"}}), pid))
    convexity_db.commit()
    assert state.order_id_referenced(convexity_db, "aaaa-1") and state.order_id_referenced(convexity_db, "bbbb-2")
    assert not state.order_id_referenced(convexity_db, "aaaa")      # a whole id, never a prefix


# ── the guard and the dating at every caller (stub brokers return what the Alpaca broker would) ─────────────

def _found(order_id, **kw):
    from broker import Fill

    return Fill(True, 1.0, 1, f"found {order_id}", order_id=order_id, pending=True, found_order_id=order_id, **kw)


def test_the_l1_entry_runs_the_guard(venue, convexity_db):
    from broker import PaperBroker

    held = _open_position(convexity_db)                           # AG: a row already holding venue order "v-1"
    convexity_db.execute("UPDATE convexity_positions SET order_id = 'v-1' WHERE id = ?", (held,))
    convexity_db.commit()

    class Stub(PaperBroker):
        def submit_paper(self, **kw):
            return _found("v-1")

    res = _l1(convexity_db, Stub(100_000.0))
    assert res.opened == 0 and _last_decision(convexity_db) == "veto-fill"


def _vertical(conn, monkeypatch):
    from tests.test_vertical_order_path import OverCapProvider, _cycle, _no_kill, _on

    _no_kill(monkeypatch)
    p = OverCapProvider()
    _cycle(conn, _on(), provider=p)
    (row,) = conn.execute("SELECT * FROM convexity_positions").fetchall()
    assert row["short_contract_symbol"]
    return row, p, _on()


def _late_tick(conn, p, cfg, b):
    import monitor
    from tests.test_vertical_order_path import EXP

    late = FixedClock(datetime.combine(EXP - timedelta(days=10), datetime.min.time(), UTC))   # the time stop fires
    monitor.monitor_positions(conn=conn, clock=late, quote_provider=p, config=cfg, broker=b, dry_run=False)


def test_the_vertical_close_runs_the_guard(venue, convexity_db, monkeypatch):
    from broker import PaperBroker

    row, p, cfg = _vertical(convexity_db, monkeypatch)
    other = _open_position(convexity_db)
    convexity_db.execute("UPDATE convexity_positions SET close_order_id = 'v-2' WHERE id = ?", (other,))
    convexity_db.commit()

    class Stub(PaperBroker):
        def submit_spread(self, **kw):
            return _found("v-2")

    _late_tick(convexity_db, p, cfg, Stub(100_000.0))
    r = convexity_db.execute("SELECT status FROM convexity_positions WHERE id = ?", (row["id"],)).fetchone()
    assert r["status"] == "open" and any(x[0][0] == "VERTICAL CLOSE REFUSED" for x in venue.pages)


def test_an_unknown_vertical_close_is_dated(venue, convexity_db, monkeypatch):
    from broker import Fill, PaperBroker

    row, p, cfg = _vertical(convexity_db, monkeypatch)

    class Stub(PaperBroker):
        def submit_spread(self, **kw):
            return Fill(True, 7.8, 1, "unknown", order_id=kw["client_order_id"], pending=True, unknown=True)

    _late_tick(convexity_db, p, cfg, Stub(100_000.0))
    r = convexity_db.execute("SELECT status, close_order_id, rationale FROM convexity_positions WHERE id = ?",
                             (row["id"],)).fetchone()
    assert r["status"] == "closing" and json.loads(r["rationale"])["unknown_submit"]["ref"] == r["close_order_id"]


# ── round 3 ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_each_close_attempt_has_its_own_client_order_id(convexity_db):
    import state
    from broker import make_client_order_id

    pid = _open_position(convexity_db)
    row = lambda: convexity_db.execute("SELECT * FROM convexity_positions WHERE id=?", (pid,)).fetchone()  # noqa: E731
    ids = []
    for _ in range(3):
        ids.append(make_client_order_id("close", C, "2026-11-30", attempt=state.close_attempts(row())))
        state.begin_close_convexity_position(convexity_db, pid, close_order_id=ids[-1], reason="x", as_of="t")
        state.revert_closing_to_open(convexity_db, pid, reason="close_canceled")
    assert ids == ["do-close-AG270716P00009000-2026-11-30", "do-close-AG270716P00009000-2026-11-30-a1",
                   "do-close-AG270716P00009000-2026-11-30-a2"]


def test_a_resolved_client_order_id_is_re_keyed_to_the_venue_id(venue, convexity_db):
    b = _broker()
    venue.fault("POST", "/v2/orders", "late")
    _l1(convexity_db, b)
    venue.land()
    (o,) = venue.orders.values()
    o.update(status="filled", filled_qty=o["qty"], filled_avg_price="1.0")
    _tick(convexity_db, b, "2026-01-02T15:55:00-05:00", market_open=False, entries_ok=False)
    row = convexity_db.execute("SELECT status, order_id FROM convexity_positions").fetchone()
    assert row["status"] == "open" and row["order_id"] == o["id"]


def test_a_client_order_id_resolving_to_a_journalled_order_is_never_booked(venue, convexity_db):
    """Defence in depth: whatever led a row's client order id to an order the journal already holds (here: this row's
    own partial close), the reconcile reverts it and pages instead of booking it again."""
    import state

    conn, b = convexity_db, _broker()
    pid = _open_position(conn)
    held = b.submit_paper(contract_symbol=C, qty=10, side="sell", limit_price=0.5, client_order_id="do-close-X")
    venue.set("do-close-X", status="canceled", filled_qty="4", filled_avg_price="0.5")
    state.begin_close_convexity_position(conn, pid, close_order_id=held.order_id, reason="r", as_of="t")
    _mon(conn, b, "2026-11-30T10:30:05-05:00")                   # books the 4 under the venue id, reopens 6
    state.begin_close_convexity_position(conn, pid, close_order_id="do-close-X", reason="r", as_of="t")
    _mon(conn, b, "2026-11-30T11:00:05-05:00")
    r, parts, booked = _booked_sold(conn, pid)
    assert booked == 4 and len(parts) == 1 and r["status"] in ("open", "closing")
    assert any(p[0][0] == "ORDER ALREADY IN THE JOURNAL" for p in venue.pages)


def test_the_grace_runs_from_the_send_not_the_cycle_start(venue, convexity_db):
    """Round 3 item 2 (the reviewer's repro): a slow L1 sends at 15:59:20; the 16:00:01 L2 must not drop it."""
    conn, b = convexity_db, _broker()
    clock = _clock("2026-01-02T15:50:00-05:00")

    class SlowProvider(SyntheticChainProvider):
        def chain(self, symbol):            # 9 min 20 s of slow reads before the submit
            clock.advance(560)
            return super().chain(symbol)

    venue.fault("POST", "/v2/orders", "late")
    paper_loop.run_paper_cycle(config=CFG, conn=conn, clock=clock, provider=SlowProvider(as_of=clock.now().date()),
                               broker=b, themes=[Theme("copper", "FCX", "bullish", "cheap")], run_id=None)
    stamp = json.loads(conn.execute("SELECT rationale FROM convexity_positions").fetchone()[0])["unknown_submit"]["at"]
    assert datetime.fromisoformat(stamp) == clock.now()
    _tick(conn, b, "2026-01-02T16:00:01-05:00", market_open=False, entries_ok=False)
    assert _rows(conn)[0]["status"] == "pending"
    venue.land()
    _tick(conn, b, "2026-01-02T16:30:01-05:00", market_open=False, entries_ok=False)
    assert _rows(conn)[0]["status"] == "carried" and venue.live() == []   # found, cancelled unfilled, carried


def _lost_vertical(venue, nested_legs=True):
    venue.fault("POST", "/v2/orders", "lost_reply")
    if not nested_legs:
        orig = venue._handle
        venue._handle = lambda m, p, q, r: (lambda res: (res[0], {**res[1], "legs": None}) if isinstance(res[1], dict)
                                            and "legs" in res[1] else res)(orig(m, p, q, r))
    coid = "do-open-UUUU270716C00030000-2026-11-30"
    return coid, _broker().submit_spread(long_symbol="UUUU270716C00030000", short_symbol="UUUU270716C00050000", qty=1,
                                         action="open", limit_price=1.0, client_order_id=coid)


def test_a_vertical_found_by_client_order_id_is_re_read_nested_and_adopted(venue):
    """Round 3 item 3: a by-client-id read returns `legs: null`; the nested re-read by venue id compares the legs."""
    coid, fill = _lost_vertical(venue)
    vid = venue.by_coid(coid)["id"]
    assert fill.filled and fill.pending and not fill.unknown and fill.order_id == vid
    assert ("GET", f"/v2/orders/{vid}") in venue.log


def test_a_vertical_whose_legs_cannot_be_read_is_unknown_under_its_venue_id(venue):
    coid, fill = _lost_vertical(venue, nested_legs=False)
    vid = venue.by_coid(coid)["id"]
    assert fill.unknown and fill.pending and fill.order_id == vid and fill.found_order_id == vid
    assert "ORDER MISMATCH UNDER CLIENT_ORDER_ID" not in [p[0][0] for p in venue.pages]


def test_a_persistent_503_on_a_close_pages_once_a_day(venue, convexity_db):
    """Round 3 nit (the reviewer's R4): every tick's close attempt is unknown under a 503; one page per ET day."""
    conn, b = convexity_db, _broker()
    _open_position(conn)
    orig = venue._handle
    venue._handle = lambda m, p, q, r: (503, {"message": "service unavailable"}) if m == "POST" else orig(m, p, q, r)
    for hhmm in ("10:00", "10:30", "11:00", "11:30", "12:00"):
        _mon(conn, b, f"2026-11-30T{hhmm}:05-05:00")
    assert [p[0][0] for p in venue.pages].count("ORDER OUTCOME UNKNOWN") == 1
    assert "CLOSE ENDED BY VENUE — retrying" not in [p[0][0] for p in venue.pages]   # never received ≠ ended
    _mon(conn, b, "2026-12-01T10:00:05-05:00")
    assert [p[0][0] for p in venue.pages].count("ORDER OUTCOME UNKNOWN") == 2


def test_cancel_and_settle_never_ends_a_row_of_the_other_venue(convexity_db):
    rid = convexity_db.execute("INSERT INTO runs (started_at, mode) VALUES ('2026-01-02T20:45:00+00:00', 'LIVE')"
                               ).lastrowid

    class PaperGone:
        _paper = True

        def cancel_order(self, oid):
            pass

        def order_status(self, oid):
            return {"state": "not_found", "filled_qty": 0}

    pos = {"run_id": rid, "opened_at": "2025-12-01T00:00:00+00:00", "rationale": "{}"}
    now = datetime(2026, 1, 5, 18, 0, tzinfo=UTC)
    assert carry.cancel_and_settle(PaperGone(), COID, pos=pos, now=now, conn=convexity_db) is None
    assert carry.cancel_and_settle(PaperGone(), COID, pos={**pos, "run_id": None}, now=now,
                                   conn=convexity_db) == {"state": "canceled"}


def test_the_vertical_close_carries_its_attempt_number(venue, convexity_db, monkeypatch):
    from broker import PaperBroker

    row, p, cfg = _vertical(convexity_db, monkeypatch)
    convexity_db.execute("UPDATE convexity_positions SET rationale = json_set(rationale, '$.close_attempts', 2)")
    convexity_db.commit()
    sent = []

    class Stub(PaperBroker):
        def submit_spread(self, **kw):
            sent.append(kw["client_order_id"])
            return super().submit_spread(**kw)

    _late_tick(convexity_db, p, cfg, Stub(100_000.0))
    assert len(sent) == 1 and sent[0].endswith("-a2")


def test_an_unknown_close_is_dated_when_the_submit_returned(venue, convexity_db):
    from broker import Fill, PaperBroker

    conn = convexity_db
    pid = _open_position(conn)
    clock = _clock("2026-11-30T10:00:05-05:00")

    class Slow(PaperBroker):          # the send takes 40 s and its outcome is unknown
        _paper = True

        def submit_paper(self, **kw):
            clock.advance(40)
            return Fill(True, 0.5, kw["qty"], "unknown", order_id=kw["client_order_id"], pending=True, unknown=True)

    import monitor
    from convexity_data import StaticQuoteProvider

    monitor.monitor_positions(conn=conn, clock=clock, quote_provider=StaticQuoteProvider({C: 0.5}, {C: 0.5}),
                              config=MCFG, broker=Slow(100_000.0), dry_run=False)
    rat = json.loads(conn.execute("SELECT rationale FROM convexity_positions WHERE id=?", (pid,)).fetchone()[0])
    assert datetime.fromisoformat(rat["unknown_submit"]["at"]) == clock.now()


def test_a_degraded_venue_pages_a_carry_once_a_day_not_per_attempt(venue, convexity_db):
    b = _broker()
    _carried(convexity_db, b, venue)
    n0 = len(venue.pages)
    for hhmm in ("12:00", "12:30", "13:00"):         # each tick: the attempt's POST and its lookup are lost
        venue.fault("POST", "/v2/orders", "drop")
        venue.fault("GET", "/v2/orders:by_client_order_id", "drop")
        _tick(convexity_db, b, f"2026-01-05T{hhmm}:05-05:00")
    attempts = [r for r in _rows(convexity_db) if r["order_id"] and r["order_id"].startswith("do-open-FCX")]
    assert len(attempts) >= 2
    assert [p[0][0] for p in venue.pages[n0:]].count("ORDER OUTCOME UNKNOWN") == 1


def test_a_close_the_venue_keeps_ending_is_paged_once_a_day(venue, convexity_db):
    """Round 4: a close the venue accepts and then ends is reverted and re-sent (fresh id) every tick; on main the
    same-day retry was refused and paged CLOSE REFUSED. Now the end itself is paged, once per position per ET day."""
    conn, b = convexity_db, _broker()
    pid = _open_position(conn)
    for hhmm in ("10:00", "10:30", "11:00", "11:30"):
        _mon(conn, b, f"2026-11-30T{hhmm}:05-05:00")
        for o in venue.orders.values():
            if o["status"] == "accepted":
                o["status"] = "rejected"                          # the venue accepts, then ends every close
    titles = [p[0][0] for p in venue.pages]
    assert titles.count("CLOSE ENDED BY VENUE — retrying") == 1 and len(venue.orders) == 4
    msg = next(p[0][1] for p in venue.pages if p[0][0] == "CLOSE ENDED BY VENUE — retrying")
    assert "rejected" in msg and "(attempt 1)" in msg and "KILL" in msg
    _mon(conn, b, "2026-12-01T10:00:05-05:00")
    assert [p[0][0] for p in venue.pages].count("CLOSE ENDED BY VENUE — retrying") == 2
    assert pid
