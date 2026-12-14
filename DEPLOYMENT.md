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
| `--live` (CLI) | not passed | not passed | the third key — `live_allowed` needs all three. Rendered into the L1/L2 units **only** by the operator's marker (see "Arming PROD (T4)"), never from `.env` |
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

## Arming PROD (T4) — operator-only

**Not authorized.** The operator's word of 2026-11-12 is "No live arming"; this section is the procedure for when
arming is worded, after every row of the T4 go/no-go checklist passes (#468). Every step is the operator's, by hand,
on the box. No CI job, deploy, script or Claude Code session performs any of them.

**How the third key gets into the units (#468).** `config_loader.live_allowed` needs `PAPER=false` **and**
`LIVE_TRADING_ENABLED=true` (both `.env`) **and** `--live` on the command line. The `.env` cannot supply `--live`:
it comes from a **marker** the operator creates as root, outside the repo and outside `.env`:

```
/etc/dramatic-options/live-armed      exactly one line: PROD
```

At every render (each deploy, and a rollback), `deploy.sh` (`resolve_live_flag`, via `scripts/live_arming.sh`)
appends ` --live` to the `ExecStart` of **`dramatic-options-l1.service` and `dramatic-options-l2.service` only**
(the two units that build a broker; the L2 needs it too, or it builds the paper broker, never reconciles a live
order, and the KILL path holds a live order as `wrong_venue` instead of cancelling it). It does so only when
**all** hold:
- the deploy runs as `ENV_NAME=PROD` (no other env can be armed);
- the marker is a regular file (not a symlink), owned by root, not group- or other-writable, readable, in a
  directory that is root-owned, not a symlink and not group- or other-writable; it holds exactly one line (trailing
  whitespace allowed) equal to `ENV_NAME`, and no further non-empty line;
- the **box identity file** `/etc/dramatic-options/box` passes the same file rules and its one line equals
  `ENV_NAME` (so it says `PROD`). See "The box identity file" below;
- the `.env` already says armed: `PAPER=false`, `LIVE_TRADING_ENABLED=true`, `FORWARD_ENABLED=true`, none assigned
  twice with different values (`export KEY=` lines count). A value is read with only surrounding whitespace and one
  pair of matching quotes stripped, so `tr ue` or `t"r"ue` is never `true`.

**The box identity file (once per box).** `ENV_NAME`, and the units' `DRAMATIC_ENV=` rendered from it, are the
deploy's: the deploy user controls them. On their own they cannot say which box this is: a PROD marker copied to
DEV, with `ENV_NAME=PROD` given there, would otherwise arm DEV. Which box this is, is a root-owned fact the operator
writes once per box, by hand:

```
/etc/dramatic-options/box      exactly one line: PROD on the PROD box, DEV on the DEV box
```

```
# On PROD:
sudo install -d -o root -g root -m 0755 /etc/dramatic-options
echo PROD | sudo tee /etc/dramatic-options/box >/dev/null
sudo chown root:root /etc/dramatic-options/box && sudo chmod 0644 /etc/dramatic-options/box

# On DEV:
sudo install -d -o root -g root -m 0755 /etc/dramatic-options
echo DEV | sudo tee /etc/dramatic-options/box >/dev/null
sudo chown root:root /etc/dramatic-options/box && sudo chmod 0644 /etc/dramatic-options/box

# Audit (either box). Expect: "root root 644 regular file" and the box's own name, and the directory
# "root root 755 directory". Nothing else in the file.
stat -c '%U %G %a %F' /etc/dramatic-options/box /etc/dramatic-options
cat -A /etc/dramatic-options/box     # PROD$  (or DEV$): one line, no other characters
```

It is read **only when a marker is present** (by `scripts/live_arming.sh` as the deploy user, and by the deployctl
helper as root when it installs a `--live` unit). An unarmed box needs no box file and renders exactly as before,
so it can be written on either box at any time. `--live` is rendered and installed only when the box file is a
regular file (not a symlink), owned by root, not group- or other-writable, other-readable (`o+r`), in a root-owned
directory that is not a symlink, not group- or other-writable and other-searchable (`o+x`), and holds exactly one
line (trailing whitespace allowed) equal to `ENV_NAME`. Anything else (absent, unreadable, wrong owner or mode,
symlink, extra content, `DEV`, a mismatch) renders no `--live`, and the deploy log says which. The marker names the
env it arms (`PROD`), so an armed box has three agreeing facts: the marker, the box file and `ENV_NAME`. The box
file is identity, not arming: it stays in place when the box is disarmed. Nothing in this repo writes it.

**Guards around an armed box.**
- **The deploy must name the env.** When a marker exists, `deploy.sh` aborts before it takes the lock or touches
  systemd unless it was given `ENV_NAME` equal to the marker's line. A bare `./deploy.sh` (which defaults to `DEV`)
  on an armed PROD therefore changes nothing and says why, instead of re-rendering L1/L2 without `--live`.
- **L1 and L2 move together.** Before enabling timers, the deploy checks that the *installed* L1 and L2 both carry
  this deploy's decision (both `--live`, or neither). If a unit install failed and they disagree, it enables no
  timer, disables them all, and the timer check then fails the deploy and rolls back.
- **No `--live` is stripped under running timers.** When the *installed* L1 or L2 carries `--live`, this deploy
  would not render it, and the `.env` still has `FORWARD_ENABLED` on, the deploy aborts the same way, before any
  change, and names the reason. That covers a marker that turned bad (a `chmod`), a marker removed while the `.env`
  is still armed, and a jump straight from armed to the paper rehearsal. The documented disarm (below) sets
  `FORWARD_ENABLED=false` first, so it passes; to go from armed to a rehearsal, disarm first.
- **The guards run before the checkout moves.** Both guards live in `scripts/predeploy_guard.sh`. The deploy
  workflow runs it from the live checkout as it stands, before the workflow moves the checkout (its self-heal,
  `git fetch`, `git checkout`, `git reset --hard`): a refusal fails the job with the checkout untouched, so the armed
  timers keep running the code that was deployed with them, never a new commit that skipped its deps, migrations
  and verify. A checkout older than #468 has no guard, and the workflow skips it. `deploy.sh` runs the same script
  first. **A manual deploy** does the same by hand: `cd ~/dramatic_options && ENV_NAME=PROD bash scripts/predeploy_guard.sh`
  before `git pull`, and only on `passed` pull and run `ENV_NAME=PROD ./deploy.sh`. If the checkout was already
  moved and the deploy then aborts, the armed timers are running that commit without its deps, migrations or verify:
  move the checkout back to the deployed commit until the guard passes.
- **A rollback keeps the decision, by design.** The rollback re-renders through the same decision (marker + `.env`),
  so an armed box that fails its verify gate stays armed after the rollback: an L2 without `--live` could not
  reconcile or close a live position. It never arms an unarmed box.

Anything else renders no `--live`. The deploy log says which, in one line; it prints `!!!` lines when armed and when
the marker and the `.env` disagree (a marker on an unarmed env, armed flags with no marker, a malformed marker).
With no marker the rendered units are byte-identical to the pre-#468 ones. On an armed env, `verify_deploy.sh`
CHECK 5 requires the **live** pair (`ALPACA_LIVE_KEY_ID`/`ALPACA_LIVE_SECRET_KEY`) instead of the paper pair, and
still refuses the legacy names; every other trading env keeps the paper-pair rule.

**Procedure** (mirrors the checklist's §4; `records/2026-11-10_t4_go_no_go_checklist_DRAFT.md`):
1. All checklist rows PASS, and the operator's dated word is recorded (STANDING_STATE and a records note).
2. Fund about $10,000 as a disjoint slice of the shared account (`records/2026-10-03_shared_account_capital.md`).
3. PROD's DB: the real book starts **empty**, so the journal equals the venue. Archive any rehearsal DB with the
   step 8.2 snippet, with `label=rehearsal` (timers stopped as in 8.1, inside the same hold).
4. PROD `.env` (operator edit): the live pair, no paper or legacy names; `PAPER=false`, `LIVE_TRADING_ENABLED=true`,
   `FORWARD_ENABLED=true`, the notional ceiling (`LIVE_MAX_ORDER_NOTIONAL` or `safety.live_max_order_notional`),
   and **`DRY_RUN=true`** for the first armed L1.
5. The box identity file must already say `PROD` (above; run the audit, it must print `PROD$`). Then the marker:
   ```
   sudo install -d -m 0755 /etc/dramatic-options
   echo PROD | sudo tee /etc/dramatic-options/live-armed >/dev/null
   sudo chmod 0644 /etc/dramatic-options/live-armed
   ```
6. Deploy (`production` push, or `cd ~/dramatic_options && ENV_NAME=PROD ./deploy.sh`; without `ENV_NAME=PROD` the
   deploy aborts before any change). The log must show
   `!!! LIVE ARMED on PROD`, `[verify] Alpaca: venue-named live pair present`, and the closing line
   `--live RENDERED (ARMED)`. Confirm on the box:
   `systemctl cat dramatic-options-l1.service dramatic-options-l2.service | grep ExecStart` (both end in `--live`).
7. The first armed L1 runs with `DRY_RUN=true`: its log must show the banner `DRAMATIC OPTIONS — LIVE`, a `runs` row
   with mode `LIVE`, and "DRY_RUN (not sent) … [LIVE — REAL MONEY]" on every intended order; nothing reaches the venue.
   **But the DRY_RUN cycle writes to the real book:** a simulated fill is journalled `open`
   (`paper_loop.py`: "a simulated/immediate fill is 'open'"), and its L2s may book simulated exits. Left in place,
   those rows would make the journal differ from the venue, and the first transmitting L2 could send a
   SELL_TO_CLOSE on the shared live account for a contract never bought.
8. **Before the flip, archive the DB and start empty.** On the morning of the flip (an ordinary session, not an
   expiry Friday), before the 15:45 ET L1. **Hold `production` merges for the whole of step 8:** a `production` push
   runs the deploy, whose `apply_timers` re-enables every timer (`FORWARD_ENABLED=true`) in the middle of it. In
   this order:
   1. Stop the timers and confirm no unit is running:
      ```
      cd ~/dramatic_options
      sudo systemctl stop dramatic-options-{l0,l1,l2,reach,post-l1}.timer
      systemctl is-active dramatic-options-{l1,l2,post-l1}.service   # every line must say inactive
      ```
   2. Archive the DB (keep the three files together, under their own names):
      ```
      label=dryrun
      mkdir -p data/archive && d="data/archive/$(date +%F)-$label" && mkdir "$d" && {
        sudo systemctl stop dramatic-options-web.service
        for f in data/dramatic_options.db data/dramatic_options.db-wal data/dramatic_options.db-shm; do
          if [ -e "$f" ]; then mv "$f" "$d/"; fi; done
        sudo systemctl start dramatic-options-web.service
        echo "ARCHIVED to $d"; } || echo "REFUSED: $d already exists or could not be created; nothing moved"
      ```
      SQLite pairs a DB with its `-wal`/`-shm` by name, so they move together into one dated directory and keep
      their names (an un-checkpointed archive stays readable). An existing directory is refused, never merged. The
      read-only web dashboard is stopped around the move and started again.
   3. The precheck. It must print `PASS` (exit 0); anything else, `FAIL`, stops the procedure here:
      ```
      venv/bin/python - <<'EOF'
      import pathlib, sqlite3, sys
      db = pathlib.Path("data/dramatic_options.db")
      if not db.exists():
          print("PASS: no DB; the next run creates an empty book")
          sys.exit(0)
      try:
          rows = sqlite3.connect(f"file:{db}?mode=ro", uri=True).execute(
              "SELECT status, COUNT(*) FROM convexity_positions GROUP BY status").fetchall()
      except sqlite3.Error as e:
          print(f"FAIL: cannot read convexity_positions ({e})")
          sys.exit(1)
      print("PASS: convexity_positions is empty" if not rows else f"FAIL: rows by status {rows}")
      sys.exit(1 if rows else 0)
      EOF
      ```
      It refuses **any** row, not only `open`, `pending`, `carried` or `closing`: a simulated `closed` row would also
      enter the realized multiples the T4 conditions read.
   4. Only on `PASS`, the flip, on the operator's word: edit `.env` to `DRY_RUN=false`. `.env` is read every run, so
      no deploy is needed.
   5. `sudo systemctl start dramatic-options-{l0,l1,l2,reach,post-l1}.timer`, then lift the hold. The next deploy's
      banner reads `DRY_RUN=false: the live path is TRANSMITTING REAL-MONEY ORDERS`.

**First-week watch** (daily; CC reads, the operator decides): every submit's log line carries `[LIVE — REAL
MONEY]`; every buy shows its ceiling, reserve and venue-quantity read; each fill is compared with its limit
(slippage); pending orders reconcile at the next L2; the live account's positions are read by hand and compared
with the journal (the loop never lists them, §3a.3); the kill-rule and drawdown state; the expected pages arrived.

**Disarm** returns PROD to today's inert state. First decide what happens to the open live positions, because once
the timers are off **no part of the system manages them**:
- **Recommended: wind down under the armed L2, then disarm.** Under a hold on `production` merges (a deploy
  re-enables every timer), stop new entries by disabling the L1 timer only:
  `sudo systemctl disable --now dramatic-options-l1.timer`. The armed L2 keeps running the §6a exits (the
  profit-take, the 21-DTE time-stop, expiry), so each position closes through the system and the journal stays equal
  to the venue. Disarm once the step 8.3 query shows only `closed` rows. A position left `orphaned` (§3c: no sellable
  bid) is still `open` and keeps the wind-down going. This can take as long as the latest position's time-stop.
- **Emergency: KILL first.** `touch KILL` halts the L1 **and the L2**: `run_once` returns at the KILL check, before
  the monitor, after cancelling resting **entries** (#389). From then on the open live positions are **not managed**:
  no profit-take, no time-stop, no expiry handling, and a resting close is left as it is. The operator closes or
  holds them in the broker's own UI, and the journal no longer equals the venue. No tool in this repo records a
  manual close, so each one is written up by hand before any re-arm.

Then, in this order:
1. `touch KILL` (if not already). It stays in place until a re-arm is worded.
2. The disarmed `.env`, exactly today's inert PROD (the live pair stays; no paper pair):
   ```
   PAPER=false
   LIVE_TRADING_ENABLED=false
   DRY_RUN=true
   FORWARD_ENABLED=false
   ```
   `FORWARD_ENABLED=false` is what makes this a disarm. Left `true`, the next deploy would refuse to strip `--live`
   (the guard above); and without that guard its CHECK 5 would demand the paper pair, fail, and roll back with every
   timer enabled.
3. Remove the marker: `sudo rm /etc/dramatic-options/live-armed`. Leave the box identity file
   `/etc/dramatic-options/box` in place: it says which box this is, not whether it is armed. (Removing it, or a box
   file that turned bad, while the timers still run armed is refused by the strip guard above, the same as a bad
   marker.)
4. Deploy with `ENV_NAME=PROD`. It renders L1/L2 without `--live`, disables every timer, and passes the verify gate
   (an inert env skips the key check). Confirm: `systemctl list-timers 'dramatic-options-*'` lists none, and
   `systemctl cat dramatic-options-l1.service dramatic-options-l2.service | grep -- --live` prints nothing. Removing
   the marker does not do this by itself: the deployctl helper (#542) checks the marker only when a unit is
   installed. Only this deploy's re-render takes `--live` off the installed L1/L2.

A `--live` left in a unit with the `.env` disarmed is inert anyway: `live_allowed` re-reads both flags every run and
logs "--live requested but gates not satisfied — continuing in PAPER mode".

**What the marker is, and is not.** The marker says *arm*; the box identity file says *which box*; `ENV_NAME` (the
deploy user's) arms nothing by itself. The marker separates the third act from the `.env` edit and from anything a
non-root process can do: the orchestrator, a review session or the deploy itself cannot create a root-owned file.
Neither file is a privilege boundary against a user with broad sudo. PROD's deploy user has a wildcard
`cp /tmp/* /etc/systemd/system/*` rule, which sudo's argument matching does not confine to that directory (so that
user is effectively root-equivalent), and nothing in this repo uses it for the marker. Replacing the wildcard with
exact per-unit rules is a T4 checklist item.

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
| `scripts/live_arming.sh` | #468: the arming decision (the operator's marker AND the `.env` armed), sourced by `deploy.sh` and `verify_deploy.sh` |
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
   (an ARMED env — see "Arming PROD (T4)" — needs the live pair ALPACA_LIVE_KEY_ID/ALPACA_LIVE_SECRET_KEY instead)
   GEMINI_API_KEY=  XAI_API_KEY=  ANTHROPIC_API_KEY=
   PUSHOVER_API_TOKEN=  PUSHOVER_USER_KEY=
   ```
2. **CI deploy secrets** (Settings → Secrets and variables → Actions): `SSH_PRIVATE_KEY`,
   `DROPLET_HOST_DEV`/`DROPLET_USER_DEV`, `DROPLET_HOST_PROD`/`DROPLET_USER_PROD`,
   `SSH_KNOWN_HOSTS` (host-bound, pins server identity). Pushing to `main` deploys to DEV;
   pushing to `production` deploys to PROD.
3. **sudoers** must let the deploy user install the units and run `systemctl` (daemon-reload/enable/disable/stop)
   for the `dramatic-options-*` units: through the broad rules until the operator installs the deployctl helper,
   then through its one rule (next section, #542).

> Manual deploy on a host (no CI): `cd ~/dramatic_options && ENV_NAME=DEV ./deploy.sh`
> Inspect timers: `systemctl list-timers 'dramatic-options-*'` · logs: `journalctl -u dramatic-options-l1.service`

## The deployctl helper: one narrow sudo rule (#542, operator act)

**Why.** The deploy user's NOPASSWD rules make it root-equivalent on both boxes. Unrestricted `/usr/bin/systemctl`
can start or edit any unit. PROD's `/usr/bin/cp /tmp/* /etc/systemd/system/*` wildcard also matches
`/etc/systemd/system/../../<anywhere>`. Even DEV's exact per-unit `tee` rules let it write
`dramatic-options-l1.service` with `User=root` and then start it. So anything that runs as the deploy user (the CI
deploy's SSH key included) could create the T4 arming marker `/etc/dramatic-options/live-armed` (#541). The marker
would separate the arming *acts* but not the *privilege*.

**After step 5 below** (the helper installed and every broad rule gone, ours and the sibling projects'), the deploy
identity **cannot** become root, **cannot** create the marker, and **cannot** put `--live` on the scheduled L1/L2
units unless the operator's marker is already there. It **can** still run `venv/bin/python -m orchestrator --live`
by hand, as itself, against its own `.env`. The helper cannot stop that, because it is an ordinary process of a user
who owns the checkout. That run trades live only if the triple gate's other two keys are also set in that `.env`:
`PAPER=false` and `LIVE_TRADING_ENABLED=true`.

**What.** `scripts/deployctl/dramatic-options-deployctl`, installed root-owned at
`/usr/local/sbin/dramatic-options-deployctl`, is the only command the new rule allows. It accepts a fixed verb set
(`install <unit>` from stdin, `daemon-reload`, `enable|disable [--now]`, `start|stop|restart`,
`is-active [--quiet]`, `list-timers dramatic-options-* --no-pager`, and `check <verb> <unit>...`, which validates
names and runs nothing). It accepts only units in its allowlist, which mirrors `scripts/systemd/`, plus the retired
`dramatic-options-dashboard.service`, which it will only stop or disable. It
installs a unit only if it passes a **positive allowlist** (#574 review: a deny-list over systemd's unit grammar
leaked):
- No NUL, tab, CR or other control byte, and no line ending in `\`. Comment lines may carry UTF-8 prose.
- Every other line is printable ASCII with no `\` and no `;`, and is a section header or `Key=value`.
- `%` specifiers appear only in the three exact forms the templates use.
- Every directive's value must match its rule. Most rules are exact values: `Environment=` only the template keys,
  `EnvironmentFile=` only `<repo>/.env`, a timer's `Unit=` only its own service.
- Every `ExecStart=` must be one of the exact command lines that unit's template renders to (L1/L2 may add
  `--live`), under the unit's `WorkingDirectory=`. That directory must be a real directory inside the deploy user's
  home, also once symlinks are resolved.
- `User=`, `Group=`, `Type=` and `WorkingDirectory=` appear exactly once, and `User=`/`Group=` are the caller's own.
- An `ExecStart=` that ends in `--live` installs only when the unit's one `DRAMATIC_ENV=` is `PROD` **and** #541's
  arming marker `/etc/dramatic-options/live-armed` is valid. The helper checks the marker root-side with the same
  rules as `scripts/live_arming.sh`:
  - a regular file, not a symlink, and **other-readable** (`o+r`, e.g. mode 0644), in an **other-searchable**
    directory (`o+x`, e.g. 0755). The helper runs as root, which
    can read anything, so it checks the mode instead. #541's deploy-side check reads the marker as the deploy user,
    and a marker only root can read arms neither of them;
  - in a directory that is not a symlink;
  - the file and its directory both owned by root and not group- or other-writable;
  - exactly one line, equal to `PROD`.

  It then checks the **box identity file** `/etc/dramatic-options/box` (#541 follow-up) by the same rules (regular,
  not a symlink, `o+r`, in an `o+x` directory that is not a symlink, both root-owned and not group- or
  other-writable, exactly one line), and its line must equal the unit's `DRAMATIC_ENV=` (`PROD`). The unit's
  `DRAMATIC_ENV` comes from the deploy's `ENV_NAME`, so without this a PROD marker copied to DEV would install
  `--live` units on DEV. With no box file, or one that says `DEV`, every `--live` shape is refused (exit 2).

  The marker is checked **only when a unit is installed**. Removing it does not take `--live` off units that are
  already installed; only a deploy that renders them without `--live` does that. So the disarm steps (#541's
  "Disarm" section) end with a check: confirm that
  `systemctl cat dramatic-options-l1.service dramatic-options-l2.service | grep -- --live` prints nothing.

When `systemd-analyze` is present, it re-checks a unit that has passed. It is advisory: it never blocks or overrides
the gate. Every refusal goes to stderr with exit 2.

`deploy.sh` uses the helper **when `/usr/local/sbin/dramatic-options-deployctl` exists**. Until then it runs
exactly the pre-#542 commands, so merging this changes nothing on either box.

With the helper installed:
- Before STEP 1, the deploy asks it (`check`) whether it knows every unit this tree stops, enables and installs. If
  the helper is older than the tree, the deploy prints a loud `!!! deployctl is older than this tree — reinstall it`
  WARNING and **carries on**. It does not stop there, because the CI workflow has already moved the checkout with
  `git reset --hard`, and stopping would leave the new code on the old venv with the timers armed. The units the
  helper does not know then fail through the existing paths:
  - a timer it cannot arm fails STEP 8, which rolls back;
  - a unit it cannot install fails the deploy at the end as STALE.

  Reinstall the helper (step 2) and re-run the deploy.
- Stop and disable go one unit per call, so one refused name cannot leave the rest running.
- A unit whose content the gate refuses fails the deploy at the end, like any stale unit.
- The deploy prints a WARNING when the installed helper differs from the checkout's copy.

> **A new unit file, a new directive, or a changed `ExecStart=`/`Environment=` value in a template needs a helper
> reinstall** (step 2 below, on each box)
> **before** the deploy that ships it. Otherwise that deploy fails loudly with the helper's refusal.
> `tests/test_deployctl.py` fails CI when the allowlist and `scripts/systemd/` drift apart.

> **WARNING: other projects on the same hosts.** The broad rules removed in step 5 may also be used by the
> sibling projects that deploy on these boxes as the same user: **alpha_options, Real Options' trading-bot,
> Finance, House**. Before you remove a line, grep each project's deploy scripts for `sudo systemctl`, `sudo cp`
> and `sudo tee`. Each project that uses them needs its own narrow rule (ideally its own helper) for its own units.
> Our helper refuses every unit that is not ours. The deploy user stops being root-equivalent only when **no**
> broad rule is left for it, so #542 is not closed while any project still needs one.

Do this once per box, as the operator, from the deploy checkout (`~/dramatic_options`). The checkout must be at a
commit that contains the helper (DEV: `main`; PROD: `production`). The deploy user is `console` on PROD and
`rozavala` on DEV; set `U` to match.

```bash
U=console        # PROD;  on DEV: U=rozavala
# 1. The sudoers drop-in, checked before it is installed. It is inert until step 2 creates the path.
#    The file name has no '.', because sudo skips drop-ins whose names contain one.
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/dramatic-options-deployctl\n' "$U" > ~/deployctl.sudoers
sudo visudo -cf ~/deployctl.sudoers
sudo install -o root -g root -m 0440 ~/deployctl.sudoers /etc/sudoers.d/dramatic-options-deployctl
sudo visudo -c && rm ~/deployctl.sudoers
# 2. The helper itself, root-owned 0755. Repeat this step whenever the helper changes (a deploy WARNING says so).
sudo install -o root -g root -m 0755 ~/dramatic_options/scripts/deployctl/dramatic-options-deployctl \
    /usr/local/sbin/dramatic-options-deployctl
# 3. Check, as the deploy user:
sudo -n -l | grep -F /usr/local/sbin/dramatic-options-deployctl                       # the rule is there
sudo -n /usr/local/sbin/dramatic-options-deployctl is-active dramatic-options-l1.timer  # prints active/inactive
sudo -n /usr/local/sbin/dramatic-options-deployctl start sshd.service; echo "exit $?"   # REFUSED ... exit 2
# 4. Run a deploy (CI, or `ENV_NAME=<env> ./deploy.sh`). It must finish green, with no "could not install" and
#    no deployctl WARNING. Unchanged units are not reinstalled, so this proves the control path only. To prove the
#    install path, rewrite one installed unit with its own (already rendered) content; the file stays byte-identical:
sudo -n /usr/local/sbin/dramatic-options-deployctl install dramatic-options-l1.timer \
    < /etc/systemd/system/dramatic-options-l1.timer && echo installed
```

**5. Only after a green deploy through the helper**, and after the sibling-project check in the WARNING above,
remove the broad rules.

First, a one-time audit of what the broad rules could already have left in `/etc/systemd/system`. Run as the operator:

```bash
# a) drop-ins can override any directive of a unit the gate checked: the unit's own (<unit>.d), a prefix one
#    (systemd applies dramatic-.service.d and dramatic-options-.service.d to every dramatic-options-* service) and the
#    type-wide ones (service.d, timer.d apply to EVERY service/timer). Expect NO output:
sudo find /etc/systemd/system /etc/systemd/system.control /run/systemd/system /run/systemd/system.control \
    -maxdepth 1 \( -name 'dramatic-options-*.service.d' -o -name 'dramatic-options-*.timer.d' \
    -o -name 'dramatic-options-*.d' -o -name 'dramatic-*.d' -o -name 'service.d' -o -name 'timer.d' \) 2>/dev/null
# b) our unit files must be regular, root-owned, 0644 files. Expect NO output (no symlink, nothing else):
sudo find /etc/systemd/system -maxdepth 1 -name 'dramatic-options-*' \
    \( ! -type f -o ! -user root -o -perm /022 \) -exec ls -ld {} +
# c) the retired Streamlit unit: if it is still installed, remove it (the helper only stops and disables it):
ls -l /etc/systemd/system/dramatic-options-dashboard.service 2>/dev/null \
    && sudo rm /etc/systemd/system/dramatic-options-dashboard.service && sudo systemctl daemon-reload
# d) what systemd actually reads for each of our 12 units (each "# /..." header line names a file it read):
systemctl cat dramatic-options-l0.service dramatic-options-l0.timer dramatic-options-l1.service \
    dramatic-options-l1.timer dramatic-options-l2.service dramatic-options-l2.timer dramatic-options-notify@.service \
    dramatic-options-post-l1.service dramatic-options-post-l1.timer dramatic-options-reach.service \
    dramatic-options-reach.timer dramatic-options-web.service | grep '^# /'
```

Anything a) or b) prints for a `dramatic-*` name, and any file d) names other than
`/etc/systemd/system/dramatic-options-<unit>`, was not written by the helper: read it, and remove it before you go
on. The type-wide `service.d`/`timer.d` directories may belong to other software on the box: read them, and remove
only what should not be there (anything that touches our units, or that the operator does not recognise). (`systemctl cat` with a unit that is not installed
prints an error for that unit; that is expected only for one whose deploy has not landed yet.) Then remove the broad rules. List them first with
`sudo grep -rn 'systemctl\|/etc/systemd/system' /etc/sudoers /etc/sudoers.d/`, edit with `sudo visudo` (or
`sudo visudo -f /etc/sudoers.d/<file>`), and run `sudo visudo -c` afterwards.

- **PROD (`console`, classic sudo):** remove
  - `NOPASSWD: /usr/bin/systemctl`
  - `NOPASSWD: /usr/bin/cp /tmp/* /etc/systemd/system/*`
- **DEV (`rozavala`, sudo-rs):** remove
  - `NOPASSWD: /usr/bin/systemctl`
  - the 12 per-unit tee lines, `NOPASSWD: /usr/bin/tee /etc/systemd/system/<unit>`, for `dramatic-options-l0.service`,
    `-l0.timer`, `-l1.service`, `-l1.timer`, `-l2.service`, `-l2.timer`, `-notify@.service`, `-post-l1.service`,
    `-post-l1.timer`, `-reach.service`, `-reach.timer` and `-web.service`.
  - **Keep** `NOPASSWD: /usr/bin/systemctl restart zavala-family.service`. It belongs to another project.
  - DEV's `rozavala` also holds `(ALL : ALL) ALL` (password-gated): it is the operator's own admin account. On DEV
    this step narrows the *non-interactive* path (the CI deploy key) only.

Then verify (read-only) that nothing broad is left:
`sudo -n -l | grep -E '/usr/bin/systemctl$|/etc/systemd/system/\*|/usr/bin/(cp|tee) /etc/systemd'`.
No output means the deploy user's only privileged command for our units is the helper. Run one more deploy to
confirm.

**Not closed by the helper:**
- systemd reads `EnvironmentFile=` as root before it drops to `User=`. A deploy user who points `~/dramatic_options/.env`
  at a root-only file can therefore have that file's `KEY=value` lines loaded into a service that runs as
  themselves. This is a read leak, not a write or execute path.
- `notify@` keeps `SupplementaryGroups=systemd-journal`, so it can read the whole journal.

Both were true before #542 too. The planned follow-up for the first: drop `EnvironmentFile=` from the templates.
Python already loads the `.env` itself with `load_dotenv`, so systemd (root) need not read it at all.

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
