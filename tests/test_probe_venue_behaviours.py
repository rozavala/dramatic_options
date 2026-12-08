"""#557: the paper venue-behaviour probe (scripts/probe_venue_behaviours.py), offline.

The probe places paper orders, so its guards are pinned here: no ``--send`` → no submit and no cancel; a live key, a
live gate, a universe/reserved/restricted name, a held contract, a missing ``--out`` → refused before anything is
placed. Each send runs against a fake paper venue behind the real ``AlpacaPaperBroker`` (alpaca's ``TradingClient``
patched), and everything it placed must be cancelled and confirmed terminal in the ``finally`` — or named OPEN.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from alpaca.common.enums import BaseURL
from alpaca.common.exceptions import APIError
from alpaca.trading.enums import OrderClass, OrderSide, OrderStatus

import risk
from clock import FixedClock
from convexity_data import StaticQuoteProvider

REPO = Path(__file__).resolve().parents[1]
_p = REPO / "scripts" / "probe_venue_behaviours.py"
_spec = importlib.util.spec_from_file_location("probe_venue_behaviours", _p)
probe = importlib.util.module_from_spec(_spec)
sys.modules["probe_venue_behaviours"] = probe
_spec.loader.exec_module(probe)

C = "IWM270115C00300000"           # not a universe name
L, S = "IWM270115C00290000", "IWM270115C00310000"
NOW = datetime(2026, 12, 15, 15, 10, tzinfo=UTC)        # Tue 10:10 ET
BASE_CONFIG = {**json.loads((REPO / "config.json").read_text()),
               "safety": {"paper": True, "live_trading_enabled": False, "dry_run": True}}
LIVE_VARS = ("ALPACA_LIVE_KEY_ID", "ALPACA_LIVE_SECRET_KEY", "LIVE_TRADING_ENABLED", "PAPER", "KILL", "DRAMATIC_DB")
DUP_BODY = '{"code":40010001,"message":"client_order_id must be unique"}'


def api_error(status: int, body: str) -> APIError:
    return APIError(body, SimpleNamespace(response=SimpleNamespace(status_code=status), request=None))


class FakeVenue:
    """Alpaca's TradingClient surface, as the paper venue is assumed to behave (#557): a duplicate client id is a 422
    with the unique-id message, an absent one a 404, legs only on a nested by-id read. Knobs flip each assumption."""

    def __init__(self):
        self._base_url = BaseURL.TRADING_PAPER
        self.orders: dict[str, dict] = {}
        self.by_coid: dict[str, str] = {}
        self.submits, self.cancels, self.positions = [], [], {}
        self.accept_duplicates = False
        self.refuse_mleg = False
        self.stuck_cancel = False        # a cancel the venue ignores
        self.raise_on_nested = None      # an exception the nested read raises

    def submit_order(self, req):
        self.submits.append(req)
        coid = req.client_order_id
        if coid in self.by_coid and not self.accept_duplicates:
            raise api_error(422, DUP_BODY)
        mleg = req.order_class == OrderClass.MLEG
        if mleg and self.refuse_mleg:
            raise api_error(403, '{"code":40310000,"message":"account not eligible to trade multi-leg options"}')
        oid = str(uuid.uuid4())
        self.orders[oid] = {"req": req, "status": OrderStatus.NEW, "mleg": mleg}
        self.by_coid[coid] = oid
        return self._order(oid, nested=False)

    def _order(self, oid, *, nested):
        o = self.orders[oid]
        req = o["req"]
        legs = None
        if o["mleg"] and nested:
            legs = [SimpleNamespace(symbol=lg.symbol, side=lg.side, position_intent=lg.position_intent,
                                    ratio_qty=str(lg.ratio_qty), status=o["status"]) for lg in req.legs]
        return SimpleNamespace(id=oid, client_order_id=req.client_order_id, symbol=None if o["mleg"] else req.symbol,
                               side=None if o["mleg"] else OrderSide.BUY, qty=str(req.qty), status=o["status"],
                               filled_qty="0", filled_avg_price=None,
                               order_class=OrderClass.MLEG if o["mleg"] else OrderClass.SIMPLE, legs=legs)

    def get_order_by_client_id(self, coid):
        if coid not in self.by_coid:
            raise api_error(404, '{"code":40410000,"message":"order not found for ' + coid + '"}')
        return self._order(self.by_coid[coid], nested=False)

    def get_order_by_id(self, oid, filter=None):
        if self.raise_on_nested is not None and filter is not None:
            raise self.raise_on_nested
        return self._order(oid, nested=bool(filter is not None and filter.nested))

    def cancel_order_by_id(self, oid):
        self.cancels.append(oid)
        if not self.stuck_cancel and self.orders[oid]["status"] == OrderStatus.NEW:
            self.orders[oid]["status"] = OrderStatus.CANCELED

    def get_open_position(self, symbol):
        q = self.positions.get(symbol, 0)
        if not q:
            raise api_error(404, '{"code":40410000,"message":"position does not exist"}')
        return SimpleNamespace(qty=str(q))

    def open_orders(self):
        return [oid for oid, o in self.orders.items() if o["status"] not in (OrderStatus.CANCELED, OrderStatus.FILLED)]


class FakeMarket:
    def __init__(self, quotes, clock):
        self._q, self.clock = quotes, clock

    def quotes(self):
        return StaticQuoteProvider({s: (b + a) / 2 for s, (b, a) in self._q.items()},
                                   bids={s: b for s, (b, _) in self._q.items()})


@pytest.fixture
def env(monkeypatch, tmp_path):
    for k in LIVE_VARS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(risk, "KILL_FILE", tmp_path / "KILL")
    venue = FakeVenue()
    import alpaca.trading.client as tc
    monkeypatch.setattr(tc, "TradingClient", lambda *a, **k: venue)
    clock = FixedClock(NOW, market_open=True)
    market = FakeMarket({C: (0.40, 0.45), L: (1.10, 1.20), S: (0.50, 0.55)}, clock)
    record = tmp_path / "record.md"

    def run(*argv, config=None, out=True):
        extra = ["--poll-s", "1"] + (["--out", str(record)] if out else [])
        return probe.main([*argv, *extra], config=copy.deepcopy(config or BASE_CONFIG), market=market,
                          credentials=("k", "s"), sleep=lambda s: None)
    return SimpleNamespace(venue=venue, market=market, clock=clock, run=run, record=record, tmp=tmp_path)


def _text(env) -> str:
    return env.record.read_text()


# ── plan mode ────────────────────────────────────────────────────────────────────────────────────

def test_plan_mode_places_nothing_and_classifies_the_404(env):
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S) == 0
    assert env.venue.submits == [] and env.venue.cancels == []
    t = _text(env)
    assert "PLAN: nothing sent" in t and "re-run with --send" in t
    assert "· A · 404 for an absent client_order_id (read only)" in t and "status_code 404" in t
    assert "broker._not_found(e) → True" in t and "'state': 'not_found'" in t
    assert "behaviour 2 (404 for an absent client_order_id): CONFIRMED" in t
    assert "cleanup" not in t                              # nothing sent, nothing to clean


def test_plan_mode_records_a_404_that_differs(env, monkeypatch):
    monkeypatch.setattr(env.venue, "get_order_by_client_id",
                        lambda coid: (_ for _ in ()).throw(api_error(400, '{"code":1,"message":"bad id"}')))
    assert env.run("--contract", C) == 3
    assert "behaviour 2 (404 for an absent client_order_id): DIFFERS: status 400" in _text(env)


# ── refusals: each exits 2 and places nothing, and is recorded ───────────────────────────────────

@pytest.mark.parametrize("var,value", [("ALPACA_LIVE_KEY_ID", "x"), ("LIVE_TRADING_ENABLED", "true"),
                                       ("PAPER", "false")])
def test_live_environment_refuses(env, monkeypatch, var, value):
    monkeypatch.setenv(var, value)
    assert env.run("--contract", C, "--send") == 2
    assert env.venue.submits == [] and "REFUSED" in _text(env)


def test_config_not_paper_refuses(env):
    cfg = {**BASE_CONFIG, "safety": {"paper": False, "live_trading_enabled": False}}
    assert env.run("--contract", C, "--send", config=cfg) == 2
    assert env.venue.submits == [] and "safety.paper is not true" in _text(env)


@pytest.mark.parametrize("contract,why", [
    ("NVDA270115C00300000", "is in the universe"),            # a universe name
    ("SPY270115C00800000", "is in the universe"),             # SPY: a benchmark, and reserved
    ("XSP270115C00800000", "reserved for alpha_options"),     # RESERVED_OPTION_ROOTS, not in the universe
    ("SPXW270115C08000000", "reserved for alpha_options"),
    ("LIFE270115C00010000", "restricted list"),
    ("IWM 270115C00300000", "not an OCC option symbol"),
])
def test_names_refuse(env, contract, why):
    assert env.run("--contract", contract, "--send") == 2
    assert env.venue.submits == [] and why in _text(env)


def test_a_universe_vertical_leg_refuses(env):
    assert env.run("--contract", C, "--vertical-long", "NVDA270115C00100000", "--vertical-short",
                   "NVDA270115C00110000", "--send") == 2
    assert env.venue.submits == []


def test_a_credit_vertical_refuses(env):
    assert env.run("--contract", C, "--vertical-long", S, "--vertical-short", L, "--send") == 2
    assert "DEBIT vertical" in _text(env)


def test_send_without_out_refuses(env, capsys):
    assert env.run("--contract", C, "--send", out=False) == 2
    assert env.venue.submits == [] and "--send needs --out" in capsys.readouterr().out


def test_a_held_contract_refuses(env):
    env.venue.positions[C] = 1
    assert env.run("--contract", C, "--send") == 2
    assert env.venue.submits == [] and f"already holds 1 of {C}" in _text(env)


def test_a_held_vertical_leg_refuses(env):
    env.venue.positions[S] = -1
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == 2
    assert env.venue.submits == []


def test_kill_refuses_a_send(env):
    (env.tmp / "KILL").touch()
    assert env.run("--contract", C, "--send") == 2
    assert env.venue.submits == [] and "KILL" in _text(env)


def test_a_closed_market_refuses_a_send(env):
    env.clock.set_market_open(False)
    assert env.run("--contract", C, "--send") == 2
    assert env.venue.submits == []


def test_a_marketable_contract_refuses(env):
    env.market._q[C] = (0.05, 0.08)
    assert env.run("--contract", C, "--send") == 2
    assert env.venue.submits == [] and "bid 0.05 < 0.20" in _text(env)


def test_a_budget_above_the_ceiling_refuses(env):
    assert env.run("--contract", C, "--budget", "50", "--send") == 2
    assert env.venue.submits == []


def test_a_non_paper_endpoint_refuses(env):
    env.venue._base_url = BaseURL.TRADING_LIVE
    assert env.run("--contract", C, "--send") == 2
    assert env.venue.submits == [] and "not https://paper-api.alpaca.markets" in _text(env)


def test_read_coid_only_reads_project_orders(env):
    assert env.run("--contract", C, "--read-coid", "ao-open-X") == 2


# ── the send, as #557 assumes the venue behaves ─────────────────────────────────────────────────

def test_send_observes_every_behaviour_and_cancels_everything(env):
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == 0
    v = env.venue
    assert len(v.orders) == 2 and v.open_orders() == []     # one single-leg, one vertical: both cancelled
    assert len(v.submits) == 5          # first, raw duplicate, the broker's resubmit, post-cancel, mleg
    singles = [r.to_request_fields() for r in v.submits[:4]]
    assert all(r == singles[0] for r in singles)          # the probe's request IS the broker's shape
    assert all(float(r.limit_price) == 0.01 and int(r.qty) == 1 for r in v.submits)
    assert all(r.client_order_id.startswith("do-probe-") for r in v.submits)
    t = _text(env)
    for b in ("2 (404", "4 (visible", "1 (duplicate client_order_id refused)", "1b (the broker adopts",
              "1c (an ended order's", "3 (legs null"):
        assert f"behaviour {b}" in t and "DIFFERS" not in t
    assert "parsed message 'client_order_id must be unique'" in t and "status_code 422" in t
    assert "broker._duplicate_client_order_id(e) → True · broker._definite_refusal(e) → False" in t
    assert "found_order_id" in t and "unknown False" in t
    assert "legs null" in t and "leg symbol " + L + " · side buy · position_intent buy_to_open" in t
    assert "statuses seen" in t and "canceled (_ENDED)" in t
    assert "every probe order is terminal (2 venue order(s))" in t and "OPEN:" not in t
    assert "exit code 0" in t


def test_record_blocks_carry_et_and_utc_and_the_mode(env):
    env.run("--contract", C, "--send")
    heads = [ln for ln in _text(env).splitlines() if ln.startswith("### #557 venue probe")]
    stamp = r" · \d{4}-\d\d-\d\d \d\d:\d\d:\d\d ET / \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ · "
    steps = [re.match(r"### #557 venue probe · (.+?)" + stamp + "(.+)$", h).groups() for h in heads]
    assert [s[0].split(" · ")[0] for s in steps] == ["A", "B", "cleanup", "summary"]
    assert [s[1] for s in steps] == ["READ-ONLY", "SENT (paper)", "SENT (paper)", "SENT (paper)"]


def test_a_refusal_is_appended_to_the_record(env):
    env.run("--contract", C)                                    # a plan first
    env.venue.positions[C] = 1
    env.run("--contract", C, "--send")
    t = _text(env)
    assert t.count("### #557 venue probe") >= 3 and "· refused ·" in t


# ── the send, when the venue differs ─────────────────────────────────────────────────────────────

def test_an_accepted_duplicate_is_cancelled_and_exits_3(env):
    env.venue.accept_duplicates = True
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == 3
    v = env.venue
    assert len(v.orders) == 2 and v.open_orders() == []     # the original and the accepted duplicate, both cancelled
    assert len(v.submits) == 2                               # nothing more after the finding: no broker submit, no C
    t = _text(env)
    assert "COID NOT UNIQUE: #557's assumption fails" in t
    assert "behaviour 1 (duplicate client_order_id refused): DIFFERS" in t


def test_a_different_duplicate_wording_differs_and_the_broker_does_not_adopt(env, monkeypatch):
    real = env.venue.submit_order

    def submit(req):
        if req.client_order_id in env.venue.by_coid:
            env.venue.submits.append(req)
            raise api_error(422, '{"code":40010001,"message":"duplicate client order id"}')
        return real(req)
    monkeypatch.setattr(env.venue, "submit_order", submit)
    assert env.run("--contract", C, "--send") == 3
    t = _text(env)
    assert "behaviour 1 (duplicate client_order_id refused): DIFFERS" in t
    assert "behaviour 1b (the broker adopts the original, no new order): DIFFERS" in t
    assert env.venue.open_orders() == []


def test_an_mleg_refusal_is_recorded_and_nothing_is_left_open(env):
    env.venue.refuse_mleg = True
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == 3
    t = _text(env)
    assert "MLEG REFUSED" in t and "status_code 403" in t and "not eligible to trade multi-leg" in t
    assert env.venue.open_orders() == [] and "OPEN:" not in t


def test_a_cancel_that_does_not_take_is_named_open(env):
    env.venue.stuck_cancel = True
    assert env.run("--contract", C, "--send") == 3
    t = _text(env)
    (oid,) = env.venue.open_orders()
    assert f"OPEN: CANCEL BY HAND IN THE PAPER DASHBOARD: {oid}" in t


def test_an_error_mid_run_still_cancels_in_finally(env):
    # Ctrl-C mid step C (the by-client-id read of the vertical): the finally still cancels both orders
    real = env.venue.get_order_by_client_id

    def flaky(coid):
        if "mleg" in coid and not getattr(flaky, "done", False):
            flaky.done = True
            raise KeyboardInterrupt
        return real(coid)
    env.venue.get_order_by_client_id = flaky
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == 130
    assert env.venue.open_orders() == []
    t = _text(env)
    assert "INTERRUPTED" in t and "every probe order is terminal" in t


def test_an_unexpected_exception_is_recorded_and_cleaned_up(env, monkeypatch):
    def boom(*a, **k):
        raise ValueError("unexpected")
    monkeypatch.setattr(probe.Probe, "step_c", boom)
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == 3
    assert env.venue.open_orders() == [] and "UNEXPECTED ValueError" in _text(env)


def test_a_lost_reply_is_found_by_client_id_and_cancelled(env, monkeypatch):
    """The first submit lands but its reply is lost: the coid was recorded before the send, so the cleanup finds
    the order by it and cancels it."""
    real = env.venue.submit_order

    def lost(req):
        real(req)
        raise ConnectionError("reply lost")
    monkeypatch.setattr(env.venue, "submit_order", lost)
    assert env.run("--contract", C, "--send") == 3
    assert len(env.venue.orders) == 1 and env.venue.open_orders() == []


def test_the_probe_cancels_only_its_own_orders(env):
    p = probe.Probe(SimpleNamespace(_trading=env.venue), send=True, budget=5, poll_s=1, sleep=lambda s: None,
                    out=None, today="2026-12-15")
    with pytest.raises(RuntimeError, match="not an order this probe placed"):
        p.cancel("someone-elses-order")
    p.send = False
    p.placed.add("x")
    with pytest.raises(RuntimeError):
        p.cancel("x")                                       # never without --send


def test_the_budget_stops_a_submit(env):
    assert env.run("--contract", C, "--budget", "1", "--send") == 3     # $1 covers the first order only
    t = _text(env)
    assert "would exceed the $1.00 budget" in t
    assert len(env.venue.orders) == 1 and env.venue.open_orders() == []


def test_the_tap_records_raw_responses_without_headers():
    class Sess:
        hooks = {"response": []}
    tap = probe.ResponseTap(SimpleNamespace(_session=Sess()))
    (hook,) = Sess.hooks["response"]
    resp = SimpleNamespace(url="https://paper-api.alpaca.markets/v2/orders:by_client_order_id?client_order_id=do-x",
                           status_code=404, text='{"message":"order not found"}',
                           request=SimpleNamespace(method="GET", headers={"APCA-API-KEY-ID": "secret"}))
    hook(resp)
    assert tap.seen == ['GET /v2/orders:by_client_order_id?client_order_id=do-x → 404 {"message":"order not found"}']
    tap.close()
    assert Sess.hooks["response"] == []
