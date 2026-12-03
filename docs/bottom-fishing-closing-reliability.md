# India Bottom Fishing closing reliability

The publisher freezes the market session and listing master. The preparation worker stores final exchange closes and exact Upstox history windows in Postgres. It retains consolidated issuer observations with their original observation time. Pre-close observations contribute statement ratios. Market-dependent ratios require a same-session observation at or after the close.

The saved closing edition records query and discovery accountability, the input manifest revision, and exchange-file checksums. A provider cooldown leaves price and discovery recovery eligible. The latest verified edition is retained as a dated review result. Incomplete and external-only results contribute zero candidates to new Stage 2 manifests. An unavailable Bottom Fishing input defers within 60 seconds in new OG workflows.

Durable MACD windows and official closes can settle a listing before an issuer request is needed. Closing retries combine only fields whose observation times and fiscal periods permit it. A verified consolidated filing already collected by the filing archive brings the issuer forward in the existing bounded preparation queue. Coverage of that signal follows the filing archive's coverage.

The full-market publisher and market-dependent issuer fields allow for the cash closing auction. On regular sessions, the verification clock uses 15:35 IST from 3 August 2026 and 15:45 IST from 7 December 2026. Saved timestamps for the continuous-session candle keep their established meaning. [NSE closing auction timing](https://www.nseindia.in/static/products-services/closing-auction-session) · [NSE revised auction FAQ](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf)

## Deploy and verify

- Apply the standard full-stack release so the new Postgres migration runs before worker startup.
- Inspect the standalone screen and an OG screen result for the same session and query. Compare the closing edition ID and counts. A valid zero result shows verified coverage.
- Check the screen's verification timestamp against the session close. The target is close plus 45 minutes, with a recovery deadline at plus 90 minutes. A pending edition past the deadline appears as overdue and the publisher logs a warning. First verification times are preserved across corrections.
- Check the backend `request_performance` entries for successful GETs to `/runs/scorecards/india/bottom-fishing`. Use the full `total_ms` observations for warm shared reads and report the sample size and p95 against the two-second target. Compare database query counts before and after release. A sample while evidence is pending measures response time, while a verified edition provides a separate measurement.
- When a verified close arrives with corrected market evidence, confirm the prior edition remains available for review and that a corrected revision becomes actionable only after query and discovery coverage have both passed again.
- Set `BOTTOM_FISHING_DURABLE_CLOSE=0` and restart the backend for a reversible rollback to the previous preparation and storage path. Retained observations remain available for investigation.

## Bulk issuer source

An approved integration can place a normalized snapshot at the deployment-managed path `BOTTOM_FISHING_ISSUER_BULK_FILE`. The feed provides the complete JSON object before the closing publisher starts.

Each file includes `schema_version` (1), `source`, `session` (exchange date) and `rows`. Assign a new `source` identifier when a supplier, calculation convention, or normalization changes so the replacement earns its own validation history. A row includes its `isin`, timezone-aware `observed_at`, `basis` (consolidated), and `values`. Supported values are `sales_3y`, `profit_3y`, `roce`, `operating_cash`, `leverage`, `quarter` (such as Sep 2026), `cap`, `high_52w` and `low_52w`. Use the units and calculation convention of the saved query. Put corrected source data into the next reviewed snapshot.

The publisher retains each observation timestamp. Statement fields older than seven days from the declared close are excluded. Market-dependent fields require an observation on the declared exchange date at or after the closing auction. Snapshots without this timestamp evidence are ineligible.

The preparation worker ingests the file and the publisher saves native and bulk comparison counts. Keep the feed in shadow through the ten immediately preceding exchange sessions for the same source and query. Each session requires all listings to be accounted for, at least one genuine issuer-dependent comparison, and zero decision mismatches. Market-only rejections are recorded separately. `BOTTOM_FISHING_ISSUER_BULK_ACTIVE=1` permits fallback only after that gate passes. Verify the source's coverage, calculation definitions and distribution entitlement during integration.
