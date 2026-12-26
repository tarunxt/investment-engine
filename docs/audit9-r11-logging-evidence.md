# A9-R11 — sensitive logging source fix and scope

Status: source logging defect established and patched; no production credential exposure established. Baseline: `8d25f34a33242adcaab092afdb07af7956f327bd`; review date 2026-11-01.

T01 source review establishes that `main.py` logged `settings.redis_url` verbatim. Credential-bearing configuration could therefore reach application console/file logs. This is a conditional source path, not evidence that configured credentials or historical logs contained secrets. Runtime settings and logs were not accessed.

Startup now reports database/Redis configuration booleans only. `core/redaction.py` adds final-output formatter redaction for URI userinfo, bearer/basic authorization and named secret fields; standard/detailed formatters cover console/application/worker handlers configured by `core/logging.py`. Sanitization happens after message interpolation and exception/stack rendering, preserving job IDs, status, error type, traceback location and non-sensitive endpoint diagnostics. Records are not mutated between handlers.

T02 synthetic verification: credential-bearing Redis/Postgres URLs, API-key query values, quoted secrets, authorization headers, formatted arguments and exception traceback text across two handlers. Startup AST guard prevents connection-value logging. Additional checks cover configured handler formatters and synthetic request hashing through the isolated metering hash function. Run `python -m unittest discover -s backend/tests -p test_privacy_redaction.py -v` without importing settings or connecting to services.

T03 review: `api_usage/metering.py` stores canonical SHA-256 request hashes rather than raw request bodies in attempt events; error storage uses exception class only; persistence failures log attempt IDs without DB exception parameters. Hashes remain potentially linkable and are not anonymization. Search error results and `jobs/failure_diagnostics.py` can retain exception/provider text; stored diagnostics, job response/context fields and original financial evidence are outside this logging-only patch. Existing job diagnostics regex is not a universal privacy guarantee.

Limits: patterns are defense in depth, not a detector for arbitrary financial or private text, bare unlabeled secrets, every cookie syntax, encoded blobs or structured extras rendered by custom sinks. Other Celery/third-party handlers, system journal configuration, direct prints and historical files are unverified. This does not erase past logs or provider data. Any broader persistence sanitization must be separately scoped to preserve useful diagnostics and original provenance. No live test, production log/settings read, credential rotation, retention modification or provider call occurred.

Acceptance remains partial overall: synthetic source controls pass; deployment and actual sink coverage require the existing coordinator's exact candidate checks and independent review. No entire finding is closed. Canonical remote task deduplication remains pending after a `Forbidden` lookup.

## Synthetic consumer/sink follow-up, 2026-11-02

Read-only Git remote reconciliation found PR1405 head and work/privacy-evidence-20261101 both at aa9de77bc992d8eeb909e9b47f5ef3ef662d5019, matching the starting local revision. PR draft/base/check status was not queried through the previously denied API route.

A new isolated test reproduced a final-output redaction gap: escaped quote characters inside a JSON credential value terminated the quoted-value regex early, exposing the remaining synthetic suffix. The smallest change makes quoted values consume escaped characters before recognizing their closing delimiter. Auth/session files, serializer contracts, settings, original financial evidence and retention are unchanged.

`python -m unittest discover -s backend/tests -p test_privacy_logging_consumers.py` failed before the fix. After the fix, `python -m unittest discover -s backend/tests -p 'test_privacy*.py' -v` passed all 8 tests. The added test passes synthetic telemetry/error/export-field text, fake credential-bearing Redis URLs and exception traces through an actual StreamHandler and temporary RotatingFileHandler. It checks absence of synthetic sensitive markers while retaining job/status/row-count, error type, traceback and endpoint diagnostics. Only pass/fail summaries were emitted during reproduction; no real secret, setting, log or account record was loaded.

These tests establish final rendered logging behavior only, not export serialization minimization or all consumer privacy. Historical logs, operational sink coverage, custom structured extras, arbitrary private text, retention/deletion, provider contract applicability, encryption and secret-store controls remain unverified unless separately evidenced. No production setting/header/access change, deployment, external send or native/runtime probe occurred. Integrator review and exact integrated-candidate checks remain required; no whole finding is closed.

## 26 December 2026 — rebalance run log acceptance extension (OPEN)

The pre-existing owned event table and provider attempt ledger are the
authoritative starting point, not a claim of complete end-to-end coverage.
Candidate adds safe chart recovery receipts and paginated run log search plus
explicit minimized export of up to 100 matching events. Existing legacy
events are not rewritten. A legacy event without a saved source receipt must
remain marked unavailable.

Required before promotion: exercise all four stages and independent periodic
Threat events separately for both markets; record exact trace/attempt IDs,
counts, revision links, timings, provider errors including recovered errors,
persistence outcomes, bounded stack locations, retries, fallback and
notification receipts. Verify authorized owner and roles, negative cross-owner
search/export, no credentials/raw payloads, and complete searchable coverage.
Storage must retain at least five terminal runs per market, all active and
open investigations, while preserving historical audit evidence. Measure
actual DB/TOAST/index and cache bytes at realistic retry rates; no additional
logging service. No automatic deletion of existing history. Production root
disk was observed at 96% used; retention and safe release are blocking gates,
not waived by unit tests. No extra cost or order execution authorized.

### 26 December 2026 — continued validation

Acceptance is frozen on draft PR #1968 (CX-C01 through CX-A01).
AWS SSM read-only measurement recorded 13,827 existing workflow events and
4,939,776 bytes total relation size (JSON uses EXTENDED storage). Seventeen
India and three US saved processing workflows had no event rows; queue records
without events are not proof of current worker execution. Cache-only cleanup
reclaimed 529,838,080 bytes, leaving 5,482,430,464 bytes available, about 95%
root utilization. All three checked app/recovery services remained active.
No storage tier, disk size, paid service or infrastructure access rule changed.
Another 1,504,376,488 bytes are duplicate immutable pack contents; no pack
mutation performed as of this evidence. Keep historical audit paths intact.

Candidate extends the existing event ledger, shared sanitized write/read/export
projection, bounded detail size and per-listing batch receipts; it adds linked
stage-2-triggered native Threat request/claim/checkpoint/publication and normal
workflow notification receipts. Independent periodic threats remain out of the
rebalance trace. The old history is unmodified. Four projection unit tests and
four chart receipt tests passed locally; full app integration, new four-stage
replay, independent monitoring coverage, worker restart/rollback, retention
rotation and live verification of the candidate remain open.

Authenticated baseline only: India #360 history shows completed but detailed
auditing returned "Unable to reach the backend API right now"; US #191 failed
because all three rule screeners lacked a trusted complete listing directory:
Nasdaq/NASDAQ, NYSE, NYSEAMERICAN timeouts and incomplete SEC directory. These
are saved live facts, not proof of a corrected chart revision or deployed fix.
No paid model replay, broker order, or weakening of qualification occurred.

### 26 December continuation — PR #1968 candidate only
- Reconcile exact main `958a0a19f60287eccc7b36b39989be1cea14e6e7`; preserve Threat evidence and basket changes.
- The contained recovery service now has opt-in, bounded in-row gzip rotation of verified v2 event details, at most 100 rows per pass and 15-minute cadence. Preserve event IDs, timestamps, original audit artifacts, provider attempts, at least five completed runs **per owner and market**, and all failed/partial/active runs unrotated. A checksum and round-trip are required; no logical event deletion. Older rotated events are decoded for owner-scoped search/export. The candidate only activates rotation with `CREDX_RUN_LOG_ROTATION_ENABLED=1`; before activation prove database tests, actual physical storage, latency, and a bounded reverse-rotation rollback. No new service or fee. Legacy/unprojected details cannot be rotated by this path.
- Search on compressed history may return a short/empty page with a continuation cursor. Confirm pagination, exact provider/error/retry filters and export on both markets. Confirm that a corruption error is visible, no raw payload is exported, and a repeated pass after restart is idempotent.
- Chart-source receipts include top-level provider/status/session and per-attempt timing/HTTP error, separately batched exact roster and reason. Capture receipts link immutable owner/request/capture IDs; track reported listing code and policy exclusions rather than exposing raw source CSV. Test more than 100 unverified listings without silent truncation; preserve 127 and 60 gates.
- This is candidate code, not a release or an all-stage live replay. Rotation activation, physical savings, load, production validation, and the remaining Stage 1–4 instrumentation gates are OPEN. Do not claim or mark closure merely from CI.

### Exact replay and CI correction — 26 December
- Read-only production application replay SSM `af235878-a114-4b55-b4c8-0db91eda2982`: 25/25 previously unverified chart occurrences replayed against existing evidence, 20 distinct identities, still 0 newly verified. Raw-history shortages and four unresolved corporate-action normalization cases distinguished. Corporate-action fault evidence SSM `2f1a0ef8-7b3c-43db-b15f-c64e54ed11d4`; eight public archive checks SSM `bc86bfe8-0d39-465e-8601-2539ca33aa23`, all HTTP 200 and no exact matches in probe. Do not invent historic event records or infer definitive provider unavailability from a limited sample.
- SQLite numeric JSON/text comparison in the opt-in rotation selection was corrected with a portable string cast. PostgreSQL job on exact candidate `03031310b57e84d70e1fbfcd382d578336beddfb`, CI 51973752642, passed including the repeated rotation fixture. Local sanitization test now also covers the action receipt and redaction of URL query credentials. Before release require current exact-head CI, live four-stage coverage, actual bounded rotation/read/search/export and performance proof.
- Latest observed production database event relation is 4,939,776 bytes for 13,854 rows; root disk 94% utilized with 6.5 GiB free (SSM `cad6d2fa-97ea-4e78-83a7-ddfd4c49f15e`). Previously approved immutable pack deduplication is not repeated. Authenticated existing history India #360 completed, US #192 failed at directory retrieval; existing UI remains the pre-candidate event timeline. No closure or deployment claim.

KAPSTON follow-up: SSM `6f48ed4d-0157-48af-b76f-e45dbb7ae349` verified 127/127 sessions using the official same-venue 5-to-1 split (NSE Clearing circular NCL/CMPT/77842 and issuer new-ISIN filing dated 8 December). The unchanged gate returned Does not fit. The candidate adds checked resolved listing batches separate from unverified charts, retaining actual split receipt and exact source links. This is a read-only real-data validation, not a persisted corrected chart revision or deployed release.

CI 51975497534 found two existing exact chart-coverage response contract regressions from adding resolved receipt data directly to the public coverage object. Preserve the existing public response shape: pass a separate optional receipt collector into the chart assessment and emit only through the existing owned capture/recovery event ledger. The response coverage and rule semantics remain unchanged; repeat exact-head tests.

Stage 4 continuation: add owner-linked, bounded per-listing saved actionables outcomes from actual frozen final rows (not inferred recommendations). Project existing deterministic sizing result into exact reason codes/action, actual zero/positive/unavailable allocation classification, trade-eligible flag and available sizing-policy/version/data timestamp. Do not persist suggested quantities, personal available cash, gross amounts, or arbitrary reason text. A trade-eligible saved sizing row is still subject to broker/preview guards, not an executed or preview-eligible order. Both-market unit fixture asserts Hold/zero and unavailable allocation reasons, no raw amounts/secrets. Separate V1/V2 preview, full worker/DB rollback and all-stage live acceptance remain open.
