# 2026-12-22 — Strategy review: how this strategy makes money, where each book stands, and what was decided (decision)

**Status: DECIDED 2026-12-22 (US-Eastern; operator word "Sure, let's follow your recommendations", on draft PR #590): all six recommendations
adopted as written.** The word answered the session lead's question "record all six as your decisions on #590". It was
relayed to CC through the session lead; this record did not hear it directly. Drafted the same day as
`records/2026-12-22_strategy_review_DRAFT.md` and renamed to `_decision` on the word (precedent: #589, the §10.12 look).

The operator asked "how do we make money with the strategy" and approved a strategy review drafted as a record. This
record **brings forward** the posture review dated D = 2027-03-02 (PREREG_THEMATIC_CONVEXITY §6 amendment
2026-07-02). Under Decision 5 the posture review is held as one combined review at Mon 2027-03-01, or at the halt trip
if that comes first.

**What the decisions change:** dated text notes only:
- PREREG_THEMATIC_CONVEXITY §6, "Strategy-review decisions" (Decisions 1, 4 and 5);
- §6a, "Payoff-cap reading note" (Decision 6);
- STANDING_STATE (rulings in force and the docket).

**What they do not change:** no code, config, prompt, gate, threshold, frozen number or stamp. `frame_version` and
`model_mix` do not move, so nothing is record-segmenting. #576 stays as drafted, for 01-04.

**The six decisions:**
1. **Halt:** let it trip; a re-anchor needs a 10× close in some book; the review falls at the next Monday boundary
   after a trip.
2. **Backfill:** #576 as chosen, no faster; revisit after 02-26.
3. **Council:** role unchanged.
4. **Stand-down rule:** adopted.
5. **Posture review:** combined review at 03-01, or at the trip.
6. **Capped puts:** D, with A vs B routed to calibration v3's put cell, which is to be frozen by the operator's
   separate word.

**Data:** DEV's live DB opened read-only (`?mode=ro`), latest run #2503 (L2, 2026-12-21 21:30 UTC); the marks are that
L2's, on the **indicative** feed. Spot and contract IV for the decay estimate come from the nightly term record
(`data/cache/iv_term_snapshot/`, 2026-12-21 ~20:49 UTC), read only. No broker or LLM call, no council re-run, no
backtest (guardrail 6). The code for every table is in the appendix. There is no `scripts/analysis/` directory, so the
queries are in the appendix rather than in the repo.

---

## Summary (plain language)

**How this strategy makes money.** We buy cheap, long-dated, far out-of-the-money options. Most of them expire
worthless. The money is made by the few that go up roughly tenfold: the rules sell a winner at 10× its cost. **One
10× winner pays for about nine total losses.** So the book breaks even when about **1 position in 10** reaches 10×
and the rest salvage little. It makes money only when tenbaggers come more often than that, or when many positions
end at 2–4×. Without any tenbaggers, the arithmetic needs about one position in three to end at 3× just to break even.

**Where each book stands (marks at 2026-12-21; nothing has ever closed in any book):**

| Book | What it is | Open | Cost | Marked | P&L | Best | ≥ 10× |
|---|---|---|---|---|---|---|---|
| **Real** (paper) | council + backfill, gate on, frozen caps | 6 | $5,010 | $3,576 | **−29%** | 1.09× | 0 |
| **Shadow** | gate on, no council, every candidate name | 43 | $35,732 | $26,432 | **−26%** | 4.20× | 0 |
| **3A** | gate **off**, otherwise the shadow book | 43 | $35,843 | $26,911 | **−25%** | 4.20× | 0 |
| **3B** | gate off, whole basket, calls only, equal weight | 41 | $35,644 | $10,100 | **−72%** | 5.19× | 0 |

(The delisted ATKR and IRDM are left out: they have been unmarked since delisting, #586.)

**What the data says:**
1. **No position in any book is anywhere near 10×.** The best is 5.2× (NTSK in 3B), and only one of the 133 marked
   positions across the four books is at or above 5×. The break-even line needs about one in ten at 10×. Today's marks are not that.
2. **The cheapness gate is not choosing anything.** The gate-on shadow book and the gate-off 3A book hold the **same
   45 name-directions, 42 of them in the identical contract.** The gate passed 99.4% of its nightly reads in December
   (85% in June). Every name it rejected was also too expensive for the $1,000 per-name cap, so it would not have been
   bought anyway. The gate is the claimed edge, and today it cannot be measured, because it is not selecting.
3. **The council admits nothing.** There have been 6 MODERATE verdicts ever and none since 2026-11-03. Since run
   2000 the verdicts were 217 LOW and 107 NEUTRAL; the §10.12 probe found 0 of 545 repeats at the floor. Four of
   the six real positions came through the backfill (TITN, RDW, SMCI, UUUU); two came on MODERATE verdicts (PL,
   FLNC). Within the same direction, shadow names the council rated LOW have done no better than names it rated
   NEUTRAL.
4. **The real book will very likely halt in Q1 2027, whatever we decide about pace.** The drawdown leg is at
   **14.3%** of the $10,000 book; the halt is at 20%, **$566 away**. Time decay on the open positions is about
   **$450–$560 a month** at today's prices. On decay alone the halt trips around **2027-01-27** (range: mid-January to late
   February 2027), sooner if prices move against us. The dry leg binds **2027-04-01**. No real position can close above cost
   before then: the three puts cannot reach 10× at all, the calls need their stocks to roughly triple, and the first
   time-stops are 2027-04-30.
5. **Many positions cannot reach the 10× profit-take at all.** A long put is worth at most its strike (the stock
   stops at zero), so its best possible multiple is strike ÷ premium.
   - All three real puts are capped below 10×: FLNC 5.0×, RDW 6.3×, UUUU 5.3×. They are **58% of the real book's
     cost ($2,890 of $5,010)**.
   - 11 of the shadow book's 18 puts are capped below 10× too, and CCJ sits at exactly 10.0×, which needs the stock
     at zero.
   - These positions can only leave by the 21-day time-stop or at expiry, so the "a few pay many-fold" arithmetic
     does not apply to them. Their best realistic outcome is 2–3×.
   - The calls are not bounded, and no debit verticals are open.

**The first resolved evidence comes on Mon 2026-12-28, not 01-15.** That day the null books' January positions (19 in
the shadow book, 19 in 3A, 25 in 3B) close at the 21-day time-stop, at the mark. Real PL has no sellable bid, so it is
left open and settles at expiry on 01-15.

**The decisions (DECIDED 2026-12-22: each recommendation adopted as written):**

| # | Decision | When | Decided (the recommendation, adopted) |
|---|---|---|---|
| 1 | **What happens when the 20% halt trips** | **Now** (before it trips) | Let it trip as written. Say now that a re-anchor needs evidence of the tail (a 10× close in some book), not the calendar and not a decay-driven trip. Hold the review at the next Monday boundary after the trip. |
| 2 | **Backfill pace beyond #576** | **Now:** no change. After the 02-26 batch: revisit | Let #576 land on 01-04 as already chosen (ceiling 8, 1 a week). Do not go faster now: more entries spend the $566 faster and cannot bring any evidence date forward. |
| 3 | **The council's role** | After the January–February batches; no change now | Keep "must be convinced". Do not move to veto-only, and do not add a new lower-floor sleeve: the backfill already is that sleeve. A veto-only real book would be roughly the shadow book, which is already measured at no cost. |
| 4 | **What would justify stopping** | **Now** (pre-stated, before the evidence) | Adopt one stand-down standard, read at the review: the real book has tripped, the shadow book has ≥ 30 resolved positions, no position in any book has closed at ≥ 10×, and the shadow book's resolved positions return under 1.0× pooled. If all four hold, the recommendation at that review is to stand down new real entries. The null books keep running. |
| 5 | **The 2027-03-02 posture review** | Now | Hold one combined review at the **Mon 2027-03-01 boundary**, or at the trip if that comes first. As worded, the D = 03-02 trigger fires only if the real book has never had an entry, so it will not fire by itself. |
| 6 | **Payoff cap: contracts that cannot reach the profit-take** | **Now:** route it, and settle it before the 12-28 put results can sway it | **D: leave as is for now.** Do not add an eligibility rule, lower the profit-take or ban puts yet. Score bounded positions as their own class (read-time only), and settle A vs B in calibration v3's put cell (#460 / draft #476), **to be frozen by the operator's separate word** (intended before 12-28). Cost: the real book keeps taking puts worth 2–5× at best. But rule A would have refused 6 of the 8 shadow puts now above cost, the only segment that has held value. |

**Doing nothing until January.** No entry is possible before 01-04 anyway (the backfill is off). The January batch
in the comparison books **resolves on Mon 12-28, not 01-15**, because the null books close at the 21-day time-stop
at the mark. Its realized numbers will be close to today's marks (about 0.48× pooled in the shadow book), so waiting
adds little new information. Decisions 1, 4, 5 and 6 were stated on 12-22, before that batch lands. Decisions 2 and 3 can
wait for 02-26, when the shadow and 3A books reach ≥ 30 resolved positions each.

**What real money needs:** unchanged. T4 needs ≥ 5 resolved real positions across ≥ 2 exit paths; at the earliest
that is about 2027-06-25. Nothing here brings it sooner.

---

## 1. What each book is (so the comparison is described correctly)

| Book | Table | Selects names by | Cheapness gate | Direction | Sizing and caps | Fills and exits |
|---|---|---|---|---|---|---|
| **Real** | `convexity_positions` | the council: a MODERATE-or-higher verdict that meets the tri-criteria, or the ranked **backfill** (non-floor proposals at LOW or higher, structural; at most 1 a week, only while the book is idle) | **ON** (§4: IV/RV ≤ 1.2, skew ≤ 10 vol pts, fail-closed) | the council's | frozen §5: $1,000 per name, $2,000 per cluster, 10% book, 15 slots, flat-by-slots | the paper account's book (limit orders with carries); §6a exits on the real monitor; an unsellable time-stop is orphaned (§3c) |
| **Shadow** | `shadow_positions` | **no council**: every name in the candidate union (hand-seeds plus active sentinels) each L1 | **ON** | the sentinel's | $1,000 per name; book, cluster and slot caps **relieved** (FBN §4 addenda 2026-07-02: book fraction 1.0, no cluster cap, 100 slots) | simulated fill at the chain mid; §6a exits at the mark; time-stop books at the mark |
| **3A** (`union_nogate`) | `fixed_basket_positions` | the same union as the shadow book | **OFF** | the sentinel's | same as the shadow book | same as the shadow book |
| **3B** (`basket_nogate`) | `fixed_basket_positions` | the **whole curated basket**, weekly at the L0 | **OFF** | from price motion (every open 3B position is a call) | equal weight per name, no book or cluster truncation | same exit rules at the mark |

The clean contrasts the null hierarchy was built for (PREREG_FIXED_BASKET_NULL §2):
- **gate value = shadow − 3A** (only the gate differs);
- **council value = real − shadow** (only selection differs, though since 2026-07-02 the caps differ too);
- **real − 3B** is the bundled, end-to-end read.

A note on labels: 3A is not a "sentinel book". It is the gate-off twin of the shadow book. 42 of its 43 marked
positions came from sentinels and 1 (FCX) from a hand-seed. Leaving FCX out gives 42 positions, cost $34,989 and marks
$26,899 (−23%).

## 2. The books in numbers (marks at L2 #2503, 2026-12-21 21:30 UTC)

Multiple = mark × 100 ÷ entry premium per contract. "Marked" = mark × contracts × 100. ATKR and IRDM are excluded
everywhere (stale marks since 10-19 and 12-17; #586). Their cost: shadow $1,812, 3A $1,812, 3B $1,351.

### 2a. Distribution

| Book | n | Cost | Marked | P&L | > cost | ≥ 2× | ≥ 5× | ≥ 10× | ≤ 0.1× | Median | Best |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Real | 6 | $5,010 | $3,576 | −29% | 1 | 0 | 0 | 0 | 1 | 0.87× | 1.09× (UUUU) |
| Shadow | 43 | $35,732 | $26,432 | −26% | 10 | 5 | 0 | 0 | 16 | 0.31× | 4.20× (NTSK) |
| 3A | 43 | $35,843 | $26,911 | −25% | 11 | 5 | 0 | 0 | 16 | 0.31× | 4.20× (NTSK) |
| 3B | 41 | $35,644 | $10,100 | −72% | 2 | 1 | 1 | 0 | 26 | 0.03× | 5.19× (NTSK) |

Shadow positions at ≥ 2×: NTSK call 4.20×, FRO call 4.13×, SMR put 2.92×, NNE put 2.60×, CC put 2.22×.

The **pooled** figures (−26%) look much better than the **median** (0.31×) because a few winners carry them. That
is the shape the strategy expects. The question is whether the winners get big enough.

### 2b. By direction

| Book | Puts (bearish): n, P&L, median | Calls (bullish): n, P&L, median |
|---|---|---|
| Real | 3, **−4%**, 0.97× | 3, **−62%**, 0.27× (PL ~0) |
| Shadow | 18, **+10%**, 0.87× | 25, **−51%**, 0.04× |
| 3A | 18, **+12%**, 0.99× | 25, **−51%**, 0.04× |
| 3B | none | 41, **−72%**, 0.03× |

In every book the puts have held value and the calls have not. This is one market regime (June–December 2026 in
these themes). It is not evidence that bearish theses are better.

### 2c. By entry month

| Entry month | Real | Shadow | 3A | 3B |
|---|---|---|---|---|
| 2026-06 | – | 7, −70% | 7, −70% | 27, −96% |
| 2026-07 | 1 (PL), −100% | 24, −17% | 24, −15% | 1, −78% |
| 2026-08 | – | 5, −61% | 5, −64% | 4, −71% |
| 2026-09 | – | 4, −44% | 4, −44% | 4, −63% |
| 2026-10 | – | 2, +151% | 2, +151% | 2, +218% |
| 2026-11 | 4, −25% | 1, −51% | 1, −51% | 3, −32% |
| 2026-12 | 1 (UUUU), +9% | – | – | – |

The real book (mostly November entries) and the comparison books (mostly June–July entries) are **different
cohorts**. "Real −29% vs shadow −26%" is not a council measurement.

### 2d. The real book's names in the comparison books

**No comparison book holds any of the six real contracts.** Where they hold the same name, it is a different strike,
expiry and entry date, and sometimes the opposite direction:

| Real position | Real: entry → mark (multiple) | Shadow / 3A | 3B |
|---|---|---|---|
| PL call Jan-27 C40, 07-01 | 6.90 → 0.01 (0.00×) | call Jan-27 C38, 06-10: 8.30 → 0.09 (0.01×) | call Jan-27 C39, 06-10: 0.01× |
| FLNC put May-27 P5, 11-04 | 1.00 → 0.835 (0.83×) | **call** Jan-27 C27, 06-10: 0.01× | call Jan-27 C29: 0.00× |
| TITN call Jun-27 C30, 11-04 | 2.60 → 0.71 (0.27×) | call Mar-27 C25, 08-24: 1.40 → 0.665 (0.47×) | same contract, 08-23: 1.70 → 0.665 (0.39×) |
| RDW put May-27 P6, 11-13 | 0.95 → 0.92 (0.97×) | put Jan-27 P8, 07-06: 1.48 → 1.325 (0.90×) | **call** Jan-27 C20: 0.00× |
| SMCI call Sep-27 C30, 11-23 | 6.50 → 5.825 (0.90×) | **put** Jan-27 P35, 06-03: 5.80 → 8.425 (1.45×) | call Jan-27 C52: 0.00× |
| UUUU put Jul-27 P5, 12-02 | 0.94 → 1.025 (1.09×) | **call** Jan-27 C17, 07-02: 0.00× | call Jan-27 C18: 0.01× |

## 3. The gate: can we tell gate-pass from no-gate?

**Not from these books, and the reason is itself a finding.**

- **Shadow vs 3A:** both hold the same 45 name-directions (43 marked plus ATKR and IRDM), and 42 share the identical
  contract. The other three (CDE, UROY, VIAV) are the same names, which 3A bought 1–17 days earlier on nights the
  gate read "not cheap". Over its life the shadow book logged 69 `not_cheap` attempts (`null_book_attempts`). The
  names that were never bought by the shadow book, ETN, GEV, NVDA, PWR and VRT bullish, were never bought by 3A
  either: all 356 of 3A's attempts on them ended in `sizing` (one contract cost $1,038–$9,995, over the $1,000 cap).
  **So shadow − 3A ≡ 0 by construction.** The gate delayed three entries and changed nothing else.
- **Pass rate:** in the nightly sweep (`gate_dualread`, indicative feed, structured reads), the share read "cheap" was
  85.4% in June, 88.7% in July, 94.4% in August, 96.5% in September, 97.5% in October, 96.5% in November and **99.4%
  in December**. `records/2026-11-13_gate_pass_reasons.md` explains the rise: the gate's ratio fell, so more names
  read cheap.
- **Within 3B** (gate off, calls), splitting by the name's nightly gate read nearest entry (± 7 days):
  - read cheap: 27 positions, −84%, median 0.02×;
  - read not cheap: 3 positions, −90%;
  - no read: 11 positions, −35% (NTSK 5.19× is among them).

  Three gate-fails cannot carry a comparison.
- **What this means.** PREREG_FIXED_BASKET_NULL calls the gate contrast "the doc's strongest claim". In this
  universe it is degenerate: the gate passes almost every name that the cap allows. Whatever the books earn, it cannot
  be credited to cheapness. The lever already queued is **#457, gate graduation** (rank names by cheapness against
  their own history, so the gate selects). It is due at the first #455 outcome read, about **2027-01-17**
  (STANDING_STATE, the 11-18 ruling). That read matters most for profit, and it is not a decision for today.

## 4. The council: do its verdicts carry information?

Forward record only. No re-run, no replay.

- **Above-floor verdicts:** 6 MODERATE ever, none HIGH or EXTREME, none since run #1918 (FLNC, 2026-11-03).

  | Verdict | What followed |
  |---|---|
  | RKLB call, 06-09 | before the seam fix; no contract on record |
  | PL call, 07-01 | bought; now ~0.00× |
  | PL call, 07-10 | a repeat; not traded |
  | HL call, 10-26 | cancelled unfilled; the approved Jun-27 C17 (limit 1.76) has a mid of ~0.60 today, **~0.34×** |
  | AG call, 10-29 | cancelled unfilled; the approved Jun-27 C20 (limit 1.48) has a mid of ~0.375, **~0.25×** |
  | FLNC put, 11-03 | bought; 0.83× |

  Of the four with a contract, none is above cost. Four is far too few to say anything.
- **Since run 2000:** 217 LOW, 107 NEUTRAL, 0 at the floor. Over 545 repeats the §10.12 probe found none at the floor
  and 100% agreement on `include` (Read 2). The verdicts are **stable and low**. The council is not flipping a coin at
  the margin; it consistently declines to endorse these names.
- **LOW vs NEUTRAL, measured on the shadow book.** Each shadow position is grouped by the council's verdict on the
  same symbol and direction nearest its entry (within 30 days):

  | Group | n | Pooled marks/cost | Median | > cost |
  |---|---|---|---|---|
  | LOW (mild endorsement) | 20 | 0.68× | 0.09× | 3 |
  | NEUTRAL (abstain) | 22 | 0.82× | 0.45× | 7 |
  | Calls, LOW | 15 | 0.43× | 0.04× | 1 |
  | Calls, NEUTRAL | 9 | 0.60× | 0.04× | 1 |
  | Puts, LOW | 5 | 1.40× | 0.84× | 2 |
  | Puts, NEUTRAL | 13 | 0.97× | 0.90× | 6 |

  The overall gap is direction: NEUTRAL is mostly puts, and puts did better. Within each direction the two groups
  differ by noise at these sizes. **On today's record, a LOW verdict carries no measurable information over a NEUTRAL
  one.** That is not the same as "the council is worthless". At its floor it has said almost nothing to measure.
- **Brier and contribution scoring** exist (`council/scoring.py`, dashboard "Drivers"). They score only at a close.
  No real position has closed, so n = 0.
- **Not measurable while the council admits nothing:**
  - whether a MODERATE-or-higher verdict picks winners;
  - the council-marginal read (real − shadow), which also needs matched cohorts;
  - the held-read scoring (§10.13), which needs 20 closes with 3 reads each.

## 5. Break-even arithmetic under the frozen exits

The frozen exits (§6a):
- **profit-take** when the mark reaches ≥ 10× (a sellable bid is needed; from 01-04 on the OPRA feed, #584);
- **time-stop** at ≤ 21 calendar days to expiry, sold at the bid;
- **expiry** at intrinsic value.

So a position ends at about 10× (taken), at whatever the time-stop salvages (usually 0–0.2× for a far-OTM loser), or
at its intrinsic value.

**Break-even condition:** the premium-weighted average multiple = 1.0×. With equal-sized positions, the share *p* of
positions that must hit 10× when the others salvage *s* is **p = (1 − s) ÷ (10 − s)**:
- s = 0 → 10.0%
- s = 0.1× → 9.1%
- s = 0.2× → 8.2%

The calibration's model break-even (PREREG_CONVEXITY_CALIBRATION, hold-the-tail at the live cell) was p* = 19% on
its own definition of a "hit". That is a model, not a forward result.

**Three scenarios for a 10-position book** (≈ $835 a position, ≈ $8,350 at risk; frozen exits; no new frozen number):

| Scenario | Outcomes | Book multiple | Book P&L |
|---|---|---|---|
| A, the design working | 1 at 10×, 1 at 2×, 8 at 0.05× | 1.24× | **+$2,000** |
| B, no tenbagger, some decent winners | 2 at 3×, 2 at 1×, 6 at 0.1× | 0.86× | **−$1,170** |
| C, two tenbaggers | 2 at 10×, 8 at 0.1× | 2.08× | **+$9,020** |

Winners of 2–4× do not rescue the book on their own: each 3× winner pays for only two total losses.

**Where the books sit against this today** (at marks; nothing resolved):

| Book | Pooled multiple | Positions at ≥ 10× | What would bring it to break-even |
|---|---|---|---|
| Real | 0.71× | 0 | one 10× winner (≈ +$7,500 on a ≈ $835 position) would put it roughly +$4,500 to +$6,000 |
| Shadow | 0.74× | 0 | about 1–2 tenbaggers among the 24 positions that expire after January |
| 3A | 0.75× | 0 | the same |
| 3B | 0.28× | 0 | 3B's January batch (25 positions, −95%) is effectively lost |

**A structural limit in the bearish half.** A put's value cannot exceed its strike, so its best possible multiple
is strike ÷ entry premium.
- **All three real puts are capped below 10×:** FLNC 5.0×, RDW 6.3×, UUUU 5.3×, and only if the stock goes to zero.
  A realistic good outcome is 2–3×.
- In the shadow and 3A books, 11 of 18 puts have ceilings under 10× (median ceiling 8.1× and 7.0×).
- So **$2,890 of the real book's $5,010 (58%) cannot produce the outcome the break-even arithmetic depends on.** It
  can still help through 2–3× outcomes.

The full table and the decision are in §8, Decision 6.

**Time decay on the real book (estimate).** Black-Scholes at the latest term-record spot and each contract's own
IV, with spot and IV held fixed, r = 4%, no dividends. PL is excluded (no IV; its mark is 0.01). Decay over the next
30 / 60 / 90 days:

| Position | 30 d | 60 d | 90 d |
|---|---|---|---|
| FLNC put | $137 | $292 | $471 |
| RDW put | $128 | $275 | $450 |
| UUUU put | $90 | $190 | $302 |
| TITN call | $59 | $116 | $168 |
| SMCI call | $42 | $86 | $134 |
| **Book** | **$456** | **$959** | **$1,525** |

So decay runs about **$456 a month now, rising to about $560 a month by the third month**, or 4.6–5.7% of the
$10,000 book a month.

**When the 20% halt would trip on decay alone.**
- The drawdown leg is $1,434 (14.3%) of the $2,000 halt. $566 remains.
- With spot and IV flat, decay uses that up in about **37 days, around 2027-01-27**.
- The honest range is **mid-January to late February 2027**. The book moved −$245 in one session (12-18 → 12-21), so
  price moves can bring it forward to any day, or push it back.
- Each new backfill entry adds roughly $40–$140 a month of decay, plus an immediate half-spread loss at entry, and
  brings the date forward by days.

## 6. What resolves when (through June 2027)

The time-stop date is the first trading day with ≤ 21 days to expiry. The null books close at the mark on that day.
The real book sells at the bid if one is sellable; otherwise the position is orphaned and runs to expiry.

| Time-stop | Real | Shadow | 3A | 3B |
|---|---|---|---|---|
| **Mon 2026-12-28** (Jan-15 expiry) | PL: bid 0 < 0.05, so orphaned; expires 01-15 at intrinsic ≈ 0 (−$690) | 19 (+ ATKR, IRDM unmarked): $16,056, marks −52%, 3 above cost (NNE 2.6×, CC 2.2×, SMCI put 1.45×), 13 at ≤ 0.1× | 19: same names; 17 identical contracts; 4 above cost | 25 (+ ATKR, IRDM): $21,684, marks −95% |
| 2027-01-29 (Feb-19) | – | 5: FRO 4.13×, SMR 2.92× among them | 5 (same) | – |
| 2027-02-26 (Mar-19) | – | 7 | 7 | 5 |
| 2027-03-29 (Apr-16) | – | 1 (STUB) | 2 | 2 |
| 2027-04-30 (May-21) | **FLNC, RDW** | 2 | 2 | 3 |
| 2027-05-27 (Jun-17) | **TITN** | 7 | 6 | 6 (NTSK 5.19× among them) |
| 2027-06-25 (Jul-16) | **UUUU** (the 5th real resolution) | – | – | – |
| Later | SMCI (Sep-27) | 2 | 2 | 0 |

**Cumulative resolved, excluding the delisted names:**
- shadow: 19 after 12-28, 24 after 01-29, **31 after 02-26**;
- 3A: the same timing;
- real: 1 after 01-15 and **5 after 06-25**.

*Pointer (2026-12-25, added; the text above is unchanged):* the operator decided on #586 that corporate-action
settlements count as resolved for the stand-down rule. With the two delisted-name rows (ATKR, IRDM, both 0×) the
shadow book reads 33 after 02-26, not 31; the crossing date is unchanged. See PREREG_THEMATIC_CONVEXITY §6 (dated
note 2026-12-25 under Decision 4) and `records/2026-12-25_corporate_action_settlement.md`.

So T4's null-book legs (≥ 30 each) are met around 02-26, and its real leg (≥ 5 across ≥ 2 exit paths) around 06-25.

**What each batch can and cannot tell us:**
- **12-28 / 01-15.**
  - **Can:** turn marks into the first realized multiples; test the time-stop in the null books and the orphan →
    expiry path in the real book.
  - **Cannot:** say anything new about the tail. The batch is the June–July cohort, shorter-dated (6–7 months), from
    one regime. Its realized numbers will be close to today's marks. Shadow and 3A are **one sample, not two**, and 3B's
    January batch shares 18 of its 25 names with them (often in the opposite direction).
- **01-29 and 02-26.** These are the first batches with live winners (FRO, SMR). They lift the shadow and 3A books to
  ≥ 30 resolved each. That is still one regime, and any directional claim between two books needs the read layer's floor (n ≥ 10
  resolved in each, across ≥ 3 clusters), with the p95 read on a bootstrap CI.
- **04-30 → 06-25.** The real book's own resolutions: 5 positions, counts only (no CI before n = 8). Three of them
  are puts capped under 10×.
- **On every date:** marks are indicative mids. The indicative feed is a known different price from OPRA: in the
  12-17 drill, the indicative bid was 5× off the OPRA bid (#583). From 01-04 the real book's exits read OPRA (#584), while
  the null books still book at the indicative mark. **A null-book time-stop at the mark overstates what a sale at the
  bid would realize.**

## 7. Known limits

- **Marks are unrealized** and indicative. Nothing has closed in any book.
- **One regime.** Every cohort was entered June–December 2026 and shares the same market. The put/call split in §2b
  is a regime effect until proven otherwise.
- **Multiple comparisons.** This record cuts the books by month, direction, verdict and gate read. Any single cut
  showing a difference is expected by chance. No cut here is used as a rule.
- **Not independent.** Shadow and 3A are the same positions; 3B overlaps them; names sit in correlated clusters.
- **Not a backtest.** No historical replay, and the council was not re-run (guardrail 6). The decay figures come from
  a model with spot and IV held fixed.
- **Small n.** The real book has 6 positions, and the council has 4 MODERATE verdicts with a contract.

---

## 8. Options for the operator

Two notes apply to everything below:
- **Record boundaries.** A change that moves `frame_version`, a prompt hash or `model_mix` lands only on a first-Monday
  boundary (#470): **Mon 2027-01-04**, **02-01** or **03-01**. #576 and #584 are already staged for 01-04.
- **What is frozen.** The conviction floor (MODERATE), the tri-criteria and the prompts are frozen
  (PREREG_COUNCIL_GATE_SEPARATION §7, §10.11). Rewording a prompt so that verdicts pass is not acceptable under any
  option.

### Decision 1: the drawdown halt (decided now)

**What a trip does (§6 and the 11-12 conformance notes):**
- it halts new real-book entries and the council;
- open positions keep their exits and are never force-closed;
- the null books keep booking, and the L0 keeps scanning;
- `KILL` still halts everything.

**Release paths already worded:**
- a real close above cost;
- a mark recovery below 20%;
- a dated operator re-anchor (`drawdown_reanchored_on`, which moves `frame_version`, so it lands on a Monday boundary
  unless the operator rules it off-cycle).

| Option | What changes in the record | Buys | Costs | How we would know it worked |
|---|---|---|---|---|
| **1a. Let it trip; decide at the trip** | nothing now | nothing to write today | the review is made cold, after the evidence, which is the HARKing risk the project guards against | – |
| **1b. Let it trip; pre-state the review now (CHOSEN)** | a dated note under PREREG_THEMATIC_CONVEXITY §6 (records only, no stamp, not record-segmenting) | the trip works as the designed stop; the re-anchor test is fixed before the outcome is known | none in money; the book stays halted until evidence or a recovery | a re-anchor, if any, cites a 10× close; none happens on decay alone |
| 1c. Pre-authorize a re-anchor at the next boundary after a trip | a dated `drawdown_reanchored_on` write; `frame_version` move | keeps entries flowing | another $2,000 of loss budget per re-anchor, with no new evidence; it turns the halt into a speed bump | – |
| 1d. Change 20% | a frozen §6 number | – | not allowed: "never to rescue a specific position" | – |

**Decided 2026-12-22: 1b** (the recommendation). **Considered, not taken:** 1a, 1c, 1d. The pre-stated text (now in PREREG_THEMATIC_CONVEXITY §6):
- the review falls at the first Monday boundary after a trip;
- it re-anchors the drawdown leg only if some book has closed a position at the ≥ 10× profit-take;
- a decay-driven trip with no such close leaves the real book halted while the null books keep measuring.

Why: the arithmetic in §5 depends on exactly that event, and nothing else is evidence the design pays. The **dry
leg** binds 2027-04-01 in any case, because no real close above cost is reachable before then. Fold it into the same
review rather than re-anchoring it separately.

### Decision 2: backfill pace and ceiling beyond #576 (decided now: no change)

#576 is the operator's choice of 12-08/09 (option B). From 01-04 it raises the trigger ceiling from 5 to 8 committed
slots and keeps 1 entry a week. It turns off once 9 are held.

| Option | Record | Buys | Costs | Would know |
|---|---|---|---|---|
| **2a. #576 as chosen (CHOSEN)** | already drafted: PREREG §5 amendment 2026-12-09, `frame-47b9101d0e23` at 01-04 | up to about 4 entries before the halt likely trips | ≈ $835 premium each, plus $40–$140 a month of decay each | entries resolve from mid-May 2027 |
| 2b. `per_week` 2 and a ceiling of 12–14 (up to the frozen 15 slots) | another §5 amendment and `frame_version` move: 02-01 at the earliest | more shots | the **10% book cap binds first, at about 12 positions** ($5,010 committed + 6 × $835). It spends the $566 to the halt sooner, so it mainly brings the halt forward. It moves no evidence date: nothing entered now resolves before mid-May | – |
| 2c. Withdraw #576 | close the draft | slower decay | the book stays at 6 | – |

**Decided 2026-12-22: 2a** (the recommendation). **Considered, not taken:** 2b, 2c. **Revisit pace only at the post-02-26 review**, and only if Decision 1's tail test has been met.
More entries do not create evidence faster: a 6–12-month position resolves on its own clock. While the halt is
$566 away, they mostly bring the halt forward.

### Decision 3: the council's role (no change now; revisit after the January–February batches)

| Option | Record | Buys | Costs | Would know |
|---|---|---|---|---|
| **3a. Must be convinced (today; CHOSEN)** | none | keeps the one forward test of council judgment clean | few entries; the backfill supplies them | a MODERATE+ cohort resolves vs the shadow book |
| 3b. Veto-only on gate-passing names (enter unless the council says fad or NEUTRAL) | a PREREG_THEMATIC_CONVEXITY §2 and §5 amendment plus an entry-path change; `frame_version` and `model_mix` move; 02-01 at the earliest | many more entries (25 expressible, 18 under the cap on the 12-20 probe) | the real book becomes roughly the shadow book: −26% at marks, no position at ≥ 5×, and the gate is not selecting. That costs real paper P&L to measure what the shadow book measures for free. It also runs into the halt within weeks | real − shadow ≈ 0 |
| 3c. A labelled lower-floor sleeve | a new origin; `frame_version` move | – | it **already exists**: the backfill is the labelled LOW+/structural sleeve (`origin = backfill`, scored apart, with a pre-stated stop) | – |

**Decided 2026-12-22: 3a** (the recommendation). **Considered, not taken:** 3b, 3c. Revisit after the January–February batches. On today's record the verdicts carry no measurable information either way (LOW ≈ NEUTRAL
within direction). Loosening the council would therefore not add a better selector. It would add the shadow book's
results to the real book. The second floor-drought look (§10.11a) is pinned for about 01-05 and should be read as
"upstream", like the first: the slate is thin and the verdicts are stable at LOW (§10.12). Re-open the role question
only once a MODERATE+ cohort or the #457 gate read gives a selector worth trusting.

### Decision 4: what would justify stopping (decided now, pre-stated)

The graveyard's standard is a rule fixed before the evidence, read mechanically, with "null ≈ signal" as a valid
result. §7 adds: "a bad run is not disproof until the kill rule actually trips."

**Decided 2026-12-22: the standard as worded** (now in PREREG_THEMATIC_CONVEXITY §6). **Considered, not taken:** no pre-stated standard (deciding at the review, after the evidence). Read at the review after the trip:
1. the real book has tripped (either leg);
2. the shadow book has ≥ 30 resolved positions (about 02-26);
3. no position in any book (real, shadow, 3A, 3B) has closed at the ≥ 10× profit-take;
4. the shadow book's resolved positions return under 1.0× pooled (the break-even line, not a new number).

If all four hold, the review **stands down new real entries**. That is the "stand down" branch
the §6 posture review already names. In practice:
- the null books keep running, because their later, longer-dated cohorts resolve through 2027;
- the council stays off (no spend);
- a stand-down is reversible by a dated word if a later cohort shows the tail.

At today's marks, conditions 1–3 would likely hold by 03-01. Condition 4 would read about 0.66× (shadow, after the
02-26 batch, at marks).

**Counter-case, stated plainly so the review is not one-sided.** The early cohorts are shorter-dated and from one
regime, and convex payoffs arrive late and rarely. A stand-down on that evidence could quit just before the tail
shows. That is why the null books keep running and the stand-down is reversible. The real book, meanwhile, is not
spending money to find out.

### Decision 5: the 2027-03-02 posture review

As worded (§6 amendment 2026-07-02), D = 2027-03-02 triggers a mandatory review only "if the real book has had **zero
entries ever** by D". It has had entries, so the trigger will not fire by itself, and STANDING_STATE's docket does not
list it.

**Decided 2026-12-22** (the recommendation; now in PREREG_THEMATIC_CONVEXITY §6 and the STANDING_STATE docket): hold one combined review at the **Mon 2027-03-01 boundary** (after the
02-26 batch), or at the halt if that comes first. It reads Decisions 1 and 4 as pre-stated, together with the #457
gate read (about 01-17) and the second floor-drought look (about 01-05). This record brings that review forward; it
does not replace it.

### Decision 6: payoff cap, for contracts that cannot reach the profit-take (decided now, as routing)

**The finding.** The profit-take fires when the mark reaches 10× the entry premium (§6a). Two kinds of position have a
bounded value:
- a long put can be worth at most its strike;
- a debit vertical can be worth at most its width.

So the best possible multiple is **strike ÷ premium** for a put and **width ÷ debit** for a vertical. When that is
under 10×, the profit-take can never fire, and the position can only leave by the 21-DTE time-stop or at expiry. The
break-even arithmetic in §5 ("one 10× pays for about nine losses") does not apply to it. **No debit vertical is open in
any book** (the over-cap vertical rule is built but inert), so every bounded position today is a long put.

**Every open bounded position** (book multiple at the 12-21 marks; "fall needed" is the drop from the entry spot for the
put to be worth 10× at expiry, i.e. spot ≤ strike − 10 × premium):

| Book | Put | Strike ÷ premium (max) | Now | Fall needed for 10× |
|---|---|---|---|---|
| Real | FLNC May-27 P5 @ 1.00 | **5.0×** | 0.83× | impossible |
| Real | UUUU Jul-27 P5 @ 0.94 | **5.3×** | 1.09× | impossible |
| Real | RDW May-27 P6 @ 0.95 | **6.3×** | 0.97× | impossible |
| Shadow | KLAR Aug-27 P17.5 @ 6.20 | 2.8× | 0.67× | impossible |
| Shadow | STUB Apr-27 P7.5 @ 2.50 | 3.0× | 1.21× | impossible |
| Shadow | RKLB Mar-27 P50 @ 10.00 | 5.0× | 0.38× | impossible |
| Shadow | VIAV Jun-27 P30 @ 5.75 | 5.2× | 0.65× | impossible |
| Shadow | SMR Feb-27 P7 @ 1.33 | 5.2× | 2.92× | impossible |
| Shadow | RDW Jan-27 P8 @ 1.48 | 5.4× | 0.90× | impossible |
| Shadow | NNE Jan-27 P15 @ 2.75 | 5.5× | 2.60× | impossible |
| Shadow | SMCI Jan-27 P35 @ 5.80 | 6.0× | 1.45× | impossible |
| Shadow | AG Jun-27 P13 @ 1.86 | 7.0× | 1.44× | impossible |
| Shadow | CC Jan-27 P15 @ 1.85 | 8.1× | 2.22× | impossible |
| Shadow | CDE Jan-27 P12.5 @ 1.52 | 8.2× | 0.52× | impossible |
| Shadow | CCJ Jun-27 P65 @ 6.50 | 10.0× | 1.12× | stock to zero |
| Shadow | HL Jan-27 P12 @ 1.11 | 10.8× | 0.84× | −95% |
| Shadow | PAAS Mar-27 P35 @ 3.08 | 11.4× | 1.25× | −91% |
| Shadow | BWXT May-27 P105 @ 7.20 | 14.6× | 0.50× | −75% |
| Shadow | CEG Mar-27 P210 @ 9.60 | 21.9× | 0.31× | −59% |
| Shadow | NOC Feb-27 P410 @ 8.50 | 48.2× | 0.25× | −41% |
| Shadow | LMT Jan-27 P400 @ 6.45 | 62.0× | 0.04× | −36% |

3A holds the same 18 put names. Its CDE (P15 @ 2.50, 6.0×) and VIAV (Apr-27 P30 @ 6.20, 4.8×) differ in contract,
and its count is the same: 11 below 10×. In the shadow book:
- **12 of 18 puts cannot reach 10× unless the stock goes to zero** (11 capped below 10×, plus CCJ at exactly 10.0×).
  They are $9,840 of the book's $14,829 in puts.
- 2 more need a fall of 90% or more.
- Only BWXT, CEG, NOC and LMT have paths that do not require a near-collapse.

The capped puts sit on low-priced names ($5–$35 strikes), where far-OTM put premiums are a large fraction of the strike.

**Could the universe's bearish expressions clear 10× today?** A model estimate only, not the gate's selection:
- **Inputs:** the 2026-12-21 term record for 46 names (ATKR and IRDM excluded); a long put at 15%, 25% or 40% OTM;
  the expiry nearest 270 days within 180–365; Black-Scholes at that expiry's 25%-OTM put IV, with no skew across
  strikes; r = 4%; mid prices.

| Moneyness | Names with strike ÷ premium ≥ 10× | Median cap | Fall needed for 10× at expiry, among those (median, min) |
|---|---|---|---|
| 15% OTM (the floor) | 13 of 46 | 7.4× | 75%, 44% |
| 25% OTM (the target) | 23 of 46 | 10.1× | 71%, 35% |
| 40% OTM (the ceiling) | 39 of 46 | 19.2× | 61%, 41% |

- So at the selector's 25% target, **half the universe's put expressions cannot reach 10× at all.**
- For the half that can, a 10× needs the stock to fall about 70% (median) by expiry.
- The no-skew pricing biases the result. It overstates the cap at 40% OTM, where real put IV is higher, and
  understates it at 15% OTM.
- The model cannot say what the gate would actually pick on a given night (side guard, eligibility, OPRA). It sizes
  the problem; it does not predict entries.

**Prior art.** Searched in PREREG_*.md, records/, SPEC.md and the issues for "max payoff", "maximum payoff", "payoff
cap", "capped", "strike/premium", "thesis-as-direction" and bearish structure rules:
- **#460 (calibration v3, open)** names it: "A far-OTM put's payoff is capped because the stock stops at zero". The
  v3 amendment draft (in draft PR #476, `records/2026-11-10_calibration_v3_amendment_DRAFT.md`, cell 1) adds a put
  cell. That cell prints the hard cap analytically (as (K − cost)/premium, a profit multiple; the gross multiple the
  profit-take reads is K ÷ premium) and pins a look at the bearish sleeve if p\*(put) − p\*(call) > 5 pp. It is
  **not frozen and has not run**.
- **PREREG_THEMATIC_CONVEXITY §5 amendment 2026-11-03b** limits verticals to bullish names because "put verticals
  were not calibrated". It sets the vertical's profit-take at 10× the net debit and does not address width ÷ debit
  < 10×. Rule V's p99 of about 7× (calibration v2) suggests many such verticals would be capped below 10× too.
- **PREREG_DIRECTION_COHERENCE** withholds motion-derived bear framings on names whose filed fundamentals grow. That
  is a direction rule, not a payoff rule.
- **"Thesis-as-direction"** (W45 onward) is a council-reasoning watch class (a basket thesis used as an argument for
  or against a direction). It is not related to payoff.
- **No rule anywhere checks a contract's maximum payoff against the profit-take.**

**Options:**

| Option | What changes in the record | Buys | Costs | Would know |
|---|---|---|---|---|
| **A. Eligibility rule:** a contract is eligible only if its maximum multiple (strike ÷ premium for a put, width ÷ debit for a vertical) is ≥ the profit-take multiple (10×) | a §3/structure amendment (a new `convexity_gate` key, so `frame_version` moves); applies in `select_structure`, so the shadow, 3A and 3B books change identically and the contrasts stay paired; record-segmenting | every new position can, in principle, be a tenbagger; bear theses move further OTM (39 of 46 names clear at 40% OTM) or get no structure | of the six real entries it would have **refused FLNC, RDW and UUUU** (all three puts; the calls pass). It would have refused **6 of the 8 shadow puts now above cost** (SMR 2.92×, NNE 2.60×, CC 2.22×, SMCI 1.45×, AG 1.44×, STUB 1.21×), the only segment holding value in this regime. Further-OTM puts have a lower hit rate. It also bites the inert verticals. Landing: **2027-01-04 only if pre-registered, coded and merged by the 01-02/03 weekend** (unrealistic over the holidays with #576 and #584 already riding it), **otherwise 2027-02-01** | put entries after the boundary show caps ≥ 10× |
| B. A lower profit-take for bounded structures (for example a fraction of the cap) | a §6a frozen-exit change; record-segmenting | bounded winners get realized instead of riding to the time-stop | it changes a frozen number with the marks in view: a lower take would book SMR, NNE and CC now, which is the "rescue a specific position" the frozen text forbids. Picking the fraction is a new free number | – |
| C. No bearish entries | a mandate change (§1 names "put/bear structures for rollovers") | removes the class | it drops half the strategy's stated expression and, in this regime, the half that has held value. It is a direction ban decided on in-sample results | – |
| **D. Leave as is** (CHOSEN, for now) | a dated reading note only: bounded positions are reported as their own class at read time (no stamp) | keeps the record continuous; the put sleeve is measured on the payoff shape it really has (2–3× winners at a higher hit rate) | the real book keeps taking puts that cannot be tenbaggers (58% of its cost today). Their break-even is about one in three at 3×, not one in ten at 10×. They can still reset the dry clock by a time-stop above cost | the bounded class's realized multiples and hit rate are read separately at each batch |

**Decided 2026-12-22: D for now** (the recommendation; a reading note in PREREG_THEMATIC_CONVEXITY §6a).
**Considered, not taken:** A, B, C. The condition is that A vs B is routed to calibration v3's put cell (#460;
`records/2026-11-10_calibration_v3_amendment_DRAFT.md` in draft PR #476). That cell is **to be frozen by the operator's
separate word**, and the operator intends it before the 12-28 batch lands; a separate draft PR is being prepared. It
is **not frozen by this record.** The aim is that the choice rests on a payoff model and not on how SMR, NNE and CC
realize that week. Draft A as a pre-registration only if v3's trigger fires; it would then land at the
next first-Monday boundary.

Cost of D:
- The real book keeps admitting capped puts through the backfill, and each one bets on a 2–3× outcome, not a 10×.
- On the other side, A would have refused most of the puts that are currently winning.
- So the case for A is arithmetic, not evidence. It should not be decided on the very batch that would make it look
  right or wrong.

### Decided now vs left for after 01-15

- **Decided 2026-12-22 (before the 12-28 batch lands):**
  - Decision 1 (1b, the pre-stated re-anchor test);
  - Decision 4 (the stand-down standard);
  - Decision 5 (one combined review at 03-01 or at the trip);
  - Decision 6 (D, with the A/B question routed to the v3 put cell, to be frozen by the operator's separate word);
  - confirm Decision 2a (#576 as chosen).

  None of these is record-segmenting. Decisions 1, 4 and 5 are a dated note in PREREG_THEMATIC_CONVEXITY §6, and
  Decision 6 is a dated reading note in §6a. Each is also a STANDING_STATE ruling, and Decision 5 is a docket line.
- **After 01-15, and mostly after 02-26:**
  - Decision 3 (the council's role);
  - any backfill change beyond #576;
  - #457 (gate graduation), on the #455 read;
  - the v3 put cell's verdict, and Decision 6's A or B only if its trigger fires.

  Any of these that moves a stamp lands on **02-01** or **03-01**.
- **Not recommended at any point here:** real money before T4's own rule (≥ 5 resolved real positions across ≥ 2
  exit paths, at the earliest about 2027-06-25), loosening the floor or the gate thresholds, or changing a frozen
  number to rescue a position.

---

## 9. Corrections to the figures this review was briefed with

- "Five of the six real positions entered through the backfill": **four** did (TITN #7, RDW #13, SMCI #16, UUUU #20).
  PL #1 (07-01) and FLNC #6 (11-03, run #1918) entered on MODERATE verdicts.
- 3A ("union_nogate, origin sentinel, 42 open, −23%"): that figure leaves out the FCX hand-seed. The book is the
  gate-off twin of the shadow book: 43 marked positions, −25%, 11 above cost, 5 at ≥ 2×.
- "21 shadow and 27 basket positions expire in January 2027 (mostly 01-15)": all of them expire 01-15, and 3A has 21
  too. But the null books **resolve them on Mon 12-28** at the 21-DTE time-stop, at the mark. ATKR and IRDM
  (2 per book) are unmarked (#586) and will not time-stop: the mark step fails first, so they stay open. PL (real) is
  orphaned on 12-28 (bid under `min_close_bid`) and settles at expiry on 01-15.
- The posture review "dated 2027-03-02" does not trigger by its own wording (Decision 5).
- Confirmed as briefed:
  - the real book's $5,010 / $3,576 / −29%, and 14.3% on the drawdown leg;
  - the shadow book's $35,732 / $26,432 / −26%, 10 above cost, 5 at ≥ 2×, best 4.2×;
  - 3B's 41 positions, $35,644 / $10,100 / −72%, median 0.03×, best 5.2×;
  - 217 LOW and 107 NEUTRAL since run 2000; 0 of 545 at the floor;
  - the dry leg binding 2027-04-01;
  - T4's real leg at about late June 2027.

## 10. Decision

**DECIDED 2026-12-22 (US-Eastern).** The operator's word was "Sure, let's follow your recommendations", relayed by the session lead. It answered the
question "record all six as your decisions on #590".

| # | Decision | Chosen | Considered, not taken |
|---|---|---|---|
| 1 | The drawdown halt | **1b**: let it trip. A re-anchor of the drawdown leg needs a close at the ≥ 10× profit-take in some book (real, shadow, 3A or 3B), not a date and not a decay-driven trip. The review falls at the first Monday boundary after a trip. The dry leg is read at the same review | 1a, 1c, 1d |
| 2 | Backfill pace | **2a**: #576 lands on 01-04 as chosen (ceiling 8, 1 a week), and no faster. Revisit after 02-26 | 2b, 2c |
| 3 | Council role | **3a**: unchanged (must be convinced). Revisit after the January–February batches | 3b, 3c |
| 4 | Stand-down rule | **As worded**: all four conditions (tripped; shadow ≥ 30 resolved; no ≥ 10× close in any book; shadow resolved pooled < 1.0×). If all four hold, the review stands down new real entries. The null books keep running, and the stand-down is reversible by the operator's dated word | no pre-stated rule |
| 5 | Posture review | **One combined review** at Mon 2027-03-01, or at the halt trip if earlier. It brings forward the D = 2027-03-02 posture review | keeping 03-02 as worded (it would not trigger) |
| 6 | Capped puts | **D**: leave as is. Bounded positions are read as their own class. A vs B is routed to calibration v3's put cell (#460 / draft #476), **to be frozen by the operator's separate word** (intended before 12-28) | A, B, C |

No code, config, prompt, gate, threshold, frozen number or stamp changes, and `frame_version` and `model_mix` do not
move. The dated text is in:
- PREREG_THEMATIC_CONVEXITY §6 (Decisions 1, 4 and 5);
- §6a (Decision 6);
- `records/STANDING_STATE.md` (rulings in force, header and docket).

---

## Appendix: the code for every table (read-only; run with the repo's venv from a worktree)

All scripts open the live DB as `file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro`. They were run
2026-12-22 ~03:45 UTC against run #2503's marks.

### A1. Per-book distribution by month, direction and expiry (§2a–2c)

```python
import sqlite3, statistics as st
DB = "file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro"
c = sqlite3.connect(DB, uri=True); c.row_factory = sqlite3.Row
DELISTED = ("ATKR", "IRDM")  # unmarked since delisting (#586)
BOOKS = {
    "real":   "SELECT * FROM convexity_positions WHERE status='open'",
    "shadow": "SELECT * FROM shadow_positions WHERE status='open'",
    "3A union_nogate":  "SELECT * FROM fixed_basket_positions WHERE status='open' AND book='union_nogate'",
    "3B basket_nogate": "SELECT * FROM fixed_basket_positions WHERE status='open' AND book='basket_nogate'",
}
def mult(r): return (r["mark"] or 0) * 100 / r["entry_premium_per_contract"]
def val(r): return (r["mark"] or 0) * 100 * r["contracts"]
def summ(rows):
    if not rows: return "n=0"
    m = sorted(mult(r) for r in rows); cost = sum(r["total_premium"] for r in rows); v = sum(val(r) for r in rows)
    return (f"n={len(m)} cost=${cost:,.0f} marked=${v:,.0f} ({(v/cost-1)*100:+.0f}%) "
            f">1x={sum(x>1 for x in m)} >=2x={sum(x>=2 for x in m)} >=5x={sum(x>=5 for x in m)} "
            f">=10x={sum(x>=10 for x in m)} median={st.median(m):.2f}x best={m[-1]:.2f}x <=0.1x={sum(x<=0.1 for x in m)}")
for name, sql in BOOKS.items():
    rows = [dict(r) for r in c.execute(sql)]
    live = [r for r in rows if r["symbol"] not in DELISTED]
    print(f"== {name}: {summ(live)}")
    for key, f in (("month", lambda r: r["opened_at"][:7]), ("dir", lambda r: r["direction"]),
                   ("expiry_month", lambda r: (r["expiry"] or "")[:7])):
        groups = {}
        for r in live: groups.setdefault(f(r), []).append(r)
        for g in sorted(groups): print(f"   {key} {g}: {summ(groups[g])}")
```

### A2. Real vs comparison books, and shadow vs 3A overlap (§2d, §3)

```python
import sqlite3
DB = "file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro"
c = sqlite3.connect(DB, uri=True); c.row_factory = sqlite3.Row
def rows(sql): return [dict(r) for r in c.execute(sql)]
real = rows("SELECT * FROM convexity_positions WHERE status='open'")
sh = rows("SELECT * FROM shadow_positions WHERE status='open'")
a3 = rows("SELECT * FROM fixed_basket_positions WHERE status='open' AND book='union_nogate'")
b3 = rows("SELECT * FROM fixed_basket_positions WHERE status='open' AND book='basket_nogate'")
m = lambda r: (r["mark"] or 0) * 100 / r["entry_premium_per_contract"]
for r in real:
    print("REAL", r["symbol"], r["direction"], r["contract_symbol"], r["opened_at"][:10], round(m(r), 2))
    for nm, book in (("shadow", sh), ("3A", a3), ("3B", b3)):
        for o in book:
            if o["symbol"] == r["symbol"]:
                print("  ", nm, o["direction"], o["contract_symbol"], o["opened_at"][:10], round(m(o), 2),
                      "SAME CONTRACT" if o["contract_symbol"] == r["contract_symbol"] else "")
ks = {(r["symbol"], r["direction"]): r for r in sh}; ka = {(r["symbol"], r["direction"]): r for r in a3}
both = set(ks) & set(ka)
print("shadow", len(ks), "3A", len(ka), "both", len(both),
      "same contract", sum(ks[k]["contract_symbol"] == ka[k]["contract_symbol"] for k in both))
for r in c.execute("SELECT book, outcome, count(*) FROM null_book_attempts GROUP BY 1,2"): print(tuple(r))
for r in c.execute("SELECT symbol, direction, count(*) FROM null_book_attempts WHERE book='shadow' "
                   "AND outcome='not_cheap' GROUP BY 1,2"): print(tuple(r))
for s in ("ETN", "GEV", "NVDA", "PWR", "VRT"):
    print(s, c.execute("SELECT outcome, count(*), min(entry_premium_per_contract), max(entry_premium_per_contract) "
                       "FROM null_book_attempts WHERE book='3A' AND symbol=? GROUP BY 1", (s,)).fetchall())
# gate pass rate by month (nightly sweep, indicative, structured)
for r in c.execute("SELECT substr(evaluated_at,1,7), count(*), sum(cheap) FROM gate_dualread "
                   "WHERE feed='indicative' AND structured=1 GROUP BY 1"): print(tuple(r))
```

### A3. Within 3B, by the name's gate read nearest entry (§3)

```python
import sqlite3, statistics as st
DB = "file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro"
c = sqlite3.connect(DB, uri=True); c.row_factory = sqlite3.Row
pos = [dict(r) for r in c.execute("SELECT * FROM fixed_basket_positions WHERE status='open' AND book='basket_nogate' "
                                  "AND symbol NOT IN ('ATKR','IRDM')")]
groups = {"cheap": [], "not_cheap": [], "no_read": []}
for p in pos:
    r = c.execute("""SELECT cheap FROM gate_dualread
                     WHERE feed='indicative' AND symbol=? AND structured=1 AND wing LIKE ?
                       AND julianday(evaluated_at) BETWEEN julianday(?) - 7 AND julianday(?) + 7
                     ORDER BY abs(julianday(evaluated_at) - julianday(?)) LIMIT 1""",
                  (p["symbol"], p["symbol"] + "%C%", p["opened_at"], p["opened_at"], p["opened_at"])).fetchone()
    k = "no_read" if r is None else ("cheap" if r["cheap"] else "not_cheap")
    groups[k].append(((p["mark"] or 0) * 100 / p["entry_premium_per_contract"], p["total_premium"],
                      (p["mark"] or 0) * 100 * p["contracts"]))
for k, g in groups.items():
    if g:
        cost = sum(x[1] for x in g); v = sum(x[2] for x in g)
        print(k, len(g), f"{(v/cost-1)*100:+.0f}%", f"median {st.median(x[0] for x in g):.2f}x")
```

### A4. Council verdicts vs shadow outcomes; the MODERATE list (§4)

```python
import sqlite3, statistics as st
DB = "file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro"
c = sqlite3.connect(DB, uri=True); c.row_factory = sqlite3.Row
print(c.execute("SELECT conviction, count(*) FROM council_proposals WHERE run_id >= 2000 GROUP BY 1").fetchall())
pos = [dict(r) for r in c.execute("SELECT * FROM shadow_positions WHERE status='open' AND symbol NOT IN ('ATKR','IRDM')")]
for p in pos:
    r = c.execute("""SELECT conviction FROM council_proposals WHERE symbol=? AND direction=?
                     AND abs(julianday(as_of) - julianday(?)) <= 30
                     ORDER BY abs(julianday(as_of) - julianday(?)) LIMIT 1""",
                  (p["symbol"], p["direction"], p["opened_at"], p["opened_at"])).fetchone()
    p["v"] = r["conviction"] if r else "none"
for d in (None, "bullish", "bearish"):
    for v in ("LOW", "NEUTRAL"):
        g = [p for p in pos if p["v"] == v and (d is None or p["direction"] == d)]
        if not g: continue
        ms = [(p["mark"] or 0) * 100 / p["entry_premium_per_contract"] for p in g]
        cost = sum(p["total_premium"] for p in g); val = sum((p["mark"] or 0) * 100 * p["contracts"] for p in g)
        print(d or "all", v, len(g), f"pooled {val/cost:.2f}x", f"median {st.median(ms):.2f}x", sum(x > 1 for x in ms))
for r in c.execute("SELECT id, run_id, as_of, symbol, direction, status FROM council_proposals "
                   "WHERE conviction IN ('MODERATE','HIGH','EXTREME') ORDER BY id"):
    real = c.execute("SELECT status, exit_reason, contract_symbol, entry_premium_per_contract, mark "
                     "FROM convexity_positions WHERE proposal_id=? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
    print(tuple(r), tuple(real) if real else None)
# HL/AG cancelled contracts' current quotes: iv_term_snapshot/{HL,AG}.json records[-1]["quotes"][occ] = [bid, ask, iv]
```

### A5. Resolution calendar (§6)

```python
import sqlite3, statistics as st
from datetime import date, timedelta
import nyse_calendar  # repo module (run from the worktree root)
DB = "file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro"
c = sqlite3.connect(DB, uri=True); c.row_factory = sqlite3.Row
def ts_date(expiry):
    d = date.fromisoformat(expiry) - timedelta(days=21)
    while not nyse_calendar.is_trading_day(d): d += timedelta(days=1)
    return d
BOOKS = {"real": "SELECT * FROM convexity_positions WHERE status='open'",
         "shadow": "SELECT * FROM shadow_positions WHERE status='open'",
         "3A": "SELECT * FROM fixed_basket_positions WHERE status='open' AND book='union_nogate'",
         "3B": "SELECT * FROM fixed_basket_positions WHERE status='open' AND book='basket_nogate'"}
for b, sql in BOOKS.items():
    by = {}
    for r in c.execute(sql): by.setdefault((ts_date(r["expiry"]).isoformat(), r["expiry"]), []).append(dict(r))
    for (t, e), rs in sorted(by.items()):
        ms = [(x["mark"] or 0) * 100 / x["entry_premium_per_contract"] for x in rs]
        print(b, t, e, len(rs), f"${sum(x['total_premium'] for x in rs):,.0f}", f"median {st.median(ms):.2f}x",
              sorted(x["symbol"] for x in rs))
```

### A6. Time decay and put payoff ceilings (§5)

```python
import json, math, sqlite3
from datetime import date
DB = "file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro"
SNAP = "/home/rozavala/dramatic_options/data/cache/iv_term_snapshot/{}.json"
c = sqlite3.connect(DB, uri=True); c.row_factory = sqlite3.Row
N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
def bs(S, K, T, v, kind, r=0.04):
    if T <= 0: return max(0.0, (S - K) if kind == "C" else (K - S))
    d1 = (math.log(S / K) + (r + v * v / 2) * T) / (v * math.sqrt(T)); d2 = d1 - v * math.sqrt(T)
    return S * N(d1) - K * math.exp(-r * T) * N(d2) if kind == "C" else K * math.exp(-r * T) * N(-d2) - S * N(-d1)
today = date(2026, 12, 21); tot = {0: 0, 30: 0, 60: 0, 90: 0}
for p in c.execute("SELECT * FROM convexity_positions WHERE status='open'"):
    rec = json.load(open(SNAP.format(p["symbol"])))["records"][-1]
    q = (rec.get("quotes") or {}).get(p["contract_symbol"]); iv = q[2] if q and q[2] else None
    if iv is None: continue  # PL: no IV, mark 0.01
    T0 = (date.fromisoformat(p["expiry"]) - today).days
    for h in tot: tot[h] += bs(rec["spot"], p["strike"], max(T0 - h, 0) / 365, iv, p["structure_kind"]) * p["contracts"] * 100
print({h: round(tot[0] - v) for h, v in tot.items()})
for b, sql in (("real", "SELECT * FROM convexity_positions WHERE status='open'"),
               ("shadow", "SELECT * FROM shadow_positions WHERE status='open'"),
               ("3A", "SELECT * FROM fixed_basket_positions WHERE status='open' AND book='union_nogate'")):
    caps = sorted(r["strike"] * 100 / r["entry_premium_per_contract"] for r in c.execute(sql) if r["structure_kind"] == "P")
    print(b, len(caps), sum(x < 10 for x in caps), round(caps[len(caps) // 2], 1))
```

### A7. Payoff caps: bounded positions and the universe put model (§8, Decision 6)

```python
"""Payoff caps. (1) Every open real/shadow/3A position's maximum multiple where bounded (long puts: strike ÷ entry
premium; no debit verticals are open: width ÷ debit would apply). (2) Model-based: for each universe name in the
2026-12-21 term record, a long put at 15/25/40% OTM, the expiry nearest 270 d within [180, 365], priced by
Black-Scholes at that expiry's 25%-OTM put IV (no skew adjustment across strikes), r = 4%: strike ÷ price, and
whether it reaches the 10x profit-take. Read-only."""
import glob, json, math, os, sqlite3
from datetime import date
DB = "file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro"
c = sqlite3.connect(DB, uri=True); c.row_factory = sqlite3.Row
for b, sql in (("real", "SELECT * FROM convexity_positions WHERE status='open'"),
               ("shadow", "SELECT * FROM shadow_positions WHERE status='open'"),
               ("3A", "SELECT * FROM fixed_basket_positions WHERE status='open' AND book='union_nogate'")):
    rows = [dict(r) for r in c.execute(sql)]
    vert = [r for r in rows if r.get("short_contract_symbol")]
    puts = sorted((r["strike"] * 100 / r["entry_premium_per_contract"], r) for r in rows
                  if r["structure_kind"] == "P" and not r.get("short_contract_symbol"))
    cost = sum(r["total_premium"] for r in rows); pc = sum(r["total_premium"] for _, r in puts)
    under = [(m, r) for m, r in puts if m < 10]
    print(f"== {b}: verticals={len(vert)} puts={len(puts)} (${pc:,.0f} of ${cost:,.0f}) cap<10x={len(under)} "
          f"(${sum(r['total_premium'] for _, r in under):,.0f})")
    for m, r in puts:
        print(f"   {r['symbol']:5} {r['contract_symbol']:22} K={r['strike']:<7} entry={r['entry_premium_per_contract']/100:.2f} "
              f"max={m:.1f}x now={(r['mark'] or 0)*100/r['entry_premium_per_contract']:.2f}x")
N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
def put(S, K, T, v, r=0.04):
    d1 = (math.log(S / K) + (r + v * v / 2) * T) / (v * math.sqrt(T)); d2 = d1 - v * math.sqrt(T)
    return K * math.exp(-r * T) * N(-d2) - S * N(-d1)
print("\n== model: long put caps by moneyness, universe names (term record 2026-12-21)")
res = {0.15: [], 0.25: [], 0.40: []}
for f in sorted(glob.glob("/home/rozavala/dramatic_options/data/cache/iv_term_snapshot/*.json")):
    sym = os.path.basename(f)[:-5]
    if sym in ("ATKR", "IRDM"): continue
    rec = json.load(open(f))["records"][-1]; S = rec.get("spot")
    exps = [e for e in rec.get("expiries", []) if 180 <= e["dte"] <= 365 and e.get("otm_p")]
    if not S or not exps: continue
    e = min(exps, key=lambda e: abs(e["dte"] - 270))
    for k in res:
        K = S * (1 - k); p = put(S, K, e["dte"] / 365, e["otm_p"])
        res[k].append((sym, round(K / p, 1), e["dte"], round(e["otm_p"], 2)))
for k, xs in res.items():
    caps = sorted(x[1] for x in xs)
    print(f"{int(k*100)}% OTM: names={len(xs)} cap>=10x={sum(x >= 10 for x in caps)} median cap={caps[len(caps)//2]}x "
          f"range {caps[0]}-{caps[-1]}x")
print("25% OTM >=10x:", [(s, m) for s, m, *_ in res[0.25] if m >= 10])
print("40% OTM >=10x:", [(s, m) for s, m, *_ in res[0.40] if m >= 10])

print("\n== stock fall from entry spot needed for a put to be worth 10x at expiry (intrinsic K - S >= 10 x premium)")
for b, sql in (("real", "SELECT * FROM convexity_positions WHERE status='open' AND structure_kind='P'"),
               ("shadow", "SELECT * FROM shadow_positions WHERE status='open' AND structure_kind='P'")):
    out = []
    for r in c.execute(sql):
        need = r["strike"] - 10 * r["entry_premium_per_contract"] / 100
        out.append((r["symbol"], "impossible" if need <= 0 else f"-{(1 - need / r['entry_spot']) * 100:.0f}%"))
    print(b, out)
for k in (0.15, 0.25, 0.40):
    falls = sorted(1 - (1 - k) * (1 - 10 / m) for _, m, *_ in res[k] if m >= 10)
    print(f"model {int(k*100)}% OTM, names with cap>=10x: fall needed median {falls[len(falls)//2]*100:.0f}% "
          f"(min {falls[0]*100:.0f}%)")
```
