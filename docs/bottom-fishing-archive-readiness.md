# Bottom Fishing archive readiness

The archive report evaluates the latest 400 completed sessions independently for NSE and BSE. It reads a single Postgres snapshot and checks each date against the exchange-specific session, official file location, retained checksum and normalized bars. The default mode combines the bundled reviewed 2025–2026 exchange notices, retained evidence and cached exchange calendars. It can run while the closing publisher is idle or recovering.

| Session status | Meaning |
| --- | --- |
| `verified` | The exchange receipt is valid and the matching bar count meets the receipt’s stored count. Older receipts without a bar count require at least one verified bar. |
| `receipt_missing` | No receipt is available for the scheduled exchange session. |
| `bars_missing` | The receipt is valid and some or all of its expected bars are absent. |
| `invalid_receipt` | The receipt’s timestamp, source, checksum or quote count needs review. |

`raw_indicator_history` counts frozen screener listings with a venue- and ISIN-matched bar for each of the preceding 100 sessions. It uses the screener’s NSE preference for equivalent listings and shows the number of available sessions for each listing with a gap. An unavailable frozen universe or calendar yields an unknown eligibility count. This measures raw archive coverage. Each strategy and indicator still applies its own history, adjustment and decision rules.

## Check and resume

From the deployed repository in the application’s backend environment, run the command as the application service user. Replace the example date with the target exchange session and keep the same date for a backfill batch.

```bash
cd "$APP_ROOT/backend"
source "$APP_ROOT/deploy/no-docker/load-env-file.sh"
load_env_file /etc/investor/backend.env
PYTHONPATH=. .venv/bin/python scripts/report_bottom_fishing_archive.py \
  --through 2026-12-02 --require-ready > /tmp/bfs-archive-2026-12-02.json
```

Exit code 2 means that one or both venues have fewer than 400 verified sessions. See `calendar_sessions`, `verified_sessions`, `status_counts` and the date ledger for the affected venue. `calendar_event_years` identifies the years with reviewed, stored or supplied dated venue events. Supply additional reviewed exchange events using `--calendar` where needed. The input is a JSON array of objects with `date`, `closed_exchanges` and `open_exchanges`, using the same format as Upstox’s published calendar. Special sessions include `exchange` and epoch milliseconds in `end_time`. Keep the reviewed source record with the generated report.

To collect public evidence, rerun with `--collect 8` for up to eight venue-date attempts. The collector skips leased dates and prioritizes untried dates, then the least recently attempted. Attempts are recorded independently of verified evidence. The preparation worker shares the same 30-minute date lease. Successful downloads and their normalized bars remain in Postgres between invocations. Repair of an existing receipt requires the original exchange archive checksum. Changed or invalid archived evidence stays visible for review.

Run the read-only command again after collection and require `archive_ready=true`, 400 verified sessions for each venue, and review the separate 100-session eligibility counts. Store the resulting JSON with the dated release evidence.
