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

### India #360 — independent source-identity and chart baseline (26 December 2026)
Read-only AWS SSM receipts `bb647bb7-12de-4615-a8c0-858f1551fb3f`, `bc4910dc-e80c-4064-af7d-4f880fad5ff3`, `53c9955b-a1ef-4d84-b1a8-48cc6cd07c0a`. Original records and merge-pinned chart revisions preserved.
- Original 13 unlinked rows were for Trend & Pullback capture 6515, distinct from Tight Base (19) and Base & Reclaim (1). Across all three: 33 occurrences, 23 unique source NSE codes. The 12/24 saved universe manifest (observed 10:20:18.663923 UTC) verifies 20 distinct IV/RR instruments excluded by the existing NSE equity-series allowlist. Of the 13 Trend rows, 11 are IV/RR, MOTHERSON is absent from the exact saved NSE manifest, DALMIASUG reports a conflicting issuer/name. SPICEJET is additionally absent in Tight Base; no BSE substitution. This is identity evidence, not a change to eligibility.
- Same 25 unverified chart occurrences / 20 unique listings at original pinned revisions 6518, 6521, 6524. The saved exchange archive query across 1 June–25 December showed four basis/volume listings each with 144 distinct same-venue raw sessions (CAMLINFINE, INOXGREEN, JAYKAY, TRIVENI). Raw rows alone cannot establish contiguous normalized action-adjusted 127-session history. KAPSTON has 133 raw sessions under INE542Z01028 through 9 December and 11 under INE542Z01036 from 10 December: no transition multiplier assumed. JOJO has 10 raw sessions; short history not assumed legitimate until actual listing-date receipt. All other raw counts and dates remain evidence, not inferred chart qualification.
- Audit identity outcomes separately from history and qualification; from capture to immutable corrected revision log policy exclusion, unmatched identifier, conflict, absent exact bar, actual corporate-action/normalization evidence, source/fetch/cache/retry status. Preserve original, never weaken 127 or distinct 60 session gates. Candidate-only; corrected revision and safe both-market replay still OPEN.

#### Actual read-only application replay, 26 December 2026
- SSM `af235878-a114-4b55-b4c8-0db91eda2982`: deployed application against the saved source data, transaction READ ONLY and rolled back, no provider or broker orders. The 127 exchange sessions span 24 June–24 December. All 25 chart occurrences/20 distinct identities remain unverified; 16 distinct listings have incomplete raw coverage. Raw counts: BSE ALTIUSINVIT 100, MILLWORKS 109, INOVSYNTH 74, INTEGFD 76, JOJO 10, MAHALIFE 123; NSE AGARWALTUF 126 (24 December absent), BANSALWIRE 48, GFLLIMITED 118, GNRL 35, JLHL 106, KAPSTON 11 under current ISIN, KRISHANA 121, POCL 109, TCC 76, TDPOWERSYS 85. Listing dates are unverified in the saved manifest.
- SSM `2f1a0ef8-7b3c-43db-b15f-c64e54ed11d4`: the other four have all 127 raw sessions but unresolved corporate-action price basis: CAMLINFINE rights 18 December (5 normalized, 122 removed), INOXGREEN demerger 31 July (101/127, 26 removed), JAYKAY rights 28 August (81/127, 46 removed), TRIVENI demerger 22 July (108/127, 19 removed). Verified action history is not verification of a price/volume adjustment multiplier. Do not derive a multiplier from premium or post-event price alone.
- SSM `bc86bfe8-0d39-465e-8601-2539ca33aa23`: eight direct public, free archive GETs, HTTP 200 and parsed, no exact matches in the probe for requested identity/date. NSE dates 24 December, 24/25/29 June; BSE 22/31 July, 27/29 October. This limited probe is not a complete exchange archive investigation and cannot prove definitive source unavailability. No data written or hidden retry.
- Candidate records bounded normalization fault counts, action dates/types and public corporate-action source links without secret query values. No substitution, inferred factors, shortened gates, or historical mutation. Corrected revision is still open, as are a complete approved recovery sweep and both-market end-to-end live acceptance.

#### KAPSTON verified recovery — evidence superseding the earlier missing-transition diagnosis
NSE Clearing circular NCL/CMPT/77842 (9 December 2026) identifies KAPSTON's old ISIN INE542Z01028 and 5-to-1 split effective 10 December. The issuer's NSE filing dated 8 December includes depository confirmation of new ISIN INE542Z01036 effective on that date. Sources: https://nsearchives.nseindia.com/content/circulars/CMPT77842.pdf and https://nsearchives.nseindia.com/corporate/KAPSTON_08122026115209_KSLISINACTIVATION_FINAL.pdf. Add only this exact same-venue transition to the existing verified split registry, not an inferred adjustment or generic alias. Actual read-only application replay SSM `6f48ed4d-0157-48af-b76f-e45dbb7ae349` using the verified transition in memory produced 127/127 raw and normalized sessions, zero missing sessions, no history fault. Trend & Pullback gate returned **Does not fit** (verified rule rejection, not recommended); no original capture mutation. Therefore candidate/replay-data recovery 1/20 distinct, 24/25 original occurrences still unverified, no corrected live revision yet. Preserve the exact action and gate outcome in new receipts.

Identity follow-up SSM `7e8d5187-4ea2-4fdb-b01e-108ce32195ac`: official NSE EQUITY_L.csv HTTP 200 (SHA256 c072fceaa325bbd3e7d1bd726b3dcf7411a148dc49e2e340b56eaf6e4bfb9cce) lists MOTHERSON / Samvardhana Motherson International Ltd / EQ / INE775A01035 / listed 14 August 1996 and DALMIASUG / Dalmia Bharat Sugar and Industries Ltd / EQ / INE495A01022 / listed 17 January 1996. Exact 24 December NSE bhavcopy HTTP 200 (SHA256 cb5b55f2e820c7fe443af3c3f79848646e390c0313200d2c43e648cb04d8ee52) parsed both exact identities. MOTHERSON source abbreviation Samvardh. Mothe. occurred in two captures; omitted from saved broker/master directory, not an unlisted security. DALMIASUG source label Dalmia Bharat conflicts with the actual company; do not silently relink. SPICEJET absent official NSE list; issuer BSE-filed placement document confirms NSE permission withdrawn effective 2 May 2023 (https://www.bseindia.com/corporates/download/4925/QIP%20Open/SPICEJET_PPD_20240916235432.pdf). No cross-venue fallback. These are verified identity facts, not a persisted corrected revision.

Candidate forward correction: only for a fresh authorized India screener request with the explicitly supplied NSE code MOTHERSON, missing from the successful existing equity directory and not already excluded by series policy. Require the current official NSE EQUITY_L.csv exact unique EQ row, verified ISIN INE775A01035 and past listing date; reuse existing shared free cache when available and bound a single download/lease otherwise. Do not supply a broker instrument token, override any existing broker directory row, add another venue, or admit conflicting source identifiers. Log the actual cache/fetch/status/hash/exact identity and preserve original capture. Further roster expansion needs independent evidence. A historical correction is still open; original terminal revision is read-only.

#### Seven more exact historical identity root causes verified
Production read-only ISIN cohort receipt `a5a88e53-ba28-4105-be26-6f6820982d8c` shows each listing's saved current-ISIN history begins on the verified split effective date, with no old-ISIN bars in the database. A single bounded official 24 June NSE archive probe using all seven *verified prior ISINs* (SSM `75c853bf-d60a-40ae-95b7-4a8a11875630`, HTTP 200, SHA256 34ffaa7a4edb5e6081eca38d15004eac96e1eaf3547ccb45c4bc2713aeedc311) recovered an exact parser match for every requested listing. The earlier no-match sample used the post-split ISIN and therefore demonstrated the request-identity defect, not lack of market history.
- BANSALWIRE INE0B9K01025 -> INE0B9K01033, 16 Oct, 5x (NSE CML76879 and old issuer annual report).
- GNRL INE207H01018 -> INE207H01026, 5 Nov, 10x (NSE Clearing CMPT77284 and MSE current listing; also NSE CML77267 circular copy).
- JLHL INE682M01012 -> INE682M01020, 24 Jul, 5x (NSE CML75329 and issuer 25 Mar filing).
- KRISHANA INE506W01012 -> INE506W01020, 3 Jul, 5x (NSE Clearing CMPT74990 and issuer 13 Jul filing).
- POCL INE063E01053 -> INE063E01061, 21 Jul, 2.5x (NSE Clearing CMPT75268 and NSE CML75265).
- TCC INE887D01016 -> INE887D01024, 4 Sep, 5x (NSE Clearing CMPT76138 and NSE CML76157).
- TDPOWERSYS INE419M01027 -> INE419M01035, 24 Aug, 2x (NSE CML74065 and CML75855).
Use the existing verified same-venue split transition path to select historical ISIN by session prior to recovery. Existing exact action ledger, contiguous 127-session and normalization/volume gates remain mandatory. Only KAPSTON has full verified chart history in read-only replay; the other seven have a proven root cause and one verified archive-session match, not complete coverage. BSE JOJO official MSE circular MSE/LIST/20236/2026 confirms Dec 11 5:1 split (old INE312M01024, new INE312M01032); additional earlier transition and action chain requires verification and multi-step handling before recovering BSE bars. Do not assume JOJO is newly listed. MILLWORKS listing notice BSE 20260720-7 identifies new issue but says exact listing date will be communicated separately; verify effective date before classifying as history-ineligible.


### 26 December — real retained archive and verified new-listing replay
The original three pinned revisions remain immutable (#6518/#6521/#6524). Exact
read-only SSM 418cf338-24af-442f-98cd-9c57c258520e re-read the 25 original
occurrences. Actual 127-session recovery: KAPSTON previously; seven further
split-affected NSE listings verified in SSM ce965030-a4ba-486e-a419-59fdb773899d.
87 retained files contributed 299 bars; five first-host ReadTimeouts (21–25
September) were independently resolved via the alternative official NSE host,
HTTP 200, matching both BANSALWIRE/GNRL historical ISINs. All eight have 127/127
contiguous and normalized sessions, KRISHANA Trend and POCL Tight Base Fits;
other matched original gates rejected. No published corrected revision yet.
MILLWORKS exact BSE ISIN INE1SRC01010 had 109/127 since genuine listing 21 July
2026, confirmed by issuer 13 November financial filing and BSE listing notice
20260720-24. Exclude as history-ineligible, never shorten the 127 gate; retain
listing date and exact sources in event receipts. The remaining raw cohort's
cache-only SSM 3735eb44-16b2-4773-a8d0-bcb72427e83a found seven new exact
GFLLIMITED bars (125/127, remaining 30 Oct and 2 Nov), AGARWALTUF 126/127
(24 Dec absent, 2024 listing date), ALTIUSINVIT 100, INOVSYNTH 74, INTEGFD 76,
JOJO 10, MAHALIFE 123. Four separate corporate-action price-basis cases remain.
Eight full charts verified, one genuine short history, 11 other gaps pending
before safe corrected publication. Neither new release nor full all-stage log
acceptance is claimed. No paid API, order, containment change or historical
rewrite. Exact PR evidence: issue comments 8099282399, 8099407944.
