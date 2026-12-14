#!/bin/bash
set -e
# =============================================================================
# dramatic_options — Deployment Script (T2.5 PR2: forward loop, oneshot+timer)
#
# Run model: the single-cycle orchestrator.py is fired by systemd TIMERS, not a
# long-lived service:
#   • dramatic-options-l0.{service,timer}  — weekly Sun 08:00 ET discovery scan (--discover, no trading)
#   • dramatic-options-l1.{service,timer}  — daily 15:45 ET full cycle (council + entries + monitor)
#   • dramatic-options-l2.{service,timer}  — ~30min intraday monitor (--monitor, no council/LLM)
#   • dramatic-options-post-l1.{service,timer} — weekdays 16:10 ET post-L1 measurement (#456 repeat probe, #464 held reads)
#   • dramatic-options-notify@.service     — OnFailure Pushover pager (instanced per failed unit)
#
# This script: stop timers/in-flight cycle -> rotate logs -> deps -> migrations
#   -> verify gate (rolls back on failure) -> install+render units -> arm timers
#   -> verify timers active -> sync worktree.
#
# Units are INSTALLED on BOTH envs but the timers are ENABLED only where
# FORWARD_ENABLED=true (DEV=paper trades; PROD=real-money stays installed-but-inert
# until T4). The oneshot .service units are NEVER `systemctl start`ed by this script
# (that would run a full live cycle synchronously) — only the timers are armed.
#
# Called by: .github/workflows/deploy.yml (SSH after git pull). Manual:
#   cd ~/dramatic_options && ENV_NAME=DEV ./deploy.sh
# =============================================================================

# --- Detect repo root -------------------------------------------------------
if [ -f "pyproject.toml" ] || [ -f "deploy.sh" ]; then
    REPO_ROOT=$(pwd)
else
    REPO_ROOT=~/dramatic_options
fi
cd "$REPO_ROOT"

# --- Configuration ----------------------------------------------------------
ENV_NAME_GIVEN="${ENV_NAME:-}"                     # what the caller passed, before the default (#468 guard)
ENV_NAME="${ENV_NAME:-DEV}"                       # DEV | PROD
SERVICE_PREFIX="dramatic-options"
SYSTEMD_SRC="scripts/systemd"                      # unit templates (rendered at install time)
SYSTEMD_DST="/etc/systemd/system"
# #542: the root-owned helper one narrow sudo rule allows (DEPLOYMENT.md, "The deployctl helper"). Once the operator
# has installed it, every privileged call below goes through it; while it is absent the deploy runs the pre-#542
# commands unchanged. A fixed path, never read from the environment (sudo only allows this exact path anyway).
DEPLOYCTL="/usr/local/sbin/dramatic-options-deployctl"
# post-l1 (#456 §10.12 + #464 §10.13): measurement only, after the L1; each pass refuses quietly (exit 0) when off.
TIMERS=("${SERVICE_PREFIX}-l0.timer" "${SERVICE_PREFIX}-l1.timer" "${SERVICE_PREFIX}-l2.timer" "${SERVICE_PREFIX}-reach.timer" "${SERVICE_PREFIX}-post-l1.timer")
SERVICES=("${SERVICE_PREFIX}-l0.service" "${SERVICE_PREFIX}-l1.service" "${SERVICE_PREFIX}-l2.service" "${SERVICE_PREFIX}-reach.service" "${SERVICE_PREFIX}-post-l1.service")
# The §5b observability dashboard — a LONG-RUNNING service (not a oneshot timer-fired one), armed separately
# (apply_dashboard) and fail-soft: its failure never rolls back trading. install_units globs *.service so the
# unit lands on both boxes automatically; only the arming differs by env.
DASHBOARD_SERVICE="${SERVICE_PREFIX}-dashboard.service"
WEB_SERVICE="${SERVICE_PREFIX}-web.service"        # the React/FastAPI dashboard (dashboard_web/); armed like DASHBOARD_SERVICE, fail-soft
ENV_FILE="$REPO_ROOT/.env"                         # the file systemd EnvironmentFile reads
HEALTH_URL="${HEALTH_URL:-}"                       # EMPTY: the trading loop has no HTTP endpoint. (The §5b
                                                   # dashboard IS an HTTP server on 8601, deliberately kept OUT
                                                   # of the verify gate — its failure is fail-soft.)
# T4 arming (#468): the units that place or manage orders, and so get `--live` when this box is armed. Only L1 and
# L2 build a broker (orchestrator.run_once, and the KILL cancel inside it); L0 (--discover) and post-l1 (--post-l1)
# return before --live is read and build only a data client, so they never get it. The decision itself
# (live_arming_check: the operator's root-owned marker AND the .env already armed) lives in scripts/live_arming.sh,
# shared with verify_deploy.sh. Sourced here, before anything changes: a missing helper aborts the deploy (set -e).
LIVE_UNITS=("${SERVICE_PREFIX}-l1.service" "${SERVICE_PREFIX}-l2.service")
LIVE_FLAG=""                                       # " --live" only after resolve_live_flag says ARMED
# shellcheck source=scripts/live_arming.sh
. "$REPO_ROOT/scripts/live_arming.sh"
# The arming guards (#468), before the lock and before systemd is touched, in scripts/predeploy_guard.sh (the deploy
# workflow runs the same script BEFORE it moves the checkout). It refuses when a marker exists and this deploy was
# not GIVEN the env it names (a bare `./deploy.sh` defaults to DEV and would re-render an armed PROD's L1/L2 without
# --live), and when installed L1/L2 carry --live that this deploy would strip while FORWARD_ENABLED keeps the timers
# firing. Aborting here changes nothing on the box. With no marker and no --live installed it is a no-op.
if ! ENV_NAME="$ENV_NAME_GIVEN" bash "$REPO_ROOT/scripts/predeploy_guard.sh" "$SYSTEMD_DST" "${LIVE_UNITS[@]}"; then
    exit 1
fi

# Prevent overlapping deploys
DEPLOY_LOCK="/tmp/${SERVICE_PREFIX}-deploy.lock"
echo "$$" > "$DEPLOY_LOCK"
trap "rm -f '$DEPLOY_LOCK'" EXIT

# --- Timer-tick collision guard (2026-07-04; schedule-free since #513) ------------------------------
# A deploy's stop_units SIGTERMs an in-flight oneshot: the 2026-07-02 19:59:59 deploy killed the 20:00 L2 mid-marks
# (benign for a mark-only unit, NOT for an L1 between an order's submission and its journal write). The guard used to
# hardcode the ticks in summer-time UTC (13:00-20:30 + the 19:45 L1); after DST ended on 2026-11-01 it guarded none
# of the 20:45 L1, the 21:00/21:30 L2 or the 21:10 post-L1 (#513). It now reads systemd instead of a schedule: WAIT
# while any of our oneshots (SERVICES) is running, or while any of our timers (TIMERS) fires within 60 s. That tracks
# DST and every timer added later. Bounded (~18 min, enough for a post-L1 with the #456 probe on), then proceed.
wait_clear_of_ticks() {
    local u t v next_s now_s busy
    for _ in $(seq 1 24); do
        busy=""
        for u in "${SERVICES[@]}"; do
            case "$(systemctl is-active "$u" 2>/dev/null)" in
                active|activating|deactivating|reloading) busy="$u is running"; break ;;
            esac
        done
        if [ -z "$busy" ]; then
            now_s=$(date +%s)
            for t in "${TIMERS[@]}"; do
                # Unix timestamps (@<epoch>): no locale/TZ parsing. A failed read is reported and skipped, never a
                # silent set -e abort; the is-active check above still guards a running unit.
                v=$(systemctl show --timestamp=unix -p NextElapseUSecRealtime --value "$t" 2>/dev/null) \
                    || { echo "deploy: could not read $t's next run — not waiting on it"; continue; }
                case "$v" in @[0-9]*) next_s=${v#@} ;; *) continue ;; esac   # empty / n/a: inert env (PROD), unscheduled
                # Symmetric window: systemd may dispatch up to AccuracySec (1 min) AFTER the scheduled instant, so a
                # tick that is due but not yet dispatched is as dangerous as one about to be (#516 review).
                if (( next_s - now_s >= -60 && next_s - now_s <= 60 )); then busy="$t fires at @$next_s (now @$now_s)"; break; fi
            done
        fi
        if [ -z "$busy" ]; then return 0; fi
        echo "deploy: $busy — waiting 45s to avoid SIGTERMing an in-flight cycle"
        sleep 45
    done
    return 0  # never block a deploy indefinitely
}
wait_clear_of_ticks

# =========================================================================
# STEP 0: Capture rollback point BEFORE any changes
# =========================================================================
PREV_COMMIT=$(git rev-parse HEAD~1 2>/dev/null || echo "")
CURR_COMMIT=$(git rev-parse HEAD)
echo "--- Deploy ($ENV_NAME): $CURR_COMMIT (rollback target: ${PREV_COMMIT:-none}) ---"

# --- Helpers ----------------------------------------------------------------

# Every privileged systemctl call (#542): through the deployctl helper when it is installed, else exactly as before.
priv_systemctl() {
    if [ -x "$DEPLOYCTL" ]; then
        sudo -n "$DEPLOYCTL" "$@"
    else
        sudo systemctl "$@"
    fi
}

# The same, one unit per call when the helper is installed (#574 round 2, M1): the helper refuses a WHOLE call over
# one name it does not know, so a list would stop or disable nothing. Without the helper, today's single list call.
# Usage: priv_systemctl_each <verb> [--now] <unit>...
priv_systemctl_each() {
    if [ ! -x "$DEPLOYCTL" ]; then
        sudo systemctl "$@"
        return
    fi
    local verb=$1 u rc=0
    local -a opts=()
    shift
    if [ "${1:-}" = --now ]; then
        opts=(--now)
        shift
    fi
    for u in "$@"; do
        sudo -n "$DEPLOYCTL" "$verb" ${opts[@]+"${opts[@]}"} "$u" || rc=$?
    done
    return "$rc"
}

# Before STEP 1 (#574 rounds 2-3): with the helper installed, ask it whether it knows every unit this tree will stop,
# disable, enable and install. A helper older than the tree (a unit added since the operator installed it) refuses
# those names with exit 2. This only WARNS, loudly, and the deploy goes on: the CI workflow has already moved the
# checkout (`git reset --hard`) before deploy.sh runs, so stopping here would leave the new code under the old venv
# with the timers still armed. Going on, the per-unit stop/disable reach every unit the helper knows, and a unit it
# refuses ends in the deploy's existing failure paths (a stale install fails the deploy at the end; a timer it cannot
# arm fails STEP 8, which rolls back). A no-op when the helper is absent.
deployctl_preflight() {
    [ -x "$DEPLOYCTL" ] || return 0
    local src rc=0
    local -a installs=()
    for src in "$SYSTEMD_SRC"/*.service "$SYSTEMD_SRC"/*.timer; do
        if [ -f "$src" ]; then installs+=("$(basename "$src")"); fi
    done
    { sudo -n "$DEPLOYCTL" check stop "${TIMERS[@]}" "${SERVICES[@]}" "$DASHBOARD_SERVICE" "$WEB_SERVICE" \
        && sudo -n "$DEPLOYCTL" check enable "${TIMERS[@]}" "$WEB_SERVICE" \
        && { [ "${#installs[@]}" -eq 0 ] || sudo -n "$DEPLOYCTL" check install "${installs[@]}"; }; } || rc=$?
    [ "$rc" -eq 0 ] && return 0
    echo "  !!! ================================================================== !!!"
    if [ "$rc" -eq 2 ]; then
        echo "  !!! deployctl is older than this tree — reinstall it; units it doesn't know will fail below"
        echo "  !!! (DEPLOYMENT.md, The deployctl helper, step 2; its refusal is printed above)"
    else
        echo "  !!! could not run $DEPLOYCTL through sudo -n (exit $rc) — check its sudoers rule;"
        echo "  !!! every privileged step below will fail"
    fi
    echo "  !!! ================================================================== !!!"
    return 0
}

# Write one rendered unit file ($2) to $SYSTEMD_DST/$1 (#542): through the helper when it is installed (it checks the
# name and the content and writes atomically), else the two pre-#542 sudo shapes. Classic sudo (PROD) allows the
# wildcard rule `NOPASSWD: /usr/bin/cp /tmp/* /etc/systemd/system/*`; sudo-rs (DEV) refuses wildcards in arguments,
# so it carries one exact `NOPASSWD: /usr/bin/tee /etc/systemd/system/<unit>` per unit.
install_unit_file() {
    if [ -x "$DEPLOYCTL" ]; then
        sudo -n "$DEPLOYCTL" install "$1" < "$2"
    else
        sudo -n cp "$2" "$SYSTEMD_DST/$1" 2>/dev/null \
            || sudo -n tee "$SYSTEMD_DST/$1" < "$2" > /dev/null
    fi
}

# Read FORWARD_ENABLED from the LIVE-CHECKOUT .env. We GREP a single key — we never `source`
# the file (it must never execute arbitrary content). Absent/unset/anything-not-truthy => false.
forward_enabled() {
    [ -f "$ENV_FILE" ] || { echo "false"; return; }
    local v
    v=$(grep -E '^[[:space:]]*FORWARD_ENABLED[[:space:]]*=' "$ENV_FILE" 2>/dev/null \
        | tail -1 | cut -d= -f2- | tr -d "\"' \t\r")
    case "$(printf '%s' "$v" | tr '[:upper:]' '[:lower:]')" in
        1|true|yes|on) echo "true" ;;
        *)             echo "false" ;;
    esac
}

# T4 arming (#468): decide, once per render pass, whether this box renders `--live` (LIVE_FLAG). Recomputed from the
# marker and the .env on every install_units call, the rollback's included, so a rollback keeps an armed box armed
# (an armed L2 without --live could not reconcile or close a live order) and never arms an unarmed one. Says so
# LOUDLY in the deploy log when armed, and when the marker and the .env disagree (then it renders nothing).
resolve_live_flag() {
    live_arming_check "$ENV_FILE" "$ENV_NAME"
    if [ "$LIVE_ARMED" = "1" ]; then
        LIVE_FLAG=" --live"
        echo "  !!! ================================================================== !!!"
        echo "  !!! LIVE ARMED on $ENV_NAME: rendering --live into ${LIVE_UNITS[*]}"
        echo "  !!! $LIVE_ARMING_REASON"
        local dry
        dry=$(_arming_env_value "$ENV_FILE" DRY_RUN)
        case "$dry" in
            1|true|yes|on) echo "  !!! DRY_RUN=$dry: the live path logs every order and transmits nothing" ;;
            "")            echo "  !!! DRY_RUN is unset in .env: config.json safety.dry_run decides — check it" ;;
            "<conflict>")  echo "  !!! DRY_RUN is assigned conflicting values in .env: treat this box as TRANSMITTING" ;;
            *)             echo "  !!! DRY_RUN=$dry: the live path is TRANSMITTING REAL-MONEY ORDERS" ;;
        esac
        echo "  !!! ================================================================== !!!"
    else
        LIVE_FLAG=""
        if [ "$LIVE_ARMING_LOUD" = "1" ]; then
            echo "  !!! LIVE ARMING $LIVE_ARMING_REASON — rendering NO --live (fail-closed)"
        else
            echo "  live arming: $LIVE_ARMING_REASON — no --live"
        fi
    fi
}

# Render a unit template to stdout, substituting the install-time placeholders so the same
# tracked file is correct on DEV (rodrigo) and PROD (console) without hardcoded paths.
# When LIVE_FLAG is set (resolve_live_flag said ARMED), the ExecStart of a LIVE_UNITS unit gets ` --live` appended;
# with LIVE_FLAG empty the sed call is exactly the pre-#468 one, so every unarmed box renders byte-identical units.
render_unit() {
    local -a live_args=()
    local u
    if [ -n "$LIVE_FLAG" ]; then
        for u in "${LIVE_UNITS[@]}"; do
            if [ "$(basename "$1")" = "$u" ]; then
                live_args=(-e "s|^\(ExecStart=.*\)\$|\1${LIVE_FLAG}|")
            fi
        done
    fi
    sed -e "s|__REPO_ROOT__|${REPO_ROOT}|g" \
        -e "s|__USER__|$(id -un)|g" \
        -e "s|__GROUP__|$(id -gn)|g" \
        -e "s|__ENV_NAME__|${ENV_NAME}|g" \
        "${live_args[@]}" \
        "$1"
}

# Render every template in $SYSTEMD_SRC and install into $SYSTEMD_DST when it differs.
# Sets UNITS_CHANGED=1 and reloads systemd if anything changed. A unit that cannot be installed is
# appended to UNITS_FAILED: the deploy still finishes every step (timers stay armed on the old units),
# then exits non-zero at the end. A stale installed unit is a deploy FAILURE, never a warning — DEV's
# missing sudo rule hid a week of drift until the 2026-10-15 pkill fix could not land (#312).
UNITS_CHANGED=0
UNITS_FAILED=""
install_units() {
    UNITS_CHANGED=0
    UNITS_FAILED=""
    resolve_live_flag
    if [ ! -d "$SYSTEMD_SRC" ]; then
        echo "  (no $SYSTEMD_SRC in this tree — nothing to install)"
        return 0
    fi
    local src name tmp
    # #542: the installed helper's allowlist must match this tree's units; only the operator can reinstall it.
    if [ -x "$DEPLOYCTL" ] && [ -f scripts/deployctl/dramatic-options-deployctl ] \
            && ! cmp -s "$DEPLOYCTL" scripts/deployctl/dramatic-options-deployctl; then
        echo "  WARNING: $DEPLOYCTL differs from this tree's scripts/deployctl/dramatic-options-deployctl;"
        echo "           the operator should reinstall it (DEPLOYMENT.md, The deployctl helper)"
    fi
    for src in "$SYSTEMD_SRC"/*.service "$SYSTEMD_SRC"/*.timer; do
        [ -f "$src" ] || continue
        name=$(basename "$src")
        tmp=$(mktemp)
        render_unit "$src" > "$tmp"
        if ! diff -q "$tmp" "$SYSTEMD_DST/$name" >/dev/null 2>&1; then
            echo "  Installing unit: $name"
            if install_unit_file "$name" "$tmp"; then
                UNITS_CHANGED=1
            elif [ -x "$DEPLOYCTL" ]; then
                echo "  ERROR: $DEPLOYCTL refused or failed to install $name (reason above). A new unit file or"
                echo "         directive needs the operator to reinstall the helper (DEPLOYMENT.md, The deployctl helper)."
                UNITS_FAILED="$UNITS_FAILED $name"
            else
                echo "  ERROR: could not install $name (needs NOPASSWD: /usr/bin/cp /tmp/* /etc/systemd/system/*,"
                echo "         or on sudo-rs: NOPASSWD: /usr/bin/tee $SYSTEMD_DST/$name)"
                UNITS_FAILED="$UNITS_FAILED $name"
            fi
        fi
        rm -f "$tmp"
    done
    if [ "$UNITS_CHANGED" -eq 1 ]; then
        if ! priv_systemctl daemon-reload; then
            echo "  ERROR: daemon-reload failed"
            UNITS_FAILED="$UNITS_FAILED (daemon-reload)"
        fi
    fi
}

# T4 arming (#468): the INSTALLED L1 and L2 must both carry the --live decision this deploy made (both --live when
# armed, neither when not). install_units records a failed install and carries on, so without this an armed deploy
# whose L2 install failed would enable timers over an L1 with --live and an L2 without (live orders never
# reconciled), and a disarming deploy could leave one unit still --live. Reads files only; on an unarmed box whose
# installed units carry no --live (every box today) it always passes, so the deploy runs exactly as before.
LIVE_UNITS_MISMATCH=""
live_units_installed_as_decided() {
    local u want have
    LIVE_UNITS_MISMATCH=""
    want=none; [ -n "$LIVE_FLAG" ] && want=live
    for u in "${LIVE_UNITS[@]}"; do
        have=none
        grep -qE '^ExecStart=.* --live$' "$SYSTEMD_DST/$u" 2>/dev/null && have=live
        [ "$have" = "$want" ] || LIVE_UNITS_MISMATCH="$LIVE_UNITS_MISMATCH $u(installed: $have, decided: $want)"
    done
    [ -z "$LIVE_UNITS_MISMATCH" ]
}

# Arm timers where this env trades; otherwise guarantee they are inert. NEVER starts the
# oneshot .service units (that would run a full live cycle now).
apply_timers() {
    if [ "$(forward_enabled)" = "true" ] && ! live_units_installed_as_decided; then
        # Refuse to enable ANY timer over units that disagree on --live: disable them all (a stopped-but-enabled timer
        # would come back at reboot). STEP 8 then fails on the inactive timers and rolls back, whose own
        # install_units + apply_timers re-decide and re-check.
        echo "  !!! INSTALLED L1/L2 DISAGREE WITH THE ARMING DECISION:$LIVE_UNITS_MISMATCH"
        echo "  !!! NOT enabling any timer (fail-closed); disabling them all."
        priv_systemctl_each disable --now "${TIMERS[@]}" 2>/dev/null || true
        return 0
    fi
    if [ "$(forward_enabled)" = "true" ]; then
        echo "  FORWARD_ENABLED=true → enabling timers (this env trades)."
        # One timer per call (#456 review): `enable --now` of a list is all-or-nothing, so one missing unit file
        # (e.g. a new unit sudo-rs could not install) would leave EVERY timer unarmed, in the rollback too.
        local t
        for t in "${TIMERS[@]}"; do
            priv_systemctl enable --now "$t" || echo "  WARNING: enable --now $t failed (verified in STEP 8)"
        done
    else
        echo "  FORWARD_ENABLED=false → timers installed-but-inert (no trading on this env)."
        priv_systemctl_each disable --now "${TIMERS[@]}" 2>/dev/null || true
    fi
}

# RETIRED 2026-10-06 (operator): the Streamlit dashboard (:8601) is superseded by the web dashboard / installable
# app (dashboard_web/, :8602). This keeps it stopped and disabled on every env, so a box that still has the old
# unit installed never runs it again. FAIL-SOFT, outside the verify gate. dashboard.py stays in the tree as the
# panel-parity reference (dashboard_web/api/test_snapshot_parity.py) and can still be run by hand.
apply_dashboard() {
    echo "  Streamlit dashboard: retired — ensuring $DASHBOARD_SERVICE is stopped and disabled."
    priv_systemctl disable --now "$DASHBOARD_SERVICE" 2>/dev/null || true
}

# Arm the LONG-RUNNING web dashboard (dashboard_web/: FastAPI + React SPA on 127.0.0.1:8602, reached via the
# box's tailnet-only `tailscale serve --https=8602`). ARMED ON EVERY ENV, PROD included before T4 (operator
# 2026-10-06: "enable PROD even though there's nothing yet, just to have it ready") — it is read-only and
# keyless with no trading path, so the installed PROD app is ready at T4. Unlike apply_dashboard (Streamlit,
# still DEV/forward_enabled-only). FAIL-SOFT and OUTSIDE the verify gate. Builds the SPA here (fail-soft): a build failure leaves the prior
# dist or serves API-only (server.py mounts dist only if present), never blocking trading. Every command is
# guarded so `set -e` can't trip on it. Guards on the wrapper's PRESENCE (a rollback across the introducing
# commit has no wrapper → don't enable a unit whose ExecStart is gone).
apply_web_dashboard() {
    if [ ! -f scripts/dashboard_web_run.sh ]; then
        echo "  Web dashboard: no scripts/dashboard_web_run.sh in this tree — leaving it stopped."
        priv_systemctl disable --now "$WEB_SERVICE" 2>/dev/null || true
        return 0
    fi
    chmod +x scripts/dashboard_web_run.sh 2>/dev/null || true   # repair an exec bit stripped on the box
    if [ -d dashboard_web/ui ] && command -v npm >/dev/null 2>&1; then
        echo "  Web dashboard: building the SPA (npm ci && build)..."
        ( cd dashboard_web/ui && npm ci --no-audit --no-fund && npm run build ) \
            || echo "  WARNING: web SPA build failed (fail-soft — API serves without the SPA; trading unaffected)"
    else
        echo "  Web dashboard: npm or dashboard_web/ui missing — skipping build (API-only if started)."
    fi
    echo "  Web dashboard: enabling + starting ($WEB_SERVICE) on $ENV_NAME."
    priv_systemctl enable --now "$WEB_SERVICE" \
        || echo "  WARNING: web dashboard enable --now failed (fail-soft — trading is unaffected)"
}

# Stop scheduling AND any in-flight oneshot so a `git reset` never lands under a live cycle (R4).
stop_units() {
    priv_systemctl_each stop "${TIMERS[@]}" "${SERVICES[@]}" "$DASHBOARD_SERVICE" "$WEB_SERVICE" 2>/dev/null || true
    # Belt-and-suspenders: reap a hand-started dashboard (the pre-service manual instance / an orphan).
    # PORT-qualified — real_options' dashboard is ALSO `streamlit run dashboard.py` on this host (port 8501),
    # so match ONLY our port (8601) to never SIGTERM theirs.
    pkill -f "streamlit.*server.port 8601" 2>/dev/null || true
    pkill -f "uvicorn.*dashboard_web/api" 2>/dev/null || true   # the web dashboard (its own service / a manual run; pattern-qualified, distinct from real_options' uvicorn dashboard_api.app)
}

# Verify the TIMERS are active where the env trades. We assert the timers (a oneshot .service is
# `inactive` between runs — asserting its is-active would falsely fail). No-op on an inert env.
verify_timers() {
    [ "$(forward_enabled)" = "true" ] || { echo "  (FORWARD_ENABLED=false — timers intentionally inert)"; return 0; }
    local t
    for t in "${TIMERS[@]}"; do
        if ! priv_systemctl is-active --quiet "$t"; then
            echo "  ERROR: timer $t is NOT active after enable!"
            return 1
        fi
    done
    echo "  Timers active: ${TIMERS[*]}"
    return 0
}

# Rollback: reset code AND re-sync the unit files (R4) — /etc must match the running commit and
# the timers must be re-armed per the (rolled-back) .env, not just `git reset`.
# NOTE: rolling back ACROSS the commit that first introduced the units (i.e. the very first PR2
# deploy) finds no templates in the prior tree, so it can only stop/disable the timers — verify
# by hand (this is exactly the path the pre-merge DEV rehearsal exercises).
rollback_and_restart() {
    echo ""
    echo "!!! ===================================================== !!!"
    echo "!!! DEPLOYMENT FAILED — INITIATING AUTOMATIC ROLLBACK      !!!"
    echo "!!! ===================================================== !!!"
    if [ -n "$PREV_COMMIT" ]; then
        echo "--- Rolling back to $PREV_COMMIT ---"
        stop_units
        git reset --hard "$PREV_COMMIT"
        [ -d "venv" ] && source venv/bin/activate
        [ -f requirements.txt ] && pip install -r requirements.txt --quiet
        mkdir -p logs
        install_units      # re-render the rolled-back tree's units (R4)
        apply_timers       # re-arm per the rolled-back .env
        apply_dashboard    # re-arm the dashboard per the rolled-back tree (fail-soft, guarded)
        apply_web_dashboard # re-arm the web dashboard per the rolled-back tree (fail-soft, guarded)
        echo "--- Rollback complete. Units re-synced to $PREV_COMMIT. ---"
        echo "--- MANUAL INVESTIGATION REQUIRED ---"
    else
        echo "--- No previous commit available for rollback ---"
        echo "--- MANUAL INTERVENTION REQUIRED ---"
    fi
    exit 1
}

# =========================================================================
# STEP 1: Stop timers + any in-flight cycle (before touching the checkout)
# =========================================================================
deployctl_preflight   # #574: WARN before STEP 1 when the installed helper does not know this tree's units
echo "--- 1. Stopping timers / in-flight cycle... ---"
stop_units

# =========================================================================
# STEP 2: Rotate logs (deploy's own log; the units themselves log to journald)
# =========================================================================
echo "--- 2. Rotating logs... ---"
mkdir -p logs
ROTATE_DATE=$(date --iso=s)
[ -f logs/app.log ] && mv logs/app.log "logs/app-${ROTATE_DATE}.log" || true
find logs/ -name "*-20*.log" -mtime +7 -delete 2>/dev/null || true
touch logs/app.log
chmod 664 logs/app.log 2>/dev/null || true

# =========================================================================
# STEP 3: Activate venv + install deps
# =========================================================================
echo "--- 3. Installing/updating dependencies... ---"
if [ ! -d "venv" ]; then
    echo "  Creating virtual environment..."
    python3 -m venv venv
fi
source venv/bin/activate
if [ -f requirements.txt ]; then
    pip install -r requirements.txt
else
    echo "  No requirements.txt — skipping"
fi
# The dashboard deps — kept OUT of requirements.txt so the trading runtime stays lean; installed here so the
# live venv can run dramatic-options-web.service (fastapi/uvicorn). streamlit stays for running the retired
# dashboard.py by hand (the service itself is retired, 2026-10-06). (CI's test-dashboard job
# installs the same combined set, so a dep conflict fails CI rather than only the box.)
[ -f requirements-dashboard.txt ] && pip install -r requirements-dashboard.txt

# =========================================================================
# STEP 4: Directory scaffolding (idempotent)
# =========================================================================
echo "--- 4. Ensuring directory structure... ---"
mkdir -p logs data
echo "  Directories OK"

# =========================================================================
# STEP 5: Run migrations (idempotent — tracks state itself)
# =========================================================================
echo "--- 5. Running migrations... ---"
if [ -f "scripts/run_migrations.py" ]; then
    python scripts/run_migrations.py || echo "  Migrations issue (non-blocking)"
else
    echo "  No migration runner found, skipping"
fi

# =========================================================================
# STEP 6: Post-deploy verification gate (rolls back on failure)
# =========================================================================
echo "--- 6. Running post-deploy verification... ---"
chmod +x scripts/verify_deploy.sh 2>/dev/null || true
if [ -f "scripts/verify_deploy.sh" ]; then
    if ! ENV_NAME="$ENV_NAME" HEALTH_URL="$HEALTH_URL" bash scripts/verify_deploy.sh; then
        rollback_and_restart
    fi
else
    echo "  No verification script found, skipping"
fi

# =========================================================================
# STEP 7: Install systemd units + arm timers
# =========================================================================
echo "--- 7. Installing systemd units + arming timers... ---"
install_units
apply_timers
apply_dashboard       # fail-soft, never rolls back trading
apply_web_dashboard   # fail-soft, never rolls back trading (builds the SPA + arms the web service)

# =========================================================================
# STEP 8: Verify the timers are active (where this env trades)
# =========================================================================
echo "--- 8. Verifying timers... ---"
if ! verify_timers; then
    priv_systemctl list-timers "${SERVICE_PREFIX}-*" --no-pager 2>/dev/null || true
    rollback_and_restart
fi

# =========================================================================
# STEP 9: Sync Claude Code worktree (non-destructive, skips if unsafe)
# =========================================================================
echo "--- 9. Syncing Claude Code worktree... ---"
chmod +x scripts/sync_worktree.sh 2>/dev/null || true
if [ -f "scripts/sync_worktree.sh" ]; then
    bash scripts/sync_worktree.sh || echo "  Worktree sync issue (non-blocking)"
else
    echo "  No worktree sync script found, skipping"
fi

# A unit that could not be installed fails the deploy, after every other step has run.
if [ -n "$UNITS_FAILED" ]; then
    echo ""
    echo "--- DEPLOY FAILED: installed systemd units are STALE:$UNITS_FAILED ---"
    echo "--- The code is at $CURR_COMMIT, but systemd still runs the previous unit files. ---"
    echo "--- Fix the sudo rule on this host, then re-run the deploy. ---"
    exit 1
fi

echo ""
echo "--- Deployment finished successfully! ---"
echo "--- Commit: $CURR_COMMIT ($ENV_NAME, FORWARD_ENABLED=$(forward_enabled), --live $([ -n "$LIVE_FLAG" ] && echo 'RENDERED (ARMED)' || echo 'not rendered')) ---"
echo "--- $(date) ---"
