# Pre-T4 paper drills on DEV's paper account: the plan (#466, #463, #557)

**Status: PLAN ONLY. It places nothing.** Every `--send` step below runs only after the operator's go for that
session. Written 2026-12-08 from `main` at `30c6775`. DEV's checkout is also at `30c6775`.

**Approved and re-dated (2026-12-08, operator via the team lead):** the drills start **Mon 2026-12-14**. S1 is Mon
12-14, S2 Tue 12-15, and S3 Wed 12-16 as needed. The held short-dated contracts expire **Fri 12-18**. D7's
exercised shares are flattened **Mon 12-21**. D10 (the venue probe, built as a separate PR) runs on S2 or later,
once merged. `nyse_calendar.py` checked: 12-14 → 12-18 and 12-21 → 12-22 are all full trading days (no holiday, no
early close).

**Operator decision (2026-12-08):** there is no second paper account. The drills run on **DEV's existing paper
account**, during market hours, with the operator's go for each session. The *live* account is shared with
alpha_options and Finance, not with Real Options. Nothing here touches the live account.

Sources read: issues #466, #463, #467 and #444 (with comments); `scripts/drill_exit_paths.py` (its docstring,
`PATHS` and every refusal); `scripts/smoke_order_roundtrip.py`; `PREREG_REAL_MONEY_BROKER.md` (§3a–§3c, §5); PR #557's
"Venue behaviours to verify on paper before T4"; `broker.py` (`shared_account_reject`, `_resolve_submit`,
`order_status`, `submit_spread`); `venue_check.py`; `orchestrator._cancel_resting_entries_on_kill`; the T4 go/no-go
checklist draft §3 (`records/2026-11-10_t4_go_no_go_checklist_DRAFT.md`, PR #476); the L1/L2 timers on DEV
(read-only); DEV's journal (`?mode=ro`).

Checked offline while writing this: `tests/test_drill_exit_paths.py`, `tests/test_smoke_script.py` and
`tests/test_shared_account.py` pass (105 passed). `smoke_order_roundtrip.py --endpoint sim` completes a single-leg
and a vertical round trip with no keys. The drill's plan mode needs the paper keys (it reads quotes and the venue),
so it was **not** run here.

---

## 1. What each drill proves, and what it closes

| # | Drill | Script and path | What it proves on the venue | Closes or feeds |
|---|---|---|---|---|
| D1 | Profit-take | `drill_exit_paths.py --path profit-take` | `monitor.monitor_positions` fires a profit-take (multiple 0.01). The SELL_TO_CLOSE goes out at the bid, reconciles to `closed` with `exit_reason profit_take_*`, and afterwards venue = journal = 0. | T4 §3 row **"Exits proven end to end"** (profit-take); #466 |
| D2 | Time-stop | `--path time-stop` | The real `time_stop_dte` (21) on a ≤ 7-DTE contract leads to SELL_TO_CLOSE, then `closed`, then venue = journal. | T4 §3 "Exits" (time-stop); #466 |
| D3 | Unsellable, then orphaned | `--path unsellable` | With `min_close_bid` set above any bid, the triggered time-stop leaves the row **open**, tagged `orphaned`, and sends nothing (§3c). The venue still holds 1, matching the journal's 1. On the next tick, at the real `min_close_bid`, the normal path sells it. | #444 §3c behaviour on a real venue; #466 |
| D4 | Closed-market tick | `--path pre-market` | A tick with the market closed gives `monitor_mode` = (dry_run, mark_only). The time-stop is **deferred**, the row stays open, and nothing is sent. The next open tick sells it. | #451's shape on a venue; #466 |
| D5 | Resting close | `--path resting-close` | A DAY SELL_TO_CLOSE priced at the ask × 2 rests through the close and expires unfilled. The next session reconciles it (reopen), then re-sells at the bid. A 1-lot cannot part-fill, so **#449's partial branch is not exercised**. | The expired-unfilled close reconcile; #466 (and #557's per-attempt close id, `-a1`) |
| D6 | Expiry out of the money | `--path expiry-otm` | The contract is held through expiry. The drill journal books the expiry at intrinsic 0, and the venue removes the contract (`OPEXP`). The record shows when each view changed. | T4 §3 "Exits" (expiry); #444 |
| D7 | Expiry in the money | `--path expiry-itm` | The contract is held through expiry in the money. The record shows whether the paper venue **auto-exercises it into 100 shares** or liquidates it, and when the position API shows it. | #444's open venue question (exercise on paper); T4 §3 "Exits" |
| D8 | Foreign quantity (read only) | `--path time-stop --step open` **without `--send`**, on D1's contract while D1 holds it | `broker.venue_quantity` returns a quantity that this journal does not explain, and the pre-open check refuses (exit 2). It places nothing. | T4 §3 **"Foreign-quantity check exercised"**: **partial**. It is the same read and comparison as `paper_loop`'s `veto-foreign-quantity`, but a different caller. |
| D9 | Multi-leg round trip | `smoke_order_roundtrip.py --endpoint paper --contract L --limit debit --vertical-short S --sell-limit credit --send` | Shows whether the paper account accepts an mleg order, and how the venue reports the net `filled_avg_price` on the open and on the close: its sign, and time to fill. | #463 step 2 (and step 4 if the sign differs); T4 §3 **"Options approval level"**, multi-leg on **paper** only (the live level stays R4's) |
| D10 | Venue behaviours (#557) | **Follow-up script to build** (§4): `scripts/probe_venue_behaviours.py` | (1) The duplicate-`client_order_id` refusal: its 4xx and its exact JSON `message`. (2) A 404 from `get_order_by_client_id` for an absent id. (3) `legs` is null on a by-client-id read and present on a nested by-id read of a vertical. It also records the status strings seen (behaviour 5) and the submit-to-visible latency (a proxy for behaviour 4). | PR #557 "venue behaviours 1–3" (5 partly, 4 by proxy only) |

**Not covered (stated so nobody assumes otherwise):**
- **#449's partial-fill-then-expired close.** A 1-lot cannot part-fill, so it stays tested offline only.
- **#467's live slippage.** It needs the live account and the operator's go at arming (T4 decision 6 deferred it).
- **The do-not-exercise endpoint and its cutoff (4:00 vs 4:30 PM ET).** Never called.
- **Liquidation of an ITM long instead of exercise for lack of buying power.** DEV's paper equity is $98,783 (run
  #2331), which is enough to take delivery, so D7 should show an exercise, not a liquidation. The liquidation branch
  stays documented-only.
- **A debit spread held to expiry** (#444 "still unclear"). The drill refuses multi-leg orders, and the smoke script
  closes what it opens. It needs a decision and a script of its own; see §8.

---

## 2. Safety on DEV's paper account (DEV's real paper book lives there)

### 2.1 Names: outside the universe and the real book, and not reserved
DEV's real paper book today (journal, read-only): PL, FLNC, TITN, RDW, SMCI and UUUU. The 79 names in
`config.json` `universe`, `themes.json` and `universe_register.json` include **SPY** and NVDA.

- **SPY cannot be used.** `broker.RESERVED_OPTION_ROOTS` = {SPY, XSP, SPX, SPXW} is hard-coded and refused on both
  sides, on paper as well as live (`shared_account_reject` runs before the DRY_RUN branch). A SPY drill would be
  refused before anything is sent.
- **Drill names (none are in the universe, the register, the restricted list or the reserved roots):**

| Drill | Underlying | Why |
|---|---|---|
| D1, D2, D3 (one after another, same morning) | SOFI | high-volatility and liquid, so a 5–15%-OTM call clears the bid floor at ≤ 7 DTE (the drill docstring's examples) |
| D4 | RIVN | its own contract: it is held overnight beside D5–D7 |
| D5 | MARA | its own contract: it is held overnight |
| D6 | HOOD | its own contract: it is held to expiry |
| D7 | SOFI (ITM strike, so a different contract from D1–D3) | after D1–D3 are flat |
| D9 (vertical) | QQQ | tight markets on both legs. Not reserved, not in the universe. |
| D10 (probe) | IWM | not reserved, not in the universe; bid ≥ 0.20 on the chosen contract |

**UNVERIFIED:** the December 2026 prices and chains of these names. If a `--pick` returns "NO qualifying …", use the
next name in the list (PLTR, then HOOD, then RIVN). Do not raise `--budget` beyond §7.

### 2.2 What DEV's loop would see of a drill position (traced in code)
| DEV component | What it reads | Sees a drill position? | Result |
|---|---|---|---|
| L2 monitor (`monitor_positions`, `reconcile_pending`) | DEV journal rows and their order ids only | No (drill rows are only in the scratch DBs) | nothing |
| L2 venue check (`venue_check.venue_journal_check`) | per contract, **only contracts in DEV's real book**; shares only for real-book symbols within 2 sessions after a real leg's expiry | No (non-book contracts; SOFI shares are never read because no real-book SOFI leg exists) | no finding, no page |
| L1 pre-open foreign-quantity check (`paper_loop`, §3a.3) | **only the contract the L1 is about to open** (universe names) | No (drill names are outside the universe) | no veto, no page |
| KILL-time cancel (`_cancel_resting_entries_on_kill`) | DEV journal `pending` ids only, "never from an account listing" | No | a drill order is never cancelled by DEV |
| Opening equity read (`runs.equity`) | whole-account equity | **Yes**: drill P&L and any exercised shares move it | display only (the dashboard's broker-equity series); nothing sizes off it (`paper_loop` sizes off `convexity_book.account_equity`, #279) |

**Conclusion:** a drill position may stay open across any number of L2 ticks. No DEV check reads it, so no page is
expected, and none needs tolerating. **If a DEV page names a drill contract or a drill name, that is an abort**
(§6.2): the analysis above is wrong.

**Timing rule anyway:** run drill steps between ticks (`:05–:25`, `:35–:55`). DEV's L2 runs at `:00`/`:30`,
09:00–16:30 ET, Mon–Fri. Keep **15:35–16:10 ET** clear for the L1 (15:45; ~98 chain reads) and the 16:00 L2, which
avoids request contention (the #554 history), and a DEV log line in a tick window cannot be confused with a drill
step.

### 2.3 Guards that are already in the scripts
- **`drill_exit_paths.py`:**
  - `--send` is required to place anything. A plan runs on a discarded in-memory copy and its broker is
    `dry_run=True`.
  - Paper class and paper URL only.
  - Refuses `ALPACA_LIVE_*`, `LIVE_TRADING_ENABLED=true`, `PAPER=false` (checked before and after `load_config`),
    config `safety.paper` not true, and KILL on any trading step.
  - Scratch DB only: refuses the production journal, its file name, a hard link to it, or any non-drill DB. One DB
    per path.
  - Only the drill contract trades: qty 1, a buy ≤ `--budget`, ids rewritten to `do-drill-<tag>-…`, multi-leg always
    refused.
  - A cancel goes out only for an id that this scratch DB recorded.
  - Pages are suppressed. The account is never listed.
- **`smoke_order_roundtrip.py`:**
  - qty is hard-coded to 1, and the budget is enforced in the script.
  - DRY_RUN unless `--send`.
  - It never touches a journal.
  - **It does not refuse live variables and does not check KILL.** That is why it runs in the same scrubbed env (§3.1)
    and only after the preflight's KILL check.
- **`AlpacaPaperBroker`** (under both scripts): reserved roots on both sides, the restricted list on buys, and
  `do-` ids.

### 2.4 Two traps to avoid (found in the code)
1. **Never re-run a path's `open` on the same ET day against a fresh DB and the same contract.** The entry id is
   `do-drill-<tag>-open-<contract>-<ET date>`. A second send is the venue's duplicate; `_resolve_submit` looks it up
   and **adopts the earlier order**. If that order has already been sold, the new DB would journal a position the
   venue no longer holds. To retry, use a different contract or the next day.
2. **Never run the smoke twice on the same contract on the same date.** Its ids are `do-smokebuy-` /
   `do-smokesell-` / `do-smokevopen-` / `do-smokevclose-<contract>-<date>`. A re-run's buy is refused as a duplicate
   and then adopted from the first run, so the second run reports a "round trip" that placed nothing. That would be
   a misleading record.

### 2.5 The DEV checkout and the 12-07 → 12-18 stamp freeze
- The scripts run from DEV's checkout (`~/dramatic_options`, its venv), as the drill docstring says, with
  `PYTHONDONTWRITEBYTECODE=1`.
- They write only to `--db` and `--out` under `~/drill-2026-12/`, and the smoke's output goes there by `tee`. They
  write nothing to DEV's DB, config or `.env`.
- So the drills run **inside the 12-07 → 12-18 stamp freeze harmlessly**: they write only scratch DBs and the
  record file, never DEV's journal, `runs`, `model_mix`, config or `frame_version`. The 12-18 §10.12 look reads
  DEV's record, which holds no drill row. The 12-18 expiry and the look share a day, and neither touches the other.
- Preflight check: `git -C ~/dramatic_options rev-parse --short HEAD` must be `30c6775` or a later `main`. If DEV has
  moved, re-read the scripts' `--help` before the session.

---

## 3. Commands, in order

### 3.1 Setup (operator, once, before S1; nothing is sent)
**UNVERIFIED:** whether DEV's `.env` carries an `ALPACA_LIVE_*` name. This plan could not check it, because reading
`.env` was not permitted. The drill refuses if it does. The scrubbed env below works either way, so use it for every
script.

```bash
mkdir -p ~/drill-2026-12 && chmod 700 ~/drill-2026-12 && D=~/drill-2026-12
# the paper pair only (operator; never echo values):
install -m 600 /dev/null $D/paper.env
grep -E '^(export )?ALPACA_PAPER_(KEY_ID|SECRET_KEY)=' ~/dramatic_options/.env >> $D/paper.env
echo 'PAPER=true' >> $D/paper.env
cut -d= -f1 $D/paper.env            # expect exactly: ALPACA_PAPER_KEY_ID, ALPACA_PAPER_SECRET_KEY, PAPER (an "export " prefix is fine)

# a scrubbed, paper-only runner on DEV's checkout: no .env read (DRAMATIC_SKIP_DOTENV), no live names, no pycache
dox() { ( cd ~/dramatic_options && env -i PATH=/usr/bin:/bin HOME="$HOME" TZ=America/New_York \
          DRAMATIC_SKIP_DOTENV=1 PYTHONDONTWRITEBYTECODE=1 \
          bash -c 'set -a; . "$0"; set +a; exec venv/bin/python "$@"' "$D/paper.env" "$@" ); }
drill() { dox scripts/drill_exit_paths.py "$@"; }
smoke() ( set -o pipefail; dox scripts/smoke_order_roundtrip.py "$@" 2>&1 | tee -a $D/smoke463.log )
R="--out $D/record.md"
```
(`TZ=America/New_York` makes the smoke's `date.today()` an ET date, the same as the drill's ids.)

### 3.2 Preflight (every session, 09:35–09:55 ET, all read-only)
```bash
test ! -e ~/dramatic_options/KILL && echo "no KILL"
git -C ~/dramatic_options rev-parse --short HEAD                 # 30c6775 or later main
systemctl list-timers 'dramatic-options-*'                       # l1 15:45, l2 :00/:30 as usual
python3 -c "import sqlite3; c=sqlite3.connect('file:$HOME/dramatic_options/data/dramatic_options.db?mode=ro',uri=True); print(c.execute('select id, started_at, note from runs order by id desc limit 1').fetchone())"
#   expect the last L2's note "venue_check: contracts=6 match=6 mismatch=0 unknown=0 ..." (6 = today's real book)
dox -c 'from config_loader import load_config as l; s=l()["safety"]; print("paper", s["paper"], "live", s["live_trading_enabled"])'
#   expect: paper True live False
drill --path profit-take --step open --pick --symbol SOFI $R     # PLAN: a pick, "PLAN (not sent)", exit 0
```
**Go/no-go:** any surprise in the preflight means no session.

### 3.3 S1: **Mon 2026-12-14**. Held contracts expire **Fri 12-18** (4 DTE at the open).
The two-day paths (D4, D5) need an expiry after the next session (Tue 12-15); the drill computes this itself.
For D4–D7 pass `--max-dte 4`, so that nothing later than Fri 12-18 qualifies. Check that the printed `picked …` line
names `261218` for D6/D7. **UNVERIFIED:** whether these names list a nearer weekly (for example Wed 12-16), which
the pick would prefer. If one does, pass `--contract` with the 12-18 expiry and `--limit` at its ask instead of
`--pick`. D1–D3 close the same day, so any expiry the drill accepts is fine for them.

| ET | Step | Command | Expected |
|---|---|---|---|
| 10:05 | D1 plan | `drill --path profit-take --db $D/profit-take.db --step open --pick --symbol SOFI --budget 150 $R` | `picked SOFI…C…`; "PLAN (not sent)"; exit 0 |
| | **D1 open (GO)** | same `--send` | "BUY_TO_OPEN 1x … FILLED/SUBMITTED"; `CHECK ok: the entry filled …`; exit 0 |
| | **D8 (read only)** | `drill --path time-stop --step open --contract <D1's OCC> $R` (no `--db`, no `--send`) | `REFUSED: the venue holds 1 of <OCC> but this drill journal explains 0 (foreign-quantity check…)`; exit 2 |
| | **D1 tick (GO)** | `drill --path profit-take --db $D/profit-take.db --step tick --send $R` | `profit_taken=1`; a sell order; `CHECK ok` ×2–3; exit 0 |
| | D1 observe | `drill --path profit-take --db $D/profit-take.db --step observe $R` | verdict **MATCH** (venue 0 = journal 0); sell order `filled` |
| 10:35 | **D2 open, tick (GO)**, observe | `--path time-stop --db $D/time-stop.db`, `--pick --symbol SOFI --budget 150`; then `--step tick --send`; then `--step observe` | `time_stopped=1`; `exit_reason time_stop_*`; MATCH |
| 11:05 | **D3 open (GO)** | `--path unsellable --db $D/unsellable.db --step open --pick --symbol SOFI --budget 150 --send $R` | open |
| | **D3 tick 1 (GO)** | `… --step tick --send $R` | `orphaned=1`; `CHECK ok: the row stays OPEN …`; `nothing was sent`; exit 0 |
| | D3 observe | `… --step observe $R` | MATCH: venue 1 = journal 1 |
| 11:35 | **D3 tick 2 (GO)**, observe | `… --step tick --send $R`; `… --step observe $R` | "runs at the real min_close_bid 0.05"; sold; MATCH 0 = 0 |
| 13:05 | D9 chain read (read only) | the QQQ snippet in §3.6 | the leg pair and the natural debit and credit |
| | D9 plan | `smoke --endpoint paper --contract <L> --limit <debit> --vertical-short <S> --sell-limit <credit> --budget 150` | "endpoint=paper dry_run=True"; "DRY_RUN (not sent): open_vertical …"; exit 0 |
| | **D9 (GO)** | same `--send` | see §3.6 |
| 14:05 | **D4 open (GO)** | `drill --path pre-market --db $D/pre-market.db --step open --pick --symbol RIVN --budget 150 --max-dte 4 --send $R` | open (expiry ≤ 12-18) |
| | **D5 open (GO)**, **tick (GO)** | `drill --path resting-close --db $D/resting.db --step open --pick --symbol MARA --budget 150 --max-dte 4 --send $R`; then `--step tick --send $R` | the tick's sell limit is the ask × 2; status `closing`; `CHECK ok: the close is resting` |
| 14:35 | **D6 open (GO)** | `drill --path expiry-otm --db $D/expiry-otm.db --step open --pick --symbol HOOD --budget 100 --max-dte 4 --send $R` | open (expiry 12-18) |
| | **D7 open (GO)** | `drill --path expiry-itm --db $D/expiry-itm.db --step open --pick --symbol SOFI --moneyness itm --budget 300 --max-dte 4 --send $R` | open, 5–15% ITM (expiry 12-18) |
| 15:05 | D4–D7 observe | `--step observe` for each DB | D4 / D6 / D7: MATCH 1 = 1. D5: venue 1, journal `closing` (in flight) |
| by 15:30 | stop | — | nothing more until tomorrow |

### 3.4 S2: **Tue 12-15**. S3, **Wed 12-16**, as needed: any S1/S2 step that slipped, a path retried on a new contract, and D6/D7 ticks.
| ET | Step | Command | Expected |
|---|---|---|---|
| 08:45–08:55 (market closed; DEV L2's first tick is 09:00) | **D4 closed tick (GO)** | `drill --path pre-market --db $D/pre-market.db --step tick --send $R` | `CONFIRMED closed`; monitor_mode (True, True); `deferred=1`; row open; nothing sent; exit 0 |
| 09:35 | preflight (§3.2) | | |
| 09:40 | **D4 open tick (GO)**, observe | `… --step tick --send $R`; `… --step observe $R` | sold; `exit_reason time_stop_*`; MATCH |
| 09:45 | D5 observe | `drill --path resting-close --db $D/resting.db --step observe $R` | the close order is `expired`; the verdict notes "the next open-market tick reconciles it" |
| | **D5 tick (GO)**, observe | `… --step tick --send $R`; `… --step observe $R` | reconcile → reopen → re-sell at the bid (a new `-a1` close id); MATCH 0 = 0 |
| 10:05 | **D6 and D7 tick (GO)**, observe | `--step tick --send` and `--step observe` on both expiry DBs | held (status `open`), nothing sent; MATCH 1 = 1 |

### 3.5 Expiry: **Fri 12-18** → Tue 12-22. Section 5 explains why.
| When (ET) | D6 and D7 | Expected / record |
|---|---|---|
| Fri 10:05 | **tick (GO)** + observe, both DBs | The first tick on expiry day books `expiry` at intrinsic. The verdict is "MISMATCH: venue 1 vs journal 0 (the journal booked the expiry …)". That is #444's shape and is expected. |
| Fri 15:20 | observe | D7: still held? (Alpaca evaluates from 15:30.) Record the underlying vs the strike. |
| Fri 16:10, 18:30 | observe | When the contract disappears (D6), and when it becomes shares (D7: "the venue holds +100 shares vs the baseline …"). |
| Sat 12-19 10:00 | observe | Paper NTAs (non-trade activities, such as the expiry and exercise events) land "only the next day"; record the position API's view. |
| Mon 12-21 09:20 | observe | The settled state before the open. |
| Mon 12-21 09:40 | **flatten D7's shares by hand (GO)** | In the Alpaca **paper** dashboard: sell exactly the share delta the drill reported (expected 100 SOFI, a market or marketable limit order). Never sell more than the delta. |
| Mon 12-21 10:05, Tue 12-22 10:05 | observe | D7's shares are back to the baseline; D6 and D7 both MATCH 0 = 0. |

Do **not** run `--step flatten` on D6 or D7 before Fri 16:00. It would sell the contract and defeat the observation.
`flatten` exists for an in-DB close that left a contract at the venue. After settlement there is nothing to flatten.

### 3.6 D9: the #463 vertical (S1, Mon 12-14, 13:05)
1. **Chain read (read only)** to choose the legs: a QQQ call debit vertical expiring **after** S1, 6–14 DTE. Both
   legs bid ≥ 0.05, each leg's spread ≤ 10% of its mid, natural debit (long ask − short bid) ≤ 1.50.
   ```bash
   dox -c '
   from config_loader import load_config, require_alpaca_credentials as rc
   from data.alpaca_client import AlpacaClient, alpaca_timeout
   from convexity_data import AlpacaChainProvider
   from feeds import to_equity_feed, to_option_feed
   c=load_config(); k=rc(c); df=c["data_feed"]
   p=AlpacaChainProvider(AlpacaClient(*k, paper=True, timeout=alpaca_timeout(c)),
       equity_feed=to_equity_feed(df["equity_bars"]), option_feed=to_option_feed(df["option_gate"]))
   s=p.underlying_price("QQQ"); print("QQQ", s)
   for x in sorted(p.chain("QQQ"), key=lambda x:(x.expiry, x.strike)):
       if str(x.kind) in ("C","call","CALL") and 0 <= (x.strike-s)/s <= 0.05 and 6 <= (x.expiry-__import__("datetime").date.today()).days <= 14:
           print(x.symbol, x.expiry, x.strike, x.bid, x.ask)'
   ```
2. Set `--limit` = the natural debit (long ask − short bid, marketable) and `--sell-limit` = the natural credit (long
   bid − short ask, at least 0.01). A credit set above the natural price may rest, and the smoke then cancels it after
   90 s and says "CLOSE BOTH LEGS MANUALLY".
3. Plan, then **`--send` (GO)** (§3.3).
4. **Expected:**
   - `OPEN_VERTICAL: alpaca paper SUBMITTED open_vertical 1x +L/-S LIMIT x.xx (resting)`, then
     `OPEN_VERTICAL FILLED — venue filled_avg_price as reported: '<raw>' (record its SIGN)`.
   - The same two lines for `CLOSE_VERTICAL`.
   - `VERTICAL ROUND-TRIP COMPLETE`, exit 0.
5. **Record:** whether the mleg order was accepted (or the refusal text: that answers the paper approval level), the
   two raw `filled_avg_price` values and their signs, and the time to fill.
6. **UNVERIFIED:** if the venue answers the submit already filled, `submit_spread` returns `abs()` and the "as
   reported" line never prints. Then read the raw sign from the Alpaca paper dashboard's order detail, or from
   D10's nested read of the smoke's order (`do-smokevopen-<L>-<date>`).
7. If the venue refuses mleg (exit 3, nothing open), record the body and stop D9. #463's enabling edit then waits on
   the approval level.

### 3.7 D10 (#557): after the probe script is built and merged (§4)
S2 (Tue 12-15) or any later ordinary session, once the probe's PR is merged; about 20 minutes, 10:05–10:25 ET.
```bash
dox scripts/probe_venue_behaviours.py --contract <IWM OCC, bid ≥ 0.20> $R                  # step A (read only) + the plan
dox scripts/probe_venue_behaviours.py --contract <IWM OCC> --vertical-long <L> --vertical-short <S> $R --send   # (GO)
```

---

## 4. #557's three venue behaviours: can the existing scripts observe them?

| Behaviour (PR #557) | Existing scripts | Why not enough |
|---|---|---|
| 1. A duplicate `client_order_id` is refused with a 4xx whose JSON `message` is exactly "client_order_id must be unique" | **Only indirectly.** A same-day re-run of the smoke on the same contract would send a duplicate, and the `Fill` note would carry `str(APIError)`. | It sends a **marketable** duplicate (a second real fill if the venue did not enforce uniqueness). The adopted path hides the status code. It produces the misleading record in §2.4. Not recommended. |
| 2. `GET /v2/orders:by_client_order_id` answers 404 for an id it does not hold | **No.** The drill and the smoke call `order_status` only on ids they placed. A 404 there collapses to `{"state": "not_found"}`. | The status code and the body are never shown. |
| 3. `legs` is null on a by-client-id read, and present (with symbol and side) on `get_order_by_id(nested=True)` | **No.** The smoke reads `state` and `filled_avg_price` only. | Legs are never read. |

### Follow-up script to build: `scripts/probe_venue_behaviours.py` (#557), described here, not built
A read-mostly probe whose orders cannot fill: every order is a **non-marketable $0.01 limit** on contracts whose bid
is ≥ 0.20. Expected premium at risk is **$0**; the worst case is $1 per order if one somehow fills at 0.01.

**Guards** (reuse the drill's functions, no copies):
- `live_env_refusal`, `config_refusal`, `endpoint_refusal` (paper URL), KILL, and `out_refusal`.
- `--send` and `--out` are required for any order.
- Refuse any underlying in `config.json` `universe`, `themes.json` or `universe_register.json`, and any root that
  `shared_account_reject` rejects (reserved or restricted).
- Before any order, `broker.venue_quantity` of each contract must be 0, or refuse.
- All ids are `do-probe-…`. The account is never listed.

**Step A: read only, runs without `--send`.**
1. Call `trading.get_order_by_client_id("do-probe-absent-" + uuid4().hex)`.
2. Record the exception type, `status_code`, the raw body `str(e)`, and the parsed `e.message`.
3. Record `broker._not_found(e)` and `broker.order_status(<that id>)`.
4. Expected: `APIError`, 404, then `{"state": "not_found", …}`. **Behaviour 2.**

**Step B: one single-leg order, with `--send`.**
1. Submit BUY 1 `--contract` LIMIT 0.01 DAY under id `C1 = do-probe-dup-<contract>-<ET date>-<6 hex>`, through the
   raw `TradingClient` with the same `LimitOrderRequest` shape as `submit_paper`.
2. Read it back by `C1`. Record the status string and the latency from the POST's return to the first successful
   by-id read (a proxy for **behaviour 4**).
3. While it rests, send the **identical** request again through the raw client. Record:
   - the exception type, `status_code` (**UNVERIFIED** whether it is 422, as the team brief says, or another 4xx),
     the raw body and the parsed `e.message`;
   - `broker._duplicate_client_order_id(e)` and `broker._definite_refusal(e)`.

   Expected: a 4xx, `message` = "client_order_id must be unique", detection True. **Behaviour 1.**
4. Send the duplicate a third time through **`AlpacaPaperBroker.submit_paper`**, to record the repo's own
   conclusion. Expected: a `pending` Fill that adopts `C1`'s venue id (`found_order_id`), and no new order.
5. Cancel `C1` by venue id. Poll `order_status` until terminal and record every status string seen (**behaviour 5**,
   against `_LIVE` / `_ENDED`).
6. Send the same id once more after the cancel. Record whether uniqueness holds for an ended order, which is the
   premise of #557's fix B.
7. **If any duplicate is ACCEPTED:** cancel it at once, record `COID NOT UNIQUE: #557's assumption fails`, and exit 3.

**Step C: one multi-leg order, with `--send`, only with `--vertical-long/--vertical-short`.**
1. Submit an mleg BUY vertical (BUY_TO_OPEN long, SELL_TO_OPEN short) LIMIT 0.01 DAY under id `C2`.
2. Read `get_order_by_client_id(C2)` and record `legs` (expected null).
3. Read `get_order_by_id(id, GetOrderByIdRequest(nested=True))` and record each leg's `symbol`, `side`,
   `position_intent`, `ratio_qty` and `status` (expected two legs, matching).
4. Record `broker._mismatch(o, expect=…, qty=1, mleg=True)` (expected None). **Behaviour 3.**
5. Cancel and poll to terminal, then do the nested read once more.
6. Optionally `--read-coid do-smokevopen-<L>-<date>`: a read-only nested read of D9's filled vertical, which records
   its raw `filled_avg_price` sign.
7. An mleg refusal is recorded verbatim. It also answers the paper approval level for #463.

**Postconditions:**
- Every probe order is terminal (re-read by id), and `venue_quantity` of each contract is 0.
- Otherwise, exit 3 with `CANCEL BY HAND IN THE PAPER DASHBOARD: <ids>`.

**Output:** one markdown block per step on `--out` with ET and UTC times, each raw response, and per behaviour
`CONFIRMED` or `DIFFERS: <what>` against PR #557's text.

**Tests (offline, fake `TradingClient`):**
- No `--send` means no submit.
- A universe, reserved or restricted name is refused.
- A non-zero venue quantity is refused.
- A duplicate that is accepted is cancelled and exits 3.
- An mleg refusal is recorded and exits non-zero with nothing open.
- Cancel failure prints the by-hand list.
- Step A's 404 is classified.

**Scope:** about 250 lines plus tests, one PR (`lane:protocol` record + script). It sends only the orders above.

---

## 5. Expiry: does any drill have to hold to expiry? Yes, D6 and D7.
#444's research (2026-11-20) answered from Alpaca's documentation:
- An ITM long auto-exercises at ≥ $0.01 ITM by 18:00 ET, or is liquidated from 15:30 ET if buying power is short.
- An OTM long expires (`OPEXP`).
- On paper, the events are visible "only the next day".

Its follow-up 3 asks to **observe this first hand**, and the T4 §3 "Exits" row needs expiry closed by the system with
venue = journal afterwards. **Only holding a contract through expiry observes either.**

**The plan for it:**
- **Smallest:** 1 contract each, OTM (D6) and ITM (D7).
- **Cheapest:** 4-DTE contracts (opened Mon for Fri), so there is little time value. D6 ≤ $100 (a far-OTM call is cheap). D7 ≤ $300: an
  ITM call costs about its intrinsic, and the drill's band is 5–15% ITM.
- **A Friday:** Fri 2026-12-18, a full session (the operator's date). It is also the monthly expiry and the §10.12
  look day; that is harmless, since the drill writes nothing DEV's look reads (§2.5). Avoid for any repeat:
  - Thu 12-24: an early close (13:00) and the weekly expiry before Christmas;
  - every week after it, for holidays.
- **Fallback:** if D7's contract finishes out of the money on 12-18 (the stock fell more than 5–15% in four days),
  repeat D7 alone, on the operator's word, for the **Thu 12-31** expiry. Fri 1-1 is a holiday, and 12-31 is a full
  session per `nyse_calendar.py`. Open it Mon 12-28 with `--max-dte 4`, the same commands and a fresh
  `$D/expiry-itm-2.db`. Or skip it: D6 alone still covers the expiry mechanics; only the exercise observation is lost.
- **Exercise risk:** D7 should leave **+100 SOFI shares** on the paper account over the weekend of 12-19/20.
  **UNVERIFIED** price: about 100 × spot, which is notional stock exposure on paper, not premium. DEV never reads SOFI
  shares (§2.2). The operator flattens them on Mon 12-21 by hand (§3.5).
- **Still not answered by this drill:** the do-not-exercise cutoff; liquidation for lack of buying power (paper
  equity $98.8k will exercise); a spread at expiry.

---

## 6. Session schedule, abort criteria, cleanup

### 6.1 Schedule (ET)
| Session | Date (target) | Window | Length | Drills |
|---|---|---|---|---|
| S1 | **Mon 12-14** | 09:35–15:30 | about 2.5 h of commands in gaps | preflight; D1, D8, D2, D3; D9; open D4, D5, D6, D7 |
| S2 | **Tue 12-15** | 08:45–08:55, then 09:35–10:30 | about 45 min | D4 closed and open ticks; D5 reconcile and re-sell; D6/D7 ticks; D10 if the probe is merged |
| S3 | **Wed 12-16** (as needed) | 09:35–15:30 | up to 1 h | anything that slipped from S1/S2; D6/D7 tick + observe; D10 if merged by then |
| — | Thu 12-17 10:05 | | 5 min | D6/D7 tick + observe (optional; held, nothing sent) |
| S4 | **Fri 12-18** (expiry) | 10:05; 15:20; 16:10; 18:30 | about 30 min in total | D6/D7: the expiry tick and observes |
| S4b | Sat 12-19 10:00 | | 5 min | D6/D7 observe (read only; no go needed) |
| S5 | **Mon 12-21** | 09:20–10:15 | about 30 min | D6/D7 observe; flatten D7's shares by hand |
| S6 | Tue 12-22 | 10:05 | 10 min | the final observe; D10 here at the latest, if merged |

If S1 slips, Wed 12-16 can serve as S1 with the same 12-18 expiry (2 DTE), and S2's steps then run Thu 12-17. Past
Wed 12-16 the week is lost: do not start on or after Mon 12-21 (holiday weeks; see §5's fallback).

### 6.2 Abort criteria
For a drill problem, abort means **stop issuing drill commands**. Do **not** `touch KILL` for a drill problem: it
would also halt DEV.

**Stop the current drill and observe it; the others may continue:**
- An unexpected `REFUSED` (exit 2). D8's refusal is the expected one.
- Exit 3 (a `CHECK FAIL`) or exit 130 on any `--send` step.
- An open that stays `pending` past its 90 s poll. Re-run `--step open` once to reconcile. Never re-send it on a fresh
  DB (§2.4).
- The smoke prints "ROUND-TRIP INCOMPLETE: … CLOSE MANUALLY" (exit 4). Close by hand in the paper dashboard, then
  stop D9.

**Stop all drills for the session:**
- Any DEV page during the session that names a drill contract, a drill underlying, `ORDER OUTCOME UNKNOWN`,
  `veto-foreign-quantity` or a `venue_check` mismatch. §2.2's analysis would then be wrong.
- Any Alpaca 429 or rate-limit line in DEV's journald or the drill output.
- A drill `MISMATCH` that its own note does not explain. The explained ones: entry pending; the journal booked the
  expiry; a close the next tick reconciles; D7's share delta.
- A venue quantity above 1 on any drill contract.
- An ITM exercise that leaves anything but +100 shares of the drill underlying.
- The preflight's DEV venue check not at `mismatch=0 unknown=0`.
- The operator's word.

### 6.3 Cleanup and flatten (end of S4/S5)
1. `--step observe` on every DB: each shows venue 0 = journal 0, and every recorded order is terminal (`filled`,
   `canceled` or `expired`).
2. If anything is still live, cancel it by hand in the Alpaca **paper** dashboard. Only ids starting `do-drill-`,
   `do-smoke` or `do-probe-`; never any other `do-` order (DEV's own).
3. D7's shares back to the baseline (§3.5). Check that no other drill underlying holds shares: `observe` prints each
   one against its baseline.
4. `shred -u $D/paper.env`. Keep `$D/*.db`, `$D/record.md` and `$D/smoke463.log` until the records below merge, then
   archive the directory (not in the repo).
5. Records (a draft PR, `lane:protocol`):
   - `records/2026-12-1x_exit_fire_drill.md` (#466: D1–D8, the venue view beside the journal's, every mismatch filed
     against #444 / #449 / #451 or as a new issue);
   - `records/2026-12-14_vertical_roundtrip_paper.md` (#463 step 3);
   - `records/2026-12-1x_venue_behaviours_557.md` (D10).
   - Then update the T4 checklist §3 rows (Exits; Foreign quantity, partial; Options approval level, paper only).

---

## 7. Paper premium at risk
| Drill | `--budget` (hard cap, the buy limit × 100) | Held | Expected loss |
|---|---|---|---|
| D1 profit-take | $150 | minutes | the bid/ask spread |
| D2 time-stop | $150 | minutes | the spread |
| D3 unsellable | $150 | about 1 h | the spread |
| D4 pre-market | $150 | overnight | the spread + one day of theta |
| D5 resting close | $150 | overnight | the spread + one day of theta |
| D6 expiry OTM | $100 | to expiry | up to $100 (expected to expire worthless) |
| D7 expiry ITM | $300 | to expiry | the time value paid (≈ a few $); intrinsic becomes shares |
| D9 vertical | $150 (the net debit) | minutes | the two legs' spreads |
| D10 probe | ≈ $0 | minutes | $0 expected; ≤ $1 per order if one fills at 0.01 (≤ $4) |
| (D7 fallback, Thu 12-31) | $300 | to expiry | as D7 |

- **Total premium ever placed: ≤ $1,304** (≤ $1,604 with the D7 fallback).
- **Peak at once: ≤ $850.** That is D4 + D5 + D6 + D7 + D9 on S1's afternoon if D9 overlaps; ≤ $700 without D9.
  The morning paths run one at a time (≤ $150).
- Against $98,783 paper equity and the frame's $10,000 book, that is 1.3% of paper equity in total, and nothing
  counts against the real book: the drill is outside the frame and outside the journal.
- **Separate from premium:** D7's exercised shares, about 100 × the SOFI spot (**UNVERIFIED**), are notional stock on
  paper from Fri 12-18 18:00 to Mon 12-21 09:40.

---

## 8. Open items and decisions for the operator
1. **The go, per session** (S1–S4, and D10 once built). Each `--send` row above is one GO line.
2. **Build the probe** (§4) as a follow-up PR? Recommended: it is the only way to verify #557's behaviours 1–3, and
   its orders cannot fill.
3. **A spread held to expiry** (#444 "still unclear"): not in this plan. If wanted before T4 it needs a decision (a
   small `--hold` mode on the smoke, or a manual paper order). Recommendation: decide after D9 shows whether the
   paper account accepts mleg orders at all.
4. **UNVERIFIED in this plan:**
   - DEV `.env` key names (the scrubbed env is used regardless);
   - December 2026 chains and prices for SOFI/RIVN/MARA/HOOD/QQQ/IWM;
   - the paper account's mleg approval;
   - the duplicate refusal's exact status code;
   - whether a paper mleg submit can answer already filled (the sign then is not printed);
   - the paper exercise and position-API timing (that is what D7 records).
