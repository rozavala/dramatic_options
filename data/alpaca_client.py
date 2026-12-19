"""Alpaca client wrapper — READ-ONLY (Phase 0 + Phase 1 reads).

Exposes only read primitives: account, clock, positions, stock bars, news, and the
option chain. There is deliberately NO order-submission path here ("no trading logic"
until Phase 2); the Phase-0 guardrail test asserts no submit surface exists.

Signatures verified against alpaca-py==0.43.4:
  - TradingClient(api_key, secret_key, paper=True) → get_account/get_clock/get_all_positions
  - StockHistoricalDataClient(api_key, secret_key) → get_stock_bars(StockBarsRequest)
  - NewsClient(api_key, secret_key) → get_news(NewsRequest)
  - OptionHistoricalDataClient(api_key, secret_key) → get_option_chain(OptionChainRequest)

Every alpaca-py REST client this project builds goes through :func:`with_request_timeout` (#554): alpaca-py
0.43.4's ``RESTClient`` sends ``self._session.request(...)`` with no ``timeout``, so one stalled read could hold a
unit until systemd's limit (DEV's L1 hung 17 min on 2026-11-30). ``tests/test_alpaca_timeout.py`` fails on a raw
construction anywhere in the repo.
"""

from __future__ import annotations

import math
from typing import Any

import requests
from alpaca.common.rest import RESTClient
from alpaca.data.enums import Adjustment, DataFeed, OptionsFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.historical.news import NewsClient
from alpaca.data.historical.option import OptionHistoricalDataClient
from alpaca.data.requests import NewsRequest, OptionChainRequest, StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.trading.client import TradingClient
from requests.adapters import HTTPAdapter

# (connect, read) seconds. Read is per socket read (time to the first byte, then between bytes), not the whole
# call; a paginated chain read is one request per page. Overridden by config.json ``alpaca_http`` (#554).
DEFAULT_CONNECT_TIMEOUT_S = 10.0
DEFAULT_READ_TIMEOUT_S = 30.0


MAX_TIMEOUT_S = 120.0     # a value above this is a typo, not a tuning: refused
_HTTP_KEYS = frozenset({"connect_timeout_s", "read_timeout_s"})


def alpaca_timeout(config: dict | None) -> tuple[float, float]:
    """The (connect, read) request timeout from ``config["alpaca_http"]``, defaulting each to the constants above.

    Raises ``ValueError`` (fail-closed, never an unbounded or silently-defaulted read) on: a block that isn't an
    object, an unknown key (``_comment*`` keys aside — a misspelt key would otherwise be ignored), a value that
    isn't a number (a bool or a string included), or one not in (0, ``MAX_TIMEOUT_S``]."""
    http = (config or {}).get("alpaca_http")
    if http is None:
        http = {}
    if not isinstance(http, dict):
        raise ValueError(f"alpaca_http must be an object, got {http!r}")
    unknown = sorted(k for k in http if not str(k).startswith("_") and k not in _HTTP_KEYS)
    if unknown:
        raise ValueError(f"alpaca_http: unknown key(s) {unknown} (expected {sorted(_HTTP_KEYS)})")
    return _validated((http.get("connect_timeout_s", DEFAULT_CONNECT_TIMEOUT_S),
                       http.get("read_timeout_s", DEFAULT_READ_TIMEOUT_S)))


def _validated(timeout) -> tuple[float, float]:
    values = tuple(timeout)
    if len(values) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
        raise ValueError(f"alpaca request timeout must be two numbers (connect, read), got {timeout!r}")
    if not all(math.isfinite(v) and 0 < v <= MAX_TIMEOUT_S for v in values):
        raise ValueError(f"alpaca request timeout must be in (0, {MAX_TIMEOUT_S:g}] s, got {timeout!r}")
    return float(values[0]), float(values[1])


class _DefaultTimeoutAdapter(HTTPAdapter):
    """An ``HTTPAdapter`` that sends any request made without a ``timeout`` with this default (connect, read).
    Retries stay at requests' default (none; a read is never re-sent): an order submit that timed out may have
    reached the broker, so it must never be resent here."""

    def __init__(self, timeout: tuple[float, float]) -> None:
        super().__init__()
        self.default_timeout = timeout

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):  # noqa: ANN001
        return super().send(request, stream=stream, timeout=self.default_timeout if timeout is None else timeout,
                            verify=verify, cert=cert, proxies=proxies)


def with_request_timeout(client, timeout: tuple[float, float] | None = None):  # noqa: ANN001, ANN201
    """Give an alpaca-py REST client a default (connect, read) timeout on every request, and return it (#554).

    Mounts :class:`_DefaultTimeoutAdapter` on the client's ``requests.Session`` (alpaca-py 0.43.4 keeps one per
    client at ``_session`` and sends every call through it), so a stalled read raises ``requests``'
    ``ReadTimeout`` / ``ConnectTimeout`` through the caller's existing error handling instead of hanging. If a
    real alpaca-py client has no ``requests.Session`` there (its internals changed), this raises ``TypeError``
    rather than hand back an unbounded client. A test double (not a ``RESTClient``) is returned unchanged."""
    timeout = _validated(timeout or (DEFAULT_CONNECT_TIMEOUT_S, DEFAULT_READ_TIMEOUT_S))
    if not isinstance(client, RESTClient):
        return client
    session = getattr(client, "_session", None)
    if not isinstance(session, requests.Session):
        raise TypeError(f"{type(client).__name__} has no requests.Session at ._session (alpaca-py internals "
                        "changed?); refusing to build an Alpaca client without a request timeout (#554)")
    adapter = _DefaultTimeoutAdapter(timeout)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return client


class AlpacaClient:
    """Thin read-only wrapper around alpaca-py's trading + market-data clients."""

    def __init__(self, api_key: str, secret_key: str, *, paper: bool = True,
                 timeout: tuple[float, float] | None = None) -> None:
        self.paper = paper
        self._trading = with_request_timeout(TradingClient(api_key, secret_key, paper=paper), timeout)
        self._data = with_request_timeout(StockHistoricalDataClient(api_key, secret_key), timeout)
        self._news = with_request_timeout(NewsClient(api_key, secret_key), timeout)
        self._options = with_request_timeout(OptionHistoricalDataClient(api_key, secret_key), timeout)

    # ── Account / status (read-only) ──────────────────────────────────────
    def get_account(self) -> Any:
        return self._trading.get_account()

    def get_equity(self) -> float:
        """Account equity as a float."""
        return float(self.get_account().equity)

    def get_clock(self) -> Any:
        return self._trading.get_clock()

    def is_market_open(self) -> bool:
        return bool(self.get_clock().is_open)

    def get_positions(self) -> list[Any]:
        return self._trading.get_all_positions()

    def get_asset(self, symbol: str) -> Any:
        """The venue's CURRENT asset record (``status``, ``tradable``) — a live read, never point-in-time (#458)."""
        return self._trading.get_asset(symbol)

    # ── Market data (read-only) ───────────────────────────────────────────
    def get_stock_bars(
        self,
        symbols,
        start,
        end=None,
        timeframe: TimeFrame | None = None,
        adjustment: Adjustment = Adjustment.ALL,
        feed: DataFeed = DataFeed.IEX,
    ):
        """Historical stock bars for one or more symbols.

        ``adjustment`` defaults to ALL (split + dividend) so forward-return labels and
        momentum aren't distorted by corporate actions on these names. ``feed`` defaults to
        IEX: the free/paper data plan cannot query recent SIP data ("subscription does not
        permit querying recent SIP data"), and IEX daily history is sufficient for the
        divergence signal. Switch to SIP/OPRA only on a paid feed before live.
        """
        req = StockBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=timeframe or TimeFrame.Day,
            start=start,
            end=end,
            adjustment=adjustment,
            feed=feed,
        )
        return self._data.get_stock_bars(req)

    def get_news(self, symbols, start, end=None, *, limit: int = 50):
        """Historical news articles for one or more symbols (read-only)."""
        req = NewsRequest(
            symbols=",".join(symbols) if isinstance(symbols, (list, tuple)) else symbols,
            start=start,
            end=end,
            limit=limit,
            include_content=False,
            exclude_contentless=False,
        )
        return self._news.get_news(req)

    def get_option_chain(self, underlying: str, *, feed: OptionsFeed = OptionsFeed.INDICATIVE):
        """Option chain snapshot for an underlying (live watchlist liquidity gate only).

        Uses the INDICATIVE (free) feed by default. There is no historical option-chain
        path here on purpose: point-in-time option liquidity back to 2022 does not exist, so
        the backtest must never gate on it (plan §B1).
        """
        req = OptionChainRequest(underlying_symbol=underlying, feed=feed)
        return self._options.get_option_chain(req)

    def option_quote_tuples(self, underlying: str, *, feed: OptionsFeed = OptionsFeed.INDICATIVE):
        """Current chain flattened to ``[{symbol, bid, ask, ts}, ...]`` (FSSD §8b tradability #1).

        A *current-snapshot* read for the option-tradability CEILING — never point-in-time
        (historical option liquidity does not exist on this stack). Returns the latest_quote
        bid/ask per contract and its ``timestamp`` as ``ts`` (#583: the exit feed's freshness test);
        contracts without a quote get None bid/ask/ts.
        """
        chain = self.get_option_chain(underlying, feed=feed)
        items = chain.items() if hasattr(chain, "items") else []
        out = []
        for osym, snap in items:
            lq = getattr(snap, "latest_quote", None)
            out.append({
                "symbol": osym,
                "bid": getattr(lq, "bid_price", None) if lq else None,
                "ask": getattr(lq, "ask_price", None) if lq else None,
                "ts": getattr(lq, "timestamp", None) if lq else None,
            })
        return out
