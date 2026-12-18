"""#583 (operator word 2026-12-17, option A): the real book's EXIT decisions and sell limits read OPRA; marks don't.

On the first exit ever attempted (the #466 drill, D1, 2026-12-17) the L2 monitor read the indicative feed for both the
mark and the exit: indicative quoted SOFI261224C00013500 at 0.01/0.02 while OPRA showed 0.06/0.07 on the same contract
at the same second, so the #537 floor (min_close_bid 0.05) refused to sell a sellable contract. Now
``data_feed.option_exit = "opra"`` feeds every exit decision (``sellable_bid``, ``_sellable``, the single leg's bid
test and SELL_TO_CLOSE limit, the vertical's long-leg test and close credit) while the mark, P&L and the triggers stay
on ``option_monitor``. An unusable OPRA quote (entitlement lapse, error, empty) falls back per contract to the
indicative quote, logged at WARNING and counted (``exit_feed_fallback``, the Monitor line and the run note).

Both feeds come through the real ``AlpacaQuoteProvider`` over one fake client whose ``option_quote_tuples`` answers
per feed, as the orchestrator builds them (two providers on one client).
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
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
C = "SOFI261224C00013500"                                  # the D1 contract
SHORT = "SOFI261224C00015000"
FAR = "2026-12-24"
D1_INDICATIVE, D1_OPRA = (0.01, 0.02), (0.06, 0.07)        # the same second, both current (#583's evidence)
CFG = {"convexity_exits": {"profit_take_multiple": 0.1, "time_stop_dte": 21, "min_close_bid": 0.05},
       "data_feed": {"option_monitor": "indicative", "option_exit": "opra"}}
PT_CFG = {**CFG, "convexity_exits": {**CFG["convexity_exits"], "time_stop_dte": 0}}   # profit-take only
# The Alpaca market-data entitlement error (the shape tests/test_feeds.py pins for SIP; classify → "entitlement").
LAPSE = APIError('{"code":40410000,"message":"subscription does not permit querying recent OPRA data"}')


class _TwoFeedClient:
    """The read-only client surface both ``AlpacaQuoteProvider``s use, answering per ``feed`` (one chain pull per
    underlying per provider, the real ``option_quote_tuples`` row shape). ``opra`` may be an exception to raise."""

    def __init__(self, indicative: dict, opra) -> None:
        self._q = {OptionsFeed.INDICATIVE: indicative, OptionsFeed.OPRA: opra}
        self.pulls: list[OptionsFeed] = []

    def option_quote_tuples(self, underlying, *, feed=OptionsFeed.INDICATIVE):
        self.pulls.append(feed)
        q = self._q[feed]
        if isinstance(q, BaseException):
            raise q
        return [{"symbol": s, "bid": b, "ask": a} for s, (b, a) in q.items() if s.startswith(underlying)]


def _providers(indicative: dict, opra, config=CFG):
    client = _TwoFeedClient(indicative, opra)
    marks = AlpacaQuoteProvider(client, option_feed=OptionsFeed.INDICATIVE)
    exits = build_exit_quote_provider(config["data_feed"], marks,
                                      lambda: AlpacaQuoteProvider(client, option_feed=OptionsFeed.OPRA))
    return client, marks, exits


def _open(conn, *, entry_pc=7.0, expiry=FAR, short=None, contracts=1):
    return state.record_convexity_position(
        conn, run_id=None, opened_at="2026-12-17T15:04:19+00:00", theme="t", symbol="SOFI", direction="bullish",
        structure_kind="C", contract_symbol=C, expiry=expiry, strike=13.5, dte=7, moneyness=0.086,
        contracts=contracts, entry_premium_per_contract=entry_pc, total_premium=contracts * entry_pc,
        short_contract_symbol=short, short_strike=(15.0 if short else None))


def _tick(conn, marks, exits, *, broker, config=CFG, mark_only=False):
    return monitor_positions(conn=conn, clock=CLOCK, quote_provider=marks, exit_quote_provider=exits, config=config,
                             broker=broker, dry_run=False, mark_only=mark_only, underlying_price_of=lambda s: 12.43)


# ── the D1 case ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_d1_profit_take_sells_at_the_opra_bid_and_the_mark_stays_indicative(convexity_db):
    pid = _open(convexity_db)
    client, marks, exits = _providers({C: D1_INDICATIVE}, {C: D1_OPRA})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert [s["limit"] for s in broker.sells] == [0.06], "the D1 sell was refused or priced off the indicative bid"
    assert (res.profit_taken, res.pt_unsellable_bid, res.closing, res.exit_feed_fallback) == (1, 0, 1, 0)
    assert _row(convexity_db, pid, "mark")["mark"] == pytest.approx(0.015)   # the indicative mid: marks unchanged
    assert client.pulls == [OptionsFeed.INDICATIVE, OptionsFeed.OPRA]       # one pull per feed


def test_d1_time_stop_sells_at_the_opra_bid_instead_of_orphaning(convexity_db):
    pid = _open(convexity_db, entry_pc=500.0)   # no profit-take; 7 DTE ≤ 21 → the time-stop
    _, marks, exits = _providers({C: D1_INDICATIVE}, {C: D1_OPRA})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit"] for s in broker.sells] == [0.06]
    assert (res.time_stopped, res.orphaned, res.closing) == (1, 0, 1)
    assert "orphaned" not in (_row(convexity_db, pid, "rationale")["rationale"] or "")


def test_an_opra_bid_under_the_floor_is_unsellable_even_when_indicative_clears_it(convexity_db):
    # The sign flips (the 12-17 close: indicative 0.09 vs OPRA 0.06 on D1's contract). The real market decides.
    _open(convexity_db)
    _, marks, exits = _providers({C: (0.09, 0.10)}, {C: (0.04, 0.05)})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert broker.sells == [] and (res.pt_unsellable_bid, res.profit_taken) == (1, 0)


def test_an_opra_zero_bid_is_the_market_not_a_missing_quote(convexity_db):
    # PL at the 12-17 close: OPRA 0.00/0.05. A real 0.00 bid is unsellable; it must not fall back to a higher
    # indicative bid and sell on a price the market is not showing.
    _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, {C: (0.00, 0.05)})
    broker = _FakeBroker()
    res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert broker.sells == [] and (res.pt_unsellable_bid, res.exit_feed_fallback) == (1, 0)


def test_a_deferred_time_stop_counts_sellable_on_the_opra_bid(convexity_db):
    _open(convexity_db, entry_pc=500.0)
    _, marks, exits = _providers({C: D1_INDICATIVE}, {C: D1_OPRA})
    res = _tick(convexity_db, marks, exits, broker=_FakeBroker(), mark_only=True)
    assert (res.deferred, res.deferred_sellable) == (1, 1)


# ── the fallback: never blinded, never silent ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("opra", [LAPSE, {}, {C: (None, None)}, {C: (float("nan"), 0.07)}],
                         ids=["entitlement-lapse", "empty-chain", "no-quote", "nan-bid"])
def test_an_unusable_opra_quote_falls_back_to_indicative_warns_and_counts(convexity_db, caplog, opra):
    pid = _open(convexity_db)
    _, marks, exits = _providers({C: (0.06, 0.07)}, opra)
    broker = _FakeBroker()
    with caplog.at_level(logging.WARNING):
        res = _tick(convexity_db, marks, exits, broker=broker, config=PT_CFG)
    assert [s["limit"] for s in broker.sells] == [0.06], "an OPRA lapse stopped the exit"
    assert res.exit_feed_fallback == 1   # once per contract, though sellable_bid and the sell both read it
    warn = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "exit feed" in r.getMessage()]
    assert len(warn) == 1 and C in warn[0] and "indicative" in warn[0]
    assert _row(convexity_db, pid, "mark")["mark"] == pytest.approx(0.065)


def test_a_fallen_back_contract_reads_bid_and_mid_from_one_feed():
    # The vertical's short-leg ask is 2·mid − bid; a bid from one feed and a mid from the other would invent an ask.
    client = _TwoFeedClient({C: (0.10, 0.20)}, {})
    marks = AlpacaQuoteProvider(client, option_feed=OptionsFeed.INDICATIVE)
    fb = FallbackQuoteProvider(AlpacaQuoteProvider(client, option_feed=OptionsFeed.OPRA), marks)
    assert (fb.option_mid(C), fb.option_bid(C), fb.feed_of(C), fb.fallbacks) == (pytest.approx(0.15), 0.10,
                                                                                   "indicative", 1)


def test_a_vertical_close_reads_both_legs_from_opra(convexity_db):
    _open(convexity_db, entry_pc=500.0, short=SHORT)   # time-stop
    ind = {C: (0.01, 0.03), SHORT: (0.00, 0.02)}
    opra = {C: (0.30, 0.34), SHORT: (0.05, 0.09)}
    _, marks, exits = _providers(ind, opra)
    broker = _SpreadBroker()
    res = _tick(convexity_db, marks, exits, broker=broker)
    assert [s["limit_price"] for s in broker.spreads] == [0.21]   # long OPRA bid 0.30 − short OPRA ask 0.09
    assert (res.time_stopped, res.orphaned, res.exit_feed_fallback) == (1, 0, 0)


def test_an_untriggered_tick_never_reads_the_exit_feed(convexity_db):
    pid = _open(convexity_db, entry_pc=500.0, expiry="2027-06-17")   # no trigger
    client, marks, exits = _providers({C: D1_INDICATIVE}, LAPSE)
    res = _tick(convexity_db, marks, exits, broker=_FakeBroker())
    assert client.pulls == [OptionsFeed.INDICATIVE] and res.exit_feed_fallback == 0
    assert _row(convexity_db, pid, "mark")["mark"] == pytest.approx(0.015)


# ── config: a validated role, the shipped value, the stamp ─────────────────────────────────────────────────────────

def test_the_shipped_config_reads_exits_from_opra_and_marks_from_indicative():
    df = json.loads((REPO / "config.json").read_text())["data_feed"]
    assert (df["option_monitor"], df["option_exit"]) == ("indicative", "opra")
    feeds.validate(df)
    stamp = json.loads(config_loader.data_feed_stamp({"data_feed": df}))
    assert stamp["option_exit"] == "opra"   # record-segmenting: runs.data_feed moves on every run


def test_an_unknown_option_exit_fails_closed_at_load(tmp_path, monkeypatch):
    cfg = json.loads((REPO / "config.json").read_text())
    cfg["data_feed"]["option_exit"] = "oprah"
    bad = tmp_path / "config.json"
    bad.write_text(json.dumps(cfg))
    monkeypatch.setattr(config_loader, "CONFIG_PATH", bad)
    monkeypatch.setenv("DRAMATIC_SKIP_DOTENV", "1")  # don't read the real .env
    config_loader.load_config.cache_clear()
    try:
        with pytest.raises(config_loader.ConfigError, match="option_exit"):
            config_loader.load_config()
    finally:
        config_loader.load_config.cache_clear()


def test_load_config_defaults_a_missing_option_exit_to_the_mark_feed(tmp_path, monkeypatch):
    cfg = json.loads((REPO / "config.json").read_text())
    del cfg["data_feed"]["option_exit"]
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    monkeypatch.setattr(config_loader, "CONFIG_PATH", path)
    monkeypatch.setenv("DRAMATIC_SKIP_DOTENV", "1")
    config_loader.load_config.cache_clear()
    try:
        assert config_loader.load_config()["data_feed"]["option_exit"] == cfg["data_feed"]["option_monitor"]
    finally:
        config_loader.load_config.cache_clear()


def test_the_regime_readout_shows_the_exit_feed_and_none_before_it_was_stamped(convexity_db):
    import dashboard_data as dd

    for df in ('{"option_monitor": "indicative"}', '{"option_monitor": "indicative", "option_exit": "opra"}'):
        convexity_db.execute("INSERT INTO runs(started_at, mode, data_feed) VALUES (datetime('now'), 'PAPER', ?)",
                             (df,))
        convexity_db.commit()
        got = dd.regime_panel(convexity_db, {})["feeds"]
        assert (got["option_monitor"], got["option_exit"]) == ("indicative", json.loads(df).get("option_exit"))


def test_a_config_without_option_exit_reads_exits_from_the_mark_feed():
    client = _TwoFeedClient({C: D1_INDICATIVE}, LAPSE)
    marks = AlpacaQuoteProvider(client, option_feed=OptionsFeed.INDICATIVE)
    assert build_exit_quote_provider({"option_monitor": "indicative"}, marks, lambda: 1 / 0) is marks


# ── the L2 wiring (run_once on a fake Alpaca client) ───────────────────────────────────────────────────────────────

def test_run_once_passes_opra_exits_beside_indicative_marks_and_notes_fallbacks(live, monkeypatch):  # noqa: F811
    seen: dict = {}

    def monitor(**kw):
        seen["monitor"] = kw
        return MonitorResult(exit_feed_fallback=2)

    def shadow(**kw):
        seen["shadow"] = kw
        return orchestrator.shadow_book.ShadowMonitorResult()

    monkeypatch.setattr(orchestrator, "monitor_positions", monitor)
    monkeypatch.setattr(orchestrator.shadow_book, "mark_shadow_positions", shadow)
    live.run([True], monitor_only=True)
    marks, exits = seen["monitor"]["quote_provider"], seen["monitor"]["exit_quote_provider"]
    assert isinstance(exits, FallbackQuoteProvider) and exits._fallback is marks
    assert exits._primary._option_feed == OptionsFeed.OPRA and marks._option_feed == OptionsFeed.INDICATIVE
    assert seen["shadow"]["quote_provider"] is marks          # the null books keep the indicative exits (option A)
    conn = state.connect(live.path)
    note = conn.execute("SELECT note FROM runs ORDER BY id DESC LIMIT 1").fetchone()["note"]
    assert "exit_feed_fallback=2" in note
