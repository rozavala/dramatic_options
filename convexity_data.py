"""Chain/price providers for the paper loop (T1).

The loop depends on a small ``ChainProvider`` protocol (dependency injection → offline
tests). Two implementations:

  - ``AlpacaChainProvider`` — live: flattens the current Alpaca option chain into
    ``Contract`` rows (OSI parse + snapshot IV/greeks/quote) and pulls trailing closes for
    realized vol. Forward-only/current data — there is no historical-IV path (PREREG §4).
  - ``SyntheticChainProvider`` — deterministic fixtures so ``orchestrator.py --demo`` and a
    fresh operator (with their own themes) can exercise the full pipeline with no network.

``AlpacaChainProvider`` is exercised only against the live SDK (not in CI); the unit tests
use fakes/Synthetic.
"""

from __future__ import annotations

import logging
import math
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from clock import et_date
from convexity_gate import Contract
from options_tradability import parse_osi

log = logging.getLogger(__name__)
DEFAULT_MARK_FAILURE_BUDGET = 3

SNAPSHOT_SOURCE = "option_chain_snapshot"


def snapshot_record(symbol: str, chain: list[Contract], underlying_price: float | None,
                    as_of_dt: datetime) -> dict:
    """Compact, append-friendly snapshot of a chain's vol surface for IV-baseline accrual.

    Keeps only what an IV-rank/percentile baseline needs (PREREG §4b): the underlying price
    and, per contract carrying an IV, ``{expiry, kind, strike, iv}`` — bulky quotes/greeks are
    dropped. Carries an ISO ``ts`` so the point-in-time cache can store/read it by date.
    """
    surface = [
        {"expiry": c.expiry.isoformat(), "kind": c.kind, "strike": c.strike, "iv": c.iv}
        for c in chain
        if c.iv is not None and c.iv > 0
    ]
    return {
        "ts": as_of_dt.isoformat(),
        "symbol": symbol,
        "underlying_price": underlying_price,
        "n_contracts": len(chain),
        "surface": surface,
    }


def persist_chain_snapshot(cache, symbol: str, chain: list[Contract],
                           underlying_price: float | None, as_of_dt: datetime) -> None:
    """Append today's chain snapshot to the point-in-time cache (read-append-write).

    The cache stores one superset payload per ``(source, key)`` and replaces it on write, so
    accrual reads the existing records, appends the new one, and rewrites with a widened
    coverage window. Over months this builds the IV history the gate can later graduate onto.
    """
    existing = cache.read_between(SNAPSHOT_SOURCE, symbol, None, as_of_dt)
    record = snapshot_record(symbol, chain, underlying_price, as_of_dt)
    # One snapshot per calendar day: a same-day re-run replaces the day's record rather than
    # stacking duplicates (the IV baseline is a daily series).
    today = as_of_dt.date().isoformat()
    kept = [r for r in existing if r["ts"][:10] != today]
    records = [*kept, record]
    coverage_from = datetime.fromisoformat(records[0]["ts"]) if records else as_of_dt
    cache.write(SNAPSHOT_SOURCE, symbol, records,
                coverage_from=coverage_from, coverage_through=as_of_dt)


class ChainProvider(Protocol):
    def underlying_price(self, symbol: str) -> float | None: ...

    def chain(self, symbol: str) -> list[Contract]: ...

    def closes(self, symbol: str, *, window: int) -> list[float]: ...


# ── live ────────────────────────────────────────────────────────────────────
class AlpacaChainProvider:
    """Live provider over the read-only ``AlpacaClient`` wrapper."""

    def __init__(self, client, *, equity_feed=None, option_feed=None) -> None:  # noqa: ANN001
        self._client = client
        self._equity_feed = equity_feed  # alpaca DataFeed (RV/underlying bars); None → client default (IEX)
        self._option_feed = option_feed  # alpaca OptionsFeed (the gate's chain); None → client default (INDICATIVE)

    def closes(self, symbol: str, *, window: int) -> list[float]:
        from datetime import datetime

        start = datetime.now().astimezone() - timedelta(days=int(window * 1.6) + 10)
        kw = {} if self._equity_feed is None else {"feed": self._equity_feed}
        bars = self._client.get_stock_bars(symbol, start=start, **kw)
        data = getattr(bars, "data", {}) or {}
        rows = data.get(symbol, [])
        return [float(b.close) for b in rows if getattr(b, "close", None)]

    def underlying_price(self, symbol: str) -> float | None:
        c = self.closes(symbol, window=5)
        return c[-1] if c else None

    def chain(self, symbol: str) -> list[Contract]:
        kw = {} if self._option_feed is None else {"feed": self._option_feed}
        raw = self._client.get_option_chain(symbol, **kw)
        items = raw.items() if hasattr(raw, "items") else []
        out: list[Contract] = []
        for osym, snap in items:
            info = parse_osi(osym)
            if info is None:
                continue
            lq = getattr(snap, "latest_quote", None)
            greeks = getattr(snap, "greeks", None)
            out.append(
                Contract(
                    symbol=osym,
                    expiry=info["expiry"],
                    kind=info["kind"],
                    strike=info["strike"],
                    bid=getattr(lq, "bid_price", None) if lq else None,
                    ask=getattr(lq, "ask_price", None) if lq else None,
                    iv=getattr(snap, "implied_volatility", None),
                    oi=getattr(snap, "open_interest", None),
                    delta=getattr(greeks, "delta", None) if greeks else None,
                )
            )
        return out


# ── option quote provider (for marking open positions; the L2 monitor) ─────────
class QuoteProvider(Protocol):
    def option_mid(self, contract_symbol: str) -> float | None: ...

    def option_bid(self, contract_symbol: str) -> float | None: ...


class AlpacaQuoteProvider:
    """Marks an option to its current mid via the read-only Alpaca chain snapshot.

    Reuses ``AlpacaClient.option_quote_tuples`` (current-snapshot quotes), keyed by the
    underlying parsed from the OSI symbol. Forward-only/current data — consistent with the
    no-historical-options wall (PREREG §4). Caches one chain pull per underlying per call-set.
    """

    def __init__(self, client, *, option_feed=None,  # noqa: ANN001 — AlpacaClient, duck-typed
                 failure_budget: int | None = DEFAULT_MARK_FAILURE_BUDGET) -> None:
        self._client = client
        self._option_feed = option_feed  # alpaca OptionsFeed (L2 marks); None → client default (INDICATIVE)
        self._cache: dict[str, dict[str, tuple[float | None, float | None]]] = {}
        # Mark budget (the 2026-09-11 Alpaca-outage lesson): during a provider outage EVERY chain
        # pull times out (~21s each), and 39 shadow marks × 21s blew the L2 unit's TimeoutStartSec
        # → a unit kill + a page for what was only stale marks. After ``failure_budget`` CONSECUTIVE
        # chain-pull failures the provider trips: the remaining marks this run return None (counted
        # ``unmarked`` by every monitor, a warning) instead of each paying the timeout. Positions stay
        # unmarked, never mis-marked; exits never fire on a None. A success resets the streak.
        # ``None`` disables the breaker. One provider is built per run, so the trip is per-run.
        self._failure_budget = failure_budget
        self._consecutive_failures = 0
        self.tripped = False
        self.skipped = 0

    def _underlying_quotes(self, underlying: str) -> dict[str, tuple[float | None, float | None]]:
        if underlying in self._cache:
            return self._cache[underlying]
        if self.tripped:
            self.skipped += 1
            return {}
        kw = {} if self._option_feed is None else {"feed": self._option_feed}
        try:
            quotes = self._client.option_quote_tuples(underlying, **kw)
        except Exception as e:
            self._consecutive_failures += 1
            if self._failure_budget is not None and self._consecutive_failures >= self._failure_budget:
                self.tripped = True
                log.warning("mark budget exhausted: %d consecutive chain-pull failures (last %s: %s) — "
                            "remaining marks this run are skipped (left unmarked, never mis-marked)",
                            self._consecutive_failures, underlying, e)
            raise
        self._consecutive_failures = 0
        self._cache[underlying] = {q["symbol"]: (q.get("bid"), q.get("ask"), q.get("ts")) for q in quotes}
        return self._cache[underlying]

    def option_mid(self, contract_symbol: str) -> float | None:
        info = parse_osi(contract_symbol)
        if info is None:
            return None
        quotes = self._underlying_quotes(info["root"])
        ba = quotes.get(contract_symbol)
        if ba is None:
            return None
        bid, ask = ba[0], ba[1]
        if bid is None or ask is None or ask <= 0 or bid < 0 or ask < bid:
            return None
        return 0.5 * (bid + ask)

    def option_bid(self, contract_symbol: str) -> float | None:
        """Current bid — the marketable price a SELL_TO_CLOSE crosses to (T2.5 honest exit)."""
        info = parse_osi(contract_symbol)
        if info is None:
            return None
        ba = self._underlying_quotes(info["root"]).get(contract_symbol)
        if ba is None:
            return None
        bid = ba[0]
        return bid if (bid is not None and bid >= 0) else None

    def option_quote(self, contract_symbol: str) -> tuple | None:
        """The raw ``(bid, ask, ts)`` of the latest quote, unfiltered (#583: the exit feed's usability test and the
        exit-evaluation record), or None when the chain has no row for it. Read errors propagate."""
        info = parse_osi(contract_symbol)
        if info is None:
            return None
        q = self._underlying_quotes(info["root"]).get(contract_symbol)
        return None if q is None else (q[0], q[1], q[2] if len(q) > 2 else None)


DEFAULT_EXIT_QUOTE_MAX_AGE_S = 120.0   # #583: config monitor.exit_quote_max_age_s; a plumbing bound, not a strategy number


class FallbackQuoteProvider:
    """#583: the real book's EXIT quotes: ``primary`` (the ``data_feed.option_exit`` feed, OPRA), and for a position
    whose primary quote is not usable, ``fallback`` (the ``option_monitor`` feed the marks read, indicative).

    On the first exit drill (2026-12-17, D1) the indicative bid was 0.01 while OPRA showed 0.06/0.07 on the same
    contract at the same second, so the monitor refused to sell a sellable contract. The exit's bid-floor test and the
    sell limit now read the tradable market; marks do not change.

    **Usable** (each contract, from ``primary.option_quote`` = ``(bid, ask, ts)``): the read does not raise; bid and
    ask are finite numbers with ``bid ≥ 0``, ``ask > 0`` and ``ask ≥ bid`` (two-sided, not crossed: a real 0.00 bid is
    the market and stays, unsellable); and the quote is fresh: ``ts`` on today's ET date and no older than
    ``max_age_s`` (nor more than 5 s ahead of ``now()``). A 0/0, a missing ask, a crossed or stale quote is not usable.

    The feed is decided once per **position** per instance (one instance per monitor pass): a single leg alone, or the
    legs registered together with :meth:`group` (a vertical), so a spread is never priced from a mix of feeds. If any
    member is unusable, every member reads ``fallback`` for the rest of the pass, bid and mid together; a WARNING names
    the contracts, the feeds and the reasons, and ``fallbacks`` counts the position once. A premium-feed lapse
    therefore never blinds or blocks an exit, and never passes silently. A ``fallback`` read error propagates
    unchanged (each exit path already handles one)."""

    def __init__(self, primary, fallback, *, now, max_age_s: float = DEFAULT_EXIT_QUOTE_MAX_AGE_S,
                 primary_name: str = "opra", fallback_name: str = "indicative") -> None:
        self._primary, self._fallback = primary, fallback
        self._now, self._max_age = now, float(max_age_s)
        self.primary_name, self.fallback_name = primary_name, fallback_name
        self._groups: dict[str, tuple[str, ...]] = {}
        self._chosen: dict[str, object] = {}
        self._seen: dict[str, object] = {}       # contract -> the primary's (bid, ask, ts), or the reason it failed
        self._why: dict[str, str] = {}
        self.fallbacks = 0

    def group(self, contracts) -> None:
        """Register legs whose feed is decided together (no read happens here)."""
        members = tuple(contracts)
        for c in members:
            self._groups[c] = members

    def feed_of(self, contract_symbol: str) -> str | None:
        """The feed name this pass read ``contract_symbol`` from, or None if not read yet."""
        src = self._chosen.get(contract_symbol)
        if src is None:
            return None
        return self.primary_name if src is self._primary else self.fallback_name

    def _unusable(self, contract_symbol: str) -> str | None:
        """Why the primary quote for ``contract_symbol`` is not usable for an exit, or None when it is."""
        try:
            q = self._primary.option_quote(contract_symbol)
        except Exception as e:  # noqa: BLE001 — a lapse, a timeout or an outage on the exit feed must not stop an exit
            self._seen[contract_symbol] = f"read failed: {e}"
            return f"read failed: {e}"
        self._seen[contract_symbol] = q
        if q is None:
            return "no quote"
        bid, ask, ts = q
        if not all(isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x) for x in (bid, ask)):
            return f"not two-sided (bid {bid!r}, ask {ask!r})"
        if bid < 0 or ask <= 0:
            return f"not two-sided (bid {bid}, ask {ask})"
        if ask < bid:
            return f"crossed (bid {bid}, ask {ask})"
        if not isinstance(ts, datetime):
            return f"no quote timestamp ({ts!r})"
        now = self._now()
        ts_aware = ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
        age = (now - ts_aware).total_seconds()
        if et_date(ts_aware) != et_date(now) or age > self._max_age or age < -5.0:
            return f"stale (quote at {ts_aware.isoformat()}, {age:.0f}s old; max {self._max_age:g}s)"
        return None

    def _source(self, contract_symbol: str):
        src = self._chosen.get(contract_symbol)
        if src is not None:
            return src
        members = self._groups.get(contract_symbol, (contract_symbol,))
        bad = {m: w for m in members if (w := self._unusable(m))}
        src = self._fallback if bad else self._primary
        for m in members:
            self._chosen[m] = src
        if bad:
            self.fallbacks += 1
            self._why.update(bad)
            log.warning("exit feed: %s quote unusable for %s (%s) — the exit decision and sell price of %s read the %s "
                        "quote this pass (#583)", self.primary_name, ", ".join(bad),
                        "; ".join(f"{m}: {w}" for m, w in bad.items()), "/".join(members), self.fallback_name)
        return src

    def option_bid(self, contract_symbol: str) -> float | None:
        return self._source(contract_symbol).option_bid(contract_symbol)

    def option_mid(self, contract_symbol: str) -> float | None:
        return self._source(contract_symbol).option_mid(contract_symbol)

    def snapshot(self, contracts) -> dict:
        """The exit-evaluation record (#583): the feed used and both feeds' bid/ask/ts per leg. Decides the feed if no
        read has yet (a triggered exit may read the exit feed). Never raises."""
        out: dict = {"legs": {}}
        try:
            contracts = list(contracts)
            self._source(contracts[0])
            out["feed"] = self.feed_of(contracts[0])
            for c in contracts:
                seen = self._seen.get(c)
                leg = {self.primary_name: _quote_json(seen)}
                try:
                    q = self._fallback.option_quote(c) if hasattr(self._fallback, "option_quote") else None
                    leg[self.fallback_name] = _quote_json(q)
                except Exception as e:  # noqa: BLE001 — a record field only
                    leg[self.fallback_name] = f"read failed: {e}"
                if c in self._why:
                    leg["unusable"] = self._why[c]
                out["legs"][c] = leg
        except Exception as e:  # noqa: BLE001 — a record field only; never changes an exit
            out["error"] = repr(e)
        return out


def _quote_json(q):
    if q is None or isinstance(q, str):
        return q
    bid, ask, ts = q
    return {"bid": bid, "ask": ask, "ts": ts.isoformat() if isinstance(ts, datetime) else ts}


def build_exit_quote_provider(data_feed: dict, marks, make_exit_provider, *, now,
                              max_age_s: float = DEFAULT_EXIT_QUOTE_MAX_AGE_S):
    """The quote provider the real book's exits read (#583), one per monitor pass. ``marks`` is the pass's
    ``option_monitor`` provider; ``make_exit_provider()`` builds the ``option_exit`` feed's provider and is called only
    when that feed differs from the mark feed. ``now`` is the clock's ``now`` (the freshness test). The L2 tick
    (``orchestrator``) and the exit drill (``scripts/drill_exit_paths.py``) both build theirs here, so the drill
    exercises the L2's exit feed."""
    mark_feed = data_feed.get("option_monitor", "indicative")
    exit_feed = data_feed.get("option_exit", mark_feed)   # config_loader's default: exits read the mark feed
    if exit_feed == mark_feed:
        return marks
    return FallbackQuoteProvider(make_exit_provider(), marks, now=now, max_age_s=max_age_s,
                                 primary_name=exit_feed, fallback_name=mark_feed)


class StaticQuoteProvider:
    """Offline quote provider: a fixed ``{contract_symbol: mid}`` map (tests / replay).

    ``bids`` is an optional ``{contract_symbol: bid}`` map for the SELL_TO_CLOSE path; when
    omitted, ``option_bid`` falls back to the mid (fine for tests that don't exercise closes).
    """

    def __init__(self, marks: dict[str, float], bids: dict[str, float] | None = None) -> None:
        self._marks = marks
        self._bids = bids

    def option_mid(self, contract_symbol: str) -> float | None:
        return self._marks.get(contract_symbol)

    def option_bid(self, contract_symbol: str) -> float | None:
        if self._bids is not None:
            return self._bids.get(contract_symbol)
        return self._marks.get(contract_symbol)


# ── synthetic (offline demo / fallback) ───────────────────────────────────────
# Per-symbol profiles for the shipped EXAMPLE themes: (spot, realized_vol, atm_iv, wing_iv).
# FCX = cheap convexity (atm_iv≈rv, flat wing) → passes. NVDA = rich (atm_iv≫rv, fat wing) → veto.
_PROFILES: dict[str, tuple[float, float, float, float]] = {
    "FCX": (45.0, 0.38, 0.40, 0.43),
    "NVDA": (120.0, 0.45, 0.78, 0.95),
}
_DEFAULT_PROFILE = (50.0, 0.40, 0.42, 0.45)  # cheap-ish default for operator-supplied names


class SyntheticChainProvider:
    """Deterministic chain/price fixtures keyed off the symbol's profile."""

    def __init__(self, *, as_of: date, profiles: dict[str, tuple[float, float, float, float]] | None = None) -> None:
        self._as_of = as_of
        self._profiles = profiles or _PROFILES

    def _p(self, symbol: str) -> tuple[float, float, float, float]:
        return self._profiles.get(symbol.upper(), _DEFAULT_PROFILE)

    def underlying_price(self, symbol: str) -> float | None:
        return self._p(symbol)[0]

    def closes(self, symbol: str, *, window: int) -> list[float]:
        """Synthesize a price path whose realized vol ≈ the profile's rv (deterministic)."""
        spot, rv, _, _ = self._p(symbol)
        daily = rv / math.sqrt(252.0)
        n = window + 1
        # Deterministic zig-zag of per-day log-returns with std == daily (mean 0).
        px = [spot]
        for i in range(n - 1):
            step = daily if i % 2 == 0 else -daily
            px.append(px[-1] * math.exp(step))
        return px

    def chain(self, symbol: str) -> list[Contract]:
        spot, _, atm_iv, wing_iv = self._p(symbol)
        exp = self._as_of + timedelta(days=270)  # ~9 months, inside the 180–365 tenor window
        rows: list[Contract] = []
        # ATM-ish ladder + the ~25% OTM wings (both call and put) with the profile IVs.
        for mny in (-0.05, 0.0, 0.05):
            k = round(spot * (1 + mny), 1)
            for kind in ("C", "P"):
                rows.append(_synth_contract(symbol, exp, kind, k, atm_iv))
        for mny, kind in ((0.25, "C"), (-0.25, "P")):
            k = round(spot * (1 + mny), 1)
            rows.append(_synth_contract(symbol, exp, kind, k, wing_iv))
        return rows

    def option_mid(self, contract_symbol: str) -> float | None:
        """Mark a contract from its underlying's synthetic chain (doubles as QuoteProvider)."""
        info = parse_osi(contract_symbol)
        if info is None:
            return None
        for c in self.chain(info["root"]):
            if c.symbol == contract_symbol and c.bid is not None and c.ask is not None:
                return 0.5 * (c.bid + c.ask)
        return None

    def option_bid(self, contract_symbol: str) -> float | None:
        info = parse_osi(contract_symbol)
        if info is None:
            return None
        for c in self.chain(info["root"]):
            if c.symbol == contract_symbol and c.bid is not None:
                return c.bid
        return None


def _synth_contract(symbol: str, exp: date, kind: str, strike: float, iv: float) -> Contract:
    # Crude but two-sided: premium scales with iv and (rough) moneyness; tight spread, ample OI.
    base = max(0.20, iv * 4.0)
    mid = round(base, 2)
    osi = f"{symbol.upper()}{exp:%y%m%d}{kind}{int(round(strike * 1000)):08d}"
    return Contract(
        symbol=osi, expiry=exp, kind=kind, strike=strike,
        bid=round(mid * 0.97, 2), ask=round(mid * 1.03, 2),
        iv=iv, oi=500, delta=None,
    )
