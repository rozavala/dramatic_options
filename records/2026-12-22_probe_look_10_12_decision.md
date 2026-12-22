# 2026-12-22 — The §10.12 probe look: both reads, the RDW `include=false` question, carry confirmation (decision)

**Status: DECIDED 2026-12-21 (US-Eastern; operator word "Sure, A makes sense", on draft PR #589): option A on Q1
and option A on Q2.** The record was drafted 2026-12-22 UTC (the evening of 12-21 ET), hence the file date. The word
was relayed to CC through the session lead; this record did not hear it directly.
PREREG_COUNCIL_GATE_SEPARATION §10.12 (the council repeat-read probe, Arm A; full pre-registration
`records/2026-11-14_council_repeat_probe_armA_PREREG.md`) pins **one look** after the segment. That look reads Read 1
and Read 2, includes the persistence watch's trigger if it fires, and settles two questions: the RDW backfill
`include=false` question, and whether a carry waits for the next L1's read. Outcomes the PREREG decides mechanically
are marked **"per §10.12, pre-stated"**. The two judgements were drafted as options with a recommendation; the
operator chose the recommendation on both. **F2 (switching the pack capture off) stays a proposal, not decided.**
No code, config or council prompt changes. Q1 A changes only the nightly grade's wording (§9, F3).

## 1. What the probe was, and what it pre-stated

- **What it measured:** after each L1, a separate unit re-asked the **strategist only** k = 5 times per name. Each
  repeat used the same night's captured `ContextPack`, the stored proposer and adversary outputs, and the recorded
  presentation order, with the record's post-processing. So it measures the strategist's run-to-run agreement with
  its own verdict of record, **on fixed evidence and a fixed debate**.
- **Segment:** the 10 L1 sessions Mon 2026-12-07 → Fri 2026-12-18 (boundary B). It stops itself after 10.
- **Read 1 (entry), pre-stated (prereg §6):** floor-contact names are those with a verdict of record ≥ MODERATE or
  at least 1 of 5 repeats ≥ MODERATE. If fewer than **70%** of them have a verdict of record (≥ floor yes/no) equal
  to the 5-repeat majority, a dated look at a k-read entry rule is owed. It needs **≥ 5** floor-contact names;
  otherwise it is "not evaluable" and triggers nothing. Prereg §6: "'Not evaluable' is a likely outcome and is itself
  the answer that the floor is rarely in play."
- **Read 2 (include), pre-stated (prereg §6):** pooled over all probed name-sessions (≥ 30). *"If majority match on
  `include` is below 80%, a single `include=false` read is not treated as reversing an entry, and the RDW question,
  as STANDING_STATE routed it, is decided against counting a lone read."*
- **Blind expectation (prereg §6, pinned):** most names LOW of record and stay LOW; at floor contact, 1–2 of 5
  repeats reach MODERATE; Read 1 majority match 40–80% or not evaluable; Read 2 `include` majority match 75–95%.
- **What the look may decide:** prereg §6 says *"Nothing here changes a rule; any k-read rule is its own
  pre-registration."* Prereg §8 forbids using probe reads to select, enter, size, hold or exit; to tune a prompt, the
  floor or the criteria; or to compare with prices or outcomes.

## 2. The data

**Reproduce (read-only; no network, no LLM, no `.env`; from any worktree):**

```bash
DRAMATIC_DB=/home/rozavala/dramatic_options/data/dramatic_options.db PYTHONPATH=. \
  venv/bin/python scripts/probe_repeat_report.py        # add --json for the full report
```

Run 2026-12-22 ~03:00 UTC. The script opens the journal with `dashboard_data.connect_ro` (`?mode=ro`).

| Session | Run | Names probed / captured | Repeats | Spend |
|---|---|---|---|---|
| 12-07 | #2329 | 11 / 11 | 55 | $0.9868 |
| 12-08 | #2346 | 12 / 12 | 60 | $1.0770 |
| 12-09 | #2363 | 11 / 11 | 55 | $0.9734 |
| 12-10 | #2380 | 10 / 10 | 50 | $0.8750 |
| 12-11 | #2397 | 10 / 10 | 50 | $0.9173 |
| 12-14 | #2415 | 11 / 11 | 55 | $0.9787 |
| 12-15 | #2432 | 12 / 12 | 60 | $1.0657 |
| 12-16 | #2449 | 10 / 10 | 50 | $0.8957 |
| 12-17 | #2466 | 10 / 10 | 50 | $0.8944 |
| 12-18 | #2483 | 12 / 12 | 60 | $1.0713 |
| **Total** | | **109 name-sessions** (24 symbols) | **545** | **$9.7352** of the $15 cap |

Pooled, as the script prints it (agree = share of repeats equal to the record, averaged over names; major =
majority match):

| Item | n | agree | major | ties | Fleiss κ |
|---|---|---|---|---|---|
| structural | 109 | 0.94 | 0.95 | 0 | 0.76 |
| under_narrated | 109 | 0.98 | 0.99 | 0 | 0.96 |
| at_inflection | 109 | 0.99 | 0.99 | 0 | 0.96 |
| include | 109 | 1.00 | 1.00 | 0 | 0.75 |
| floor (≥ MODERATE) | 109 | 1.00 | 1.00 | 0 | – |

Direct read-only cross-check (`sqlite3.connect("file:…?mode=ro", uri=True)` on `council_repeat_reads`,
`council_repeat_sessions` and the `council_proposals` rows they point at):
- 545 repeats, all `claude-opus-4-8`; 0 excluded (no understudy, parse error or provider error); 0 skipped names;
  0 `criteria_veto`.
- **Every session row carries the same `model_mix`** (16 keys, prompts `cd34e754aa48ca09/98f11177de0612e0/bc33c3e2dd66f0e4`).
  The segment was not cut.
- **Verdicts of record:** LOW 84, NEUTRAL 25, none ≥ MODERATE. **Repeats:** LOW 396, NEUTRAL 149, none ≥ MODERATE.
- **`include` of record:** false on 108 name-sessions, true on 1 (NTSK, proposal 1606, run #2466, LOW).
- **The only `include` split:** NTSK #2466. Its record was true and the repeats were 4 true, 1 false. The majority
  matched the record. That one name-session is the whole "any disagreement 1%" and every `include=true` repeat.
- **Since the segment:** the post-L1 unit logged `Repeat probe: not run — segment complete (10/10 sessions)` at
  2026-12-21 21:10:00 UTC. The L1 still captures packs, because `council.repeat_probe.enabled` is still true: run
  #2501 (12-21) wrote 9 rows to `council_repeat_packs` (~20 KB). See follow-up F2.

**Against the W51 review (`records/2026-12-20_sunday_w51.md` §0):** every figure reproduces: 10 sessions, #2329 →
#2483, 545 repeats, 109 name-sessions, none ≥ MODERATE, 4 `include=true` repeats all NTSK #2466, 0 `criteria_veto`,
$9.74, Read 1 not evaluable on 0 floor-contact names, Read 2 at 100% with 1% any-disagreement, and κ 0.76 / 0.96 /
0.96 / 0.75. No difference found.

## 3. Each read against its pre-stated line

| Read | Pre-stated line | Result | Outcome |
|---|---|---|---|
| **Read 1 (entry)** | ≥ 5 floor-contact names, else "not evaluable"; trigger < 70% | **0** floor-contact names (no record and no repeat ≥ MODERATE) | **Not evaluable. No k-read entry look is owed.** Per §10.12, pre-stated. |
| **Read 2 (include)** | ≥ 30 name-sessions; fallback if < 80% | 109 name-sessions; majority match **100%** (109/109) | **At or above 80%: the lone-`include=false` fallback does not apply.** Per §10.12, pre-stated. |
| **Persistence watch trigger** (read in the same look "if it fires") | < half of the first 5 real entries persist | 2 decided real entries (HL, FLNC), 0 persisted (W51 §8); the denominator needs 5 | **Has not fired, and cannot yet be read.** Per the 11-09 amendment, pre-stated. |

**Against the blind expectation:** Read 1 landed on the pre-stated likely outcome. Read 2 came in above its 75–95%
band. The expected "1–2 of 5 repeats at MODERATE at floor contact" did not happen: no repeat reached MODERATE.

## 4. What follows mechanically (per §10.12, pre-stated)

- **No k-read entry rule is owed.** Read 1 is not evaluable, and prereg §6 says that triggers nothing.
- **The Read 2 fallback does not apply.** The PREREG does not say that a lone `include=false` read is "not treated
  as reversing an entry". **At ≥ 80% the PREREG pre-states nothing further.** So the RDW question and carry
  confirmation are the operator's judgement (§5), with this data in hand.
- **The probe stays stopped.** It refuses an 11th session whatever the flag says (prereg §4; confirmed by the 12-21
  log line). Its reads remain measurement only (prereg §8). They are never written to `council_proposals` or
  `council_agent_outputs`, never scored against outcomes, and never used to tune.
- **§10.11a:** the second floor-drought watch counts from Mon 12-21. A second run of 10 sessions with no verdict at
  the floor (about Tue 2027-01-05 at the earliest) triggers another look, "read with the §10.12 results". This record
  holds those results.
- **The December anthropic page reverts.** §10.12 set `council.monthly_spend_page_usd.anthropic` to $20 "for
  December 2026". It goes back to $10 at the first January L1 (follow-up F1, already on the docket).

## 5. The two questions the look settles

### Q1. The RDW backfill `include=false` question

**Governing text.**
- §10.12: the look "settles the RDW backfill `include=false` question".
- Prereg §1 states the question as: *"whether a backfill `include=false` read reverses an entry"*.
- STANDING_STATE (operator "accept all", 2026-11-12): *"Backfill and `include=false` (RDW): decided at #456's look."*
- The persistence watch (11-09 amendment): *"For a backfill entry, persisted means `include = true` at LOW or
  higher."*

**What the record shows** (`council_proposals`, read-only):
- **RDW was entered on an `include=false` read, not reversed by one.** Its backfill entry read #2021 (proposal 1330)
  and its re-entry read #2038 (proposal 1342, the filled #13) were both LOW, `include=false`
  (`under_narrated=true`, `at_inflection=false`).
- **Every RDW read 11-10 → 11-23 (10 reads) was `include=false`**: 9 LOW and 1 NEUTRAL, the same criteria every time.
  The lineage went dormant at L0 #2486 (12-20).
- **The same holds for the other two later backfills.**
  - SMCI #16 (proposal 1418, #2140) entered LOW `include=false` (`under_narrated=false`).
  - UUUU #20 (proposal 1468, #2260) entered LOW `include=false` (`at_inflection=false`).
  - Only TITN #7 (proposal 1259, #1918) entered on `include=true`.
- **This conforms to the frozen backfill rule.** PREREG_THEMATIC_CONVEXITY §5, amendment 2026-11-03: the pool is
  proposals that *"did not clear the floor and tri-criteria"*, structural, conviction ≥ LOW. `include` is not
  required. W47 and W49 said the same.
- **So the persistence label "reversed" is not a reversal for these three.** For a backfill entered on
  `include=false`, the definition "persisted = `include = true` at ≥ LOW" cannot be met. The label is decided at
  entry, not by any later read.
- **What Read 2 adds.** On the same pack, the `include` of record matched the 5-repeat majority on 109 of 109
  name-sessions. A single `include` read is a faithful draw of the strategist on that evidence. A lone `include=false`
  is not a coin flip that a re-read would undo. RDW's ten straight `include=false` reads say the same across nights.

**Decision: A (operator word 2026-12-21).** B and C were considered and not taken.

- **A (chosen): count `include` reads as they are, and label the class correctly.**
  - Read 2 cleared 80%, so an `include=false` read counts as a read. This is the reading the PREREG leaves standing
    at ≥ 80%.
  - Record that RDW, SMCI #16 and UUUU #20 were **entered on `include=false`**. The persistence watch reports them
    beside the count as "entered `include=false`: no include to persist" rather than "reversed". TITN #7 stays
    "reversed" (it entered `include=true` and read NEUTRAL, then LOW `include=false`).
  - No rule, floor, prompt or gate changes, and no stamp.
  - **Cost:** one clause in the nightly grade's persistence paragraph and the STANDING_STATE watch line (F3, applied
    with this decision). The running count of real entries is unchanged; backfills were always beside it.
- **B (not taken): count the reads, keep the "reversed" label.**
  - The same reading as A, with no wording change.
  - **Cost:** nothing now. But the beside-count line keeps calling three entries "reversed" when no read reversed
    them, and a later reader can mistake that for council instability.
- **C (not taken): make it a rule, so backfill admits only `include=true` names.**
  - This needs a PREREG_THEMATIC_CONVEXITY §5 amendment and a `convexity_book.backfill` edit. That is a
    `frame_version` move, so it is **record-segmenting**. It would need its own pre-registration and could land only
    at a boundary (see §7).
  - **The probe does not bear on it.** It measures stability, not whether `include=false` entries do worse, and
    prereg §8 forbids reading it against outcomes.
  - **Cost:** in the segment, 1 of 109 records was `include=true`. Requiring it would leave the backfill path almost
    never able to fire, which reverses the 11-03 amendment's purpose (more shots for an idle book). It would also
    touch the same config block as draft #576.
  - Not taken. The backfill's own pre-stated stop rule (≥ 8 backfill entries ≥ 90 days old) is where
    `include=false` entries get judged, forward.

**Why A.** The PREREG's fallback did not fire, so the read counts. The honest finding is that RDW was never
`include=true`, not that a lone read reversed it.

### Q2. Does a carry wait for the next L1's read? (carry confirmation)

**Governing text.**
- §10.12: the look settles *"whether a carry waits for the next L1's read"*.
- Prereg §6: the look *"also settles the carry-confirmation question"*.
- The persistence watch (11-04, amended 11-09) also owns this question. Its pinned trigger (fewer than half of the
  first 5 real entries persist) owes *"a dated operator look at a confirmation-read rule, and that rule must settle
  whether a carry waits for the next L1"*.
- Carry-over has been on since 2026-10-29 (#386/#387). An entry unfilled at the close is carried to the next
  session's L2 and walks hourly from the open. The next L1 runs at 20:45 UTC (15:45 ET), so a carry usually fills
  before it (the 11-04 two-week look: "a carry fills at 10:00 ET, before it").

**What the record shows.**
- **Every real entry since 11-04 filled by a carry, before its name's next L1 read.** By `opened_at` (the L2 tick
  that booked the fill): FLNC #6 and TITN #7 on 11-04 15:30 UTC, RDW #13 on 11-13 18:30, SMCI #16 on 11-23 16:30, and
  UUUU #20 on 12-02 18:00. Each position's `rationale.carry` is set. A wait rule would apply to every entry the book has made in this frame.
- **The probe settles the same-evidence part.** On a fixed pack and a fixed debate, the read of record equals the
  strategist's majority. That held on 109 of 109 name-sessions for `include` and for "≥ floor", and on 108 of 109
  for `at_inflection` (κ 0.96). So re-asking the strategist on the same evidence would almost surely return the same
  verdict.
- **The probe cannot settle the floor-level part.** Read 1 is not evaluable: no name came near MODERATE, so the
  probe says nothing about how stable an above-floor verdict is. That is the verdict a confirmation read would test.
- **The probe cannot settle the next-night part.** Arm A held the proposer and adversary outputs fixed. A next-L1
  read differs by new evidence, new markers and a re-run debate. Arm B, which would have measured the debate's own
  variation, was dropped. Cross-night stability is what the persistence watch measures (HL and FLNC: 0 of 2
  persisted), and its trigger has not yet fired.

**Decision: A (operator word 2026-12-21).** B and C were considered and not taken.

- **A (chosen): no. A carry does not wait for the next L1's read. The question re-opens only through the
  persistence watch's pinned trigger.**
  - The probe found nothing on fixed evidence that a confirmation read would correct. The cross-night question
    stays with the watch that already owns it, and the watch's trigger, when it fires, owes the same dated look.
  - **Cost:** none. Carry-over runs as it does today, with no code, config or stamp change.
  - **Residual risk, stated:** a carry can fill a name whose next read is lower, as with both decided real entries
    so far. That risk is bounded by the frozen per-name 1% cap and flat-by-slots sizing.
- **B (not taken): yes. A carry waits for the next L1's read and proceeds only if that read still qualifies.**
  - "Qualifies" would be ≥ floor for an above-floor entry, and for a backfill still in the pool and top-ranked.
    Defining that is itself a design question, and for an `include=false` backfill it can only re-check the rank.
  - **Cost:**
    - Every carry fill moves back at least one session. That is all 5 real entries since 11-04.
    - It needs a code change in the carry path and its own pre-registration (prereg §6: "any k-read rule is its own
      pre-registration").
    - It changes what fills, so it is **record-segmenting** and lands only at a boundary (see §7).
    - The probe gives it no support, because Read 1 is not evaluable.
- **C (not taken): defer the decision to the §10.11a second-drought look (~2027-01-05 at the earliest) or to the watch's
  trigger.**
  - This differs from A only in leaving the question formally open. It was not taken, because §10.12 asks this
    look to settle it, and A already routes any new evidence to the watch's trigger.

**In force from the word:** carry-over runs exactly as it does today; nothing to deploy.

## 6. What does not change

- **The frozen numbers:** the book is 10% of the account, per-name ≤ 1%, per-cluster ≤ 2%, ≤ 15 open, sizing is
  flat-by-slots, and the kill rule stays at 20% drawdown or 9 months.
- **The council:** the MODERATE floor, the §10.7 tri-criteria `include` rule, criteria (1)–(3) as amended in §10.10
  and §10.11, the prompts (pins `cd34e754aa48ca09 / 98f11177de0612e0 / bc33c3e2dd66f0e4`) and the model roster.
- **The gates and paths:** the gates (`iv_rv ≤ 1.2`, skew ≤ 10, 15%–40% moneyness), carry-over and its 12-07
  re-selection ruling (#546), the backfill rules (draft #576 is separate), and `frame_version` `frame-a4f963302d10`.
- **The probe's own reads** are never used to enter, size, hold or exit, and never to tune (prereg §8).

## 7. Is any outcome record-segmenting?

- **Under the decision (Q1 A, Q2 A): no.** Nothing moves `frame_version`, a prompt hash, a model or a
  `model_mix` key. Follow-ups F1–F3 are not record-segmenting either: the page threshold, the capture flag and the
  grade wording are not in `frame_version` (`config_loader.frame_version` hashes `convexity_book`,
  `convexity_gate`, `convexity_exits` and `kill_rule`) and are not `model_mix` keys.
- **Q1 C or Q2 B (not taken) would have been record-segmenting.** Kept for the record: under boundary B (#470)
  they could land only at a first-Monday L1, deployed the weekend before.
  - **The next boundary is Mon 2027-01-04** (deploy 01-02/03), with drafts **#576** (backfill idle ceiling 5 → 8)
    and **#584** (#583 option A, exits on OPRA).
  - Each would first need its own frozen pre-registration and code, so 01-04 is realistic only if both are worded
    and reviewed before that weekend. Otherwise the next boundary is Mon 2027-02-01.
  - Q1 C and #576 both edit `convexity_book.backfill`. If both land at 01-04, that is one `frame_version` move, and
    the segment register should record both causes on the same row.

## 8. Limits of the evidence

- **0 floor-contact names.** The probe says nothing about how stable a MODERATE verdict is, which is the verdict that
  matters for real entries. Read 1's "not evaluable" means the floor was not in play in these 10 sessions. It does
  not mean the floor read is stable.
- **Read 2's 100% is close to automatic at this prevalence.** 108 of 109 records were `include=false`, and their
  repeats were unanimous. Only one name-session (NTSK #2466) tested an `include=true` record (4 of 5 agreed). The
  include κ of 0.75 rests on that single split. With prevalence near 0, chance agreement is near 1 and one
  disagreement swings κ widely (the script prints the same caveat for "floor").
- **Same-pack only.** Arm A fixes the evidence and the debate. It cannot tell evidence drift from debate variation
  across nights.
- **One model and one prompt set.** Everything is from `claude-opus-4-8` under the §10.11 prompts. A model refresh
  or prompt change is a new segment, and these figures do not carry across it.
- **The council is never backtested.** It is validated forward only (guardrail 6). Nothing here was compared with
  prices or outcomes, and nothing may be (prereg §8).

## 9. Follow-ups

- **F1 (already docketed, not part of this decision):** set `council.monthly_spend_page_usd.anthropic` back from 20
  to 10 at the first January L1 (Mon 01-04). This is a dated config edit.
- **F2 (PROPOSED, not decided; config untouched):** set `council.repeat_probe.enabled` to false.
  - The probe refuses every further session, but the L1 still writes one pack per strategist-reaching name (9 rows
    at #2501).
  - The flag is not in `frame_version` or `model_mix`, and the capture leaves prompt bytes unchanged, so the edit is
    not record-segmenting. CC recommends it ride with F1. It waits for its own word.
  - Keep the tables: the segment's packs and reads are the record.
- **F3 (APPLIED with this decision, Q1 A):**
  - The persistence paragraph in `scripts/ops/prompts/nightly_grade.md` gains one clause: a backfill entered on
    `include=false` is reported beside the count as "entered `include=false`", not "reversed".
  - **Checked before the edit:** the grade prompt is not in any stamp. `frame_version` hashes config blocks only
    (`config_loader.frame_version`). The `model_mix` prompt hashes cover the council strings only (`_COMMON`,
    `ADVERSARY_SYSTEM` and `STRATEGIST_SYSTEM` in `council/agents.py`, hashed at `orchestrator.py:214`). The grade
    prompt is read only by `scripts/ops/scheduled_review.sh` for the unattended review.
  - STANDING_STATE's persistence-watch line, RDW #13's repair note and UUUU #20's book line now use the same label.
    SMCI #16 had no "reversed" label there and is named in the watch line.
- **Recorded with the word:** a dated "Look recorded" note under §10.12 in PREREG_COUNCIL_GATE_SEPARATION, as in
  §10.11a's "Applied" line. The STANDING_STATE entry moves from Staged / pending to Rulings in force.

## 10. Decision

| # | Question | Options | Decision (operator word 2026-12-21, "Sure, A makes sense") |
|---|---|---|---|
| 1 | RDW backfill `include=false` | A count the read, label the class "entered `include=false`" · B count it, keep "reversed" · C backfill requires `include=true` (rule, segmenting) | **A** |
| 2 | Does a carry wait for the next L1's read? | A no; re-opens only via the persistence watch's trigger · B yes (rule, segmenting, own prereg) · C defer | **A** |
| F2 | Switch the pack capture off | yes with F1 at 01-04 · leave on | **Not decided** (CC recommends yes) |

Per §10.12, pre-stated, and not for decision: Read 1 is not evaluable (no k-read look owed), and Read 2 is ≥ 80% (the
lone-read fallback does not apply).
