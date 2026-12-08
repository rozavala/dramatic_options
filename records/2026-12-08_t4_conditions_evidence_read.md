# 2026-12-08 — T4 conditions (2), (4) and (5): evidence read (#468)

**What this is:** a read of where the system stands against the operator's T4-unlock conditions (2), (4) and (5),
measured from DEV's live DB (`data/dramatic_options.db`, opened `?mode=ro`, latest run #2331, 2026-12-07 21:30 UTC)
and the live scoreboard (`/api/status` → `t4`). **It marks nothing passed and changes no number.** The conditions and
their verdicts are the operator's. Where something could not be checked from here it says UNVERIFIED.

Sources of the rules: IMPLEMENTATION_PLAN.md, "Pre-committed T4-unlock conditions (operator, 2026-06-03)" and its dated
note "(2026-11-12, operator word 'T4: 2B + 4A'; #468)"; `records/2026-11-12_operator_decisions_roadmap.md` (decision 2:
the §3 mechanics rows are adopted); the §3 rows as drafted in
`origin/records/roadmap-protocol-drafts-2026-11-10:records/2026-11-10_t4_go_no_go_checklist_DRAFT.md`.

## Summary

| # | Rule (short) | Today | Gap | Earliest plausible |
|---|---|---|---|---|
| 2 | ≥ 5 resolved **real** over ≥ 2 exit paths; ≥ 30 resolved in shadow and in 3A; p95 + bootstrap CI rendering for all three | real **0** resolved (6 open); shadow **0** (45 open); 3A **0** (45 open). No book has ever closed a position | real +5 and a 2nd exit path; shadow +30; 3A +30. Also: the dashboard suppresses the CI below n = 8, so at real n = 5 the real CI does **not** render (open question Q1) | shadow/3A ≥ 30: **~2027-02-26**. Real ≥ 5: **~late May to late June 2027** absent a 10× profit-take. If Q1 is read as "the real CI must show": **~Jul–Sep 2027** |
| 4 | 4A over resolved real positions: (i) every M ≥ 0; (ii) median M ≤ 1; (iii) every close a §6a exit with M agreeing; (iv) #{M ≥ 1} inside the 95% binomial region around 0.23 | Not evaluable: N = 0 | Needs the resolutions of (2). It is read over the same rows | Same date as (2)'s real leg. It can **fail**: at today's marks (illustration only) the first five to resolve would have a median M of 1.12, failing (ii) |
| 5 | The adopted §3 mechanics rows (and the original condition-5 list) | 1 of 10 rows has its evidence on file (kill rule) and 1 more (key names) is on file but due a re-read; 1 is context only. **7 are OPEN** | Separate paper account (exits drill, foreign quantity); the live smoke (slippage, reserve); operator acts (approval level, ceiling value, page test) | Rows needing the **separate paper account**: ~2–4 weeks after the operator creates it (pending since 2026-11-18). Rows needing the **live smoke**: by design, the last step before arming. Overall: not before (2) |

**The binding condition is (2)'s real leg.** Nothing the code can do makes a 6–12-month position resolve sooner: the
earliest any entry made today can time-stop is ~159 days out (`tenor_min_days` 180 − `time_stop_dte` 21), i.e.
mid-May 2027. So **T4 cannot be unlocked before roughly late May 2027 under 2B + 4A**, and later if Q1 resolves to
"the real CI must render".

## Condition (2): null reads live-plumbed

**The rule (operator, 2026-11-12, IMPLEMENTATION_PLAN dated note):**
> **(2):** ≥ 5 resolved **real** positions covering ≥ 2 distinct exit paths, and ≥ 30 resolved in each of the shadow
> book and 3A, with the p95 and bootstrap CI rendering for all three books.

(The 2026-06-03 text: "real / shadow / 3A per-position p95 + bootstrap CIs computing each cycle, with ≥ some RESOLVED
positions — plumbing, not significance".)

**Today (DB, run #2331):**

| Book | Source | Resolved (closed with a multiple) | Open | Other |
|---|---|---|---|---|
| real | `convexity_positions` / `state.convexity_realized_multiples` | **0** | 6 (PL #1, FLNC #6, TITN #7, RDW #13, SMCI #16, UUUU #20) | 14 cancelled (unfilled or carry steps); 0 ever closed |
| shadow | `shadow_positions` / `state.shadow_realized_multiples` | **0** | 45 | — |
| 3A (`union_nogate`) | `fixed_basket_positions` | **0** | 45 | 1 voided (#55 CDE, class-selection defect) |
| 3B (`basket_nogate`, context) | same | 0 | 43 | — |

The p95 and CI therefore render as "accruing — n=0" in all three books (`dashboard_data._bootstrap_p95_ci`). The
plumbing exists: `null_hierarchy` and `performance` compute per-book p95 + a 90% bootstrap CI on each dashboard
read. Two notes on "rendering":
- **The CI is suppressed below n = 8** (`MIN_CI_N = 8`, `dashboard_data.py:57`, flagged "small-n (<8) — CI
  suppressed"). At the rule's real-book minimum of 5, the real CI will not render. See Q1.
- **The scoreboard does not yet read 2B.** `t4_scoreboard` still returns `verdict: None` for (2), with the resolved
  counts in `detail`; the web API (`dashboard_web/api/status.py:74`) replaces any null-verdict detail with
  "deferred to operator", so the live page shows neither the counts nor the 2B thresholds. The 11-12 record names "the
  scoreboard reading them" as a follow-up; it has not been built.

**When it can pass (no profit-takes assumed; none of the 90 open null positions is above 4.2× today, and none of the
real book above 1.33×):**
- *Shadow and 3A.* They resolve on their existing expiry calendar. Their own entries have slowed to ~1 a month since
  October, so new entries barely matter. The null books time-stop at mid with no bid floor (`shadow_book.py:398`,
  `fixed_basket.py:478`), deferred on a closed-market tick:

  | Expiry | Shadow | 3A | First time-stop tick | Cumulative (each book) |
  |---|---|---|---|---|
  | 2027-01-15 | 21 | 21 | Mon 2026-12-28 (12-25 is the holiday) | 21 |
  | 2027-02-19 | 5 | 5 | Fri 2027-01-29 | 26 |
  | 2027-03-19 | 7 | 7 | Fri 2027-02-26 | **33 (≥ 30)** |

  So both reach 30 on **~2027-02-26**, and the CIs render from 12-28 (n = 21 ≥ 8).
- *Real book, 5 resolutions.* Expected order on the frozen exits:

  | Position | Expiry | Mark multiple today (mid) | Expected close |
  |---|---|---|---|
  | PL #1 | 2027-01-15 | 0.002× | Time-stop triggers 12-28. Its mid is 0.015, so its bid is very likely below `min_close_bid` 0.05 (UNVERIFIED: the bid is not stored): **orphaned** (#527), then **expiry** at intrinsic, ~01-15/01-19 |
  | FLNC #6 | 2027-05-21 | 1.33× | time-stop ~2027-04-30 |
  | RDW #13 | 2027-05-21 | 1.13× | time-stop ~2027-04-30 |
  | TITN #7 | 2027-06-17 | 0.44× | time-stop ~2027-05-27 |
  | UUUU #20 | 2027-07-16 | 1.12× | time-stop ~2027-06-25 |
  | SMCI #16 | 2027-09-17 | 0.72× | time-stop ~2027-08-27 |

  The 5th resolution is **~2027-06-25**, or **~2027-05-27** if an entry made in the next weeks picks a June-2027
  expiry. Exit paths: PL's expiry plus the time-stops makes **2 distinct paths** by ~04-30, provided PL is in fact
  orphaned. If PL's bid clears 0.05 at 12-28, every early resolution is a time-stop and the 2nd path waits for a
  10× profit-take or another orphan, which could take much longer (see Q2).
- *Real book, 8 resolutions (if Q1 needs the real CI).* Two more fills must happen and resolve; the earliest an entry
  made today can resolve is ~mid-May 2027, and recent fills chose 7–10-month tenors. Realistically **Jul–Sep 2027**.
- *The kill rule's dry leg* (binds 2027-04-01 absent a real close with `realized_pnl > 0`) will almost certainly trip on
  04-01: the only real close before then is PL, a loss. That halts new real entries from 04-01. FLNC and RDW, if they
  close above entry on ~04-30, would release it. This does not stop the resolutions above (open positions are not
  force-closed), but it caps how many real positions exist to resolve by mid-2027.

## Condition (4): payoff shape vs the calibration venture profile

**The rule (operator, 2026-11-12, IMPLEMENTATION_PLAN dated note):**
> **(4)**, a shape test that can fail, over the resolved real positions (`state.convexity_realized_multiples`):
> (i) every realized multiple M ≥ 0, so no loss beyond the premium; (ii) median M ≤ 1; (iii) every close is one of the
> three §6a exits, and its M agrees with that rule; (iv) P(M ≥ 1) lies inside the two-sided 95% binomial interval
> around 0.23 (calibration v2's `live_10x` cell) for the observed N. Items (i)–(iii) are mechanics; (iv) is sanity,
> not significance.

The reference cell (`records/2026-11-03_calibration_v2_finding.md`, jumps / `live_10x`): mean M 1.13, median −0.04,
p99 10.7, P(M ≥ 1) 23%, P(loss) 59%. The §6a exits (PREREG_THEMATIC_CONVEXITY §6a): profit-take at ≥ 10× the entry
premium; time-stop at ≤ 21 calendar days to expiry; expiry at intrinsic.

**Today:** N = 0 resolved real positions. Nothing to evaluate. It becomes evaluable on the same date as (2)'s real
leg.

**What (iv) means at small N** (equal-tailed, each tail ≥ 2.5%, Binomial(N, 0.23)):

| N | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|
| #{M ≥ 1} accepted | 0–3 | 0–4 | 0–4 | 0–4 | 0–5 | 0–5 |

Zero winners stays inside the region until N = 15, so at small N (iv) fails only on **too many** positions at or
above break-even. (CC's reading of "the interval for the observed N"; the rule does not name the construction. See Q3.)

**Illustration only, not a measurement:** if the first five expected resolutions closed at today's mids, their
multiples would be 0.002 (PL), 1.33 (FLNC), 1.13 (RDW), 0.44 (TITN), 1.12 (UUUU). Then (i) and (iii) hold, (iv) holds
(3 of 5 ≥ 1, inside 0–3), and **(ii) fails** (median 1.12 > 1). Five months of theta will move these marks, and a
time-stop sells at the bid, not the mid, so this predicts nothing. It does show that 4A can fail on a book that is
doing well (the bearish puts are in the money), which is what "a test that can fail" admits. The operator may want
to know that before the read, not after (Q4).

**Definitions check:** the calibration's M is net exit value ÷ entry premium, net of round-trip cost, so it can sit
slightly below 0 (median −0.04). The journal's M is (premium + `realized_pnl`) ÷ premium, with no commissions, so it is
≥ 0 for any long-premium close. (i) is therefore a defined-risk and journal-integrity check, not a comparison with
the calibration.

## Condition (5): the remaining pre-T4 items

**The rule.** The 2026-06-03 text: "the remaining pre-T4 items are done (PR2c ✅, the correlation diagnostic ✅ +
basket-quality report ✅ … the §5b dashboard PR-A BUILT … the §5b file-structure refactor remains)". On 2026-11-12
(decision 2, "accept all") the operator adopted the draft's §3 mechanics rows as part of the frozen checklist; the
draft's §6 says "(5) becomes the §3 rows, each with its evidence pointer … and a state: OPEN, or PASS with the
record's path."

**The original list:** PR2c, the correlation diagnostic and the basket-quality report are done (merged 2026-06-05).
**The §5b file-structure refactor: UNVERIFIED.** No merged change records it as done; IMPLEMENTATION_PLAN still calls
it "the remaining §5b item" (Q5).

**Today on the live scoreboard:** `verdict: null`, `manual`, "deferred to operator".

### The §3 rows

"Evidence on file" means the row's pass rule appears to be met by the cited evidence. It is not a PASS: only the
operator marks one.

| Row | Pass rule (draft §3, adopted) | Status | Evidence | What remains |
|---|---|---|---|---|
| Exits proven end to end | each of profit-take, time-stop and expiry closed by the system on the paper account, the journal equal to the venue afterwards; #444 and #451 closed | **OPEN** | #451 CLOSED (2026-11-10). #444 **OPEN**: the orphan policy is in code (#527, merged 2026-11-19), and Alpaca's expiry policy is documented in its comments (2026-11-20), with three possible follow-ups. #466 **OPEN**: `scripts/drill_exit_paths.py` exists; the drill has never run. The real book has never closed a position. | The separate rehearsal paper account (the operator's act, pending since 11-18); run #466 there; decide #444's follow-ups and close it. The real book's first exits (PL ~12-28/01-15) add evidence but are not this row's rule. |
| Measured slippage | the one-contract live round trip under a hard `< $X` cap with the operator's go; fill vs mid recorded; a haircut applied to paper results | **OPEN** | #467 OPEN. Decision 6 (2026-11-12): the live smoke is deferred until arming is on the table. | The live smoke, at arming time, on the operator's go and cap. |
| Kill rule complete | the dry leg in code, with the conformance note | **Evidence on file** | #465 CLOSED; #487 and #489 merged 2026-11-12; PREREG_THEMATIC_CONVEXITY §6 conformance notes. Live: not tripped, drawdown 7.32% (halt 20%), dry since 2026-07-01, binds 2027-04-01. | The operator's mark. |
| Options approval level | single-leg long options allowed; multi-leg too if `vertical_for_over_cap` is on | **OPEN** | **UNVERIFIED:** the live account's level. (As CC recalls Alpaca's scheme, level 2 covers buying calls and puts and level 3 adds spreads; not checked here.) | The operator reads the live account's level, read-only. |
| Shared-account reserve exercised | one live buy shows the options-buying-power read and the $5,250 reserve applied | **OPEN** | `safety.shared_account_reserve_usd` 5250 in `config.json`; `_reserve_precheck` in code. Never exercised live. | The live smoke. |
| Foreign-quantity check exercised | one read against a contract held outside this journal returns that quantity and vetoes | **OPEN** | 0 `veto-foreign-quantity` rows ever in DEV's `convexity_eval`. The PROD rehearsal (12-05 record) did not exercise it: PROD ran DRY_RUN, so its AG never reached the venue. | Hold a contract outside the journal on the separate paper account and run one entry attempt against it. |
| Live notional ceiling set | `safety.live_max_order_notional` or env `LIVE_MAX_ORDER_NOTIONAL` set, and the close question decided | **OPEN** (half done) | The close question is decided: §3b (2026-11-12), opening orders only; #473 CLOSED. No value in `config.json`. The PROD `.env` read of 11-12 lists no ceiling (UNVERIFIED that it is absent: that read listed four flags and the key names only). | The operator sets the value. |
| Key names | `ALPACA_LIVE_KEY_ID`/`_SECRET_KEY` present; no legacy name | **Evidence on file** (re-read due) | 2026-11-12 operator read: the live pair only, no legacy names. 2026-12-05: PROD's `.env` restored byte for byte from the pre-rehearsal copy (sha256 match). | A names-only re-read at arming. #541 (the inert arming PR) changes which pair the deploy accepts. |
| Page path tested | a test page from PROD arrives and reads as PROD | **OPEN** (UNVERIFIED) | During the rehearsal PROD's pages were tagged `[PROD]` (STANDING_STATE). The 12-05 result record does not say a PROD page arrived. | The operator confirms a `[PROD]` page arrived during the rehearsal, or a test page is sent under the arming `.env`. |
| Layer scoreboard | context only, not a gate | **n/a** | #453 CLOSED (folded into PREREG_CHEAP_THEN_REPRICED). | — |

**Outside the rows but on the same path** (named so nothing is assumed): #541, the inert arming PR, is a draft; #557's
venue assumptions also wait on the separate paper account (12-05 record); #469 (capital ladder) is deferred; and
"this dashboard" does not yet read 2B, 4A or the §3 rows (draft §6).

**When (5) can pass:** the paper-account rows need about 2–4 weeks once the operator creates the account and its
Pushover token: the drill, the foreign-quantity read, #463 and #557's checks run as out-of-band scripts and touch no
stamp, so the 12-07 → 12-18 freeze does not hold them. The operator-only rows (approval level, ceiling value, page
confirmation) take a day each. The live-smoke rows are last by design. None of this is the bottleneck: (2) is.

## The shared live account

The live Alpaca account is shared with **alpha_options and Finance**, not Real Options (PREREG_REAL_MONEY_BROKER §3a,
2026-10-03; finance#947): one buying-power pool, positions netted per OCC contract across the account. That is why the
reserve ($5,250 = alpha_options' declared max risk) and the foreign-quantity rows exist. Real Options shares only
PROD's **host** (the `trading-bot` service), not the account or its keys.

## Open questions for the operator

1. **Q1. Does "the p95 and bootstrap CI rendering for all three books" require the real book's CI to show?** The
   dashboard suppresses CIs below n = 8 by design (`MIN_CI_N`), so at 5 resolved real positions the real CI reads
   "small-n (<8) — CI suppressed". Readings: (a) the suppressed-with-flag state counts as rendering (T4 earliest ~late
   May–June 2027); (b) the real CI must show, i.e. ≥ 8 real resolutions (~Jul–Sep 2027); (c) lower `MIN_CI_N` for
   the real book (a display change, but the reason for the floor was that a small-n bootstrap "reads deceptively
   tight"). CC's view: (a) matches "plumbing, not significance", but it is the operator's call.
2. **Q2. Does an orphaned time-stop that ends at expiry count as the "expiry" exit path?** PL #1 is the likely first
   case. If it does not, the 2nd exit path may need a 10× profit-take, which could push (2) far out.
3. **Q3. The construction of 4A(iv)'s interval.** This read uses the equal-tailed acceptance region of
   Binomial(N, 0.23) for #{M ≥ 1}. A different construction (e.g. a Clopper–Pearson interval on the observed rate
   containing 0.23) gives different boundaries at N = 5–8. Pinning it before the first read keeps it pre-registered.
4. **Q4. 4A(ii) can fail on a winning book.** At today's marks the median of the first five would be 1.12. If (ii)
   fails because puts paid, does that block T4 as written, or does the operator want to restate the intent before
   any real position resolves? Any change now is still blind (N = 0); after the first resolutions it would not be.
5. **Q5. The §5b file-structure refactor** (in condition 5's original text): is it still required, done, or dropped?
6. **Q6. The separate rehearsal paper account and its Pushover token.** Three §3 rows, #463 and #557's checks wait on
   it.
7. **Q7. A follow-up to make the scoreboard read 2B, 4A and the §3 rows** (and to stop the web API from dropping the
   resolved counts behind "deferred to operator")? It would only render, never adjudicate.
