# OG screening coverage and portfolio sync acceptance — 23 December 2026

Frozen before implementation. Baseline US run 181 (in progress), US 179 (0/0/0),
India 352 (25/19/4). INDmoney snapshot 144: 25/25 positions, source minus
parsed current value USD -1.34, invested value USD -0.02, returns USD -1.32.

1. Record and render the actual reconciliation reasons tied to the exact
   account-owned snapshot on new and historical US sync receipts. Never
   substitute a later snapshot, suppress a discrepancy, or label its totals
   reconciled. India sync semantics remain unchanged.
2. Recover genuinely comparable volume from a coherent full-market feed even
   when there are no missing closing sessions. Do not use single-venue IEX
   volume to pass liquidity or chart decisions; preserve the original close
   and identity and bound retry traffic. Test feed tie-breaking and missing volume.
3. Recover capitalization only from verified, dated exact-identity input;
   missing/stale data remains unassessed. No estimated shares outstanding,
   future data, provider substitutions or paid upgrades without evidence.
4. Validate frozen 500/1000/2000 US rosters and wider India discovery in shadow
   or replay, with existing mandatory gates and point-in-time source evidence.
   No activation until provider-cost bounds and independent after-cost holdout
   pass. Ten qualified stocks per strategy per market is an acceptance target,
   never a forced quota; report shortfalls.
5. Verify all six rule scans, shared scheduler, Stage 2 merge, scorecards and
   final preview, reload persistence, served SHA, and health. No broker orders.
   No deployment while run 181 is active. Keep audit open until app evidence
   proves each criterion, including cost and holdout.

**Run 181 completion addendum:** failed at Actionables with "Incomplete
holdings snapshot"; 25/25 captured positions and zero recommendations from
each rule scan. Distinguish complete positions from incomplete valuation:
only an explicit monetary-reconciliation-only warning with independently
validated full count, unique symbols and finite quantities permits research.
Pin the warning to the immutable revision, suppress unreconciled exposure and
cash, and prohibit all trade recommendations/sizing in every final mode until
a new reconciled snapshot is available. Missing counts/quantities and unknown
warnings remain hard failures. This does not write over snapshot 144.

**Run 182 / 353 acceptance follow-up (23 December 2026):** PR #1933
deployed, but the fresh US native rule batch failed before producing results
(DBAPIError) and the workflow remained processing after the screeners were
terminal. Add these regression gates before any follow-up release:

- On a production-equivalent PostgreSQL/asyncpg database, compare the
  timezone-aware decision cutoff with UTC-naive ActivityLog.created_at using
  a UTC-naive bound value. Test a non-UTC cutoff crossing midnight, exact
  ownership/identity/session and the separately verified completion receipt.
- A terminal failed mandatory rule batch must persist a terminal failed
  workflow/Actionables receipt with its original Stage 2 error, preserve
  any completed/skipped Swing receipt, and never publish stale contenders,
  scorecards, final sizing or a previous basket as the current result.
  Cover India and US, rule-only and workflows with downstream stages.
- Recheck the live served release and exact immutable capture IDs. Do not
  count a failed or missing capture as zero qualified stocks. India #353
  returned 25/19/4 (4+21, 12+7, 4+0 strict/relaxed), with unresolved
  chart coverage 7/4/4 and unlinked rows 13/17/1. Its minimum target is
  still unmet for Base & Reclaim. US #182 did not establish fresh coverage,
  research-only publication, scorecards or a safe final preview.
- Leave the audit open until the existing processing workflow has reached an
  evidence-backed terminal status, selection restoration is verified on
  reload, and a separately authorized run verifies all downstream gates.

### Shared US rule directory failure — run 188, 25 December 2026

Recurring mandatory checks (every US rule capture and each release):
- Trace the one shared capture ID for Trend & Pullback, Tight Base and Base &
  Reclaim. Record source-specific attempts/outcomes, observation timestamp,
  exact snapshot digest, per-venue Nasdaq/SEC/intersection counts, requested
  roster size and whether live/current-cache/last-known-good was used.
- Require all three venues and SEC cross-verification, check declared Nasdaq
  row totals, minimum coverage, significant coverage regression, normalized
  duplicates/conflicting CIKs, exact venue, share class and security ID. No
  partial directory is a valid zero scan. Do not loosen identity or filters.
- Exercise 403/429, 5xx, timeouts, concurrent run acquisition, a valid fallback,
  corrupt checksum/schema, future timestamp and stale fallback. Use the
  complete coherent snapshot only, no earlier than latest completed US
  session and at most four calendar days old. Preserve observation and cap
  dates, do not backdate a live directory for a historical decision, do not
  promote old unreceipted caches as validated snapshots.
- Unavailable trusted roster: one bounded acquisition, fail the entire shared
  mandatory capture, preserve original error and stop merge/scoring/final.
  Distinguish a verified completed 0 from failed/unassessed. Scheduled closing
  archive preparation may retry separately within its existing market window.
- Preserve #188 (all three failed, Swing partial, downstream idle); only
  append an independently reconciled successor using saved holdings and
  Swing receipts, with separate partial Swing status. No unrelated model
  reruns, no trade actions, no provider purchases. Verify every holding and
  candidate, four scorecards, final and V1/V2 previews against exact revisions.
- Run `test_us_rule_directory.py`, `test_us_og_rule_capture.py`,
  `test_stage2_screener_library.py` and India unchanged-source regressions.
  Report provider errors and exact source coverage; do not call release
  acceptance green until deployed SHA, both markets and live preview evidence
  are verified and no active production workflow was interrupted.

## 26 December 2026 — chart coverage and run-log investigation (OPEN)

Read-only saved India #360 evidence: Trend & Pullback capture 6515, partial
merge-pinned chart revision 6524; 330 source candidates, 34 chart-qualified,
25 recommended, 15 unverified (13 session gaps and 2 basis/volume gaps),
13 separate unresolved source identities. Tight Base 6512 had six and Base &
Reclaim 6509 four; 25 scan-level gaps represent 20 unique listings. Progress
6517 had 237 needed files, 8 attempted, 0 used, 30 deferred, 8 no match; the
separate pinned revision 6524 had 238 / 8 / 3 / 46 / 5 respectively. Do not
overwrite pinned evidence or treat 99/99 Stage 3 scoring as Stage 2 completeness.
Historical receipts do not identify every attempted file/HTTP call.

Candidate changes, not verified production closure: preserve the actual
NSE archive URL after fallback, retain bounded safe status/timing receipts,
validate requested trading session and CSV header before classifying an
empty result, scope negative retry to exact roster and reuse small validated
empty-match exchange files briefly. No new provider or relaxed identity,
price, volume, 127-session screener, or distinct 60-session protection gate.
Log owned capture recovery and US rule recovery attempts, expose server
search on existing run events, minimize user-controlled JSON export.

Acceptance remains OPEN: exact historical date/venue/ISIN/provider issue,
13 unresolved identity rows, append-only corrected chart revision and
downstream rerun, both market coverage, actual live safe four-stage replay,
provider timeout/restart/recovery/duplicate tests, storage/redaction/retention
and deployment fingerprint. Preserve prior records and containment.
