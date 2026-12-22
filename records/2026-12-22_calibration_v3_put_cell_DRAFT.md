# 2026-12-22 — Calibration v3, cell 1 (puts and the payoff cap): DRAFT, reworked after review

> **Status: DRAFT, PROPOSED, not frozen. To be frozen by the operator's word after review.** Issue #460; strategy
> review Decision 6 (#590); the older copy of this cell is in draft PR #476. Reworked 2026-12-22 after an independent
> review of the first version (`b104d37`; findings and responses below). Nothing here is in force. No code, config,
> prompt, gate or frozen number changes with this record, and no harness was run for it.
>
> **No 12-28 deadline.** The harness reads no book data, so how the 12-28 batch realizes cannot reach it. A sound
> block matters more than the date. The first version's "before 12-28" is withdrawn.
>
> **Freezing, in order:**
> 1. #590 merges first: the block cites its decision record.
> 2. The operator gives a dated word.
> 3. The block is pasted verbatim into `PREREG_CONVEXITY_CALIBRATION.md` §4 after the 2026-11-03 v2 FINDING, with
>    `XX` set to the freeze date.
> 4. That paste is committed **before any v3 code**. The commit is the blind anchor the finding cites, as `51d9b7d`
>    was for v2.
>
> **Block sha256** (the lines between the two markers, exclusive, **with the freeze date restored to `XX`**):
> `57b0dd247b29eed6c0639269fa8a6ac58245fe235a81ac87d3517defc6749fcf`
> Check here: `sed -n '/^<!-- BEGIN PROPOSED BLOCK -->$/,/^<!-- END PROPOSED BLOCK -->$/p' records/2026-12-22_calibration_v3_put_cell_DRAFT.md | sed '1d;$d' | sha256sum`.
> After the freeze, extract the pasted section from the PREREG, put `XX` back in the date, and hash it the same way.

---

## What the operator would be freezing (plain language)

**What it can and cannot settle.** Decision 6 asked: for a put that can never reach the 10× profit-take, should
we use **A**, an eligibility rule; **B**, a lower take; or **neither**? This simulation cannot settle that whole.
- **B, cannot.** B protects against a winner giving its gains back, a vol collapse or a bid that disappears. The
  simulation has none of those: a "right" thesis in it drifts steadily down to the stop.
- **A, only in part.** Simple arithmetic shows that a strike which just clears "strike ÷ premium > 10" still cannot
  reach the 10× take before the 21-day stop; the stock would have to go almost to zero. An eligibility rule at
  "> 10" therefore does not make tenbaggers possible. It only moves the strike, or, as the live selector would do
  it, shortens the expiry.

**What the frozen block then decides (three things):**
1. **Rule P** (unchanged from 11-10): does a put need more than 5 pp more accuracy than a matching call?
   - Yes → a dated look at the bearish sleeve.
   - No → closed.
   - The simulation cannot tell → UNRESOLVED.
2. **Question 1:** for a bounded put on a high-vol name (65% vol), is a strike further out (about 33% instead of 25%)
   better or worse?
   - **Better** by ≥ 2 pp of required accuracy in every case and friction setting → a strike-only put rule may be
     drafted, plainly labelled as a moneyness rule, not a cap fix.
   - **Worse** → no A rule by this route.
   - **No clear difference** → nothing changes.
3. **Question 2, a tripwire:** at 80% vol, where no strike within 40% clears 10×, can the target put break even even
   when a moderate bearish thesis is right, after realistic friction?
   - **Never** → a refusal rule may be drafted. In plain words it means no bearish puts on such names, which is
     option C for them; Decision 6 rejected C, and the draft must say so.
   - Otherwise nothing changes.

**Everything else is printed, not ruled on:** B at three take levels, a shorter-expiry variant, absolute
break-evens, the matched calls, and a per-batch report of the bounded puts in each book.

**How it runs.** The v3 code is written and reviewed after the freeze commit, with tests on hand-built paths only.
Two reproducibility checks must pass first. Then there is one run: 100,000 paths per deciding cell, with 95%
intervals. A result whose interval straddles its bar reads UNRESOLVED.

**Likely outcome, from arithmetic, stated honestly:**
- **B:** not testable here, so it was cut as a rule. It needs the peak mark of each bounded position, which the DB
  does not keep (follow-up below).
- **Question 2:** likely does **not** fire. At −80% a bound already shows the put pays when right. At −40% a rough
  estimate says the same, but that is not a bound, so the tripwire is kept.
- **Question 1 and Rule P:** no forced outcome.
- **The most likely overall result** is that Decision 6's D stands, and the A-vs-B question moves to forward
  evidence.

**What a fired result earns.** Only the right to draft. A draft needs a separate dated word, lands at a first-Monday
boundary no earlier than **2027-02-01**, and moves `frame_version` (a `convexity_gate` key).

## The proposed block (paste verbatim on the operator's word)

<!-- BEGIN PROPOSED BLOCK -->
**Amendment 2026-12-XX — calibration v3, cell 1: puts and the payoff cap (written BLIND, committed before any v3
code or v3 number exists; issue #460; strategy review Decision 6, option D, operator word 2026-12-22,
`records/2026-12-22_strategy_review_decision.md`).** Motivation: #460 cell 1, and Decision 6. A long put is worth
at most its strike K, so its best gross multiple is K ÷ premium; at or under the 10× profit-take, the take can
never fire and the position leaves at the 21-DTE time stop. Decision 6 asked whether the answer is **A**, an
entry-eligibility rule (the maximum multiple must exceed the take), **B**, a lower take for bounded structures, or
**neither**. **This harness cannot settle that question whole, and this amendment says so.**
- **B:** a constant-drift "right" thesis rides to the stop, and B's purpose is to protect a winner that gives its
  gains back, a vol collapse or an unsellable bid. None of those is modelled. This run therefore **neither opens nor
  closes B**. B is printed as description only, and it goes to forward telemetry (below).
- **A:** a strike that just clears K ÷ P > 10 still cannot take before the stop, because a put's mark is at most
  K·e^(−r·t) and the stock would have to reach almost zero. So the run can test only the strike part of A (Question
  1) and whether a tightly bounded put can break even at all (Question 2).

Payoff mechanics only (§1). No question here is an edge claim, and none changes a live parameter. A question that
fires earns only the right to DRAFT a live amendment, which needs the operator's word. Cells 2–4 of the
2026-11-10 v3 draft (tenor fallback, add-to-winners, re-strike; draft PR #476) are not part of this amendment.

*Common settings.* These are the 2026-11-10 v3 draft's, unchanged unless marked **[changed]** or **[new]**:
- **Model:** σ_entry = 1.0 × σ_real; r = 4%; tenor 270 d.
- **Exit:** the live exit. The profit-take fires when the gross mark reaches 10× the entry premium, otherwise the
  time stop at 21 DTE, otherwise expiry at intrinsic.
- **Seed:** 7.
- **Path models:** GBM and Merton (λ = 2/yr, log-jump N(0, 0.20), variance-matched, drift-compensated).
- **Pairing:** the same seed gives the same price paths in every variant compared.
- **Thesis states:** right-state drift μ_right ∈ {−40%, −80%} `[PIN, 11-10]`, wrong-state μ_wrong = +10%
  `[PIN, 11-10]`. Each state is run on its own (p_right = 1, then 0). E_r and E_w are the mean multiple M in each
  state, and **p\* = (1 − E_w)/(E_r − E_w)**: the accuracy at which the position breaks even (v2's thesis-state
  break-even, `calibration/v2.py:101`).
- **Units:** M is per dollar deployed. The live book sizes flat by slots, so a cheaper contract buys more contracts.
- **Skew:** the long put is priced and marked at σ_entry + s, with s in vol points.
- **Paths [changed]:** 100,000 per cell and thesis state on every cell a rule reads. The 5,000 of the 11-10 draft
  give one p\* to about ±1 pp and a difference of two to about ±2 pp, too coarse for a 2-pp or 5-pp bar.
  Description cells may use 5,000.
- **Friction, two columns [new]:**
  - **flat:** 5% of premium on every close, the harness's v2 setting;
  - **conservative:** the read-layer band (`records/2026-07-04_read_layer_pins_PREREG_DRAFT.md` §1), applied to the
    cost-free multiple. A close is multiplied by (1 − h)/(1 + h) and an expiry by 1/(1 + h), with h = 0.125.

  Under the live exit, every position that is not taken closes at the 21-DTE stop. So the expiry branch, and the
  "no cost on a worthless expiry" rule, never arise in these cells. Exits do not depend on cost, so both columns
  come from the same paths.
- **Resolution [new]:** every comparison a rule reads carries a 95% interval from a paired bootstrap.
  - Paths are resampled with replacement, with the same indices across the variants being compared. The two
    thesis states are resampled independently. 1,000 resamples, from a separate seeded stream.
  - A corner whose interval contains its bar reads **UNRESOLVED**, which is not a pass in either direction.
- **Unreachable p\* [new]:**
  - For a held position, where E_r ≤ E_w or p\* ≥ 1, p\* is "unreachable": it ranks worse than any number, and
    two unreachable values never pass a comparison.
  - **Cash** has E_r = E_w = 1, so its p\* is 0/0. It is undefined and never ranked. Cash beats a position exactly
    when judgment accuracy is below that position's p\*.
- **Order of work, and the checks that void a run [changed].** Both checks run and pass **before any cell a rule
  reads is computed**. A failed check voids the run; the code is fixed, both checks re-run, and the void output is
  recorded beside the finding.
  - **(a)** `[11-10]` v2's GBM hold cell, at 5,000 paths and seed 7, reproduces mean M 1.22, p99 14.4 and the
    **hit-rate break-even 0.1867**. That figure is `calibration.metrics.breakeven_hit_rate`, as v2 reports it at
    `calibration/v2.py:62`, not the thesis-state p\*.
  - **(b)** `[new]` at σ_real = 50% and s = +5 the 25%-OTM put is not bounded. So the Question 1 substitute rule
    must return the target strike, and the B variant must equal L path for path. Check (b) runs on seed 8 with
    1,000 paths, compares multiples only and computes no p\*.

*Maximum multiple and "bounded"* `[new wording; the 11-10 draft printed (K − cost)/premium and wrote "< 10"]`.
- For a long put struck at K and bought at premium P, **M_max = K ÷ P**. It is gross, because the profit-take
  reads the gross mark. The net figure (K − cost) ÷ P is printed beside it.
- A put is **bounded** iff **M_max ≤ 10**, the profit-take multiple. Before expiry a put's mark is at most
  K·e^(−r·t), so even a put at exactly 10× cannot fire the take.
- Every report also prints the **stock fall needed for a 10× mark at the 21-DTE stop**, the honest measure of
  whether a take is reachable at all.

**Part 1 — Rule P (the 2026-11-10 draft's cell 1, verbatim but for two marked notes; σ_real = 50%, its common
setting; `[PIN]` there means `[PIN, 11-10]`).** The live cell mirrored: put, 15/25/40% OTM `[PIN]`, 270 d. The long leg is
priced and marked at σ_entry + s, with s ∈ {0, +5, +10} vol pts `[PIN]`. Equity downside wings are
priced rich, and s = +10 is the live skew gate's edge (`otm_skew_max_volpts = 10`).
*Drift:* the rule uses `ThesisModel`, with μ_right ∈ {−40%, −80%} `[PIN]` and μ_wrong = +10% `[PIN]`,
each the sign mirror of v2's call grid. Mirroring μ makes E[S_T]/S₀ exactly the reciprocal of the call
cell's, so the thesis move matches in expectation. We chose this over a plain μ sweep because it gives
the exact p* (a sweep only gives the M > 1 proxy) and it is the form Rule S used. A μ sweep
{0, −10%, −25%} `[PIN]` is reported alongside as description only.
*Matched call cell:* call, 25% OTM, 270 d, s = 0, μ_right ∈ {+40%, +80%}, μ_wrong = −10%, on the same
paired draws.
*Reported per cell:* mean M, p99, P(M ≥ 1), E_r, E_w, p*. Also the put's **hard cap**: the stock cannot
go below zero, so M_max = (K − cost)/premium. This is computed analytically and printed beside p99.
Where M_max < 10, the 10× backstop can never fire, and the report says so.
*[Note 1, 12-22: "bounded" and M_max are classified as defined above (gross K ÷ P, bounded at ≤ 10); the
net figure is still printed.]*
**Rule P:** a **dated operator look at the bearish sleeve** opens iff, at 25% OTM and s = +5, under
**both** path models and **both** μ_right, p*(put) − p*(call) > 5 pp `[PIN]`. The look covers whether
bearish theses keep the call sleeve's admission and sizing. Otherwise the result is "no put penalty at
this bar", reported and closed. Either verdict also reports p*(put) − p*(call) at s = 0 and s = +10.
*[Note 2, 12-22: the bar is unchanged; its resolution follows the common settings above. The look opens if
the 95% interval of p*(put) − p*(call) lies above 5 pp in all four corners; "no put penalty at this bar" if it
lies at or below 5 pp in all four; otherwise UNRESOLVED, reported and closed like "no penalty" but named as
such. The rule reads the flat column, as drafted; the conservative column is printed beside it.]*
*What GBM and Merton cannot represent for puts, and the direction of each bias:*
- **No leverage effect.** Real IV rises as the stock falls. Here a winning put is marked at constant
  vol, so mid-life marks (the 10× check, the 21-DTE close) understate winners. This biases the cell
  *against* puts.
- **Symmetric jumps.** N(0, 0.20) jumps have no crash skew. Real equity jumps are negatively skewed, so
  the put's tail is under-represented. This biases *against* puts.
- **No skew dynamics.** Neither sticky-strike nor sticky-delta behaviour is modelled.
- **No borrow and no dividends.** Hard-to-borrow names carry put premia that parity inflates; s
  proxies for that only crudely. Ignoring dividends prices puts slightly cheap, which biases slightly
  *for* puts.
- **Net:** the harness most likely **overstates** the put penalty. A Rule P flag is therefore an upper
  bound on that penalty, and a clean pass is a stronger statement than a flag.

**Question 1 — the strike part of A: is a further-out put better than the target strike?** `[new]`
- **Cell.** σ_real = 65% `[PIN, new]` (long leg at 70%), s = +5, 270 d.
  - The **target** is the 25%-OTM put, M_max ≈ 7.9×.
  - The **substitute** is the smallest moneyness in (25%, 40%] (40% is the live ceiling) whose M_max > 10 **within
    the same expiry**. It is solved on a continuous strike to 0.1 pp (≈ 32.6% OTM), bought with the same dollars,
    under the live exit.
  - Corners: {GBM, Merton} × μ_right ∈ {−40%, −80%}.
  - Neither contract's take is reachable before the stop: the substitute needs a mark of about 67.42 and can be
    marked at most about 67.27. So this is a comparison of **two moneyness choices for a bounded put**, not a test
    of the cap.
- **Expiry.** The question is strike-only, within the expiry the selector picks today. A rule drafted from it would
  apply the K ÷ P filter after the expiry is fixed.
  - The live selector ranks by strike distance first, then by tenor (`structure.py`, `rank()`). So a filter applied
    before ranking would usually **shorten the expiry** rather than move the strike. At σ_real = 65% the 25% strike
    clears 10× at ≤ 200 d.
  - That variant is not tested here. Its cell (25% at 200 d) is printed as description, and a tenor-moving rule
    would need its own registration.
- **Statistic.** Δ = p\*(substitute) − p\*(target), under both friction columns, with its 95% interval.
- **Verdicts:**
  - **FURTHER-OUT BETTER** iff Δ's interval lies at or below −2 pp (the 11-10 draft's 2-pp bar) in all four corners,
    under both columns.
  - **FURTHER-OUT WORSE** iff Δ's interval lies at or above +2 pp in all four corners, under both columns.
  - **NO CLEAR DIFFERENCE** otherwise, including any UNRESOLVED corner.
- **What each verdict leads to:**
  - **BETTER** earns the right to draft a strike-only rule for bounded long puts: within the selected expiry, take
    the nearest strike whose K ÷ P > 10. It is a selection amendment (a `convexity_gate` key; `frame_version` moves).
    The draft must describe it as a moneyness rule, not a cap fix: the new strike's take is still out of reach.
  - **WORSE** is evidence against A's strike move. No A rule is drafted by the strike route.
  - **NO CLEAR DIFFERENCE** changes nothing.
- **Printed:** both contracts' take rate (expected near zero), the fall each needs for 10× at the stop, the exit mix,
  E_r, E_w and absolute p\* in both columns.

**Question 2 — can a tightly bounded put break even at all?** `[new]`
- **Cell.** σ_real = 80% `[PIN, new; on §4's frozen σ_real axis]` (long leg at 85%), s = +5, 25% OTM, 270 d,
  M_max ≈ 5.7×. No strike within 40% clears 10× at 270 d; at 180 d one near 33% does.
- **Printed.** Absolute p\*(L), E_r and E_w in all four corners, under both columns. The matched call (call, 25% OTM,
  270 d, s = 0, μ_right ∈ {+40%, +80%}, μ_wrong = −10%, at σ_real = 80%) is printed beside it as description.
- **Tripwire.** A refusal draft becomes eligible iff p\*(L) is unreachable under the conservative column at
  μ_right = −40% in **both** path models: the upper end of E_r's interval lies at or below 1.
  - The μ_right = −80% corners are left out of the tripwire because arithmetic already settles them. The stock's
    expected level at the stop is 57.9, so by Jensen's inequality the put's expected intrinsic value is at least
    75 − 57.9 = 17.1, which is 1.29× the premium.
  - **In plain words, a refusal rule means no long puts on names whose target put is this tightly bounded.** That
    is option C for those names, which Decision 6 rejected. A draft must say so, and the operator decides with that
    stated.
  - Otherwise nothing changes. In particular, no comparison with the call drafts anything: a call is not the
    alternative to a refused put; cash is.

**B, the bounded take — description only; this run neither opens nor closes B** `[new]`.
- On the Question 1 and Question 2 cells, B is the target put with a take at f × K (f × M_max × P), for
  f ∈ {0.33, 0.5, 0.67}.
- Printed: p\*, E_r, E_w and the take rate by state, in both columns.
- The question goes to forward telemetry: each bounded position's **peak mark** and its date, per book. Today the DB
  keeps only the latest mark. That is a named follow-up, built under its own issue, not part of this run.

**Forward overlay — description only; it decides nothing** `[new]`. It plays the role §2's Mode B plays for the
payoff transfer function: a reality check on the bounded class, never a distribution to tune against.
- **Books:**
  - real (`convexity_positions`, filled rows only; `cancelled` rows were never filled and are excluded);
  - shadow (`shadow_positions`);
  - 3A and 3B (`fixed_basket_positions`, `book` = `union_nogate` / `basket_nogate`).

  `voided` rows are excluded. Rows outside the far-OTM frame (`structure.OUTSIDE_FRAME_SQL`; today the in-the-money
  STUB and KLAR puts in shadow and 3A) are tagged and shown "with and without", as every tail read is (#276). 3B
  holds calls only.
- **Classes,** fixed at entry from entry-time fields only:
  - *bounded put*: a long put, no short leg, strike × 100 ÷ `entry_premium_per_contract` ≤ the profit-take multiple
    in force at entry;
  - *unbounded put*;
  - *call*;
  - a *vertical* (a row with a short leg) is its own class, bounded by width ÷ debit. None is open today.
- **Resolved** means closed by the system's own exit, at the realized multiple it booked.
  - Point-in-time: rows are read as booked, never re-marked or restated.
  - Rows entered under a different `frame_version` are a separate segment.
- **Marks:**
  - The null books book time stops at the indicative mid. Their figures carry the read layer's two-column band
    (frictionless and conservative).
  - The real book sells at the bid, on OPRA from 2027-01-04 (#584), and needs no band.
  - Books are reported side by side, never pooled. Shadow and 3A are one sample, never added together.
- **Delisted names (#586):**
  - A row on a delisted or acquired underlying is excluded from the resolved counts while it is unsettled, and
    listed by count.
  - It enters only when #586's settlement rule resolves it, flagged.
  - Today these are ATKR and IRDM, calls in every book.
- **When:** at each null-book batch (2026-12-28, 2027-01-29, 02-26, 03-29, 04-30, 05-27, and later) and at each
  real bounded-put resolution (first 2027-04-30).
  - Per book and class it prints: resolved n, distinct clusters, exit mix, median and pooled realized multiple, and
    the share at ≥ 1×.
  - Below n ≥ 10 resolved, with ≥ 3 distinct clusters (the read-layer floor, §3 of the same record), it prints
    counts and exit paths only, with the words "accruing — below the pre-registered floor".
- **Limits:** it cannot trigger, veto or re-open Rule P or either question. A draft that a question earns shows it
  beside the harness numbers.

*Labelled expectations (written blind; they may be wrong; none moves a rule):*
- **Cell 1 (11-10, verbatim):** the put needs a higher p* than the matched call, mostly from the skew premium s and
  the zero bound, with little gap at s = 0.
- **Question 1 (12-22):** NO CLEAR DIFFERENCE or WORSE. The further-out put is cheaper, but it pays in fewer
  right-state paths, and neither contract can take.
- **Question 2 (12-22):** the tripwire does not fire. A rough at-the-money estimate puts the −40% right-state value
  above the premium even after the conservative haircut. That estimate is not a bound.

*Standing caveats, with direction.* These sit beside Part 1's bias list, which applies to every part.
- **Drift asymmetry around the 4% pricing rate [new].** Paths drift at μ, but prices assume r.
  - In the wrong state the put's drift is 6 pts adverse (+10% vs 4%); the call's is 14 pts (−10% vs 4%).
  - In the right state the put has 44 pts in its favour (−40% vs +4%); the call has 36.
  - So the mirror **flatters the put against the call**. This runs against the 11-10 "Net: overstates the put
    penalty" line, and the net direction of Rule P's bias is no longer clear.
- **Flat skew across strikes:** real put skew rises further out of the money, so the further-out substitute is
  priced too cheap here. This **flatters Question 1's substitute** (toward BETTER).
- **Flat cost as a share of premium:** real spreads are wider, as a share, on cheaper contracts. This **flatters the
  cheaper substitute**, and flatters any position against cash.
- **One tenor:** 270 d, where the real bounded puts were bought at 189–226 d.
- **Constant σ through each leg's life:** no vol path and no leverage effect. A bounded put's mid-life marks are
  understated in the right state, so B's take fires less often here than it would live.
- **Continuous strikes:** a live chain is discrete.
- **s is held fixed** through life.

*Engine:*
- `Structure.long_skew_volpts` (the long leg at σ_entry + s, entry and marks);
- `max_multiple` (gross and net), and the fall needed for 10× at the stop;
- the Question 1 substitute solver and the B take level;
- cost-free multiples with exit reasons, so both friction columns come from one simulation;
- the paired bootstrap;
- the unreachable rule.

Outputs go to `data/calibration/<ts>/calibration_v3_put.{json,md}`. The finding is appended below this amendment
with the date, the freeze commit, the code commit, checks (a) and (b), and the verdicts: Rule P, Question 1 and the
Question 2 tripwire.
<!-- END PROPOSED BLOCK -->

---

## Review of the first version, and what changed

An independent review of `b104d37` found that the first version should not be frozen without changes. Responses:

| # | Finding | Response |
|---|---|---|
| 1 | Rule PB is not a test: the model cannot represent what B insures against | **Cut as a deciding rule.** B is printed as description, and the block says this run neither opens nor closes it. Forward telemetry is proposed instead (below). |
| 2 | PA's move-out branch does not test the cap, and the live selector would shorten the expiry, not move the strike | **Agreed and verified.** The 32.6% substitute needs a mark of 67.42 and can reach at most 67.27 before the stop. At σ 65% the 25% strike clears 10× at ≤ 200 d. Reframed as Question 1, strike-only within the selected expiry. The tenor variant is printed. The take rate and the fall needed for 10× are printed. |
| 3 | The hold-nothing branch is Rule P at 80% vol, compares with a call and not with cash, and would amount to option C | **Agreed.** Replaced by Question 2: absolute p\* in both friction columns, with a cash-based tripwire stated in plain words as option C for such names. Drift asymmetry added to the caveats. |
| 4 | 5,000 paths cannot resolve 2 pp or 5 pp | **Agreed.** 100,000 paths on every cell a rule reads; 95% paired-bootstrap intervals; UNRESOLVED. 5,000 / seed 7 kept only for check (a). |
| 5 | Freeze mechanics | The sha check is stated with the date restored to `XX`. Checks (a) and (b) pass before any deciding cell, and (b) computes no p\*. #590 merges first. |
| 6 | Rule gaps | The (PARTIAL, CANDIDATE) gap goes away: no rule has two branches now, so PARTIAL no longer exists, and the first version's "re-register a passing branch" line is cut. Cash's p\* is defined (0/0, never ranked). Check (a)'s 0.1867 is named correctly as the hit-rate break-even (`calibration/v2.py:62`). The 11-10 labelled expectation is restored, and expectations for Questions 1 and 2 are added. |
| 7 | Caveats with direction | Added: flat skew across strikes (flatters the substitute), flat cost (flatters the cheaper contract and any position vs cash), 270 d vs the real 189–226 d, and "no cost on a worthless expiry" never arising. |
| 8 | Part 3 | Rows outside the frame (STUB and KLAR, in-the-money puts in shadow and 3A) are tagged and shown with and without. Simulated-book figures carry the two-column band. |
| — | Reshape | Adopted. Rule P kept as drafted. Two plainly named questions replace PA. B goes to telemetry. A one-page summary is at the top. The 12-27 deadline is withdrawn. |

**Cut:** Rule PB as a decision; PA's two-branch shape and PARTIAL; the A-vs-B-vs-D outcome table; f = 0.5 as a
pin (B is description at three levels); the "before 12-28" deadline and the 2027-01-15 target date.

**Where I disagree with the review, and why (none of these changes the rework):**
- **"PB cannot pass" overstates it.** B has two sides.
  - In the wrong state (μ = +10%, above the 4% pricing rate), selling a put early at a high mark is favourable, so
    B raises E_w while it lowers E_r. The sign of the change in p\* is not forced.
  - Of the three precedents the review cites, salvage *lowered* p\* in every v2 cell (it failed only on its
    winners bar), and the 10×-vs-hold comparison (0.2107 vs 0.1867) used the hit-rate proxy, not the thesis-state
    p\*.
  - Cutting PB is still right: what B is for is not in the model, so a pass or a fail here would say little.
- **The review understates the tenor point.** At σ 80% a live K ÷ P filter would not hold nothing. At 180 d a strike
  near 33% OTM clears 10× (36% at 200 d), so the live rule would buy a shorter, further-out put. That is one more
  reason the first version's "hold nothing" branch was an artifact of fixing 270 d.
- **Not verified by me:** the real puts' entry IVs (87–101%). The tenors (189–226 d) and moneyness (20–21%) match
  the book. The caveats use the review's IV figure as given.

## Provenance: what predates this draft and what is new

| Item | Source | Status |
|---|---|---|
| Common settings except the path count (σ_entry = 1.0 × σ_real, r, 5% cost, seed 7, GBM + Merton, pairing) | v2, carried by the 11-10 draft | predates |
| Check (a)'s numbers | v2 finding | predates (its p\* now named correctly) |
| Thesis-state p\*, μ_right {−40%, −80%}, μ_wrong +10% | v2 Rule S, 11-10 draft | predates |
| Part 1 entire: moneyness 15/25/40%, s ∈ {0, +5, +10}, μ sweep, matched call, Rule P and its **5-pp** bar, the bias list, the cell-1 expectation | 11-10 draft cell 1, verbatim | predates (two marked notes) |
| The **2-pp** bar used by Question 1 | 11-10 draft Rules T2, A and X | predates, reused |
| The conservative friction column (h = 0.125, leg-aware) and the n ≥ 10 / 3-cluster floor | read-layer pins, frozen 2026-07-04 | predates, reused |
| The outside-frame tag | #276, `structure.OUTSIDE_FRAME_SQL` | predates, reused |
| 100,000 paths; paired-bootstrap intervals; UNRESOLVED | this draft (review finding 4) | **new** |
| "Bounded" = gross K ÷ P ≤ 10; the fall needed for 10× | this draft | **new** |
| The unreachable rule and cash's undefined p\* | this draft | **new** |
| Check (b) and the order of work | this draft | **new** |
| Question 1: σ_real 65%, the substitute rule, strike-only expiry treatment, the three verdicts | this draft | **new** |
| Question 2: σ_real 80% (on §4's frozen axis), the −40% tripwire | this draft | **new** |
| B at f ∈ {0.33, 0.5, 0.67}, description only | this draft | **new**, description |
| The forward overlay | this draft | **new**, description |
| Labelled expectations for Questions 1 and 2; the drift-asymmetry and other new caveats | this draft | **new**, non-binding |

**Why each new number, without outcomes:**
- **σ_real 65% and 80%.** At the 11-10 draft's 50%, the 25%-OTM put is not bounded (table below). 65% is the regime
  where a within-expiry strike that clears 10× exists. 80%, already on §4's frozen σ_real axis, is the regime where
  none does at 270 d.
- **The −40% corner alone for the tripwire.** The −80% corners are settled by a Jensen bound (block text), so they
  carry no information.
- **100,000 paths.** Set by the resolution the 2-pp and 5-pp bars need.
- **f ∈ {0.33, 0.5, 0.67}.** Printed only, so no f is chosen.

## Blindness statement

- Before writing either version, the drafter read the strategy review, which shows the 12-21 marks of the open
  puts. No rule, bar or cell here uses them.
- The drafter computed only closed-form Black-Scholes quantities:
  - M_max;
  - the substitute strike and its maximum pre-stop mark;
  - caps by tenor;
  - the Jensen lower bound at μ = −80%.

  It also made a mental at-the-money approximation, behind the Question 2 expectation.
- No harness run. No p\*, E_w or harness E_r was computed. No mark, multiple or P&L by class.
- DB reads (read-only) were entry-time counts and the outside-frame tag.

## Design arithmetic (model only; Black-Scholes put, spot 100, r = 4%, no data)

M_max = K ÷ P at 270 d, by σ_real and s (the long leg at σ_real + s):

| σ_real | s | at 15% OTM | at 25% | at 40% | smallest OTM with M_max > 10 at 270 d |
|---|---|---|---|---|---|
| 50% | 0 | 10.3 | 15.5 | 37.2 | 25% (not bounded) |
| 50% | +5 | 8.8 | 12.6 | 26.9 | 25% (not bounded) |
| 50% | +10 | 7.7 | 10.5 | 20.5 | 25% (not bounded) |
| 65% | +5 | 6.1 | **7.9** | 13.3 | **≈ 32.6%** (K 67.43, P 6.74; take level 67.42 > the most it can be marked before the stop, 67.27) |
| 80% | +5 | 4.7 | **5.7** | 8.4 | **none within 40%** |
| 100% | +5 | 3.6 | 4.1 | 5.4 | none within 40% |

**Tenor** (s = +5). The smallest OTM with M_max > 10, by days to expiry:

| σ_real | 180 d | 200 d | 230 d | 270 d | 300 d | 365 d |
|---|---|---|---|---|---|---|
| 65% | 25% | 25% | 28.2% | 32.6% | 35.6% | none |
| 80% | 33% | 36.1% | none | none | none | none |

So a live K ÷ P filter, ranked by strike distance and then tenor, would pick a shorter expiry. At 65% that is the 25%
strike at ≤ 200 d; at 80%, a ~33% strike at ~180 d.

## Sample sizes (counts only; entry-time fields; DEV DB read-only, 2026-12-22)

Counts are bounded put / unbounded put / call, by expiry month. The null books time-stop on the first trading day at
or under 21 DTE. "+2" is ATKR and IRDM (calls, unmarked since delisting, #586). "ITM" marks rows outside the frame
(STUB in Apr-27, KLAR in Aug-27, both in-the-money puts) that are included in the bounded count.

| Expiry → time stop | Real | Shadow | 3A | 3B (calls only) |
|---|---|---|---|---|
| Jan-27 → 12-28 | 0 / 0 / 1 (PL) | 5 / 2 / 12 +2 | 5 / 2 / 12 +2 | 25 +2 |
| Feb-27 → 01-29 | – | 1 / 1 / 3 | 1 / 1 / 3 | – |
| Mar-27 → 02-26 | – | 1 / 2 / 4 | 1 / 2 / 4 | 5 |
| Apr-27 → 03-29 | – | 1 (ITM) / 0 / 0 | 2 (1 ITM) / 0 / 0 | 2 (1 ITM call) |
| May-27 → 04-30 | 2 / 0 / 0 (FLNC, RDW) | 0 / 1 / 1 | 0 / 1 / 1 | 3 |
| Jun-27 → 05-27 | 0 / 0 / 1 | 3 / 0 / 4 | 2 / 0 / 4 | 6 |
| Jul-27 → 06-25 | 1 / 0 / 0 (UUUU) | – | – | – |
| Aug-27 | – | 1 (ITM) / 0 / 0 | 1 (ITM) / 0 / 0 | – |
| Sep-27 | 0 / 0 / 1 | 0 / 0 / 1 | 0 / 0 / 1 | – |

- **In-frame bounded puts:** 10 in shadow and 10 in 3A (12 each with STUB and KLAR); 3 in the real book.
- **Cumulative in-frame bounded puts at each batch:**
  - shadow: 5, 6, 7, 7, 7, then **10 at 2027-05-27**;
  - 3A: 5, 6, 7, 8, 8, then **10 at 05-27**;
  - the real book never reaches 10 on the current book.
- New entries from 2027-01-04 add to these counts.
- CCJ (P65 at 6.50, exactly 10.0×) counts as bounded under "≤ 10".
- Excluded: 3A's one `voided` row and the real book's 14 `cancelled` rows. 3B's outside-frame calls are UROY (Jan)
  and STUB (Apr).

## Follow-up for B (described here, not built): record the peak mark

- **Gap.** B's real question is forward: how often does a bounded position reach a given fraction of its cap and
  then give it back before the stop? The DB cannot answer it, because every position table keeps only the latest
  `mark` and `marked_at`.
- **Proposal, a separate issue with its own review and no record change:**
  - add the running peak mark and its timestamp to the real, shadow and fixed-basket position rows, updated on each
    L2 tick from the mark the monitor already reads;
  - alternatively, add a small daily mark-snapshot table, which also serves #453's interim reads.
- **Use.** Once it accrues, a B pre-registration can be written against forward data:
  - the share of bounded positions whose peak reached f × K before the stop;
  - their realized multiple against the peak.

  Any lower-take rule would then rest on observed give-backs rather than a constant-drift model.
- **Timing.** The peaks of positions that resolve before it ships are lost. That argues for building it soon, not
  for a rule now.

## What this does not decide

- Any live rule: a fired question earns a draft only, under a separate word.
- B in any form (description and telemetry only).
- A tenor-moving eligibility rule (printed, not tested).
- Option C, except as the plain-language meaning of the Question 2 tripwire.
- Debit verticals capped by width ÷ debit (the 11-03b rule: calls only, inert).
- The 10× take for unbounded structures, the gate, sizing, caps, the time stop.
- Cells 2–4 of the 11-10 v3 draft (#476).
- Anything about open positions: a selection rule acts at entry only.
- The settlement of ATKR and IRDM (#586).

## Limits

- **A model, not the market:** the bias list and the caveats in the block. Their net direction for Rule P is no
  longer one-sided.
- **Mechanics only:** p\* says how accurate judgment must be, never how accurate it is (§1, the three walls). No
  backtest of the council (guardrail 6).
- **The overlay is thin:** under n = 10 per class and book until late May 2027, one market regime (entries
  June–December 2026), and shadow and 3A are one sample.

## Code that must exist before any read

None of it is on `main`: there is no `calibration/v3.py`, `Structure` has no `long_skew_volpts`, and no bounded-class
read exists.
1. **The harness, before the frozen run.**
   - Code: `calibration/v3.py` for this cell only, with the engine additions listed in the block.
   - Tests in `tests/test_calibration_v3_put.py`, on **hand-built paths only**:
     - L never takes when M_max ≤ 10;
     - the substitute is the smallest clearing moneyness within the expiry;
     - the B take fires at mark ≥ f × K and not before;
     - both friction columns, including the leg-aware expiry branch;
     - the unreachable rule and cash's undefined p\*;
     - the paired bootstrap on a toy sample;
     - the long leg priced and marked at σ_entry + s.
   - Written and reviewed after the freeze commit.
   - No smoke run at reduced paths, and no p\* on any deciding cell before the frozen run.
   - Runtime: the engine is scalar Python. 100,000 paths across the deciding cells is hours, not minutes. Accepted:
     vectorizing would change the draw order and break check (a).
2. **The overlay, before its first read.**
   - A read-only script (proposed `scripts/probe_bounded_class.py`) that opens the DB with `?mode=ro`, classifies
     rows from entry-time fields, applies the outside-frame tag and the two-column band, and prints the floor
     wording.
   - A test on a synthetic in-memory SQLite.
   - The resolved rows stay in the DB, so nothing is lost by waiting for it.
3. **The peak-mark telemetry** (above): its own issue, independent of this freeze.

## What the operator decides

1. **Freeze as written,** after #590 merges, by a dated word.
2. **Change a new pin first:**
   - the Question 1 vol (65%);
   - the Question 2 tripwire, or striking it;
   - the 100,000 path count.

   Each change needs a reason that does not use the books.
3. **Strike Question 1 or Question 2.** Striking both leaves Rule P and descriptions only. Decision 6's D then
   stands with no instrument behind A, which is the most likely end state in any case.
