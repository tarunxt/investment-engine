# OG Chart & Risk Replay

Open Run Details and expand **Chart & Risk Replay**. The replay reads the
original owned workflow final, its pinned manifest, the exact risk snapshot
when available, and independently verified forward marks. The cutoff limits
which decision evidence can enter the replay. Forward marks are processed
separately. A historical run can have no verified forward marks or entry
observations. Existing 20-session observations remain readable when 1- and
5-session prices are absent.

An opening reference separates the gap from the change after the open. It
does not prove an executable fill or trading costs. The browser's explicit
Entry details and estimate reviews contribute observations, not broker
orders. Keep reviewed execution studies with the release record.

## Optional pilot review

Leave the basket in Advisory until a reviewed holdout contains at least ten
distinct completed sessions for the specific account and market. Verify
prospective Ready inputs, the outcomes at all three horizons for those
listings, and the unchanged advisory basket fingerprint. Record wait cases
too. Execution verification must account for the observed available price,
liquidity, spread, fees and slippage.

Set `CREDX_CHART_RISK_REPLAY_REVIEW_PATH` to a deployment-managed JSON
file only after the review. Use the top-level key `<account_id>:india` or
`<account_id>:indmoney_us`. Each review has the replay `version`, the
`entry_policy`, the predeclared `holdout_started_at` and a `samples`
array. Each sample has these fields:

- `sequence`, `final_id`, `input_hash` and `outcome_hash` from the saved replay
- `ready_rows`, `sourced_ready_rows` and `wait_rows` counts
- `before_fingerprint` and `after_fingerprint` for identical advisory drafts
- `unexplained_order_edits` equal to zero
- `review_artifact_hash` for the recorded execution and preview evidence
- `execution_evidence_verified` true only after review of that evidence

The server checks sample identity, coverage and hashes against the account's
own saved runs before enabling anything. The market-specific allowlist
`CREDX_BASKET_SELECTION_PILOT_ACCOUNTS` also requires separate authorization.
Keep these settings out of the committed app and leave them empty by default.
Setting `CREDX_CHART_RISK_REPLAY_ENABLED=0` disables the replay and closes the
pilot gate.
