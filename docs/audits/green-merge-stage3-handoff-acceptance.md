# Green merge / Stage 3 handoff — 27 Dec 2026

DRAFT — partial engineering; release gate OPEN. Base 241c1471e190bddf882e4c843f2e7ad7e384fc46 (#2005).
No change to recovery middleware, broker permissions, model admission, financial workers, market-cap qualification or order fences.

## Implemented candidate
- Separate successful same-run nonempty merge receipt status from incomplete source coverage in the shared India/US ledger and new audit events. Retain exact failed receipts and analysis-only final.
- Qualify drained latest terminal failed/interrupted parent with frozen analysis-only nonempty manifest, exact eligible count, owner/market, current base revision. Persist one request tied to immutable revision/hash when the existing saved-source recovery is published or retriggered. Use existing opt-in Stage 3 email outbox and pending list (including US). No normal native parameter worker dispatch.
- Accept existing CSV contract only for exact roster and revision, capture after merge and within 24 hours. Preserve existing baseline and provisional final. Atomically append CSV revision, four frozen deterministic rule settings/attempts and a separately fenced partial final. No provider calls or order eligibility.
- Explicit partial-source and exact revision in parameter screen; null holdings time shown as unavailable.
- 16 offline merge execution tests passed; Python syntax compilation passed. Backend persisted integration fixture extended for both markets, but not run locally (dependencies unavailable).

## Open release gates
- Full CI and actual browser acceptance, including US #194 exact live 34-listing receipt, real verified 33-parameter capture and live four-scorecard publication; latest-run supersession/concurrency and delivery/retry validation.
- Normal active workflow independent source execution, automatic complete-source Stage 3 request and active-to-terminal recovery scheduling. Current paid Swing guard intentionally retained; no paid run may be launched to cover a source failure.
- Confirm allowed existing GPT wakeup transport/relay accepts both partial markets and never uses stale or unrelated inputs. No assertion that 33 data values exist for every listing; missing remains explicit.
- Guarded deploy, live served SHA, pre/post containment counts and zero orders; update both Master workbooks and audit PDFs only with verified acceptance evidence. Do not merge/deploy this draft before all acceptance gates pass.
