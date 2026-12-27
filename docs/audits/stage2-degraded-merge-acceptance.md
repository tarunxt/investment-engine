# A18 Stage 2 degraded-mode acceptance (India and US)

Approved 26 Dec 2026. Original US #192 had completed Stage 1 and saved Swing output but three failed rule screeners. A partial revision must be separately identified and must never certify the original run as completed. Directory recovery is independent.

- [ ] Exact same-run Stage 1 receipt with broker snapshot ID/time, holdings count, exact identity, known quantities; unknown holdings block.
- [ ] Exact frozen Stage 2 batch and terminal source attempt IDs, successful usable inputs only, failed counts null, no previous run preferences or old results. Original failure/attempts remain immutable. Missing batch/terminal proof blocks.
- [ ] All failed, no usable output, missing/ambiguous holdings, pending requests, cancelled workflow: blocked. All successful: standard full path, not degraded. Mixed outcomes: partial analysis, explicit source counts, exclusions and duplicates.
- [ ] A recovered full provider path creates a separate verified revision; it cannot mutate original partial status.
- [ ] Bound existing archive, no new model/provider/sync dispatch. Deterministic installed rule scorecards freeze their replay-time settings (not represented as original purchase/run weights). Missing parameters remain unassessed, numerical partial scores are provisional.
- [ ] Both final and order guard require zero quantities, no executable eligibility or active allocation/stop changes. Final cannot certify a full stage. V1/V2 and reload show a distinct amber partial receipt and no broker tickets; stale partial requests are blocked server-side.
- [ ] Exact-head existing CI and targeted database, same-run provenance, UI/persistence, anti-churning, order-preview safety and both-market acceptance. Validate old #192 only if snapshot and identity receipts genuinely support it. No paid inference, security changes, or broker orders.
- [ ] Explicit known limitation before release: India fresh captures pending before a durable batch are not terminal failed sources; don't manufacture failure or substitute old captures. Verify recovery of these cases independently before full closure.
- [ ] Master workbooks / relevant audit PDF and criterion updates after actual verified release evidence. Keep release open while any gate is unverified.

An existing optional standalone US Bottom Fishing auxiliary discovery failure retains its previously independent workflow behavior (not one of the mandatory OG Trend/Pullback, Tight Base, Base/Reclaim rule screeners). Its own failed tile and evidence must remain visible and it cannot be represented as verified; the new path applies to enabled OG rule failures. If the user wants the standalone BFS auxiliary to also force an analysis-only OG revision, treat that as a separate explicitly tested change rather than modifying BFS's existing independent execution contract.

Live DB evidence (read-only #192): the completed US Stage 1 receipt records `portfolio_snapshot_at` and `portfolio_stock_count`, not India's `final_inputs.snapshot_at`. Permit only the exact owned capture and matching holdings count; check parse admission and reported count. Persist snapshot age at completion and distinguish saved import from newly fetched values. If no exact match, block. This is not a claim that historical INDmoney data is currently fresh.

- Scheduler and direct-service acceptance: a partial final must fail anti-churn risk preflight, configure and enqueue (including opted-in scheduler); direct model Threats admission must reject analysis-only revisions before budget authorization or queueing. Native independent no-paid monitoring remains separate. Regression: `test_partial_recovery_never_admits_paid_threats_via_scheduler_or_direct_service` for India and INDmoney US.

- Reload/commit race: once a degraded revision is seen, preview returns only its immutable analysis-only final (or not available), never a mixed fresh result. Do not query the live instrument master for dual-venue enrichment of partial finals. Confirm owned and unauthorized reads, zero quantities, and explicit marker through shared preview path.


### 27 Dec 2026 — A18-R exact contained route admission (US #193)

Frozen before patch. The authenticated saved-source button on #193 returned HTTP
503 `RECOVERY_CONTAINMENT` despite the installed analysis-only handler. Stage 1
25/25; Swing 2/2, 30 listings; all three native rules failed, capture 6581.
India #362 completed its four rule scorecards (102/102 each). PR #1987 release
52079526968 serves identity fix 64dcc16bc675494e7234cff3bde6630ab0332843;
this is not a verified capitalization roster.

- R1: User separately approved the exact POST
  `/runs/scorecards/{india|indmoney_us}/workflows/{positive_sequence}/degraded-merge`
  only. Allow no new prefixes, verbs, workers, provider routes, schedule,
  financial submission or broker-order access. Require authenticated owner,
  exact workflow, row lock and terminal failed/interrupted parent with finish time.
  Reject unknown owner, active or unconfirmed run, invalid path and orders.
- R2: Exercise the actual admitted handler for both markets using isolated
  DB fixtures; preserve original workflow and source bytes, repeated request
  returns same immutable revision, no new Run/Job/API usage event or mail.
  Retain the existing outbound-network prohibition and zero-order guard.
- R3: Exact-head CI, scoped release and live served SHA, normal financial
  workers still stopped; authenticated #193 one saved-input analysis-only
  attempt. If same-run identities/quantities/receipts fail, preserve original
  failure and show the explicit blocker. India #362 remains intact. For a
  published partial: separate receipt, provisional/unknown scores, zero
  selectable orders in both previews after reload. Never claim a full Stage 2
  pass while any selected provider failed.
- R4: CAP1 remains independent: require genuine complete current capitalisation
  coverage before full successful US recovery; no paid provider, order or
  original-run rewrite. No source activation or relaxation of CAP1 by this patch.

- R5 (additional regression): exercise the genuine persisted successful owner-scoped saved-source handler through both RecoveryMiddleware and DeploymentBridgeMiddleware for India and US. The exact POST stays retryably denied during a deployment bridge handoff (503 DEPLOYMENT_HANDOFF, Retry-After 5); GET cannot mutate, cross-market cannot access the workflow (404). Only after bridge drain may the owned terminal saved-source recovery commit. The repeated request returns the identical revision/final; existing no-dispatch/no-usage, immutable original and zero-trade checks still run.
- 27 Dec #193 confirmed read-only DB receipt (SSM 63e0b677-3a3e-4494-b06d-02bf5e8dac5d at 14:03:06 IST, checkout 8cb6024fd7a6614bb0bcba2b2fb416ccb33f68e6): workflow 424 failed; one exact Stage 1 snapshot #151 captured 26 Dec 13:06:45.429 IST; 25/25 holdings, reported count and known quantities, one frozen batch, parsed; market session unverified (NULL). The configured owner registry contains 20 records, only 4/25 held listings resolve and 21 remain unresolved through that registry. This is distinct from prospective public listing-source verification; do not declare the immutable #193 inputs fully verified or use a later price/cap snapshot. Canonical PG/Redis ready; recovery worker active and normal workers/beat inactive. Verify actual #1989 release and handler response separately.


### 27 Dec 2026 — A18-R6 retrospective held-identity corroboration

Frozen acceptance from owner-scoped read-only production diagnostics:
#193 exact saved capture 25/25 parsed/quantity known, 4 configured identities,
21 unresolved. Live existing official cache observed 2026-12-27T08:18:38.482828Z,
checksum 509a6729db409cd02fe05190d14c974c288af67eead661c6d86c2d40dc7d1dcb,
5,294 identity-only records (one SEC filing cover); the exact existing
resolver verifies 25/25 held identities when those cached receipts are available
(SSM c96d73a3-a4e4-44f4-9c0d-ea10e09810be). Not historical or cap evidence.

- R6a: Only the terminal owner-scoped existing analysis-only recovery handler
  can admit cached current identity receipts for previously unresolved exact
  held listings; no candidate expansion, no registry overwrite, no fresh
  provider call, Redis mutation, queue or trading permission. Require
  checksummed coherent cache, source observation after original completion
  and within 24 hours of that completion; cached exact SEC cover for otherwise
  unclassified share class. Missing/stale/corrupt/ambiguous evidence stays blocked.
- R6b: Preserve original capture, successful and failed screen receipts and
  original terminal status. Record original completion, separate identity
  observation and per-listing proof; present explicit retrospective/no-cap
  notice in existing partial coverage label. Never imply historic identity
  proof or full screening. Repeat returns same immutable revision and final.
- R6c: Tests: real persisted India/US fixture, cache-only hit/miss/invalid/
  expired/future/SEC cover, unrequested candidate exclusion, zero executable
  quantities, foreign/active rejection, no new Job/Run/API usage. Exact CI,
  guarded deployment, served backend SHA, then #193 saved-source button once.
  Verify after refresh original failed source receipts, 25/25 held identities,
  provisional/unassessed scores, V1/V2 preview and no selectable trades.
  India #362 regression only; do not create a new rebalance.
- R6d: CAP1 remains separate and OPEN (complete licensed no-cost current
  market-cap roster; all selected rules verified; full Stage 2–4). Current
  identity evidence cannot be used to produce cap, price or full-screening
  success. No provider activation or additional paid calls/ broker orders.


### 27 Dec 2026 — A18-R7 partial-basket acquisition-history evidence

Frozen before implementation. Owner-scoped read-only production diagnostic
SSM b3552585-ac3b-43a6-9ea3-c67d3a9fa981 on deployed #1993:
workflow #193, revision #3503, final #3508, exact snapshot #151 at
2026-12-26T07:36:45.429Z. Independent FIFO recomputation: 25/25 reconciled,
25/25 purchase scores and purchase-screening evidence on the remaining lots.
The partial-basket UI suppresses this evidence because its execution snapshot
is intentionally null. This is independent of CAP1 and is not Stage 3 scoring.

- R7a: Only an immutable analysis-only final with exact positive IDs/sequence,
  explicit partial marker, every row ineligible and no nonzero suggested units,
  and a fully parsed owned snapshot matching its recorded ID/time/count may
  display separate historical acquisition evidence. Require exact verified
  unique held identities and quantities against the entire broker roster.
  Reject mismatched, incomplete, duplicated or ambiguous evidence; never
  substitute a later snapshot or infer a purchase.
- R7b: Use the existing owner-scoped read-only buy-history endpoint as of that
  exact capture. Show FIFO reconciliation, purchase-score and screener coverage,
  including individual missing/failed evidence, with explicit loading/error
  states. Keep ordinary basket snapshot, score revision, allocation universe,
  quotes/order eligibility empty for this partial result. No new permissions,
  trading, broker import, external/provider call, paid job or scheduler change.
  Both V1/V2 must show the same separate receipt, never indicate full Stage 2–4.
- R7c: Regression fixtures cover 25 holdings + contenders, snapshot and sequence
  mismatch, invalid parse/count/identity, duplicate, stale or executable rows,
  no invented evidence, missing ledger/score/screener coverage, and unchanged
  ordinary India/US behavior. Exact-head CI; guarded release and served SHA;
  reload US #193 V1/V2, verify 25/25 against #151, no eligible/selected orders,
  original failure and 1/4 source success unchanged. India #362 V1/V2 and
  existing 31/31 acquisition scores must remain intact. No new workflow.
- R7d: CAP1 remains OPEN until a complete licensed no-cost cap roster and all
  three failed rules and genuine Stage 3/4 are verified. A historical acquisition
  score is not a current score or authorization to trade.


### 27 Dec 2026 — A18-R8 terminal holdings-only and missing-receipt recovery

User explicitly requested independently useful saved-source partial analysis in both markets, including interrupted US #194; #115 is the older AI architecture, not evidence of native rule coverage. This amendment supersedes the earlier all-screeners-failed prohibition ONLY for exact, nonempty, fully reconciled same-run holdings on a drained terminal failed/interrupted parent. An absent receipt is missing (null count and ID), not a fabricated failure or zero results; an active receipt still blocks. No changes to #2002 admission, containment, source eligibility or order gates. Existing complete paths and historical revisions stay immutable.

- R8a: frozen selected batch, exact Stage 1, all active worker checks (including detached jobs); durable successful sources only; no new paid, provider, order, or broker activity. All failed/missing without admitted listings remains blocked. Source-only without a verified snapshot and missing frozen selection are separate unresolved cases, not silently treated as no holdings.
- R8b: missing/cancelled/failed receipts visible as incomplete with null counts and exact causes; capture timestamps, replay coverage and zero-order status on the existing partial ledger. Interrupted-parent frontend admission is separately handled by #2003 (exact completion and inactive checks); do not duplicate or weaken that implementation. Missing records searchable in the redacted durable event log.
- R8c: test both markets, full/partial/holdings-only, duplicate, timeout/active, owner/bridge, repeat and restart persistence, zero new Run/Job/usage and zero executable rows. Exact CI, guarded deployment and saved #194/India evidence required. Independent native Threat Analysis and CAP1 remain separate; no full acceptance until all qualified evidence exists.

### R9: terminal candidate-only when Stage 1 is unavailable (India and US)
- Strictly terminal failed/interrupted, exact immutable same-run frozen selection and successful usable receipt only; no latest broker snapshot, new model, provider fallback, or order path.
- If the exact completed sync is absent, or the pinned snapshot cannot be loaded/parsed/reconciled to its receipt, retain the explicit Stage 1 reason. Build a separate candidate-only manifest; holdings count, snapshot identifier/time, settled quantity, position, cost, value, weight and cash remain unknown (not zero). Keep all identity and verified-source admission criteria.
- Same-run India pinned screener must be at least as recent as the workflow start if sync is unavailable. US original native capture provenance continues unchanged. A branch with no admitted listings or no genuine success cannot publish. Full screen success with unavailable holdings is still PARTIAL / ANALYSIS-ONLY.
- Run the same recovery route and immutable final/attempt path through containment and deployment middleware; test both markets with failed Stage 1 and an unrelated stored snapshot. Assert no snapshot lookup, job/run/usage creation or executable quantity; duplicate call returns same IDs. UI explicitly identifies unknown holdings. Full settlement, independent native Threat evidence and production acceptance are separate gates.

### R10: independent native Threat Analysis on eligible terminal partial revisions
- Enqueue the existing native branch at partial revision publication before any rule-card scoring; on duplicate replay use its exact revision-key idempotency to recover an absent branch. Existing native owner/worker/scheduler admission and containment unchanged. No paid threat workflow calls; original failed/interrupted parent unchanged.
- Exact saved capture ID, timestamp, freshness and roster still gate dispatch. Candidate-only (Stage 1 unavailable) gets an explicit terminal UNVERIFIED receipt, cannot query latest holdings, cannot queue/claim research. No invented result or threat score. Existing separate three-hour periodic holdings scan remains independent.
- Real database native relay tests both markets, with containment enabled, exact capture or missing capture, repeat request, scoped read and no wake/claim on missing capture. End-to-end genuine publication remains a live evidence gate; never infer it from a queued receipt.

### R11: live #194 rejection — unresolved holdings may not prevent genuinely verified candidate research
- Live production #2004 release SHA 3e924b4710cc7ba70c6f69d5b9288d7b1769e118, action 52135263826, pre/post count-only SSM a1a684f2-0aa2-4f96-bbd8-fe6cac1d9087 / 2d0f4f55-ad61-40bc-8136-b49b8b8bca23. The exact US #194 recovery control returned "Stage 1 holdings or quantities did not reconcile to the same-run snapshot". No revision acceptance or new paid order/run; India #363 remains cancelled.
- Terminal replays now explicitly reject unreconciled holdings as an entire input and rebuild from the *same* valid frozen source receipts alone. Record rejected snapshot ID/count/time and cause; positions/cash remain unknown, must still verify exact listing identity, no new source/provider and no orders. Re-run final strict policy only after actual holdings admission; genuine full verified runs still use standard merge. Repeat returns existing immutable candidate-only revision/final. Buy-history helper accepts null metadata but refuses candidate-only historical holdings receipts.
- CI for earlier R9/R10 exact head 785348c5: 2,609 passed, 1 skipped, 48 subtests; frontend build failed because partial buy-history input type excluded nullable snapshot fields. Fix typed guard, verify full CI and production again, not yet complete.

- R11 backend exact-head CI 52136731492: 2,611 passed, 1 skipped, 48 subtests; migration 52136731524 PASS. Next build caught a correctly nullable SourceDetail snapshot in manual corrected-revision publication. Guard explicit exact snapshot, block partial manual republish/score dispatch and re-finalization before any request, preserve read-only saved outputs. Rebuild and verify, never bypass null with synthetic or latest snapshot.


### R13 — exact historical partial native receipt resume (27 Dec 2026 IST)

Live #194 remains immutable analysis-only with 34 admitted listings, all four rule scores unassessed and no native request receipt even after deployed R12. Root cause: the saved-source merge control intentionally disappears once a source revision exists; R12 native enqueue is tied to new publication or exact repeat. Existing failed/interrupted parents with an already published partial require a separate safe missing-stage action. The existing authenticated degraded-merge route accepts a positive exact revision query only; no new allowlist. Verify owner/market/sequence, drained terminal parent, immutable manifest hash/final match and row order fences, then either return existing exact native receipt or use the existing owner-admitted native-only enqueue for that revision. Never re-merge/re-score, reload latest holdings, claim a request, route to paid provider, wake jobs directly, or alter the existing final/parent. Candidate-only creates unverified with no capture/wake. Return explicit native status and ID. Both-market offline HTTP/middleware tests for wrong owner/ID, bridge, containment, cancellation and duplicate. UI shows resume only on exact terminal partial same-run revision (not regular recovery, not active/cancelled). Full acceptance still open: CAP1, genuine scores, live historical native evidence and eligible India complete run.
