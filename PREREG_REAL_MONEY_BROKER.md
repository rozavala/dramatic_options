# PREREG — the real-money broker path (the last T4 build)

**Status: FROZEN 2026-07-01 (design signed off by the operator before any code).** This pins the
design so the build cannot retro-fit it (anti-HARK, the project's freeze-before-build discipline).
T4 = enabling the real-money broker path LAST, behind the triple-gate; this is that path.

## 0. The gap
The only order broker, `AlpacaPaperBroker` (`broker.py:78`), hardwires
`TradingClient(api_key, secret_key, paper=True)` (`broker.py:84`); the orchestrator constructs it
unconditionally. The submit/reconcile logic — `submit_paper`, `order_status`, `cancel_order`, the
idempotent `make_client_order_id`, the `order_status` enum-value reconcile fix (PR #44) — is solid
and paper-exercised end-to-end, but **there is no `paper=False` path**. Everything else T4 needs
already exists: the triple-gate (`config_loader.live_allowed(config, cli_live)` = `paper is False ∧
live_trading_enabled ∧ --live`), DRY_RUN gating, the kill switch, the book/cluster caps.

## 1. Structure — an explicit `AlpacaLiveBroker` over a shared base (SIGNED OFF)
Extract the submit/reconcile logic into `_AlpacaBrokerBase(paper: bool)` (own `TradingClient`,
parameterized `paper`); `AlpacaPaperBroker(paper=True)` and `AlpacaLiveBroker(paper=False)` become
thin subclasses. Rationale: the submit code is **identical** (same `LimitOrderRequest`) → share ONE
tested path; but a class named `PaperBroker` must never be able to transmit real money, so the
real-money path is a **distinct, auditable type** with its own home for the safeguard in §3. The
base preserves all existing behavior; `AlpacaPaperBroker`'s public surface is byte-unchanged.

## 2. Selection — only under the existing triple-gate (SIGNED OFF)
The orchestrator selects `AlpacaLiveBroker` **iff** `live_allowed(config, cli_live)` is True;
otherwise `AlpacaPaperBroker` (the default, unchanged). DRY_RUN is honored in BOTH — even
live-and-armed, `DRY_RUN=true` logs-and-simulates and transmits nothing. There is intentionally no
other path to a `paper=False` client. The live log line must read `[LIVE — REAL MONEY]`, distinct
from the paper `[paper]`.

## 3. Real-money safeguard — a hard per-order notional ceiling (the SOLE broker-level guard, SIGNED OFF)
`AlpacaLiveBroker` rejects **fail-closed** (`Fill(False, …)`, nothing transmitted) any order whose
premium notional (`qty × limit × 100`) exceeds a configured `safety.live_max_order_notional`
(no default → absent config fails closed to reject; the operator sets it at arm time). This bounds a
sizing/pricing bug from placing a large real order, independent of the book/cluster caps upstream.
- **On the record (offered + DESELECTED by the operator, so the decision is explicit, not an
  oversight):** per-order Pushover paging on every live submit; a first-N-orders manual arm; a
  per-cycle live-spend cap. Not built. Live orders remain **journal-logged** (the existing log +
  the run record), and the existing `notify.py` pager still covers OnFailure + the soft trips
  (kill / fail-closed council / cost cap). Any of the three can be added later without a redesign.

## 4. Order-safety parity — inherited from the base (no new risk surface)
Reconciliation (`reconcile_pending` / `_reconcile_closing`), the idempotent per-(action,contract,date)
`client_order_id`, missed-order persistence, and the `order_status` enum-value fix are all in the
shared base → the live path gets them unchanged. No paper-only safety is left behind.

## 5. Validation — mechanics + one tiny operator-authorized smoke (SIGNED OFF)
The council produces no trades (the empty book / accepted ceiling), so the live path cannot be
exercised through the normal loop. Validation is therefore:
- **Offline unit tests:** the shared base (paper path stays green); `AlpacaLiveBroker` constructs
  `paper=False`; the broker-selection wiring keys on `live_allowed`; the notional ceiling
  rejects-fail-closed at the boundary; DRY_RUN simulates in the live class too.
- **One tiny real-money smoke (OUT OF BAND, separately operator-authorized):** a single 1-contract
  far-OTM BUY_TO_OPEN under a hard `< $X` cap (the operator sets X + gives the go AT execution
  time), submitted via a small script (NOT the council), to prove endpoint → reconcile
  (`order_status`) → `SELL_TO_CLOSE` on the real account. This is the only honest end-to-end proof
  without waiting on a market include. It is a REAL order → it does not happen without the operator's
  explicit, contemporaneous authorization; it is not implied by this freeze.

## 6. Guardrails alignment
Paper-first (live only under the triple-gate; default is paper). Fail-closed (any submit error OR a
ceiling breach → `Fill(False)`; absent ceiling config → reject). DRY_RUN honored. Kill switch checked
upstream (the cycle halts before the council/entries). No "maximize leverage" path; sizing is
unchanged; the ceiling is a cap, never a target.

## 7. What this does NOT do (scope honesty)
- It does **not** unblock the empty book — the council still includes 0/16 and the gate/caps still
  admit ~nothing, so a live-armed loop would submit nothing (hence the §5 smoke). Building this makes
  the apparatus **T4-ready**; it does not graduate T4.
- It does **not** graduate T4 — conds (2)/(3)/(4) still require resolved real trades, which remain
  market-gated (the deferred strategic fork: apparatus-ready vs. yield-block diagnostic vs.
  criteria-reconsideration, IMPLEMENTATION_PLAN §T4).
- The smoke order (§5) is the ONLY real order this workstream contemplates, and it is
  operator-authorized at execution time.

## §3a Amendment (2026-10-03) — the shared live account (issue #279; contract rozavala/finance#947)

**Why.** At real money the live Alpaca account is shared with the operator's own stock (~$250k),
Finance and alpha_options. Alpaca nets positions **per OCC contract across the whole account** and
exposes **one** cash / buying-power pool. §3 called the notional ceiling "the SOLE broker-level
guard"; that stays true for *this project's own* sizing risk. These guards protect the *other*
tenants of the account, and the operator agreed to them on 2026-10-02/03 (PR #281).

**What is added (all fail-closed; all checked before the DRY_RUN branch except where noted).**
1. **Reserved option roots.** SPY, XSP, SPX and SPXW are reserved for alpha_options (operator decision
   2026-09-30). They are rejected on **both** sides: a buy would net into alpha_options' legs, and a
   sell could close one. The list is hard-coded (`broker.RESERVED_OPTION_ROOTS`), so a config edit
   cannot remove it. This is an option-root reservation only; SPY stays usable as a bar benchmark.
2. **Restricted list at the order layer.** A buy of a `restricted.json` underlying is rejected, and an
   unreadable list rejects the buy. Closes are never blocked by it, so a defect cannot trap an open
   position. The union-level enforcement is unchanged; this is the last layer before transmission.
3. **Foreign-quantity check (finance#947 §3).** Before each open, `paper_loop` reads the venue quantity
   of **that one contract** (`broker.venue_quantity` → `get_open_position`). It refuses the entry
   (`veto-foreign-quantity`, paged) when the quantity differs from what this journal explains (the real
   book's open + closing contracts), or when the read fails. The loop still never lists the account's
   positions, so the journal stays the source of truth and the venue check catches a collision. This
   runs on the DEV paper account too (this project's own paper account), where it also catches
   journal/venue drift.
4. **Buying-power reserve for the other projects (finance#947 §4).** A live buy may not take options
   buying power below `safety.shared_account_reserve_usd`, set to **$5,250** = alpha_options' declared
   max risk ($2,250 index aggregate + $3,000 event-pilot premium-at-risk; alpha_options A1 Addendum 3 /
   §B.1). An unset reserve or an unreadable account rejects every live buy. Closes are exempt: selling
   a long option needs no buying power. The live broker alone enforces it, since paper accounts are
   per-project.
5. **No sizing fallback to account equity.** `paper_loop` sizes only off `convexity_book.account_equity`.
   An unset base halts new entries (paged); it never reads whole-account broker equity.
6. **Order ids** carry the project prefix `do-` (alpha_options `ao-`, Finance `fn-`).

**Capital (recorded, operator decision 2026-10-03).** The frozen frame sizes the book off
`convexity_book.account_equity = $100,000`. The book's maximum premium-at-risk is 10% of that, so
**real-money funding of about $10,000** covers the frame. Long options are paid in full and need no
margin, and closes need no buying power, so this project's own close reserve is about $0.
Dramatic Options is **paper-only**, so **no live funding is needed now**. It is funded as a separate,
disjoint slice of the shared account at T4 arming, never by overlapping alpha_options' ~$25k
allocation. A smaller base would be a frozen-frame amendment that segments the record. At a $20k base
only ~30% of contracts booked to date fit the $200 per-name cap.

**Not in this amendment.** Venue-named env keys (`ALPACA_PAPER_KEY_ID` / `ALPACA_LIVE_KEY_ID`, refuse
legacy names; finance#947 §5) is a separate, coordinated change, because it touches the `.env` on both
boxes and the paper/live selection path.

## §3b Amendment (2026-11-12) — the ceiling bounds opening orders only (#473; T4 checklist decision 3)

**Operator word:** "accept all" (2026-11-12), on CC's table of suggestions in-session, accepting "T4 decision 3 (order ceiling vs closes, #473): (a) bound opening orders only —
a ceiling that blocks a 10× profit-take close is backwards." Drafted in `records/2026-11-10_live_close_ceiling_amendment_DRAFT.md`
(PR #476).

- **The change:** §3's per-order notional ceiling, and its absent-config rejection, apply to **opening** orders only
  (a single-leg buy-to-open and a vertical's open). A close is never rejected for its notional.
- **Why:** a position that reaches the §6a 10× profit-take is worth about ten times the per-name cap. A ceiling set
  near that cap would refuse its sale on every cycle, leaving the book's largest winner unsellable and, at expiry,
  exercised at the venue.
- **Unchanged:** §3's purpose, which is to bound a sizing or pricing bug on the way in. A refused close already pages
  once per position per day (#482).
- **Not worded:** the draft's companion guard, which would refuse any close whose quantity exceeds the journal's or
  the venue's held quantity. It stays open. The partial-close fix (#450) already keeps the journal equal to the venue
  after a partial sale.
- **No record segments:** `frame_version` does not move (`safety` is outside the hashed frame), and no live order
  has ever been placed.

## §3c Amendment (2026-11-18, operator word "Aligned with your suggestions"; #444): an unsellable position stays open as "orphaned"

When a real position's exit triggers but its bid is below `convexity_exits.min_close_bid` (no sale possible), the
journal no longer books an in-DB close at the mark. The row stays **open**, tagged `orphaned` with the reason and the
trigger, is re-tried on every open-market tick (a real sell the moment the bid allows), and settles at expiry through
the venue-checked expiry path (#481 compares broker and journal before expiry). The journal never shows a position
closed while the contract is still held at the broker. Also owed before T4: confirm the broker's auto-exercise policy
for long options (thresholds; whether a do-not-exercise instruction exists) from its documentation. Lands at boundary
B, **Mon 2026-12-07** (it changes when a real-book close is booked).

> **§3c note (dated 2026-12-25, operator word "Sure", settlement option A on #586;
> `records/2026-12-25_corporate_action_settlement.md`): a real position on a name delisted through an acquisition is
> flagged, never booked by the journal alone.** When a real position's symbol has a corporate-action register entry
> whose delisting date has closed, the monitor leaves the row OPEN, neither marks nor exits it (after a real
> delisting the old contract no longer trades; an entry whose date is typed too early for a name that still trades
> also turns that position's marks and exits off, with a daily page, until the entry is corrected; the control is the
> operator's review of the dated register PR), counts it `corporate_action_flagged`, logs a WARNING and pages once per ET day. Booking it is the
> operator's, by hand, once the venue shows it. Automatic booking on a venue read is deferred: after a mixed deal the
> contract is adjusted to a new root, so a 0 read of the original symbol is not proof of settlement. No order is sent.
>
> **§3c note, continued (dated 2026-12-25, #599 review): what "never booked by the journal alone" means in practice.**
> The system never books a flagged real position. Until the operator books it by hand it keeps its slot (the open
> count), its cluster budget, and its last mark inside the drawdown figure (unmarked: at cost), and this holds past
> its own expiry too: the flag precedes the expiry step, so the monitor does not book `expiry` on it. That differs
> from main, which would book `expiry` at intrinsic on the expiry date. It is paged once per ET day for as long as it
> stays open. Automatic booking on a venue read is #596. An unreadable corporate-action register flags nothing: the
> real book then runs exactly as on main.
