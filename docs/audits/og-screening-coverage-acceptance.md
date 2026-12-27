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


### 26 December 2026 — US run 191 / capture 6500 recurrence

Frozen acceptance scope: observed all three native US OG rule scans failed together
at 13:10 IST after 33 seconds, with Nasdaq/NASDAQ, Nasdaq/NYSE, Nasdaq/NYSEAMERICAN
timeouts, SEC incomplete coverage and no validated directory snapshot. Stage 2
merge was idle and stage 3 awaited verified inputs. Prior #188 evidence remains intact.

A. Test documented exact AMEX/NYSEAMER and former NYSE MKT aliases for NYSE American with unchanged minimum counts,
   cross-venue coverage, duplicate/CIK and capitalization gates. Retain raw-label
   counts and per-venue coverage on failures. The SEC exchange registry documents
   the former American Stock Exchange name
   (https://www.sec.gov/about/divisions-offices/division-trading-markets/national-securities-exchanges).
   EDGAR's current exchange code is NYSEAMER (https://www.sec.gov/files/edgar/filer-information/specifications/xbrl-guide-2026-11-20.pdf).
   Verify the exact live SEC payload and Nasdaq transport from production before
   crediting provider recovery.
B. Exercise the free, fleet-throttled directory prefetch independently of workflows;
   no paid call, broker sync or order. Require validated hash/coverage/session age
   on the cache fast path and preserve the source observation timestamp. Never
   overwrite the complete cache with incomplete evidence. Existing durable
   closing archive and owner-scoped roster provenance remain unchanged.
C. Supersede the single terminal attempt only for new, unfrozen US captures:
   bounded same-decision-day retry using the same capture ID, token/lease and
   original cutoff; retain failed attempt diagnostics, never rerun Swing or
   downstream stages until the mandatory verified roster is complete. Terminal
   prior captures, including #191, are immutable. Exhaustion still blocks merge.
D. Assert terminal tiles name US listing directory unavailability rather than
   generic request timeout; show retry stage and detailed source failure while
   queued. India retains its existing fresh Screener.in/Upstox guards and shared
   generic timeout/terminal semantics. Test shared formatting and both market
   Stage 2 contracts, including unchanged India source and failure behavior.
E. Require exact-head CI, release-window safety, deployed backend/frontend SHA,
   scheduled prefetch receipt, successful live source validation, authenticated
   US rule-only continuation using verified saved Swing/holdings where possible,
   both markets' persisted screens, scorecards/Final and preview evidence. No
   trading logic, security changes or new charges; no live orders. Record
   blocked/unverified items in the audit register; do not close based on CI alone.


### 26 December 2026 — confirmed source shape and exact venue recovery

AWS Core incident evidence confirms two attempts per Nasdaq venue and terminal shared
capture 6500. SEC HTTP 200 returned Nasdaq=4318, NYSE=3221, OTC=2569,
TXSE=14, CBOE=50, missing exchange=142, with no separate NYSE American label.
Nasdaq Trader's official otherlisted file (creation 24 Dec 18:01) returned 312
exchange-A raw records; 272 unambiguous non-test/non-ETF SEC records labelled
NYSE joined to that exchange. The file does **not** provide market capitalization
or prove common-equity eligibility. Existing Nasdaq per-venue caches were absent;
the older 23 Dec archive did not have the required current-session validated
directory provenance. Do not reuse it as current. Nasdaq transport connected and
completed TLS but HTTP/2 returned an INTERNAL_ERROR with no response body; original
HTTP-timeout behavior was independently reproduced. Do not infer a transport
provider policy or circumvent it.

- Use official https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt only when
  SEC collapses the NYSE American label, with exact independent code A, file creation
  date/time, header/trailer, no test issues or ETFs and unambiguous normalized symbol.
  Definitions: https://nasdaqtrader.com/Trader.aspx?id=SymbolDirDefs.
  Preserve the original SEC CIK, reject conflicting CIKs, never reassign unrelated
  NYSE/ARCA/OTC securities. Keep the file SHA and reconciled symbol list in the source
  receipt. Revalidate earliest completed session and receipt on cache reuse.
- Independently assert verified current market cap, common-equity eligibility,
  all three complete Nasdaq rosters and cross-verified issuer coverage. Nasdaq Trader
  listing metadata cannot substitute for missing cap data, and a successful SEC
  reconciliation alone is not a completed rule scan. Fail closed, label provider
  availability, and retry in the existing bounded scheduler without paid model jobs.
- Full release acceptance remains open until a free verified cap source actually
  produces the complete current roster, rule-only continuation and persisted
  downstream results; preserve prior terminal captures and India route parity.

Actual candidate parser executed against the official public response bytes on the production host without installation or writes: otherlisted 7,718 rows, 307 non-test/non-ETF American rows, 272 exact reclassified SEC symbols, unique SEC coverage NASDAQ 4,318 / NYSE 2,949 / NYSE American 272. This verifies issuer/venue coverage, not market-cap coverage or deployed workflow success.

### 26 Dec 2026 D1 production MIME contract

- Release #2733 / `6307e51aa50c92073949ea16c5a81fa9a9437626` activated the directory prefetch and preserved the missing-cap block. Live SSM `d410af69-49a2-4070-8fdf-a9e9ee7655c5` found the official text endpoint returning HTTP 406 because the inherited client advertises JSON. A single corrected-media-type GET (SSM `f810dcb3-faf1-4cfa-bbe5-59b29597aaf9`) returned valid official bytes (24 Dec 18:01 ET, 7,718 rows, 307 non-test/non-ETF American rows). The separate Nasdaq cap endpoint still timed out.
- The official text request must explicitly accept `text/plain, */*;q=0.1`; JSON source requests remain unchanged. The fixture returns 406 for the inherited JSON header and requires the successful text response; exercise both full roster and unavailable-cap paths. Never waive venue, session, cap, class, or receipt validation. No historical or full source closure claim.

### 26 Dec 2026 CAP1 — qualify any alternate US market-cap provider before activation

Frozen acceptance (all conditions apply; no new spend, paid-job replay, orders, or security changes):

1. Confirm documented automated private-use rights and owner eligibility, actual zero-cost tier, credential via existing authorized secret path, and no pro/overage charges. Neither a public dataset nor a free trial is sufficient.
2. Record raw snapshot receipt, market/session timestamps and point-in-time availability, provider schema, page counts and source hash; exact USD market-cap semantics, security class, CIK/MIC and identifier reconciliation. Missing/stale/ambiguous caps cannot silently be filled, and listing metadata or share counts alone are not cap. Full eligible-universe comparable ranking, venue completeness and current-session guard remain required; minimum coverage is not alone proof of completeness.
3. Test observed source omission and exchange collapse (positive cap rows only 235 NYQ/24 ASE, both below existing venue minima of 250/25), share-count-only payload, stale/backdated data, changing pages/duplicates, rate-limited retry and no paid replay. Preserve exact existing India source route and shared failure semantics.
4. Prove actual quota and end-to-end latency on the full eligible universe, bounded retries/single-flight and scheduler deadline. Do not reset throttle or create a new cron. Never activate a credential or alter production source until the rights, cost, fresh complete data and timing are proved.
5. Release acceptance: exact served commit and service/scheduler health; authenticated US saved rule-only continuation with fresh immutable roster, all three successful screens, merge, all scorecards, Final and preview persistence; India parity after refresh. A true zero requires complete input. Old terminal captures remain immutable.

AWS Core production evidence (26 Dec): SSM `a435495c-d25b-4af4-9843-6730d8ec8236` confirms two timeouts per Nasdaq venue and a separate 25-stock NYSE page ReadTimeout after 16.14s. `1b581858-c6f8-4810-b36e-6276af5ccdbe`: official identity-based pre-cap universe 3,401 Nasdaq / 2,105 NYSE / 265 NYSE American = 5,771. `c244a3bc-21c8-4672-a864-023107b9e27d`: TickerAtlas CSV 14,021 rows, 4,010 positive market caps, insufficient positive NYQ/ASE rows and no independently verified close/session; EZMarketCap 3,555 shares-only rows, no verified cap, incomplete classes. Both rejected. Massive Basic documented $0 and 5 calls/min; at least 19h14m for 5,771 single-ticker requests before retry overhead; requires licensing/credential confirmation and a proven timely bulk or incremental path. No credential/API probe or source activation. Do not equate filing period with public availability.

Current verified runtime: prior #1969, release #2735, backend `5bf203ee89702f4ebb89cd50a3c118338f79c2ba`; exact issuer/venue reconciliation and safe bounded scheduler, but no trusted cap roster. Full alternate source, successful US workflow and downstream release acceptance remain OPEN/BLOCKED. CAP1 prevention is not a production recovery assertion.

### 27 Dec 2026 ID1 — US listing-directory / exact identity incident (#193)

Frozen before implementation (all gates required for closure; no new paid API/model,
broker orders, security changes, historical rewrite, or containment relaxation):

| ID | Acceptance | Initial evidence |
|---|---|---|
| ID1-A | Confirm the US #193 incident, all mandatory source attempts and exact served SHA; distinguish capitalisation roster from identity-only directory. | US #193 failed, India #362 completed; SSM 45445623-2c0b-4486-b965-70a037d2e721 confirms timeouts for all three venues, SEC ok, capture 6581. |
| ID1-B | Independently verify official current-session Nasdaq Trader and SEC listing identity, exact symbol, venue/MIC, issuer, security/share class, exclusion of non-equity/test/ETF/ambiguous and conflicting rows; retain source receipt and freshness; no model guesses. | Open |
| ID1-C | Bounded shared identity acquisition with strict cache validation, explicit failure, no cap dependency; existing configured owner mappings and archived frozen-only behavior unchanged; verify identity recovery, CSV, basket read and periodic consumers without enabling orders. | Open |
| ID1-D | Complete current capitalization and class-qualified three-venue roster, not an identity-only fallback, then all three rule screens, immutable same-run merge, four rule scorecards and final/preview. No paid rerun, no trade. | Blocked by upstream capitalization directory; CAP1 remains mandatory. |
| ID1-E | Exact-head tests/CI, deployed SHA and service/recovery scheduler health; live US and India (unchanged source, same routes, refresh, stage status, persistence, both basket previews), no active-run disruption. | Open |
| ID1-F | Extend recurrent checks, both canonical Masters and affected PDF controls; document exact receipts, unresolved sources and acceptance status without closing CAP1. | Open |

Public source read-only SSM 376614ae-241e-4a6d-a6e7-3e3303268c1f at 12:49 IST returned HTTP 200 for both official text files: NASDAQ 5,586 records, SHA-256 8f44ea58093421218a3e734e6dc01ee1186188303cfdc1fa8355ed17a8751db0; otherlisted 7,718 records, SHA-256 3cfbf2ca4f4eec516238d14caa7e8b7713fa5b7deea7df106ba28bc24d82b009. Both file trailers are 24 Dec 18:01 ET (latest completed US session). These bytes supply listing metadata only. Candidate must prove the exact SEC intersection and current holdings coverage before release. All capitalization, frozen historical inputs, stage eligibility and execution guards remain unchanged.
The in-memory exact parser on current production-source bytes (SSM 88182196-3bb6-44bd-993d-5f0c4f5de6f4, 12:51 IST) independently joined 3,173 NASDAQ, 1,870 NYSE and 250 NYSE American explicit common/ordinary security identities (5,293 total), canonical SEC payload SHA 960da091e7c4ef77afc0362d6a89b084e399d1bde7104faf5cf9a9973dc11fcd, snapshot c057aca422cbccf841f78c32eb30bdce525f808fea07fc2437d19989db726dd8. Zero rows included cap or price. This is a real-source parser proof, not a deployed runtime or full roster. Six offline isolated source/receipt tests passed; full CI and live saved-input acceptance remain mandatory.

Final candidate isolated test count: 8/8 (including cache fast path and corrupt-cache/provider-failure cooldown); full repository CI still required.


### 27 Dec 2026 ID1 follow-up — explicit filing-cover evidence

SSM 7ee55f24-d478-404b-844d-8116e90de5cc independently retrieved SEC issuer 1403161 and the 5 Nov 2026 10-K (accession 0001403161-26-000134). The exact same iXBRL context c-2 binds V, New York Stock Exchange and Class A Common Stock. Other contexts list senior notes; never infer equity status from issuer or venue alone. SSM 1d4d1b0d-2066-4389-ac4c-c22dfcfcdeae (13:18 IST) ran the exact proposed pure parser and cover validator on current official source bytes. All 5,293 previously qualified identities remain; 455 unclassified candidates are **not** eligible without additional proof. The specifically requested NYSE:V resolved to SEC:1403161:V, XNYS; filing SHA-256 ab537fcaa69796e4e6f8756aa1006a190cd8f97545958c68a98b7e3f28ed8461, source snapshot SHA-256 04f7937965f0dfefe4352bde9806e2f3649b69d84455a7eac3ac0471bd28e2e3. The official exchange files are unchanged from the earlier 24/25 saved snapshot #151 comparison. Combining the independently verified remaining listing with that comparison addresses all 25 saved identities at source-evidence level; not a new broker sync, deployed runtime or complete workflow assertion.

Prevention: only resolve exact requested simple aliases from a current coherent exchange and SEC issuer intersection; require a fresh periodic SEC filing with the symbol, common-equity title and matching venue in a single unambiguous context. Exclude debt, unverified class, ETF/test/duplicate/conflicting results, stale/future filings and arbitrary archive URLs. Use the existing SEC fleet rate limiter, holdings-first order, maximum 64 cache lookups and four new targeted filing fetches per request, bounded eight-second supplemental wait and checksummed positive cache with negative retry cooldown. Never fetch all unclassified listings, use name guesses, alter frozen manifests, provider permissions, risk gates, caps, orders or India routing. Test individual listing evidence, shared merge, CSV mapped symbols, display mapping, periodic recovery, cache corruption/failure, and preservation of source evidence. Thirteen isolated tests passed, including progression beyond cached candidates and holdings-first ordering.

CAP1 independent blocker remains: Distill declined free full coverage, Shibui reply pending; SimFin documents delayed free bulk history and around 5,000 US stocks, insufficient proof of full fresh eligible coverage. No alternative provider activated or paid calls made. Neither SEC cover nor Nasdaq Trader is cap data. ID1-D remains open even if independent identity component is deployed successfully; require exact-head CI, safe current release and actual authenticated production regression before closing ID1-B/C/E.

