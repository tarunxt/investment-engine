# India Bottom Fishing closing reliability

The publisher freezes the market session and listing master. The preparation worker stores final exchange closes and exact Upstox history windows in Postgres. It retains consolidated issuer observations with their original observation time. Pre-close observations contribute statement ratios. Market-dependent ratios require a same-session observation at or after the close.

The saved closing edition records query and discovery accountability, the input manifest revision, and exchange-file checksums. A provider cooldown leaves price and discovery recovery eligible. The latest verified edition is retained as a dated review result. Incomplete and external-only results contribute zero candidates to new Stage 2 manifests. An unavailable Bottom Fishing input defers within 60 seconds in new OG workflows.

## Deploy and verify

- Apply the standard full-stack release so the new Postgres migration runs before worker startup.
- Inspect the standalone screen and an OG screen result for the same session and query. Compare the closing edition ID and counts. A valid zero result shows verified coverage.
- Check backend logs for delayed editions and preparation errors. Inspect the two evidence tables by the affected session and the publishing account's closing receipt by its edition ID.
- Set `BOTTOM_FISHING_DURABLE_CLOSE=0` and restart the backend for a reversible rollback to the previous preparation and storage path. Retained observations remain available for investigation.

## Bulk issuer source

An approved integration can place a normalized snapshot at the deployment-managed path `BOTTOM_FISHING_ISSUER_BULK_FILE`. The feed provides the complete JSON object before the closing publisher starts.

Each file includes `schema_version` (1), `source`, `session` (exchange date) and `rows`. A row includes its `isin`, timezone-aware `observed_at`, `basis` (consolidated), and `values`. Supported values are `sales_3y`, `profit_3y`, `roce`, `operating_cash`, `leverage`, `quarter` (such as Sep 2026), `cap`, `high_52w` and `low_52w`. Use the units and calculation convention of the saved query. Put corrected source data into the next reviewed snapshot.

The preparation worker ingests the file and the publisher saves native and bulk comparison counts. Keep the feed in shadow through ten qualifying exchange sessions for the same source and query. Each session requires full comparison coverage and zero decision mismatches. `BOTTOM_FISHING_ISSUER_BULK_ACTIVE=1` permits fallback only after that gate passes. Verify the source's field definitions during integration.
