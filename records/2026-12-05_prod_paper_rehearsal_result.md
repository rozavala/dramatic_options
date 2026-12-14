# 2026-12-05 — PROD paper rehearsal: result (#468, runbook #540)

**What it was:**
- PROD (`all-options-prod`, `ab6d309` via #548) ran the full schedule with its timers armed, from Thu 2026-11-26 ~15:00 UTC to Fri 2026-12-04.
- It ran `PAPER=true`, `DRY_RUN=true`, `LIVE_TRADING_ENABLED=false`, with no `--live`, so nothing was ever transmitted.
- It shared **DEV's paper account** (…8X2M), with the live pair commented out.
- It started from a copy of DEV's DB at run #2194 (Wed 11-25 16:30 ET; sha256 `48e282cd…`; 5 open: PL, FLNC, TITN, RDW, SMCI).
- It was armed and disarmed by CC on the operator's words of 2026-11-24 ("start", shared account) and 2026-11-26 / 2026-12-05 ("Sure").

## What matched (every day both boxes ran)

| Day | L1 council | Backfill | Book | Runs (DEV / PROD) | Rate-limit lines | Failed units |
|---|---|---|---|---|---|---|
| Thu 11-26 (holiday) | skipped (closed) | — | 5 / 5 | — | 0 / 0 | 0 / 0 |
| Fri 11-27 (half day) | skipped (after close) | — | 5 / 5 | 17 / 15 (2 pre-arm) | 0 / 0 | 0 / 0 |
| Sun 11-29 L0 | scanned 49, surfaced 6, controls 2, dormant 2; sentinels 177 = 177 | — | — | — | 0 / 0 | 0 / 0 |
| Mon 11-30 | **DEV failed** (#554); PROD: 12 proposals, none at the floor | PROD: AG Jul-27 P9 10× ($910, dry) | 5 / 6 | 16 / 17 | 0 / 0 | **1** / 0 |
| Tue 12-01 | 12 / 12, none at the floor | DEV: UUUU (carried); PROD: quota used (AG) | 5+1 carried / 6 | 17 / 17 | 0 / 0 | 0 / 0 |
| Wed 12-02 | 12 / 12, none at the floor | both: quota used | 6 / 6 (DEV UUUU filled 0.94 at carry step 2) | 17 / 17 | 0 / 0 | 0 / 0 |
| Thu 12-03 | 12 / 12, none at the floor | both: quota used | 6 / 6 | 17 / 17 | 0 / 0 | 0 / 0 |
| Fri 12-04 | 12 / 12, none at the floor | both: quota used | 6 / 6 | 17 / 17 | 0 / 0 | 0 / 0 |

**Verdict: PROD reproduces DEV's deterministic pipeline.** The council slate and floor outcome, the gate, the backfill rule and quota, the L0 scan and the null books all matched. The shared account produced **0** Alpaca rate-limit lines on either box, and PROD had **0** failed units. Council verdicts were expected to be able to differ (LLM output); none differed at the floor.

## The one divergence, and why
On Mon 11-30, DEV's L1 hung for 17 min on an Alpaca read with no timeout, then failed closed (no council, no order). PROD's L1 ran.
- PROD took that week's backfill slot with AG; DEV took it on 12-01 with UUUU.
- From then on the books differed by one position each: PROD held AG, DEV held UUUU.
- The divergence is DEV's outage, not a PROD defect.

## What the rehearsal found (filed / fixed)
- **#554**: no Alpaca request timeout → draft #557, four fable rounds; it also hardens the lost-order path (outcome-unknown, a client order id per close attempt).
- **#555**: the unit-failure page cut off its own error → fixed by #556 (merged 12-01).
- **#558**: the market-open read had no retry and failed silently → draft #560 (stacked on #557).
- **#552**: one uncached (delisted) name blanked the basket-quality report and curation panel on a cold-cache box → fixed by #553 (merged 11-30).
- **#561**: the kill-rule reminder page sits behind the post-council market check (follow-up).
- **The cold cache:** it cost nothing at the gate or the council. PROD's first L1 ran in ~6 min (inside its limit), and its decisions matched DEV's.

## Not done here (by design)
#466 (exit drill) and #463 (spread round trip) place real paper orders, so they were deferred to a separate paper account before T4. The same applies to the venue behaviours #557 assumes: the 422 duplicate-`client_order_id` wording, a 404 for an absent coid, and nested `legs` on a read by venue id.

## Return to inert (Sat 2026-12-05 ~17:35 UTC)
- The `.env` was restored byte for byte from `~console/rehearsal/env.pre-rehearsal` (sha256 matches): `PAPER=false`, `LIVE_TRADING_ENABLED=false`, `DRY_RUN=true`, `FORWARD_ENABLED=false`, live pair only. The rehearsal `.env` is kept as `env.rehearsal-final`.
- `ENV_NAME=PROD ./deploy.sh` exited 0, leaving **0 timers** and 0 failed units.
- The rehearsal DB (2312 runs, 17 positions, quick_check ok) is archived in `~console/rehearsal/archive/2026-12-05-rehearsal/`. PROD's original DB (0 runs) is back in `data/` (quick_check ok).
- Verified read-only: HEAD `ab6d309`, units on `-m orchestrator` with no `--live`, `trading-bot` active, `/api/version` env `prod`.
- PROD is inert again; the triple gate was shut throughout.
