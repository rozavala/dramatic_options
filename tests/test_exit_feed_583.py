"""#583 (operator word 2026-12-17, option A): the real book's EXIT decisions and sell prices read OPRA; marks don't.

On the first exit ever attempted (the #466 drill, D1, 2026-12-17) the L2 monitor read the indicative feed for both the
mark and the exit: indicative quoted SOFI261224C00013500 at 0.01/0.02 while OPRA showed 0.06/0.07 on the same contract
at the same second, so the #537 floor (min_close_bid 0.05) refused to sell a sellable contract. Now
``data_feed.option_exit = "opra"`` feeds every exit decision and sell price while the mark, P&L and the triggers stay
on ``option_monitor``:
- a TIME-STOP (and every non-profit exit) sells when the OPRA bid clears the floor, at the OPRA bid (the D1 fix);
- a PROFIT-TAKE needs BOTH bids to clear the floor (review F1): the triggering mark-feed quote's (#537's junk-quote
  test, kept) and OPRA's; it sells at the OPRA bid.
An OPRA quote is usable only when two-sided, not crossed and fresh (review F2); an unusable one (lapse, timeout, empty,
0/0, crossed, stale) falls back for that position to the indicative quote, logged at WARNING and counted
(``exit_feed_fallback``). A vertical's two legs always read one feed (review F5). Every triggered real exit records
both feeds' bid/ask/timestamp in ``rationale.exit_quote`` (review F2/F4).

Both feeds come through the real ``AlpacaQuoteProvider`` over one fake client whose ``option_quote_tuples`` answers
per feed in ``AlpacaClient``'s row shape (symbol, bid, ask, ts), as the orchestrator builds them.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import requests
from alpaca.common.exceptions import APIError
from alpaca.data.enums import OptionsFeed

import config_loader
import feeds
import orchestrator
import state
from clock import FixedClock
from convexity_data import AlpacaQuoteProvider, FallbackQuoteProvider, build_exit_quote_provider
from monitor import MonitorResult, monitor_positions
from tests.test_bid_floor_563 import _SpreadBroker
from tests.test_market_read_retry import (  # noqa: F401 — fixtures: run_once on a fake Alpaca client
    live,
    pages,
)
from tests.test_monitor import _FakeBroker, _row

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 17, 15, 4, 27, tzinfo=UTC)       # Thu 10:04:27 ET, the D1 tick
CLOCK = FixedClock(NOW, market_open=True)
FRESH = NOW - timedelta(seconds=1)
C = "SOFI261224C00013500"                                  # the D1 contract
SHORT = "SOFI261224C00015000"
FAR = "2026-12-24"
D1_INDICATIVE, D1_OPRA = (0.01, 0.02), (0.06, 0.07)        # the same second, both current (#583's evidence)
EXITS = {"profit_take_multiple": 10.0, "time_stop_dte": 21, "min_close_bid": 0.05}
CFG = {"convexity_exits": EXITS, "data_feed": {"option_monitor": "indicative", "option_exit": "opra"}}
PT_CFG = {**CFG, "convexity_exits": {**EXITS, "time_stop_dte": 0}}   # profit-take only
# Alpaca's market-data entitlement error body (the code/message shape of its "subscription does not permit querying
# recent SIP data" 42210000 reply, which tests/test_feeds.py pins; feeds.classify_feed_error → "entitlement").
LAPSE = APIError('{"code":42210000,"message":"subscription does not permit querying recent OPRA data"}')
TIMEOUT = requests.exceptions.ReadTimeout("HTTPSConnectionPool(host='data.alpaca.markets', port=443): Read timed out.")


class _TwoFeedClient:
    """The read-only client surface both ``AlpacaQuoteProvider``s use, answering per ``feed`` with
    ``AlpacaClient.option_quote_tuples``'s rows. A quote is ``(bid, ask)`` (stamped ``ts``) or ``(bid, ask, ts)``;
    a feed may be an exception to raise."""

    def __init__(self, indicative: dict, opra, ts=FRESH) -> None:
        self._q = {OptionsFeed.INDICATIVE: indicative, OptionsFeed.OPRA: opra}
        self._ts = ts
        self.pulls: list[OptionsFeed] = []

    def option_quote_tuples(self, underlying, *, feed=OptionsFeed.INDICATIVE):
        self.pulls.append(feed)
        q = self._q[feed]
        if isinstance(q, BaseException):
            raise q
        return [{"symbol": s, "bid": v[0], "ask": v[1], "ts": v[2] if len(v) > 2 else self._ts}
                for s, v in q.items() if s.startswith(underlying)]


def _providers(indicative: dict, opra, *, budget=None, max_age_s=feeds.DEFAULT_EXIT_QUOTE_MAX_AGE_S):
    client = _TwoFeedClient(indicative, opra)
    marks = AlpacaQuoteProvider(client, option_feed=OptionsFeed.INDICATIVE)
    exits = build_exit_quote_provider(
        CFG["data_feed"], marks,
        lambda: AlpacaQuoteProvider(client, option_feed=OptionsFeed.OPRA, failure_budget=budget), now=CLOCK.now,
        max_age_s=max_age_s)
    return client, marks, exits


def _open(conn, *, entry_pc=500.0, expiry=FAR, short=None, contract=C, symbol="SOFI"):
    return state.record_convexity_position(
        conn, run_id=None, opened_at="2026-12-17T15:04:19+00:00", theme="t", symbol=symbol, direction="bullish",
        structure_kind="C", contract_symbol=contract, expiry=expiry, strike=13.5, dte=7, moneyness=0.086,
        contracts=1, entry_premium_per_contract=entry_pc, total_premium=entry_pc,
        short_contract_symbol=short, short_strike=(15.0 if short else None))


def _tick(conn, marks, exits, *, broker=None, config=CFG, mark_only=False, dry_run=False):
    return monitor_positions(conn=conn, clock=CLOCK, quote_provider=marks, exit_quote_provider=exits, config=config,
                             broker=broker, dry_run=dry_run, mark_only=mark_only, underlying_price_of=lambda s: 12.43)


def _exit_quote(conn, pid):
    return json.loads(_row(conn, pid, "rationale")["rationale"])["exit_quote"]


# ── the time-stop: the D1 fix ──────────────────────────────────────────────────────────────────────────────────────

def test_d1_time_stop_sells_at_the_opra_bid_instead_of_orphaning(convexity_db):
    pid = _open(convexity_db)   # no profit-take; 7 DTE ≤ 21 → the time-stop
    client, marks, exits = _providers({C: D1_INDICATIVE}, {C: D1_OPRA})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit"] for s in broker.sells] == [0.06], "the D1 sell was refused or priced off the indicative bid"
    assert (res.time_stopped, res.orphaned, res.closing, res.exit_feed_fallback) == (1, 0, 1, 0)
    assert _row(convexity_db, pid, "mark")["mark"] == pytest.approx(0.015)   # the indicative mid: marks unchanged
    assert client.pulls == [OptionsFeed.INDICATIVE, OptionsFeed.OPRA]       # one pull per feed
    note = _exit_quote(convexity_db, pid)                                   # both feeds on the exit record (F2/F4)
    assert note["feed"] == "opra" and note["trigger"] == "time_stop_21dte"
    assert note["legs"][C]["opra"] == {"bid": 0.06, "ask": 0.07, "ts": FRESH.isoformat()}
    assert note["legs"][C]["indicative"] == {"bid": 0.01, "ask": 0.02, "ts": FRESH.isoformat()}


def test_an_opra_bid_under_the_floor_orphans_even_when_indicative_clears_it(convexity_db):
    # The sign flips (the 12-17 close: indicative 0.09 vs OPRA 0.06 on D1's contract). The real market decides.
    pid = _open(convexity_db)
    _, marks, exits = _providers({C: (0.09, 0.10)}, {C: (0.04, 0.05)})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker)
    assert broker.sells == [] and (res.orphaned, res.exit_feed_fallback) == (1, 0)
    assert "[feed opra]" in json.loads(_row(convexity_db, pid, "rationale")["rationale"])["orphaned"]["reason"]


def test_an_opra_zero_bid_is_the_market_not_a_missing_quote(convexity_db):
    # PL at the 12-17 close: OPRA 0.00/0.05. A real two-sided 0.00 bid is unsellable; it must not fall back to a
    # higher indicative bid and sell on a price the market is not showing.
    _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, {C: (0.00, 0.05)})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker)
    assert broker.sells == [] and (res.orphaned, res.exit_feed_fallback) == (1, 0)


def test_a_deferred_time_stop_counts_sellable_on_the_opra_bid(convexity_db):
    _open(convexity_db)
    _, marks, exits = _providers({C: D1_INDICATIVE}, {C: D1_OPRA})
    res = _tick(convexity_db, marks, exits, broker=_FakeBroker(), mark_only=True)
    assert (res.deferred, res.deferred_sellable) == (1, 1)


# ── the profit-take: both bids (review F1) ─────────────────────────────────────────────────────────────────────────

def test_a_junk_indicative_quote_does_not_profit_take_on_a_real_opra_bid(convexity_db):
    # The review's case: indicative 0.00/10.00 marks 5.00 (≥ 10 × 0.30, under the 12.43 spot bound); OPRA 0.25/0.35.
    # On main (#537) that is pt_unsellable_bid=1 and no sell; reading only OPRA would sell it at 0.25 as a 10× win.
    pid = _open(convexity_db, entry_pc=30.0)
    _, marks, exits = _providers({C: (0.0, 10.0)}, {C: (0.25, 0.35)})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert broker.sells == [] and (res.pt_unsellable_bid, res.profit_taken, res.closed) == (1, 0, 0)
    assert _exit_quote(convexity_db, pid)["trigger"] == "profit_take_10x"


def test_a_junk_indicative_quote_books_no_phantom_close_in_dry_run(convexity_db):
    pid = _open(convexity_db, entry_pc=30.0)
    _, marks, exits = _providers({C: (0.0, 10.0)}, {C: (0.25, 0.35)})
    res = _tick(convexity_db, marks, exits, config=PT_CFG, dry_run=True)
    assert _row(convexity_db, pid, "status")["status"] == "open" and (res.closed, res.pt_unsellable_bid) == (0, 1)


def test_d1_profit_take_is_refused_on_the_penny_indicative_bid(convexity_db):
    # F1's flip side, stated: the D1 quote pair does not profit-take (the triggering quote's bid is 0.01).
    _open(convexity_db, entry_pc=0.1)
    _, marks, exits = _providers({C: D1_INDICATIVE}, {C: D1_OPRA})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert broker.sells == [] and res.pt_unsellable_bid == 1


def test_an_opra_bid_under_the_floor_blocks_a_profit_take_indicative_would_allow(convexity_db):
    _open(convexity_db, entry_pc=0.5)
    _, marks, exits = _providers({C: (0.09, 0.10)}, {C: (0.04, 0.05)})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert broker.sells == [] and res.pt_unsellable_bid == 1


def test_a_profit_take_with_both_bids_sellable_sells_at_the_opra_bid(convexity_db):
    _open(convexity_db, entry_pc=4.0)   # mark 0.45 × 100 = 45 ≥ 10 × 4
    _, marks, exits = _providers({C: (0.40, 0.50)}, {C: (0.45, 0.55)})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert [s["limit"] for s in broker.sells] == [0.45] and (res.profit_taken, res.pt_unsellable_bid) == (1, 0)


# ── the fallback: usable or not; never blinded, never silent ───────────────────────────────────────────────────────

STALE = NOW - timedelta(seconds=121)
# #584: the reason kind each unusable case reports (a feed lapse is read_failed; earlier_session at the 09:30 tick on a
# thin contract is "no opening quote yet")
KIND_OF = {"entitlement-lapse": "read_failed", "timeout": "read_failed", "empty-chain": "no_quote",
           "no-quote": "one_sided", "nan-bid": "one_sided", "zero-zero": "one_sided", "no-ask": "one_sided",
           "crossed": "crossed", "yesterday": "earlier_session", "no-timestamp": "no_timestamp",
           "future-timestamp": "future_timestamp"}
YESTERDAY = NOW - timedelta(days=1)


@pytest.mark.parametrize("opra", [
    LAPSE, TIMEOUT, {}, {C: (None, None)}, {C: (float("nan"), 0.07)}, {C: (0.00, 0.00)}, {C: (0.06, None)},
    {C: (0.08, 0.06)}, {C: (0.06, 0.07, YESTERDAY)}, {C: (0.06, 0.07, None)},
    {C: (0.06, 0.07, NOW + timedelta(seconds=60))},
], ids=["entitlement-lapse", "timeout", "empty-chain", "no-quote", "nan-bid", "zero-zero", "no-ask", "crossed",
        "yesterday", "no-timestamp", "future-timestamp"])
def test_an_unusable_opra_quote_falls_back_to_indicative_warns_and_counts(convexity_db, caplog, opra, request):
    kind = KIND_OF[request.node.callspec.id]
    pid = _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, opra)
    broker = _FakeBroker()
    with caplog.at_level(logging.WARNING):
        res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit"] for s in broker.sells] == [0.06], "an unusable OPRA quote stopped the exit or priced it"
    assert (res.exit_feed_fallback, res.orphaned) == (1, 0)
    warn = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "exit feed" in r.getMessage()]
    assert len(warn) == 1 and C in warn[0] and "opra quote unusable" in warn[0] and "the indicative quote" in warn[0]
    assert f"{C}: [{kind}] " in warn[0] and res.exit_feed_fallback_kinds == {kind: 1}   # #584: the reason's kind
    note = _exit_quote(convexity_db, pid)
    assert note["feed"] == "indicative" and note["legs"][C]["unusable"] and note["legs"][C]["unusable_kind"] == kind
    assert _row(convexity_db, pid, "mark")["mark"] == pytest.approx(0.065)


def test_a_fresh_quote_at_a_configured_age_bound_is_usable():
    _, _, exits = _providers({C: (0.01, 0.02)}, {C: (0.06, 0.07, NOW - timedelta(seconds=120))}, max_age_s=120)
    assert (exits.option_bid(C), exits.feed_of(C), exits.fallbacks) == (0.06, "opra", 0)


def test_a_configured_positive_age_bound_still_enforces(convexity_db, caplog):
    pid = _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, {C: (0.30, 0.34, STALE)}, max_age_s=120)
    broker = _FakeBroker()
    with caplog.at_level(logging.WARNING):
        res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit"] for s in broker.sells] == [0.06] and res.exit_feed_fallback == 1
    assert any("max 120s, today's session" in r.getMessage() for r in caplog.records)
    assert res.exit_feed_fallback_kinds == {"too_old": 1}
    assert _exit_quote(convexity_db, pid)["feed"] == "indicative"


@pytest.mark.parametrize("age_s", [900, 3600])
def test_a_same_session_quote_minutes_or_hours_old_is_used_with_no_age_bound(convexity_db, caplog, age_s):
    # #584 N2 measurement (2026-12-18, ~/drill-2026-12/quote_age.csv): a thin contract's OPRA NBBO stands unchanged
    # for minutes to hours (TITN median 104 s, PL median 2784 s), and the indicative quote carries the same timestamp.
    # The shipped default (no intra-session bound) uses that standing two-sided quote: it is the market.
    pid = _open(convexity_db)
    _, marks, exits = _providers({C: (0.01, 0.02)}, {C: (0.06, 0.07, NOW - timedelta(seconds=age_s))})
    broker = _FakeBroker()
    with caplog.at_level(logging.WARNING):
        res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit"] for s in broker.sells] == [0.06], "a standing same-session OPRA quote was not used"
    assert (res.exit_feed_fallback, res.orphaned) == (0, 0)
    assert not [r for r in caplog.records if "exit feed" in r.getMessage()]
    note = _exit_quote(convexity_db, pid)
    assert note["feed"] == "opra" and note["legs"][C]["age_s"] == float(age_s)   # the record still sizes the age


def test_the_profit_take_counts_one_fallback_though_it_reads_the_exit_feed_twice(convexity_db):
    _open(convexity_db, entry_pc=4.0)
    _, marks, exits = _providers({C: (0.40, 0.50)}, LAPSE)
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert [s["limit"] for s in broker.sells] == [0.40] and res.exit_feed_fallback == 1


def test_a_fallen_back_contract_reads_bid_and_mid_from_one_feed():
    # The vertical's short-leg ask is 2·mid − bid; a bid from one feed and a mid from the other would invent an ask.
    _, _, exits = _providers({C: (0.10, 0.20)}, {})
    assert (exits.option_mid(C), exits.option_bid(C), exits.feed_of(C), exits.fallbacks) == (
        pytest.approx(0.15), 0.10, "indicative", 1)


def test_the_opra_breaker_stops_pulling_after_its_budget():
    # An OPRA outage costs at most `failure_budget` timeouts per pass, then every exit falls back without a pull.
    syms = ["SOFI261224C00013500", "FCX261224C00050000", "RDW261224C00010000"]
    client = _TwoFeedClient({s: (0.06, 0.07) for s in syms}, TIMEOUT)
    marks = AlpacaQuoteProvider(client, option_feed=OptionsFeed.INDICATIVE)
    exits = build_exit_quote_provider(CFG["data_feed"], marks, lambda: AlpacaQuoteProvider(
        client, option_feed=OptionsFeed.OPRA, failure_budget=2), now=CLOCK.now)
    assert [exits.option_bid(s) for s in syms] == [0.06] * 3
    assert client.pulls.count(OptionsFeed.OPRA) == 2 and exits.fallbacks == 3


def test_an_untriggered_tick_never_reads_the_exit_feed(convexity_db):
    pid = _open(convexity_db, expiry="2027-06-17")   # no trigger
    client, marks, exits = _providers({C: D1_INDICATIVE}, LAPSE)
    res = _tick(convexity_db, marks, exits, broker=_FakeBroker())
    assert client.pulls == [OptionsFeed.INDICATIVE] and res.exit_feed_fallback == 0
    assert "exit_quote" not in (_row(convexity_db, pid, "rationale")["rationale"] or "")


# ── verticals: one feed for both legs (review F5) ──────────────────────────────────────────────────────────────────

def test_a_vertical_close_reads_both_legs_from_opra(convexity_db):
    pid = _open(convexity_db, short=SHORT)   # time-stop
    _, marks, exits = _providers({C: (0.01, 0.03), SHORT: (0.00, 0.02)}, {C: (0.30, 0.34), SHORT: (0.05, 0.09)})
    broker = _SpreadBroker()
    res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit_price"] for s in broker.spreads] == [0.21]   # long OPRA bid 0.30 − short OPRA ask 0.09
    assert (res.time_stopped, res.orphaned, res.exit_feed_fallback) == (1, 0, 0)
    assert set(_exit_quote(convexity_db, pid)["legs"]) == {C, SHORT}


def test_an_unusable_short_leg_on_opra_prices_both_legs_from_indicative(convexity_db):
    _open(convexity_db, short=SHORT)
    _, marks, exits = _providers({C: (0.20, 0.24), SHORT: (0.02, 0.04)}, {C: (0.30, 0.34), SHORT: (0.09, 0.05)})
    broker = _SpreadBroker()
    res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit_price"] for s in broker.spreads] == [0.16]   # indicative 0.20 − 0.04, never OPRA 0.30 − ind.
    assert res.exit_feed_fallback == 1 and exits.feed_of(C) == exits.feed_of(SHORT) == "indicative"


def test_a_vertical_close_priced_off_the_mark_is_counted_and_warned(convexity_db, caplog):
    _open(convexity_db, short=SHORT)
    # usable OPRA legs, but long bid 0.10 − short ask 0.15 ≤ 0: the close is priced off the mark (0.07)
    _, marks, exits = _providers({C: (0.10, 0.12), SHORT: (0.02, 0.06)}, {C: (0.10, 0.12), SHORT: (0.08, 0.15)})
    broker = _SpreadBroker()
    with caplog.at_level(logging.WARNING):
        res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit_price"] for s in broker.spreads] == [0.07] and res.exit_feed_fallback == 1
    assert any("priced off the mark" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    assert res.exit_feed_fallback_kinds == {"vertical_mark_credit": 1}


# ── config: a validated role, the shipped values, the stamp ────────────────────────────────────────────────────────

def test_the_shipped_config_reads_exits_from_opra_and_marks_from_indicative():
    cfg = json.loads((REPO / "config.json").read_text())
    df = cfg["data_feed"]
    assert (df["option_monitor"], df["option_exit"]) == ("indicative", "opra")
    assert cfg["monitor"]["exit_quote_max_age_s"] is None   # same-session only (2026-12-18 measurement)
    feeds.validate(df)
    stamp = json.loads(config_loader.data_feed_stamp({"data_feed": df}))
    assert stamp["option_exit"] == "opra"   # record-segmenting: runs.data_feed moves on every run
    # data_feed and monitor are outside the frame (not pinned to a literal: #576 moves the frame at the same boundary)
    flipped = {**cfg, "data_feed": {**df, "option_exit": "indicative"}, "monitor": {"exit_quote_max_age_s": 1}}
    assert config_loader.frame_version(flipped) == config_loader.frame_version(cfg)


def _load_with(tmp_path, monkeypatch, edit):
    cfg = json.loads((REPO / "config.json").read_text())
    edit(cfg)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    monkeypatch.setattr(config_loader, "CONFIG_PATH", path)
    monkeypatch.setenv("DRAMATIC_SKIP_DOTENV", "1")  # don't read the real .env
    config_loader.load_config.cache_clear()
    try:
        return cfg, config_loader.load_config()
    finally:
        config_loader.load_config.cache_clear()


def test_an_unknown_option_exit_fails_closed_at_load(tmp_path, monkeypatch):
    with pytest.raises(config_loader.ConfigError, match="option_exit"):
        _load_with(tmp_path, monkeypatch, lambda c: c["data_feed"].__setitem__("option_exit", "oprah"))


def test_load_config_defaults_a_missing_option_exit_to_the_mark_feed(tmp_path, monkeypatch):
    cfg, got = _load_with(tmp_path, monkeypatch, lambda c: c["data_feed"].pop("option_exit"))
    assert got["data_feed"]["option_exit"] == cfg["data_feed"]["option_monitor"] == "indicative"


def test_a_config_without_option_exit_reads_exits_from_the_mark_feed():
    client = _TwoFeedClient({C: D1_INDICATIVE}, LAPSE)
    marks = AlpacaQuoteProvider(client, option_feed=OptionsFeed.INDICATIVE)
    assert build_exit_quote_provider({"option_monitor": "indicative"}, marks, lambda: 1 / 0, now=CLOCK.now) is marks


def test_the_regime_readout_shows_the_exit_feed_and_none_before_it_was_stamped(convexity_db):
    import dashboard_data as dd

    for df in ('{"option_monitor": "indicative"}', '{"option_monitor": "indicative", "option_exit": "opra"}'):
        convexity_db.execute("INSERT INTO runs(started_at, mode, data_feed) VALUES (datetime('now'), 'PAPER', ?)",
                             (df,))
        convexity_db.commit()
        got = dd.regime_panel(convexity_db, {})["feeds"]
        assert (got["option_monitor"], got["option_exit"]) == ("indicative", json.loads(df).get("option_exit"))


# ── the L2 wiring (run_once on a fake Alpaca client) ───────────────────────────────────────────────────────────────

def _spy_books(monkeypatch, seen, fallbacks=2, kinds=None):
    def monitor(**kw):
        seen["monitor"] = kw
        return MonitorResult(exit_feed_fallback=fallbacks, exit_feed_fallback_kinds=dict(kinds or {}))

    def shadow(**kw):
        seen["shadow"] = kw
        return orchestrator.shadow_book.ShadowMonitorResult()

    def basket(**kw):
        seen["3A/3B"] = kw
        return orchestrator.fixed_basket.FixedBasketMonitorResult()

    monkeypatch.setattr(orchestrator, "monitor_positions", monitor)
    monkeypatch.setattr(orchestrator.shadow_book, "mark_shadow_positions", shadow)
    monkeypatch.setattr(orchestrator.fixed_basket, "mark_fixed_basket_positions", basket)


def test_run_once_passes_opra_exits_beside_indicative_marks_and_notes_fallbacks(live, monkeypatch):  # noqa: F811
    seen: dict = {}
    _spy_books(monkeypatch, seen)
    live.run([True], monitor_only=True)
    marks, exits = seen["monitor"]["quote_provider"], seen["monitor"]["exit_quote_provider"]
    assert isinstance(exits, FallbackQuoteProvider) and exits._fallback is marks
    assert exits._primary._option_feed == OptionsFeed.OPRA and marks._option_feed == OptionsFeed.INDICATIVE
    assert exits._max_age == live.cfg["monitor"]["exit_quote_max_age_s"] and exits._primary._failure_budget == 3
    # the null books keep the indicative provider (option A); the shares basket reads no option quotes
    assert seen["shadow"]["quote_provider"] is marks and seen["3A/3B"]["quote_provider"] is marks
    conn = state.connect(live.path)
    note = conn.execute("SELECT note FROM runs ORDER BY id DESC LIMIT 1").fetchone()["note"]
    assert "exit_feed_fallback=2" in note


def test_run_once_survives_a_failed_fallback_run_note(live, monkeypatch):  # noqa: F811
    _spy_books(monkeypatch, {})

    def boom(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(orchestrator, "append_run_note", boom)
    live.run([True], monitor_only=True)   # reaches the end-of-cycle stop: the note never broke the cycle


def test_the_alpaca_client_carries_the_quote_timestamp_and_ask():
    from types import SimpleNamespace

    from data.alpaca_client import AlpacaClient

    client = AlpacaClient.__new__(AlpacaClient)   # no network: only the chain read is replaced
    snap = SimpleNamespace(latest_quote=SimpleNamespace(bid_price=0.06, ask_price=0.07, timestamp=FRESH))
    client.get_option_chain = lambda underlying, feed=None: {C: snap, SHORT: SimpleNamespace(latest_quote=None)}
    assert client.option_quote_tuples("SOFI", feed=OptionsFeed.OPRA) == [
        {"symbol": C, "bid": 0.06, "ask": 0.07, "ts": FRESH},
        {"symbol": SHORT, "bid": None, "ask": None, "ts": None}]


def test_a_quote_from_an_earlier_session_is_stale_whatever_the_age_bound():
    # Yesterday's last print (15:59 ET, ~18 h before the D1 tick) under a generous bound is still not today's market.
    client = _TwoFeedClient({C: (0.06, 0.07)}, {C: (0.30, 0.34, datetime(2026, 12, 16, 20, 59, tzinfo=UTC))})
    marks = AlpacaQuoteProvider(client, option_feed=OptionsFeed.INDICATIVE)
    exits = FallbackQuoteProvider(AlpacaQuoteProvider(client, option_feed=OptionsFeed.OPRA), marks,
                                  now=CLOCK.now, max_age_s=86400)
    assert (exits.option_bid(C), exits.feed_of(C), exits.fallbacks) == (0.06, "indicative", 1)


# ── round 2 (#584 review N1/N2, L1–L4) ─────────────────────────────────────────────────────────────────────────────

def test_a_mark_only_pass_counts_its_stale_fallbacks_apart_without_a_warning(convexity_db, caplog):
    # N1: on a closed-market (pre-open) pass the last OPRA quote can be from the previous session (here yesterday's).
    # The deferred time-stop still gets its sellable count, but the fallback is INFO and counted apart, not the
    # in-session signal.
    _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, {C: (0.06, 0.07, YESTERDAY)})
    with caplog.at_level(logging.INFO):
        res = _tick(convexity_db, marks, exits, broker=_FakeBroker(), mark_only=True)
    assert (res.deferred, res.exit_feed_fallback, res.exit_feed_fallback_mark_only) == (1, 0, 1)
    feed_logs = [r for r in caplog.records if "exit feed:" in r.getMessage()]
    assert [r.levelno for r in feed_logs] == [logging.INFO] and "mark-only pass" in feed_logs[0].getMessage()


def test_the_same_provider_warns_again_once_the_pass_is_in_session(convexity_db):
    _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, LAPSE)
    _tick(convexity_db, marks, exits, broker=_FakeBroker(), mark_only=True)
    res = _tick(convexity_db, marks, exits, broker=_FakeBroker())
    assert (res.exit_feed_fallback, res.exit_feed_fallback_mark_only) == (1, 0)


def test_the_age_bound_is_in_the_data_feed_stamp_only_when_exits_read_their_own_feed():
    cfg = json.loads((REPO / "config.json").read_text())
    shipped = config_loader.data_feed_stamp(cfg)
    assert '"option_exit_max_age_s": null' in shipped and json.loads(shipped)["option_exit_max_age_s"] is None
    absent = {**cfg, "monitor": {}}   # the key missing means the default: no intra-session bound, stamped null
    assert json.loads(config_loader.data_feed_stamp(absent))["option_exit_max_age_s"] is None
    moved = {**cfg, "monitor": {**cfg["monitor"], "exit_quote_max_age_s": 90}}
    assert json.loads(config_loader.data_feed_stamp(moved))["option_exit_max_age_s"] == 90.0
    same = {**cfg, "data_feed": {**cfg["data_feed"], "option_exit": "indicative"}}
    assert "option_exit_max_age_s" not in json.loads(config_loader.data_feed_stamp(same))
    pre = {"data_feed": {"option_monitor": "indicative", "option_gate": "opra"}}   # a pre-#583 block: unchanged
    assert config_loader.data_feed_stamp(pre) == '{"option_gate": "opra", "option_monitor": "indicative"}'


def test_a_stale_quote_records_its_age_in_the_warning_and_the_exit_record(convexity_db, caplog):
    pid = _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, {C: (0.06, 0.07, STALE)}, max_age_s=120)
    with caplog.at_level(logging.WARNING):
        _tick(convexity_db, marks, exits, broker=_FakeBroker())
    assert any("stale age=121s" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    leg = _exit_quote(convexity_db, pid)["legs"][C]
    assert leg["age_s"] == 121.0 and leg["unusable"].startswith("stale age=121s")


def test_a_200kb_error_body_is_cut_before_it_is_stored_or_logged(convexity_db, caplog):
    huge = APIError('{"message":"' + "x" * 200_000 + '"}')
    pid = _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, huge)
    with caplog.at_level(logging.INFO):
        _tick(convexity_db, marks, exits, broker=_FakeBroker())
    leg = _exit_quote(convexity_db, pid)["legs"][C]
    assert len(leg["opra"]) < 400 and len(leg["unusable"]) < 400 and leg["opra"].endswith("chars]")
    assert max(len(r.getMessage()) for r in caplog.records) < 2000


def test_a_profit_take_vetoed_on_the_mark_feed_never_pulls_the_exit_feed(convexity_db):
    # L2: the junk indicative quote is refused on the mark feed's bid; nothing read OPRA, so nothing pulls or counts it.
    pid = _open(convexity_db, entry_pc=30.0)
    client, marks, exits = _providers({C: (0.0, 10.0)}, LAPSE)
    res = _tick(convexity_db, marks, exits, broker=_FakeBroker(), config=PT_CFG)
    assert res.pt_unsellable_bid == 1 and res.exit_feed_fallback == 0
    assert OptionsFeed.OPRA not in client.pulls
    note = _exit_quote(convexity_db, pid)
    assert note["feed"] is None and note["legs"][C]["opra"] == "not read"
    assert note["legs"][C]["indicative"]["bid"] == 0.0


def test_a_dry_run_time_stop_never_pulls_the_exit_feed(convexity_db):
    pid = _open(convexity_db)
    client, marks, exits = _providers({C: D1_INDICATIVE}, LAPSE)
    res = _tick(convexity_db, marks, exits, dry_run=True)
    assert res.closed == 1 and res.exit_feed_fallback == 0 and OptionsFeed.OPRA not in client.pulls
    assert _exit_quote(convexity_db, pid)["feed"] is None


def test_a_vertical_re_decides_a_contract_a_single_leg_row_decided_earlier(convexity_db):
    # L3: row 1, a single leg on C, reads C on OPRA (usable) and sells there. Row 2, a vertical +C/−SHORT whose short
    # leg is crossed on OPRA, must price BOTH legs from indicative, not reuse row 1's OPRA decision for C.
    _open(convexity_db)
    _open(convexity_db, short=SHORT)
    _, marks, exits = _providers({C: (0.20, 0.24), SHORT: (0.02, 0.04)}, {C: (0.30, 0.34), SHORT: (0.09, 0.05)})
    broker = _SpreadBroker()
    res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit"] for s in broker.sells] == [0.30]                 # row 1 on OPRA
    assert [s["limit_price"] for s in broker.spreads] == [0.16]          # row 2: indicative 0.20 − 0.04
    assert res.exit_feed_fallback == 1


def test_a_fallback_counts_once_per_position_not_per_leg(convexity_db):
    _open(convexity_db, short=SHORT)
    _, marks, exits = _providers({C: (0.20, 0.24), SHORT: (0.02, 0.04)}, LAPSE)
    res = _tick(convexity_db, marks, exits, broker=_SpreadBroker())
    assert res.exit_feed_fallback == 1 and exits.fallbacks == 1


def test_the_exit_record_never_raises_into_the_exit(convexity_db, caplog):
    class _Raising(FallbackQuoteProvider):
        def snapshot(self, contracts):
            raise RuntimeError("record broke " + "y" * 5000)

    pid = _open(convexity_db)
    client = _TwoFeedClient({C: D1_INDICATIVE}, {C: D1_OPRA})
    marks = AlpacaQuoteProvider(client, option_feed=OptionsFeed.INDICATIVE)
    exits = _Raising(AlpacaQuoteProvider(client, option_feed=OptionsFeed.OPRA), marks, now=CLOCK.now)
    broker = _FakeBroker()
    with caplog.at_level(logging.WARNING):
        res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit"] for s in broker.sells] == [0.06] and res.closing == 1
    msgs = [r.getMessage() for r in caplog.records if "exit quote record failed" in r.getMessage()]
    assert len(msgs) == 1 and len(msgs[0]) < 500
    assert "exit_quote" not in (_row(convexity_db, pid, "rationale")["rationale"] or "")


def test_snapshot_never_raises():
    class _Boom:
        def option_quote(self, c):
            raise RuntimeError("indicative down")

    _, _, exits = _providers({C: D1_INDICATIVE}, {C: D1_OPRA})
    exits._fallback = _Boom()
    assert exits.snapshot([C])["legs"][C]["indicative"] == "read failed: indicative down"
    assert "error" in exits.snapshot([])


def test_run_once_reads_the_configured_age_bound_and_notes_no_mark_only_fallbacks(live, monkeypatch):  # noqa: F811
    seen: dict = {}
    _spy_books(monkeypatch, seen, fallbacks=0)

    def monitor(**kw):
        seen["monitor"] = kw
        return MonitorResult(exit_feed_fallback=0, exit_feed_fallback_mark_only=3)

    monkeypatch.setattr(orchestrator, "monitor_positions", monitor)
    live.cfg["monitor"] = {"exit_quote_max_age_s": 45}
    live.run([True], monitor_only=True)
    assert seen["monitor"]["exit_quote_provider"]._max_age == 45
    conn = state.connect(live.path)
    note = conn.execute("SELECT note FROM runs ORDER BY id DESC LIMIT 1").fetchone()["note"]
    assert "exit_feed_fallback" not in (note or "")
    assert json.loads(conn.execute("SELECT data_feed FROM runs ORDER BY id DESC LIMIT 1").fetchone()[0])[
        "option_exit_max_age_s"] == 45.0


def test_a_failing_exit_read_is_kept_for_the_pass_not_repeated_per_position(convexity_db):
    # Two triggered rows on the same contract while OPRA times out: each position decides afresh (L3), but the failed
    # read is kept for the pass, so the timeout is paid once, not once per position.
    _open(convexity_db)
    _open(convexity_db)
    client, marks, exits = _providers({C: (0.06, 0.07)}, TIMEOUT)
    res = _tick(convexity_db, marks, exits, broker=_FakeBroker())
    assert client.pulls.count(OptionsFeed.OPRA) == 1 and res.exit_feed_fallback == 2


# ── round 4 (#584 final review lows) ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("bad", ["2m", True, 0, -5, float("nan"), "120"])
def test_a_bad_exit_quote_age_bound_fails_closed_at_load(tmp_path, monkeypatch, bad):
    with pytest.raises(config_loader.ConfigError, match="exit_quote_max_age_s"):
        _load_with(tmp_path, monkeypatch, lambda c: c["monitor"].__setitem__("exit_quote_max_age_s", bad))


@pytest.mark.parametrize("good", [None, 45, 120.5])
def test_null_or_a_positive_exit_quote_age_bound_loads(tmp_path, monkeypatch, good):
    _, got = _load_with(tmp_path, monkeypatch, lambda c: c["monitor"].__setitem__("exit_quote_max_age_s", good))
    assert got["monitor"]["exit_quote_max_age_s"] == good


def test_a_monitor_block_that_is_not_an_object_fails_closed_at_load(tmp_path, monkeypatch):
    with pytest.raises(config_loader.ConfigError, match="config.monitor"):
        _load_with(tmp_path, monkeypatch, lambda c: c.__setitem__("monitor", "120"))


def test_the_run_note_and_monitor_line_carry_the_fallback_reason_kinds(live, monkeypatch, caplog):  # noqa: F811
    seen: dict = {}
    _spy_books(monkeypatch, seen, fallbacks=3, kinds={"earlier_session": 2, "read_failed": 1})
    with caplog.at_level(logging.INFO):
        live.run([True], monitor_only=True)
    conn = state.connect(live.path)
    note = conn.execute("SELECT note FROM runs ORDER BY id DESC LIMIT 1").fetchone()["note"]
    assert "exit_feed_fallback=3 (earlier_session:2, read_failed:1) (exit quotes read from indicative, not opra)" in note
    assert any("exit_feed_fallback=3 (earlier_session:2, read_failed:1)" in r.getMessage() for r in caplog.records)


def test_a_vertical_with_two_unusable_kinds_counts_once_per_kind_and_once_in_total(convexity_db):
    _open(convexity_db, short=SHORT)   # time-stop
    _, marks, exits = _providers({C: (0.20, 0.24), SHORT: (0.02, 0.04)},
                                 {C: (0.30, 0.34, YESTERDAY), SHORT: (0.09, 0.05)})
    res = _tick(convexity_db, marks, exits, broker=_SpreadBroker())
    assert res.exit_feed_fallback == 1
    assert res.exit_feed_fallback_kinds == {"crossed": 1, "earlier_session": 1}


def test_a_mark_only_fallback_counts_its_kind_apart():
    _, _, exits = _providers({C: (0.06, 0.07)}, {C: (0.06, 0.07, YESTERDAY)})
    exits.mark_only_pass = True
    exits.option_bid(C)
    assert (dict(exits.fallback_kinds), dict(exits.fallback_kinds_mark_only)) == ({}, {"earlier_session": 1})


def test_a_reused_provider_reports_each_tick_its_own_fallback_kinds(convexity_db):
    _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, LAPSE)
    first = _tick(convexity_db, marks, exits, broker=_FakeBroker())   # sells row 1 off the indicative quote
    _open(convexity_db)                                                 # a second row triggers on the next tick
    second = _tick(convexity_db, marks, exits, broker=_FakeBroker())
    assert (first.exit_feed_fallback, second.exit_feed_fallback) == (1, 1)
    assert first.exit_feed_fallback_kinds == second.exit_feed_fallback_kinds == {"read_failed": 1}
