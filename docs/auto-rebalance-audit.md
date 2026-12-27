# Auto-rebalance completion evidence

## Workflow event log

Open the run history clock in the Zerodha OG Strategy or INDmoney US console.
Select the exact market and run, then expand **Workflow event log**. The
account-scoped event feed is also available under
`GET /runs/auto-rebalance-history/{portfolio}/{sequence}/events`. It shows the
newest evidence first. Use the returned cursor to retrieve older events.

Use the event log first in future rebalance audits. Match the run and stage
times to the holdings snapshot, screener and parameter CSV revisions, provider
attempts, scorecard outputs, and each provisional and final Actionables
publication. Match the preview observation to its final and input revision
before testing prices, allocations or cash totals. Follow the retained stage
outputs and frozen calculations for stock-level evidence.

- Workflow writes record accepted state transitions and artifact references.
  Provider events include each observed call, retry links when available,
  reported model, latency, usage, and failure code. Some SDKs retry internally
  without exposing a separate call.
- Browser events record retries, Actionables displays, and basket preparation
  outcomes. Use backend artifact references to validate these observations.
  Events from an offline browser may be absent.
- New Zerodha runs save an immutable copy of the Stage 1 holdings before the
  longer screener and CSV waits. Stage 2 can use that exact capture after a
  newer portfolio sync. Older runs depend on the available broker snapshot.
- The event feed stores identifiers, coverage and aggregate counts. The
  separate authenticated stage screens supply the original inputs and outputs.
  Existing runs have the provider and stage evidence previously saved for them.

Worker outputs and workflow audit persistence are separate facts. A completed
model job remains readable if a browser loses its audit response. The UI keeps
those outputs available and reports pending or unconfirmed history separately;
it never regenerates paid work to repair metadata.

New stage rows initialize their status explicitly and join the loaded workflow
relationship before serialization. Parent-row locking and refreshed relationship
loads serialize concurrent first writes. Terminal stage status, timing, errors,
progress and confirmed execution links cannot be replaced by delayed callbacks.
Missing metadata may be enriched without changing an established outcome.

LLM stages marked completed or partial require matching owner, portfolio,
sequence, semantic stage and persisted execution evidence. A Run/Job pair must
represent the actual membership. Non-LLM and skipped stages have explicit
separate semantics. The parent reaches a successful terminal state only when all
six durable slots have successful or skipped outcomes; partial work remains
partial. Earlier updates cannot move its active stage backwards.

The frontend captures the exact portfolio and sequence in each metadata queue.
It waits for audit acknowledgements and matching saved history before requesting
an overall completion email. Lost responses can reconcile against persisted
facts. Exhausted writes or reads leave a visible warning; reopening a page does
not pretend an ephemeral request is still running. Pause/cancel boundaries and
new-run identity guards keep old callbacks from changing later work.

Completion emails validate durable workflow/execution evidence. Overall email
requests create a transactionally stored completion event and use the existing
outbox/recovery worker, template and preferences. A broker enqueue failure does
not discard that durable event. Historical Redis claims are honored because
past delivery is ambiguous. This is not an exactly-once SMTP guarantee.

Existing workflow rows report their durable lifecycle rather than deriving a
successful parent from a subset of completed child outputs. Legacy history
without a durable workflow retains its compatibility projection. This change
neither backfills old audit rows nor modifies saved model responses or financial
strategy. A historical incomplete audit can therefore block a success-email
request even when its completed outputs are still accessible.

## Verification

- Real async SQLite route tests cover first writes, serialization, idempotency,
  delayed state/metadata, ownership and execution evidence, and notification
  recovery with mocked dispatch.
- Guarded PostgreSQL tests exercise concurrent first-stage writes, delayed
  retries and simultaneous overall-email requests. They require an explicitly
  disposable localhost test database and create only their own random schema.
  The CI job supplies that database; a local skip is not runtime verification.
- Frontend behavioral tests execute the real callbacks and workflow with fake
  APIs. They preserve the existing model targets, prompts, independent samples,
  output availability and explicit user controls.
- The recommendation renderer identifies Rebalance from its position/action
  columns. Shared stock/price fields no longer misclassify the 31-column Swing
  schema as the 29-column Rebalance schema.


## Historical score evidence reader

`GET /runs/recommendation-audit/historical-score` reads the authenticated owner's
exact run, market, symbol, exchange and historical timestamp. An optional history
ID must match the same selection. It reuses retained immutable decision/input
captures and per-job source samples, independently of raw Run/Job retention.
Multiple matching revisions return ambiguity rather than selecting the newest.
Existing audit enablement and authentication remain required.

New terminal captures include an additive `stored-score-matrix-v1` snapshot in
the existing decision JSON. Recorded calculations and original formula inputs
are copied; the reader never calls the current scoring algorithm. Older captures
can expose the same recorded values without a database migration. Missing rule
annotations, means or original formulas remain explicitly unavailable.

Legacy history snapshots may already retain original per-job parameter cells in
`snapshot_json.rows[].raw`. These can populate parameter scores/rationales even
when the original weighted matrix is absent. Duplicate rows for one job are
ambiguous and excluded; independent jobs remain separate. The saved legacy score
and action are preserved. No current settings or latest stock data substitute
for missing evidence.

Before any proposed historical backfill, run the read-only coverage reporter in
an authorized runtime with a verified owner ID:

```sh
PYTHONPATH=backend python backend/scripts/report_historical_score_coverage.py \
  --user-id VERIFIED_OWNER_ID --market india --symbol HAL --day 2026-10-05 \
  --timezone Asia/Kolkata
```

It reports metadata and ambiguity only, rolls back, and has no apply mode. No
production coverage is implied by synthetic tests. A missing original formula
cannot be recovered from today's configuration or from parameter cells alone.


## Stock history chronology and displayed actions

Captured Stock Details combines original saved summaries, explicitly labeled
current-formula reconstructions, and all retained owned run/model observations.
Source observation reads scan keyset pages from retained RunJob/Job records and
immutable output captures, without queuing materialization or rerunning providers.
A stable run/job/response revision/row identity deduplicates identical immutable
copies while preserving different models, revisions and rows. Failed/partial
sources retain their actual status. Unknown market identity and deleted uncaptured
outputs cannot be reconstructed. The UI reports partial reads and scan progress.
Saved summary reads follow every available page rather than requiring older-page
clicks; the merged chronology sorts newest first.

The score-based displayed action applies the existing matrix range evaluator to
the exact stored score, before rounding. It is labeled as current rules; original
recorded action, formula version, score, units and amounts remain unchanged.
A positive score needs known historical holdings to distinguish Add more from
Buy New. Current holdings never stand in for missing historical holdings. Missing,
nonfinite or out-of-range scores stay undetermined. These display actions do not
modify trading logic, executable orders, saved history or historical policy.

## Basket display calculations

Portfolio Parameters supplies local display inputs only. Executable orders,
selections, thresholds, quantity controls and payload builders do not consume
these derived weights or broker sizes. Ranking uses the full captured stock
universe, including Hold rows displayed without executable controls.

Historical Weighted Score is the arithmetic mean of every valid saved completed
run score in the rolling interval `(as_of − N × 24 hours, as_of]`, never daily
averages. The authenticated profile timezone is returned for presentation. Owner,
market, venue, completed-run identity and bounded scores are checked. Complete
immutable captured decisions can supply a recorded score absent from saved
summaries. Disagreeing complete captures are excluded rather than selecting the
latest. Missing venue, deleted/unknown run status and invalid scores are excluded.
A truncated read produces no allocation.

The denominator sums the top editable Maximum Stocks strictly positive scores.
Only those stocks receive weights; ties use canonical exchange:symbol order.
Weight is `MIN(score × (1 − cash/100) / denominator, normalisedMax/100)`, without
cap redistribution. Missing/zero denominator produces blank weights. Visibility
uses the current displayed Score, inclusive outer ranges, independently of the
ranking universe. Show all defaults on because the existing basket had no numeric
visibility filter; action eligibility and buy selection thresholds are separate.

Zerodha display stocks are `ROUND(weight × INR totalAssets / LTP, 0)` and amount
is stocks × LTP. IndMoney amount is `ROUND(weight × USD totalAssets, 0)` and stocks
are amount/LTP, allowing fractions. ROUND uses nearest integer with halves away
from zero. Total assets reuse selected portfolio value plus the same available
margin shown in Buy Basket. Missing funds remain unavailable, never inferred
from an inclusive wallet balance or treated as zero. Portfolio and quote source
timestamps remain separate. Popups expose contributing history, formulas, inputs
and intermediate values. No currency conversion or order placement occurs.


Basket review corrections: group checkboxes act only on visible selectable order
IDs; All Stocks retains its existing whole-basket semantics. Filtering itself does
not change selection, and hidden selected executable orders are disclosed. New
sizing displays use only a unique exact-venue positive broker last/market price
with its captured source timestamp, never purchase average, prior close or a
symbol-only lookup. An INDmoney snapshot without explicit venue cannot certify
share sizing; its USD amount calculation remains independent of LTP. Existing
executable pricing is unchanged. Reopening a basket clears the calculation
universe and snapshot before preparation; failed/cached-source preparation leaves
those calculations unavailable. Generation guards discard stale completions and
responses after dismissal.

## Workflow input lineage and final capture (workflow-final-v1)

The automated Rebalance handoff uses only its generated Swing output and jobs
explicitly selected in Select Inputs. An empty explicit selection never expands
into a market-close window or latest-run fallback. Technical uses the same rule.
A requested Next source that was not generated fails before another paid call.
Rebalance reuses its workflow portfolio snapshot and rejects a Threat report from
a different captured timestamp. Saved prompts identify each Swing run and job.
The Stock Flow header separately lists the actual saved Rebalance Swing inputs.

India holdings prompts include all records, settled and T1 units separately, and
use settled plus T1 for investment exposure. This does not authorize or increase
sellable order quantities. Historical saved prompts are never rewritten.
Technical attempts timestamped exact-venue broker quotes (at most 15 minutes old)
and rejects missing/ambiguous anchors. Opt-in worker validation requires every
listing exactly once and numeric trigger/invalidation prices within 25% of the
anchor. A different corporate-action price basis must be reconciled before a new
scan; no automatic scale correction or invented setup is applied.
A confirmed HTTP 403 Kite market-data PermissionException instead uses the existing
internet-research prompt, with TECHNICAL_PRICE_MODE_V1 recorded in the saved prompt.
No broker anchors are emitted in this mode and researched prices are not described
as broker-verified. Authentication/network errors and invalid returned quotes still
fail the stage. Input lineage and frozen final calculation checks are unchanged.

Mixed successful/failed provider jobs record a partial stage even when an older
aggregate Run status says completed. Listing counts are parsed by table headers,
not fixed column positions, and are no longer divided by an arbitrary target.
Output contract v2 sets model/run/time identity from runtime metadata while
retaining the original cells in normalization provenance.

Before Final Actionables completion, the exact final rows, excluded non-buy
listings, formula, per-row inputs, source run IDs and response hashes are frozen
in the existing durable stage summary as `frozen_final`. The backend verifies
owned terminal source revisions and technical workflow identity. Its first
terminal summary wins on retry; current-formula previews never rewrite it.
The workflow audit page exposes this saved snapshot. Old runs without a snapshot
remain explicitly unavailable; this release does not backfill historical scores.

## Missing Rebalance cells (output v3 / score matrix v2)

Rebalance preserves rows with unavailable non-identity fields as `-`; missing
numbers do not become zero. Named missing fields and explicit placeholders are
accepted with warnings; conflicting quantities, invalid numeric values, duplicate
identities and missing exchange/symbol still fail validation. Canonical irregular-width
rows with the first 17 typed fields present retain those fields. Because omitted
rationale cells cannot be located reliably, their entire uncertain suffix is
preserved in `Unaligned source cells (not scored)` and rationale fields become
`-`. Rows shorter than the typed prefix and tables with ambiguous headers are still rejected.
Over-wide rationale suffixes are preserved as unscored source cells too; typed
prefix validation must still pass.

Frontend weighted scores and new recommendation audit calculations exclude missing
samples from averages and missing components from numerator/denominator. Explicit
zero remains a valid observation. Formula overrides remove unavailable weights;
the editor operates on its displayed effective denominator. New calculations carry
`missing-score-exclusion-v2`; final matrix captures include `calculationPolicy: missing-score-exclusion-v2`
while retaining the compatible `score-matrix-v1` envelope.
Existing immutable history and terminal job statuses are not rewritten.

## Partial LLM usage classification

Accepted Rebalance outputs with missing or unaligned values finish as `partial`,
with a partial-use notice and `deterministic_output.usage_status`. Completed counts
include terminal attempts; Passed, Partial and Failed are separate counts in stage
tiles and saved summaries (`partial_llms`). History APIs expose an additive
`partial_provider_count`. Partial notices are amber and do not open failure dialogs.

Legacy invalid-contract failures are recovered only when the current normalizer
can validate the complete output against the saved holdings and input identities.
Job response DTOs expose canonical partial output; ORM jobs, original errors and
frozen workflow snapshots are unchanged. Original failure details remain under
`partial_recovery` metadata. Stage read summaries use the projected counts. Genuine
provider failures, contradictions and unparseable outputs remain failed.

### Usable partial sources in basket history

Basket display history accepts a finite saved stock score from a completed or
partial run. The additive `eligible` flag is distinct from `completed`; partial
runs retain their actual status. Current basket calculations also accept partial
source runs, retain the server-observed timestamp and exact market/venue checks,
and suppress overlapping saved observations so each source contributes once.
Failed/pending sources, invalid scores and unknown identities remain excluded.
Immutable audit fallbacks still require their original complete formula evidence.

The stock popup merges retained recent run reconstructions into the summary-source
table, ordered newest first, without writing history. An original saved summary
wins over its reconstruction; gap records do not hide usable retained output.
Reconstructed scores have a separate column and are never relabelled as original
recorded scores or substituted into the saved-score average. Historic rows without
an original saved overall score cannot retroactively provide one.

### Stock Flow listing coverage and saved Swing sources

Stock Flow retains every exchange/symbol from the Rebalance universe in Final Actionables. Formula decisions retain their existing eligibility rules. Listings excluded from that calculation remain visible as No trade (all available model actions are Hold) or Not actionable, with recorded reasons and a missing score. Display-only rows never become basket orders or allocations. Counts distinguish formula decisions from retained non-executable coverage, and venues remain separate.

The Swing tile groups the exact selected job responses embedded in the saved Rebalance prompt by Swing run, with the saved Created timestamp and newest run first. This includes historical inputs outside the recent-run fetch window without substituting newer responses or unselected jobs. Historical prompts, outputs, and frozen final artifacts are unchanged.

### All analysed listings receive their calculated scores

Final Actionables and the basket allocation universe now retain zero-position Hold/non-buy decisions and calculate their scores through the same score matrix as the Actionables layout. Scores are not hard-coded or replaced with missing placeholders merely because no trade was proposed. The basket separately excludes explicit all-model zero-position non-buy decisions from executable orders, while displaying them in the full allocation universe. Missing-analysis-only rows still do not acquire invented scores. ZerodhaStocks and Zerodha Amount cells omit the inline Estimate suffix; price-source information remains available in their tooltip and calculation popup.

### Basket target versus current allocation

Final Weight is now labelled Target Weight. The India basket adds Current Weight, Difference, and Action New. Current Weight uses each exact exchange/symbol holding’s settled plus T1 quantity times its saved LTP, divided by the sum of those holding values plus available margin. Non-held listings are zero only with a complete valid portfolio snapshot. Missing values or a non-positive denominator remain unavailable. The same T1-inclusive asset base is used for India display sizing.

Difference is target minus current weight in percentage points, coloured green/red by sign. Known scores outside the positive-score allocation set have target zero; missing scores never imply zero. Action New prioritises Sell All for held stocks with zero target, otherwise Buy New/Add More for positive differences, Trim for negative differences, and Hold for equality. This comparison is display-only and does not change existing order eligibility, selections, quantities, or historical artifacts.

### Display action sizing in the India basket

Action Zerodha Stocks and Action Zerodha Amount appear before the renamed Target
Zerodha Stocks/Amount. These are display calculations, separate from executable
Units, Amount, selections and broker payloads. Signed shares use (current portfolio
value + available margin) × (target weight − current weight as a fraction) / genuine
Upstox LTP, rounded to nearest whole share with halves away from zero. Sells are
capped at floor of the known exact-venue holdings. Zero target explicitly displays
all known holdings as a negative Sell All quantity, retaining a fractional display
holding total; it does not assert sellability. Amount is signed shares × Upstox LTP.
Missing Upstox price/provenance/time never falls back to Kite or a limit estimate;
a known zero-target quantity can still display while its amount is unavailable.
The stacked calculation view records the inputs, source/as-of, raw result and
rounding/cap. No stored audit snapshot, order sizing formula or historical artifact
is changed. Requested explanatory banners are removed without changing their
underlying market-access, score-selection, funding-buffer or execution safeguards.

### Offline basket checklist acceptance and tab-session column visibility

`npm run test:basket-offline` bundles the actual display hooks, portfolio parameter
controls, column picker and stacked calculation components with the production
preference wrapper into an isolated component fixture. It uses a dummy user,
fixed holdings/history/prices, a loopback-only fixture API and browser routing
that blocks external requests. This is offline component/browser evidence, not
production acceptance or a live-provider quote test. The surrounding basket shell
and executable sentinel are fixtures; existing order-handler and payload tests
remain the evidence for executable behavior.

Checks cover settled plus T1 portfolio value with margin added once, positive-only
top-N and deterministic ties, all three percentage steppers with 0/100 boundaries,
stacked Action/Target summary/details/close behavior, trim and zero-target
all-holdings quantities, and unavailable Upstox amount without a genuine fixture
price. Counters assert one fixture quote read per open/reload and none from local
control edits. Full page reload previously lost hidden columns; visibility now
uses tab-session storage scoped by authenticated user, broker and market. Storage
failures/corrupt entries fall back to usable in-memory defaults. No credential,
portfolio value or order data is written to these preferences; no backend schema,
order formula, frozen audit snapshot or executable payload is changed.

### Basket layout and Action New presentation

The India basket groups executable and display-only rows by calculated Action New,
independently of original Action or Side. Rows without an available derived action
stay in an Unavailable section. Moving a display-only row into a sell group never
makes it selectable. Group toggles operate on the current group's explicit guarded
order IDs, retaining hidden selections.

Units now displays the exact signed Action Zerodha Stocks value and opens that
same calculation. It does not silently rewrite executable order drafts or sides.
The basket submit controls fail closed if any selected row's displayed action
quantity/side differs from its executable draft; the reason is visible. Existing
whole-share, price, score, broker and recovery guards remain. This is a UI
consistency guard, not a new backend execution or sizing algorithm. Zero Target
Weight makes both Target Stocks and Target Amount zero even with known holdings
and no price; current holdings and sell-all Action quantities remain distinct.
Action/Target Amount presentation rounds to nearest integer (halves away from
zero), while formulas and detail values retain precision. After sales retains the
computed margin + selected sells − funding buffer amount.

Column configuration v2 stores canonical IDs, order, hidden IDs and display names
within the existing authenticated owner/broker/market tab-session scope. V1 hidden
preferences migrate. Native drag/drop, move buttons/Alt+arrow keyboard controls,
and right-click/keyboard context rename work without changing calculation IDs.
Rename cancellation/empty text never changes a name. Reordering transforms every
header/body cell together, retains selection controls and keeps the trailing
column-menu control reachable. Offline browser fixtures validate these controls
with blocked external requests; they are not production quote/order acceptance.

### Editable full-universe Market drafts

This supersedes the earlier read-only Units mirror and display-only selection UI.
Every captured India listing is visible and selectable, independently of score
ranges, Buy Threshold, validity or original executable status. Top-N/Target Weight
allocation math is retained. No automatic Buy Threshold selection remains in the
basket, and the obsolete threshold/range tile and selected/display-only count
copy are removed. Column identity/order/name persistence is unchanged.

Each row creates a draft from the absolute Action quantity suggestion. User whole
share steps are retained in component state through ordinary rerenders, allocation
updates and popup open/close; a fresh basket/snapshot scope begins a new draft.
Sell direction comes from Action New and is displayed with a red Units container;
buys are green, Hold/unknown is neutral. The Action popup distinguishes the signed
suggestion, positive edited Units, manual delta and edited amount. Amount always
uses current draft Units × genuine Upstox LTP; missing prices are unavailable,
including for zero Units, and no Limit/Kite estimate is substituted. Every India
row displays Market; Market has no limit-price field. Clickable numeric details
use hover/focus styling instead of dotted underlines.

Selection is not execution eligibility. The complete reviewed draft list reaches
the submission boundary; missing selected IDs are errors rather than silently
omitted rows. Both UI and submission guards report row-specific invalid/zero or
fractional quantities, missing/stale/future Upstox trade timestamps, unsupported
venues, Action/side mismatch, unknown/insufficient holdings and one-share Trim
review. Actual Market submission additionally requires regular market hours,
direct broker entitlement, existing whole-share review, account/broker validation,
and the existing explicit confirmation. Market drafts never silently fall back
to LIMIT trays. No broker API, credential, server validation or frozen historical
artifact is altered. Offline tests stop before any order or provider operation.

## Saved-output access (AUTO-OUTPUT-ACCESS)

Stage output dialogs render authenticated saved data directly. Console pages retain
`frame-ancestors 'none'`; they must never be embedded in a stage-output iframe.
Threats & Guardrails reads the selected portfolio's existing latest-analysis GET,
shows its saved job ID, provider/model, status and updated/created timestamp, and
renders saved Markdown as escaped text (structured reports fall back to JSON).
Sync reads the existing portfolio overview and shows only its latest saved snapshot.
A successful null result is explicitly empty; request and saved-job failures remain
errors with a retry. Retry reads saved data and never starts a workflow or provider.
The ordinary stage-page link opens in a separate tab with `noopener noreferrer`.

Each opening/retry invalidates earlier requests; closing also invalidates pending
responses. Historical run openings and retries retain the requested run ID and
portfolio/stage filters. The dialog supports Escape, keyboard focus cycling,
background inertness and focus restoration. Offline browser acceptance is available
with `node frontend/scripts/saved-output-offline-playwright.mjs`; it uses fixtures
and blocks external network requests.

## Per-run notification and export opt-out (REBALANCE-WORKFLOW-F08)

New workflow reservations accept `side_effect_policy` with exactly
`{"version": 1, "mode": "analysis_only"}` (or `existing_preferences`). The
nullable policy is frozen on the workflow, returned in reservation/history APIs,
and never changed by stage summaries or browser retries. Omission and historical
NULL retain existing normal-mode preferences. No stored user settings are changed.

The run checkbox suppresses notification outbox creation for every stage and
completion, disables automatic child-run export before provider/profile lookup,
and blocks both job/run Sheets workers before credential handling, including
repeated queued requests. Recovery containment remains independently effective.
The opt-out covers notifications and Sheets exports; existing analysis, portfolio
sync, broker permissions, order safeguards and costs retain their own contracts.
The browser refuses to start an opted-out workflow unless reservation confirms
the exact versioned policy, including during a mixed-version rollout. The checkbox
resets for a subsequent run; history retains the saved policy after interruption.

Deployment requires migration `audit7_run_policy_001` before the backend rollout;
no historical rows are backfilled. Local verification does not apply migrations
or establish live delivery/export acceptance. Offline component acceptance:
`cd frontend && node scripts/rebalance-policy-offline-playwright.mjs`.

Migration tests record upgrade/rollback operations and compile the PostgreSQL
column declaration offline; they do not prove a live database upgrade. Rollback
removes the saved policy, so production rollback requires stopping opted-out
workflows and their queued exports before downgrading.

### Zerodha whole-run INR spending limit

The optional `max_cost_inr` on workflow reservation accepts a nonnegative INR amount with at most two decimal places. A blank limit preserves the existing uncapped behavior. A zero limit allows saved-only work and operations with a verified zero ceiling. Swing preflight checks the selected first requests, including repeated selections, before reserving a workflow. The API checks the remaining shared budget again before queuing model jobs. The reservation and history APIs return both the original limit and the remaining authorizable headroom. A continuation can provide `budget_parent_sequence` to share the original ledger, including its earlier reservations.

Each provider attempt or search in a capped workflow requires an unexpired all-inclusive contractual price ceiling for that exact operation. API and worker setting `ZERODHA_RUN_CHARGE_CEILINGS` is a JSON object keyed by `provider:model:operation` (use `-` for a search without a model). Each entry contains a nonnegative integer `max_paise`, an offset-aware ISO timestamp `valid_until`, and an opaque `contract_ref`. Supply only bounds verified for the actual provider account and configured adapter, including all billable input, output, cache/reasoning, exchange conversion, tax, and any hosted tool charges. A token estimate, previous invoice, or Pairwise planning budget is insufficient. The default object is empty and unpriced calls fail closed. No account price agreement or spend allowance is created by deployment.

At the provider boundary the worker locks the root budget, verifies the remaining balance and inserts an attempt-specific receipt in the existing internal workflow-stage ledger. Both the balance change and receipt commit before transport. Concurrent stages, continuation workflows, format repairs, and retries all draw on that same balance. A dispatch with an ambiguous outcome retains its full reservation. Even a successful call retains its worst-case liability until verified billing reconciliation exists; displayed headroom is therefore conservative. The recorded liability is separate from estimated and invoiced spend.

### Anti-churning and historical analytics — live acceptance (both markets)

* An opted-in independent Threats review with no verified contractual request
  ceiling shows **admission blocked** and its exact reason after a reload, not
  an unexplained `not requested`. A status GET does not dispatch, reserve,
  change a preference or create an attempt. Manual and scheduled admissions
  perform the same preflight; a real attempt must still pass all transport and
  whole-run spending guards. Do not supply guessed price ceilings or weaken the
  ₹5 policy to make a live test pass.
* The guarded basket distinguishes a missing session, older market session,
  newer fills, absent reconciliation, and reconciliation for a different
  snapshot. Reconciled quantities do not establish current valuation. Missing
  evidence must keep the same trade eligibility as before; no orders are placed
  during acceptance. On slow history/quote loading, raw proposals are pending,
  not a confirmed zero. Reconcile engine review totals against allocation rows;
  separately disclose each additional guarded listing, exact decision and reason
  without creating an extra executable row.
* Strategy Performance and anti-churning review are bounded, read-only archive
  reports with a 45s attempt and 50s total proxy budget inside their 60s browser
  deadlines. They each have separate per-market read circuits; neither opens
  the normal scorecard polling circuit. Ordinary reads and mutations keep their
  existing deadlines. Reproduce refresh failures and record exact route, status,
  proxy budget, correlation ID and observed server outcome. Upstream 5xx must
  appear in server failure logs, not as success. Never log query values or
  credentials in the browser's correlation receipt.
* Compare the 30-session FIFO diagnostic to broker fills and record uncertain
  fragments rather than treating them as zero. Threshold calibration requires
  point-in-time score/risk/price coverage, verified actual costs, missing-data
  exclusions and an untouched out-of-sample period. Report gross FIFO and
  illustrative cost sensitivity separately from counterfactual net performance;
  do not claim an optimal threshold without sufficient measured evidence.
* Verify India basket chart-review's saved technical calendar lookup against a
  real PostgreSQL timestamp-without-timezone column. Bind naive UTC only at
  the database boundary; preserve the original aware final/capture cutoff for
  market logic. The US path does not perform this India calendar lookup.
* Analysis-only recovery permits exactly POST
  `/runs/auto-rebalance-history/{india|indmoney_us}/{positive sequence}/events`
  for authenticated, owner-scoped browser observations. Verify missing auth
  returns 401, another owner's or unknown run returns 404, invalid payloads
  return 422, and a valid legacy observation returns a bodyless 204. Opt-in
  `?receipt=true` returns HTTP 200 only after commit, with the exact observation
  UUID, market and sequence, and `saved: true`. Both responses are private,
  no-store. Retrying an observation UUID
  must leave the first receipt unchanged; no workflow state, provider dispatch,
  or broker operation may change. Adjacent POST paths, noncanonical sequence
  numbers, and PUT/DELETE remain blocked; existing policy is otherwise unchanged.
  In production, open both saved basket previews and verify new browser.basket
  receipts in their respective event ledgers, not merely absence of HTTP 503.
  Test through the real browser-facing BFF as well: a successful upstream 204
  must be returned as a null-body 204, not an empty ArrayBuffer converted to a
  false 502. Also cover HEAD, 205, 304, ordinary JSON, and actual 422/503 errors;
  the mutation must not be automatically replayed after a successful response.
  The browser reporter requests and validates the opt-in JSON receipt. Verify
  exact matching receipts produce no false unconfirmed warning, while 422/503,
  missing/malformed receipts, mismatched identity and unexpected bodyless
  responses warn with a bounded failure category. Do not replay after an
  ambiguous response. Stale owners do not post, and ordinary JSON callers
  still reject an unexpected bodyless response.

### Shared gateway recovery after production restarts

* Incident 21 Dec 2026, 12:16–12:18 IST: backend-only release #2613 began
  after full-stack #2612 was healthy. Redacted host evidence confirmed
  19 Nginx connection refusals, 20 public HTTP 502 and 35 public HTTP 504
  responses; all 55 proxy failure durations were below 1s, and 12/12
  browser correlation IDs matched. Existing open-circuit skips were
  reproduced locally with zero attempts and zero elapsed time.
* Distinguish a truly exhausted deadline (504) from all candidates
  skipped by open circuits (explicit 503 BACKEND_RECONNECTING and
  Retry-After). Fast read gateway failures (502 / network TypeError
  within 1s) use a two-second recovery interval; provider throttling,
  actual timeouts, mixed failures, and other upstream failures retain
  the long cooldown. Maintain per-origin and per-scope concurrency,
  exactly one half-open probe and the original request deadline.
* Only GET and HEAD may wait once for a short recovery interval inside
  the remaining deadline. Never wait/replay mutations, and never bypass
  application containment, authenticated ownership or the refresh boundary.
  Verify the real BFF response, failure log classification, cancellation,
  mixed cooldowns, and both market workflows after release.
* Single-host backend service restarts can still interrupt requests.
  Do not claim zero downtime from local readiness or deployment smoke
  checks alone; verify public readiness, the actual saved workflows and
  a bounded post-release observation interval, and retain any new errors.

### Anti-churning calibration and saved-run recovery acceptance

* Reconcile every historical sale fill exclusively into fully verified or
  uncertain. Unmatched quantities, ambiguous same-day side sequencing or an
  unprovable calendar age exclude the whole fill from the diagnostic, not just
  its unmatched remainder. Compare 5, 10, 15 and 20 completed-session holding
  thresholds on exactly the same verified cohort. The current ten-session
  policy is not calibrated or changed by these descriptive results. Do not
  infer avoided losses, actual broker fees or alternative performance from
  realized FIFO P&L; an independent point-in-time and forward-price evidence
  set with verified execution costs and held-out validation is necessary.
* India saved-run recovery may reuse validated owner-scoped private action
  receipts for the exact requested calendar window. It may not borrow another
  owner's receipt or change the original run's decision cutoff; a missing
  source must remain a gap. Recheck required inputs, new revision lineage and
  downstream score coverage without initiating new AI scans. On 21 Dec 2026,
  run #340 recovered from revision #2834 to #2848, displaying 91/91 required
  listings (previously 39/91). Optional source blanks are not zero values.
* US manual paste: leave the session empty if the actual broker price session
  cannot be verified. The exchange-date suggestion is not source verification;
  show the analysis-only warning before saving. An empty session must keep
  trade eligibility blocked. Do not rewrite an earlier capture from the paste
  timestamp.
* Retain both Audit 9 real-handler fixture suites in the frontend release gate
  alongside the current Bullpen/session suites. Use actual shared error types
  in the test harness; do not weaken the authentication assertions to mask
  import changes. Verify the malformed, expired, chunked and valid cookie
  cases, and the previously recorded synthetic security-policy evidence.
* When a historical INDmoney paste lacks a confirmed session, use its source-linked
  session revision on the existing authenticated portfolio save route. Validate
  owner, exact raw text, original timestamp/calendar, and absence of new trades;
  copy frozen values instead of reparsing or rounding time. Keep original row,
  persist the source ID in the attestation note, and deduplicate repeated
  confirmations under the source-row lock. Longitudinal reads select the
  newer revision at the identical full-precision captured_at; do not override
  later actual captures or rewrite the frozen run. Cross-owner, invalid session
  and mixed capture/trade requests must fail without a new record.

### 2026-12-21: bounded release-capacity receipt, verified India venue lineage and archive outcomes

- Production releases continue using the existing exact-main-SHA GitHub OIDC and
  allowlisted SSM document, without adding SSH rules, IAM access, a diagnostic
  shell endpoint, or another host. Before stopping the existing backend, the
  release captures a fixed numeric/enum report (CPU, memory, swap, disk, load,
  specific service resource/state/pre-start presence, recognized Nginx upstream
  counts, and local readiness status). Raw Nginx configuration, unit command
  contents, environment values, account identifiers and private logs are never
  uploaded. The runner validates the exact schema, accepts only one receipt,
  and writes the redacted JSON beside the existing deployment timings. Null or
  missing data is explicitly unavailable, never inferred. A capacity snapshot
  is not itself a safe dual-slot promotion or zero-downtime proof.
- OG guard evidence for India maps a pinned canonical researched listing to a
  single current execution holding only when its verified ISIN, frozen
  listing_aliases and venue_listings agree and there are no conflicting rows or
  split holdings. The canonical final is retained in history. The review
  displays one execution-keyed guarded row, links score/history to the canonical
  listing, uses only execution-venue charts, and never transfers the canonical
  trade-eligible flag. Ambiguous or absent evidence still requires review.
  Unheld candidates can reconcile exact FIFO history using the verified pinned
  instrument ISIN, not ticker equivalence. US uses its existing unique-symbol
  venue checks. Historical quantity/cost disagreements remain visible.
- Strategy Analytics additionally evaluates **complete** retrospective windows
  from the durable public market archive against the cohort's pinned instrument
  identity. India requires same-venue raw bars and verified corporate-action
  receipts covering the full outcome window, observed on/after its exit close.
  US requires one homogeneous split-adjusted capture for each instrument and
  benchmark. Each window uses the full verified regular-session calendar;
  missing prices, reused tickers, ambiguous identities, partial horizons and
  mixed captures are excluded. No newly recovered prices enter the frozen score
  or decision. Existing version-2 packet outcomes are kept separate per window.
  This is a gross recommendation outcome diagnostic, not after-cost
  counterfactual portfolio performance or threshold calibration. Record new
  measurable/unknown counts and status for both markets before changing policy.

### Recovery deployment read continuity (India and INDmoney US)

The contained production release must preserve the existing analysis-only policy.
A one-time full-stack bootstrap binds an internal Nginx gateway on
`127.0.0.1:8010` and points both the existing frontend service and public API
upstream at it. The canonical backend remains `127.0.0.1:8000`. No external
listener, new AWS resources, new credentials or financial consumers are permitted.
The initial bootstrap still uses the existing service restart; a subsequent
backend-only release must prove the handoff.

Subsequent backend promotions use an exact, digest-verified previous source
artifact on an isolated, short-lived `127.0.0.1:8001` deployment read bridge.
The bridge runs in recovery mode, with scheduler loops and prompt seeding
disabled, authenticated reads and session/preview operations supported, and
other writes returning an explicit retryable handoff status. It must reach
readiness and authentication checks for both markets, meet live capacity
thresholds, route the gateway successfully and drain canonical HTTP connections
before canonical services stop. The existing financial-consumer guard and
source rollback remain mandatory. Failed bridge admission must not stop the
canonical backend. Failed canonical promotion must retain the bridge through
the rollback, restoring the route only after the previous canonical backend
is ready. Stop the bridge only after the canonical gateway is verified and
bridge connections drain. Any retained bridge or route mismatch blocks a
subsequent promotion rather than overwriting evidence.

Acceptance requires a bootstrap release and a second actual backend-only
promotion with start/canonical/verify/stop receipts, public gateway health
samples during deployment, authenticated India and US dashboard and basket
reads after refresh, and unchanged broker/order protection. Bootstrap and
frontend service restarts are not claimed uninterrupted; isolated read
continuity does not guarantee mutation availability or uninterrupted in-flight
worker tasks. Failed samples, insufficient capacity or missing receipts remain
open audit findings. Do not delete older artifacts to make capacity pass.

### Historical cross-partition receipts and frontend release diagnostics

- A completed India historical outcome spanning multiple 30-calendar-day action partitions must require each contributing receipt to be observed after the outcome exit close. Refresh older partitions against the latest completed venue session, with the existing bounded request and market rotation; never interpret a missing source as an empty corporate-action list. Select the latest receipt per exact identity/range/source as of the requested evidence cutoff to bound read amplification, retain every immutable version, and verify that earlier as-of queries still see the correct older receipts. Test both cross-partition recovery and repeat-run skip. US adjusted capture selection stays unchanged.
- Failed release timing rows describe attempts, not completed phases. The allowlisted diagnostic must distinguish frontend bridge admission, readiness, memory, routing, fingerprint, and rollback without emitting raw logs. A successful rollback is not a successful candidate deployment. Verify both market views after the exact released build is confirmed.
- The India Bottom Fishing preview calculation must preserve its selected row and field across rapid native dialog close/reopen, including the zero-quantity keyboard path; queued close events must not clear a newer open dialog. A synthetic offline regression must prove the new selection persists after the old close event. This changes no quantities or execution eligibility.

### Rule-based screener duration and status consistency (India and INDmoney US)

* Trend & Pullback, Tight Base, Base & Reclaim and CSV must show a live HH:MM:SS timer whenever their status is Running, including US daily-price retry waits and India fresh capture/chart validation. Use the same effective attempt state as the status icon and the server-persisted start time, never the tab open time or a previous run's duration. A truly queued, not-yet-running stage has no elapsed scan duration.
* The counter must increase every second without waiting for API polling, survive reload with the same receipt, never restart at a retry or an intermediate capture, and freeze at the recorded end on completion or failure. Missing/invalid live start evidence is explicit (Awaiting start time), not guessed. Verify the same rules for custom/native rule screener tiles and rule scorecards where a per-attempt timestamp is available; never borrow standalone evidence for an active workflow.
* Regression gate: `frontend/tests/rule-screener-duration-browser.test.mjs` mounts the actual market tiles with deterministic receipts for running, queued recovery, reload, fresh capture and chart recovery, missing/invalid timestamps, completion and failure. CI executes it in the Audit7 offline browser checks. Live acceptance: on both market dashboards observe two successive timer values, reload, and confirm that an active receipt keeps counting while a terminal receipt remains fixed. A missing live start or stalled timer is an audit finding, not a successful scan.

## Stage 2 rule screener performance and freshness acceptance

Compare all three OG scans per market on the same frozen query, exact listing
identities and session/cutoff. Record request-to-capture, chart verification,
archive read/write time, retries, unresolved listings, candidate counts and
33-input coverage. India must retain a separately requested fresh Screener.in
snapshot for every selected scan; archive reuse is only for compatible chart
observations, never a previously published scan result. Separate the external
scheduler capture interval from local chart preparation when identifying delay.

US wide public-bar archive reads use bounded partitions and retain successful
reads; independent bounded write transactions preserve successful partitions.
A provider response does not establish archive readiness: unconfirmed write
partitions are rechecked by closing preparation. Commit public evidence before
secondary provider calls, and keep usual retry delays for errors, rate limits,
no progress or first attempts; successive successful sweeps halving the
unresolved set may retry sooner without increasing the maximum attempt count.
Do not copy private Alpaca
observations into the public archive. Do not combine incompatible adjusted-price
or volume bases, reduce universes or parameters, skip session verification, or
treat an error as zero unresolved listings. Pending and resolved counts reflect
the last completed attempt, not an inferred real-time count. For PostgreSQL the
shared India/US latest-vintage query uses DISTINCT ON with the original stable
tie-break and observation cutoff; SQLite retains equivalent window ranking.

Regression: `test_rule_archive_io.py`, `test_market_archive.py`,
`test_us_og_rule_capture.py`, `test_stage2_screener_library.py` and the rule-screener
browser fixture. Compare warm and cold real runs without paid additional AI work
or live orders. Targets (not acceptance claims): prepared data 15–30s, cold data
1–2min; report external source and scheduler delays separately. Release must
not claim these timings until observed in production with matching coverage.

US recovery should use the already frozen, server-verified Nasdaq/SEC listing
roster for eligible Alpaca batch symbols rather than re-fetching the directory
on every fallback. Reject ambiguous symbols, non-simple vendor share classes,
wrong MIC, mismatched SEC identity, conflicting configured mappings and other
owners. Only the existing authorized market-data endpoints are used.

### US rule-only workflow refresh acceptance

A same-tab refresh during a native US rule-only capture must resume the exact
reserved sequence and frozen selected screener IDs, without starting a new
capture, broker sync, paid LLM, merge, scorecard or actionables. The
owner/market-scoped checkpoint is eligible only for the three native rule
playbooks with no other stages. Non-rule-only US workflows keep the existing
interruption safeguards. Verify the completed capture and terminal parent
history after refresh, not just the saved tiles. Regression coverage:
`frontend/tests/india-workflow-checkpoint.test.mjs` and
`frontend/tests/rebalance-stage-inputs.test.mjs`.

### Stage 2 rule screener candidate coverage (India and US)

Acceptance contract: each chart-verified playbook reports a desired minimum of
10 and a preferred target of 25, but a genuine shortfall must remain visible.
Strict matches take precedence; relaxed matches must pass the same versioned
setup gates and the applicable built-in broader query envelope. Explicit fallback queries belong
to the account and market and are frozen with the strict query at dispatch.
Legacy custom queries must never be silently widened. Review-only chart matches
are separate evidence, not merge rows, scorecard admissions, or trade signals.
Older captures retain their original selection and counts.

* US capitalization recovery must match the frozen instrument and SEC identity
  and retain the original decision-date bounds, even if the symbol leaves the
  current top-500 ranking. Refresh an affected venue's directory at most once per
  run; never label a live directory with a historical decision date.
* The optional US expansion policy progresses 500 -> 1,000 -> 2,000 with frozen
  reserve membership, after clean recovery and only for a minimum-target
  shortfall. It remains disabled unless
  `CREDX_US_RULE_EXPANSION_VALIDATED=1` is set by an authorized operator after
  point-in-time out-of-sample, after-cost comparisons and provider/spend capacity
  checks. No retries on provider throttling solely to fill a quota.
* India keeps its existing Screener.in discovery and chart-recovery pipeline.
  A customized explicit relaxed query freezes a union source envelope and
  evaluates strict and relaxed separately before merge. No missing datum may
  qualify by default.
* Audit each of the six scans for strict/relaxed counts, minimum and preferred
  shortfalls, unresolved listings, session age, evidence and review-only
  exclusions. Cross-check merge provenance, scorecard thresholds, final
  preview (no order placement), and persistence after refresh. Report actual
  after-cost outcomes and coverage, not merely a larger candidate count.
* Regression suite: `test_us_og_rule_capture.py`,
  `test_stage2_screener_library.py`, `test_og_setup_gate.py`,
  `test_dashboard_distributions.py`; check the shared UI types and tile/detail
  tests. A green release alone does not establish live acceptance.

### Portfolio sync diagnostic and consolidated-volume recovery (2026-12-23)

See [frozen acceptance list](audits/og-screening-coverage-acceptance.md).
For an INDmoney partial sync, both new receipts and read-time legacy recovery
must identify the exact account-owned capture timestamp; never use the latest
snapshot to explain older workflow evidence or disambiguate duplicate timestamps
without evidence. Show the source's actual reconciliation reasons; keep partial
status for a true discrepancy even if all holdings were parsed. India retains
its existing completed-snapshot rules. The partial warning must persist after
reload and must not silently certify amounts from an inconsistent paste.

Rule-input recovery must prefer consolidated volume on equally complete close
windows. IEX-only or missing-volume windows still need a bounded full-market
attempt even when every close exists. Do not splice bars across price/volume
bases or promote IEX volume into chart or liquidity tests. Keep provider and
dated capitalization failures visible, preserving the last verified observation.
At freeze, a bounded lookup of earlier completed same-owner receipts for the
same completed close may recover dated cap for the exact listing; future,
ambiguous or differently dated evidence never qualifies.
Expansion remains conditional on after-cost holdout and provider capacity.

For valuation-only partial INDmoney snapshots, verify full reported and parsed
counts and distinct, finite-quantity holdings before allowing research. Pin
the warning on the revision, withhold unreconciled cash and position exposure,
and require a reconciled snapshot for any sizing or action signal. Exercise
both legacy and deterministic final modes, malformed/duplicate quantities,
unknown warnings, and parsed-snapshot behavior. Run 181 is the regression
case: 25 positions, zero on all three rules, downstream merge failure.


### Independent protective-exit acceptance (2026-12-24)

See [frozen protective-exit acceptance matrix](audits/protective-exit-acceptance.md).
A green workflow, a matching shortlist, and the old pre-open/closing-bar
monitor do not establish continuous protection. Reconcile the complete broker
snapshot roster separately from mapping and acquisition-lot coverage. For
each selected capture, account for every broker row; malformed, zero or
unverified quantities, unresolved/duplicate listings and collector capacity
must have explicit unverified coverage rows, never synthetic identities.
Re-check held and overnight coverage against the source count, both markets.
Existing review windows remain unchanged. The pure shadow math tests cover
Wilder ATR, tick/buffer bounds, monotonic levels, stale or wrong-identity
trades, equality and gap breaches. These are not evidence of an active
stop, a continuous live feed, an urgent email, or a completed calibration.
Keep independent protective-exit rule selection and paid admission inactive
until the frozen release gates are satisfied. Record separate production
read-back and build SHA, do not certify the Basket V1/V2 denominator fix
from the legacy risk monitor's coverage.

For US basket acquisition history (both V1/V2), use the complete broker roster
as denominator, not the successful live directory mappings. Allow the exact
saved Final Actionables identity to recover historical display only when
snapshot ID, capture time, unique listing/MIC/class identity and exact
quantity agree; do not grant quote readiness or trade permissions through this
fallback. A new or inconsistent snapshot, conflicting venue, missing identity
or trade-lot receipt remains a visible gap. Test 25 synthetic broker rows
with only four live mappings, including missing execution records, and compare
both served previews against the authenticated actual roster.

A merged listing with explicit origin `both` (held and contender) is an
existing holding, not a contender-only row. Regression: US #187, NYSE:ANET,
has a verified frozen identity plus existing broker buy and partial sells.
The 24/25 deployed result after the first foundation release exposed an
incorrect held-only origin predicate. Admit `holding` or `both` only; maintain
all unique identity, snapshot and exact quantity checks. Reject `contender`
and unknown roles even if quantity appears to match. Test a dual-role held
listing with two partial sales and assert full denominator, coverage and
unchanged quote/guard permissions; do not mark the release accepted until both
live basket versions report the same verified coverage.

## Independent Exit Scans coverage surfaces (review-only)

On both markets, compare /portfolio-exit-scans/{market} to the *latest saved* owner-scoped broker snapshot, not the latest selected rebalance. Verify exact listing + stable identity and capture binding, including mixed held/contender roles, and explicit unresolved rows. A historical completed-session support break is **not** a live protective-level breach; a verified historical issuer notice is **not** a completed threat assessment. No current quote, active level, threat score, urgent event count or scheduled timestamp may be synthesized while the producer is blocked. Test owner/capture isolation, exact identity mismatch, no notice versus no verified threat, current capture after an old run, and visible loading/errors. In both consoles open Exit Scans immediately before Others; verify Dashboard Notifications after Today's Market Review; verify both compact/full basket row types and Stage 3 blocked coverage tile. The mandatory risk column must remain visible despite saved hidden preferences and never change selectable trade IDs or payloads. Stored legacy evidence is auditable, not new incident history. Keep all live monitoring, delivery, paid analysis and new schedules inactive until the dedicated release gates are satisfied. These coverage surfaces alone do not pass the event lifecycle or independent monitoring acceptance tests.

Shadow setup output: verify each frozen parameter revision contains a separate full-universe protection proposal for CSV, Trend & Pullback, Tight Base, Base & Reclaim. Historical completed daily archives alone qualify; require 60 contiguous adjusted bars, volume, primary-source receipt/cutoff, exact identity and deterministic support bar. Reject old-capture or different-identity proposals. Test the decision candle cannot establish its own support or lower a prior reference; no proposed/active level until independent multiplier/tick-buffer calibration and original-entry-thesis review. Shadow receipt output must not affect score, rank, allocation, selected trade IDs, FIFO or execution. Missing chart inputs and bounded read failures produce Unverified, not a scorecard failure or fabricated stop. Confirm all merged listings remain accounted, including N/A and Unverified.

#### Technical Protection references in Final Actionables and Basket V1/V2

- In each market, record the served SHA, owner-scoped run, final, scoring input revision and four exact saved attempt IDs. Reconcile every displayed order row and every held, blocked or review-only row by exchange listing and ISIN or US security ID, MIC and share class. Use the original input cutoff, prices, support bar dates, currency, adjustment basis and bar revision. Repeat on a historical or provisional preview when available.
- Independently total each metric using the stored precision and divide by that metric's own verified contributor count. Test four contributors, differing partial counts, no applicable setup, missing archives, duplicate evidence, incompatible bar revisions, stale or future receipts, wrong exchanges, share classes, currencies and price bases. Confirm excluded sources explain why, dates remain tied to their sources, and zero valid contributors display Unavailable.
- For a recovered chart view, reconcile the single common recovery receipt ID, saved revision, original decision cutoff and later observation cutoff across the saved attempts. Exclude decision bars after the original cutoff and receipts after the research observation. If the recovered receipts are missing from a contributing attempt or conflict, verify the visible issue and the original saved reference cohort.
- Open each numeric cell and each unavailable reference with keyboard and touch. Verify all four source rows, exact formulas, saved evidence links and focus return. Test collapsed defaults, persistence on reload, numeric sorting with gaps last and horizontal scrolling on mobile and desktop. Compare the same rows, counts and calculation breakdowns in V1/V2 without changing the compact density or existing column preferences.
- Compare the separate active price/status and existing Risk Exit indicator with Exit Scans for the exact current capture. Verify preview selections, quantities, charges, cash, allocation and guard evidence before and after opening the group. Capture discrepancies and unavailable evidence as open items. Finish at the preview.


### Independent protective review runtime — additive ledger (technical follow-on)
See [protective runtime acceptance](audits/protective-exit-runtime.md) and [frozen protective matrix](audits/protective-exit-acceptance.md). Persisted review events and mail acceptance are separate from live risk coverage. Never treat an empty ledger, IEX-only above-level observation, nonqualified membership, or stopped producer as green. Validate both markets, owner scope, level history, first gap/equality, duplicate and conflicting trades, resolve/recovery rearm, SMTP pre-send retries versus ambiguous acceptance, event ID across both baskets and inbox, and the exact served SHA. No uncalibrated active stop, new paid calls, schedule activation or broker order is authorized.

### US OG shared listing directory resilience (2026-12-25)

For each saved US native rule capture, verify `directory_provenance`: policy,
requested/observed times, per-source attempt outcomes, digest, all three venue
coverage counts and exact roster size. Require a single complete validated
Nasdaq/SEC snapshot for the shared rules. With source failure, accept only a
checksum-validated coherent snapshot from the latest completed US session or
later and within four calendar days; do not change its source dates. No
trusted roster means a terminal shared error and downstream hold, not zero
qualified stocks. Validate live/cached/fallback/stale/corrupt/mixed-venue and
concurrent acquisition, preserve original failed evidence and check the
successor's complete listing reconciliation, scorecards and previews. See
[OG screening acceptance](audits/og-screening-coverage-acceptance.md) and
`test_us_rule_directory.py` in recurring PR checks. India sources and rules
remain unchanged.


### Basket buy-history snapshot and independent broker reconciliation regression gate

* In both INDmoney basket presentations, acquire historical buy-date/price/quantity/FIFO lots and purchase-time scores using the exact saved basket holdings snapshot ID and capture timestamp, never a newer live broker capture. An expired live listing directory must not invalidate acquisition-only recovery of unique, quantity-matched frozen identities on that same capture; contradictory venue, class or quantity remains unresolved. Do not apply recovered identity to quotes, guard admission, allocation or orders.
* Independently display current broker reconciliation only when the owner-scoped persisted receipt matches the displayed current capture ID, timestamp, complete broker denominator and checked time. Explicitly distinguish broker quantity/cost reconciliation from purchase score and screener attribution. A failed, blocked, or analysis-only workflow without an eligible saved basket has **not assessed** basket purchase coverage, not zero reconciled holdings; no manufactured row or purchase scores. A missing/stale/error receipt stays unavailable, never a successful current check.
* Regression acceptance: synthetic 25 holdings, four live verified mappings, 21 frozen identities; publish one basket, advance broker capture, fail a later workflow. Both V1/V2 must retain 25 genuine pinned FIFO histories and independent current ledger coverage, no cross-capture identities or orders. Also test missing fills/scores, partial receipt, wrong ID/time/count, receipt read error and page reload. Verify India existing ISIN/venue delivery and FIFO semantics unchanged. Live acceptance must separately record served SHA, current receipt with actual snapshot and reconciled totals, published basket coverage and timestamps, purchase-score count, failed-run message, both V1/V2 and India parity. Preserve unresolved cases in audit; no paid rerun or order submission.

## Portfolio top navigation regression criterion (both markets)

25 Dec 2026: the authenticated portfolio entrypoints displayed six tabs, but
the standalone Executed trades and Strategy Analytics routes mounted their
own content without the market navigation. The user reproduced India trades
and US analytics; the read-only browser independently confirmed both.

For every release affecting either portfolio console, verify the six
destinations from the actual India and US entrypoints
(`/console/zerodha#india-workflow` and `/console/indmoney-us#us-workflow`):
Rebalance, My broker Portfolio, Executed trades, Strategy Analytics, Exit
Scans and Others. Require exactly one market-specific top navigation row
with all six correct destinations, one active link (visual underline and
`aria-current="page"`), and Strategies/Add strategy only on Rebalance.
Click through the standalone trades/analytics pages and return to the
existing fragment views; direct visits, reload, browser back/forward,
keyboard activation, the existing CSV output and strategy deep links, and
both light/dark mobile and desktop must retain context. At narrow widths
the active link must be reachable in the contained navigation strip, without
page-level overflow or covering the content. At 320 CSS px, verify the entire
active Rebalance link fits alongside the Strategies controls even with wider
platform font metrics; do not weaken the geometry assertion. Keep the sidebar
and access controls, native fragment/query behavior, and broker/workflow
behavior unchanged.

Offline guard:
`CHROMIUM_PATH=/path/to/chromium node scripts/broker-portfolio-navigation-playwright.mjs`
(from frontend). It renders the actual root tab component, shared bar,
strategy menu and four standalone route entrypoints with inert saved-data
panels, using real native links, direct route visits and real browser history.
It does not establish production authentication, saved-data correctness or
deployment acceptance. No live writes, settings, scans, paid analysis or
broker actions may be used for the audit. Hold merge/deployment while any
rebalance is active unless a safe non-disruptive release window is independently
established, and verify the exact served build and repeat the navigation check
on authenticated production after release. This is an independent navigation
bug fix, not an exception to the separate mobile-only PR #1948 desktop freeze.
