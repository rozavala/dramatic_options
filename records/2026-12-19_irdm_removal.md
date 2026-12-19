# 2026-12-19 — IRDM removal from the scan universe, PROPOSED (delisted: Iridium acquired by Rocket Lab)

**Status: DRAFT, awaiting the operator's word. Nothing here is in force.** If the operator approves, IRDM leaves
`config.universe.themes.space_smallcap` on merge. The universe goes from 49 names to 48, and `space_smallcap` becomes
PL, LUNR, RDW and FLY. `frame_version` is unchanged (`frame-a4f963302d10`, re-derived on this branch), and no
`model_mix` stamp changes.

## Decision provenance

- **Operator word: none yet.** The operator asked for this draft; the removal itself is theirs to decide.
- **Rule:** PREREG_UNIVERSE_CURATION §3, *"Removals stay frozen-frame-grade (an operator-authorized dated amendment,
  never routine)."* This record is that amendment, in draft.
- **Path:** §11 Rule 2's manual, dated exception path, the one ATKR's removal used
  (`records/2026-11-09_atkr_removal.md`). This draft mirrors that record's scope exactly.

## The facts

| Date | Filing (our cache, `data/cache/filings/IRDM.json`, CIK 0001418819; checked against EDGAR 2026-12-19) |
|---|---|
| 2026-08-26 | DEFM14A (merger proxy) |
| 2026-09-24 | 8-K (items 5.07, 8.01, 9.01) |
| 2026-12-17 | 8-K (items 2.01, 3.01, 3.03, 5.01, 5.02, 5.03, 8.01, 9.01) and 25-NSE (delisting) |

- **The 25-NSE** (accession 0001354457-26-001208) was filed by the Nasdaq Stock Market LLC for Iridium Communications
  Inc.'s **Common Stock**, under 17 CFR 240.12d2-2(a)(3). It is the common, not another class (contrast HL's 12-11
  Form 25, which covered a preferred series; `records/2026-12-13_sunday_w50.md`).
- **The 12-17 8-K** (accession 0000950103-26-019386) reports the merger with Rocket Lab completed. Each Iridium common
  share was converted into **$27.00 in cash plus 0.4000 shares of Rocket Lab common stock** (Item 2.01). Item 3.01
  says Iridium asked Nasdaq to suspend trading and file the Form 25, and that it intends to file a Form 15 to
  deregister. No Form 15 is in the cache yet.
- **The listing guard (#458), L1 run #2483, 2026-12-18 20:49:59 UTC:**
  ```
  listing guard hit: IRDM [null/sentinel/universe] delisting:25-NSE@2026-12-17,deal:DEFM14A@2026-08-26,venue:status=inactive tradable=False@2026-12-18
  ```
  The same hit is in run #2483's `runs` note (`listing_guard: checked=50 … hits=… IRDM(sentinel/universe) …`).
- **Venue:** Alpaca reports the asset `status=inactive tradable=False` from 2026-12-18.

**Cost so far: about zero.** No gate verdict or order rode on IRDM: it has been in the no-OTM-eligible-contract group
on every Sunday probe since at least W49, and its last council seat was #916 on 2026-09-23 (dropped). It does inflate
the universe count and the expressible denominator, and it holds an active sentinel lineage (below).

## What changes (on the operator's word)

- `config.universe.themes.space_smallcap`: `["PL", "LUNR", "RDW", "FLY", "IRDM"]` becomes
  `["PL", "LUNR", "RDW", "FLY"]`, with a per-name `_comment_removal_irdm` tag (`delisted-removed`), following the §3
  exception-tag pattern ATKR's removal used. The `_`-prefixed key is dropped by `frame_version`, so the stamp does not
  move.
- **Effect:** IRDM leaves every consumer of the scan basket.
  - **Discovery and sentinel scans:** they stop scanning it.
  - **Slates:** it no longer takes a held slot.
  - **Dual-read sweep:** it drops out of the sweep, so the sweep has 48 names.
  - **3B universe:** new-entry evaluation stops; no new entry was possible anyway with no chain.
- `PREREG_UNIVERSE_CURATION.md` §3 gets a dated note under ATKR's, marked PROPOSED.
- `records/STANDING_STATE.md` gets a PROPOSED entry under "Staged / pending (the operator's)". The header and the
  "Board & book" universe line are left for the record update that follows the operator's word, as ATKR's were.

## What does NOT change, and why

1. **`convexity_book.clusters.space_smallcap` keeps IRDM.** The cluster map is part of the frozen frame, so editing it
   would move `frame_version`. Three null books hold **open IRDM positions**, all marked last on 2026-12-17 14:30 UTC:
   - shadow #26, `IRDM270115C00075000` ×9, mark 0.07;
   - 3B `basket_nogate` #27, `IRDM270115C00055000` ×1, mark 0.355;
   - 3B `union_nogate` #56, `IRDM270115C00075000` ×9, mark 0.07.

   The shadow (#26) and `union_nogate` (#56) positions count against the cluster budget through
   `clusters.members_of`, so taking IRDM out of the cluster would quietly free that budget in those books. The 3B
   `basket_nogate` book has no cluster cap by design, so #27 is not part of that argument. IRDM has no real-book
   position and no shares-book position.
2. **`universe_register.json` is untouched.** `windows.1.admitted.IRDM` is the record of what happened at window #1.
   History isn't rewritten; the removal is recorded here and in the config tag. The `space_smallcap` `council_thesis`
   does not name Iridium and still reads true for the remaining four names, so it stays as written (editing it would
   segment the council record).
3. **The open null positions stay on the record. There is no pruning, and this PR does not settle them.**
   - **No outcome-correlated removal:** PREREG_UNIVERSE_CURATION §3 and the fixed-basket integrity rule forbid it.
   - **Settlement is #586** ("null books: positions on delisted/acquired names stay open and unmarked…"), which asks
     the operator to choose how such rows resolve. This PR leaves all three rows exactly as they are.
   - **One difference from ATKR, for #586:** Atkore was a cash deal, so its frozen spot priced its calls. IRDM's
     consideration is **cash plus Rocket Lab stock**, so the adjusted deliverable of these options moves with RKLB,
     not with a frozen IRDM price. This record does not value them.
4. **IRDM stays in `regime_series.R`.** R is frozen at its 2026-11-18 adoption (49 names) and a re-pin is a dated
   amendment of its own; IRDM simply stops contributing term records, which drops R's nightly coverage by one name
   (48/49, above `COVERAGE_MIN` 0.70). That would have happened with or without this removal.
5. **The active sentinel lineage `IRDM|bearish` (#110, last seen 2026-12-13) is left alone.** Once IRDM leaves the
   scan it cannot re-surface, so the lineage goes dormant under the 35-day `sentinel_ttl_days`. Until then it can
   still appear on a slate; with no chain, any such seat fails closed at the gate (ATKR's one post-delisting seat, #1147,
   cost $0.024).
6. **No other universe name, basket, cluster, cap or prompt changes.** No stamp changes.

## Effective date: on merge, not at the 2027-01-04 boundary

A universe removal is **not record-segmenting** under the rules in force, so it does not wait for boundary B:

- **Boundary B** (#470; STANDING_STATE "Rulings in force") schedules record-segmenting changes, defined as *"a
  `frame_version`, prompt-hash, model or `model_mix` move"*. This change moves none of them (`frame_version` re-derived
  on this branch: `frame-a4f963302d10` before and after).
- **The segment register** (`records/segment_register.md`, "Not stamped, so not in the table") lists *"Universe
  membership with no cluster-map change (ATKR removed 2026-11-09)"*. IRDM's removal is the same class.
- **ATKR's precedent:** it merged on 2026-11-09, outside any scheduled boundary, and took effect from the first run
  after merge.

So the proposal is: in force from the first L0 or L1 after merge, whenever the operator gives the word. If the
operator prefers to batch it with the 2027-01-02/03 deploy weekend, nothing breaks by waiting; IRDM costs nothing in
the meantime beyond a denominator of 49 instead of 48.

## Reading the record across the boundary

From the first L0 or L1 after merge, the universe has 48 names. Counts that use the universe as a denominator step
down by one at that boundary: the expressible count, the dual-read `swept` figure, the discovery `scanned` figure and
the listing guard's `checked` figure (IRDM stays in the guard's input while it has open null rows). Earlier rows are
left as written.

## Verify after merge

```
journalctl -u dramatic-options-l1 --since today -o cat | grep -E "Expressible-first|Gate dual-read sweep"   # no IRDM; swept 48
journalctl -u dramatic-options-l1 --since today -o cat | grep "listing guard hit: IRDM"                      # [null] only, no 'universe'
```
