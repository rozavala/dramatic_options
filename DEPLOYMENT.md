# Deployment

Adapted from the `real_options` deployment method. The forward loop runs as systemd
**timers driving a `Type=oneshot` `orchestrator.py`** — not a long-lived service.

## Flow

```
push to main        → GitHub Actions (deploy.yml) → SSH into DEV host  → ./deploy.sh   (ENV_NAME=DEV)
push to production  → GitHub Actions (deploy.yml) → SSH into PROD host → ./deploy.sh   (ENV_NAME=PROD)
```

`deploy.sh` runs: stop timers/in-flight cycle → rotate logs → venv + deps → migrations →
**verify gate** (`scripts/verify_deploy.sh`; rolls back on failure) → **render + install the
systemd units** → **arm the timers** (only where `FORWARD_ENABLED=true`) → **verify the timers
are active** → sync the `dramatic_options-claude` worktree. On any failure it rolls back the
code **and re-syncs the unit files** (not just `git reset`).

## The run model (oneshot + timer)

| Unit | Fires | Does |
|---|---|---|
| `dramatic-options-l0.{service,timer}` | `Sun 08:00 ET`, `Persistent=true` | one **discovery** scan: `--discover` — surfaces sentinels for the next L1 council; **never trades / no broker** |
| `dramatic-options-l1.{service,timer}` | `Mon..Fri 15:45 ET`, `Persistent=true` | one **full** cycle: monitor → council → gates → entries |
| `dramatic-options-l2.{service,timer}` | `Mon..Fri 09..16:00/30 ET`, `Persistent=false` | `--monitor` only: mark-to-market + deterministic exits (**no council → no LLM spend**) |
| `dramatic-options-post-l1.{service,timer}` | `Mon..Fri 16:10 ET`, `Persistent=true`, `After=` the L1 | `--post-l1`: every post-L1 measurement pass, each independent (the #456 §10.12 repeat probe; the #464 §10.13 held reads) — **measurement only, never trades**; exit 1 only if a pass raised. The repeat probe refuses with one INFO line while `council.repeat_probe.enabled` is false (`--repeat-probe` runs it alone by hand). Not on the dashboard's job list: its surfaces are journald (`journalctl -u dramatic-options-post-l1`), its own `OnFailure` page and `scripts/probe_repeat_report.py`. DEV's sudo-rs needs the two exact rules `NOPASSWD: /usr/bin/tee /etc/systemd/system/dramatic-options-post-l1.service` and `NOPASSWD: /usr/bin/tee /etc/systemd/system/dramatic-options-post-l1.timer` before the deploy that adds it (#313) |
| `dramatic-options-notify@.service` | `OnFailure=` of L0/L1/L2/post-l1 | Pushover page for a unit that exited **non-zero** |

The units under `scripts/systemd/` are **templates** (`__REPO_ROOT__`/`__USER__`/`__GROUP__`)
rendered by `deploy.sh` at install time, so the same tracked files are correct on DEV
(`rodrigo`) and PROD (`console`). They are installed on **both** envs; the **timers are enabled
only where `FORWARD_ENABLED=true`**. The `.service` oneshots are **never** `systemctl start`ed
by the deploy (that would run a full live cycle synchronously) — only the timers are armed.

**Why `L1=15:45` (pre-close) and why catch-up is safe.** L1 fires *before* the 16:00 options
close so entries and the monitor's `SELL_TO_CLOSE` transact at **live** prices and reconcile the
same session (not into a closed after-hours book). `Persistent=true` lets a run missed because
the box was down fire on next boot; that catch-up is safe because (a) acting on slightly-stale
marks is immaterial to a 6–12-month hold, and (b) the orchestrator computes `is_market_open()`
once per cycle **fail-closed** and, when the market is closed, **skips entries and runs the
monitor mark-only** (no real submit; a triggered profit-take or time-stop is deferred to the next
open-market tick, not booked in the journal without a sale, #451) — so a post-close catch-up can
never submit into a closed market. The orchestrator also **re-checks market-open immediately before submitting entries**
(after the possibly-slow council), so "no entry outside RTH" is literally enforced, not merely
bounded by `TimeoutStartSec`. 15:45 is also kept **off** the L2 `:00/:30` grid so the two timers
never start the same monitor pass concurrently.

**L0 (weekly sentinel discovery — T3 PR3).** `Sun 08:00 ET` is off-market and off the L1/L2 grids:
discovery reads as-of (Friday-close) data and **submits nothing**, surfacing candidates the Monday
L1 council judges (the hard seam — discovery proposes, council judges, gates dispose). Its
`TimeoutStartSec=900` is **derived from the §C cold-cache measurement**, not guessed: a healthy
cold scan measured ≈11s ($0.0019 over 8 gemini-3.1-flash-lite framer calls); the ≤`scan_top_k`
sequential framer calls bound the worst case ≈1460s; 900s clears a realistic-slow-but-healthy run
(~540s) yet SIGTERMs+pages a broadly-degraded-provider scan ("fail loud", cf. L2). **L0 is held
UNARMED until §A** — the live L1/L2 daily loop re-verified clean on paper post-T3 deploy. Because
`deploy.sh` arms every timer where `FORWARD_ENABLED=true`, **merging the L0 PR is itself the
go-live act**: it arms the weekly scan, and the surfaced sentinels then trigger the first real
*council* LLM spend on the live book at the next L1.

**Hang detection.** Each oneshot has `TimeoutStartSec=` (L0 900s / L1 1800s / L2 180s) — a stalled
LLM/broker call is killed → non-zero exit → `OnFailure` → page. The **soft, exit-0**
conditions `OnFailure` cannot catch page **in-app** via `notify.py`: among them a kill-rule trip,
a fail-closed council, a cost-cap trip, and a market-state read that failed twice (#558: ENTRIES
DROPPED after the council, ENTRIES SKIPPED at the L1's cycle start, EXIT DEFERRED on any tick; once
per ET day each, re-sent by the next run if undelivered).

## The four operational flags (orthogonal)

Real money requires the **live triple-gate**; `FORWARD_ENABLED` is a **separate** "does this env
trade on the loop at all" switch.

| Flag | DEV (paper) | PROD (real-money) | Meaning |
|---|---|---|---|
| `PAPER` | `true` | **`false`** (verified read-only 2026-11-12) | the venue: `true` = paper endpoint and the paper key pair; `false` = the live pair |
| `LIVE_TRADING_ENABLED` | `false` | `false` | half of the live gate |
| `--live` (CLI) | not passed | not passed | the other half — `live_allowed` needs all three |
| `FORWARD_ENABLED` | **`true`** | **`false`** | this env runs the scheduled loop |

PROD is inert by several independent margins until T4. Its `.env` was verified read-only on 2026-11-12 (names
and flags only):
- `FORWARD_ENABLED=false`, so the timers stay disabled;
- `DRY_RUN=true`;
- `LIVE_TRADING_ENABLED=false` and no `--live`, so the triple gate is unsatisfied;
- `PAPER=false`, with only the **live** key pair present (`ALPACA_LIVE_KEY_ID`/`ALPACA_LIVE_SECRET_KEY`), no paper
  pair and no legacy names.

A real-money broker path does exist in code: `AlpacaLiveBroker` (PREREG_REAL_MONEY_BROKER), selected only through
the triple gate. A PROD paper rehearsal therefore needs its `.env` edited to `PAPER=true` with a **separate**
paper pair (operator word 2026-11-12; `records/2026-11-12_operator_decisions_roadmap.md`). DEV runs `DRY_RUN=false`
(real two-sided paper submit) for an honest forward record toward T4.

## Observability dashboard (read-only)

**The web dashboard is the dashboard** (`dramatic-options-web.service`, `dashboard_web/`: FastAPI + the React
SPA, an installable app per environment). It binds **127.0.0.1:8602** and is reached through each box's
tailnet-only HTTPS proxy (`tailscale serve --https=8602`) — see the web-dashboard bullet below.

**The Streamlit dashboard (`dramatic-options-dashboard.service`, :8601) is RETIRED (2026-10-06, operator).**
Its unit template and `scripts/dashboard_run.sh` are removed; `deploy.sh apply_dashboard` now only ensures the
old unit is stopped and disabled on every box. `dashboard.py` stays as the panel-parity reference the web API
is tested against (`dashboard_web/api/test_snapshot_parity.py`) and can still be run by hand
(`streamlit run dashboard.py`), so `requirements-dashboard.txt` keeps streamlit.

- **Keyless:** the unit omits `EnvironmentFile` **and** sets `DRAMATIC_SKIP_DOTENV=1`, so
  `config_loader.load_config` loads `config.json` tunables but **never reads `.env`** — the read-only process
  holds no broker/LLM/Pushover keys. Confirm on the box:
  `tr '\0' '\n' </proc/$(pgrep -f 'uvicorn.*server:app')/environ | grep -cE 'ALPACA|GEMINI|XAI|ANTHROPIC|PUSHOVER'` ⇒ 0.
- **Fail-soft:** arming swallows errors and is **outside** the verify/rollback gate — a dashboard problem never
  fails or rolls back the trading deploy. `streamlit` installs from `requirements-dashboard.txt` (deploy STEP 3),
  kept out of `requirements.txt`; a CI `test-dashboard` job installs the combined venv so a dep conflict fails CI.
- Stricter exposure (if the tailnet trust set changes): keep a localhost bind + SSH tunnel, or a Tailscale ACL on 8602.
- **Web dashboard = installable app (2026-10-06).** It binds **127.0.0.1:8602** and is reached ONLY through each box's
  tailnet-only HTTPS proxy, the Real Options same-port pattern: `tailscale serve --bg --https=8602 http://127.0.0.1:8602`
  → `https://all-options-dev.tail57521e.ts.net:8602` (DEV) / `https://all-options-prod.tail57521e.ts.net:8602` (PROD). It
  runs on PROD before T4 too (read-only, keyless). The serve entry is box config, set once and persistent across reboots.
  On DEV `rodrigo` is the Tailscale operator; on PROD it needs `sudo tailscale serve ...`.

## Files

| File | Role |
|---|---|
| `.github/workflows/deploy.yml` | CI/CD trigger: `main`→DEV, `production`→PROD (runs `./deploy.sh`) |
| `deploy.sh` | lifecycle: verify-gated install + timer arming, with rollback that re-syncs units |
| `scripts/verify_deploy.sh` | health gate (disk, imports, critical files, **live-checkout `.env`**) |
| `scripts/systemd/*.{service,timer}` | unit templates (L0, L1, L2, reach, post-l1, notify@, web) rendered at install |
| `scripts/dashboard_web_run.sh` | web dashboard launch wrapper — binds 127.0.0.1:8602 (behind `tailscale serve`) |
| `requirements-dashboard.txt` | dashboard-only deps (streamlit); installed by deploy STEP 3, not in CI's base job |
| `notify.py` | Pushover sender (in-app + `--systemd-failure` for `OnFailure`) |
| `scripts/sync_worktree.sh` | keeps the `…-claude` worktree in sync |
| `.env.example` | per-host config template (copy to `.env`) |

## Preconditions

1. **The live-checkout `.env`** (`~/dramatic_options/.env` — the file the units read, *not* the
   worktree's) must exist with the keys below on any env where `FORWARD_ENABLED=true`. The
   verify gate **fails the deploy and rolls back** if a key is missing/placeholder on a trading
   env (a missing-`.env` failure cannot self-page — the `notify@` unit reads the same file).
   ```
   ALPACA_PAPER_KEY_ID= ALPACA_PAPER_SECRET_KEY=   (legacy ALPACA_API_KEY/ALPACA_SECRET_KEY/ALPACA_PAPER are REFUSED — issue #279. **PROD** (verified 2026-11-12): no legacy names; it carries only the live pair ALPACA_LIVE_KEY_ID/ALPACA_LIVE_SECRET_KEY, shared with the other projects, finance#947 §5)
   PAPER=true  LIVE_TRADING_ENABLED=false  DRY_RUN=false  FORWARD_ENABLED=true
   GEMINI_API_KEY=  XAI_API_KEY=  ANTHROPIC_API_KEY=
   PUSHOVER_API_TOKEN=  PUSHOVER_USER_KEY=
   ```
2. **CI deploy secrets** (Settings → Secrets and variables → Actions): `SSH_PRIVATE_KEY`,
   `DROPLET_HOST_DEV`/`DROPLET_USER_DEV`, `DROPLET_HOST_PROD`/`DROPLET_USER_PROD`,
   `SSH_KNOWN_HOSTS` (host-bound, pins server identity). Pushing to `main` deploys to DEV;
   pushing to `production` deploys to PROD.
3. **sudoers** must let the deploy user run `systemctl` (install/daemon-reload/enable/disable)
   for the `dramatic-options-*` units.

> Manual deploy on a host (no CI): `cd ~/dramatic_options && ENV_NAME=DEV ./deploy.sh`
> Inspect timers: `systemctl list-timers 'dramatic-options-*'` · logs: `journalctl -u dramatic-options-l1.service`

## Scheduled reviews (unattended Claude Code, DEV box)

The nightly L1 grade (weekdays 20:37 UTC) and the Sunday review (14:23 UTC) run from the operator's crontab on
`all-options-dev` via `scripts/ops/scheduled_review.sh grade|sunday`, headless (`claude -p`), in their own runner
worktree `/home/rozavala/dramatic_options-claude-runner` (a detached checkout of `origin/main`; `venv` links the live
venv). Prompts: `scripts/ops/prompts/`. Each run: one at a time (flock), waits for load, a hard spend cap
(`--max-budget-usd`: grade $5, Sunday $12), write commands denied (the grade is read-only; the Sunday review may open
one records PR and never merges). The result goes to Pushover with `claude --resume <session>`; raw output lands in
`~/.local/state/dramatic-options/`. Cloud routines can't be used: they can't reach this box's DB, journals or memory.

The crontab is UTC; the runs it reviews are ET timers (L1 15:45 ET; reach Sun 09:40 ET), which move an hour in UTC
with DST. So each job first **waits for the run it reviews**: today's `dramatic-options-l1` (grade) or
`dramatic-options-reach` (Sunday) must have exited. It waits up to 120 min (`DRAMATIC_REVIEW_WAIT_MIN`), then pages
"NOT RUN" and stops (#341). The cron times need no seasonal shift: in EST the grade starts at 20:37 and waits for the
20:45 L1; the Sunday review starts at 14:23 and waits for the 14:40 reach run.
