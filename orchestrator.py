"""Orchestrator — thematic cheap-convexity paper loop (T1.5).

    python orchestrator.py            # one cycle on themes.json (needs Alpaca creds)
    python orchestrator.py --demo     # one cycle offline on deterministic synthetic data
    python orchestrator.py --monitor  # mark + apply exits to open positions, NO new entries
    python -m orchestrator --post-l1   # the post-L1 measurement passes (§10.12, §10.13; never trades)
    python -m orchestrator --repeat-probe  # the #456 repeat probe alone, by hand
    touch KILL && python orchestrator.py   # halts before any work

A cycle is: reconcile pending real orders → mark open positions + fire deterministic exits
(profit-take / time-stop / expiry, the L2 reflex) → then evaluate new entries. Paper-only;
real Alpaca submission is gated by ``safety.dry_run`` (default true = log, never send).
``--live`` is gated (PREREG §7).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import os
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

import backfill
import cheapness_watch
import clusters
import direction_coherence
import discovery
import drawdown_warn
import fixed_basket
import fundamentals_staleness
import mark_history
import marker_refresh
import notify
import sentinels
import shadow_book
import shares_basket
import state
from broker import AlpacaLiveBroker, AlpacaPaperBroker, PaperBroker
from clock import Clock, FixedClock, LiveClock, et_date
from config_loader import (
    ConfigError,
    data_feed_stamp,
    live_allowed,
    load_config,
    require_alpaca_credentials,
)
from config_loader import (
    frame_version as compute_frame_version,
)
from convexity_data import (
    DEFAULT_MARK_FAILURE_BUDGET,
    AlpacaChainProvider,
    AlpacaQuoteProvider,
    SyntheticChainProvider,
)
from council.router import BudgetExceeded, FakeRouter, RouterError, build_router
from council.wiring import council_to_themes
from discovery import MarkerParams, scan_baskets
from feeds import to_equity_feed, to_option_feed
from monitor import monitor_positions, reconcile_pending
from paper_loop import drawdown_since, kill_rule_status, run_paper_cycle
from risk import kill_switch_active
from sentinel_scoring import resolve_due_references
from state import append_run_note, get_db, record_run
from themes import active_themes, load_themes

log = logging.getLogger("orchestrator")
_T = TypeVar("_T")
# Both spellings of the repo dir: record.pathname is the code's co_filename, which keeps a symlinked path unresolved
# (a script run through a symlinked checkout), while the modules' own paths may be resolved.
_REPO_DIRS = tuple({str(Path(__file__).resolve().parent) + os.sep, os.path.dirname(os.path.abspath(__file__)) + os.sep})


def _own_info(record: logging.LogRecord) -> bool:
    """INFO from this project's code, WARNING+ from everyone. A library's INFO stays out: httpx and the LLM SDKs log
    every request (URL included) at INFO."""
    return record.levelno >= logging.WARNING or (
        record.pathname.startswith(_REPO_DIRS) and "site-packages" not in record.pathname)


def _configure_logging() -> None:
    """One formatted ROOT handler for every logger in the process (#407). Before, only the ``orchestrator`` and (since
    #228) ``council`` trees had a handler: every other module's INFO was dropped (monitor's exit and fill lines,
    carry, broker, paper_loop) and its WARNINGs escaped bare through ``logging.lastResort``, with no time, level or
    name. Idempotent, so a re-import or a probe script never stacks a second handler."""
    root = logging.getLogger()
    if any(h.get_name() == "dramatic" for h in root.handlers):
        return
    h = logging.StreamHandler()
    h.set_name("dramatic")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    h.addFilter(_own_info)
    root.addHandler(h)
    root.setLevel(logging.INFO)


_configure_logging()


def _banner(mode: str) -> None:
    bar = "=" * 60
    log.info(bar)
    log.info("  DRAMATIC OPTIONS — %s   (thematic cheap-convexity)", mode)
    log.info(bar)


def _ensure_schema(conn) -> None:
    """Apply pending SQLite migrations (idempotent) so the convexity tables exist."""
    path = Path(__file__).resolve().parent / "scripts" / "run_migrations.py"
    spec = importlib.util.spec_from_file_location("run_migrations", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {int(r["version"]) for r in conn.execute("SELECT version FROM schema_version")}
    for version, p in mod._discover():
        if version in applied:
            continue
        with conn:
            mod._load_apply(p)(conn)
            conn.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, datetime('now'))",
                (version,),
            )


def _print_survivorship(conn, run_id: int) -> None:
    rows = conn.execute(
        "SELECT theme, symbol, decision, iv_rv, otm_skew FROM convexity_eval "
        "WHERE run_id = ? ORDER BY id",
        (run_id,),
    ).fetchall()
    if not rows:
        return
    log.info("Survivorship log (run #%d) — every evaluated bet:", run_id)
    for r in rows:
        ivrv = f"{r['iv_rv']:.2f}" if r["iv_rv"] is not None else "—"
        skew = f"{r['otm_skew']:.1f}vp" if r["otm_skew"] is not None else "—"
        log.info("  %-28s %-6s %-17s iv/rv=%s skew=%s", r["theme"], r["symbol"], r["decision"], ivrv, skew)


def _page_drawdown_warn(conn, config: dict, *, demo: bool) -> str | None:
    """Drawdown pages (#355/#366, #370): one push per upward crossing, normal priority at the 10% warn and priority 1
    at the kill rule's halt, evaluated once per cycle after the monitor pass (L1 and every L2 tick).

    Reads the SAME book drawdown the kill rule uses (``state.convexity_book_drawdown``, cumulative since #472) and never alters
    it. Skipped entirely under ``--demo``: the demo drawdown comes from a throwaway DB, and the latch file sits
    beside the REAL db path, so a demo run would clobber the real book's latch (and re-page). Best-effort:
    never raises into the cycle. Returns the level whose page was delivered (``"warn"`` or ``"tripped"``), else None:
    only a ``"tripped"`` page is the kill rule's (#561 review D1)."""
    if demo:
        return None
    try:
        book = config.get("convexity_book", {})
        budget = float(book.get("account_equity", 0.0)) * float(book.get("book_fraction", 0.0))
        book_dd, _have_marks = state.convexity_book_drawdown(conn, budget, since=drawdown_since(config))
        halt = float(config.get("kill_rule", {}).get("book_drawdown_halt", 0.20))
        paged = drawdown_warn.page_on_upward_crossing(
            book_dd, halt,
            Path(config.get("database", {}).get("path", "data/dramatic_options.db"))
            .with_name("drawdown_warn_state.json"),
            notify.send,
        )
        # A page is sent only on an upward crossing, which lands on the current level (the hysteresis holds falls).
        return drawdown_warn.drawdown_level(book_dd, halt) if paged else None
    except Exception as e:  # noqa: BLE001 — a display-tier page must never break the cycle
        log.warning("drawdown warn page skipped (non-fatal): %s", e)
        return None


def _print_book_summary(conn, config: dict) -> None:
    book = config.get("convexity_book", {})
    budget = float(book.get("account_equity", 0.0)) * float(book.get("book_fraction", 0.0))
    open_prem = state.convexity_book_open_premium(conn)
    dd, have_marks = state.convexity_book_drawdown(conn, budget, since=drawdown_since(config))
    halt = float(config.get("kill_rule", {}).get("book_drawdown_halt", 0.20))
    n_open = state.count_open_convexity_positions(conn)
    log.info(
        "Book: %d open · $%.0f / $%.0f premium-at-risk · drawdown %s (halt @ %.0f%%)",
        n_open, open_prem, budget,
        f"{dd:.0%}" if have_marks else "n/a (unmarked)", halt * 100,
    )
    # Per-cluster occupancy vs the correlation cap (PREREG §5 amendment) — visible deploy/T4 surface.
    cap_val = float(book.get("account_equity", 0.0)) * float(book.get("cluster_fraction", 0.0) or 0.0)
    for cname, members in clusters.load_cluster_map(config).items():
        prem = state.cluster_open_premium(conn, members)
        pct = (100.0 * prem / cap_val) if cap_val else 0.0
        log.info("  cluster %-16s $%.0f / $%.0f (%.0f%%)", cname, prem, cap_val, pct)


def _stamp_council_health(conn, run_id: int, config: dict, router, catalysts=None) -> None:
    """Page + stamp the cycle's proposer parse-health. A high parse-fail rate means the council was
    INERT for a BUG reason (a model/SDK regression), not deliberate abstention — the #37 trap, which
    looks identical to fail-closed selectivity and otherwise trips no page. Also stamps the resolved
    per-role model_mix (a record-segmentation key) + the forward-catalyst §4 counters into
    ``runs.note`` (anti-silent-dormancy — 'ON, 0 rendered' must never be indistinguishable from a
    broken channel). Best-effort: never raises into the trade cycle."""
    try:
        health = state.council_parse_health(conn, run_id)
        mix = {role: "/".join(router.provider_model(role)) for role in ("proposer", "adversary", "strategist")}
        # Record-segmentation for PROMPT changes (the model_mix discipline applied to prompts):
        # hash the LIVE council strings at runtime — self-describing, catches future drift.
        import hashlib

        from council import agents as _agents
        mix["prompts"] = "/".join(
            hashlib.sha256(s.encode()).hexdigest()[:16]
            for s in (_agents._COMMON, _agents.ADVERSARY_SYSTEM, _agents.STRATEGIST_SYSTEM))
        fb = config.get("council", {}).get("roles_fallback") or {}
        if fb:
            # 2026-08-27 understudy capability stamp — record-segmenting from deploy (a
            # fallback-JUDGED night additionally self-describes per call via
            # council_agent_outputs.provider/model; never pool its strategist Brier with primary nights).
            mix["roles_fallback"] = ",".join(
                f"{r}:{s.get('provider')}/{s.get('model')}" for r, s in sorted(fb.items()))
        mix["corpus_refresh"] = "filing_date_v1"  # #340 (2026-10-25): a raw fetched on/before the newest 10-Q/10-K's ET date refetches; record-segmenting
        mix["corpus"] = "fundamentals_v2"  # §9: pack-change record-segmentation (v2 = IFRS taxonomy + tag-recency + annual fallback; zero migration)
        mix["coverage_meter"] = "analyst_v2"  # §19 meter restored on the __data.json endpoint + the unknown line (#337, 2026-10-24); v1 = the dead /api endpoint (no counts since ~07-10)
        # 2026-10-23 musd_billions_v1: $B restatements of a rendered $M figure no longer dampen. 2026-10-31 iso_dates_v1 (#403):
        # a council role citing a date it was shown (e.g. the filing date) no longer dampens; an unshown date flags once.
        # Both are verdict-mapping changes, record-segmenting.
        mix["quote_filter"] = "musd_billions_v1+iso_dates_v1+restate_v1"   # restate_v1: #421 (decimal→%, 3-dp $B, bare years), from the 11-12 boundary
        # #477 (PREREG_FIXED_BASKET_NULL conformance note 2026-11-18; boundary B): the null books (shadow, 3A, 3B) skip
        # profit-take/time-stop on a mark-only (closed-market) tick, as the real book does since #451. +sellable_bid_pt_v1
        # (#537, conformance note 2026-11-19): a profit-take needs a sellable bid (≥ min_close_bid) in every book.
        # Absent key = the pre-#477 rules (null-book exits booked at any tick's mark, on any quote). Record-segmenting
        # for the null-book exit records.
        mix["null_exits"] = shadow_book.NULL_EXITS_STAMP
        if int(config.get("council", {}).get("cheap_reserve_slots", 0) or 0) > 0:
            # PREREG gate_cheap_reserve §6: judged-set composition change — record-segmenting from deploy.
            mix["union_rank"] = "cheap_reserve_v1"
            if int(config.get("council", {}).get("fairness_slots", 0) or 0) > 0:
                # 2026-08-11 fairness-reserve amendment (operator-decided): a SECOND composition
                # change — record-segmenting from ITS deploy, self-describing (no migration).
                # v1.1 (2026-08-19 amendment): the fresh-event leg reads the L0 note stamp +
                # judged-since-visibility demotion — selection semantics changed, segment again.
                mix["union_rank"] = "cheap_reserve_v1+fairness_v1.1"
        if (config.get("council", {}).get("direction_coherence") or {}).get("enabled", False):
            # PREREG_DIRECTION_COHERENCE §5: a union-composition change — record-segmenting from deploy.
            mix["union_rank"] = (mix.get("union_rank", "") + "+" if mix.get("union_rank") else "") \
                + direction_coherence.STAMP
        if config.get("council", {}).get("demote_unexpressible", False):
            # Expressible-first slate (2026-10-21): no-structure sentinels only backfill — composition-only,
            # record-segmenting from the first L1 it is on.
            mix["union_rank"] = (mix.get("union_rank", "") + "+" if mix.get("union_rank") else "") + "expressible_v1"
        if backfill.settings(config) is not None:
            # #471 (PREREG_THEMATIC_CONVEXITY backfill conformance note, 2026-11-18; boundary B): held names leave the
            # backfill pool before ranking — a change to what reaches the gates, record-segmenting from the first L1
            # it is on. Absent key = the pre-#471 pool (held names could take a candidate place). Stamped while the
            # backfill is configured on, like the union_rank keys.
            mix["backfill"] = backfill.STAMP
        if (config.get("forward_catalysts", {}) or {}).get("enabled", False):
            # Channel prereg §4: pack-shape capability stamp — record-segmenting from deploy,
            # zero migration (stamped when the channel is CONFIGURED on, item count irrelevant;
            # the runs.note counters below carry rendered-vs-empty).
            mix["forward_catalysts"] = "forward_catalyst_v1"
            if (config.get("forward_catalysts", {}) or {}).get("sentinel_scope", False):
                # Channel prereg §11 amendment (2026-10-02): sentinel packs render the block too —
                # a pack-shape change on the sentinel origin, record-segmenting from deploy.
                mix["forward_catalysts"] = "forward_catalyst_v1+sentinel_v1"
        if marker_refresh.stamp(config):
            # council.marker_refresh (records/2026-10-16_marker_freshness_PROPOSAL.md): sentinel price markers
            # recomputed at this L1 — a pack-shape change, record-segmenting from the first L1 it is on.
            mix["markers"] = marker_refresh.stamp(config)
        if config.get("council", {}).get("pack_provenance", False):
            # PREREG_EVIDENCE_GROUNDING amendment A1 (2026-10-02): a sentinel's framer text is labelled
            # DISCOVERY_SUMMARY, not OPERATOR_THESIS — a pack-shape change, record-segmenting from deploy.
            mix["pack_provenance"] = "provenance_v1"
            if config.get("council", {}).get("register_thesis", False):
                # Amendment A2 (2026-10-06): sentinel packs show the operator's register thesis for the basket.
                # v1.1 (2026-10-12): the basket-line wording clarifies coverage and the falsifier deadline.
                mix["pack_provenance"] = "provenance_v1+register_thesis_v1.1"
        if catalysts is not None:
            # §4 anti-silent-dormancy counters (the event-leg precedent — journald rotates, the
            # runs row doesn't). reverse_conversion_n is a §6 paired-contrast property and joins
            # from the probe harness (absent ≠ zero — never stamped as a hardcoded 0 here).
            c = catalysts.counters()
            state.append_run_note(
                conn, run_id,
                f"fwd_catalysts: rendered={c['rendered_n']} expired={c['expired_n']} "
                f"malformed={c['malformed_n']} stale_flagged={c['stale_flagged_n']}")
        if health["called"]:
            log.info("Council proposer parse-health: %d/%d failed (%.0f%%)",
                     health["parse_failed"], health["called"], health["rate"] * 100)
        page_rate = float(config.get("council", {}).get("parse_fail_page_rate", 0.5))
        inert = health["called"] >= 2 and health["rate"] >= page_rate
        if inert:
            log.error("Council proposer parse-fail %d/%d (>=%.0f%%) — apparatus INERT (likely a model/SDK "
                      "regression, not judgment). Inspect council_agent_outputs.raw.",
                      health["parse_failed"], health["called"], page_rate * 100)
            notify.send("Council parse-fail — inert apparatus",
                        f"{health['parse_failed']}/{health['called']} proposer calls failed to parse this "
                        f"cycle → the council included nothing for a BUG reason. Check council_agent_outputs.raw.")
        # Provider-error drops (2026-08-26: the anthropic spend-cap exhaustion dropped 9/12
        # candidates yet stamped 'ok' and paged nothing — the #37 silent-inert class in a third
        # costume). Same page-rate threshold as parse-fail; a 1-off per-candidate blip stays
        # log-only, a majority-dead provider stamps 'provider_fail' (censors council-marginal;
        # the brain-off null books stay valid) + pages.
        pdrops = state.council_provider_drops(conn, run_id)
        provider_dead = pdrops["proposals"] >= 2 and pdrops["rate"] >= page_rate
        if pdrops["provider_drops"]:
            log.info("Council provider-error drops: %d/%d (%.0f%%)",
                     pdrops["provider_drops"], pdrops["proposals"], pdrops["rate"] * 100)
        if provider_dead and not inert:
            log.error("Council provider-dead %d/%d (>=%.0f%%) — candidates dropped on PROVIDER "
                      "errors (quota/outage), not judgment. See council_proposals.rationale.error.",
                      pdrops["provider_drops"], pdrops["proposals"], page_rate * 100)
            notify.send("Council provider-dead — candidates dropped",
                        f"{pdrops['provider_drops']}/{pdrops['proposals']} council candidates dropped on "
                        f"provider errors this cycle (quota/outage — e.g. an exhausted API spend cap). "
                        f"Fail-closed held (no entries), but the run is censored provider_fail.")
        health_val = "parse_fail" if inert else ("provider_fail" if provider_dead else "ok")
        state.update_run_council_health(conn, run_id, council_health=health_val,
                                        model_mix=json.dumps(mix))
        # Spend tripwire (incident rec #1, 2026-08-27): page at 80% of a configured per-provider
        # monthly budget so a cap approach is a warning days out, not a 19:45 provider 400.
        # Crossing-debounced (pages only on the cycle that crosses). COUNCIL-SCOPE spend only —
        # a shared key's external usage is invisible; console alerts cover that side.
        for prov, cap in (config.get("council", {}).get("monthly_spend_page_usd") or {}).items():
            try:
                line = 0.8 * float(cap)
                mtd = state.provider_month_spend(conn, prov, now=datetime.now(UTC))
                if mtd >= line and (mtd - state.provider_run_spend(conn, run_id, prov)) < line:
                    log.warning("Council spend tripwire: %s MTD $%.2f crossed 80%% of $%.2f/mo.",
                                prov, mtd, float(cap))
                    notify.send("Council spend tripwire",
                                f"{prov} council spend ${mtd:.2f} MTD crossed 80% of the "
                                f"${float(cap):.2f}/mo budget. If the key is shared, check the "
                                f"provider console's own limit too (the 08-26 lesson).")
            except Exception as te:  # noqa: BLE001 — telemetry, never blocks the cycle
                log.warning("spend tripwire failed for %s (non-fatal): %s", prov, te)
    except Exception as e:  # noqa: BLE001 — health/paging is a control, must never break the trade cycle
        log.warning("council health stamp failed (non-fatal): %s", e)


def _select_broker(config: dict, *, is_live: bool, api_key: str, secret_key: str,
                   dry_run: bool, equity: float | None, timeout: tuple[float, float] | None = None):
    """Pick the order broker: the REAL-MONEY ``AlpacaLiveBroker`` ONLY when ``is_live`` (the
    triple-gate ``config_loader.live_allowed`` result), else the paper endpoint. The live broker's
    per-order notional ceiling comes from ``safety.live_max_order_notional`` (absent → the broker
    rejects fail-closed). DRY_RUN gates transmission in both. PREREG_REAL_MONEY_BROKER §2/§3."""
    from data.alpaca_client import alpaca_timeout

    timeout = timeout or alpaca_timeout(config)
    if is_live:
        return AlpacaLiveBroker(api_key, secret_key, dry_run=dry_run, equity=equity,
                                max_order_notional=config.get("safety", {}).get("live_max_order_notional"),
                                shared_reserve=config.get("safety", {}).get("shared_account_reserve_usd"),
                                timeout=timeout)
    return AlpacaPaperBroker(api_key, secret_key, dry_run=dry_run, equity=equity, timeout=timeout)


def _read_once_more_on_transport_error(read: Callable[[], _T], what: str) -> _T:
    """``read()``, retried ONCE after a timeout or connection error (#554, #558). A second failure, or any other
    error (auth, API, a bug), propagates to the caller unchanged. For READS only — an order submit is never
    retried."""
    import requests

    try:
        return read()
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
        log.warning("Alpaca %s read failed (%s: %s) — retrying once", what, type(e).__name__, e)
        return read()


def _read_opening_equity(client) -> float:  # noqa: ANN001 — AlpacaClient, duck-typed
    """The cycle's first broker read, retried once on a transport error (#554): one stalled connection must not
    cost the day's council. Anything else propagates to the caller's fail-closed exit unchanged."""
    return _read_once_more_on_transport_error(client.get_equity, "equity")


def _newest_periodic_lookup(cache, edgar_client, now):
    """#340: ``symbol -> ET date of its newest periodic filing on EDGAR`` for the corpus refetch trigger, over the
    same throttled point-in-time submissions cache the fundamentals-staleness check reads (one read per name/day)."""
    from data.filings import FilingsData

    filings = FilingsData(cache, edgar=edgar_client, fetch_end=now)

    def newest(symbol: str) -> str | None:
        best = fundamentals_staleness.newest_periodic(filings.filings_asof(symbol, now))
        return best[1] if best else None

    return newest


def _build_council_io(config: dict, *, demo: bool, client, cache, clock, with_router: bool = True):
    """(router, news, fundamentals, analyst, catalysts) for the council. Demo → deterministic
    FakeRouter + synthetic packs (news/fundamentals/analyst/catalysts=None); live → the
    heterogeneous router + CURRENT-news grounding + the §9 evidence-grounding corpus + the §19
    analyst-coverage meter + the forward-catalyst channel (frozen prereg §4). Raises RouterError
    (fail-closed) when a mapped provider has no key in live. ``with_router=False`` (the §10.13 held pass, which builds its
    own capped router) returns None for the router and never builds one. The providers' fetch_end is ``clock.now()``."""
    council = config.get("council", {})
    cap = council.get("cost_cap_usd")
    if demo:
        return FakeRouter(cap_usd=float(cap) if cap is not None else None), None, None, None, None
    router = build_router(config, config.get("llm_keys", {})) if with_router else None
    from datetime import timedelta

    import requests

    from data.analyst_coverage import AnalystCoverageData
    from data.news import NewsData

    now = clock.now()
    lookback = int(council.get("news_lookback_days", 90))
    news = NewsData(cache, client=client, fetch_start=now - timedelta(days=lookback), fetch_end=now)

    # §19 analyst-coverage meter — the under-narration proxy that replaced news-count (record §19;
    # free, no auth). An explicit session enables the live fetch; count_asof is fail-soft (any error
    # → None → the pack degrades to the pre-§19 grounding line, never blocks the cycle).
    analyst = AnalystCoverageData(cache, fetch_end=now, session=requests.Session())

    # §9 evidence-grounding corpus (council path: max_raw_age_days=7 + refetch-on-filing-event).
    # Fail-soft: no EDGAR_USER_AGENT or any setup error → fundamentals=None (the council degrades to
    # pre-§9 grounding, NEVER blocks the cycle). The live .env carries EDGAR_USER_AGENT.
    fundamentals = None
    try:
        ua = (config.get("edgar", {}) or {}).get("user_agent")
        if ua:
            from data.filings import EdgarClient
            from data.fundamentals import FundamentalsData
            cache_dir = config.get("cache", {}).get("dir", "data/cache")
            edgar_client = EdgarClient(ua, cache_dir=cache_dir)
            fundamentals = FundamentalsData(cache, edgar=edgar_client, fetch_end=now, ua=ua,
                                            max_raw_age_days=7,
                                            newest_periodic_of=_newest_periodic_lookup(cache, edgar_client, now))
    except Exception as e:  # noqa: BLE001 — corpus is enrichment; its absence must never block entries
        log.warning("§9 fundamentals corpus unavailable (non-fatal, pre-§9 grounding): %s", e)
        fundamentals = None

    # Forward-catalyst channel (PREREG_FORWARD_CATALYST_GROUNDING §4 — ground-never-permission).
    # Fail-soft: any construction error → catalysts=None (the block degrades to absent, never
    # blocks a cycle). A fresh provider per cycle so the §4 counters are per-cycle by construction.
    catalysts = None
    try:
        fc_cfg = config.get("forward_catalysts", {}) or {}
        if fc_cfg.get("enabled", False):
            from data.forward_catalysts import ForwardCatalysts
            catalysts = ForwardCatalysts(
                fc_cfg.get("path", "forward_catalysts.json"),
                max_items=int(fc_cfg.get("max_items", 3)),
                staleness_days=int(fc_cfg.get("staleness_days", 30)),
                max_block_chars=int(fc_cfg.get("max_block_chars", 1600)),
            )
    except Exception as e:  # noqa: BLE001 — channel is enrichment; absence never blocks entries
        log.warning("forward-catalyst channel unavailable (non-fatal, block absent): %s", e)
        catalysts = None
    return router, news, fundamentals, analyst, catalysts


def _build_framer_router(config: dict, *, demo: bool, disc: dict):
    """Router for the T3 discovery framer (PR2). Demo → deterministic FakeRouter; live → a router
    for the decorrelated framer role with the discovery cost cap. Returns None (fail-closed) when a
    mapped provider has no key — the scan then frames nothing."""
    cap = disc.get("cost_cap_usd")
    if demo:
        from council.sentinel import sentinel_fake_responder
        return FakeRouter(responder=sentinel_fake_responder,
                          cap_usd=float(cap) if cap is not None else None)
    from council.sentinel import build_framer_router
    try:
        return build_framer_router(config, config.get("llm_keys", {}))
    except RouterError as e:
        log.error("Framer unavailable (%s) — no candidates framed this scan (fail-closed).", e)
        notify.send("Discovery framer fail-closed", str(e))
        return None


@dataclass(frozen=True)
class MarketRead:
    """One market-state read (#558). Only ``open`` permits a real submit; a genuine close and a failed read both
    block (fail-closed). ``failed`` tells them apart, so a read failure can be paged and noted while a genuine close
    stays silent. ``bool()`` is ``open``: a caller that tests the value as a bool still fails closed on an error."""

    open: bool
    error: str = ""   # "<ExceptionType>: <message>" when the read failed (open is then False), else ""

    @property
    def failed(self) -> bool:
        return bool(self.error)

    @property
    def mark_only_cause(self) -> str:
        """What a mark-only monitor pass logs as the cause of each deferral (#558)."""
        return "market-state read FAILED" if self.failed else "market closed"

    def __bool__(self) -> bool:
        return self.open


def _safe_market_open(clock: Clock) -> MarketRead:
    """``clock.is_market_open()`` wrapped FAIL-CLOSED (PR2 R5), read once more after a transport error (#558).

    The market-state call hits the broker/network; any error (outage, partial failure) must NOT be read as "open".
    A closed read means: no new entries, and the monitor runs mark-only (no real SELL_TO_CLOSE, and no exit booked
    without one) — we never act on an unconfirmed market state. A timeout or connection error is retried once, as
    the opening equity read is (#554); a second failure, or any other error, returns a ``failed`` closed read. A
    genuine ``False`` (the market really closed) is never retried.
    """
    try:
        return MarketRead(open=bool(_read_once_more_on_transport_error(clock.is_market_open, "market-state")))
    except Exception as e:  # noqa: BLE001 — fail-closed: unknown ⇒ treat as closed
        log.warning("market-state check failed (%s) — treating market as CLOSED (fail-closed).", e)
        return MarketRead(open=False, error=_short_error(e))


_ERROR_CAP = 200


def _short_error(e: BaseException) -> str:
    """``<ExceptionType>: <message>`` fit for a run note and a page (#558 review N1): whitespace collapsed, no "·"
    (the run note's segment separator, which the page debounce splits on), at most ``_ERROR_CAP`` characters. A
    503 from Alpaca can carry a multi-KB HTML body; the journal WARNING above keeps the full text."""
    text = " ".join(f"{type(e).__name__}: {e}".replace("·", "-").split())
    return text if len(text) <= _ERROR_CAP else text[:_ERROR_CAP - 1] + "…"


ENTRIES_DROPPED_PAGE = "ENTRIES DROPPED — market-state read failed after the council"
_DROPPED_NOTE = "entries DROPPED: market-state read failed after the council"
ENTRIES_SKIPPED_PAGE = "ENTRIES SKIPPED — market-state read failed at cycle start"
_SKIPPED_NOTE = "market_read: FAILED at cycle start"
EXIT_DEFERRED_PAGE = "EXIT DEFERRED — market-state read failed"
_DEFERRED_NOTE = "exits DEFERRED: market-state read failed"
KILL_RULE_PAGE = "Kill rule tripped — new entries halted"
_KILL_NOTE = "kill_rule: TRIPPED"
# Each kind's run-note prefix (its once-per-ET-day debounce key) → its page title. The kill-rule page (#561) rides the
# same note debounce and the same same-day re-send, though it is not a read failure.
_READ_FAILURE_PAGES = {_DROPPED_NOTE: ENTRIES_DROPPED_PAGE, _SKIPPED_NOTE: ENTRIES_SKIPPED_PAGE,
                       _DEFERRED_NOTE: EXIT_DEFERRED_PAGE, _KILL_NOTE: KILL_RULE_PAGE}
_UNDELIVERED = "page NOT delivered"


def _read_failure_status(conn, note: str, today: str) -> tuple[bool, tuple[int, str] | None]:  # noqa: ANN001
    """For one page kind on one ET day: ``(paged, undelivered)``. ``paged`` is True once a run note of that kind says
    ``paged <today>``; ``undelivered`` is the newest ``(run_id, note segment)`` that says ``page NOT delivered
    <today>``, or None. Read segment by segment, since one run's note can hold two kinds."""
    paged, undelivered = False, None
    rows = conn.execute("SELECT id, note FROM runs WHERE note LIKE ? ORDER BY id DESC LIMIT 200",
                        (f"%{note}%",)).fetchall()
    for row in rows:
        for seg in (row["note"] or "").split(" · "):
            seg = seg.strip()
            if not seg.startswith(note):
                continue
            if seg.endswith((f"paged {today}", f"paged {today} earlier")):
                paged = True
            elif seg.endswith(f"{_UNDELIVERED} {today}") and undelivered is None:
                undelivered = (int(row["id"]), seg)
    return paged, undelivered


def _page_read_failure_once(conn, run_id: int, now: datetime, *, note: str, title: str, detail: str,  # noqa: ANN001
                            message: str) -> None:
    """#558: a FAILED market read (not a genuine close) cost entries or held exits. Page ``title`` once per ET day
    for this kind and record it in the run's note: ``<note> (<detail>); paged <ET date>``. The debounce is that
    note: ``paged`` is written only after a DELIVERED page (as ``monitor._page_once`` since #479); an undelivered
    one is noted ``page NOT delivered <ET date>`` and re-sent by the next run that day
    (``_resend_undelivered_read_pages``). Never raises: paging and the note never break the cycle."""
    from clock import et_date

    today = et_date(now).isoformat()
    try:
        already, _ = _read_failure_status(conn, note, today)
        delivered = already or notify.send(title, message, priority=1)
        tail = (f"paged {today} earlier" if already
                else f"paged {today}" if delivered else f"{_UNDELIVERED} {today}")
        append_run_note(conn, run_id, f"{note} ({detail}); {tail}")
    except Exception as e:  # noqa: BLE001 — paging and the note never break the cycle
        log.warning("market-read failure page/note failed (non-fatal) for %r: %s: %s", title, type(e).__name__, e)


_DD_REASON = "book drawdown"   # kill_rule_status's drawdown-leg reason prefix (pinned by a test)


def _drawdown_only(reasons) -> bool:  # noqa: ANN001
    """True iff every kill-rule reason is the drawdown leg's (``kill_rule_status``: ``book drawdown …``), the one leg
    the #370 latch pages as "Kill rule tripped"."""
    reasons = [r.strip() for r in reasons]
    return bool(reasons) and all(r.startswith(_DD_REASON) for r in reasons)


def _resend_undelivered_read_pages(conn, run_id: int, now: datetime, *,  # noqa: ANN001
                                   dd_trip_paged: bool = False) -> int:
    """#558 review F2: a read-failure page that was NOT delivered is re-sent by a later run the same ET day (the L2
    ticks, every 30 min), whatever that run itself reads, until one is delivered. Stamps this run's note ``paged``
    on delivery, so the kind is not re-paged that day. Returns the number re-sent. Never raises.

    The kill-rule page (#561) is re-sent the same way, except when its trip was the drawdown leg alone and the #370
    latch delivered its own "Kill rule tripped" page this run (``dd_trip_paged``; its 10% warn page does not count): that page was this trip, so the note is
    stamped paged and nothing is sent twice."""
    from clock import et_date

    today = et_date(now).isoformat()
    resent = 0
    for note, title in _READ_FAILURE_PAGES.items():
        try:
            paged, undelivered = _read_failure_status(conn, note, today)
            if paged or undelivered is None or undelivered[0] == run_id:   # this run's own page: it just tried
                continue
            orig, seg = undelivered
            if note == _KILL_NOTE and dd_trip_paged and _drawdown_only(
                    seg[len(_KILL_NOTE) + 2:seg.rindex("); ")].split("; ")):
                append_run_note(conn, run_id, f"{note} (run #{orig}'s trip; the drawdown latch paged it); paged {today}")
                continue
            if not notify.send(title, f"Run #{orig}: {seg}. Re-sent by run #{run_id}: the first page was not "
                                      "delivered.", priority=1):
                log.warning("re-send of run #%d's %r page not delivered — retried next run", orig, title)
                continue
            append_run_note(conn, run_id, f"{note} (re-sent run #{orig}'s page); paged {today}")
            resent += 1
        except Exception as e:  # noqa: BLE001 — paging never breaks the cycle
            log.warning("re-send of %r failed (non-fatal): %s: %s", title, type(e).__name__, e)
    return resent


def _on_cycle_start_read_failure(conn, run_id: int, read: MarketRead, now: datetime, *,  # noqa: ANN001
                                 entry_cycle: bool) -> None:
    """#558: the cycle-start market read failed twice, so this tick runs mark-only (no exit sold) with no entries.
    A WARNING and a run note always. On an entry cycle (the L1: not ``--monitor``, not demo, FORWARD_ENABLED) it
    also skips the day's entries before the council, so it is paged once per ET day (ENTRIES SKIPPED). An L2
    ``--monitor`` tick is not paged for this: its only entries are carry-over attempts (``execution.carry_unfilled``),
    which wait for the next tick (30 min), which re-reads. A triggered exit it held is paged separately (EXIT
    DEFERRED, after the monitor pass)."""
    log.warning("market-state read FAILED at cycle start (%s) — mark-only, no entries this tick; the next tick "
                "(30 min) re-reads.", read.error)
    if entry_cycle:
        _page_read_failure_once(
            conn, run_id, now, note=_SKIPPED_NOTE, title=ENTRIES_SKIPPED_PAGE, detail=read.error,
            message=f"Run #{run_id}: the market-state read failed at cycle start ({read.error}), before the council. "
                    "No entries this cycle (fail-closed), and the L1's 15:45 monitor pass ran mark-only (no exit "
                    "sold). The L1 runs once a day.")
        return
    try:
        append_run_note(conn, run_id, f"{_SKIPPED_NOTE} ({read.error}) — mark-only, no entries")
    except Exception as e:  # noqa: BLE001 — the note is best-effort
        log.warning("cycle-start read-failure note failed (non-fatal): %s: %s", type(e).__name__, e)


def _page_exits_deferred(conn, run_id: int, read: MarketRead, mres, now: datetime) -> None:  # noqa: ANN001
    """#558 review F1: a tick whose market read FAILED ran mark-only, so its triggered exits were held open instead
    of sold. If the mark falls back before a tick reads the market, that sale never happens: page it once per ET
    day. Only exits that could have SOLD count (``mres.deferred_sellable``, review N2): an unsellable time-stop
    re-triggers every tick until expiry, and must not spend the day's page before a real profit-take is held. A
    genuine close, or nothing sellable held, is not paged."""
    deferred = int(getattr(mres, "deferred_sellable", 0) or 0)
    if not read.failed or deferred <= 0:
        return
    _page_read_failure_once(
        conn, run_id, now, note=_DEFERRED_NOTE, title=f"{EXIT_DEFERRED_PAGE} ({deferred} exit(s) held)",
        detail=f"{deferred} exit(s) held; {read.error}",
        message=f"Run #{run_id}: the market-state read failed ({read.error}), so {deferred} sellable triggered "
                "exit(s) were held open, not sold (mark-only). The next tick re-reads; if the mark falls back first, the exit "
                "will not fire.")


def _page_kill_rule_once(conn, run_id: int, config: dict, clock: Clock, *,  # noqa: ANN001
                         dd_trip_paged: bool) -> None:
    """#561: page a tripped §6 kill rule on every entry-eligible L1 (not ``--monitor``, not demo, FORWARD_ENABLED) of an
    NYSE trading day, once per ET day, whatever the market reads: at cycle start or after the council. A
    ``Persistent=true`` catch-up on a trading day may send that day's page; a weekend or holiday run never pages. It used to be sent only after
    ``run_paper_cycle`` halted, inside the post-council re-check's open branch, so a closed or failed read skipped it;
    the dry leg (no drawdown latch, #370) could then be learned one L1 late. ``kill_rule_status`` reads only the DB.
    Notification only: the halt itself is the council skip and ``run_paper_cycle``'s own check, unchanged.

    The debounce is the run note (as ``_page_read_failure_once``): ``kill_rule: TRIPPED (<reasons>); paged <ET date>``
    once a page is delivered, ``page NOT delivered <ET date>`` otherwise, re-sent by the next run that day (the L2
    ticks, ``_resend_undelivered_read_pages``). When the trip is the drawdown leg alone and the drawdown latch (1d)
    delivered its TRIP page this cycle (not its 10% warn), that page WAS this trip (#370): it is noted as paged, not sent twice. A debounce read that fails
    counts as not yet paged (a duplicate page beats a silent one). Never raises: a failed kill-rule read is left to
    the halt path, which fails closed."""
    import nyse_calendar
    from clock import et_date

    try:
        day = et_date(clock.now())
        if not nyse_calendar.is_trading_day(day):   # review D4: no page on a weekend or holiday catch-up
            return
        krs = kill_rule_status(conn, config, clock)
        if not krs.tripped:
            return
        today = day.isoformat()
        reasons = "; ".join(krs.reasons)
        try:
            already, _ = _read_failure_status(conn, _KILL_NOTE, today)
        except Exception as e:  # noqa: BLE001 — unknown ⇒ not yet paged: page rather than stay silent
            log.warning("kill-rule page debounce read failed (%s: %s) — paging anyway", type(e).__name__, e)
            already = False
        by_latch = dd_trip_paged and _drawdown_only(krs.reasons)
        delivered = already or by_latch or notify.send(KILL_RULE_PAGE, f"kill rule tripped: {reasons}", priority=1)
        detail = reasons + ("; the drawdown latch paged it" if by_latch and not already else "")
        tail = (f"paged {today} earlier" if already
                else f"paged {today}" if delivered else f"{_UNDELIVERED} {today}")
        append_run_note(conn, run_id, f"{_KILL_NOTE} ({detail}); {tail}")
    except Exception as e:  # noqa: BLE001 — paging and the note never break the cycle
        log.warning("kill-rule page/note failed (non-fatal): %s: %s", type(e).__name__, e)


def _halt_page_title(notes: list[str]) -> str:
    """The post-cycle page title for a halt that is not the kill rule (#561 N1): it names the cause."""
    if any(n.startswith("KILL switch engaged") for n in notes):
        return "Entries halted — KILL switch engaged"
    if any(n.startswith("convexity_book.account_equity is not configured") for n in notes):
        return "Entries halted — account equity unset"
    return "Entries halted"


def _confirm_open_after_council(conn, run_id: int, clock: Clock, *, demo: bool,  # noqa: ANN001
                                themes: list | None) -> bool:
    """The post-council re-check (PR2 R7): True only if the market reads OPEN right before the entries submit. demo
    always proceeds (its FixedClock reads closed). A genuine close is a WARNING, as before. A FAILED read (#558:
    read twice) is an ERROR; it drops the themes the council just approved, so it is paged once per ET day
    (ENTRIES DROPPED) with their count and noted on the run. ``themes == []`` (the kill state, a cost cap, a
    fail-closed council, or no survivors) had nothing to drop and is not paged: those paths page on their own.
    ``themes is None`` (council off) drops the themes.json pass and is paged."""
    if demo:
        return True
    read = _safe_market_open(clock)
    if read.open:
        return True
    if not read.failed:
        log.warning("Market closed after the council ran — no entries submitted this cycle.")
    elif themes == []:
        log.warning("Market-state read FAILED after the council ran (%s) — no themes were pending; nothing "
                    "dropped.", read.error)
        try:   # review N4: not paged (nothing dropped), but the run still records the failed read
            append_run_note(conn, run_id, f"market_read: FAILED after the council ({read.error}) — no themes "
                                          "pending, nothing dropped")
        except Exception as e:  # noqa: BLE001 — the note is best-effort
            log.warning("post-council read-failure note failed (non-fatal): %s: %s", type(e).__name__, e)
    else:
        dropped = "themes.json (council off)" if themes is None else f"{len(themes)} council-approved theme(s)"
        log.error("Market-state read FAILED after the council ran (%s) — fail-closed: %s dropped, no entries "
                  "submitted this cycle.", read.error, dropped)
        _page_read_failure_once(
            conn, run_id, clock.now(), note=_DROPPED_NOTE, title=ENTRIES_DROPPED_PAGE,
            detail=f"{dropped}; {read.error}",
            message=f"Run #{run_id}: the entry pass was ready with {dropped}, then the market-state read failed "
                    f"({read.error}). None were submitted (fail-closed); the L1 runs once a day.")
    return False


def _corporate_action_settler(conn, config: dict, *, client, now: datetime, run_id: int | None):
    """#586: this cycle's ``corporate_actions.Settler`` (the register + the acquirer-close reader over the existing bars
    adapter; no client, e.g. demo, means a mixed deal cannot be valued and stays open). An unreadable register gives
    a Settler with an EMPTY register and ``register_error`` set: nothing settles, the null passes hold their expiry
    closes this cycle (``corporate_actions.holds_expiry``), the real book runs exactly as on main; logged at WARNING
    and noted on the run. Never raises."""
    import corporate_actions

    close_on = None
    if client is not None:
        try:
            close_on = corporate_actions.bars_close_on(client, feed=to_equity_feed(config["data_feed"]["equity_bars"]))
        except Exception as e:  # noqa: BLE001 — no reader: a mixed deal stays open (UNSETTLED), all cash still settles
            log.warning("corporate-action acquirer-close reader unavailable (%s): mixed deals stay open", e)
    try:
        return corporate_actions.Settler.from_register(now=now, close_on=close_on)
    except Exception as e:  # noqa: BLE001 — fail-closed: settle nothing and hold null expiries, never silent
        err = f"{type(e).__name__}: {e}"
        held = f"null expiries held {et_date(now)}"
        warn = not corporate_actions.noted(conn, held)   # once per ET day at WARNING; the note every cycle
        log.log(logging.WARNING if warn else logging.INFO,
                "corporate-action register unreadable — nothing settles and the null books hold every expiry "
                "close this cycle (rows stay open); the real book is unaffected: %s", err)
        if run_id is not None:
            try:
                append_run_note(conn, run_id, f"corporate_action: register UNREADABLE ({type(e).__name__}); {held}")
            except Exception:  # noqa: BLE001 — the note is best-effort
                pass
        return corporate_actions.Settler(register={}, now=now, close_on=close_on, register_error=err,
                                         warn_register=warn)


def _note_corporate_actions(conn, run_id: int | None, notes: list[str]) -> None:
    """#586: one ``corporate_action:`` run-note segment per cycle naming each settlement (or unsettled row)."""
    if notes and run_id is not None:
        try:
            append_run_note(conn, run_id, "corporate_action: " + "; ".join(notes))
        except Exception as e:  # noqa: BLE001 — the log line already carries each settlement
            log.warning("corporate_action run note failed: %s", e)


def monitor_mode(*, dry_run: bool, market_open: bool, demo: bool) -> tuple[bool, bool]:
    """``(dry_run, mark_only)`` for the real-book monitor pass. Pure → unit-testable.

    A closed market (or an unconfirmed one: ``_safe_market_open`` reads an error as closed) never transmits: dry_run is
    forced (PR2 R1). Outside DRY_RUN it is also MARK-ONLY (#451): marks are written and expiry settles at intrinsic,
    but a triggered profit-take or time-stop is not booked, because no sale happened; the next open-market tick
    re-evaluates it (a real sell if it still triggers and is sellable). DRY_RUN (pure simulation) and demo (an offline run whose FixedClock always reads closed)
    still book exits in-DB at the mark.
    """
    if market_open:
        return dry_run, False
    return True, not dry_run and not demo


def entries_allowed(*, forward_enabled: bool, market_open: bool, demo: bool,
                    market_read_failed: bool = False) -> tuple[bool, str]:
    """Whether to evaluate NEW entries this cycle (PR2 §B). Pure → unit-testable.

    Order matters: ``demo`` always evaluates (the offline experiment must run regardless of
    creds/market). Otherwise an env trades only if it opted in (``FORWARD_ENABLED``) AND the
    market is open — the latter, checked BEFORE the council build, means a holiday / half-day /
    post-close ``Persistent=true`` catch-up pays NO LLM cost and never submits into a closed
    book. The monitor (mark/exit) is gated separately and still runs.
    """
    if demo:
        return True, "demo"
    if not forward_enabled:
        return False, "FORWARD_ENABLED=false — env is installed-but-inert; no entries."
    if not market_open:
        if market_read_failed:   # #558: say what happened — an unconfirmed state, not a closed market
            return False, "market-state read failed (fail-closed) — no entries, no LLM spend."
        return False, "market closed (holiday/half-day/after-hours) — no entries, no LLM spend."
    return True, "ok"


def _refresh_council_markers(conn, candidates: list, *, config: dict, client, cache, as_of, run_id: int | None) -> list:
    """council.marker_refresh (default off): recompute the sentinels' price markers for the council pack.
    Off, demo (no client) or any setup error → the candidates unchanged; the counts ride the run note.
    ``run_id=None`` (the §10.13 held pass) writes no run note: that pass never touches the L1's runs row."""
    if marker_refresh.mode(config) == "off" or client is None or cache is None:
        return candidates
    try:
        from data.market import MarketData, default_fetch_window

        fetch_start, _ = default_fetch_window(as_of)
        market = MarketData(cache, client=client, fetch_start=fetch_start, fetch_end=as_of,
                            feed=to_equity_feed(config["data_feed"]["equity_bars"]))
        _, benchmark = _scan_universe(config)
        out, counts = marker_refresh.refresh_candidates(candidates, config=config, conn=conn, as_of=as_of,
                                                        market=market, benchmark=benchmark)
    except Exception as e:  # noqa: BLE001 — fail-soft: the persisted markers render as before
        log.warning("marker refresh skipped (non-fatal): %s", e)
        if run_id is not None:
            append_run_note(conn, run_id, f" · marker_refresh: error {type(e).__name__}")
        return candidates
    log.info("Marker refresh: mode=%s refreshed=%d kept=%d", counts["mode"], counts["refreshed"], counts["kept"])
    if run_id is not None:
        append_run_note(conn, run_id, f" · marker_refresh: mode={counts['mode']} refreshed={counts['refreshed']} "
                                      f"kept={counts['kept']}")
    return out


def _scan_universe(config: dict) -> tuple[dict[str, list[str]], str]:
    """The discovery scan baskets + benchmark from config.universe (curated thematic baskets)."""
    uni = config.get("universe", {})
    baskets = {
        str(k): [str(s).upper() for s in v]
        for k, v in uni.get("themes", {}).items()
        if not str(k).startswith("_")
    }
    benchmark = str(uni.get("benchmarks", {}).get("broad", "SPY")).upper()
    return baskets, benchmark


def run_discover(demo: bool = False) -> int:
    """L0 weekly discovery scan (T3) — surface NEW candidates into the sentinel store.

    DISCOVERS only: it never trades, never submits, runs no monitor. The candidates it persists
    are judged by the council on the next L1 cycle and disposed by the deterministic gates (the
    hard seam is unchanged). The KILL switch and FORWARD_ENABLED gate it; a tripped kill RULE does not (the scan,
    its framer and the 3B / shares null books keep running, operator word 2026-11-12). Safe market-closed (reads
    as-of data, submits nothing).
    """
    if kill_switch_active():
        log.warning("KILL switch engaged — discovery halted (no scan, no spend).")
        return 0

    config = load_config()
    disc = config.get("discovery", {})
    if not demo and not disc.get("enabled", False):
        log.info("Discovery disabled (config.discovery.enabled=false).")
        return 0
    if not demo and not bool(config.get("forward_enabled", False)):
        log.info("FORWARD_ENABLED=false — discovery inert (no scan, no spend).")
        return 0
    _banner("DISCOVERY (sentinel scan)" + (" · DEMO" if demo else ""))

    demo_db = None
    if demo:
        demo_db = tempfile.NamedTemporaryFile(prefix="dramatic_disc_", suffix=".db", delete=False)
        demo_db.close()
        conn = state.connect(demo_db.name)
    else:
        conn = get_db(config)
    client = None
    try:
        _ensure_schema(conn)
        baskets, benchmark = _scan_universe(config)
        if not baskets:
            log.warning("No scan baskets configured (config.universe.themes) — nothing to discover.")
            return 0
        all_syms = sorted({s for members in baskets.values() for s in members} | {benchmark})
        params = MarkerParams(**dict(disc.get("markers", {})))
        horizon = int(disc.get("reference_horizon_days", 180))
        equity_feed = gate_feed = None  # set in the live branch; demo uses Synthetic (feeds unused)
        event_provider, ev_reason = None, "demo"  # the structural-event leg — live branch only

        if demo:
            clock: Clock = FixedClock(datetime.now(UTC))
            as_of = clock.now()
            movers = [s for members in baskets.values() for s in members[:2]]  # first two per basket ramp
            market = discovery.synthetic_market(all_syms, as_of, movers=movers)
            run_id = record_run(conn, mode="DISCOVERY-DEMO", equity=None, note="discovery demo",
                                frame_version=compute_frame_version(config),
                                data_feed=data_feed_stamp(config),
                                discovery_funnel=discovery.DISCOVERY_FUNNEL_VERSION)
            log.info("(demo: ephemeral DB %s — real sentinel store untouched)", demo_db.name)
        else:
            try:
                api_key, secret_key = require_alpaca_credentials(config)
            except ConfigError as e:
                log.error("%s", e)
                return 1
            from data.alpaca_client import AlpacaClient, alpaca_timeout
            from data.cache import PointInTimeCache
            from data.market import MarketData, default_fetch_window

            client = AlpacaClient(api_key, secret_key, paper=config["alpaca"]["paper"], timeout=alpaca_timeout(config))
            clock = LiveClock(client)
            as_of = clock.now()
            fetch_start, _ = default_fetch_window(as_of)
            cache = PointInTimeCache(config.get("cache", {}).get("dir", "data/cache"))
            # Data-feed roles (the data-feed upgrade): equity_bars (SIP) feeds the discovery markers via
            # MarketData + the null books' RV; option_gate feeds the null books' chains.
            equity_feed = to_equity_feed(config["data_feed"]["equity_bars"])
            gate_feed = to_option_feed(config["data_feed"]["option_gate"])
            market = MarketData(cache, client=client, fetch_start=fetch_start, fetch_end=as_of,
                                feed=equity_feed)
            run_id = record_run(conn, mode="DISCOVERY", equity=None, note="weekly scan",
                                frame_version=compute_frame_version(config),
                                data_feed=data_feed_stamp(config),
                                discovery_funnel=discovery.DISCOVERY_FUNNEL_VERSION)
            # The structural-event leg (PREREG_EVENT_LEG): fail-SOFT factory — a missing UA or
            # construction failure degrades to a motion-only scan, LOUDLY (status + note stamp).
            from data.structural_events import build_event_provider
            event_provider, ev_reason = build_event_provider(config, cache, as_of)

        # A tripped kill RULE halts the real book and the council only. The scan, its LLM framer (~$0.002 a week) and
        # the 3B and shares null books keep running, so the brain-off controls keep their sentinel feed (§6 addendum,
        # operator word 2026-11-12). Only the KILL switch, checked above, stops L0.
        if kill_rule_status(conn, config, clock).tripped:
            log.warning("Kill rule tripped — the real book and the council are halted; the L0 scan and null books run.")

        # Novelty/dedup: never re-surface a hand-seed name, an open position, or a live sentinel.
        sentinel_syms = state.active_sentinel_symbols(conn)
        exclude = set(state.open_position_symbols(conn)) | sentinel_syms
        try:
            exclude |= {t.symbol for t in active_themes(load_themes(config.get("themes_path", "themes.json")))}
        except Exception as e:  # noqa: BLE001 — a missing themes.json must not break a scan
            log.warning("themes.json load failed (%s) — scanning without hand-seed exclusion.", e)

        result = scan_baskets(
            baskets, as_of, market=market, benchmark=benchmark, params=params,
            exclude_symbols=exclude, max_scan_names=int(disc.get("max_scan_names", 200)),
            top_k=int(disc.get("scan_top_k", 8)), n_controls=int(disc.get("n_random_controls", 5)),
            event_provider=event_provider,
        )
        # Event-leg status — structured, logged AND stamped into runs.note (record_run fires
        # BEFORE the scan, so the counters need this post-scan write; journald rotates, the runs
        # row doesn't). 'ON, 0 fresh' must never be indistinguishable from a broken leg.
        if event_provider is not None:
            from data.structural_events import event_status_line, form_set_hash
            ctr = event_provider.counters
            # `sentinel_syms` is the SAME pre-scan snapshot the novelty dedup used — a fresh-event
            # name in it was blocked from surfacing THIS scan (detected-but-unjudgeable, stamped
            # `fresh_on_active_lineage=` — the 2026-07-13 LUNR gap record).
            ev_status = event_status_line(
                form_set_hash((disc.get('events', {}) or {}).get('forms', [])), ctr,
                active_lineage=sentinel_syms)
            if ctr.systemic_failure():
                log.warning("Event leg SYSTEMIC failure — %s", ev_status)
                notify.send("Discovery event leg failing", ev_status)
        else:
            ev_status = f"events:OFF reason={ev_reason}"
            if not demo:
                log.warning("Event leg OFF (%s) — motion-only scan.", ev_reason)
        log.info("Discovery %s", ev_status)
        if not demo:
            append_run_note(conn, run_id, ev_status)
        # PR2: the bounded LLM framer adjudicates the confounds + grounds on the MARKERS over the
        # top-K. Fail-closed: framer over-budget / unavailable → frame nothing (no new sentinels this
        # scan). The skeptic disposes — only the framed survive (artifacts / NEUTRAL are dropped).
        framings: dict = {}
        if result.surfaced:
            framer_router = _build_framer_router(config, demo=demo, disc=disc)
            if framer_router is None:
                result.surfaced = []
            else:
                from council.sentinel import frame_candidates

                framings = frame_candidates(result.surfaced, framer_router, as_of=as_of)
                log.info(framer_router.ledger.summary())
                result.surfaced = [s for s in result.surfaced if s.markers.symbol in framings]
        counts = sentinels.persist_discovery(conn, result, run_id=run_id,
                                             as_of_iso=as_of.isoformat(), framings=framings)
        dormant = state.expire_stale_sentinels(
            conn, as_of=as_of, ttl_days=int(disc.get("sentinel_ttl_days", 35))
        )
        resolved = resolve_due_references(conn, market, now=as_of, horizon_days=horizon)
        log.info(
            "Discovery: scanned=%d cleared=%d surfaced=%d controls=%d · dormant(ttl)=%d refs_resolved=%d",
            result.n_scanned, result.n_cleared, counts["sentinels"], counts["controls"], dormant, resolved,
        )
        for s in result.surfaced:
            log.info("  + %-6s %-7s score=%.2f (%s) — basket=%s", s.markers.symbol, s.direction,
                     s.inflection_score, s.gate_reason, s.markers.basket)

        # No-gate fixed-basket book 3B (PREREG_FIXED_BASKET_NULL, PR2b) — weekly, gate-OFF + EQUAL-WEIGHT
        # over the WHOLE eligible basket with the MOTION-derived direction. real−3B = the bundled
        # apparatus-vs-basket read. FAIL-SOFT + never-broker.
        if config.get("fixed_basket", {}).get("enabled", True):
            try:
                chain_provider = (SyntheticChainProvider(as_of=as_of.date()) if demo
                                  else AlpacaChainProvider(client, equity_feed=equity_feed,
                                                           option_feed=gate_feed))
                fbr3b = fixed_basket.run_fixed_basket_3b_cycle(
                    config=config, conn=conn, clock=clock, provider=chain_provider, market=market,
                    benchmark=benchmark, params=params, run_id=run_id,
                )
                log.info("No-gate(3B basket) book: booked=%d vetoed=%d %s skipped=%d errors=%d%s",
                         fbr3b.booked, fbr3b.vetoed, dict(fbr3b.veto_reasons), fbr3b.skipped,
                         fbr3b.errors, " HALTED" if fbr3b.halted else "")
                if fbr3b.errors:
                    notify.send("Fixed-basket 3B eval errors (non-fatal)",
                                f"{fbr3b.errors} 3B name eval(s) threw this scan "
                                f"(see journal WARNINGs) — the null arm may be degraded.")
            except Exception as e:  # noqa: BLE001 — fail-soft: never breaks the scan
                log.warning("no-gate 3B book pass failed (non-fatal): %s", e)
                notify.send("Fixed-basket 3B failed (non-fatal)", str(e))

        # Shares descriptive null (PREREG_FIXED_BASKET_NULL §2/§5, PR2c) — convexity vs LINEAR over the
        # SAME option-eligible basket names. The report is DESCRIPTIVE, shown ALONGSIDE the option tails,
        # NEVER scored against them (§5). FAIL-SOFT + never-broker.
        if config.get("shares_basket", {}).get("enabled", True):
            try:
                sh_provider = (SyntheticChainProvider(as_of=as_of.date()) if demo
                               else AlpacaChainProvider(client, equity_feed=equity_feed,
                                                        option_feed=gate_feed))
                sbr = shares_basket.run_shares_basket_cycle(
                    config=config, conn=conn, clock=clock, provider=sh_provider, market=market,
                    benchmark=benchmark, params=params, run_id=run_id,
                )
                if sbr.booked or sbr.halted:
                    log.info("Shares(null) book: booked=%d vetoed=%d skipped=%d errors=%d%s",
                             sbr.booked, sbr.vetoed, sbr.skipped, sbr.errors,
                             " HALTED" if sbr.halted else "")
                report = shares_basket.shares_return_report(conn, market, now=as_of)
                log.info("Shares(null) DESCRIPTIVE return report (NOT vs the option tails): %s", report["horizons"])
            except Exception as e:  # noqa: BLE001 — fail-soft: never breaks the scan
                log.warning("shares null book pass failed (non-fatal): %s", e)
                notify.send("Shares null failed (non-fatal)", str(e))

        # Cluster-cap curation backstop (PREREG §5, report-not-gate) — trailing-return correlations over the
        # names the system considers; surfaces co-moving pairs NOT co-clustered so the operator can curate
        # the map. It NEVER edits the map (hard seam) or gates a trade. The NO-FETCH read uses client=None so
        # it can't fetch beyond what the scan already cached. INDEPENDENT fail-soft block.
        if config.get("cluster_diagnostic", {}).get("enabled", True):
            try:
                import cluster_diagnostic
                from data.market import MarketData as _MarketData
                nofetch = _MarketData(market.cache, client=None, fetch_start=market.fetch_start,
                                      fetch_end=market.fetch_end)
                crep = cluster_diagnostic.cluster_curation_report(conn, config, as_of, nofetch)
                gaps = crep["gaps_full_n"]
                log.info("Cluster diagnostic: universe=%d median_corr=%s · %d full-N non-co-clustered gap(s)%s",
                         crep["universe_n"], crep["universe_median_corr"], len(gaps),
                         f" (top {gaps[0]['pair']} flag={gaps[0]['flag']})" if gaps else "")
            except Exception as e:  # noqa: BLE001 — fail-soft: never breaks the scan
                log.warning("cluster diagnostic failed (non-fatal): %s", e)
                notify.send("Cluster diagnostic failed (non-fatal)", str(e))

        # Basket-quality report (IMPLEMENTATION_PLAN.md:171; PREREG_FIXED_BASKET_NULL 74-79; report-not-gate) —
        # closes the survivorship→basket-curation loop over the curated scan baskets; surfaces curation drift so
        # the operator can curate universe.themes BY HAND (hard seam, never auto). Writes no DB row, no migration.
        # NO-FETCH (client=None). INDEPENDENT fail-soft block.
        if config.get("basket_quality", {}).get("enabled", True):
            try:
                import basket_quality
                from data.market import MarketData as _MarketData
                bq_nofetch = _MarketData(market.cache, client=None, fetch_start=market.fetch_start,
                                         fetch_end=market.fetch_end)
                brep = basket_quality.basket_quality_report(conn, config, as_of, bq_nofetch)
                drift = brep["curation_drift_indicators"]
                dd = sum(1 for d in drift if "data-dead" in d["indicator"])
                deg = sum(1 for d in drift if "degenerate" in d["indicator"])
                nsurf = sum(len(b["funnel"]["never_surfaced_curated"]) for b in brep["baskets"].values())
                log.info("Basket quality: %d baskets · %d data-dead · %d never-surfaced curated · %d degenerate%s",
                         len(brep["baskets"]), dd, nsurf, deg, "" if brep["mature"] else " (record ACCRUING)")
            except Exception as e:  # noqa: BLE001 — fail-soft: never breaks the scan
                log.warning("basket-quality report failed (non-fatal): %s", e)
                notify.send("Basket-quality report failed (non-fatal)", str(e))
        return 0
    finally:
        conn.close()
        if demo_db is not None:
            Path(demo_db.name).unlink(missing_ok=True)


def _kill_timeout(config: dict) -> tuple[float, float]:
    """The Alpaca timeout for the KILL-time cancel (#554 review). A bad ``alpaca_http`` block must not skip the
    cancel: fall back to the defaults, and page it."""
    from data.alpaca_client import DEFAULT_CONNECT_TIMEOUT_S, DEFAULT_READ_TIMEOUT_S, alpaca_timeout

    try:
        return alpaca_timeout(config)
    except ValueError as e:
        log.error("KILL: invalid alpaca_http (%s) — cancelling with the default timeouts", e)
        try:
            notify.send("KILL: invalid alpaca_http config",
                        f"{e}. The KILL-time cancel ran with the default timeouts "
                        f"({DEFAULT_CONNECT_TIMEOUT_S:g}s, {DEFAULT_READ_TIMEOUT_S:g}s); every other unit refuses "
                        "to start until it is fixed.", priority=1)
        except Exception:  # noqa: BLE001 — paging never breaks the KILL halt
            log.warning("KILL alpaca_http page failed to send")
        return DEFAULT_CONNECT_TIMEOUT_S, DEFAULT_READ_TIMEOUT_S


def _cancel_resting_entries_on_kill(cli_live: bool, demo: bool) -> int:
    """#389 (operator word 2026-10-29, option a): under the KILL switch, cancel this project's own RESTING ENTRY
    orders, so nothing new can fill after a kill. That means the journal's 'pending' rows (an L1 entry or a carry
    attempt, #386), and it ends live carry intents. Exits ('closing' rows) are never touched: a resting
    SELL_TO_CLOSE reduces risk. Ids come only from this journal, never from an account listing (the account is
    shared).

    Every cancel is settled: a fill found is confirmed, never dropped, and an unconfirmed cancel stays pending for the
    next tick. A carry intent ends only once none of its attempts is unconfirmed (an ended intent with a live attempt
    would leave that order unmanaged). A row placed on a venue other than the one the current config reaches (KILL
    pulled together with a PAPER / LIVE flip) is never sent to the wrong endpoint: it stays pending and is named in a
    priority-1 page for a manual cancel. Best-effort: never raises, so the KILL halt always holds. Returns the number
    cancelled."""
    if demo:
        return 0
    try:
        import carry

        config = load_config()
        conn = get_db(config)
        try:
            pending = state.pending_convexity_positions(conn)
            intents = state.carried_convexity_positions(conn)
            if not pending and not intents:
                return 0
            cancelled, filled, unsure, wrong_venue, filled_intents = 0, 0, set(), [], set()
            if pending:
                is_live = live_allowed(config, cli_live)
                api_key, secret_key = require_alpaca_credentials(config)   # raising here changes nothing
                broker = _select_broker(config, is_live=is_live, api_key=api_key, secret_key=secret_key,
                                        dry_run=bool(config.get("safety", {}).get("dry_run", True)), equity=None,
                                        timeout=_kill_timeout(config))
                now_iso = datetime.now(UTC).isoformat()
                for pos in pending:
                    run = conn.execute("SELECT mode FROM runs WHERE id = ?", (pos["run_id"],)).fetchone() \
                        if pos["run_id"] is not None else None
                    if run is not None and (str(run["mode"]).upper() == "LIVE") != is_live:
                        wrong_venue.append(pos)
                        unsure.add(carry.attempt_of(pos))
                        continue
                    info = (carry.cancel_and_settle(broker, pos["order_id"], pos=pos, now=datetime.now(UTC), conn=conn)
                            if pos["order_id"] else None)
                    if info is None:
                        unsure.add(carry.attempt_of(pos))
                        log.warning("KILL: could not confirm the cancel of #%d %s — retried on the next tick",
                                    pos["id"], pos["contract_symbol"])
                    elif info["state"] == "filled":
                        carry.confirm_fill(conn, pos, info, now_iso)   # filled before the cancel: it is real
                        filled += 1
                        filled_intents.add(carry.attempt_of(pos))
                    else:
                        state.drop_convexity_position(conn, int(pos["id"]), reason="kill_cancelled")
                        cancelled += 1
            ended = 0
            for intent in intents:
                iid = int(intent["id"])
                if iid in unsure:
                    # an attempt's cancel is unconfirmed: keep the intent so the attempt stays managed, but mark it
                    # killed — the carry worker then only settles it and never places a new attempt, even if KILL is
                    # lifted before the next tick
                    state.mark_carry_killed(conn, iid)
                    continue
                state.drop_convexity_position(conn, iid, reason="carry_filled" if iid in filled_intents
                                              else "kill_cancelled")
                ended += 1
            if wrong_venue:
                notify.send("KILL: resting order on another venue — cancel by hand",
                            "; ".join(f"#{p['id']} {p['contract_symbol']} order {p['order_id']}" for p in wrong_venue)
                            + " was placed on the other venue than the current config reaches; not cancelled.",
                            priority=1)
            unconfirmed = len(pending) - cancelled - filled - len(wrong_venue)
            if cancelled or filled or ended or unconfirmed:
                # an unconfirmed cancel pages too, every tick it persists: a failed cancel request is swallowed by
                # the broker, and silence would read as "entries pulled"
                notify.send("KILL: resting entry orders",
                            f"cancelled {cancelled}, filled before the cancel {filled}, carry intents ended {ended}; "
                            f"UNCONFIRMED {unconfirmed} (retried next tick — check the venue if it persists); "
                            "exits untouched.", priority=1)
            return cancelled
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 — the KILL halt must hold whatever happens here
        log.warning("KILL: resting-entry cancel failed (halt still holds): %s", e)
        return 0


def run_once(cli_live: bool = False, demo: bool = False, monitor_only: bool = False) -> int:
    if kill_switch_active():
        log.warning("KILL switch engaged — halting. Remove the KILL file/env to resume.")
        _cancel_resting_entries_on_kill(cli_live, demo)   # #389: nothing new can fill after a kill
        return 0

    config = load_config()
    from data.alpaca_client import alpaca_timeout

    alpaca_timeout(config)   # #554: a bad alpaca_http block stops the unit here, before anything runs (fail-closed)
    is_live = live_allowed(config, cli_live)
    mode = "DEMO (offline synthetic)" if demo else ("LIVE" if is_live else "PAPER")
    _banner(mode + (" · MONITOR-ONLY" if monitor_only else ""))
    if cli_live and not is_live:
        log.warning("--live requested but gates not satisfied — continuing in PAPER mode.")

    demo_db = None
    if demo:
        demo_db = tempfile.NamedTemporaryFile(prefix="dramatic_demo_", suffix=".db", delete=False)
        demo_db.close()
        conn = state.connect(demo_db.name)
    else:
        conn = get_db(config)
    chain_cache = None
    client = None
    try:
        _ensure_schema(conn)
        dry_run = bool(config.get("safety", {}).get("dry_run", True))

        shadow_gate_provider = None  # the INDICATIVE dual-read arm — live branch only
        if demo:
            clock = FixedClock(datetime.now(UTC))
            provider = SyntheticChainProvider(as_of=clock.now().date())
            quote_provider = provider  # synthetic chain doubles as a QuoteProvider
            broker = PaperBroker(config.get("convexity_book", {}).get("account_equity", 100000.0))
            run_id = record_run(conn, mode="PAPER-DEMO", equity=broker.account_equity(), note="demo",
                                frame_version=compute_frame_version(config),
                                data_feed=data_feed_stamp(config))
            log.info("(demo: ephemeral DB %s — real book untouched)", demo_db.name)
        else:
            try:
                api_key, secret_key = require_alpaca_credentials(config)
            except ConfigError as e:
                log.error("%s", e)
                log.error("(No Alpaca creds — use `python orchestrator.py --demo` for an offline run.)")
                return 1
            from data.alpaca_client import AlpacaClient, alpaca_timeout
            from data.cache import PointInTimeCache

            client = AlpacaClient(api_key, secret_key, paper=config["alpaca"]["paper"], timeout=alpaca_timeout(config))
            try:
                equity = _read_opening_equity(client)
            except Exception as e:  # noqa: BLE001 — fail-closed
                log.error("Could not reach Alpaca: %s", e)
                return 1
            clock = LiveClock(client)
            # Data-feed roles (the data-feed upgrade): RV/underlying on equity_bars (SIP); the gate
            # authorizes on option_gate (INDICATIVE in PR1, fail-closed); the L2 monitor marks on
            # option_monitor (free, degrade-and-continue).
            equity_feed = to_equity_feed(config["data_feed"]["equity_bars"])
            gate_feed = to_option_feed(config["data_feed"]["option_gate"])
            monitor_feed = to_option_feed(config["data_feed"]["option_monitor"])
            provider = AlpacaChainProvider(client, equity_feed=equity_feed, option_feed=gate_feed)
            # The INDICATIVE shadow arm (PREREG_DATA_FEED_OPRA_SEQUENCING §6): additive dual-read
            # beside the OPRA gate-of-record; it never authorizes (it can only tighten via the
            # date-gated disagree-veto) and every failure is a recorded coverage-guard row.
            shadow_gate_provider = AlpacaChainProvider(
                client, equity_feed=equity_feed, option_feed=to_option_feed("indicative"))
            quote_provider = AlpacaQuoteProvider(
                client, option_feed=monitor_feed,
                failure_budget=config.get("monitor", {}).get("mark_failure_budget",
                                                              DEFAULT_MARK_FAILURE_BUDGET))
            # Broker: REAL-MONEY only under the triple-gate; else the paper endpoint (DRY_RUN
            # logs-and-simulates in BOTH). PREREG_REAL_MONEY_BROKER §2.
            broker = _select_broker(config, is_live=is_live, api_key=api_key, secret_key=secret_key,
                                    dry_run=dry_run, equity=equity)
            chain_cache = PointInTimeCache(config.get("cache", {}).get("dir", "data/cache"))
            run_id = record_run(conn, mode=mode, equity=equity, note="paper cycle",
                                frame_version=compute_frame_version(config),
                                data_feed=data_feed_stamp(config))
            log.info("Execution: %s", "DRY_RUN (orders logged, not sent)" if dry_run
                     else ("LIVE REAL-MONEY SUBMIT" if is_live else "LIVE PAPER SUBMIT"))

        # Market state, checked ONCE per cycle, FAIL-CLOSED (PR2 R5). Gates both the monitor's
        # real submits (below) and the entry path (§2). Unknown/error ⇒ treated as closed.
        market_read = _safe_market_open(clock)
        market_open = market_read.open
        if market_read.failed:   # #558: read twice and failed — on the L1 this skips the day's entries (paged)
            _on_cycle_start_read_failure(
                conn, run_id, market_read, clock.now(),
                entry_cycle=not monitor_only and not demo and bool(config.get("forward_enabled", False)))

        # 1. Monitor pass — reconcile pending real orders, then mark + fire exits.
        #    When the market is CLOSED the monitor runs MARK-ONLY (monitor_mode): dry_run is forced
        #    true so a real SELL_TO_CLOSE never transmits into a closed options book (PR2 R1) — covers
        #    half-days, holidays, and a Persistent=true post-close catch-up — and, outside DRY_RUN, a
        #    triggered exit is deferred, not booked without a sale (#451). Real exits fire on an
        #    open-market cycle (L1 at 15:45 ET; the L2 intraday ticks).
        reconciled = reconcile_pending(conn=conn, broker=broker, clock=clock, config=config)
        if reconciled:
            log.info("Reconciled %d pending order(s).", reconciled)
        monitor_dry_run, mark_only = monitor_mode(dry_run=dry_run, market_open=market_open, demo=demo)
        # #586: the corporate-action register for this cycle (null books settle; the real book is flagged, never booked).
        settler = _corporate_action_settler(conn, config, client=client, now=clock.now(), run_id=run_id)
        mres = monitor_positions(
            settler=settler, conn=conn, clock=clock, quote_provider=quote_provider, config=config,
            underlying_price_of=provider.underlying_price, broker=broker,
            dry_run=monitor_dry_run, mark_only=mark_only,
            mark_only_cause=market_read.mark_only_cause,
        )
        log.info(
            "Monitor: marked=%d closed=%d (expiry=%d profit=%d time=%d) deferred=%d orphaned=%d pt_unsellable_bid=%d "
            "read_errors=%d unmarked=%d realized=$%.0f",
            mres.marked, mres.closed, mres.expired, mres.profit_taken, mres.time_stopped,
            mres.deferred, mres.orphaned, mres.pt_unsellable_bid, mres.read_errors, mres.unmarked, mres.realized_pnl,
        )
        if not demo:
            # #558 F1/N2: sellable exits held by a FAILED read (not a close) page once per ET day. (The F2/N3 re-send
            # of an undelivered page runs after 1d below, still after the monitor pass.)
            _page_exits_deferred(conn, run_id, market_read, mres, clock.now())

        # 1b. Brain-off NULL shadow book (T3 PR3b) — mark + exit the simulated control book alongside
        #     the real monitor, every cycle. FAIL-SOFT: a measurement-control bug must never halt the
        #     real trade cycle, and it never reaches the broker (shadow_book imports none).
        #     #477: the null books take the real monitor's SAME mark_only (monitor_mode above, from the one
        #     fail-closed market read), so a closed-market tick books no null-book profit-take/time-stop either.
        try:
            smr = shadow_book.mark_shadow_positions(
                conn=conn, clock=clock, quote_provider=quote_provider, config=config,
                underlying_price_of=provider.underlying_price, mark_only=mark_only,
                mark_only_cause=market_read.mark_only_cause, settler=settler,
            )
            if smr.marked or smr.closed or smr.deferred or smr.pt_unsellable_bid or smr.ca_unsettled:
                log.info("Shadow(null) monitor: marked=%d closed=%d (expiry=%d profit=%d time=%d corporate_action=%d) "
                         "deferred=%d pt_unsellable_bid=%d corporate_action_unsettled=%d", smr.marked, smr.closed,
                         smr.expired, smr.profit_taken, smr.time_stopped, smr.ca_settled, smr.deferred,
                         smr.pt_unsellable_bid, smr.ca_unsettled)
            _note_corporate_actions(conn, run_id, smr.ca_notes)
        except Exception as e:  # noqa: BLE001 — fail-soft: the shadow control never breaks the cycle
            log.warning("shadow mark pass failed (non-fatal): %s", e)
            notify.send("Shadow book mark failed (non-fatal)", str(e))

        # 1c. No-gate 3A null book (PREREG_FIXED_BASKET_NULL, PR2a) — mark + exit the gate-off control
        #     alongside, same fail-soft + never-broker. shadow − 3A = the IV gate's marginal value.
        if config.get("fixed_basket", {}).get("enabled", True):
            try:
                fmr = fixed_basket.mark_fixed_basket_positions(
                    conn=conn, clock=clock, quote_provider=quote_provider, config=config,
                    underlying_price_of=provider.underlying_price, mark_only=mark_only,
                    mark_only_cause=market_read.mark_only_cause, settler=settler,
                )
                if fmr.marked or fmr.closed or fmr.deferred or fmr.pt_unsellable_bid or fmr.ca_unsettled:
                    log.info("No-gate(3A) monitor: marked=%d closed=%d (expiry=%d profit=%d time=%d "
                             "corporate_action=%d) deferred=%d pt_unsellable_bid=%d corporate_action_unsettled=%d",
                             fmr.marked, fmr.closed, fmr.expired, fmr.profit_taken, fmr.time_stopped, fmr.ca_settled,
                             fmr.deferred, fmr.pt_unsellable_bid, fmr.ca_unsettled)
                _note_corporate_actions(conn, run_id, fmr.ca_notes)
            except Exception as e:  # noqa: BLE001 — fail-soft: the gate null never breaks the cycle
                log.warning("no-gate 3A mark pass failed (non-fatal): %s", e)
                notify.send("Fixed-basket 3A mark failed (non-fatal)", str(e))

        # 1c'. #593: one line for this cycle's mark-history writes across every book (real, shadow, 3A, 3B): INFO, or a
        #      WARNING with the counts when any write failed. Telemetry only; never raises.
        mark_history.log_cycle_tally()
        # 1c''. #586: open rows in any book unmarked for >= 3 NYSE trading days: the cycle's "Stale marks:" line, a
        #       WARNING per row naming the listing guard's reason, and a run note. Telemetry only; never raises.
        try:
            import stale_marks

            if mres.ca_flagged:   # #586: real positions on a delisted register name: open, paged, never booked here
                log.warning("Monitor: corporate_action_flagged=%d real position(s) left open, not booked",
                            mres.ca_flagged)
            stale_marks.report(conn, now=clock.now(), run_id=run_id, settler=settler)
        except Exception as e:  # noqa: BLE001 — telemetry never breaks the cycle, but it says it failed
            log.warning("stale-mark check failed (non-fatal): %s", e)

        # 1d. Drawdown pages (#355/#366 warn, #370 kill-rule trip; operator: L1 + L2) — right after the monitor
        #     pass, so it reads the marks this cycle just wrote. Runs in L1 and in every L2 --monitor tick (a
        #     crossing pages within one tick, not up to a trading day late); the latch's hysteresis keeps it to one
        #     page per upward crossing. Notification only: never touches the kill rule; never raises.
        dd_trip_paged = _page_drawdown_warn(conn, config, demo=demo) == "tripped"   # only the trip page is #561's
        if not demo:
            # #558 F2/N3: re-send a page an earlier run today could not deliver: after the monitor pass, so a stalled
            # Pushover never delays the exits, and after 1d, so a drawdown-leg kill page the latch just delivered is
            # not sent twice (#561).
            _resend_undelivered_read_pages(conn, run_id, clock.now(), dd_trip_paged=dd_trip_paged)

        # 1e. Carry-over (#386; execution.carry_unfilled, default off): an L1 entry that went unfilled at the close
        #     is re-gated and resubmitted the next session, walking from mid to the ask, through the SAME
        #     run_paper_cycle pipeline as an L1 entry (every check re-runs on fresh data). After reconcile_pending
        #     (which turns the unfilled entry into a carry intent), in L1 and every L2 tick.
        if not demo:
            try:
                import carry

                carry_ok, _why = entries_allowed(forward_enabled=bool(config.get("forward_enabled", False)),
                                                 market_open=market_open, demo=demo)
                placed = carry.work_carried(conn, config=config, clock=clock, provider=provider, broker=broker,
                                            run_id=run_id, chain_cache=chain_cache,
                                            shadow_provider=shadow_gate_provider, market_open=market_open,
                                            entries_ok=carry_ok)
                if placed:
                    log.info("Carry-over: placed %d attempt(s).", placed)
            except Exception as e:  # noqa: BLE001 — fail-closed: an error here places nothing and never breaks the cycle
                log.warning("carry-over pass failed (non-fatal; nothing placed): %s", e)

        # 1f. Venue-vs-journal expiry check (#444 option (a); records/2026-11-10_expiry_exercise_audit_DRAFT.md): each
        #     L2 tick, market open or closed, reads the venue quantity of every real-book contract not yet expired (per
        #     contract via broker.venue_quantity, never an account listing; §3a.3) and pages any difference from the
        #     journal. READ-ONLY: sends, cancels and closes nothing. After the monitor pass, so it sees this tick's
        #     closes. The CONFIGURED dry_run (not monitor_dry_run, forced on a closed tick): off under DRY_RUN only.
        if monitor_only and not demo:
            try:
                import venue_check

                venue_check.run_tick(conn, broker=broker, clock=clock, dry_run=dry_run, paper_account=not is_live,
                                     run_id=run_id, underlying_price_of=provider.underlying_price)
            except Exception as e:  # noqa: BLE001 — telemetry never breaks the cycle
                log.warning("venue check failed (non-fatal): %s", e)
                try:   # the run must show that it failed, not silence
                    append_run_note(conn, run_id, f"venue_check: FAILED {type(e).__name__}")
                except Exception:  # noqa: BLE001 — the note is best-effort
                    pass

        # 2. Council pass → themes (T2). The council PROPOSES; the deterministic gates in
        #    run_paper_cycle still DISPOSE. Entries are gated BEFORE any LLM spend by
        #    FORWARD_ENABLED + market-open (PR2 §B): an inert env or a closed market pays
        #    nothing and submits nothing. Kill checks then run FIRST so no spend when halted.
        #    council.enabled=false → themes=None → run_paper_cycle uses themes.json (T1 fallback).
        if not monitor_only:
            if not demo and bool(config.get("forward_enabled", False)):
                # #561: a tripped kill rule is paged on every entry-eligible L1, once per ET day, before the market
                # read gates the entry pass and before the council and the re-check: no market read can skip it.
                # kill_rule_status reads only the DB. Page only; never raises; the halt is below, unchanged.
                _page_kill_rule_once(conn, run_id, config, clock, dd_trip_paged=dd_trip_paged)
            allowed, why = entries_allowed(
                forward_enabled=bool(config.get("forward_enabled", False)),
                market_open=market_open, demo=demo, market_read_failed=market_read.failed,
            )
            if not allowed:
                log.info("Entries skipped: %s", why)
            else:
                themes = None
                # PREREG_DIRECTION_COHERENCE: ONE withheld set per cycle, computed against the council's
                # union and removed from the shadow + 3A unions too (every contrast stays paired).
                coherence: direction_coherence.CoherenceFilter | None = None
                if config.get("council", {}).get("enabled", False):
                    if kill_switch_active() or kill_rule_status(conn, config, clock).tripped:
                        log.info("Kill state active — council skipped (no LLM spend).")
                        themes = []  # run_paper_cycle re-checks and halts; no entries
                    else:
                        try:
                            router, news_dep, fund_dep, analyst_dep, catalysts_dep = _build_council_io(
                                config, demo=demo, client=client, cache=chain_cache, clock=clock,
                            )
                            # Candidate set = hand-seed (themes.json, FIRST/protected) ⊕ ranked
                            # active sentinels (T3 discovery). Hand-seed-first ordering means the
                            # council's [:max_candidates] truncation drops the WEAKEST sentinel,
                            # never a hand-seed conviction or the newest arrival.
                            candidates = sentinels.union_candidates(
                                active_themes(load_themes(config.get("themes_path", "themes.json"))),
                                sentinels.active_sentinel_candidates(conn),
                            )
                            if (config.get("council", {}).get("direction_coherence") or {}).get("enabled", False):
                                coherence = direction_coherence.CoherenceFilter.from_fundamentals(
                                    fund_dep, clock.now())
                                candidates = coherence.apply(candidates)
                                log.info(coherence.summary())
                                append_run_note(conn, run_id, " · " + coherence.summary())
                            candidates = _refresh_council_markers(conn, candidates, config=config,
                                                                  client=client, cache=chain_cache,
                                                                  as_of=clock.now(), run_id=run_id)
                            themes = council_to_themes(
                                conn, candidates=candidates, router=router, config=config,
                                clock=clock, news=news_dep, fundamentals=fund_dep,
                                analyst=analyst_dep, catalysts=catalysts_dep, demo=demo,
                                run_id=run_id,
                            )
                            log.info(router.ledger.summary())
                            if fund_dep is not None:  # #340: names whose corpus refetched because EDGAR shows a newer filing
                                refetched = sorted(set(getattr(fund_dep, "filing_refetches", []) or []))
                                log.info("Corpus refetch on filing: %d (%s)", len(refetched), ", ".join(refetched) or "none")
                            _stamp_council_health(conn, run_id, config, router,
                                                  catalysts=catalysts_dep)
                            # Issue #269 — TELEMETRY ONLY: names judged on an older quarter than their latest
                            # filed report (the NEE upstream companyfacts gap). Never changes the pack or a
                            # verdict; fail-soft so a check error can never touch the cycle.
                            if (config.get("council", {}).get("fundamentals_staleness") or {}).get("enabled", False):
                                try:
                                    st_line = fundamentals_staleness.check_cycle(
                                        conn, run_id, config, fund_dep, clock.now(), cache=chain_cache,
                                        coherence=coherence)
                                    log.info(st_line)
                                    append_run_note(conn, run_id, " · " + st_line)
                                except Exception as e:  # noqa: BLE001 — telemetry never breaks the cycle
                                    log.warning("fundamentals-staleness check failed (non-fatal): %s", e)
                            # D6 step 1: keep the analyst counts the council already fetched for tonight's judged names
                            # (no extra requests: the meter cached them this cycle). TELEMETRY ONLY. Fail-soft.
                            if analyst_dep is not None and not demo and chain_cache is not None:
                                try:
                                    import attention

                                    now_dt = clock.now()
                                    judged = [r[0] for r in conn.execute(
                                        "SELECT DISTINCT symbol FROM council_proposals WHERE run_id = ?", (run_id,))]
                                    attention.record_daily(chain_cache, judged,
                                                           lambda s: analyst_dep.count_asof(s, now_dt), now_dt)
                                except Exception as e:  # noqa: BLE001 — telemetry never breaks the cycle
                                    log.warning("attention history failed (non-fatal): %s", e)
                            # D5 step 1: the per-cluster capex cycle (TTM capex from XBRL), one record per day. TELEMETRY
                            # ONLY (nothing gated or rendered). Fail-soft.
                            if fund_dep is not None and not demo and chain_cache is not None:
                                try:
                                    import capex_cycle
                                    import clusters as _clusters

                                    rec = capex_cycle.record_daily(chain_cache, _clusters.load_cluster_map(config),
                                                                   fund_dep.companyfacts, clock.now())
                                    if rec is not None:
                                        log.info("Capex cycle: %s", {k: (v["yoy"], v["accel"], v["phase"])
                                                                     for k, v in rec["clusters"].items()})
                                except Exception as e:  # noqa: BLE001 — telemetry never breaks the cycle
                                    log.warning("capex cycle failed (non-fatal): %s", e)
                            # D3b: the forward falsifier-accuracy ledger. Appends a read once per spec × name when the
                            # named quarter becomes visible; TELEMETRY ONLY (never sells, gates or vetoes). Fail-soft.
                            if fund_dep is not None and not demo:
                                try:
                                    import falsifier_ledger

                                    new_reads = falsifier_ledger.record_due(
                                        symbols_of=falsifier_ledger.basket_symbols_of(config),
                                        points_of=fund_dep.quarterly_revenue_points,
                                        close_of=lambda s: (provider.closes(s, window=5) or [None])[-1],
                                        as_of=clock.now())
                                    log.info("Falsifier ledger: %d new read(s) %s", len(new_reads),
                                             [(r["symbol"], r["value"], r["fired"]) for r in new_reads])
                                except Exception as e:  # noqa: BLE001 — telemetry never breaks the cycle
                                    log.warning("falsifier ledger failed (non-fatal): %s", e)
                        except BudgetExceeded as e:
                            # Soft, exit-0 condition: OnFailure can't catch it → page in-app (PR2 R-C).
                            log.error("Council cost cap hit (%s) — fail-closed: NO entries this cycle.", e)
                            notify.send("Council cost cap hit", f"{e}\nNo entries submitted this cycle.")
                            themes = []
                            state.update_run_council_health(conn, run_id, council_health="cost_cap")
                        except RouterError as e:
                            log.error("Council unavailable (%s) — fail-closed: NO entries this cycle.", e)
                            notify.send("Council fail-closed — 0 entries", str(e))
                            themes = []
                            state.update_run_council_health(conn, run_id, council_health="fail_closed")

                # Post-council re-check (PR2 R7): the council can take minutes; re-confirm the
                # market is still open immediately before submitting so "no entry outside RTH"
                # is literally true, not merely bounded by TimeoutStartSec. demo always proceeds.
                if _confirm_open_after_council(conn, run_id, clock, demo=demo, themes=themes):
                    result = run_paper_cycle(
                        config=config, conn=conn, clock=clock, provider=provider, broker=broker,
                        themes=themes, run_id=run_id, chain_cache=chain_cache,
                        shadow_provider=(None if demo else shadow_gate_provider),
                    )
                    log.info(
                        "Cycle #%d: evaluated=%d opened=%d vetoed=%d skipped=%d errors=%d%s",
                        run_id, result.evaluated, result.opened, result.vetoed, result.skipped,
                        result.errors, " HALTED" if result.halted else "",
                    )
                    # The §5 tripwire-population sweep (post-entries, fail-soft, live only): both
                    # feeds over the option-eligible universe → gate_dualread rows. Measurement
                    # only — it can never block or delay an authorization (entries are done).
                    if not demo:
                        try:
                            import gate_dualread as _dualread

                            uni_baskets, _bench = _scan_universe(config)
                            uni_syms = sorted({s for m in uni_baskets.values() for s in m})
                            elig_c = config.get("eligibility", {}).get("live", {})

                            def _sweep_elig(c):
                                from structure import contract_eligible

                                return contract_eligible(
                                    c, max_spread_pct=float(elig_c.get("max_bid_ask_pct", 0.25)),
                                    min_contract_price=0.10, max_contract_price=100.0,
                                    min_oi=elig_c.get("min_option_open_interest"))

                            counts = _dualread.sweep_universe(
                                conn, run_id=run_id, as_of_iso=clock.now().isoformat(),
                                symbols=uni_syms, provider_record=provider,
                                provider_shadow=shadow_gate_provider,
                                market_closes=lambda s: provider.closes(s, window=300),
                                gate=config.get("convexity_gate", {}), eligibility=_sweep_elig,
                                term_cache=chain_cache)   # D4: the nightly IV term record (telemetry)
                            log.info("Gate dual-read sweep: %s", counts)
                        except Exception as e:  # noqa: BLE001 — measurement never halts the cycle
                            log.warning("gate dual-read sweep failed (non-fatal): %s", e)

                        # The §5 dual-read tripwire EXECUTOR (#72, post-sweep): single-sources the
                        # canonical gate_dualread_report (NO re-derivation), then disposes the
                        # CONVERGED per-class response — Phase 1 logs, Phase 2 pages (debounced),
                        # Phase 3 reverts ONLY when config.data_feed.dualread_revert_enabled is true
                        # (DEFAULT false ⇒ inert here). FAIL-SOFT (a crash never halts the cycle —
                        # entries already ran) but FAIL-LOUD on a degraded read (page, never silent).
                        try:
                            import dualread_executor
                            from dashboard_data import gate_dualread_report

                            report = gate_dualread_report(conn, config)
                            verdict = dualread_executor.run_executor(
                                report, config, notify=notify)
                            # The wire booleans are ROLLING-5 WINDOW state; log tonight's SESSION
                            # facts alongside so a clean session under a still-tripped wire reads
                            # as the all-clear it is (the 2026-07-17 #594 misread: flip=True with
                            # zero session flips — the wire was holding two PRIOR sessions).
                            sess = (report.get("sessions") or [{}])[-1]
                            log.info("Gate dual-read §5 executor: delta_wire=%s flip_wire=%s "
                                     "structural_wire=%s entitlement=%s reverted=%s | session: "
                                     "flips=%s material=%s wing_mismatch=%s",
                                     verdict["delta"]["tripped"],
                                     verdict["material_flip"]["tripped"],
                                     verdict["gap_structural"]["tripped"],
                                     verdict["entitlement"]["active"],
                                     verdict.get("revert_written", False),
                                     sess.get("flips", []), sess.get("material_flips", []),
                                     sess.get("wing_mismatch", []))
                        except Exception as e:  # noqa: BLE001 — never halts; degrade LOUDLY
                            log.error("gate dual-read executor failed (DEGRADED, non-fatal): %s", e)
                            notify.send("Dual-read §5 executor DEGRADED",
                                        f"the runtime tripwire executor errored (entries already "
                                        f"ran; no revert/page evaluated this cycle): {e}", priority=1)
                    kill_rule_halt = any(n.startswith("kill rule tripped") for n in result.notes)
                    if result.halted and not kill_rule_halt:
                        # Any other halt of NEW entries (exit 0: the KILL switch engaged mid-cycle, an unset
                        # account_equity) → page in-app (PR2 R-C); repeats each L1 while halted. A kill-RULE halt is
                        # paged at the top of the L1 entry pass (_page_kill_rule_once, #561), on the same state: not again.
                        notify.send(
                            _halt_page_title(result.notes),
                            "; ".join(result.notes) or "halted", priority=1,
                        )
                    _print_survivorship(conn, run_id)

                    # Brain-off NULL shadow book (T3 PR3b) — book EVERY gate-passer over the SAME
                    # candidate union the council saw, brain-OFF (no council narrowing, no framer
                    # drop). FAIL-SOFT + never-broker. The forward gap to the real book's tail = the
                    # LLM layer's marginal contribution.
                    try:
                        sbr = shadow_book.run_shadow_cycle(
                            config=config, conn=conn, clock=clock, provider=provider, run_id=run_id,
                            candidates=(coherence.exclude(shadow_book.candidate_union(conn, config))
                                        if coherence is not None and coherence.withheld else None),
                        )
                        # ALWAYS log (no if-booked guard): a booked=0 cycle with reasons is a healthy
                        # capped book; a booked=0 cycle with silence was 3 weeks of dead control arm.
                        log.info("Shadow(null) book: booked=%d %s vetoed=%d %s skipped=%d errors=%d%s",
                                 sbr.booked, dict(sbr.by_origin), sbr.vetoed, dict(sbr.veto_reasons),
                                 sbr.skipped, sbr.errors, " HALTED" if sbr.halted else "")
                        if sbr.errors:
                            notify.send("Shadow book eval errors (non-fatal)",
                                        f"{sbr.errors} shadow candidate eval(s) threw this cycle "
                                        f"(see journal WARNINGs) — the null control arm may be degraded.")
                    except Exception as e:  # noqa: BLE001 — fail-soft: never breaks the real cycle
                        log.warning("shadow book pass failed (non-fatal): %s", e)
                        notify.send("Shadow book entry failed (non-fatal)", str(e))

                    # No-gate 3A null book (PREREG_FIXED_BASKET_NULL, PR2a) — book over the SAME union
                    # with the IV GATE OFF, cap-ON, alongside the shadow book. shadow − 3A = the gate's
                    # marginal value (the FSSD null≈signal on the edge). FAIL-SOFT + never-broker.
                    if config.get("fixed_basket", {}).get("enabled", True):
                        try:
                            fbr = fixed_basket.run_fixed_basket_3a_cycle(
                                config=config, conn=conn, clock=clock, provider=provider, run_id=run_id,
                                candidates=(coherence.exclude(fixed_basket.candidate_union(conn, config))
                                            if coherence is not None and coherence.withheld else None),
                            )
                            log.info("No-gate(3A) book: booked=%d %s vetoed=%d %s skipped=%d errors=%d%s",
                                     fbr.booked, dict(fbr.by_origin), fbr.vetoed, dict(fbr.veto_reasons),
                                     fbr.skipped, fbr.errors, " HALTED" if fbr.halted else "")
                            if fbr.errors:
                                notify.send("Fixed-basket 3A eval errors (non-fatal)",
                                            f"{fbr.errors} 3A candidate eval(s) threw this cycle "
                                            f"(see journal WARNINGs) — the null arm may be degraded.")
                        except Exception as e:  # noqa: BLE001 — fail-soft: never breaks the real cycle
                            log.warning("no-gate 3A book pass failed (non-fatal): %s", e)
                            notify.send("Fixed-basket 3A entry failed (non-fatal)", str(e))

                    # Cheapness-watch (PREREG_CHEAPNESS_WATCH) — finding #1's gating instrument, the LIVE
                    # arm: per active sentinel, the gate-cheap read on the real tradeable structure +
                    # FRESH markers (for the §2.1 break/window/never_cheap machine + the §7.1 rate-close).
                    # Read-only, market-open (rides the L1 sweep cadence), fail-soft, never a trade.
                    try:
                        cwn = cheapness_watch.record_cheapness(
                            conn, provider=provider, config=config, as_of=clock.now(), run_id=run_id,
                        )
                        if cwn:
                            log.info("Cheapness-watch: recorded %d sentinel observation(s)", cwn)
                        # §2.1.7: the fail-CLOSED clock-start basis is record-segmenting (rate values from
                        # the prior fail-open basis are NOT comparable). Stamp it onto the run alongside the
                        # model_mix discipline (same self-describing-version idiom as prompts/corpus).
                        state.stamp_run_clock_basis(conn, run_id, cheapness_watch.CLOCK_BASIS)
                    except Exception as e:  # noqa: BLE001 — fail-soft: never breaks the real cycle
                        log.warning("cheapness-watch pass failed (non-fatal): %s", e)
                        notify.send("Cheapness-watch failed (non-fatal)", str(e))

            # #458: delisting / pending-deal guard over the universe, sentinels and every open book. TELEMETRY +
            # PAGING ONLY (never closes, vetoes or edits the universe). L1 only, after entries are decided. Fail-soft.
            if not demo:
                try:
                    import listing_guard

                    listing_guard.run_nightly(conn, config, run_id=run_id, cache=chain_cache, client=client,
                                              as_of=clock.now())
                except Exception as e:  # noqa: BLE001 — telemetry never breaks the cycle
                    log.warning("listing guard failed (non-fatal): %s", e)
                    try:   # the nightly grade must see that it failed, not silence
                        append_run_note(conn, run_id, f"listing_guard: FAILED {type(e).__name__}")
                    except Exception:  # noqa: BLE001 — the note is best-effort
                        pass

        _print_book_summary(conn, config)
        return 0
    finally:
        conn.close()
        if demo_db is not None:
            Path(demo_db.name).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dramatic Options orchestrator (thematic cheap-convexity)")
    parser.add_argument("--live", action="store_true", help="Request live (still gated by PAPER/LIVE_TRADING_ENABLED).")
    parser.add_argument("--once", action="store_true", help="Run a single cycle (default; accepted for clarity).")
    parser.add_argument("--demo", action="store_true", help="Offline run on deterministic synthetic data (no creds/network).")
    parser.add_argument("--monitor", action="store_true", help="Mark + apply exits to open positions only; no new entries.")
    parser.add_argument("--discover", action="store_true", help="L0 weekly sentinel discovery scan (no trading); surfaces candidates the council later judges.")
    parser.add_argument("--post-l1", action="store_true",
                        help="Every post-L1 measurement pass (§10.12 repeat probe, §10.13 held reads), each "
                             "independent; exit 1 if any raised. Never trades.")
    parser.add_argument("--repeat-probe", action="store_true",
                        help="The #456 council repeat-read probe alone (by hand; the unit runs --post-l1). Never trades.")
    args = parser.parse_args(argv)
    if args.post_l1:
        import post_l1

        return post_l1.main()
    if args.repeat_probe:
        from council.repeat_probe import main as repeat_probe_main

        return repeat_probe_main()
    if args.discover:
        return run_discover(demo=args.demo)
    return run_once(cli_live=args.live, demo=args.demo, monitor_only=args.monitor)


if __name__ == "__main__":
    sys.exit(main())
