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
import os
import re
import signal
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
        self.cancel_to = OrderStatus.CANCELED   # the status a cancel leaves (pending_cancel, pending_review, ...)
        self.raise_on_nested = None      # an exception the nested read raises
        self.fill_on_submit = False      # the paper simulator fills the order (it never should at 0.01)
        self.legs_on_coid = False        # a by-client-id read that carries the legs (the benign direction)
        self.hidden: dict[str, int] = {} # client id → by-client-id reads that still answer 404 (a late landing)
        self.position_error = False      # every position read fails (a 500)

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
        if self.fill_on_submit:
            self.orders[oid]["status"] = OrderStatus.FILLED
            sym = req.symbol if not mleg else req.legs[0].symbol
            self.positions[sym] = self.positions.get(sym, 0) + 1
        return self._order(oid, nested=False)

    def _order(self, oid, *, nested):
        o = self.orders[oid]
        req = o["req"]
        legs = None
        if o["mleg"] and (nested or self.legs_on_coid):
            legs = [SimpleNamespace(symbol=lg.symbol, side=lg.side, position_intent=lg.position_intent,
                                    ratio_qty=str(lg.ratio_qty), status=o["status"]) for lg in req.legs]
        return SimpleNamespace(id=oid, client_order_id=req.client_order_id, symbol=None if o["mleg"] else req.symbol,
                               side=None if o["mleg"] else OrderSide.BUY, qty=str(req.qty), status=o["status"],
                               filled_qty="0", filled_avg_price=None,
                               order_class=OrderClass.MLEG if o["mleg"] else OrderClass.SIMPLE, legs=legs)

    def get_order_by_client_id(self, coid):
        if self.hidden.get(coid, 0) > 0:
            self.hidden[coid] -= 1
            raise api_error(404, '{"code":40410000,"message":"order not found for ' + coid + '"}')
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
            self.orders[oid]["status"] = self.cancel_to

    def get_open_position(self, symbol):
        if self.position_error:
            raise api_error(500, '{"code":50010000,"message":"internal server error"}')
        q = self.positions.get(symbol, 0)
        if not q:
            raise api_error(404, '{"code":40410000,"message":"position does not exist"}')
        return SimpleNamespace(qty=str(q))

    def open_orders(self):
        return [oid for oid, o in self.orders.items() if o["status"] not in (OrderStatus.CANCELED, OrderStatus.FILLED)]


class FakeTime:
    """Wall-clock seconds for the probe's deadlines: only sleep (and an explicit advance) moves it."""

    def __init__(self):
        self.t = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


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
    ft = FakeTime()

    def run(*argv, config=None, out=True, poll="1"):
        extra = ["--poll-s", poll] + (["--out", str(record)] if out else [])
        return probe.main([*argv, *extra], config=copy.deepcopy(config or BASE_CONFIG), market=market,
                          credentials=("k", "s"), sleep=ft.sleep, monotonic=ft.monotonic)
    return SimpleNamespace(venue=venue, market=market, clock=clock, run=run, record=record, tmp=tmp_path, time=ft)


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
    assert "behaviour 5 (status vocabulary): CONFIRMED: seen: new (_LIVE), canceled (_ENDED)" in t
    assert "NOT OBSERVED" not in t and "exit code 0" in t


def test_record_blocks_carry_et_and_utc_and_the_mode(env):
    env.run("--contract", C, "--send")
    heads = [ln for ln in _text(env).splitlines() if ln.startswith("### #557 venue probe")]
    stamp = r" · \d{4}-\d\d-\d\d \d\d:\d\d:\d\d ET / \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ · "
    steps = [re.match(r"### #557 venue probe · (.+?)" + stamp + "(.+)$", h).groups() for h in heads]
    assert [s[0].split(" · ")[0] for s in steps] == ["A", "B", "cleanup", "summary"]
    sending = [ln for ln in _text(env).splitlines() if ln.startswith("SENDING ")]
    assert [ln.split(" · ")[0] for ln in sending] == ["SENDING B1 first submit",
                                                      "SENDING B3 identical request again (raw client)",
                                                      "SENDING B4 AlpacaPaperBroker.submit_paper",
                                                      "SENDING B6 same id after the cancel (raw client)"]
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
    p = probe.Probe(SimpleNamespace(_trading=env.venue), send=True, budget=5, poll_s=1, sleep=env.time.sleep,
                    out=None, today="2026-12-15", monotonic=env.time.monotonic)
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


# ── review of #577: the fixes, each failing on cb62287 ───────────────────────────────────────────

def test_b6_is_not_sent_until_the_cancel_is_confirmed_ended(env):
    """(1) A cancel left in pending_cancel: B6 would only re-observe B3, so it is not sent; 1c is NOT OBSERVED."""
    env.venue.cancel_to = OrderStatus.PENDING_CANCEL
    assert env.run("--contract", C, "--send") == 3
    t = _text(env)
    assert len(env.venue.submits) == 3                       # B1, B3, B4: no B6
    assert "B6 NOT SENT" in t
    assert "behaviour 1c (an ended order's client_order_id stays unique): NOT OBSERVED" in t
    assert "1c (an ended order's client_order_id stays unique): CONFIRMED" not in t


def test_a_late_landing_lost_submit_is_found_by_the_repoll_and_cancelled(env, monkeypatch):
    """(2) The submit's reply is lost and the venue shows the order only after a few 404s (#557 fix A's race)."""
    real = env.venue.submit_order

    def lost(req):
        real(req)
        env.venue.hidden[req.client_order_id] = 4             # 404 for the next 4 by-client-id reads
        raise ConnectionError("reply lost")
    monkeypatch.setattr(env.venue, "submit_order", lost)
    assert env.run("--contract", C, "--send") == 3
    assert len(env.venue.orders) == 1 and env.venue.open_orders() == []
    t = _text(env)
    assert "cannot tell which send placed it" in t and "OPEN?:" not in t


def test_a_lost_submit_that_stays_404_is_named_open_maybe(env, monkeypatch):
    def lost(req):
        env.venue.submits.append(req)
        raise ConnectionError("reply lost")
    monkeypatch.setattr(env.venue, "submit_order", lost)
    t0 = env.time.t
    assert env.run("--contract", C, "--send") == 3
    t = _text(env)
    coid = env.venue.submits[0].client_order_id
    assert f"OPEN?: client id {coid}" in t and "UNCONFIRMED" in t
    assert env.time.t - t0 >= probe.LATE_LANDING_S          # it waited ~30 s of wall clock first
    assert "every probe order is terminal" not in t


def test_a_definite_refusal_is_not_repolled(env, monkeypatch):
    """A definite 4xx placed nothing: its 404 is a plain 'no order', no 30 s wait, no OPEN?."""
    def refused(req):
        env.venue.submits.append(req)
        raise api_error(403, '{"code":40310000,"message":"options trading not enabled"}')
    monkeypatch.setattr(env.venue, "submit_order", refused)
    t0 = env.time.t
    assert env.run("--contract", C, "--send") == 3
    assert "OPEN?:" not in _text(env) and env.time.t - t0 < probe.LATE_LANDING_S


def test_sending_is_recorded_before_the_submit(env, monkeypatch):
    """(3) The record names the client id before the POST goes out (a SIGKILL mid-send still leaves it)."""
    real = env.venue.submit_order

    def check(req):
        assert f"SENDING B1 first submit · client_order_id {req.client_order_id}" in _text(env)
        monkeypatch.setattr(env.venue, "submit_order", real)
        return real(req)
    monkeypatch.setattr(env.venue, "submit_order", check)
    assert env.run("--contract", C, "--send") == 0


@pytest.mark.parametrize("sig,rc", [(signal.SIGTERM, 143), (signal.SIGHUP, 129)])
def test_sigterm_and_sighup_reach_the_cleanup(env, monkeypatch, sig, rc):
    real = env.venue.submit_order

    def killed(req):
        o = real(req)
        if req.order_class == probe_order_class_mleg():
            os.kill(os.getpid(), sig)                        # the SSH session drops mid step C
        return o
    monkeypatch.setattr(env.venue, "submit_order", killed)
    before = signal.getsignal(sig)
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == rc
    assert env.venue.open_orders() == [] and len(env.venue.orders) == 2
    t = _text(env)
    assert f"INTERRUPTED ({signal.Signals(sig).name})" in t and "every probe order is terminal" in t
    assert signal.getsignal(sig) == before                   # the handler is restored


def probe_order_class_mleg():
    return OrderClass.MLEG


def test_a_mid_step_exception_keeps_the_step_block(env, monkeypatch):
    """(4) B4 blows up: B's block, with B3's 422 status and body, is still in the record."""
    def boom(self, **kw):
        raise RuntimeError("broker exploded")
    monkeypatch.setattr(probe.AlpacaPaperBroker, "submit_paper", boom)
    assert env.run("--contract", C, "--send") == 3
    t = _text(env)
    b = t[t.index("· B · duplicate client_order_id"):t.index("· error ·")]
    assert "status_code 422" in b and "client_order_id must be unique" in b
    assert env.venue.open_orders() == []


def test_an_unrecognised_status_is_not_terminal_and_differs(env):
    """(5) A cancel leaves alpaca-py's pending_review: not terminal, named OPEN, behaviour 5 DIFFERS."""
    env.venue.cancel_to = OrderStatus.PENDING_REVIEW
    assert env.run("--contract", C, "--send") == 3
    t = _text(env)
    assert "behaviour 5 (status vocabulary): DIFFERS" in t and "UNRECOGNISED: pending_review" in t
    (oid,) = env.venue.open_orders()
    assert f"OPEN: CANCEL BY HAND IN THE PAPER DASHBOARD: {oid}" in t


def test_a_long_raw_body_is_marked_not_cut_silently():
    """(6)"""
    body = "x" * (probe.MAX_BODY + 123)
    assert probe.MAX_BODY >= 16384
    assert probe._clip(body).endswith(" [truncated 123 bytes]") and probe._clip("short") == "short"
    assert any("[truncated 123 bytes]" in ln for ln in probe._exc_lines(api_error(500, body)))


def test_leg_lines_carry_fills():
    leg = SimpleNamespace(symbol=L, side=OrderSide.BUY, position_intent=None, ratio_qty="1", status="filled",
                          filled_qty="1", filled_avg_price="1.15")
    (line,) = probe._leg_lines(SimpleNamespace(legs=[leg]))
    assert "filled_qty 1" in line and "filled_avg_price '1.15'" in line


def _register_keys() -> set[str]:
    keys: set[str] = set()

    def walk(n):
        if isinstance(n, dict):
            for k, v in n.items():
                if probe.TICKER.match(k):
                    keys.add(k)
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(json.loads((REPO / "universe_register.json").read_text()))
    return keys


def test_every_register_key_is_refused():
    """(7) The register keys its window names (admitted / excluded / near-miss): every one is a universe name."""
    keys = _register_keys()
    assert {"ATKR", "BKSY", "BNTX", "DNN", "EU", "SPIR", "STNG", "URG"} <= keys
    for k in sorted(keys):
        why = probe.name_refusal([f"{k}270115C00010000"], BASE_CONFIG)
        assert why and "is in the universe" in why, k


def test_a_contract_within_7_days_refuses(env):
    """(8) The clock says Tue 12-15: a Fri 12-18 contract (3 DTE) and a 12-22 one (7 DTE) refuse; 12-23 runs."""
    for c in ("IWM261218C00300000", "IWM261222C00300000"):
        env.market._q[c] = (0.40, 0.45)
        assert env.run("--contract", c, "--send") == 2
        assert "needs ≥ 8" in _text(env)
    env.market._q["IWM261223C00300000"] = (0.40, 0.45)
    assert env.run("--contract", "IWM261223C00300000") == 0
    assert env.venue.submits == []


def test_a_vertical_leg_expiring_soon_refuses(env):
    l7, s7 = "IWM261218C00290000", "IWM261218C00310000"
    env.market._q.update({l7: (1.10, 1.20), s7: (0.50, 0.55)})
    assert env.run("--contract", C, "--vertical-long", l7, "--vertical-short", s7, "--send") == 2
    assert env.venue.submits == []


@pytest.mark.parametrize("long_q,short_q,why", [
    ((0.15, 0.30), (0.01, 0.02), "bid 0.15 < 0.20"),                    # the long leg's own bid floor
    ((1.10, 1.20), (0.00, 0.05), "is not two-sided"),                   # the short leg has no bid
    ((0.30, 0.35), (0.28, 0.32), "natural debit 0.07 < 0.10"),          # the existing natural-debit floor, pinned
    ((0.30, 0.60), (0.25, 0.28), "natural bid 0.02 < 0.10"),            # debit 0.35 clears; the spread's bid doesn't
])
def test_the_vertical_price_floors_refuse(env, long_q, short_q, why):
    env.market._q.update({L: long_q, S: short_q})
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == 2
    assert env.venue.submits == [] and why in _text(env)


def test_poll_s_is_wall_clock_seconds(env, monkeypatch):
    """(9) Each status read takes 5 s of wall clock: with --poll-s 1 a stuck cancel is read about once, not 2/s."""
    env.venue.stuck_cancel = True
    reads = []
    real = env.venue.get_order_by_id

    def slow(oid, filter=None):
        reads.append(oid)
        env.time.t += 5.0
        return real(oid, filter=filter)
    monkeypatch.setattr(env.venue, "get_order_by_id", slow)
    t0 = env.time.t
    assert env.run("--contract", C, "--send", poll="1") == 3
    # B5's wait and the cleanup's: one read each past the 1 s deadline, plus the cleanup's first state read
    assert len(reads) <= 4
    assert env.time.t - t0 < 60


def test_legs_on_the_by_coid_read_are_info_not_a_failure(env):
    """(10) A by-client-id read that carries the legs is the benign direction."""
    env.venue.legs_on_coid = True
    assert env.run("--contract", C, "--vertical-long", L, "--vertical-short", S, "--send") == 0
    t = _text(env)
    assert "INFO: the by-client-id read CARRIES the legs" in t
    assert "behaviour 3 (legs null by client id, present nested by id): CONFIRMED" in t


def test_an_unreadable_venue_quantity_refuses(env):
    env.venue.position_error = True
    assert env.run("--contract", C, "--send") == 2
    assert env.venue.submits == [] and "cannot be read" in _text(env)


def test_a_filled_probe_order_is_reported_held(env):
    """The post-run HELD check: an order that somehow filled leaves a contract the operator must close by hand."""
    env.venue.fill_on_submit = True
    assert env.run("--contract", C, "--send") == 3
    t = _text(env)
    assert f"HELD: the venue holds 1 of {C}" in t and "CLOSE BY HAND" in t


def test_a_signal_during_the_post_leaves_the_client_id_uncertain(env, monkeypatch):
    """(2)+(3) SIGHUP while the POST is in flight: no exception class says "refused", so the order may land late."""
    real = env.venue.submit_order

    def killed(req):
        real(req)
        env.venue.hidden[req.client_order_id] = 4
        os.kill(os.getpid(), signal.SIGHUP)
        raise AssertionError("the handler must have raised")
    monkeypatch.setattr(env.venue, "submit_order", killed)
    assert env.run("--contract", C, "--send") == 129
    assert len(env.venue.orders) == 1 and env.venue.open_orders() == []
    assert "cannot tell which send placed it" in _text(env)


def test_a_second_signal_does_not_abandon_the_cleanup(env, monkeypatch):
    """A dropped session can deliver SIGHUP then SIGTERM: the second one, mid cleanup, is noted and ignored."""
    real_submit, real_cancel = env.venue.submit_order, env.venue.cancel_order_by_id

    def submit(req):
        o = real_submit(req)
        os.kill(os.getpid(), signal.SIGHUP)
        return o

    def cancel(oid):
        os.kill(os.getpid(), signal.SIGTERM)
        return real_cancel(oid)
    monkeypatch.setattr(env.venue, "submit_order", submit)
    monkeypatch.setattr(env.venue, "cancel_order_by_id", cancel)
    assert env.run("--contract", C, "--send") == 129
    assert env.venue.open_orders() == []
    t = _text(env)
    assert "SIGTERM received during the cleanup: ignored" in t and "every probe order is terminal" in t


# ── round 2 of the review: each failing on c3c4ce5 ───────────────────────────────────────────────

VERT = ("--vertical-long", L, "--vertical-short", S)
BEHAVIOURS = ("1 ", "1b ", "1c ", "2 ", "3 ", "4 ", "5 ")


def _summary(env) -> list[str]:
    """The last run's summary block, behaviour lines only."""
    return [ln for ln in _text(env).split("· summary ·")[-1].splitlines() if ln.startswith("- behaviour ")]


def _line(env, behaviour: str) -> str:
    (ln,) = [x for x in _summary(env) if x.startswith(f"- behaviour {behaviour} ")]
    return ln


def _raise_on(env, monkeypatch, nth: int, exc=None):
    """The nth submit fails in transport; nothing is placed by it."""
    real, n = env.venue.submit_order, []

    def submit(req):
        n.append(1)
        if len(n) == nth:
            raise exc or ConnectionError("no answer")
        return real(req)
    monkeypatch.setattr(env.venue, "submit_order", submit)


@pytest.mark.parametrize("knob,value", [("cancel_to", OrderStatus.PENDING_CANCEL), ("fill_on_submit", True)])
def test_no_mleg_order_after_a_cancel_that_is_not_confirmed(env, knob, value):
    """(1) An order the probe could not confirm cancelled (or that filled): step C sends nothing."""
    setattr(env.venue, knob, value)
    assert env.run("--contract", C, *VERT, "--send") == 3
    assert not any(r.order_class == OrderClass.MLEG for r in env.venue.submits)
    assert "C1 mleg submit: NOT SENT" in _text(env) and "NOT OBSERVED" in _line(env, "3")


def test_an_mleg_timeout_is_not_called_a_refusal(env, monkeypatch):
    """(2a)"""
    _raise_on(env, monkeypatch, 5)
    assert env.run("--contract", C, *VERT, "--send") == 3
    t = _text(env)
    assert "MLEG REFUSED" not in t and "#463" not in t and "MLEG OUTCOME UNKNOWN" in t


def test_a_failed_resend_is_not_said_to_have_landed(env, monkeypatch):
    """(2b) B6's re-send never arrived; its id resolves to B1's order."""
    _raise_on(env, monkeypatch, 4)
    assert env.run("--contract", C, "--send") == 3
    t, (oid,) = _text(env), env.venue.orders
    assert "LANDED" not in t and f"resolves to venue order {oid}" in t and "cannot tell which send placed it" in t


@pytest.mark.parametrize("nth,behaviour", [(2, "1"), (4, "1c")])
@pytest.mark.parametrize("exc", [None, api_error(503, "upstream")])
def test_a_transport_failure_on_a_resend_is_not_observed(env, monkeypatch, nth, behaviour, exc):
    """(2c) B3 / B6 got no answer about the id: nothing was observed, so nothing differs."""
    _raise_on(env, monkeypatch, nth, exc)
    assert env.run("--contract", C, "--send") == 3
    assert "NOT OBSERVED" in _line(env, behaviour)


def test_a_transport_failure_on_a_read_is_not_observed(env, monkeypatch):
    """(2c, the same shape on the reads) A, B2 and C2 time out: 2, 4 and 3 were not observed."""
    def dead(coid):
        raise ConnectionError("no answer")
    monkeypatch.setattr(env.venue, "get_order_by_client_id", dead)
    assert env.run("--contract", C, *VERT, "--send") == 3
    for b in ("2", "3", "4"):
        assert "NOT OBSERVED" in _line(env, b)


@pytest.mark.parametrize("nth,exc,reached", [
    (1, None, {"2 "}),                                                # B1 unknown: it may be live, so no step C
    (1, api_error(403, '{"code":1,"message":"no"}'), {"2 ", "3 ", "5 "}),    # B1 refused: step C still runs
    (5, None, {"1 ", "1b ", "1c ", "2 ", "4 ", "5 "}),                # C1 unknown
])
def test_the_summary_has_one_line_per_behaviour(env, monkeypatch, nth, exc, reached):
    """(3) B1 (then C1) fails: every behaviour never reached says NOT OBSERVED."""
    _raise_on(env, monkeypatch, nth, exc)
    assert env.run("--contract", C, *VERT, "--send") == 3
    lines = _summary(env)
    assert len(lines) == len(BEHAVIOURS)
    for b in BEHAVIOURS:
        (ln,) = [x for x in lines if x.startswith(f"- behaviour {b}")]
        assert ("NOT OBSERVED" in ln) == (b not in reached), ln


def test_a_run_without_the_vertical_still_exits_0(env):
    """(3) Behaviour 3 was not asked for: the summary says so, and that is not a failure."""
    assert env.run("--contract", C, "--send") == 0
    assert len(_summary(env)) == len(BEHAVIOURS)
    assert "NOT OBSERVED: step C was not requested" in _line(env, "3")


@pytest.mark.parametrize("first,block,rc", [(KeyboardInterrupt, "interrupted", 143), (ValueError, "error", 143)])
def test_a_signal_inside_the_except_handler_still_ends_in_the_summary(env, monkeypatch, first, block, rc):
    """(4) SIGTERM while the interrupted / error block is being written."""
    real = probe.Probe.emit

    def step_c(self, *a):
        raise first("first")

    def emit(self, step, *a, **k):
        if step == block:
            os.kill(os.getpid(), signal.SIGTERM)
        return real(self, step, *a, **k)
    monkeypatch.setattr(probe.Probe, "step_c", step_c)
    monkeypatch.setattr(probe.Probe, "emit", emit)
    assert env.run("--contract", C, *VERT, "--send") == rc
    assert env.venue.open_orders() == [] and f"exit code {rc}" in _text(env)


def test_the_ignored_signal_note_never_raises_into_the_cleanup(env, monkeypatch):
    """(5) print() is not re-entrant: a signal landing inside one makes the handler's own write raise."""
    real_emit, real_cancel = probe._emit, env.venue.cancel_order_by_id

    def emit(text, out):
        if "ignored until it finishes" in text:
            raise RuntimeError("reentrant call")
        return real_emit(text, out)

    def cancel(oid):
        os.kill(os.getpid(), signal.SIGTERM)
        return real_cancel(oid)

    def step_b(self, contract):
        self.submit(probe.single_request(contract, "do-probe-x"), "do-probe-x", [], "B1")
        raise ValueError("stop")
    monkeypatch.setattr(probe, "_emit", emit)
    monkeypatch.setattr(probe.Probe, "step_b", step_b)
    monkeypatch.setattr(env.venue, "cancel_order_by_id", cancel)
    assert env.run("--contract", C, "--send") == 3
    t = _text(env)
    assert env.venue.open_orders() == []
    assert "reentrant" not in t and "every probe order is terminal" in t


def test_the_net_floors_are_compared_in_cents(env):
    """(6) 0.35 − 0.25 is 0.09999… in floats: exactly 0.10 clears both floors."""
    env.market._q.update({L: (0.35, 0.40), S: (0.22, 0.25)})         # natural bid exactly 0.10
    assert env.run("--contract", C, *VERT) == 0
    env.market._q.update({L: (0.30, 0.35), S: (0.25, 0.28)})         # natural debit exactly 0.10, bid 0.02
    assert env.run("--contract", C, *VERT) == 2
    assert "natural bid 0.02" in _text(env) and "natural debit" not in _text(env)


def test_ctrl_c_aborts_the_cleanup_and_the_record_says_so_first(env, monkeypatch):
    """(7) The way out on a stalled venue: announced when the cleanup starts, exit 130, the ids named OPEN."""
    cancels = []

    def stalled(oid):
        cancels.append(oid)
        if len(cancels) == 2:                                        # B5's, then the cleanup's
            assert "CLEANUP starting" in _text(env) and "Ctrl-C ABORTS it" in _text(env)
            raise KeyboardInterrupt
    monkeypatch.setattr(env.venue, "cancel_order_by_id", stalled)
    assert env.run("--contract", C, "--send") == 130
    t, (oid,) = _text(env), env.venue.open_orders()
    assert "CANCEL BY HAND IN THE PAPER DASHBOARD (unconfirmed): " + oid in t and "exit code 130" in t
