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
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from clock import et_date
from convexity_gate import Contract
from feeds import DEFAULT_EXIT_QUOTE_MAX_AGE_S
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


# #584: the kind of reason an exit quote was unusable, in the WARNING, the exit record and the run note. At the 09:30 ET
# tick a thin contract's ``earlier_session`` usually means "no opening quote yet"; a feed lapse is ``read_failed``.
# ``vertical_mark_credit`` is the monitor's (a vertical close priced off the mark, no positive leg credit).
FALLBACK_KINDS = ("read_failed", "no_quote", "one_sided", "crossed", "no_timestamp", "earlier_session",
                  "future_timestamp", "too_old", "vertical_mark_credit")

_MAX_ERR = 300   # #584 review L1: a read error's text is cut here before it is stored or logged (an HTML 503 is ~3 KB)


def _err(e: BaseException) -> str:
    """``read failed: <error>``, at most ``_MAX_ERR`` characters of the error."""
    t = str(e)
    return "read failed: " + (t if len(t) <= _MAX_ERR else t[:_MAX_ERR] + f"… [{len(t)} chars]")


class FallbackQuoteProvider:
    """#583: the real book's EXIT quotes: ``primary`` (the ``data_feed.option_exit`` feed, OPRA), and for a position
    whose primary quote is not usable, ``fallback`` (the ``option_monitor`` feed the marks read, indicative).

    On the first exit drill (2026-12-17, D1) the indicative bid was 0.01 while OPRA showed 0.06/0.07 on the same
    contract at the same second, so the monitor refused to sell a sellable contract. The exit's bid-floor test and the
    sell limit now read the tradable market; marks do not change.

    **Usable** (each contract, from ``primary.option_quote`` = ``(bid, ask, ts)``): the read does not raise; bid and
    ask are finite numbers with ``bid ≥ 0``, ``ask > 0`` and ``ask ≥ bid`` (two-sided, not crossed: a real 0.00 bid is
    the market and stays, unsellable); and the quote is from today's session: ``ts`` on today's ET date (nor more than
    5 s ahead of ``now()``) and, only when ``max_age_s`` is a number, no older than it. ``max_age_s=None`` (the
    shipped default) sets no intra-session bound: a thin contract's NBBO can stand unchanged for hours and that
    standing quote is the market (the 2026-12-18 quote-age measurement). A 0/0, a missing ask, a crossed quote or one
    from an earlier session is not usable.

    The feed is decided once per **position**: the monitor calls :meth:`group` with the position's legs (one, or a
    vertical's two) before evaluating it, which clears any earlier decision on those contracts (another row on the same
    contract, #584 L3). If any leg is unusable, every leg reads ``fallback`` for that position, bid and mid together; a
    WARNING names the contracts, the feeds and the reasons (a stale quote's age), and ``fallbacks`` counts the position
    once. On a mark-only (closed-market) pass (:attr:`mark_only_pass`) the last OPRA quote is stale by construction, so a
    fallback there is logged at INFO and counted in ``fallbacks_mark_only`` instead (#584 N1): the WARNING and
    ``fallbacks`` stay the signal of a real lapse in session. A primary read result is kept for the pass, so a failing
    chain is not re-pulled per position. A ``fallback`` read error propagates unchanged (each exit path handles one)."""

    def __init__(self, primary, fallback, *, now, max_age_s: float | None = DEFAULT_EXIT_QUOTE_MAX_AGE_S,
                 primary_name: str = "opra", fallback_name: str = "indicative") -> None:
        self._primary, self._fallback = primary, fallback
        self._now = now
        self._max_age = None if max_age_s is None else float(max_age_s)
        self.primary_name, self.fallback_name = primary_name, fallback_name
        self._groups: dict[str, tuple[str, ...]] = {}
        self._chosen: dict[str, object] = {}
        self._seen: dict[str, object] = {}       # contract -> the primary's (bid, ask, ts), or the reason it failed
        self._age: dict[str, float] = {}         # contract -> the primary quote's age (s) when it was judged
        self._why: dict[str, str] = {}
        self._kind: dict[str, str] = {}         # contract -> the kind of reason it was unusable (FALLBACK_KINDS)
        self.mark_only_pass = False
        self.fallbacks = 0
        self.fallbacks_mark_only = 0
        # #584: per reason kind, the positions that fell back (a vertical with two kinds counts once in each)
        self.fallback_kinds: Counter[str] = Counter()
        self.fallback_kinds_mark_only: Counter[str] = Counter()

    def group(self, contracts) -> None:
        """Start a position: its legs' feed is decided together, afresh (no read happens here)."""
        members = tuple(contracts)
        for c in members:
            self._groups[c] = members
            self._chosen.pop(c, None)
            self._why.pop(c, None)
            self._kind.pop(c, None)

    def feed_of(self, contract_symbol: str) -> str | None:
        """The feed name this position read ``contract_symbol`` from, or None if not read yet."""
        src = self._chosen.get(contract_symbol)
        if src is None:
            return None
        return self.primary_name if src is self._primary else self.fallback_name

    def _read(self, contract_symbol: str):
        """The primary's quote (or an error string), read once per pass."""
        if contract_symbol not in self._seen:
            try:
                self._seen[contract_symbol] = self._primary.option_quote(contract_symbol)
            except Exception as e:  # noqa: BLE001 — a lapse, a timeout or an outage on the exit feed must not stop an exit
                self._seen[contract_symbol] = _err(e)
        return self._seen[contract_symbol]

    def _unusable(self, contract_symbol: str) -> tuple[str, str] | None:
        """``(kind, why)`` the primary quote for ``contract_symbol`` is not usable for an exit, or None when it is.
        ``kind`` is one of :data:`FALLBACK_KINDS`."""
        q = self._read(contract_symbol)
        if isinstance(q, str):
            return "read_failed", q
        if q is None:
            return "no_quote", "no quote"
        bid, ask, ts = q
        if not all(isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x) for x in (bid, ask)):
            return "one_sided", f"not two-sided (bid {bid!r}, ask {ask!r})"
        if bid < 0 or ask <= 0:
            return "one_sided", f"not two-sided (bid {bid}, ask {ask})"
        if ask < bid:
            return "crossed", f"crossed (bid {bid}, ask {ask})"
        if not isinstance(ts, datetime):
            return "no_timestamp", f"no quote timestamp ({ts!r})"
        now = self._now()
        ts_aware = ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
        age = (now - ts_aware).total_seconds()
        self._age[contract_symbol] = age
        bound = "today's session" if self._max_age is None else f"max {self._max_age:g}s, today's session"
        why = f"stale age={age:.0f}s (quote at {ts_aware.isoformat()}; {bound})"
        if age < -5.0:
            return "future_timestamp", why
        if et_date(ts_aware) != et_date(now):
            return "earlier_session", why
        if self._max_age is not None and age > self._max_age:
            return "too_old", why
        return None

    def _source(self, contract_symbol: str):
        src = self._chosen.get(contract_symbol)
        if src is not None:
            return src
        members = self._groups.get(contract_symbol, (contract_symbol,))
        bad = {m: kw for m in members if (kw := self._unusable(m))}
        src = self._fallback if bad else self._primary
        for m in members:
            self._chosen[m] = src
        if bad:
            for m, (kind, why) in bad.items():
                self._kind[m], self._why[m] = kind, why
            kinds = sorted({kind for kind, _ in bad.values()})
            msg = ("exit feed: %s quote unusable for %s (%s) — the exit decision and sell price of %s read the %s "
                   "quote%s (#583)")
            args = (self.primary_name, ", ".join(bad), "; ".join(f"{m}: [{k}] {w}" for m, (k, w) in bad.items()),
                    "/".join(members), self.fallback_name)
            if self.mark_only_pass:
                self.fallbacks_mark_only += 1
                self.fallback_kinds_mark_only.update(kinds)
                log.info(msg, *args, " on this mark-only pass (nothing is sold)")
            else:
                self.fallbacks += 1
                self.fallback_kinds.update(kinds)
                log.warning(msg, *args, " this pass")
        return src

    def option_bid(self, contract_symbol: str) -> float | None:
        return self._source(contract_symbol).option_bid(contract_symbol)

    def option_mid(self, contract_symbol: str) -> float | None:
        return self._source(contract_symbol).option_mid(contract_symbol)

    def snapshot(self, contracts) -> dict:
        """The exit-evaluation record (#583): the feed the decision used (None when it never read the exit feed, which
        then is not read here either, #584 L2) and per leg both feeds' bid/ask/ts, the exit quote's age, and why it was
        unusable. Never raises."""
        out: dict = {"legs": {}}
        try:
            contracts = list(contracts)
            out["feed"] = self.feed_of(contracts[0])
            for c in contracts:
                leg: dict = {}
                if c in self._chosen:
                    leg[self.primary_name] = _quote_json(self._seen.get(c))
                    if c in self._age:
                        leg["age_s"] = round(self._age[c], 1)
                    if c in self._why:
                        leg["unusable"] = self._why[c]
                        leg["unusable_kind"] = self._kind.get(c)
                else:
                    leg[self.primary_name] = "not read"
                try:
                    q = self._fallback.option_quote(c) if hasattr(self._fallback, "option_quote") else None
                    leg[self.fallback_name] = _quote_json(q)
                except Exception as e:  # noqa: BLE001 — a record field only
                    leg[self.fallback_name] = _err(e)
                out["legs"][c] = leg
        except Exception as e:  # noqa: BLE001 — a record field only; never changes an exit
            out["error"] = _err(e)
        return out


def _quote_json(q):
    if q is None or isinstance(q, str):
        return q
    bid, ask, ts = q
    return {"bid": bid, "ask": ask, "ts": ts.isoformat() if isinstance(ts, datetime) else ts}


def build_exit_quote_provider(data_feed: dict, marks, make_exit_provider, *, now,
                              max_age_s: float | None = DEFAULT_EXIT_QUOTE_MAX_AGE_S):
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
