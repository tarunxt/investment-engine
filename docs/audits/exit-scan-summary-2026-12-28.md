# Exit Scans summary tiles and technical reference acceptance — India + US

## Scope and evidence contract
- One shared ExitScans component; the two tiles precede the existing native Stage 3 drill-down and all detailed tables. Responsive two-column / stacked layout; theme tokens and textual status badges. The existing tab routes, filters, controls, notifications and detail receipts remain.
- The same existing authenticated coverage request opts into one bounded, stored-only archive reference lookup for the Exit Scans page. Other coverage consumers keep the original lightweight path. No new polling, task, provider access, order, policy, thresholds, containment or worker admission changes.
- The reference view is independent of operational status. Only exact reconciled listing/identity, verified completed-session/price-basis archive evidence or matching immutable shadow receipts with revisions, source and timestamps may be presented. Missing or newer incomplete evidence does not replace older qualified saved candidates. Per-setup values stay labeled, not a new calibrated support/stop policy. Older capture/lot stops are not inherited. Previously qualified trade values are historical after their freshness expires; live qualified fields remain null.
- Current reviewed active levels are distinct from historical prior revisions and tick-rounded exploratory shadow scenarios. Reference coverage, active reviewed level coverage and fresh observations use separate counts. Zero counts are not clearance.
- The calendar reference is a display-only projection of the existing stored venue calendar, not a worker/session admission. Unverified special openings or calendar years are not guessed. A partial stored observation is not evidence of continuous monitoring.
- The periodic receipt and last verified completed/partial publication are separate projections from the existing owner/market-scoped bounded ledger reads. Stage 3 requests never stand in for periodic receipts. Frozen holdings-quality sums and publication digest/timestamp are checked; urgent counts are report-scoped, not a declaration of no risk. An older capture is explicitly historical.

## Acceptance checklist
| Test | Status before PR |
|---|---|
| India and US state/provenance unit fixture tests (8) | PASS (local Node test) |
| Modified Python source syntax | PASS (py_compile) |
| Modified summary TS/TSX parse | PASS (esbuild) |
| Full backend / frontend build and regression suite | Pending PR CI |
| 40 offline component browser scenarios (2 markets × 2 themes × 2 widths × 5 states) | Pending PR CI; local Chromium executable unavailable |
| Actual production build SHA and authenticated tiles, both markets | Pending guarded deployment |
| Compare live counts to exact captured/receipt timestamps and verify drill-down / navigation | Pending live verification |
| Genuine live monitoring restoration under existing eligible sessions and safety gates | Pending genuine qualified production evidence; fixtures are not real feed observations |

Do not mark deployment or operational acceptance complete from synthetic cases. No paid model/API/runs, broker orders or containment changes were used.
