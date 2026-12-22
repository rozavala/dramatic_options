# 2026-12-22 — Calibration v3, cell 1 (puts and the payoff cap): DRAFT to freeze before the 12-28 batch

> **Status: DRAFT, PROPOSED, not frozen. Issue #460; strategy review Decision 6 (#590); the older copy of this cell
> is in draft PR #476.** Nothing here is in force. No code, config, prompt, gate or frozen number changes with this
> record, and no harness was run for it.
>
> **What the operator decides:** freeze the block below by a dated word, before **Mon 2026-12-28** (the day the null
> books' January positions close at the 21-DTE time stop). On the word, the block is pasted verbatim into
> `PREREG_CONVEXITY_CALIBRATION.md` §4 after the 2026-11-03 v2 FINDING, with `XX` set to the freeze date, and
> committed **before any v3 code**. That commit is the blind anchor the finding cites, as `51d9b7d` was for v2.
> "Frozen" means: the dated operator word, plus that commit, plus a block whose sha256 matches the one below.
>
> **Block sha256** (the lines between the two markers, exclusive):
> `69bb5b22812a016de38a9433f8595868f20ce7a2130010d8de3f91d4862339ba`
> Check: `sed -n '/^<!-- BEGIN PROPOSED BLOCK -->$/,/^<!-- END PROPOSED BLOCK -->$/p' records/2026-12-22_calibration_v3_put_cell_DRAFT.md | sed '1d;$d' | sha256sum`

---

## The freeze in one read

- **The question.** For a long put whose maximum value cannot reach the 10× profit-take (strike ÷ premium ≤ 10), is
  the book better off with **A**, an entry-eligibility rule (move the strike out to one that can reach 10×, or hold
  nothing), with **B**, a lower profit-take for bounded positions (take at half the strike), or with **neither**?
  Rule P, the 11-10 draft's question (does the put sleeve need more judgment than the call sleeve?), rides along
  unchanged.
- **The instrument.** The existing Monte-Carlo payoff harness (`calibration/engine.py`), not the books. No position,
  mark or realized value enters it. Puts at 25% OTM, 270 d, put skew +5 vol points; two volatilities chosen so the
  put is bounded: 65% (A moves the strike out) and 80% (A holds nothing). Both path models (GBM, Merton jumps) and
  two strengths of a right bearish thesis (−40%, −80% a year).
- **The statistic.** p\*, the thesis accuracy at which the position breaks even (v2's thesis-state break-even, lower is
  better), on paired paths for L (the live rule), A and B.
- **The decision lines.**
  - **B is a candidate** if p\*(B) is at least 2 pp below p\*(L) in all eight corners.
  - **A is a candidate** if, at 65%, p\*(A) is at least 2 pp below p\*(L) in all four corners, **and**, at 80%,
    p\*(L) is more than 5 pp above the matched call's p\* in all four corners (the put needs materially more
    judgment than the call sleeve's own bet, so holding nothing is better by the sleeve's own standard).
    One branch alone is PARTIAL, not a candidate.
  - **Neither** → option D stands as the answer; no rule change; not re-run at another bar.
  - **Both** → both reported; the operator picks; no rule picks.
- **The look.** One frozen run (5,000 paths, seed 7), once, after the v3 code is written, reviewed and merged.
  Nothing is computed on a deciding cell before it. Target: the finding by Fri 2027-01-15.
- **What a pass earns.** Only the right to draft a live amendment. It needs a separate dated word, lands at a
  first-Monday boundary no earlier than **2027-02-01**, and is record-segmenting (A: a `convexity_gate` key; B: a
  `convexity_exits` key; both move `frame_version`). B would apply only to positions opened from its boundary on.
- **The books.** A forward overlay reports the bounded class per book at each batch. It is description only and
  cannot trigger or veto anything. It stays under the read-layer floor (n ≥ 10) until the 2027-05-27 batch.

## The proposed block (paste verbatim on the operator's word)

<!-- BEGIN PROPOSED BLOCK -->
**Amendment 2026-12-XX — calibration v3, cell 1: puts and the payoff cap (written BLIND, committed before any v3
code or v3 number exists; issue #460; strategy review Decision 6, option D, operator word 2026-12-22 on #590).**
Motivation: #460 cell 1, and Decision 6. A long put is worth at most its strike K, so its best gross multiple is
K ÷ premium; where that is at or under the 10× profit-take, the take can never fire and the position leaves only by
the 21-DTE time stop or at expiry. This cell answers two structure questions on the existing harness, payoff
mechanics only (§1): **Part 1, Rule P** (as drafted 2026-11-10): does the put sleeve need materially more judgment
than the call sleeve? **Part 2, Rules PA and PB** (new): for a bounded put, is the book better served by **A**, an
entry-eligibility rule (the maximum multiple must exceed the profit-take), by **B**, a lower profit-take for bounded
structures, or by **neither**? None is an edge claim, and none changes a live parameter. A rule that passes earns
only the right to DRAFT a live amendment, which needs the operator's word. Cells 2–4 of the 2026-11-10 v3 draft
(tenor fallback, add-to-winners, re-strike; draft PR #476) are not part of this amendment and stay unfrozen.

*Common settings (the 2026-11-10 v3 draft's, unchanged unless stated):* σ_entry = 1.0 × σ_real; r = 4%; tenor 270 d;
the live exit (profit-take when the gross mark reaches 10× the entry premium, OR the time stop at 21 DTE, else expiry
at intrinsic); round-trip cost 5% of premium on every close (none on a worthless expiry); seed 7; 5,000 paths per
cell and thesis state; both path models, GBM and Merton (λ = 2/yr, log-jump N(0, 0.20), variance-matched,
drift-compensated); paths **paired** (the same seed gives the same price paths in every variant compared). Thesis
state: right-state drift μ_right ∈ {−40%, −80%} `[PIN, 11-10]`, wrong-state μ_wrong = +10% `[PIN, 11-10]`; each state
is run on its own (p_right = 1, then 0); E_r and E_w are the mean multiple M in each; **p\* = (1 − E_w)/(E_r − E_w)**,
v2's thesis-state break-even. M is per dollar deployed: the live book sizes flat by slots, so a cheaper contract buys
more contracts for the same dollars. The long put is priced and marked at σ_entry + s, s in vol points.
- **Unreachable p\*** `[new]`: where E_r ≤ E_w, or p* ≥ 1, p* is recorded as "unreachable". An unreachable p* ranks
  worse than any number; "unreachable − 2 pp" is still unreachable; two unreachable values never pass a rule.
- **Reproducibility checks; the run is void if either fails.** (a) `[11-10]` v2's GBM hold cell reproduces mean M
  1.22, p99 14.4 and p* 0.1867. (b) `[new]` at σ_real = 50% and s = +5 the 25%-OTM put is not bounded, so variants A
  and B below must equal L path for path.

*Maximum multiple and "bounded"* `[new wording; the 11-10 draft printed (K − cost)/premium and wrote "< 10"]`. For a
long put struck at K and bought at premium P, **M_max = K ÷ P** (gross: the profit-take reads the gross mark). The
net figure (K − cost) ÷ P is printed beside it. A put is **bounded** iff **M_max ≤ 10** (the profit-take multiple):
before expiry a put's mark is below K, so at exactly 10 the take still cannot fire.

**Part 1 — Rule P (the 2026-11-10 draft's cell 1, verbatim but for one marked note; σ_real = 50%, its common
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
*[12-22 note: for classification, M_max and "bounded" are as defined above (gross K ÷ P, bounded at ≤ 10);
the net figure is still printed.]*
**Rule P:** a **dated operator look at the bearish sleeve** opens iff, at 25% OTM and s = +5, under
**both** path models and **both** μ_right, p*(put) − p*(call) > 5 pp `[PIN]`. The look covers whether
bearish theses keep the call sleeve's admission and sizing. Otherwise the result is "no put penalty at
this bar", reported and closed. Either verdict also reports p*(put) − p*(call) at s = 0 and s = +10.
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

**Part 2 — the payoff cap: Rules PA and PB** `[new 12-22]`.

*Variants* (put, target 25% OTM, 270 d, s and σ_real as the cell states, paired draws):
- **L (live; "neither").** The target put with the live exit. A bounded L can leave only by the time stop or expiry.
- **A (eligibility).** If the target put is not bounded, A = L. If it is bounded, the strike moves out to the
  **smallest moneyness in (25%, 40%]** (40% is the live ceiling, `max_otm_moneyness`) whose M_max > 10, solved on a
  continuous strike to 0.1 pp, bought with the same dollars, live exit. If no such strike exists, **no position**:
  the slot's dollars stay as cash, M = 1 in both states.
- **B (bounded take).** If the target put is not bounded, B = L. If it is bounded, the profit-take fires when the
  mark reaches **f × M_max × P = f × K**, with **f = 0.5** `[PIN, new]` (the put is worth half its strike). Time stop
  and expiry as live.

*Deciding cells* `[PIN, new]`: s = +5 (Rule P's matched skew) at two volatilities, chosen from the model's own
arithmetic (Black-Scholes at r = 4%, 270 d, no position data):
- **σ_real = 65%** (long leg at 70%): the 25%-OTM put is bounded (M_max ≈ 7.9×) and a strike with M_max > 10 exists
  near 32.6% OTM, so **A moves the strike out**.
- **σ_real = 80%** (long leg at 85%; 80% is on §4's frozen σ_real axis): the put is bounded (≈ 5.7×) and no strike
  within 40% OTM exceeds 10× (≈ 8.4× at 40%), so **A holds no position**.

Each cell has four corners: {GBM, Merton} × μ_right ∈ {−40%, −80%}.

*Matched call for A's no-position branch:* the Part 1 matched call (call, 25% OTM, 270 d, s = 0, μ_right ∈ {+40%,
+80%}, μ_wrong = −10%), run at the cell's σ_real on the paired draws.

**Rule PB (B): CANDIDATE** iff, in all eight corners (both σ_real, both path models, both μ_right),
**p\*(B) ≤ p\*(L) − 2 pp** (the 2-pp bar of the 11-10 draft's Rules T2, A and X).

**Rule PA (A): CANDIDATE** iff both branches pass in all four of their corners:
- *move out* (σ_real = 65%): **p\*(A) ≤ p\*(L) − 2 pp**;
- *no position* (σ_real = 80%): **p\*(L) − p\*(matched call) > 5 pp** (Rule P's bar). Holding cash beats L exactly
  when judgment accuracy is below p*(L). The sleeve's own design bet sets the reference: a bounded put that needs
  more than 5 pp above the call's p* is refused by the sleeve's own standard.

If one branch passes and the other fails, PA reads **PARTIAL: not a candidate**. The passing branch may be
pre-registered again on its own; it is never drafted from this run.

*What each outcome means:*

| PA | PB | Meaning |
|---|---|---|
| CANDIDATE | not | Draft A: an eligibility amendment (PREREG_THEMATIC_CONVEXITY §3 / structure selection): among admitted strikes, a long put is eligible only if strike ÷ premium > the profit-take multiple; otherwise the nearest-to-target eligible strike that clears it, else no structure. |
| not | CANDIDATE | Draft B: a §6a amendment: for a bounded structure, the profit-take fires at f = 0.5 of its maximum value (half the strike for a put). f is not re-chosen. |
| CANDIDATE | CANDIDATE | Both are reported with their p* gains side by side. The operator picks A, B or neither; no rule picks. |
| not or PARTIAL | not | Decision 6's option D stands as the answer at this bar: no rule change, and bounded positions keep being read as their own class. The question is not re-run at a different bar or on a different grid (v2 precedent). |

*Any draft this earns* is a separate dated amendment. It needs the operator's word and lands at a first-Monday
boundary (#470) no earlier than **Mon 2027-02-01**. It is record-segmenting: A adds a `convexity_gate` key, B a
`convexity_exits` key, and both blocks are hashed in `frame_version`. A acts in structure selection, so it applies
identically in the real, shadow, 3A and 3B books (the contrasts stay paired), at entry only. B applies only to
positions opened on or after its boundary: §6a forbids changing an exit to rescue a specific position, and today's
open bounded puts are in view.

*Reported, description only (none moves a verdict):* every variant at s ∈ {0, +5, +10} × σ_real ∈ {50%, 65%, 80%,
100%}; B at f ∈ {0.33, 0.67} beside 0.5; per variant mean M, median, p99, P(M ≥ 1), P(total loss), E_r, E_w, p*, the
exit mix (take / time stop / expiry) and the take rate by state; A's substitute moneyness and no-position share;
M_max gross and net; and, at the deciding corners, a paired bootstrap 95% interval (1,000 resamples of paths, seed 7)
on p*(variant) − p*(L).

*Looks and multiplicity.* **One look:** one frozen run, after the v3 code merges. Nothing is computed on any
deciding cell before it; the code's tests use hand-built paths only. Two rules, each a conjunction over all of its
corners (conservative), so no further correction is applied. A void run is fixed and re-run, and the void output is
recorded beside the finding. No position, mark or realized value enters the harness, so the run may happen before or
after any resolved batch. It is frozen before 2026-12-28 so that its method and decision lines cannot be shaped by
how that batch realizes. Target: the finding recorded by Fri 2027-01-15, in time for a 02-01 draft; if later, the
earliest boundary moves to 03-01.

**Part 3 — the forward overlay (description only; it decides nothing)** `[new 12-22]`. The role §2's Mode B plays
for the payoff transfer function: a reality check on the bounded class, never a distribution to tune against.
- **Books:** real (`convexity_positions`, filled rows; `cancelled` rows never filled and are excluded), shadow
  (`shadow_positions`), 3A and 3B (`fixed_basket_positions`, `book` = `union_nogate` / `basket_nogate`); `voided` rows
  excluded. 3B holds calls only, so it has no put class.
- **Classes, fixed at entry from entry-time fields only:** *bounded put* (a long put, no short leg, strike × 100 ÷
  `entry_premium_per_contract` ≤ the profit-take multiple in force at entry), *unbounded put*, *call*. A vertical (a
  row with a short leg) is its own class, bounded by width ÷ debit; none is open today.
- **Resolved** means closed by the system's own exit (profit-take, time stop, expiry), at the realized multiple it
  booked. Point-in-time: rows are read as booked, never re-marked or restated. Rows entered under a different
  `frame_version` are a separate segment.
- **Marks:** the null books book time stops at the indicative mid; the real book sells at the bid, on OPRA from
  2027-01-04 (#584). A null-book time stop at the mark overstates a sale at the bid. Books are reported side by side,
  never pooled. Shadow and 3A hold mostly the same contracts: one sample, never added together.
- **Delisted names (#586):** a row on a delisted or acquired underlying is excluded from the resolved counts while
  it is unsettled and listed by count; it enters only when #586's settlement rule resolves it, flagged. Today these
  are ATKR and IRDM, calls in every book, so no put class contains one.
- **When:** at each batch (null books: 2026-12-28, 2027-01-29, 02-26, 03-29, 04-30, 05-27, and later; the real book's
  bounded puts at their own resolutions, first 2027-04-30). Per book and class: resolved n, distinct clusters, exit
  mix, median and pooled realized multiple, and the share at ≥ 1×.
- **Floor:** below n ≥ 10 resolved in a class and book with ≥ 3 distinct clusters (the read-layer floor,
  `records/2026-07-04_read_layer_pins_PREREG_DRAFT.md` §3) the overlay prints counts and exit paths only, with the words
  "accruing — below the pre-registered floor".
- The overlay cannot trigger, veto or re-open Rules P, PA or PB. A draft that PA or PB earns shows it beside the
  harness numbers.

*Standing caveats (beside Part 1's model-bias list, which applies to every part):* constant σ through each leg's life (no vol
path, no leverage effect), so a bounded put's mid-life marks are understated in the right state and B's take fires
less often in the harness than it would live; continuous strikes (a live chain is discrete, so A's live substitute is
the nearest listed strike that clears the bar); one tenor (270 d) where the live window is 180–365 d; s held fixed
through life.

*Engine:* `Structure.long_skew_volpts` (the long leg at σ_entry + s, entry and marks); `max_multiple` (gross and
net); the bounded-take level (B) and the substitute-strike solver (A); a no-position variant; p* with the unreachable
rule. Outputs go to `data/calibration/<ts>/calibration_v3_put.{json,md}`. The finding is appended below this amendment
with the date, the freeze commit, the code commit and the three verdicts (P, PA, PB).
<!-- END PROPOSED BLOCK -->

---

## Provenance: what predates this draft and what is new

| Item | Source | Status |
|---|---|---|
| The common settings (σ_entry = 1.0 × σ_real, r, cost, seed 7, 5,000 paths, GBM + Merton, paired paths) | v2 (frozen 2026-11-03), carried by the 11-10 v3 draft | predates |
| v2 reproducibility check (1.22 / 14.4 / 0.1867) | 11-10 draft | predates |
| p\* = (1 − E_w)/(E_r − E_w), thesis states run separately | v2 Rule S, 11-10 draft | predates |
| Part 1 entire: moneyness 15/25/40%, s ∈ {0, +5, +10}, μ_right {−40%, −80%}, μ_wrong +10%, μ sweep, the matched call, Rule P and its **5-pp** bar, the bias list | 11-10 draft cell 1, verbatim | predates (one marked note added) |
| The **2-pp** improvement bar | 11-10 draft Rules T2, A and X | predates, reused |
| The **5-pp** bar in PA's no-position branch | Rule P | predates, reused in a new place |
| Option A and B as the alternatives, D as the default | strategy review Decision 6 (#590) | predates |
| "Bounded" = gross K ÷ P **≤** 10 | this draft | **new** (a wording fix, below) |
| The unreachable-p\* rule | this draft | **new** |
| Reproducibility check (b), the identity at σ_real = 50% | this draft | **new** |
| Variants L / A / B; A's substitute rule (smallest moneyness in (25%, 40%] with M_max > 10, else cash) | this draft, from the live selector (nearest to target, 40% ceiling) | **new** |
| **f = 0.5** for B | this draft | **new** |
| The deciding cells **σ_real = 65% and 80%** at s = +5 | this draft | **new** |
| Rules PA and PB, the outcome table, PARTIAL | this draft | **new** |
| Description grid (σ_real 50–100%, f 0.33 / 0.67, bootstrap intervals) | this draft | **new**, description only |
| The forward overlay (Part 3) | this draft; its floor is the frozen read-layer floor (2026-07-04 §3) | **new** |
| The target date 2027-01-15 | this draft | **new**, scheduling only |

**Why each new number, without outcomes:**
- **f = 0.5.** B needs one take level, and the review flagged that picking it is a free number. A single primary
  value avoids a search: half the maximum, the midpoint of the reachable range, which for a put is "the put is worth
  half its strike". The neighbours 0.33 and 0.67 are printed, not ruled on.
- **σ_real = 65% and 80%.** At the 11-10 draft's σ_real = 50%, the 25%-OTM put is not bounded (table below), so that
  draft cannot answer A vs B. The two cells are where, in the model, a 25%-OTM put at s = +5 is bounded: 65% is the
  regime where A moves the strike out, 80% (already on §4's frozen σ_real axis) the regime where A holds nothing. They
  come from Black-Scholes arithmetic, not from any position.
- **The A rule's shape** copies the live selector: nearest to the 25% target among admitted strikes, inside the 40%
  ceiling (`max_otm_moneyness`). For a put, M_max rises with distance from the money, so "nearest to target that
  clears 10×" is the smallest moneyness above 25% that clears it.
- **The no-position branch's reference** is the call, because holding cash has no p\*; L beats cash exactly when
  accuracy exceeds p\*(L), so the bar has to be some accuracy the sleeve already accepts. The matched call is the
  sleeve's design bet; 5 pp is Rule P's existing bar.

**Blindness statement.** Before writing this, the drafter read the strategy review, which shows the 12-21 marks of
the open puts. No threshold here uses them: every number either predates this draft or is justified above from the
model or the live selector. Model quantities computed for the design: M_max (Black-Scholes) only, in the table below.
No harness run, no p\*, no mark, multiple or P&L by class was computed. The sample sizes below are entry-time counts.

## Design arithmetic (model only; Black-Scholes put, spot 100, r = 4%, 270 d, no data)

Gross M_max = K ÷ P of the 25%-OTM put by σ_real and s (the long leg at σ_real + s), and the smallest moneyness at
which M_max > 10:

| σ_real | s | M_max at 15% | at 25% | at 40% | smallest OTM with M_max > 10 |
|---|---|---|---|---|---|
| 50% | 0 | 10.3 | 15.5 | 37.2 | 25% (not bounded) |
| 50% | +5 | 8.8 | 12.6 | 26.9 | 25% (not bounded) |
| 50% | +10 | 7.7 | 10.5 | 20.5 | 25% (not bounded) |
| 65% | +5 | 6.1 | **7.9** | 13.3 | **≈ 32.6%** |
| 80% | +5 | 4.7 | **5.7** | 8.4 | **none within 40%** |
| 100% | +5 | 3.6 | 4.1 | 5.4 | none within 40% |

So the 11-10 draft's Rule P cell (σ_real = 50%, 25% OTM, s = +5) is not bounded, and only its 15%-OTM description
cells at s ≥ +5 are.

## Sample sizes (counts only; entry-time fields; DEV DB read-only, 2026-12-22)

Bounded put / unbounded put / call, by expiry month (the null books' time stop falls on the first trading day at or
under 21 DTE). "+2" is ATKR and IRDM (calls, unmarked since delisting, #586).

| Expiry → time stop | Real | Shadow | 3A | 3B (calls only) |
|---|---|---|---|---|
| Jan-27 → 12-28 | 0 / 0 / 1 (PL, orphaned to 01-15) | 5 / 2 / 12 +2 | 5 / 2 / 12 +2 | 25 +2 |
| Feb-27 → 01-29 | – | 1 / 1 / 3 | 1 / 1 / 3 | – |
| Mar-27 → 02-26 | – | 1 / 2 / 4 | 1 / 2 / 4 | 5 |
| Apr-27 → 03-29 | – | 1 / 0 / 0 | 2 / 0 / 0 | 2 |
| May-27 → 04-30 | 2 / 0 / 0 (FLNC, RDW) | 0 / 1 / 1 | 0 / 1 / 1 | 3 |
| Jun-27 → 05-27 | 0 / 0 / 1 | 3 / 0 / 4 | 2 / 0 / 4 | 6 |
| Jul-27 → 06-25 | 1 / 0 / 0 (UUUU) | – | – | – |
| Aug-27 | – | 1 / 0 / 0 | 1 / 0 / 0 | – |
| Sep-27 | 0 / 0 / 1 | 0 / 0 / 1 | 0 / 0 / 1 | – |
| **Total** | **3 / 0 / 3** | **12 / 6 / 25 +2** | **12 / 6 / 25 +2** | **41 +2** |

- Bounded here uses ≤ 10, so CCJ (P65 at 6.50, exactly 10.0×) counts as bounded: 12 in shadow, where the review's
  "< 10" count is 11.
- On the current open book the bounded-put class reaches n = 10 in shadow and 3A only at the **2027-05-27** batch
  (cumulative 5, 6, 7, 8 or 9, 8 or 9, 11), and never in the real book. The 12-28 batch carries 5 bounded puts per
  null book. New entries from 2027-01-04 add to these counts.
- 3A's one `voided` row and the real book's 14 `cancelled` rows are excluded.

## What this does not decide

- Any live rule: A and B are drafted only on a pass, under a separate word.
- Option C (no bearish entries) and Rule P's look, beyond opening it.
- Debit verticals capped by width ÷ debit (the 11-03b vertical rule, calls only and inert). A vertical cell needs its
  own rule.
- The 10× profit-take for unbounded structures, the gate, sizing, caps, the time stop.
- Cells 2–4 of the 11-10 v3 draft (#476).
- Anything about the currently open positions: A acts at entry, and B would apply only from its boundary.
- How the delisted ATKR and IRDM rows settle (#586).

## Limits

- A model, not the market: constant vol through life, no leverage effect, symmetric jumps, no borrow or dividends
  (Part 1's bias list), continuous strikes, one tenor.
- Mechanics only: p\* says how accurate judgment must be, never how accurate it is (§1, the three walls). No backtest
  of the council (guardrail 6).
- The overlay is small (n under 10 per class and book until late May 2027), one market regime (entries
  June–December 2026), and shadow and 3A are one sample.

## Points in the existing draft that look wrong or ambiguous (flagged; no threshold changed)

1. **The 11-10 cell cannot answer A vs B as written.** At its σ_real = 50%, the 25%-OTM put's M_max is 15.5×, 12.6×
   and 10.5× at s = 0, +5 and +10, so the 10× take is reachable in every Rule P cell. Rule P is still a valid question
   (a put penalty from skew and the zero bound), but it is not the payoff-cap question. Part 2 adds the bounded cells
   instead of moving Rule P's.
2. **M_max = (K − cost)/premium** mixes units (cost is 5% of premium, so it is K/P − 0.05) and is the net figure,
   while the profit-take reads the gross mark. Classification here uses gross K ÷ P; the net figure is still printed.
3. **"< 10" should be "≤ 10".** Before expiry a put's mark is below its strike, so a put at exactly 10× cannot fire
   the take either. The strategy review's option A ("maximum multiple **≥** the profit-take multiple", also in the
   12-22 §6a reading note on #590) would admit such a contract; an A draft should say "> 10". CCJ (10.0×) is the
   live case.
4. **No rule for an undefined p\*.** The 11-10 draft does not say what happens when E_r ≤ E_w or p\* ≥ 1, which is
   likely for a tightly bounded put. Added as the unreachable rule.
5. **Freezing one cell splits v3.** The 11-10 draft says to freeze its whole block verbatim, or strike a cell whole.
   Freezing cell 1 now leaves cells 2–4 as a later, separate amendment, so the 11-10 instruction no longer holds as
   written. #476's copy of cell 1 should be reconciled (struck, pointing here) when #476 is next touched.
6. **Rule P's 5-pp bar and the 2-pp bar are unfrozen pins from 11-10.** They predate the 12-28 batch and every v3
   number, but they were never frozen; freezing this block freezes them for this cell only.

## Code that must exist before any read

Neither part's code is on `main` (no `calibration/v3.py`; `Structure` has no `long_skew_volpts`; no bounded-class
read anywhere).
1. **Harness (before the frozen run):** `calibration/v3.py` for this cell only, with the engine additions listed in
   the block; tests in `tests/test_calibration_v3_put.py` on **hand-built paths**: B's take fires at mark ≥ f × K and
   not before; L never takes when M_max ≤ 10; A picks the smallest clearing moneyness and holds cash when none is
   within 40%; A = B = L path for path when not bounded; the long leg is priced and marked at σ_entry + s; the
   unreachable-p\* rule. Written and reviewed **after** the freeze commit and before any run. The tests may not
   compute p\* on a deciding cell, and there is no smoke run at reduced paths (v2 allowed one; here it would reveal
   the answer before the code is frozen).
2. **Overlay (before its first read):** a read-only script (proposed `scripts/probe_bounded_class.py`) that opens the
   DB with `?mode=ro`, classifies rows from entry-time fields and prints Part 3's table with the floor wording; a
   test on a synthetic in-memory SQLite. Its first read waits for its merge. The 12-28 rows stay in the DB, so nothing
   is lost by waiting.

## What the operator decides

1. **Freeze as written** (a dated word before 12-28). Then the block is pasted into PREREG_CONVEXITY_CALIBRATION §4
   and committed before any v3 code.
2. **Change a new pin first:** f = 0.5; the deciding σ_real 65% / 80%; the 5-pp reference in PA's no-position branch;
   PARTIAL handling. Each change must carry a reason that does not use the books.
3. **Strike Part 2 or Part 3.** Striking Part 2 leaves Decision 6's A vs B without an instrument; D then stands
   without a test.
