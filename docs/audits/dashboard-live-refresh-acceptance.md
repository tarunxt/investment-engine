# Dashboard regular-session latency and completeness regression

Scope frozen 22 Dec 2026: Zerodha India and INDmoney US daily performance,
portfolio movers, and benchmark cards. Historical cumulative P&L calculation
and trading paths are unchanged.

| ID | Prevention / acceptance | Automated evidence |
|---|---|---|
| A1 | Publish source-verified benchmark observations as soon as their collection completes, independently of holdings. Target first available observation within 5–15 s; provider latency is not a guarantee. | test_benchmarks_checkpoint_before_us_holdings_complete |
| A2 | 15 s refresh attempts for registered owners while their exchange is open; preserve per-symbol cache leases and shared provider Retry-After; never retry faster than a provider allows. | test_regular_session_and_close_windows_for_both_markets |
| A3 | Independent read-only Redis due queue and consumer relay; no AI slot, restored financial queue, new credentials, or new provider subscription. Existing Celery path is only a startup/outage compatibility fallback. | test_recovery_selection_does_not_expand_celery_transport; test_api_reads_cached_quote_and_do_not_enqueue_ai_when_relay_available |
| A4 | Benchmark checkpoint preserves portfolio evidence and source timestamps; US Yahoo and IEX requests run concurrently. | test_benchmarks_checkpoint_before_us_holdings_complete; test_yahoo_does_not_wait_for_iex |
| A5 | Authenticated market registration persists in existing Redis; active user revalidated on dispatch. Periodic server capture works with browser closed after registration; final close starts at verified close + 15 min, retries bounded, explicit later lookups remain possible. | test_market_queue_first_read_and_background_ticks_without_browser; test_inactive_owner_not_refreshed_and_sweep_coalesces |
| A6 | Show verified quote levels even absent previous close; coverage counts distinguish prices vs daily changes; no aggregate daily P&L until all positions have previous closes. Preserve previously complete same-snapshot evidence, label delayed quotes. | test_dashboard_regular_session; test_complete_portfolio_wins_over_partial_and_does_not_regress; test_us_daily_and_total_estimates_require_complete_quotes |

### Production acceptance (required separately from CI)
- Confirm served build SHA and health; verify recovery-only queue/transport policy stays intact.
- During each regular trading session, measure first visible verified mark and complete
  portfolio from a cold session, then measure subsequent refresh and quote age.
- Close browser after registration; confirm new worker refresh log and cache timestamps
  while closed, reopen and observe current coverage. Verify final close after the delay.
- During partial provider failure, verify index levels, individual movers, coverage,
  unavailable aggregate and source timestamps. Inspect dedicated worker log lines for
  duration, benchmark count, holding coverage, provider cooldown, and deadline failures.
- Confirm no new paid requests, broker writes/orders, or general financial worker
  activation. No database migration; rollback restores existing Celery/UI behavior.
- Escalate repeated first-quote latency above 15 s or zero coverage after three
  eligible refreshes; compare quote-provider timestamps against collection and
  queue timestamps. Do not claim provider-driven live quote freshness from cached data.

## Holdings distributions — India and US (23 Dec 2026)

Baseline: the authenticated dashboard's India distribution GET returned HTTP 504
at about 4.03/4.11 seconds, blocking Combined charts while US charts rendered.
The request was doing 90-day holdings/history reads and historical final-action
JSON expansion synchronously on every evidence poll. Market-provider evidence
already had a worker; the heavy database path did not.

| ID | Acceptance / prevention | Automated evidence |
|---|---|---|
| D1 | One owner-scoped latest holdings read; history, FX and action JSON materialization must not run in the GET, even with a cold/empty cache. Both markets return verified saved amounts immediately; missing detail is explicit. Target warm GET <1 s, never extend the proxy timeout to disguise the issue. | test_fast_distribution_reads_never_expand_historical_rows_and_coalesce |
| D2 | Market/snapshot/capture identity isolates cache and coalesces refresh across tabs. Saved-only polls must not dispatch provider work. New snapshots never inherit another capture's action tags. | test_fast_distribution_reads_never_expand_historical_rows_and_coalesce |
| D3 | Per-section task deadlines/logging, retain prior dated successful history on failure, never re-label stale results as current. | test_materialization_keeps_previous_section_on_failure |
| D4 | Reuse dated public verified cap/industry observations, preserve source identity, expire observations by their source age. | test_cap_and_industry_reuse_respects_source_age_and_preserves_provenance |
| D5 | Rendering survives failed transient refresh; retry independently, display last saved capture date and incomplete classification status. Broker portfolio distribution read uses the same path; lazy basket calculation only near its chart. | TypeScript check; dashboard rendering and basket calculations regressions |
| D6 | Post-commit warming is cache-only/SQL-only for recently registered readers, coalesced by revision. No additional paid provider subscriptions, AI or broker writes/orders; no schema migration. | test_warm_saved_distribution_is_registered_coalesced_and_provider_free; deployment and live receipts |

Production acceptance separately: reload authenticated dashboard, capture HTTP
statuses/durations and compare India/US/Combined holding totals to saved broker
captures, verify both display styles and allocation history, then refresh and
reopen. Check explicit pending/failed historical detail and original as-of
times; verify repeated tabs do not dispatch duplicate worker work. Measure cold
and warm reads, inspect worker materialization timing and no 504s. Targets
are not claims until measured in production. Rollback reverts code; cache keys
remain isolated and expire, no DB schema or trade state changes.

### Distribution follow-up regression acceptance
- D7: Broker-specific INDmoney charts use native USD for all amounts, detail
  rows and tooltips in every display style. Zerodha and INR-converted dashboard
  charts remain in lakhs; US-only order estimates remain USD. Test native
  currency with non-zero inputs and amount masking.
- D8: Historical FX gaps may use existing verified exact-date public USD/INR
  observations where a daily portfolio rate is absent. No new provider call,
  cross-date FX carry or inferred cash. Require both markets before displaying
  a combined allocation. Explain each unavailable input in history and check
  historic rate and broker capture provenance separately. Do not reactivate
  blocked recovery-mode schedules simply to backfill historical gaps.

### Benchmark previous-close and cumulative endpoint acceptance
- A7: For every default and selectable India/US benchmark, recover the exact
  previous trading session close from independently identity-validated historical
  observations when the regular-session quote lacks it. A verified cached close
  remains usable during provider cooldown; never substitute today's partial
  bar, a different index, or an earlier session. Verify the level, quoted
  timestamp and percentage against the dated close. Test the stale-cache
  retry lease and shared Retry-After during provider failure.
- A8: Benchmark cumulative endpoints update independently of holding-price
  completeness. Preserve finalized historical points, refuse to compound across
  a missing preceding benchmark point, leave portfolio gaps/counts unchanged,
  and ensure reloads and repeat processing do not double-compound an index.
- Production: check Nasdaq Composite, S&P 500, Dow, Nifty 50 and Sensex daily
  percentages and cumulative chart endpoints in an authenticated dashboard.
  Check both current and previous completed sessions, source timestamps and
  delayed quotes; inspect previous-close miss logs and provider cooldown.
  A missing date must display unavailable rather than a fabricated percentage.
