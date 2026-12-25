# STANDING STATE — the relay sync header

**as_of: 2026-12-20T15:30Z · supersedes: 2026-12-13T15:30Z · **Sunday W51** (`records/2026-12-20_sunday_w51.md`): **the §10.12 probe CLOSED 10/10 (12-07 → 12-18): 545 repeats over 109 name-sessions, 0 at/above MODERATE, 4 include=true (NTSK #2466), $9.74/$15 — Read 1 NOT EVALUABLE (0 floor-contact names; pre-stated, no trigger), Read 2 100% include majority match (≥ 80%: the lone-include=false fallback does not apply); the look DECIDED 2026-12-21 (operator word "Sure, A makes sense", #589): Q1 A, include=false backfills (RDW/SMCI/UUUU) are 'entered include=false' beside the persistence count, not 'reversed'; Q2 A, a carry does not wait for the next L1** · the stamp freeze ended 12-18; the second floor-drought watch runs from Mon 12-21 (10 sessions ~01-05) · no entry all week (backfill off on 'peak 6 > 5'; #580, draft #576) · drawdown leg ~11.9% at the 12-18 21:30 L2 (halt 20%) · operator words cited from PRs: PROD promoted 12-14 (#579, inert, `4adb9a0`); #583 option A (12-17) + option (a)/no age bound (12-19) in draft #584 for the 01-02/03 weekend · IRDM delisted 12-17 (Form 25-NSE; Iridium acquired by Rocket Lab) and **removed 2026-12-21** (operator word, PR #587 merged 12-22; `records/2026-12-19_irdm_removal.md`; universe 48 from the Tue 12-22 L1; #586 null legs) · L0 #2486: 8 dormant as forecast incl. held RDW's lineage; NNE/CCJ/FIG re-surfaced, CF NEW bearish lineage; active 31 · expressible **25 of 49** on the Sunday probe (18 under the cap; Aug-27 newly listed on BWXT/FLNC/FLY/RDW/SMR/TGB/UEC) · miss sweep #14 universe 25/25, market 31/28 · no pin expired · bench 0 fit (TEM $1,235) · thesis-as-direction 44 → **62** · DEV `42be273` = main · PROD 1 records PR behind, inert. Rulings: on top of the 12-08 set, #583 A (merge-gated), the §10.12 look A/A (12-21) and **the strategy review, all six adopted (12-22, #590): halt re-anchor needs a 10× close; stand-down rule; one combined review Mon 2027-03-01 or at the trip; capped puts D (A vs B to v3's put cell, to be frozen by a separate word); the first resolved batch is Mon 12-28**.**

Maintained by CC; updated on every ruling, clock change, staged-PR change, or pending-act change.
**Relay rule (both directions): a strategy question or advice arriving WITHOUT this header, or carrying an
`as_of` older than the latest ruling, is treated as UNSYNCED — verify against the record before acting.**
The header's absence is itself a signal.

## Rulings in force
- **Operator word 2026-12-22 ("Sure, let's follow your recommendations", on #590, answering "record all six as your decisions on #590"; relayed
  to CC): the strategy review, all six recommendations adopted** (`records/2026-12-22_strategy_review_decision.md`;
  PREREG_THEMATIC_CONVEXITY §6 "Strategy-review decisions" note and §6a "Payoff-cap reading note"). It brings forward
  the 2027-03-02 posture review. **Text only:** no code, config, prompt, gate, frozen number or stamp change.
  - **1, the halt:** let it trip. A `drawdown_reanchored_on` re-anchor needs a close at the ≥ 10× profit-take in some
    book (real, shadow, 3A or 3B), not a date or a decay-driven trip. The review falls at the next first-Monday
    boundary after a trip, and it reads the dry leg (binding 2027-04-01) too. At the 12-21 marks the drawdown leg is
    14.3% ($566 to the halt), and decay of about $456–$560 a month puts a decay-only trip near 2027-01-27 (range
    mid-January to late February).
  - **2, the backfill:** #576 lands on 01-04 as chosen (ceiling 8, 1 a week), and no faster. Revisit after the 02-26
    batch.
  - **3, the council:** its role is unchanged (must be convinced). Revisit after the January–February batches.
  - **4, the stand-down rule:** at the review after a trip, if (i) the real book has tripped, (ii) the shadow book has
    ≥ 30 resolved positions, (iii) no position in any book has closed at ≥ 10×, and (iv) the shadow book's resolved
    positions return under 1.0× pooled, the review stands down new real entries. The null books keep running, and the
    stand-down is reversible by the operator's dated word.
  - **5, the posture review:** one combined review at **Mon 2027-03-01**, or at the halt trip if earlier (docket). The
    D = 03-02 trigger ("zero entries ever") would not fire by itself.
  - **6, capped puts: option D.** A long put is worth at most its strike, so strike ÷ premium < 10 can never reach
    the 10× profit-take. That applies to all three real puts (FLNC 5.0×, RDW 6.3×, UUUU 5.3×; 58% of cost) and to 11
    of 18 shadow puts. Reads label bounded positions as their own class. The choice between an eligibility rule and a
    lower take goes to calibration v3's put cell (#460 / draft #476), **to be frozen by the operator's separate word**
    (intended before 12-28; a separate draft PR); it is not frozen here.
- **Operator word 2026-12-25 ("Sure", to the recommendation put to them; recorded on #586): settlement option A for
  positions on names delisted through an acquisition** (`records/2026-12-25_corporate_action_settlement.md`;
  PREREG_FIXED_BASKET_NULL conformance note, PREREG_THEMATIC_CONVEXITY §6a note and PREREG_REAL_MONEY_BROKER §3c note,
  all 2026-12-25). **Not in force until its PR merges; it lands at the Mon 2027-01-04 boundary with #576 and #584.**
  - **The rule:** settle on the delisting date at intrinsic against the deal consideration from a dated register
    (`corporate_actions.json`): the cash price, plus for mixed consideration the acquirer's shares at its close on the
    delisting date. Exit reason `corporate_action_settlement`; every read shows results with and without them.
    Known approximation: a mixed deal's adjusted option keeps trading to expiry; its remaining time value is ignored.
    Options B (void) and C (leave open to expiry) not taken.
  - **Null books:** settle in-DB at the first monitor pass after the deploy (the Mon 01-04 09:00 ET L2), `closed_at` =
    the delisting date's close, booked late and marked so. IRDM's three rows (shadow #26, 3A #56, 3B #27) settle at
    $27.00 + 0.4000 × RKLB 12-17 close (56.75 in the cache) = $49.70 against C75/C55: **0×** each. ATKR's three rows
    (shadow #18, 3A #47, 3B #17) settle at $95.00 cash (8-K 0001666138-26-000041, Closing Date 2026-10-19, halted
    before that day's open) against C100: **0×** each, `closed_at` 2026-10-19. The settlement date is the merger's
    closing date as stated in the completion 8-K.
  - **Real book:** the same rule, conservatively: flagged and paged once per ET day, never booked by the system (booking
    on a venue read is #596: an adjusted contract trades under a new root). Until hand-booked it keeps its slot, its
    cluster budget and its last mark in the drawdown figure, also past expiry (main would book `expiry`). No real
    position is on a delisted name.
  - **Operator word 2026-12-25 ("Yes", recorded on #586): the settlements COUNT as resolved** wherever the 12-22
    stand-down rule reads the comparison books (the "shadow ≥ 30 resolved" count and the pooled resolved multiple):
    they are real outcomes of the strategy's bets. Both figures keep being reported. Shadow reads 33 resolved after
    02-26, not 31; the crossing date is unchanged. T4: nothing changes, both figures reported. Each null book gains
    two resolved rows, all 0×.
  - **Stamp:** `model_mix.null_exits` → `closed_tick_mark_only_v1+sellable_bid_pt_v1+corporate_action_settlement_v1`
    from the Mon 01-04 L1. No `frame_version` or `data_feed` move. The kill rule (real book only) and every frozen number
    are unchanged.
  - **Visibility (not segmenting):** any open row in any book unmarked for >= 3 NYSE trading days is a WARNING naming
    the row and the listing guard's reason, a `Stale marks:` line every cycle and a `stale_marks:` run note; a held
    name the venue reports inactive with no register entry is a listing-guard WARNING (`register_needed=`; a Form 25
    alone, as for HL and MRK, does not ask). An unreadable register settles nothing and holds the null books' expiry
    closes that cycle.
- **Operator word 2026-12-21 ("Sure, A makes sense", on #589; relayed to CC): the §10.12 probe look, A on both
  questions** (`records/2026-12-22_probe_look_10_12_decision.md`; PREREG_COUNCIL_GATE_SEPARATION §10.12 "Look recorded" note). Per §10.12, pre-stated: Read 1
  not evaluable (0 floor-contact names; no k-read look owed); Read 2 100% (≥ 80%; the lone-`include=false` fallback
  does not apply); the persistence trigger has not fired (2 of 5).
  - **Q1 A:** an `include=false` read counts as a read. RDW #13, SMCI #16 and UUUU #20 entered on `include=false`
    reads (the frozen backfill pool allows it), so the persistence watch reports them beside the count as **"entered
    include=false"**, not "reversed". TITN #7 (entered `include=true`) stays "reversed". The nightly grade prompt
    carries the clause; it is in no stamp.
  - **Q2 A:** a carry does not wait for the next L1's read. The question re-opens only via the persistence watch's
    pinned trigger. Carry-over is unchanged.
  - No rule, floor, prompt, gate, config or stamp change. **F2 (switch `council.repeat_probe.enabled` off with the
    January page edit; the L1 still captures packs, 9 at #2501) is PROPOSED, not decided.**
- **Operator words 2026-12-17 ("let's do A on #583") and 2026-12-19 (recorded in draft PR #584's body; this file did
  not hear them directly): the real book's exit decisions and SELL_TO_CLOSE prices read OPRA; marks stay indicative.**
  A profit-take needs BOTH the indicative trigger bid and the OPRA bid ≥ `min_close_bid` (option (a)); no
  intra-session quote-age bound (`monitor.exit_quote_max_age_s: null`, a dated edit reverses it). **Not in force
  until #584 merges on the 2027-01-02/03 weekend** (effective at the Mon 01-04 09:00 ET L2). Follow-up #585: size the
  wide-OPRA-quote case from the record before any rule.
- **Operator go 2026-12-14 ("Promote"; #579): PROD promoted to `6fe362e` (`production` `4adb9a0`), still INERT**
  (`FORWARD_ENABLED=false`, `DRY_RUN=true`, `LIVE_TRADING_ENABLED=false`, 0 timers; verified W51).
- **Operator word 2026-12-08 ("Yes", to CC's suggestions; Q1 of `records/2026-12-08_t4_conditions_evidence_read.md`,
  PR #572): T4 condition (2), option 2B, is read as counts for the real book.** The REAL book needs ≥ 5 resolved
  positions across ≥ 2 exit paths (counts; no CI required at that size). Its confidence interval is shown from n = 8,
  as the dashboard already does (`MIN_CI_N` in `dashboard_data.py`). The shadow and 3A legs keep ≥ 30 resolved each,
  with their CIs. No code change and no stamp; IMPLEMENTATION_PLAN's T4 section carries the dated note.
- **Operator word 2026-12-07 (#546; "let's follow your recommendations"): option A — a carry may re-select its
  contract at any step; each switch is recorded (`carry.switched_from`) and logged. No stamp.** Selection, sizing,
  limits, gating, vetoes and caps are unchanged. A placed attempt's `carry.switched_from` names the previous
  attempt's (or the L1's) contract, short leg, qty and limit, plus a reason label (e.g. `tenor floor: 179d < 180d`,
  `structure: vertical → naked`). Every eval row a switching attempt writes, placed or vetoed, carries
  `selection.carry_switch`, so a re-selection that ends in a veto is on file too. The execution ledger shows each
  attempt's legs. Record-keeping only, so it lands inside the 12-07 → 12-18 stamp freeze.
- **PROD paper rehearsal DONE and PROD returned to INERT 2026-12-05 ~17:35 UTC** (`records/2026-12-05_prod_paper_rehearsal_result.md`):
  PROD reproduced DEV's deterministic pipeline on every day both ran, with 0 rate-limit lines and 0 failed units on
  PROD. The one divergence (AG on PROD vs UUUU on DEV) came from DEV's 11-30 Alpaca hang (#554). PROD is back to
  `PAPER=false`, `FORWARD_ENABLED=false`, `DRY_RUN=true`, `LIVE_TRADING_ENABLED=false`, live pair only, 0 timers,
  its original DB. **The rehearsal merge hold is lifted.** #466/#463 and #557's venue assumptions still need a
  separate paper account before T4. The entry below is kept as the arming record.
- **PROD paper rehearsal ARMED 2026-11-26 ~15:00 UTC (operator's words 2026-11-24 and 2026-11-26; runbook #540).**
  - **The box:** PROD `ab6d309` (#548). Its `.env` has `PAPER=true`, `FORWARD_ENABLED=true`, `DRY_RUN=true` and
    `LIVE_TRADING_ENABLED=false`, the live pair commented out, and **DEV's paper account (…8X2M), shared**. No
    `--live` in any unit. Five timers armed (l0, l1, l2, post-l1, reach); pages are tagged `[PROD]`.
  - **The seed:** DEV's DB at run #2194 (2026-11-25 21:30 UTC), sha256 `48e282cd…`, with the same 5 open
    positions. PROD's pre-rehearsal DB and `.env` are kept in `~console/rehearsal/`.
  - **Preflight passed:** the verify gate, the account check, and the OPRA probe (15/16 on both feeds, 0 flips).
  - **Window:** through Fri 12-04 16:35 ET; the first council session is Mon 11-30. CC compares DEV with PROD
    nightly, with one read-only ssh go for the week. **Abort on any Alpaca 429 or rate-limit line on either box.**
  - **Merge hold:** no trading-path merges to main until Fri 12-04 16:35 ET.
  - **Known differences, not failures:** council verdicts (LLM output); a same-day DEV fill can make PROD veto that
    name as foreign quantity; PROD's cold cache on its first L1; the OPRA coverage-feasibility page (expected).
  - **The Sunday review:** PROD's armed timers are intentional this week. #466 and #463 are deferred to a separate
    account before T4.
- **Operator word 2026-11-22 ("Sure", on /triage; #546): SMCI #14's carry runs as designed.** The backfill entry
  `SMCI270521C00027000` (L1 #2140, 11-20) carries into Mon 11-23, when that contract is 179 d, under
  `tenor_min_days` 180. The carry re-runs the full entry pipeline on the fresh chain, so it vetoes or buys an
  in-window contract that passes every check a fresh entry passes. The standing rule was given 2026-12-07: option A
  (allow and record the switch; entry above).
- **Operator decisions on the roadmap drafts (2026-11-12; `records/2026-11-12_operator_decisions_roadmap.md`):**
  - **Kill rule made operational** (#465, #472; PREREG_THEMATIC_CONVEXITY §6 conformance notes and §5 reading note):
    - **Dry leg:** runs from the first real fill (2026-07-01) and resets on a real close with `realized_pnl > 0`. It
      binds **2027-04-01** absent a payoff.
    - **Drawdown leg:** the cumulative net loss since 2026-07-01 (realized + unrealized) ÷ $10,000.
    - **R2:** the 10% book is premium committed at any moment.
    - **Effect of a trip:** it halts the real book and the council, and **the null books keep booking**. KILL still
      halts all. Release is by a payoff or a mark recovery.
    - **Code: merged 2026-11-12** (#487: the dry leg, the cumulative drawdown leg, null books keep booking; #489:
      L0 scans on a trip, the re-anchor keys). Thresholds are unchanged, and so is `frame_version`. Live readout at
      merge: drawdown 1.8%, dry since 2026-07-01, binds 2027-04-01. (Corrected 2026-11-17, #515: this line said the
      code would land by 12-25.)
    - **Second word 2026-11-12 ("accept all"):** L0 keeps scanning on a trip (framer included). The re-anchor keys
      (`dry_clock_reanchored_on`, `drawdown_reanchored_on`) are built (#489) and written only on the operator's word;
      each is a frame boundary.
  - **Scheduled record boundary B** (#470): record-segmenting changes (a `frame_version`, prompt-hash, model or
    `model_mix` move) land on **the first Monday L1 of each month**, deployed the weekend before its Sunday L0.
    - **Next:** Mon **2026-12-07**.
    - **Off-cycle, recorded the same day with its reason (worded 2026-11-12, "accept all"):** a money-safety defect, a
      fail-closed outage, or a frame-conformance defect (the #276 class).
    - **Exempt and staging:** as drafted (#470). Config-gated changes ship default-off; prompt and constant-stamp
      changes stay as draft PRs.
    - **Tooling:** the segment register only, with no CI fingerprint check.
    - **Model refresh:** it rides 12-07 only if its PR and the Gemini/xAI price checks are ready. restate_v1 (#426)
      was the last unscheduled boundary (11-12).
  - **T4 conditions (2) = 2B, (4) = 4A** (#468; IMPLEMENTATION_PLAN dated note). **No live arming.**
    - **Decision 2:** the mechanics rows are adopted.
    - **Decision 3:** the ceiling bounds opening orders only (PREREG_REAL_MONEY_BROKER §3b, #473).
    - **Decision 6:** the live smoke is deferred.
    - **Rehearsal:** a separate paper account, a separate Pushover app token, shared LLM keys, and a starting DB
      copied from DEV on a Friday after the 16:00 L2 with no pending or carried rows.
  - **PROD `.env` verified 2026-11-12:** `PAPER=false` with the live pair only (no paper pair, no legacy names),
    `LIVE_TRADING_ENABLED=false`, `DRY_RUN=true`, `FORWARD_ENABLED=false`, code `a7548e8`. DEPLOYMENT.md is corrected.
  - **Backfill and `include=false` (RDW):** decided at #456's look. **Decided 2026-12-21: A** (count the read; the class is
    "entered include=false" beside the persistence count; ruling above).
  - **The remaining #476 drafts, in priority order:** (1) #456, the cheaper arm; (2) #455 and #462; (3) #464, option B;
    later #453, #460, #457, #459 and #461.
  - **PROD promoted, inert:** #491 (`29a86e4`, 2026-11-12 05:50 UTC), verified read-only on 2026-11-14 (board below).
  - **Authorized but not done:**
    - an inert arming PR, a draft only: **drafted as #541 (2026-11-21)**. It uses a root-owned operator marker
      (`/etc/dramatic-options/live-armed`, PROD only), and the deploy then renders `--live` into L1/L2 only if the
      `.env` flags already say armed. CHECK 5 requires the live pair only when armed, and a predeploy guard runs in
      the workflow before the checkout moves. Three fable/xhigh rounds, final APPROVE; with no marker the units are
      byte-identical to main. **Stays a draft; no live arming.** The disarm returns PROD to the inert `.env`.
    - a 1-week paper rehearsal on a **separate paper account**: **runbook drafted as #540 (2026-11-21)**,
      `records/2026-11-21_prod_paper_rehearsal_runbook.md`, awaiting the operator's answers to its §14 (8
      questions). CC recommends W48 (seed Fri 11-27, promote and arm Sat 11-28, run 11-29 → 12-04) if the second
      paper account and its Pushover token exist by Wed 11-25; otherwise 12-13 → 12-18, inside the stamp freeze,
      rather than the runbook's 12-06 fallback, which collides with the boundary weekend. The loop stays
      `DRY_RUN=true`; #466/#463 run as out-of-band `--send` scripts on the rehearsal account.
  - **#469 deferred.**
- **Operator word 2026-11-18, second ("merge and follow your suggestions on the rest"):**
  - **#455 frozen as `PREREG_CHEAP_THEN_REPRICED.md`** (with #453's shared-data rows folded in), every §11
    recommendation adopted: the nightly term record gains `rv63`/`rv21` and quotes for the tracked contracts (the
    selected wings plus every open position's contract; no new fetch, no migration, inside the sink's try/except so it
    can never change the gate read); universe cohort only; rows from the first sweep after the capture deploys (wings
    over 40% OTM excluded); primary outcome the mid multiple; splits E1 (cheapest `iv_rv` tercile) primary, E2 (RV63 >
    1.2 among passes) secondary, E3 counts only; horizons 21/42/63 sessions; guard ≥ 20 rows and ≥ 8 names; derived at
    read time, no ledger file. Telemetry: no stamp, so neither boundary B nor the 12-07 → 12-18 freeze holds it.
  - **#462 frozen as `PREREG_CONVEXITY_REGIME_SERIES.md`**, every §11 recommendation adopted: the series of record is a
    270-day constant-maturity IV ÷ RV252 from the term record (frame-independent), population R frozen at 49 names,
    derived at read time, first percentile ~2027-04-27; built with #455's capture as one telemetry PR. The
    `market_context` mislabel is a separate small fix (#529).
  - **#457 (gate graduation) moves to the first #455 outcome read, ~2027-01-17** (no #455 outcome can exist by 12-18;
    the 12-18 look gets #455 exposure counts only).
- **Operator word 2026-11-18 ("Aligned with your suggestions"), on CC's recommendations for the open decisions:**
  - **#471 — held names leave the backfill pool** (PREREG_THEMATIC_CONVEXITY backfill conformance note). Boundary B, 12-07.
  - **#537 (operator word 2026-11-19, "Sure go with your suggestion…", tightened the same day: "Yes, use min_close_bid"):
    a profit-take needs a sellable bid (`bid ≥ min_close_bid`, 0.05) in every book** (PREREG_FIXED_BASKET_NULL note):
    the null books take only profits the real book could have sold; an unsellable trigger books no time-stop that tick
    either and can ride to expiry at intrinsic. It rides #477's PR and its `null_exits` stamp at boundary B, 12-07.
  - **#477 — the null books skip profit-take and time-stop on closed-market ticks**, as the real book does since #451
    (PREREG_FIXED_BASKET_NULL conformance note; a `model_mix` stamp). Boundary B, 12-07.
  - **#444 — an unsellable real position stays open, tagged `orphaned`** (PREREG_REAL_MONEY_BROKER §3c), re-tried each
    open tick, settled through the venue-checked expiry path. Boundary B, 12-07.
    **Landed OFF-CYCLE (operator word 2026-11-19, "Sure"; boundary B's money-safety class):** on 2026-11-18 a junk
    opening quote marked real-book #13 (RDW $6 put) at 10.10, and the old unsellable path booked a phantom +$9,150
    in-DB close while the broker still held the contracts (#533 mark bound; #534 journal repair). #527 carries no
    `model_mix` stamp, so the 12-07 → 12-18 probe freeze is unaffected.
    **The journal repair (#534, migration 0024; operator word 2026-11-19, "Sure"):** deployed after #527 and #533's mark
    bound (#535) were live. It reopens real-book #13 (RDW270521P00006000; the broker held all 10 throughout) and clears
    the phantom resolution of proposal #1342 and sentinel #26, each guarded on its exact phantom state. **Permanent
    gaps:** the 11-18 post-L1 held reads (run #2106) have no RDW row, and #13 carried no live mark from 11-18 14:30
    until its first L2 after the repair. The persistence watch's RDW #13 verdict (backfill, beside the count; labelled "entered
    include=false" since the §10.12 look, 2026-12-21) is unaffected. Follow-up #537: a junk quote below the bound (operator decision). The broker's auto-exercise policy is
    to be confirmed from its docs before T4.
  - **Rehearsal:** #466 (exit drill) and #463 (spread round-trip) run on the separate rehearsal paper account, not the DEV
    paper book; #467's live smoke stays deferred until arming. **Waiting on the operator to create the rehearsal paper
    account and its Pushover app token.**
  - **Roadmap order:** draft #455 (cheap-then-repriced, with #453's scoreboard folded in) and #462 (the regime series)
    now; #457 (gate graduation) is decided after the §10.12 look (12-18) with #455 data; #459, #460 and #461 deferred.
  - **#470's segment register** (decided 2026-11-12) is built now.
  - **Sequencing for boundary B (from the #525–#527 review):** the §10.12 probe stops its segment for good on ANY
    `runs.model_mix` change after its first session. #525 adds `model_mix.backfill` and #526 adds `model_mix.null_exits`,
    so both must be **deployed and stamping before the Mon 12-07 L1** (merge on 12-05/06, as planned). **Stamp freeze
    12-07 → 12-18:** nothing that adds, removes or changes a `model_mix` key lands during the probe segment, and the
    backfill block is not toggled (it gates #525's key).
- **Operator word 2026-11-16 ("Sure, let's keep moving with your recommendations"):**
  - **Floor-drought look, decided in advance: A** (PREREG_COUNCIL_GATE_SEPARATION §10.11a). §10.11 unchanged; a second
    10-session drought after 12-18 triggers another look. **Applied 2026-11-17** (the clock hit 10/10 at L1 #2090). `records/2026-11-16_floor_drought_look_decision.md`.
  - **Held-name tracking, Option B** (#464; §10.13; `records/2026-11-16_held_name_thesis_tracking_optionB_PREREG.md`):
    a post-L1 pass re-reads every held position nightly into `held_reads`; starts with the first L1 after its code
    merges; cap $1.00 per pass. Measurement only.
    **Scoring pin (2026-11-17, operator word "Merge and on 508 let's follow your suggestion"; #508):** a `dropped` read is excluded from "the last 3"; the last 3
    non-dropped reads decide, and drops are counted beside the table.
  - **#505, the slate's date-aware demotion: approved, then WITHDRAWN by CC before any code (2026-11-16).** The sweep
    stores only the selected wing, not the name's other expiries, so the check would also demote names with another
    in-window expiry (LMT Jun/Sep-27, NXE Aug-27 on 11-23). That breaks the 2026-10-21 ruling's "positive, fresh
    evidence" principle to save at most one night of slots. Proposed instead: close #505 as a complexity-cut; the
    11-23 sweep corrects the slate from 11-24.
  - **The post-L1 unit:** the §10.12 probe and the §10.13 pass share one unit, `dramatic-options-post-l1`.
  - **#504 (moneyness ceiling):** decided later the same day: 40% at the 12-07 boundary (entry above).
- **Council repeat-read probe, Arm A (2026-11-14, operator word "Ok sure let's follow your recommendations"; #456;
  PREREG_COUNCIL_GATE_SEPARATION §10.12; `records/2026-11-14_council_repeat_probe_armA_PREREG.md`):** measurement only.
  - The strategist is re-asked 5× per name on the same night's pack and debate, by a separate unit after the L1.
  - Segment: L1s Mon **2026-12-07 → Fri 12-18** (10 sessions), switched on at the 12-07 boundary. The code ships
    before then, default-off (`council.repeat_probe`).
  - Read 1: < 70% majority match among ≥ 5 floor-contact names ⇒ a dated look at a k-read entry rule. Read 2:
    < 80% `include` majority match ⇒ a lone `include=false` read does not reverse an entry.
  - The look after 12-18 settles the RDW backfill `include=false` question and carry confirmation. **Decided
    2026-12-21: A and A** (ruling above).
  - Caps $1.50 per session and $15 total; probe spend counts in the monthly page's MTD; the anthropic page is **$20
    for December 2026** (back to $10 in January, a dated edit).
  - **Switched on for the 2026-12-07 boundary** (#515's switch-on PR, merged the weekend before):
    `council.repeat_probe.enabled = true` and `monthly_spend_page_usd.anthropic = 20.0`. The L1 captures packs from
    its first run after the deploy; the probe's segment starts at the Mon 12-07 L1.
- **Quote filter restatements, restate_v1 (adopted 2026-11-04, operator word "Adopt both the 15% floor and A+B+C at
  the 11-12 boundary"; #421; PREREG_FORWARD_CATALYST_GROUNDING §13; IN FORCE FROM THE FIRST L1 AFTER THE 2026-11-12 DEPLOY;
  operator 2026-11-12 "merge it": lands alone, ahead of the model refresh, which takes its own boundary):** council roles only. A: rendered signed 3-decimal figures pool their
  percent form (−0.628 → 62.8). B: $B to 3 decimals. C: the bare year of a rendered date. D (rounding, bps) is not
  adopted. Stamp `quote_filter = musd_billions_v1+iso_dates_v1+restate_v1` from the first L1 after deploy.
- **Maximum moneyness 40% (2026-11-16, operator word "merge and let's use your calls on the other pending ones"; #504; PREREG_THEMATIC_CONVEXITY
  maximum-moneyness amendment):** `convexity_gate.max_otm_moneyness = 0.40`, the mirror of the 15% floor on every book,
  gate and sweep path; fail closed (`no_eligible_contract_within_max_moneyness`). Lands at boundary B **Mon 2026-12-07**
  (a `frame_version` move). Open positions unaffected. Found on the W46 probe (KLAR at 81.2%; IRDM at 46.7% in two null
  books).
- **Minimum moneyness 15% (2026-11-04, operator word "Adopt both the 15% floor and A+B+C at the 11-12 boundary";
  #416; PREREG_THEMATIC_CONVEXITY minimum-moneyness amendment + PREREG_FIXED_BASKET_NULL note; from the first L1 after
  deploy):** `convexity_gate.min_otm_moneyness = 0.15`. Every book and gate path admits only contracts ≥ 15% OTM
  (achieved, thesis side) and fails closed otherwise. Found at L1 #1918 (TITN's backfill fallback to C25, 7% OTM).
  **Frame boundary `frame-f86f37a0bd4f` → `frame-880e893e1660`.** Survivor cards (own 15–35% band) are consistent;
  the weekly sweeps apply it from the **2026-11-08 sweep** (#427, operator word 2026-11-05; PREREG_MISS_BASERATE §8,
  PREREG_UNIVERSE_CURATION §6). Slate effect: 5–7 of 38
  gate-of-record wings were below 15% on 11-04 (all cheap); each re-selects farther or becomes unexpressible.
- **Persistence watch (2026-11-04, the two-week look; measurement only, adopted with its merge; AMENDED 2026-11-09,
  operator word, `records/2026-11-09_persistence_watch_amendment.md`):** the nightly grade reports, for each real
  entry, the strategist's verdicts at the same name's **next 3 reads**. The entry **persisted** if the majority (≥ 2 of
  3) are still ≥ the floor, or for a backfill `include = true` at ≥ LOW. It is decided as soon as 2 reads agree.
  (Before 11-09 this was a single next read, which proved too noisy: FLNC and TITN flipped criteria back on unchanged
  filings at #1969.) Recount under the amended rule: 0 of 2 measurable persisted (HL #1816 and FLNC #1918, each LOW on
  all 3 next reads), and TITN's backfill reversed (decided at #1952). **Pinned trigger (unchanged):** fewer than half
  of the first 5 real entries persist ⇒ a dated operator look at a confirmation-read rule (which must settle whether
  a carry waits for the next L1). No rule changes. **Label (§10.12 look, Q1 A, 2026-12-21):** a backfill entered on
  an `include=false` read (RDW #13, SMCI #16, UUUU #20) is reported beside the count as "entered include=false", not
  "reversed"; TITN #7 stays "reversed". **Carry confirmation (Q2 A):** a carry does not wait; this trigger is where
  the question re-opens.
- **Ranked backfill ENABLED (2026-11-03, operator word; `records/2026-11-03_backfill_enabling.md`; in force from the
  first L1 after the enabling PR deploys):** `convexity_book.backfill.enabled = true` with the PREREG §5 amendment
  2026-11-03 values. When the book has held ≤ 5 committed slots for 28 days (true now), the L1 sends the top 3
  ranked non-floor structural proposals (conviction ≥ LOW) to the unchanged gates after every above-floor name;
  at most 1 backfill entry per trailing 7 days; positions carry `origin = backfill`; stop rule pre-stated.
  **Frame boundary `frame-3a810daad056` → `frame-f86f37a0bd4f`.** Reads: the first week nightly, then a dated look
  after 4 entries or 6 weeks.
- **Operator decisions 2026-11-01 (operator word; `records/2026-11-01_operator_decisions.md`):**
  - **KMT forward-catalyst pin RETIRED at expiry:** pin #19 **lapsed 2026-11-08, not re-pinned** (W45 reported it;
    Comtrade's August print, $32.54/kg vs July's $37.98, had changed the fact anyway). It rendered into no council prompt (KMT is neither a universe name nor a sentinel).
  - **NRC 2026-21801 reviewed, NOT pinned:** procedural, no expressible name (NNE unstructured, BWXT a bearish
    lineage), short pin life.
  - **Model refresh moved from 11-05 to ~11-12**, so it doesn't land inside §10.11's first sessions (see docket).
- **⭐ Criterion (3) RE-SPECIFIED (2026-10-23, the F4 review held early at session 21, operator word "B";
  PREREG_COUNCIL_GATE_SEPARATION §10.10; `records/2026-10-23_f4_review_early.md`):** "AT A LIVE INFLECTION — the
  driver is still changing within the option's 6-12-month horizon; a move that already happened disqualifies
  only if the driver's change has peaked, stalled or reversed." **New prompts stamp
  `48f6d57f1212ee54/8a4d329193c38172/6cb63ff75ae5f118` from the first L1 after deploy (10-23)** — a new record
  segment. **Tripwire:** ≥ 6 of 12 at the floor on either of its first two sessions ⇒ operator review before the
  third (expected 0–3). **CLEARED:** 10-23 #1798 0/12 (raw 1); 10-26 #1816 1/12 (HL), raw and final alike.
- **Quote filter: $B restatements pooled (2026-10-24, operator word; #336; from the first L1 after deploy):** the
  authenticity filter's evidence pool also carries each rendered $-figure ≥ $1,000M in billions (1/2 decimals; gross
  margin excluded). Found at L1 #1798 (PWR strategist MODERATE → LOW on `$33.55B` for the rendered `$33550.0M`; FLNC
  `$6.4B`). Stamp `runs.model_mix.quote_filter = musd_billions_v1`, record-segmenting (final convictions change; raw
  ones don't). The §10.10 tripwire is read on both raw and final convictions so the two changes stay separable.
- **Quote filter: rendered ISO dates accepted (2026-10-31, operator word "A"; #403; PREREG_FORWARD_CATALYST_GROUNDING
  §12; from the first L1 after deploy, planned Mon 11-02):** a council role citing a full ISO date its prompt block
  showed (a fundamentals `period`/`filed` date, a catalyst or marker date) is no longer dampened; an unshown date
  flags once (`unsupported date: …`). The figure pool stays date-free; the discovery framer is unchanged. Found at
  L1 #1884 (FRO adversary 6 flags = a verbatim fundamentals line; SMR strategist on a cited filing date); 47 of 179
  dampened strategist outputs cite a date, none raw ≥ MODERATE. Stamp `runs.model_mix.quote_filter =
  musd_billions_v1+iso_dates_v1`, record-segmenting (final convictions change; raw ones don't); the §10.11 read is
  taken on raw and final convictions so the two stay separable. #402 (merged 10-31) now stores which claim flagged.
- **Analyst-coverage meter RESTORED (2026-10-24, operator word; #337/#338; from the first L1 after deploy, planned
  Mon 10-26):** stockanalysis.com's `/api/symbol/s/{T}/overview` has 404'd since ~07-10, so no council pack carried
  the §19 `ANALYST_COVERAGE` line for three months; sentinel packs fell back to `NEWS_COVERAGE: N article(s)` where
  N was the marker-line count (15 for every name on #1798), and the agents read it as press coverage, both ways.
  The meter now reads `/stocks/{t}/__data.json` (same buckets; 46/47 recent names resolve, TGB has none); a wired
  meter that returns nothing renders `ANALYST_COVERAGE: unknown`, never the marker count. Stamp
  `coverage_meter = analyst_v2` (v1 stamped through the outage); L1 log line `Coverage meter: analyst counts n/m`
  (0 hits is a WARNING). **Record consequence:** every segment from ~07-10 to 10-23 judged `under_narrated`
  without the meter (the F4 pack's 44% included). **Tripwire:** Monday is also §10.10's second session, so its
  read carries both changes; restored counts are more likely to tighten `under_narrated` than loosen it.
- **⭐ Criterion (3), name-level evidence (2026-10-29, operator word "adopt 388"; PREREG_COUNCIL_GATE_SEPARATION
  §10.11; adopted ahead of the 11-02 look):** one sentence appended to (3): *"The driver must still be visibly
  changing in THIS name's own current evidence — its fresh price markers or its latest filing; the basket's story
  alone does not show it, and a stale or annual-only figure cannot establish acceleration."* It followed the
  driver-scope count reaching 3 on 10-29 (HL, AG, PAAS; all silver_deficit). New pins `cd34e754aa48ca09 /
  98f11177de0612e0 / bc33c3e2dd66f0e4`; `runs.model_mix.prompts` changes from the first L1 after deploy (planned Fri
  10-30): a new record segment. Expected: fewer above-floor verdicts than 10-23 → 10-29 (2 in 5 sessions); zero at
  the floor for 10 consecutive sessions ⇒ an operator look.
- **Mandate:** the §10.7 tri-criteria thesis-only council (structural ∧ under_narrated ∧ at_inflection at
  ≥ MODERATE). Hard seam, HARK leash, never-backtest-the-council all standing.
- **PREREG_DIRECTION_COHERENCE (FROZEN 2026-09-24):**
  - The rule: a sentinel framed bearish is withheld from the union when its latest filed quarter shows revenue
    growing AND accelerating.
  - Segment boundary: run #1437.
  - **F2 PASSED 5/5 on 2026-09-30.** F1 harm read: h = 126, n ≥ 10. F4: the dated operator review at the 30th
    session (≈ 2026-11-04) if there is still no above-floor conviction.
- **ITM side guard (#276, option 1, 2026-09-29/30):**
  - `convexity_gate.otm_side_guard = true`: the selector never takes a wrong-side contract and fails closed
    when no OTM contract is eligible.
  - Frame boundary: `frame-a6da3dee9171`.
  - The six legacy wrong-side null-book positions are tagged outside-frame; tail reads show with / without.
  - Option 2 (the 15–35% band on the live path) was not adopted.
- **Council pack:**
  - A1 (boundary L1 #1558, 2026-10-05): `council.pack_provenance` — the framer's text is `DISCOVERY_SUMMARY`,
    never `OPERATOR_THESIS`.
  - **A2 (boundary L1 #1575, 2026-10-06) + A2.1 (boundary L1 #1644, 2026-10-12; stamp
    `pack_provenance=provenance_v1+register_thesis_v1.1`):**
    sentinel packs show the basket's operator-adopted `council_thesis` + falsifier (PREREG_UNIVERSE_CURATION
    Rule 0 amendment), with the A2.1 wording on coverage and the falsifier deadline. Running tally after 5
    sessions: consensus-leak 0 · strategist misuse 0 · adversary falsifier misuse 3 (10-13 ×2, 10-16 borderline).
  - `forward_catalysts.sentinel_scope` (channel prereg §11): pins render for sentinels; F-c is a live guard. The
    EPA item (2026-11-16) has been judged irrelevant/non-nuclear seven times running (NEE ×2, CEG ×5), no leak.
- **L1 marker refresh ON (2026-10-16, operator word; PREREG_FRESH_INFLECTION_FUNNEL §7.1a):** `council.marker_refresh
  = "both"` — sentinel price markers recomputed at each L1 and dated, beside the surfacing values. Stamp
  `runs.model_mix.markers = l1_refresh_both_v1` from L1 #1712 (2026-10-16). The §7.1 catch-race trigger still
  reads `hold` (the cheapness-watch panel now says the verdict is moot under §7.1a); adopted on the
  input-quality ground. Session 1: fresh values used as current, 0 surfacing values misread, no verdict flipped.
- **Expressible-first slate ON (2026-10-21, operator word):** `council.demote_unexpressible = true` (#329) — a
  sentinel whose latest fresh gate-of-record read found no structure only backfills empty council slots. Stamp
  `union_rank …+expressible_v1` from the first L1 after deploy (2026-10-21). Membership-only.
- **OTM side guard everywhere the gate is measured (2026-10-25, operator word; #343/#345):** the feasibility probe
  (§2 admission reads) and the survivor cards' band axis now select as the gate of record does. The two weekly
  sweeps were aligned by dated amendments (PREREG_MISS_BASERATE §7; PREREG_UNIVERSE_CURATION §6 amendment). The
  boundary is the **2026-11-01 sweep**; earlier rows/aggregates stay as written. A test keeps every
  `select_structure` caller on the guard (exempt: two evidence copies, one one-off measurement).
- **Sentinel TTL by ET scan date (2026-10-25, operator word; #342):** `expire_stale_sentinels` compares US-Eastern
  calendar dates (dormant when the date last seen < the run's date − 35 days), not wall-clock seconds. A lineage
  now lives a fixed 5 missed weekly scans (dormant at the 6th) whatever the start-second jitter or DST. No
  retroactive change: 10-25's seven dormancies hold under the new rule. Membership-relevant from the 11-01 L0.
- **Corpus refetch on filing (2026-10-25, operator word, option b; #340):** at L1 a name's SEC companyfacts raw is
  refetched when it was fetched on or before the ET date of the name's newest 10-Q/10-K/20-F/40-F on EDGAR, whatever
  its age (the 7-day policy otherwise unchanged). A same-day fetch is retried the next day and then stops, so an
  upstream gap (NEE) costs at most two extra fetches per filing. Found: RTX/NOC sat on Q2 for ~8 days after their
  10-20 10-Qs. Stamp `runs.model_mix.corpus_refresh = filing_date_v1` from the first L1 after deploy,
  record-segmenting (fresher packs); L1 log `Corpus refetch on filing: n (…)`. The staleness telemetry stays
  telemetry.
- **Carry-over ON (2026-10-29, operator word; #386/#387, #349 §4):** an L1 entry still unfilled at the close is
  re-gated through the full entry pipeline and resubmitted the next NYSE trading day from 10:00 ET, its limit walking
  from mid to the ask in ⅓ steps hourly (the ask from 13:00), cancelled at 15:30 ET (close − 30 min on a half day);
  one carry per approval. Pages: ORDER CARRIED / SUBMITTED / FILL / NOT FILLED. Every cancel is settled (a partial
  fill opens the filled quantity), and a name with a working order is never entered twice. The real book's entry
  price and date can now differ from the L1's. Execution only; `frame_version` unchanged.
- **PREREG_REJECTION_REASON_AUDIT FROZEN (2026-10-21, operator word):** does the timing test filter losers?
  Timing-only vs narration-failed judgments on the miss ledger's big-move definition; first decision read at
  n_T ≥ 30 (≈ February 2027); nothing changes automatically.
- **Frame stamp `frame-3a810daad056` from the first run after #325 (2026-10-19; was `a80e6abea2b9` from #1681,
  10-15).** The hash covers `convexity_book` including the cluster map, so window #10's `cyber_sase` cluster and
  window #11's CF/BWXT additions moved it. Every frozen risk number is unchanged; for the ITM-guard segment it is
  the same regime as `frame-a6da3dee9171`.
- **Window #10 (2026-10-14, operator word):** NTSK admitted (`cyber_sase`, new cluster #16; $395 / 19.2% / 246d at
  the 13:37 read). BNTX ($1,175) and BWXT ($1,100) near-miss over the cap at the 15:07 LAST read; the word lapsed
  for both. BWXT's routing, if it returns, is `nuclear_fuel`. `records/2026-10-14_window10_bntx_bwxt_ntsk.md`.
- **Shared live account (#279, finance#947; PREREG_REAL_MONEY_BROKER §3a):**
  - SPY/XSP/SPX/SPXW rejected on both sides.
  - Restricted-list buys rejected at the order layer.
  - Pre-open foreign-quantity check.
  - Live buys keep options buying power ≥ `safety.shared_account_reserve_usd = 5250` (alpha_options' declared
    max risk).
  - No sizing fallback to account equity.
  - `do-` order ids.
  - Keys are venue-named (`ALPACA_PAPER_*` / `ALPACA_LIVE_*`); legacy names refuse to start.
- **Capital (operator, 2026-10-03):** base stays $100k → **~$10k live funding at T4 arming**, a disjoint slice of
  the shared account. **None now (paper-only).** `records/2026-10-03_shared_account_capital.md`.
- **PREREG_UNIVERSE_CURATION §12:** admission reads must select ≥ 200 days to expiry.
- **x_lists CUT (2026-09-24). Drafter seat KEPT** (CC true-form rewrite; cheapness/momentum clauses struck).
- **Restricted list:** R-001 = LIFE (person-anchored). Min-N pins N₁/N₂/N₃ as ratified 2026-07-15.
- **Closed lines (do not revive without a standalone thesis):** the idea-supply automation line, incl. the
  fundamental-acceleration feed (closed 2026-07-01).

## Staged / pending (the operator's)
- **Profit program (operator word 2026-11-03; `records/2026-11-03_profit_program_DRAFTS.md`; merged as
  rozavala/dramatic_options#411, DEV deploy green 11-03; D3 step 2 follows on the same branch):** D0 execution ledger, D4 IV history (+ nightly `iv_term_snapshot`),
  D3b falsifier ledger (CC-encoded specs; **operator 2026-11-06:** bnpl_payments dropped as unreadable — KLAR has no XBRL quarterlies — and KKR's alt_capital kept as written, noted that GAAP `Revenues` includes investment income; FIG, STUB, NTSK still to confirm; the first read, FIG, has a correction note, #429) are telemetry; **D1 ranked backfill is
  LIVE since 2026-11-03** (#415, operator word; frame `f86f37a0bd4f`; first entry TITN #7, filled 11-04 via carry;
  weekly quota frees ~11-10); **D3 over-cap verticals built and inert**
  (PREREG §5 amendment 2026-11-03b; migration 0021) until the switch-on checklist in the drafts record (paper
  multi-leg smoke round-trip first) and a dated `convexity_gate.vertical_for_over_cap.enabled = true` edit. Calibration v2 (blind, 2026-11-03): J confirmed, S/R/T not candidates,
  V candidate (`records/2026-11-03_calibration_v2_finding.md`).
- **Review crontab vs DST — resolved without a crontab change (#341, 2026-10-25):** `scheduled_review.sh` now waits for
  the run it reviews (today's `dramatic-options-l1` / `-reach` exit, up to 120 min, then a "NOT RUN" page). From 11-01
  the Sunday review (14:23) waits for the 14:40 reach run, and from 11-02 the grade (20:37) waits for the 20:45 L1.
  **Sun 11-01: PASSED; Mon 11-02: PASSED** (the grade waited for the 20:45 L1); Sun 11-08 read the 14:41 cards.
- **BNTX (bench Tier A):** $930 / 19.2% / 235 d on the 10-25 Sunday quote, but **`no_otm_eligible_contract_in_tenor_window`
  on the 11-01 Sunday read** — the in-band read did not hold. Returns only on a fresh operator word and a mid-session read.
- **HL / AG / PAAS (silver_deficit; HL above floor 10-26 #1816, AG above floor 10-29 #1867, both cancelled unfilled
  before carry-over):** all three went dormant at the 11-01 L0 (last seen 09-20); they return only if re-surfaced.

## Shared hosts (DEV + PROD also run Real Options and alpha_options)
- Our L0/L1/L2 start as `python -u -m orchestrator` (#312): Real Options' `pkill -9 -f orchestrator.py` SIGKILLed
  our L2 on 2026-10-15 14:30. Their side is fixed too (#4953: kill only PIDs whose cwd is their checkout; closes
  rozavala/real_options#4948, promoted 10-16).
- Unit installs: a unit that cannot be installed fails the deploy (#313). PROD (classic sudo) installs with
  `NOPASSWD: /usr/bin/cp /tmp/* /etc/systemd/system/*`; DEV runs **sudo-rs**, which rejects wildcards, so it has
  one exact `NOPASSWD: /usr/bin/tee /etc/systemd/system/<unit>` per unit (`/etc/sudoers.d/dramatic-options-units`,
  #314). **A new unit file needs one more line there**, and the deploy will say so.

## Scheduled reviews (unattended, DEV crontab — 2026-10-22)
- Nightly L1 grade (weekdays 20:37 UTC) and Sunday review (14:23 UTC) run headless via
  `scripts/ops/scheduled_review.sh grade|sunday` (#332) in the runner worktree, under a spend cap with write commands
  denied: the grade is read-only; the Sunday review opens one records PR and never merges. Pushover carries the
  HEADLINE and the resume command. Their expectations come from this file and the newest memory banner — keep both
  current. Cloud routines can't reach the box's DB/journals/memory, so they are not used.

## Dated docket
- **2026-11-02:** posture LOOK (PREREG_THEMATIC_CONVEXITY §6 amendment). (The driver-scope decision it also held was
  taken early, on 10-29: §10.11.) Also the first L1 under `iso_dates_v1` (#403; read raw and final), and NEE's first
  read since re-surfacing (event leg: a SCHEDULE 13D/A filed 10-27; #340 refetch due on its 10-21 10-Q).
- **2026-11-03:** May-2027 contracts (201 d on 11-01) fall under §12's 200-day admission runway (admission reads only).
- **~2026-11-03:** one-night shadow check of the candidate council models (claude-opus-5-5 / gemini-3.8-flash /
  grok-4.7) on real packs — parse rate, cost, latency only (no outcome scoring).
- **Model refresh (moved from 11-05 to ~11-12 by the operator, 11-01; NOT ready on 11-12, so restate_v1 landed alone
  that day, operator word 2026-11-12):** the planned model refresh, all roles at once, its own dated segment, after §10.11 has ~10 sessions; plumbing in
  #331 (`council.anthropic` knobs, refusal routing, unpriced-model guard). Gemini/xAI prices to verify at the switch.
- **2026-11-04: DONE**, the two-week look (`records/2026-11-04_council_two_week_look.md`); its persistence watch
  (amended 11-09: majority of the next 3 reads) is read when the 5th real entry is decided.
- **Sun 2026-11-08: DONE** (W45): the 09-27 five went dormant (none re-surfaced); KMT pin #19 lapsed, not re-pinned.
- **Sun 2026-11-15: DONE** (W46): TITN's lineage dormant while held; FCX/MOS/MRK dormant; 6 re-surfaced, 0 new.
- **Sun 2026-11-22: DONE** (W47): the 8 forecast dormancies happened (CEG/SMCI bull; GEV/LHX/NOC/UEC/UUUU/VRT bear); 5 surfaced
  (CC/NXE/MOS re-surfaced, FCX and MRK bearish new); active 37. SMCI #14 carried into the cliff (below).
- **Sun 2026-11-29: DONE** (W48): NTSK and PWR bull went dormant as forecast; 6 bears re-surfaced (CEG/GEV/LHX/UEC/UUUU/VRT,
  all back after one scan away; 0 new); active 41. The PROD rehearsal's timers were armed, as this file records.
- **Sun 2026-12-06: DONE** (W49): the eight 10-25 bears went dormant as forecast (BWXT/ETN/HBM/IRDM/KKR/LUNR/RKLB/SMR);
  3 bulls re-surfaced (NTSK, PWR, RTX; 0 new); active 36. L0 #2314 carries the boundary-B frame. UUUU #20 entered 12-02.
- **Sun 2026-12-13: DONE** (W50): the 11-01 eight went dormant as forecast (CF/TGB/ERO bull; CCJ/FIG/NEE/NNE/**FLNC (held)** bear);
  7 of the 12-06 bears re-surfaced after one scan away (BWXT/ETN/HBM/IRDM/KKR/RKLB/SMR; 0 new; LUNR is a bullish control); active 35.
  The HL Form 25-NSE (12-11) covers the Series B Cumulative Convertible Preferred (12d2-2(a)(1)), not the common; the listing
  guard is telemetry and pages only held names, so no effect.
- **Sun 2026-12-20: DONE** (W51): the 11-08 eight went dormant as forecast (AG/AMSC/HL/KTOS/LMT/**RDW (held)**/UROY/VIAV bear);
  NNE/CCJ/FIG re-surfaced after one scan away (FIG framer HIGH/structural); **CF surfaced a NEW bearish lineage** (its bull lineage
  went dormant 12-13); active 31. SMR survived the cards (a universe name; not an admission). IRDM delisted 12-17 (its removal decided Mon 12-21, merged as PR #587).
- **Mon 2026-12-21: DECIDED** (operator word, PR #587): IRDM's removal from the scan universe (Iridium acquired by
  Rocket Lab; 8-K 2.01/3.01 and the Nasdaq 25-NSE for the common 12-17; venue inactive from 12-18; listing guard L1
  #2483). Scan basket only, as ATKR's: it stays in the frozen `space_smallcap` cluster and `universe_register.json`; its
  open null rows (shadow #26, 3B #27/#56) are untouched (settlement is #586). Not record-segmenting (no stamp moves).
- **By Wed 2026-11-25 (operator): DONE** (the rehearsal was armed 11-26; ruling above). Was: the rehearsal window and the other #540 §14 answers; for W48, the second paper
  account and its Pushover app token. **If W48:** the seed copy on Fri 11-27 after the 16:30 ET tick needs no
  `pending`/`carried`/`closing` row (SMCI #14 was `carried` on 11-21), and **this file must record PROD's armed timers
  before the Sun 11-29 review**, or that review flags them.
- **Week of 2026-11-30 (CC):** boundary-B prep: update #510/#519/#525/#526 onto main, one batch suite, delta reviews,
  the #515 checklist (the model refresh rides only if ready). **12-05/06:** one merge table for the operator's word.
  **The rehearsal's merge hold ends Fri 12-04 16:35 ET, so the boundary-B merges and deploy fit only between 12-04 21:35 UTC
  and the Sun 12-06 13:00 UTC L0 (W48 §10).**
- **Before T4 (operator):** #542, which replaces PROD's sudoers wildcard (`cp /tmp/* /etc/systemd/system/*`) with
  exact per-unit rules.
- **Owed (operator):** the thesis-as-direction class (W45: MOS, KKR; W46: + the RDW adversary 11-09, the MOS and UEC
  strategists 11-11/11-12); TITN's slate presence while held (W46 §0; #464);
  the cause of DEV's unrecorded reboots (11-26, 11-29; W48 §9; and **12-04 00:04:53, no shutdown sequence**, W49 §9; information).
  The thesis-as-direction class stood at **62** candidates on 12-18 (+18 in W51, six of them strategist reads: AG 12-14, HL 12-15, PAAS 12-16, CDE and HL 12-17, UEC 12-18; +14 in W50, one a strategist read: AG 12-07; +11 in W49,
  three of them strategist reads: MOS 12-01, NNE 12-02, HL 12-03; 5 strategist reads in all). Closed on W48: the EPA pins (lapsed 11-23 by expiry),
  PROD's libc6 reboot (done 11-26), TEM on the bench (now $1,182, over the cap). ATKR's removal: **decided 2026-11-09** (`records/2026-11-09_atkr_removal.md`).
- **Tue 2026-11-17: the §10.11 floor-drought look** — the clock was 8 of 10 at #2055 (11-13); if the 11-16 and 11-17
  L1s are 0 at the floor, the pinned operator look is owed ("the wording may be too tight; nothing reverts
  automatically").
- **~2026-11-19/20:** the backfill's weekly quota frees (RDW #9 entered 11-12).
- **2026-11-16:** the EPA rule's effective date (no stay reported; D.C. Circuit petitions pending).
- **2026-12-06: DONE** — the eight 10-25 bears went dormant (W49). **12-13: DONE** (W50) — CF/TGB/ERO bull and CCJ/FIG/NEE/NNE/**FLNC (held)**
  bear. **01-03:** CC/NXE/MOS/FCX/MRK bear (last seen 11-22). **12-20: DONE** (W51) — AG/AMSC/HL/KTOS/LMT/**RDW (held)**/UROY/VIAV bear. **01-10:** CEG/GEV/LHX/UEC/VRT/**UUUU (held)** bear (last seen 11-29).
  **12-27:** FRO bull and PAAS/CDE/FLY/KLAR/STUB bear (last seen 11-15).
- **~Wed 2026-12-02: did not clear** — the §5 structural wire stayed tripped all of W49 on new opra-only gaps (CF/NXE 12-01,
  NOC 12-03; one page each); no active episode on 12-04 (2/5 sessions). No revert; gate and record unaffected.
- **Mon 2026-11-23: SMCI #14's carry (15:00 → 20:30 UTC).** Its approved contract `SMCI270521C00027000` is 179 d, under
  the floor. The carry re-runs the entry pipeline, which re-selects from the fresh chain (`paper_loop.py` select_structure):
  a `carry_veto:veto-eligibility`, or a fill on another contract (Jun-27 C25, 15.5% OTM, on the W47 Sunday quote). It would be
  the first carry to fill a contract the L1 did not approve; the 10-29 carry ruling covers price and date, not contract.
  Operator's question (W47 §0). **Re-read W47 (Sunday quotes): the cliff costs 4 more (FLY/KTOS/NXE/UEC); BWXT/FLNC/RDW/SMR
  had already lost structure on the 15% floor; expressible 31 → 27.**
- **Mon 2026-11-23:** May-2027 drops under the gate's 180-day floor, on the first session after the November monthly
  expires (Fri 11-20). Re-read on W46 (11-15): no Aug-2027 quarterly listed; **BWXT/FLNC/FLY/KTOS/RDW/SMR/UEC have
  only Jan-2028 after May (KTOS Dec-2027)** → those 7 lose structure (KTOS to ~12-17) and **expressible falls ~35 →
  ~28**. LMT (Jun/Sep-27) and NXE (Aug-27) keep a later wing; LHX and TGB already lost structure. The three EPA pins
  expire the same day.
- **2026-11-25:** the NRC DOE/DoW-design rule's effective date (reviewed, not pinned — 11-01 decision).
- **~2026-12-19: RESOLVED (W49)** — TITN gained an Aug-2027 line; the gate now selects `TITN270820C00030000` (31.6%). Held #7
  is the Jun-27 C30; exits unaffected. **Thu 12-17: DONE** (W51: Dec-27 now 362 d, selected by KKR/KTOS/LMT/MRK/VIAV) — Dec-2027 (listed on 22 names on the W50 read, incl. KTOS) enters the 365-d window.
- **~early December: DONE 2026-12-07** — NTSK's falsifier read landed at L1 #2329 ('Falsifier ledger: 1 new read(s) [('NTSK', 0.267, 0)]'):
  revenue growth +26.7% vs the < +20% falsifier, NOT falsified.
- **Fri 2026-12-25 (a market holiday) / Mon 12-28:** real-book PL (Jan-27 C40) reaches 21 DTE; its mark (0.035 at 12-11) is under `min_close_bid`, so the
  designed path is an orphaned tag (#444/#564), not a close.
- **Before Sat 2026-12-05:** the #456 probe code merged default-off (§10.12), with the anthropic page at $20.
- **Mon 2026-12-07:** boundary B; `council.repeat_probe` switched on with the first L1 (§10.12 segment, 10 sessions).
- **Fri 2026-12-18: segment DONE; look DONE 2026-12-21** — the probe's 10th session ran (#2483, 60 repeats). Final (W51): 545 repeats,
  0 at/above MODERATE, 4 include=true (NTSK #2466), $9.74/$15. Read 1 not evaluable (0 floor-contact names; pre-stated, no
  trigger); Read 2 109 name-sessions, 100% include majority match (≥ 80%). **The one look (RDW `include=false`; whether a carry
  waits for the next L1): DECIDED 2026-12-21, A and A** (operator word on #589; `records/2026-12-22_probe_look_10_12_decision.md`;
  Rulings in force). F2 (capture off) stays proposed. The second floor-drought watch (§10.11a) counts from Mon 12-21 (10 sessions ~01-05).
- **Weekend 2027-01-02/03 → Mon 2027-01-04 L1 (the next boundary B):** draft **#584** (#583 option A, exits on OPRA; operator word given, merge is the operator's; effective at the 01-04 09:00 ET L2), the model refresh (if ready), draft #576 (backfill idle
  ceiling 5 → 8; the operator's merge), and the anthropic page back to $10.
- **January 2027 (first L1):** `council.monthly_spend_page_usd.anthropic` back to $10 (dated edit, §10.12).
- **Mon 2026-12-28: the first resolved batch (not 01-15).** The null books' Jan-15 positions close at the 21-DTE
  time-stop at the mark: 19 shadow positions (marks −52%; NNE 2.6×, CC 2.2× and SMCI put 1.45× above cost), the same
  19 in 3A, and 25 in 3B (marks −95%). ATKR and IRDM stay open, unmarked (#586). Real PL has no sellable bid, is
  orphaned, and settles at expiry on 01-15 (−$690; no dry-clock reset). Strategy review 12-22: read the capped puts as
  their own class (Decision 6).
- **Mon 2027-01-04 (with the boundary deploy; #586, if merged):** the null books' IRDM rows (shadow #26, 3A #56, 3B #27)
  and ATKR rows (shadow #18, 3A #47, 3B #17) settle as `corporate_action_settlement` at 0× at the 09:00 ET L2,
  `closed_at` 2026-12-17 and 2026-10-19 (late bookings); `stale_marks` then reads n=0; the 01-04 L1 carries
  `null_exits` + `corporate_action_settlement_v1`.
- **Mon 2027-03-01 (or at the drawdown-halt trip if earlier): the combined posture review** (strategy review 12-22,
  Decision 5; PREREG_THEMATIC_CONVEXITY §6 note). It brings forward the D = 2027-03-02 review. It reads:
  - the Decision 1 re-anchor test (a 10× close in some book);
  - the Decision 4 stand-down rule (the shadow book reaches ≥ 30 resolved positions at the 02-26 batch);
  - the dry leg (binding 04-01);
  - the #457 gate read (~01-17);
  - the second floor-drought look (~01-05).

## Board & book
- Box: DEV = main **`42be273` (#578; app restarted 2026-12-17 05:03:16 UTC)** = origin/main at W51. Merged in W51: #578 (W50 records)
  and #579 (the promotion PR, into `production`); no stamp. Up since the **Fri 12-11 06:28 operator-initiated reboot** (12-11 grade:
  a tty sudo session stopped Real Options' units first; clean systemd reboot; no tick lost). Earlier: 12-03 (operator), **12-04
  00:04:53 (no shutdown sequence; cause owed)**, 11-26 and 11-29 (clean; cause owed), 11-18. No reboot-required flag at W51; 0 failed
  units; 0 `status=9`/KILL and 0 failed results since 12-13 (journal readable, 2,738 unit lines).
  **PROD = `production` `4adb9a0` (= `6fe362e`, promoted 2026-12-14 ~22:07 UTC, #579, operator go), INERT**, verified read-only
  2026-12-20 (W51): 0 `dramatic-options-*` timers, `.env` `PAPER=false` / `LIVE_TRADING_ENABLED=false` / `DRY_RUN=true` /
  `FORWARD_ENABLED=false`, units on `-u -m orchestrator` with no `--live` (read via `systemctl show`; `systemctl cat` is
  permission-denied for the review user), 0 failed units, `trading-bot` active, up since the 12-11 06:21 clean reboot, no
  reboot-required flag, 0 `status=9`/KILL since 12-13. **1 PR (#578, records only) behind main at W51.** The #542 deployctl helper is
  not installed on PROD (#579 body). PROD's journal is readable by the review user from 2026-11-03 (`systemd-journal`).
- Apps:
  - DEV: `https://all-options-dev.tail57521e.ts.net:8602`
  - PROD: `https://all-options-prod.tail57521e.ts.net:8602`
  - Both are tailnet-only `tailscale serve` → 127.0.0.1:8602 (the React/FastAPI dashboard; the Streamlit :8601
    dashboard is retired, 2026-10-06). `/api/version` reports the running commit; `/api/status` is the light
    cached read (verdict, heartbeats, KILL, drawdown vs halt, book, last council, T4 — under 5 KB, no positions).
- Universe **48 names** from the Tue 2026-12-22 L1, the first run after the 2026-12-21 removal (IRDM delisted
  2026-12-17, Iridium acquired by Rocket Lab; `records/2026-12-19_irdm_removal.md`; it stays in the frozen
  `space_smallcap` cluster for its open null positions). 49 from the 2026-11-09 removal (ATKR delisted 2026-10-19,
  Atkore taken private; `records/2026-11-09_atkr_removal.md`; it stays in the frozen `ai_capex_power` cluster for its
  open null positions) · 16 clusters (book fills at most 5). Expressible **25 of 49** on the 12-20 Sunday probe (as of 12-21; under the
  15% floor and the 40% ceiling; 18 under the cap; sweep #14 25; nightly opra 25/27/31/34/31 on 12-14 → 12-18; no structure
  HL/IRDM/LUNR/UROY (tenor), AMSC/CC/FRO/HBM/NXE/STUB/TGB (no OTM-eligible), BWXT/CF/FLNC/FLY/KLAR/LHX/MOS/NNE/NOC/PL/RTX/SMR/UEC
  (floor); none on the ceiling; Aug-27 newly listed on BWXT/FLNC/FLY/RDW/SMR/TGB/UEC). Active sentinel lineages 31 (12-20).
  **IRDM delisted 2026-12-17** (Rocket Lab merger closed; Form 25-NSE; venue inactive from 12-18) and removed from the scan
  universe 2026-12-21 (operator word, PR #587 merged; 49 → 48 from the Tue 12-22 L1); its null legs are unmarked since 12-17 (#586).
- Book: real **6 open, $5,010** (marks at the 12-18 21:30 L2; unrealized **−$1,189.50**, realized $0; drawdown leg ~11.9%, halt 20%):
  PL 1× `PL270115C00040000` ($690; 0.005; 21 DTE on 12-25, first open tick 12-28; expires 01-15), FLNC #6 10× `FLNC270521P00005000`
  @ 1.00 ($1,000; 0.965; bear lineage dormant 12-13), TITN #7 3× `TITN270617C00030000` @ 2.60 ($780, backfill; 0.75; lineage dormant
  11-15), RDW #13 10× `RDW270521P00006000` @ 0.95 ($950, backfill, reopened 11-19 by #534; 1.09; **bear lineage dormant 12-20**),
  SMCI #16 1× `SMCI270917C00030000` @ 6.50 ($650, the 11-23 carry of backfill #14; 6.05; lineage dormant 11-22), **UUUU #20** 10×
  `UUUU270716P00005000` @ 0.94 ($940, backfill from L1 #2260 on a strategist LOW include=F read; 0.935; persistence: entered include=false,
  beside the count (§10.12 Q1 A); lineage dormant 01-10 unless seen). space_smallcap $1,640 of $2,000 (RDW bear + PL bull); ai_capex_power
  $1,000; nuclear_fuel $940; ag_cycle $780; SMCI unclustered. Equity $98,435.15 (12-18 21:30). Null books accruing; shadows at 12-18:
  NTSK +338%, BWXT −36%, CF −54% (a new bearish CF lineage surfaced 12-20), KKR −86%, FIG −96% (FIG's bear lineage re-surfaced 12-20). **Last above-floor conviction:
  run #1918, 2026-11-03 (FLNC MODERATE)**; before it #1867 (AG) and #1816 (HL), both cancelled unfilled.
- Open issues: as of 2026-11-12; no count kept (#446): `gh issue list` is the source. The parser reads only this
  bullet's continuation lines, so they carry no sub-bullets.
  **Roadmap tracker #452 and its children:** measurement #453–#456 (#454's audit shipped in #474, the issue left
  open) · the gate #457 · discovery #459 · calibration #460 · extensions #461–#463 · held-name tracking #464 · risk
  and T4 #465–#469 · the segment register #470.
  **Decided 2026-11-12:** #465 and #472 (the kill rule, implementation for 12-07) · #470 (boundary B) · #468, (2)
  and (4) only · #469, deferred.
  **Filed 2026-11-16:** #504 (moneyness ceiling 40%, decided 11-16, code for 12-07) · #505 (closed 11-16 as a
  complexity-cut) · #508 (held reads: the §3 timeline and the §4 scoring report, deferred from #507).
  **Filed 2026-11-17:** #515 (the boundary-B 12-07 checklist: #510, the §10.12 switch-on #519, the model refresh).
  **Filed 2026-11-18:** #529 (dashboard `market_context` relabel; #462 decision 7).
  **Filed 2026-11-18/19:** #532 (#455 re-print label, before 2027-01-17) · #533 (mark bound; fixed #535) · #534 (the
  RDW #13 journal repair) · #537 (a junk quote below the bound; operator decision).
  **Filed 2026-11-29 → 12-01:** #552 (closed by #553) · #554 (closed by #557, merged 12-05) · #555 (closed by #556) · #558 (closed by #560, merged 12-05) · #561 (the kill-rule page behind the post-council market check; follow-up).
  **Filed 2026-12-15 → 12-19:** #580 (backfill idle trigger reads the 28-day peak; with #576) · #581 (gate-cost readout from shadows) · #582 (Sunday review one-screen block) · #583 (exits read the indicative feed; operator word A 12-17; draft #584 for 01-02/03) · #585 (size the wide-OPRA case; #583 deferral) · #586 (null legs on delisted names). **PR #587** (IRDM removal; decided 2026-12-21, merged 2026-12-22).
  **Filed 2026-12-05:** #563 (closed by #564) · #565 (closed 12-08 by #569). **Closed 2026-12-08:** #561 by #568. **Draft PR #576** (backfill idle ceiling 5 → 8; for the 01-02/03 weekend).
  **Filed 2026-11-22:** #546 (a carry re-selects its contract; SMCI #14 ruled 'let it run'; standing rule given 2026-12-07: A, each switch recorded and logged).
  **Closed 2026-11-29:** #462 (the regime series; completed as scoped: the frozen PREREG, the capture via #531, the series and §8 card via #539).
  **2026-11-20/21:** #529 and #532 closed by #539 (with #462's §8 regime card) · #464, #455 and #453 closed as
  shipped · #444 got Alpaca's expiry policy from its docs (auto-exercise at ≥ $0.01 ITM; a sell-out in the last hour
  without buying power or shares; DNE endpoint on expiration day) · **filed #542** (PROD sudoers wildcard, a T4 row) ·
  drafts #540 (the rehearsal runbook) and #541 (inert arming).
  **Defects:** #444 (the pre-T4 venue/journal audit; its first fix is #481) · #471 (held names take backfill slots)
  · #477 (null-book exits on closed-market ticks).
  **Partly shipped by the stopped session's wave 3 and left open on purpose:** #463, #466, #467.
  **Closed 11-12 to 11-14:** #473 (11-12) · #492 by #495 · #494 by #496 · #479 by #498 · #480 by #497.
  **Closed 11-10 to 11-12:** #421 by #426 (restate_v1, 11-12) · #437 by #441 · #440 by #442 · #445 by #447 ·
  #446 by #448 · #449 by #450 · #451 by #478 · #458 by #475.
- NVDA opra canary: the wing side follows the sign of 12-1m momentum (`gate_dualread.sweep_universe`); W50 prints **1.0339 (P) ·
  1.0384 (C) · 1.0579 (P) · 1.0646 (P) · 1.0458 (P)** (12-07 → 12-11), cheap on both feeds every night; the put-side series is not compared
  with the pre-12-07 call prints (0.9072 · 0.9165 · 0.9296 · 0.9687). NVDA filed its late 10-Q 12-09 (qtr +103.2% YoY, accel slowing
  +0.326 → +0.180). Spot 127.53 on the 12-13 Sunday quote (138.81 on 12-06). **W51 put-side prints 1.0438 · 1.0807 · 1.0763 · 0.9872 · 0.9505**
  (12-14 → 12-18; 12-17 the first put-side print below 1.0), cheap on both feeds every night; spot 141.22 on the 12-20 Sunday quote.
