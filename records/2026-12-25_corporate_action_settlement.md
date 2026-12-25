# 2026-12-25 — Positions on names delisted through an acquisition settle at the deal consideration (#586)

**Status: DRAFT until its PR merges. Nothing below is in force before the merge. It lands at the Mon 2027-01-04 boundary
(deployed on the 2027-01-02/03 weekend with #576 and #584); merge is the switch, and nothing in the code is
date-gated.** Governing texts: PREREG_FIXED_BASKET_NULL (conformance note 2026-12-25), PREREG_THEMATIC_CONVEXITY §6a
(dated note 2026-12-25, the shadow book), PREREG_REAL_MONEY_BROKER (§3c note 2026-12-25, the real book).

## Decision provenance

**Operator word, 2026-12-25 ("Sure", to the recommendation put to them; recorded on #586 the same day):** settlement
option A. A position on a name delisted through an acquisition is settled on the delisting date at its intrinsic value
against the deal's consideration: the cash price for an all-cash deal, and for mixed consideration (IRDM: $27.00 cash +
0.4000 RKLB per share) the cash plus the acquirer's stock valued at its close on the delisting date. Two safeguards
go with it: these closes carry their own exit reason so every read can show results with and without them, and the
same rule applies to the real book for any future case. The visibility part (a WARNING and a count for any open
position unmarked for several trading days) goes in the same change.

**Not taken:** option B (void the row, as the one `voided` 3B row) and option C (leave it open to its own expiry, then
resolve at intrinsic against the last traded or deal price).

**Known approximation (the operator's, stated here as asked):** a mixed-consideration option really keeps trading as an
adjusted contract (deliverable 100 × ($27.00 + 0.4000 RKLB)) until its expiry. Settling it on the delisting date at
intrinsic ignores the time value left in it. For the live IRDM rows the adjusted deliverable is worth about $49.70 a
share against strikes of 55 and 75 with about a month to run, so that time value is small; it would not be for a
long-dated near-the-money option.

## The rule

| Item | Rule |
|---|---|
| Which positions | An OPEN row, in any book, on a symbol with an entry in the corporate-action register, once the entry's delisting date's session close has passed, whose expiry is not before the delisting date (an earlier expiry stays with the expiry path), and which was opened at or before that close (a row opened after it, or with an unreadable `opened_at`, never settles: it stays open, WARNING, UNSETTLED). |
| Consideration per share | `cash_per_share` + `acquirer_shares_per_share` × the acquirer's daily close dated the delisting date (ET), from the existing bars adapter (`AlpacaClient.get_stock_bars`, requested with `end` = that date's close, on the configured `equity_bars` feed, **unadjusted** (`Adjustment.RAW`): the close that printed that day, never one restated later for a split or dividend). All-cash: the cash; no price read. |
| Value per share | Call `max(0, consideration − strike)`; put `max(0, strike − consideration)`; debit vertical: long leg minus short leg, floored at 0 (it cannot exceed the width). A row with only one of the two short-leg fields is never valued as a naked long: it stays open (UNSETTLED). |
| P&L and multiple | As every other close: `realized_pnl = (value × 100 − entry premium per contract) × contracts`; `realized_multiple = value × 100 × contracts ÷ total premium`. |
| Dates on the row | `closed_at` = the delisting date's session close (16:00 ET, or the early close). `marked_at` = the booking time. A row with `marked_at` later than `closed_at` is a late booking of a past event. The run note says so too. What identifies these rows is the exit reason, not `marked_at`. |
| Exit reason | `corporate_action_settlement` (the snake_case form of the other exit reasons: `expiry`, `profit_take_10x`, `time_stop_21dte`). |
| When it books | Every monitor pass (L1 and each L2 tick), in every mode, open or closed market: it is a settlement, not a sale, like expiry. |
| What it never does | Book a partial value or guess one; write a mark-history row (`position_marks`; a settlement is not a mark); feed a gate, a size or a cap. |

**Fail-closed per position.** No register entry → the row stays open (and the visibility WARNING below names it). The
delisting date's close not reached yet → nothing (a future-dated entry settles nothing). The acquirer's close cannot be
read (no bar dated that day, a read error, a non-positive or non-finite price, no bars reader) → the row stays open,
logged at WARNING, counted `corporate_action_unsettled`, and noted on the run as `UNSETTLED`; it is retried next
cycle, also past the row's own expiry (the expiry path never takes a row whose settlement is due).

**An unreadable register** (absent, unparseable, or any entry failing validation at load: an unknown key, a
non-finite, boolean, string or negative amount, a deal that pays nothing, a ratio without an acquirer or the reverse,
the acquirer being the symbol itself, a delisting date that is not an NYSE session or lies outside the calendar's
covered years (2026–2027; outside them only the weekend rule applies, so a 2028 holiday would pass), a duplicate
symbol) → nothing
settles that cycle, AND the null passes hold every expiry close that cycle: their rows stay open, with one WARNING per
pass naming the load error (at WARNING once per ET day, then INFO; the run note and the count every cycle) and a
`corporate_action: register UNREADABLE (...); null expiries held <ET date>` run note. So a register that FAILS TO LOAD
can never turn a settlement into an `expiry`. That guarantee is about load failures only: an entry that loads but is
wrong is not caught. A delisting date typed too late (2027-12-17 for 2026-12-17, say) is a valid session, so the
row is not due until then and its own expiry (2027-01-15) closes it as `expiry` first; the operator's review of the
dated register PR is the control there. The real book's expiry is exactly as on main under an unreadable register (it
flags nothing, since the register reads as empty).

**Held expiries, once the register is readable again,** go through the normal expiry path at the next pass: they book
as `expiry` with `closed_at` = the release time (that pass), valued at intrinsic against the underlying's latest
close at that time, not the expiry date's. A long outage therefore moves those rows' dates and values; the
`register UNREADABLE` run notes date the outage.

**A row opened after the delisting close** (or with an unreadable `opened_at`) is never settled, never marked (its
contract no longer quotes) and never expires (the settlement check comes before expiry and keeps it open): it stays
open, counted `corporate_action_unsettled` and noted on the run every cycle, with its WARNING once per ET day, until
it is resolved by hand. A real row in that state is flagged and paged like any other real row on a register name.

**Idempotent, also under overlapping runs.** The booking UPDATE is guarded by `status = 'open'`, so a re-run never
double-books and a closed or `voided` row is never touched. A pass holding a snapshot taken before another run settled
the row finds the UPDATE touches nothing (`gone`) and moves on: it never falls through to expiry, a time-stop or a
mark, whose writes are not guarded that way.

## The register: data, not inference

`corporate_actions.json` (repo root, beside `restricted.json`) holds one entry per acquired name: symbol, delisting
date, cash per share, acquirer and its shares per share, the source filings, the record and the date entered. It is
edited only by a dated, operator-reviewed PR. Nothing writes it at runtime; nothing scrapes a filing or asks an LLM.

The listing guard (#458) only signals that an entry may be needed: a HELD name (real or null book) that the VENUE
reports inactive or not tradable, with no entry, is a WARNING at the L1 and is named on the run note as
`register_needed=`; the WARNING asks the operator to check whether an acquisition delisted it. A Form 25 / 15 alone
does not count: HL and MRK are held in the null books with a 25-NSE on file (a preferred series, a matured note) and
still trade, so a delisting-class hit would ask for an entry every night for a name that has no deal. A pending deal
alone does not count either, and nothing is asked while the register cannot be read. Checked read-only on the live
journal: the 2026-12-22, 12-23 and 12-24 L1 guard lines carry `venue:status=inactive tradable=False` for both ATKR and
IRDM, so the true case still fires (both now have entries, so nothing is asked). The venue hit can lag the Form 25 by
a session: IRDM's 25-NSE is dated 12-17, its first venue-inactive guard hit 12-18. Until it appears nothing is
asked; the stale-mark WARNING (any row unmarked for 3 trading days) is the backstop for a name whose venue status
never flips. The null-book hits now go on the run
note too (before, only universe, sentinel and real-book names did), so the stale-mark WARNING below can quote the
reason.

**Entries at this record's date:**

| Symbol | Delisting date | Consideration | Source | Status |
|---|---|---|---|---|
| IRDM | 2026-12-17 | $27.00 cash + 0.4000 RKLB | 8-K 0000950103-26-019386 (Item 2.01, merger completed); Form 25-NSE 0001354457-26-001208 (Nasdaq, common stock); `records/2026-12-19_irdm_removal.md`, checked against EDGAR 2026-12-19 | **entered** |
| ATKR | 2026-10-19 | **$95.00 cash** (all cash; buyer Prysmian S.p.A.) | 8-K 0001666138-26-000041 (Item 2.01: each share "was converted into the right to receive $95.00 in cash, without interest"; "On October 19, 2026 (the "Closing Date")"; Item 3.01: the NYSE asked to "halt trading of the Company Stock on the NYSE prior to the opening of trading on the Closing Date" and to file a Form 25); Form 25-NSE 0000876661-26-000843 (2026-10-19). **Verified from the 8-K via the session's fetch agent on 2026-12-25** (HTTP 200, read in full; the accession is derived from the document's EDGAR path, it is not printed on the page; the page gives no Form 25 filing or effective date). The build's own read through the EDGAR adapter was refused (403: SEC requires a contact User-Agent) | **entered** |

**How the delisting (settlement) date is defined: the merger's closing date as stated in the completion 8-K.** When
the exchange halts the stock before the open on that date, as for both entries, the closing date is the day the old
security stops trading and the holders' right to the consideration starts; it is the settlement date even though no
session traded the stock that day. IRDM: the 8-K was filed at 09:17 ET on 2026-12-17, the 25-NSE at 09:24 ET, and the
bars cache holds no IRDM bar after 12-16. ATKR: halted before the 10-19 open; its last bar is 94.96 on 10-16 (Fri).
ATKR's $95.00 is quoted in no other record in this repo; the last bar (94.96, a deal spread of 4 cents) agrees with it.

**An oddity, stated: the null books marked ATKR at 2026-10-19 14:00 UTC (10:00 ET), after the halt.** The marks on
shadow #18 and 3A #47 / 3B #17 are 0.015 per share, stamped 14:00:02 and 14:00:30 UTC by L2 run #1718. The mark pass
prices the option contract from the option quote provider, not from the stock, so a halt of the underlying does not
by itself stop it: at the 10:00 ET tick the provider still returned a quote for ATKR270115C00100000, and the mark
(a mid, bounded per #533) was 0.015. Journald for that day shows the next tick lose exactly those rows: `Shadow(null)
monitor: marked=42` at 14:00 UTC → `marked=41` at 14:30 UTC, and `No-gate(3A) monitor: marked=82` → `marked=80`
(the 3A pass marks 3A and 3B), and the rows have been unmarked since. The bid and ask behind the 0.015 are not on
record: the log lines carry counts only, and per-mark history (`position_marks`, #594) did not exist in October. A
quote on a contract whose underlying was halted before the open was never a tradable price; under this rule the rows settle at 0 regardless.

## The real book: flagged and paged, never booked by the journal

The same rule covers the real book, conservatively: the journal must never claim a close the venue has not made. A real
position on a register name past its delisting date is left OPEN, is not marked and not exited (after a real
delisting its old contract symbol no longer trades; but an entry whose date is typed too early for a name that still
trades also turns that position's marks and exits off, with a daily page, until the entry is corrected; the control
is the operator's review of the dated register PR), is counted on a `Monitor: corporate_action_flagged=N` WARNING line, logged per row and paged once per ET
day ("CORPORATE ACTION ON A REAL POSITION (NOT BOOKED)"). The operator books it by hand once the venue shows it.

**Said plainly: the system never books a flagged real position.** Until the operator books it by hand, it keeps its
slot (the open count), its cluster budget, and its last mark inside the drawdown figure (unmarked: at cost), and this
holds past its own expiry too: the flag comes before the expiry step, so the monitor never books `expiry` on it. That
differs from main, which would book `expiry` at intrinsic on the expiry date. The page repeats once per ET day for as
long as it stays open. Automatic booking: #596.

**Booking it automatically is deferred (#596).** The rule the operator asked for (book only when
the venue shows the position gone or cash-settled) cannot be read safely from the one per-contract read we have
(`broker.venue_quantity`, §3a.3). After a mixed deal OCC adjusts the contract and it trades under a new root (IRDM1,
say): a read of the original symbol would then read 0 (no such position) while the adjusted contract is still held. A 0 is therefore not
proof of settlement, and booking on it would be exactly the false close the rule forbids. It needs the adjusted root
in the register and a read of it. No real position is on a delisted name today.

## Visibility: stale marks (not record-segmenting)

Every cycle, after the mark passes: any open row in any book (real, shadow, 3A, 3B) whose last mark (else its open) is
**3 or more NYSE trading days** old is a WARNING naming the row, the listing guard's latest reason for its symbol and
its register status; the cycle logs `Stale marks: n=… (real=… shadow=… 3A=… 3B=…)` (INFO at zero) and, when any is
stale, appends a `stale_marks:` run note. The nightly grade reports these notes as findings.

**Why 3:** the L2 marks every 30 minutes through each session, so one session with no mark is already unusual, but a
one-day feed lapse should not flood the record. Three sessions is the threshold the issue's own check used. Counting
NYSE trading days (`venue_check.trading_days_between` over `nyse_calendar`) means a weekend or a holiday never makes a row stale: a row last marked Wed 12-23
is 2 trading days old on Mon 12-28, not 5 calendar days. Telemetry only: it decides nothing and moves no stamp.

## Record-segmenting: yes, for the null books

The segment register's rule: a change to how the null books' positions resolve is stamped in `runs.model_mix`
`null_exits` (#477 and #537 set the precedent at boundary B). This adds a resolution rule, so the stamp moves:

`null_exits`: `closed_tick_mark_only_v1+sellable_bid_pt_v1` → **`closed_tick_mark_only_v1+sellable_bid_pt_v1+corporate_action_settlement_v1`**

stamped on council L1 runs, first carried by the Mon 2027-01-04 L1. The first booking is at the first monitor pass
after the deploy, the Mon 01-04 09:00 ET L2 tick, which is before the first stamped L1. What identifies a
corporate-action close is its exit reason (`corporate_action_settlement`), not its `marked_at` or its `closed_at`
(which predates the stamp by design). The real-book flag and the stale-mark WARNING are not
record-segmenting: the first books nothing, the second is telemetry. `frame_version` and `data_feed` do not move.

## What changes retroactively when the rows book (a late booking of a past event)

- **The rows:** they close with `closed_at` = the delisting date's close (ATKR: 2026-10-19 20:00 UTC; IRDM: 2026-12-17
  21:00 UTC), so any read by `closed_at` sees them as resolved then, before the 12-28 batch. Their `marked_at` shows
  the booking (01-04).
- **Stamps:** none change on past runs. The `null_exits` value moves forward from the 01-04 L1 only.
- **Kill rule (§6):** nothing. The drawdown and dry legs and payoff P1 read the real book only, and the real book books
  no corporate action here.
- **Resolved counts:** each null book gains two resolved rows (one ATKR, one IRDM), all at 0×: shadow +2 (#18, #26),
  3A +2 (#47, #56), 3B +2 (#17, #27). On today's live DB no null row has resolved yet, so these would be the first.
- **Counting toward the stand-down rule: decided by the operator, 2026-12-25** ("Yes" to the question put to them;
  recorded on #586, its last comment that day). Corporate-action settlements **count as resolved positions** wherever
  the 2026-12-22 stand-down rule (Decision 4) reads the comparison books: the "shadow ≥ 30 resolved" count and the
  pooled resolved multiple. Their reason: these are real outcomes of the strategy's bets. Both figures keep being
  reported (`tail_report`'s `shadow_all` and `shadow_all_excl_corporate_action`, each 3A/3B tail and its twin, and the
  with/without count + pooled query under "Verify after the deploy"). The 12-22 review counted "excluding the delisted
  names"; with these two rows the shadow book reads 33 resolved after the 02-26 batch, not 31, and the ≥ 30 crossing
  date (02-26) is unchanged. The dated note under the 12-22 decisions in PREREG_THEMATIC_CONVEXITY §6 carries this.
- **T4: nothing changes, both figures reported.** The operator's word covers the stand-down rule only. What the code
  reads for T4 today (`dashboard_data.t4_scoreboard`): condition (2) shows the resolved counts of the real, shadow and
  3A books, with the counts excluding corporate-action settlements beside them when they differ; condition (4) reads
  the real book's resolved positions only. The real book books no corporate-action settlement, so its counts are
  unaffected. Whether settlements count toward any null-book leg of T4 is not decided here.
- Decision 1 (a 10× close in any book) is unaffected: these are not profit-takes and all six settle at 0×.

## Readers of `exit_reason` and of null-book outcomes, decided one by one

| Reader | Decision |
|---|---|
| `state.shadow_realized_multiples` / `fixed_basket_realized_multiples` | Include by default; new `without_corporate_action=True` drops them. |
| `shadow_book.tail_report` / `fixed_basket.tail_report` (the orchestrator's and dashboard's tails) | Add `shadow_all_excl_corporate_action` and `nogate_<book>_excl_corporate_action` beside the existing tails. |
| `dashboard_data.performance_panel` p95 CIs | Add the `*_excl_corporate_action` twins beside the `*_in_frame` ones. The web dashboard shows the with-figure only until #598 renders the twins (the data is in the API). |
| `dashboard_data.t4_scoreboard` condition 2 | Counts with them; the excluded counts shown beside when they differ. |
| `dashboard_data.null_hierarchy` | Unchanged (with them): the steps read the same per-book tails; the twins above carry "without". |
| `read_layer.haircut_multiple` (frozen read-layer pins, 2026-07-04) | Unchanged: an unknown reason takes both legs, the conservative direction the frozen pin prescribes. A settlement crosses no spread, so this understates it; on today's rows the multiple is 0 either way. Not edited (frozen). |
| `read_layer.mandate_ledger` (§4 enforcement replay) | Includes them: a matched shadow row that is `closed` with a `realized_multiple` is a resolved match, and its tuple carries the `exit_reason`, so a caller can drop them; the haircut applies as in the row above. |
| `backfill.stop_status` (the pre-stated stop rule) | Reads the shadow book's bled fraction as its comparator while fewer than 3 aged above-floor real rows exist. The two aged settled rows (#18, #26) move it from 0.6086 to 0.6105 at 2027-01-04 (computed read-only; their last marks 0.015 / 0.07 become 0). The rule is not readable yet (fewer than 8 aged backfill entries), so nothing changes in practice. |
| `paper_loop.kill_rule_status` / `state.real_book_dry_clock` (payoff P1) | Real book only: unaffected. |
| `scripts/probe_mark_peaks.py` | Unchanged: a settled row has no marks after its delisting, and its realized multiple is read as for any close. |
| Real-book readers (`venue_check`, `execution_ledger`, `monitor` reconcile, `dashboard_data` order outcomes) | Unaffected: the real book books no `corporate_action_settlement`. |
| The nightly grade prompt | Reports each `corporate_action:` note; `UNSETTLED`, `register UNREADABLE`, `stale_marks:`, `register_needed=` and a `corporate_action_flagged` real row are findings. |

## The six rows today (computed read-only from the live DB and the register; nothing booked)

RKLB's daily close dated 2026-12-17 in the live bars cache is **56.75**, so IRDM's consideration is $27.00 + 0.4000 ×
56.75 = **$49.70** a share. The live booking re-reads that close through the bars adapter at the first cycle.

| Book | Row | Contract | Strike | × | Premium | Consideration | Value/share | Multiple | Realized |
|---|---|---|---|---|---|---|---|---|---|
| shadow | #26 | IRDM270115C00075000 | C 75 | 9 | $922.50 | $49.70 | 0.00 | 0.00× | −$922.50 |
| 3A `union_nogate` | #56 | IRDM270115C00075000 | C 75 | 9 | $922.50 | $49.70 | 0.00 | 0.00× | −$922.50 |
| 3B `basket_nogate` | #27 | IRDM270115C00055000 | C 55 | 1 | $732.50 | $49.70 | 0.00 | 0.00× | −$732.50 |
| shadow | #18 | ATKR270115C00100000 | C 100 | 4 | $890.00 | $95.00 | 0.00 | 0.00× | −$890.00 |
| 3A `union_nogate` | #47 | ATKR270115C00100000 | C 100 | 4 | $890.00 | $95.00 | 0.00 | 0.00× | −$890.00 |
| 3B `basket_nogate` | #17 | ATKR270115C00100000 | C 100 | 1 | $618.50 | $95.00 | 0.00 | 0.00× | −$618.50 |

`closed_at`: IRDM 2026-12-17T21:00:00Z, ATKR 2026-10-19T20:00:00Z (16:00 EDT). All six settle at 0×; ATKR's
consideration is a fixed cash price, so no price is read for it.

## What does NOT change

Every frozen number, threshold, cap and gate; the exits' rules; `frame_version`; `data_feed`; the council, its
prompts and its slate; the universe; the shares book (its §6 terminal guard already resolves a delisted name to its
last bar). The real book's exits are unchanged except that a register name past its delisting date is flagged
instead of marked, and is then never booked by the system, also past its expiry (above).

## Verify after the deploy

```
journalctl -u dramatic-options-l2 --since "2027-01-04 08:55" -o cat | grep -E "CORPORATE ACTION|Stale marks|STALE MARK"
# expect: six CORPORATE ACTION SETTLED lines (ATKR #18/#47/#17, IRDM #26/#56/#27), then Stale marks n=0
venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("file:/home/rozavala/dramatic_options/data/dramatic_options.db?mode=ro", uri=True)
for t in ("shadow_positions", "fixed_basket_positions"):
    print(t, c.execute(f"select id, status, mark, realized_multiple, exit_reason, closed_at, marked_at from {t} "
                       "where symbol in ('IRDM','ATKR') order by id").fetchall())
# resolved n and pooled multiple per book, with and without the corporate-action settlements (both figures)
for t, f in (("shadow_positions", ""), ("fixed_basket_positions", "AND book='union_nogate'"),
             ("fixed_basket_positions", "AND book='basket_nogate'")):
    for label, extra in (("with", ""), ("without", "AND COALESCE(exit_reason,'') != 'corporate_action_settlement'")):
        print(t, f, label, c.execute(
            f"select count(*), sum(realized_multiple*total_premium)/sum(total_premium) from {t} "
            f"where status='closed' and realized_multiple is not null {f} {extra}").fetchone())
PY
```
