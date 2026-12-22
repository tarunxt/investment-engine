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
