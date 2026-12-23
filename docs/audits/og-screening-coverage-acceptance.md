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
