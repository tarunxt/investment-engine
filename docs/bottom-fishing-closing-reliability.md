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
