# PREREG — the OPRA gate-of-record flip (accelerated, dual-read concurrent)

**Status: FROZEN by the merge of this PR (2026-06-10).** Cites the COMMITTED record only
(cite-before-record): `PREREG_COUNCIL_GATE_SEPARATION` §10.1–§10.8 (the §5-compliant 5/16
selectivity flag → the §10.7 re-tightened freeze → the §10.8 one-pass result **0/16 = SCARCITY**,
which unblocked this document per the frozen band action). Converged over the 2026-06-09 3-round
red-team (two relayed external-critique rounds + the cap check), then BLOCKED by the two honest
brakes, now unblocked with the brakes' findings folded in.

## 1. The decision and its honest yield

**Flip `config.data_feed.option_gate` INDICATIVE→OPRA now** (the companion build PR), with the
INDICATIVE dual-read running **concurrent** rather than gating. Honest near-term yield:
**ZERO, and validated** — the §10.5 cap-check showed every cap-fitting gate-cheap name on the old
16 was a thesis-reject (GEV $8,125/contract cap-blocked), and §10.8 showed the validated mandate
yields 0/16 on that population (grounding-limited, not mandate-broken). This flip is
**correctness + record hygiene**, not yield.

## 2. Justification — the principle (the snapshot is supporting evidence, never the load-bearer)

The IV/cheap-convexity gate is the frozen, pre-registered cheapness edge
(`PREREG_THEMATIC_CONVEXITY §4`). Alpaca's INDICATIVE feed is **OPRA-derived/modeled**; the gate
authorizing "cheap" off a modeled wing quote no market maker posts is the arbiter reading a model
of the market instead of the market. **The frozen arbiter must read the REAL chain** — a
correctness claim that survives the legitimacy test at zero extra trades (and zero is the honest
expectation). The earlier "OPRA can only tighten / zero veto→cheap" framing is **WITHDRAWN**: the
2026-06-09 dual-read showed GEV reading *cheaper* on OPRA (1.135 < 1.155) — deltas are
bidirectional, and trusting the real chain's reads in BOTH directions is the point. What IS
structurally guaranteed: fail-closed on missing input → veto (`convexity_gate.is_cheap_convexity`)
— the downside is bounded; the tripwires (§5) guard the bidirectionality.

**Two state facts sharpen the timing (2026-06-10):** (a) **record hygiene** — the shadow/3A/3B
null books began booking the NEW 33-name universe this week and accrue INDICATIVE-fed gate
records every cycle (the 06-10 sweep read 28/33 gate-cheap on the modeled feed); flipping while
those books are days old is the segment-while-young doctrine that drove the SIP flip. (b) **the
first-entry argument** — the new universe holds 8 cap-fittable active sentinels; whenever the
live council first includes one, the gate authorizes the book's FIRST real entry, and that
authorization should read the real chain.

## 3. Evidence (supporting), with feed provenance reconciled

- 2026-06-08 close probe: feeds agree closely; OPRA marginally better IV population.
- 2026-06-09 ~13:00 ET dual-read (`scripts/probe_opra_dualread.py`, committed): 12/16 IND vs
  10/16 OPRA gate-cheap, **0 coverage gaps**, |Δ iv/rv| median 0.014 / max 0.024; the 2 flips
  (LHX, RTX) both cheap→veto and both thesis-consensus names.
- **§6 (CGS) discharge by name** — IND/OPRA: NEE 1.105/1.088 · RTX 1.199/1.201 · LHX 1.194/1.209 ·
  GEV 1.155/1.135. Provenance reconciliation: CGS §6's original boundary reads (NEE 1.17, RTX
  1.14) were computed on **IEX-RV pre-data-feed-PR1**; the SIP-RV switch moved NEE ~0.08
  (3–4× the max IND→OPRA delta) — the feed change moved the boundary SET itself, hence the §6
  re-target NEE→GEV, now MOOT against §10.8 (no survivor). The §6 *spirit* — the gate's cheapness
  reads must be trustworthy on the real chain before the council defers to them — is discharged
  by this flip itself plus §5's measure-while-live tripwires.

## 4. The relaxation, named

This document **supersedes the documented "across-session dual-read first" evidence standard** in
three places: `PREREG_THEMATIC_CONVEXITY §4` (a dated supersession NOTE, original sentence left
visible), `IMPLEMENTATION_PLAN §5b` (in-place, living doc), and the `config.json data_feed`
`_comment` (in-place, with the flip). It is a RELAXATION of a standard, not merely an accelerated
schedule; the beneficiary is the re-architecture timeline — the CGS §7 HARK gradient, named. The
defense rests on §2's principle, not the calendar, and the dual-read does not disappear — it runs
concurrent with pinned tripwires and a fail-closed revert.

## 5. Tripwires — fully pinned (thresholds DISCLOSED as set after the 2026-06-09 calibrating snapshot)

Per L1 session, over the option-eligible universe (the swept population) + the evaluated names
(inline): **OPRA coverage gaps** (INDICATIVE structures a name OPRA cannot), **|Δ iv/rv|**
(ratio units) median and max vs the INDICATIVE shadow, and **any cheap-flip in either direction**.

- **Thresholds:** |Δ iv/rv| median > 0.05 OR max > 0.10, sustained in ≥3 of a rolling 5 sessions;
  an OPRA coverage gap or a cheap-flip recurring on ≥2 distinct sessions in the rolling 5.
- **Amendment 2026-06-12 (operator-authorized — merging this edit is the authorization act): a
  cheap-flip COUNTS toward the tripwire only when the flipped name's same-session |Δ iv/rv| ≥ 0.02**
  (the flip-materiality floor). Sub-floor flips are still REPORTED per session (`flips` vs
  `material_flips` in `gate_dualread_report` — the close-out review sees every flip; they just
  don't trip the wire); a flip whose delta is UNCOMPUTABLE (either arm's iv_rv missing) counts
  fail-closed. *Rationale (instrument correctness, never throughput):* the counter as originally
  pinned thresholded a continuous agreement — a name PARKED at the 1.20 line flips arms on noise
  indefinitely (NOC across soak sessions #130/#147: all four reads within 1.1915–1.2021,
  |Δ| ≤ 0.0091, flip direction REVERSED between sessions — a biased feed flips one way; IRDM left
  the boundary and stopped flipping), so the wire measured "the universe contains a boundary-parked
  name," not feed divergence — and once tripped it SATURATES (under coin-flip recurrence, 2-of-5
  stays tripped indefinitely), carrying zero further information for the close-out review it
  feeds. The 0.02 floor restores the wire to its purpose: it fires only when the feeds MATERIALLY
  disagree on the flipped name (0.02 = the GEV-scale genuine read gap from the 2026-06-09 probe;
  well under the 0.05/0.10 distribution thresholds, which are UNCHANGED — as are the coverage-gap
  wire, `veto-feed-entitlement`, and the inline `veto-dualread-disagree`, so entry-time protection
  on ANY arm-disagreeing evaluated name is untouched and capital never rides this noise).
  **DISCLOSURE:** this floor was set AFTER the flip wire fired (two sessions of data) and
  RECLASSIFIES soak sessions #130/#147 to clean (observed flips NOC×2 / IRDM×1, all |Δ| ≤ 0.0132 —
  all sub-floor), un-blocking the PR-B sequencing (CGS §6) — the named beneficiary. The defense
  rests on the instrument-correctness rationale above. Future changes to this floor are again
  dated operator edits.
- **Fail-closed responses (pre-committed):**
  1. An arm-disagreeing EVALUATED name (the two feeds disagree on `cheap` at decision time) →
     **`veto-dualread-disagree`** — no entry on that name pending investigation. This rule
     **auto-lapses** at the dated close-out `config.data_feed.dualread_disagree_veto_until`
     (set ~+30 days at the flip); renewal is a deliberate dated edit — the INDICATIVE shadow
     never holds indefinite veto power over the gate-of-record. The rule can only VETO
     (tighten); the shadow arm never authorizes.
  2. A recurring threshold breach per above → **revert `option_gate`→indicative** — itself a
     record-segmenting provenance event (`runs.data_feed`) — plus a page. **[Superseded 2026-06-22
     by the per-class split amendment below — the |Δ iv/rv| wire is the SOLE revert trigger;
     gap / flip / entitlement route to feasibility / investigate / feed-wide-hold.]**
- **Duration:** ≥10 L1 sessions of dual-read before the dated close-out review; weekly review
  cadence; **one named reporting surface** = `gate_dualread_report` (tested, value-pinned) + its
  dashboard panel; the close-out decision (drop the shadow arm / renew the veto rule / revert) is
  a dated, documented operator decision.
- **Amendment — the dual-read close-out (drafted BLIND 2026-06-17/18 as
  `records/2026-07-10_closeout_s5_amendment_DRAFT.md`; FROZEN 2026-06-22, brought forward from the
  planned 2026-07-10 close-out — operator-authorized via this merge):** response (2)'s single
  "recurring threshold breach → revert" is SUPERSEDED by a response SPLIT by breach mechanism. One
  response was bound to three structurally different breaches — coherent for a feed-*trust* breach
  (OPRA noisy → fall back to the validated prior feed), **incoherent for a coverage gap** (OPRA has
  no tradeable wing; reverting would restore the phantom coverage the gate correctly refuses).

  | Wire | Trip | Response |
  |---|---|---|
  | **\|Δ iv/rv\|** | med>0.05 ∨ max>0.10, ≥3/5 | `revert option_gate→indicative` + page. **The SOLE revert trigger.** |
  | **cheap-flip (material, \|Δ\|≥0.02)** | ≥2/5 | investigate + page; **no revert** (magnitude is the Δ wire's job). Rising-edge, debounced. |
  | **coverage-gap** | per class ↓ | OPRA can't structure — the `note` reason decides the class ↓ |

  **Coverage-gap partition** (reason in the dual-read `note`): **structural-absence**
  (`select_structure` reasons; ≥2/5) → feasibility page, **no revert**, the name stays in the basket
  (the gate fail-closes it; the sweep's `structured=0 + note` row IS the feasibility record — no
  separate §2.3 re-run); **entitlement** (a `feeds.classify_feed_error` entitlement class;
  per-session, feed-wide) → the §7 feed-wide hold + one page/session, **no revert** (never the silent
  downgrade §7 forbids); **transient** (≤1/5 log; escalates to a per-name page at ≥2/5). Heterogeneous
  reasons do NOT aggregate (1 structural + 1 transient + 1 entitlement trips none of absence/transient).
  **One name's flaky chain NEVER raises the feed-wide entitlement state** (only a
  `classify_feed_error`-entitlement arm raises it).

  **Debounce:** the structural-absence and material-flip pages are rising-edge, suppressed until
  **≥4 consecutive** clear sessions (the concrete count — derived from the rolling-5 so a single lift
  can't immediately re-trip a flickering name) or a disposition; the entitlement state is **never**
  debounced (one page/session while down — an outage is ongoing-actionable).

  **Carve-out ledger** (what the *revert trigger* reserves; the other wires still fire, they just don't
  revert): 2026-06-12 flip-materiality floor (\|Δ\|≥0.02, sub-floor not counted) · 2026-07-10
  coverage-gap split (structural→feasibility, entitlement→feed-wide hold, transient→log/escalate; none
  revert) · 2026-07-10 cheap-flip demotion (revert is the \|Δ iv/rv\| wire's exclusive job).
  **Reserved revert-trigger space: the \|Δ iv/rv\| wire ALONE.**

  **Anti-HARK:** the amendment text was committed BLIND weeks before the close-out, so the close-out's
  Δ / material-flip population cannot reshape the response table after the fact; UROY's then-tripped
  `gap_tripped` reclassifies to coverage-feasibility and exits the revert-trigger population. The
  runtime mechanism that EXECUTES this table is **#72** (`dualread_executor.py`, Phases 1–2 active; the
  Δ-wire revert latch behind `config.data_feed.dualread_revert_enabled`, default false until the OPRA
  deploy-gates clear).

## 6. Storage + the coverage guard

The dual-read lands in its own table (**migration 0014 `gate_dualread`**: run_id, evaluated_at,
symbol, feed, structured, iv_rv, otm_skew, cheap, wing, note) — the gate-of-record rows (OPRA)
come from the actual verdicts; the INDICATIVE shadow rows are additive fetches, **fail-soft**
(a shadow failure writes a structured=0 row with the error note — never blocks the cycle, never
silently vanishes). **The coverage guard reports BOTH arms' success rates** — a silently-empty
shadow arm must not masquerade as agreement (the free feed is now the shadow; the lesson cuts
both ways). `runs.data_feed` keeps per-run gate provenance unambiguous; the shadow never appears
there.

## 7. Entitlement-lapse = a HARD merge-blocker in the build PR

An OPRA fetch failure classified `entitlement` by `feeds.classify_feed_error` →
**`veto-feed-entitlement`** on that candidate + ONE in-app page per run (the soft-trip
precedent) — **never a silent INDICATIVE downgrade** (single-name downgrade is impossible by
construction: a failed premium fetch DROPS the candidate; the gate is fail-closed). A `transient`
classification → the existing veto-data path + a log line. The L2 monitor stays pinned to the
free feed (risk marking degrades-and-continues; never blinded).

## 8. HARK leash + interim acceptance + out of scope

- **Never** raise `account_equity`, the per-name 1%, the cluster 2%, the position limit, or
  contract-affordability mechanics to manufacture the first trade — the cap is the demonstrated
  blocker (GEV $8,125; RKLB $2,866 at L1 #111) and the cap-vs-contract-granularity question
  remains a named, separately-pre-registered known-open (`PREREG_UNIVERSE_CURATION §9`).
- **Interim-window acceptance (updated 2026-06-10):** the OLD cheapness-aware council runs live
  every L1 until PR-B ships the CGS §10.7 config (post-soak, CGS §6 sequencing: ≥2 clean OPRA
  L1s first). Any pre-PR-B entry is an old-config record — accepted and bounded (paper, frozen
  caps, per-run `runs.data_feed` + `model_mix` segmentation).
- **Out of scope:** thin-name OPRA coverage characterization (the §5 tripwires surface it
  empirically); IV-baseline graduation (stays shadow-only, PREREG §4b); PROD entitlement
  verification (T4 checklist); `equity_bars` (done, SIP); the L1-timing question (separately
  deferred).

## 9. Amendment 2026-12-17 — the real book's exits read OPRA; marks stay free (#583, option A)

*Operator word 2026-12-17 ("let's do A on #583"); written 2026-12-18, revised after the #584 review. Operator word
2026-12-19 on two points of it: the profit-take rule (option (a), below) and dropping the intra-session age bound (the
usable-quote test, below). §7's last sentence
("The L2 monitor stays pinned to the free feed") and `PREREG_THEMATIC_CONVEXITY.md`'s 2026-06-08 note
("`option_monitor` stays free") are left visible; this amendment narrows them.*

**What changes.** A new role, `config.data_feed.option_exit = "opra"`, validated like the others (an unknown value
fails closed at load). The real book's exit decisions and sell prices read it:
- every exit's bid-floor test (`bid_clears_floor`, #563) and its SELL_TO_CLOSE limit (the bid), the deferred
  time-stop's sellable count (`monitor._sellable`, #558), and a vertical's long-leg bid test and close credit (long
  bid − short ask). This is the D1 fix: a time-stop on a contract OPRA bids at or above `min_close_bid` sells there.
- **A profit-take needs BOTH bids** (option (a), operator word 2026-12-19) to clear `min_close_bid` (0.05, unchanged): the bid of the quote that triggered it,
  on the mark feed (indicative), and the OPRA bid; it sells at the OPRA bid. #537's junk-quote test
  (`PREREG_FIXED_BASKET_NULL.md`, conformance note 2026-11-19, unchanged) is therefore **kept on the mark feed**, and
  OPRA is an **additional** condition. Without it, a junk indicative quote (0.00/10.00 marking 5.00 on a $0.30 entry)
  would trigger a 10× profit-take that the real OPRA bid (0.25) then sells, or that DRY_RUN books at 5.00. The trigger's
  input (the mark) does not change. Option (b), confirming the trigger on OPRA's mid, was considered and not taken;
  changing the trigger's input needs the operator's word. Consequence, stated: the D1 quote pair
  (indicative 0.01, OPRA 0.06) does not profit-take; it time-stops and sells at 0.06 once the time-stop is due.

**What does not change.** `option_monitor` stays INDICATIVE: the mark, its no-arbitrage bound (#533), unrealized P&L,
the drawdown tier and the kill rule's drawdown leg, and the profit-take / time-stop TRIGGERS (`mark ≥ multiple × entry`,
DTE) all read it exactly as before. The DRY_RUN in-DB close still books at the mark. The null books (shadow, 3A, 3B)
are unchanged: they mark, test and book on the indicative feed as before; they never reach the broker, so they do not
share the real book's sell path, and keeping them on one feed keeps their record comparable across the boundary.
`option_gate`, the dual-read and its tripwires are unchanged. The `OPRA_REVERTED` latch moves `option_gate` only: a
latched run stamps `option_gate: indicative` beside `option_exit: opra`. Every frozen number (`min_close_bid` 0.05,
the multiple, `time_stop_dte`) is unchanged; `frame_version` does not move (`data_feed` and `monitor` are outside what
it hashes).

**Why.** The first exit ever attempted (the #466 paper drill, D1, 2026-12-17 10:04 ET) refused to sell a sellable
contract: SOFI261224C00013500 bid 0.06 / ask 0.07 on OPRA (the buy filled at 0.07) while indicative quoted 0.01 / 0.02
at the same second, under the 0.05 floor; still 0.01 seventeen minutes later. The monitor did as written; the input
was a modelled quote, not the market. At the 12-17 close the six real positions' bids differed by 3–6% either sign.
The exit decides a real sale, so it reads the tradable market; the marks are a monitoring series, so they stay where
the record has them.

**A usable OPRA quote.** OPRA is used for an exit only when its latest quote is two-sided and from today's session:
bid and ask are finite, `bid ≥ 0`, `ask > 0`, `ask ≥ bid` (a real 0.00 bid with an ask is the market: unsellable, never
a fallback), and its timestamp is on today's ET date (nor more than 5 s ahead of the clock). **There is no
intra-session age bound** (`monitor.exit_quote_max_age_s: null`, the one place to change it; a positive number would
also reject a quote older than that many seconds). Dropping the bound is the operator's decision (operator word
2026-12-19, on the 2026-12-18 measurement below); it is reversible by a dated edit to that one setting. The bound is a plumbing setting on a data read, not a strategy
number: it only decides which feed is read. It is stamped (`runs.data_feed.option_exit_max_age_s`, JSON `null`), so
**changing it is a dated, record-segmenting edit**. The exit record carries the quote's `age_s` whenever the exit
feed was read and the quote reached the timestamp test (a read error, no quote, a one-sided or crossed quote, or a
missing timestamp has none), so the record can size it. A vertical's two legs are tested together and read ONE feed: if either leg is unusable on OPRA,
both are priced from indicative, never a mix.

**Why same-session only (the measurement, Fri 2026-12-18).** The draft bound was 120 s. The operator's quote-age
measurement (`~/drill-2026-12/quote_age.csv`: 39 reads every 10 min, 09:33–15:54 ET, the six held contracts plus the
drill's SOFI; 0 read errors) gave OPRA quote ages, in seconds:

| contract | median | p90 | max | share > 120 s |
|---|---|---|---|---|
| SOFI Dec-24 (drill) | 0 | 4 | 7 | 0% |
| SMCI | 2 | 12 | 39 | 0% |
| RDW | 3 | 13 | 41 | 0% |
| UUUU | 5 | 65 | 92 | 0% |
| FLNC | 6 | 24 | 140 | 3% |
| TITN270617C00030000 | 104 | 653 | 845 | 49% |
| PL270115C00040000 | 2784 | 6186 | 8587 | 100% |

Overall 22% of OPRA reads were older than 120 s (15% > 300 s, 9% > 1800 s). The indicative quote carried the same
timestamp as OPRA's (242 of 273 OPRA/indicative timestamp pairs were identical and the other 31 differed by 1 s (sequential reads)), so a quote's age says "the NBBO has not changed", not "the feed is
unhealthy". A 120 s bound would have sent TITN to the indicative fallback half the time and PL always: it defeats
option A on exactly the thin contracts it is for.

**Fail-soft, never silent (the §7 principle, kept).** An unusable OPRA quote (an entitlement lapse, a timeout or any
read error, an empty chain, no quote, 0/0, no ask, crossed, an earlier session's) falls back, for that position and that monitor
pass, to the indicative quote (bid and mid together). It is never orphaned, paged or sold off the unusable quote. Each
fallback is a WARNING naming the contract(s), both feeds and the reason, and is counted: `exit_feed_fallback` on the
Monitor log line and, when non-zero, in the run's note (a nightly-grade finding). The WARNING, the exit record
(`unusable_kind`), the Monitor line and the run note name the reason's kind, e.g. `exit_feed_fallback=1
(earlier_session:1)`. The kinds are `read_failed` (the feed lapse: an entitlement error, a timeout, any read error),
`no_quote`, `one_sided`, `crossed`, `no_timestamp`, `earlier_session`, `future_timestamp`, `too_old` (only with a
positive bound) and `vertical_mark_credit`; a position counts once per kind among its legs. `earlier_session` at the
09:30 ET tick on a thin contract means "no opening quote yet", not a lapse. A vertical close priced off the mark
because its legs give no positive credit is counted and warned the same way. **On a mark-only (closed-market) pass**
the last OPRA quote can be from an earlier session (pre-open); a fallback there sells nothing, so it is logged at INFO and counted
apart (`exit_feed_fallback_mark_only`, on the Monitor line only, not in the run note and not a grade finding), keeping
the WARNING and the run note the signal of a real lapse in session. A read error's text is cut to 300 characters
before it is stored or logged. An OPRA lapse therefore never blinds risk
monitoring and never stops an exit; unlike the gate, an exit is never vetoed for a feed. The OPRA provider keeps the
monitor's chain-pull breaker (`mark_failure_budget`), so an outage costs at most that many timeouts a pass.

**The record of every exit evaluation.** Each triggered real exit (sold, orphaned, deferred, or a profit-take refused)
writes `rationale.exit_quote` (the trigger, the exit feed used, and per leg both feeds' bid, ask and timestamp, the
exit quote's age, and why it was unusable; the latest evaluation, so a closed row keeps the one that priced its sale;
an evaluation that never read the exit feed records it as "not read" and pulls nothing) and an `EXIT QUOTES` log line. The sell, orphan
and vertical-close log lines name the feed. Wide OPRA quotes (e.g. 0.05/3.00 against a 1.00 mark) are not given a
threshold here: the record from 01-04 sizes them first (deferral, #585).

**Residuals (accepted).** (1) A standing same-session quote hours old is accepted: that is the market (PL's 0.00 bid
standing 2.4 h is correctly unsellable, not a stale read). (2) A frozen-feed outage, where OPRA stops updating but keeps
serving its last quote, is not detectable by age while both feeds share timestamps; deferred to #585 with the table
above. (3) A pre-open OPRA quote (e.g. 09:29:30) read at the 09:30:03 tick passes the same-session rule; the exposure
equals main's on the indicative feed (#585).

**When OPRA is read.** Only for a position whose exit triggered this tick and whose decision reads the exit feed (a
profit-take refused on the mark feed's bid, and a DRY_RUN time-stop, read none): a profit-take or a time-stop, which includes
every open-market tick of an orphaned row (its time-stop re-triggers until expiry). A `closing` row is reconciled
against its order, which reads no quote. An ordinary tick pulls no OPRA chain.

**Stamp and boundary.** Record-segmenting (a data-provenance change to the real book's exits): `runs.data_feed` gains
`"option_exit": "opra"` and `"option_exit_max_age_s": null` on every run from the deploy. Merged and deployed DEV on the 2027-01-02/03 weekend on the
operator's "merge" (boundary B), so it is **effective from the first L2 tick after that deploy (Mon 2027-01-04 09:00 ET)**:
the morning's L2 exits read OPRA before the 01-04 council L1. Nothing in the code is date-gated; merging is the switch.
`records/segment_register.md` stages the row. No `model_mix` key and no `frame_version` move. To revert, set
`option_exit` back to `"indicative"` by a dated edit (its own stamp move).
