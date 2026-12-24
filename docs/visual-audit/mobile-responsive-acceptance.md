# Mobile-only responsive audit — release gate

Baseline repository commit: `fe4140b8be870fe8ce777917886355c3990890df`.
Audit date: 25 Dec 2026 (IST). Production baseline was inspected in an authenticated Chrome session. The exact served Git commit was not independently established; the CSS bundle names were observed. **This is a partial implementation, not production acceptance.**

## Scope and release constraints

- New presentation rules are isolated behind `(max-width: 767px), (max-width: 932px) and (max-height: 500px) and (orientation: landscape)`. Portrait tablets at 768px and above and wider desktops fall outside the new rule; short phone landscape is the explicit exception.
- No runtime TypeScript, backend, API, data/schema, provider, auth, selection, safeguards, or order logic changes. No production writes or paid analysis during acceptance; no actual broker actions. The protective-exit branch is not part of this change.
- Do not use a CSS-only/no-overflow result as proof of end-to-end acceptance. Require same saved revision, same theme and identical settings; screenshots for each route and nested view; local table scrolling with the sticky header and corresponding rows aligned; touch/keyboard focus and reachable close controls; valid and disabled order selection only in inert fixtures; no writes or actual orders.
- Never hide root overflow to conceal a layout bug. Keep the existing compact/full-table controls and risk labels available.
- Gate merge and deployment on the complete matrix, before/after desktop and tablet parity, CI and a post-deployment build fingerprint. Native iOS Safari remains unverified.

## Observed live baseline vs candidate

| Surface | Observed baseline | Candidate scope / remaining acceptance |
| --- | --- | --- |
| Dashboard overview | Chrome: 320px document 358px, at 390px inner tab width 276px (main 16px each side, page wrapper 24px, board 16px). Distribution legend overflow; narrow charts. Checked viewport geometry at all requested portrait sizes plus 667px landscape, 767/768 and 1280/1440/1920. | One gutter, compact board/cards, width-safe legends and controls, readable larger chart labels, existing chart range slider visible for touch. Full synthetic fixture comparison and behavior suite; live candidate not deployed. |
| Dashboard market review | Live 390px today's edition awaiting publication. | CSS module layout controls, cards, summary, tables. Archived populated live report not inspected; notification and all popup states require live acceptance. |
| Dashboard notification and buy history | Notifications discoverable in current source; live baseline tab availability varied with served build. | Shared tabs/portal bounds; existing fixture behavior tests; mobile live verification outstanding. |
| India and US main tabs | Navigation and current saved Exit Scans, Rebalance, My Portfolio, Others observed. India tab measurements were desktop due active-tab viewport override; US at 390px had overlong tab controls and Others document 396px. | Wrapped six destinations and portfolio tabs, compact broker cards, constrained schedulers' saved-run selects. India/US full post-change geometry + all nested interactions outstanding. |
| Stage 1–4, scorecards, screeners, merge, strategy visibility | Both markets' live rebalance stage headings and controls inventoried at top level. | Shared card and route wrapper, tab and scroll containment; no stage execution triggered. Every nested stage/result/modal needs acceptance; no new rules specific to individual unexamined controls. |
| V1/V2 baskets, buy history, blocker details | Not opened as live orders. | Expanded offline basket presentation fixture passed both currencies, both themes, zero/nonzero synthetic selection, sticky opaque headers, compact/full risk column and 16 viewport widths with zero external requests or preview calls. The real full-screen review modal, live nonzero saved order preview and all nested popups still require acceptance. |
| Other routes and configuration | Source route inventory below; authenticated sidebar showed only Dashboard and the two portfolio destinations. | Access and full route/modal states must be individually established without changing navigation preferences or settings. |
| Desktop/tablet | Before data: Dashboard 1280/1440/1920 and 767/768 browser geometry. | Dashboard fixture: byte-identical full-page screenshots and geometry at 1280/1440/1920 in both themes and at 768px and 933px short-landscape boundaries in the second comparison. Actual production desktop and every non-Dashboard screen still require parity. |

## Repeatable verification

From `frontend/`:

- `node --test tests/mobile-responsive-scope.test.mjs` — guards the new phone-only media query at shared and component levels.
- `CHROMIUM_PATH=/path/to/chromium node scripts/dashboard-freshness-playwright.mjs --mobile-layout` — actual Dashboard component using existing isolated fixture, compiled module CSS, all requested widths and both themes. Saves full-page before/after images and geometry; fails mismatches and page overflow.
- `CHROMIUM_PATH=/path/to/chromium node scripts/dashboard-freshness-playwright.mjs` — existing behavior acceptance (21 scenarios passed).
- `node --test tests/dashboard*.test.mjs tests/basket*.test.mjs tests/bottom-fishing-ui.test.mjs tests/stock-flow-tabs.test.mjs` — 188 tests passed with Chromium available.
- `PLAYWRIGHT_CHROMIUM_EXECUTABLE=/path/to/chromium node scripts/basket-v2-presentation-offline.mjs` — existing basket fixture passed; append `--mobile-layout` to check the expanded 16-width matrix including new mobile CSS. Both modes passed.
- Existing portfolio navigation harness currently expects eight links for the Portfolio landing state, while the unchanged production component renders seven (one current-market link and six function links). The same assertion failed against the unchanged pinned baseline. The sidebar fixture also timed out waiting for the All destinations automated-rebalance link on both baseline and candidate; the history-overflow fixture timed out waiting for its synthetic history failure state on both baseline and candidate. Do not count these as passing acceptance runs or change production behavior to satisfy the fixtures.

## Dashboard fixture geometry (second comparison, both themes)

| Viewport | Before tab width | After tab width | Candidate document width |
| --- | ---: | ---: | ---: |
| 320 | 206 | 286 | 320 |
| 360 | 246 | 326 | 360 |
| 375 | 261 | 341 | 375 |
| 390 | 276 | 356 | 390 |
| 393 | 279 | 359 | 393 |
| 414 | 300 | 380 | 414 |
| 430 | 316 | 396 | 430 |
| 667 × 375 | 529 | 633 | 667 |
| 844 × 390 | 706 | 810 | 844 |
| 932 × 430 | 794 | 898 | 932 |

The second comparison had one table-text mismatch at dark 767px because a lazy fixture allocation was mounted on one side earlier than on the other. The screenshot harness now scrolls that section into view and waits for the same settled allocation before each capture. All desktop/tablet pixels matched in that second comparison. The captured values are synthetic and not account records.

## Source route inventory

The following are page entrypoints discovered from the pinned checkout, including account-policy-hidden, parameterized, callback/admin/dev, and legacy routes. This is a source inventory, not a claim that all routes are accessible to the authenticated owner. Each parameterized segment requires a legitimate saved ID and each navigation/modal state must be audited individually. **Live candidate status is unverified for every row.**

| Route pattern | Baseline UI inspected |
| --- | --- |
| `/forgot-password` | Not inspected |
| `/login` | Not inspected |
| `/register` | Not inspected |
| `/reset-password/[token]` | Not inspected |
| `/admin/cost-drivers` | Not inspected |
| `/admin` | Not inspected |
| `/console/apis` | Not inspected |
| `/console/auto-rebalance-runs/[portfolio]/[sequence]` | Not inspected |
| `/console/auto-rebalance-runs/[portfolio]` | Not inspected |
| `/console/automated-rebalance` | Not inspected |
| `/console/bullpen-ai/008history` | Not inspected |
| `/console/bullpen-ai/analyse-events/[tradeId]` | Not inspected |
| `/console/bullpen-ai/analyse-events` | Not inspected |
| `/console/bullpen-ai/analyse-runs/[runId]` | Not inspected |
| `/console/bullpen-ai/analyse-runs` | Not inspected |
| `/console/bullpen-ai/history` | Not inspected |
| `/console/bullpen-ai` | Not inspected |
| `/console/bullpen-ai/runs/[runId]` | Not inspected |
| `/console/bullpen-ai-auto-live` | Not inspected |
| `/console/bullpen-sports/history` | Not inspected |
| `/console/bullpen-sports` | Not inspected |
| `/console/bullpen-sports/runs/[runId]` | Not inspected |
| `/console/bullpen008/analyse-events` | Not inspected |
| `/console/bullpen008/analyse-runs` | Not inspected |
| `/console/bullpen008/history` | Not inspected |
| `/console/bullpen008` | Not inspected |
| `/console/bullpen008/runs/[runId]` | Not inspected |
| `/console/dashboard` | Overview + Market Review + nav (partial) |
| `/console/google-sheets/callback` | Not inspected |
| `/console/google-sheets` | Not inspected |
| `/console/indmoney-us/bottom-fishing/attempts/[attempt]` | Not inspected |
| `/console/indmoney-us/bottom-fishing` | Not inspected |
| `/console/indmoney-us/bottom-fishing/validation` | Not inspected |
| `/console/indmoney-us/events` | Not inspected |
| `/console/indmoney-us/final-actionables` | Not inspected |
| `/console/indmoney-us` | Main tabs (390px, partial) |
| `/console/indmoney-us/rebalance` | Not inspected |
| `/console/indmoney-us/scorecards/[[...path]]` | Not inspected |
| `/console/indmoney-us/scorecards/library/[[...path]]` | Not inspected |
| `/console/indmoney-us/screener-library/[[...path]]` | Not inspected |
| `/console/indmoney-us/screener-parameters` | Not inspected |
| `/console/indmoney-us/strategy-analytics` | Not inspected |
| `/console/indmoney-us/swing-trade` | Not inspected |
| `/console/indmoney-us/threats` | Not inspected |
| `/console/indmoney-us/trades` | Not inspected |
| `/console/indmoney-us-swing-run/[id]` | Not inspected |
| `/console/jobs/[id]` | Not inspected |
| `/console/jobs` | Not inspected |
| `/console/llms` | Not inspected |
| `/console/mails` | Not inspected |
| `/console/polymarket-bot` | Not inspected |
| `/console/polymarket-direct-bot` | Not inspected |
| `/console/profile/activity` | Not inspected |
| `/console/profile/connected-brokers` | Not inspected |
| `/console/profile/cost-drivers` | Not inspected |
| `/console/profile` | Not inspected |
| `/console/profile/preferences` | Not inspected |
| `/console/profile/security` | Not inspected |
| `/console/prompts` | Not inspected |
| `/console/runs/[id]` | Not inspected |
| `/console/runs` | Not inspected |
| `/console/scorecards/[portfolio]/[stage]` | Not inspected |
| `/console/sports-rankings` | Not inspected |
| `/console/technical-setups` | Not inspected |
| `/console/trading-bots/bullpen-ai-auto-live` | Not inspected |
| `/console/trading-bots` | Not inspected |
| `/console/zerodha/bottom-fishing/[stage]` | Not inspected |
| `/console/zerodha/bottom-fishing/attempts/[attempt]` | Not inspected |
| `/console/zerodha/bottom-fishing` | Not inspected |
| `/console/zerodha/bottom-fishing/upstox` | Not inspected |
| `/console/zerodha/bottom-fishing/validation` | Not inspected |
| `/console/zerodha/events` | Not inspected |
| `/console/zerodha/final-actionables` | Not inspected |
| `/console/zerodha` | Main tabs (desktop only; mobile pending) |
| `/console/zerodha/rebalance` | Not inspected |
| `/console/zerodha/scorecard-library/[[...path]]` | Not inspected |
| `/console/zerodha/scorecards/[[...path]]` | Not inspected |
| `/console/zerodha/scorecards/library/[[...path]]` | Not inspected |
| `/console/zerodha/screener-library/[[...path]]` | Not inspected |
| `/console/zerodha/screener-parameters` | Not inspected |
| `/console/zerodha/strategy-analytics` | Not inspected |
| `/console/zerodha/swing-trade` | Not inspected |
| `/console/zerodha/threats` | Not inspected |
| `/console/zerodha/trades` | Not inspected |
| `/console/zerodha-swing-run/[id]` | Not inspected |
| `/dev/stage-two-llm-popup` | Not inspected |
| `/` | Not inspected |
| `/zerodha/callback` | Not inspected |
