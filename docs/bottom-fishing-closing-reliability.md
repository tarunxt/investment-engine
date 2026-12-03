# Bottom Fishing closing reliability

Both markets retain the current official market cutoff, the number of listings assessed, and the most recent fully verified close. Incomplete closes remain available for review. OG skips an incomplete Bottom Fishing input and continues with its other inputs. Standalone paper scoring requires an actionable saved screen.

## India equities

The publisher freezes the market session and listing master. The preparation worker stores final exchange closes and exact Upstox history windows in Postgres. It retains consolidated issuer observations with their original observation time. Pre-close observations contribute statement ratios. Market-dependent ratios require a same-session observation at or after the close.

The saved closing edition records query and discovery accountability, the input manifest revision, and exchange-file checksums. A provider cooldown leaves price and discovery recovery eligible. The latest verified edition is retained as a dated review result. Incomplete and external-only results contribute zero candidates to new Stage 2 manifests. An unavailable Bottom Fishing input defers within 60 seconds in new OG workflows.

Durable MACD windows and official closes can settle a listing before an issuer request is needed. Closing retries combine only fields whose observation times and fiscal periods permit it. A verified consolidated filing already collected by the filing archive brings the issuer forward in the existing bounded preparation queue. Coverage of that signal follows the filing archive's coverage.

During a calendar-source outage, the publisher and review paths use the latest valid calendar saved for the same year, or the bundled reviewed calendar for that year. The stored fallback expires quickly so the provider can recover. The BSE archive and issuer evidence are verified independently of the calendar.

The full-market publisher and market-dependent issuer fields allow for the cash closing auction. On regular sessions, the verification clock uses 15:35 IST from 3 August 2026 and 15:45 IST from 7 December 2026. Saved timestamps for the continuous-session candle keep their established meaning. [NSE closing auction timing](https://www.nseindia.in/static/products-services/closing-auction-session) · [NSE revised auction FAQ](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf)

## US equities

The publisher uses the New York exchange close, including early closes. It freezes the 100 eligible equities ranked by market capitalization across Nasdaq, NYSE and NYSE American. Each candidate needs its 21-session window of verified prices. The publisher stores the listing set, evaluated outcomes and each edition revision in Postgres. Retries resume incomplete listings. A verified zero-match edition is available as soon as the entire frozen universe is accounted for.

The INDmoney screener page reads the shared edition directly. Saving a complete close creates one owned receipt per edition revision for standalone paper analysis. OG reads the same shared edition without waiting for price-provider calls. Previous verified results carry their source date and are shown separately for review.

US Stage 2 applies its price reversal rule to the adjusted history from its validated provider. The downstream scorecard uses SEC filing evidence and reuses available archived candles with an exact listing identity. Use the independent archive report to validate the latest 400 US sessions and the coverage of 100-day raw history windows. Validation of a replacement provider requires comparable raw and adjusted prices, a verified listing snapshot, and ten matching shadow sessions under the saved rule. An authoritative US adjusted-price correction feed is needed to automate post-verification republication.

## Deploy and verify

- Apply the standard full-stack release with the required Bottom Fishing evidence tables present before worker startup.
- In each market, inspect the standalone screen and an OG screen result for the same session and query. Compare the closing edition ID and counts. A verified zero result should have complete coverage.
- Check the screen's verification timestamp against the session close. The target is close plus 45 minutes, with a recovery deadline at plus 90 minutes. A pending edition past the deadline appears as overdue and the publisher logs a warning. First verification times are preserved across corrections.
- Check the backend `request_performance` entries for successful GETs to `/runs/scorecards/india/bottom-fishing` and `/runs/scorecards/indmoney_us/bottom-fishing`. Use the full `total_ms` observations for warm shared reads and report each market's sample size and p95 against the two-second target. Compare database query counts before and after release. A sample while evidence is pending measures response time, while a verified edition provides a separate measurement.
- When the India publisher receives a corrected exchange file, confirm the prior edition remains available for review and the corrected revision becomes actionable only after query and discovery coverage have both passed again.
- Use `scripts/report_bottom_fishing_archive.py --through <exchange-date> --require-ready` in India and `scripts/report_us_equity_archive.py --through <exchange-date> --require-ready` in the US. Run in the backend service environment. The optional `--collect` flag makes bounded repair attempts before reporting the new coverage.
- For India, set `BOTTOM_FISHING_DURABLE_CLOSE=0` and restart the backend to return to the previous preparation and storage path. Retained observations remain available for investigation.

## India bulk issuer source

An approved integration can place a normalized snapshot at the deployment-managed path `BOTTOM_FISHING_ISSUER_BULK_FILE`. The feed provides the complete JSON object before the closing publisher starts.

Each file includes `schema_version` (1), `source`, `session` (exchange date) and `rows`. Assign a new `source` identifier when a supplier, calculation convention, or normalization changes so the replacement earns its own validation history. A row includes its `isin`, timezone-aware `observed_at`, `basis` (consolidated), and `values`. Supported values are `sales_3y`, `profit_3y`, `roce`, `operating_cash`, `leverage`, `quarter` (such as Sep 2026), `cap`, `high_52w` and `low_52w`. Use the units and calculation convention of the saved query. Put corrected source data into the next reviewed snapshot.

The publisher retains each observation timestamp. Statement fields older than seven days from the declared close are excluded. Market-dependent fields require an observation on the declared exchange date at or after the closing auction. Snapshots without this timestamp evidence are ineligible.

The preparation worker ingests the file and the publisher saves native and bulk comparison counts. Keep the feed in shadow through the ten immediately preceding exchange sessions for the same source and query. Each session requires all listings to be accounted for, at least one genuine issuer-dependent comparison, and zero decision mismatches. Market-only rejections are recorded separately. `BOTTOM_FISHING_ISSUER_BULK_ACTIVE=1` permits fallback only after that gate passes. Verify the source's coverage, calculation definitions and distribution entitlement during integration.

## Bottom Fishing Screener 2

The separate bulk tile has its own results, history, owned receipts and optional OG assignment. Existing screener assignments still apply. The bulk scheduler and read paths consume local deliveries and PostgreSQL. They make no per-listing requests to public sites or brokers.

Keep the market in preview until a supplier authorizes Cred-X's use and the market passes shadow and archive validation. Set a private, deployment-managed absolute `BOTTOM_FISHING_BULK_ROOT`. For each market, set `BOTTOM_FISHING_BULK_INDIA_SOURCES` or `BOTTOM_FISHING_BULK_US_SOURCES` to comma-separated source IDs, in priority order. Each source ID is a lowercase slug. Omit the corresponding `BOTTOM_FISHING_BULK_INDIA_ACTIVE` or `BOTTOM_FISHING_BULK_US_ACTIVE` flag during shadow work. Set that flag to `1` to allow publishing only after source qualification. The ingestion directory must be writable only by the deployment-managed authorized feed delivery path.

- Write a normalized `<root>/<india|us>/<session>/<source>.json` object and its matching `<source>.sha256` sidecar. The sidecar contains the lowercase SHA-256 of the exact JSON bytes. Write both through temporary files and replace their destination paths. Retain each original input elsewhere under the supplier's storage terms. A mismatch during replacement will wait for the next poll.
- Each delivery contains `schema_version=1`, `market`, `session`, `source`, timezone-aware `market_as_of` and `available_at`. The latter represents original source availability for the specific revision. Do not substitute download time for it. Reuse this path for a later revision with its own checksum and availability time. An incomplete correction keeps the last verified receipt visible for review. The scheduler rechecks saved editions for the recent ten sessions.
- India requires `universe`, `venue_counts`, `prior_sessions` and data `rows`. Freeze both venue inventories with exchange, symbol, series, name and ISIN. Bind rows to the same listing and session. Source point-in-time consolidated issuer facts with filing publication and observation times, same-session final close and prior close, market-dependent values and the saved rule's required discovery inputs. Use adjusted history for patterns and provide explicit raw closes for the legacy MACD basis. See the validated `bulk_screen_india.Snapshot` schema.
- US requires the eligibility directory in `rows` and reconciled `venue_counts` for Nasdaq, NYSE and NYSE American. Each listing has venue, symbol, name, market cap and stable SEC identity. Provide the top 100 with `price_identity` and exactly 21 dated raw and adjusted closes. The declared `price_basis` is `split_dividend_adjusted`, with `actions_as_of` equal to the session date. See `bulk_screen_us.evaluate` and its fixtures for the normalized receipt.
- For an approved source/rule pair, write `<root>/<market>/qualifications/<source>/<rule_hash>.json` and its checksum. The rules fingerprint appears in the status API. Use `schema_version=1`, `market`, `source`, `rule_hash`, `reference_source`, `archive_receipt_sha256`, `verified_archive_sessions` and ten consecutive exchange-session `comparisons`. Each comparison records `session`, `compared`, `unresolved`, `mismatches`, `reference_sha256`, `candidate_sha256` and the candidate `available_at`. Obtain independent comparable verdicts and reconcile the evidence before creating this operator-reviewed receipt. Require 400 archive sessions per venue and verify the indicator windows separately. Approve each fallback feed under its own source ID. Never place mock inputs or comparison receipts in a production delivery directory.

Production acceptance should use the same published edition in standalone and OG. Verify the existing tile separately, a complete zero-match bulk edition in staging, a single-source failure, a restoration, and one corrected edition. Bulk results remain review only until the full frozen universe has been decided and the source passes its qualification checks.

### Private watchlists

The owner can run a 21-session price-reversal screen on up to 20 listings per watchlist. The private worker runs 20 minutes after the verified close, uses bounded retries, reuses a completed edition, and retains only derived screening results. A zero-match close is verified only when every watchlist listing was assessed. During an outage the board can show the latest verified close for the same watchlist with its original date.

India uses the owner's read-only Upstox Analytics Token and verifies NSE/BSE daily closes and corporate-action evidence. Use the approved secret launcher to configure the dedicated `BFS2_PRIVATE_UPSTOX_ANALYTICS_TOKEN` and `BFS2_PRIVATE_UPSTOX_OWNER_USER_ID` settings when the legacy token belongs to another account. US uses the existing owner's verified listing mappings, requesting delayed raw and split/dividend-adjusted SIP bars using the historical endpoint. Neither loader may borrow another account's credentials. Private receipts never participate in shared or OG screening and remain bound to the watchlist version and owner that produced them.
