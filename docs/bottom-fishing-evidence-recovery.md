# Bottom Fishing evidence and queue recovery

Current closing editions retain the official price/candle cutoff in `market_as_of`.
They may fill missing issuer observations later that same day; the separate
`original_results.issuer_evidence_as_of` records the actual evaluation timestamp.
These are current closing editions, not historical point-in-time backtests.
Historical editions do not fetch undated issuer pages after their cutoff.

Cold issuer recovery processes at most 120 companies per batch with three concurrent
requests and an 80-second deadline. Missing data remains unknown. The current close
can retry five-minute batches until the session date ends, including later passes
after a provider backoff. Imported closing results retain their three-retry limit.
Quotes retain completed batches if later batches time out, within a 35-second budget.

Manual review sync stores its Celery task ID and queue timestamp on the existing
request. A five-second result wait requeues the review without submitting another
broker task. Fifteen minutes without a result becomes an explicit worker/history
diagnostic. Both full reviews and selected Sync runs use this path. No order is sent.

A verified rejection of the support setup is an assessed `no_setup` outcome, with
no invented numeric factor score. Only missing evidence contributes an error or
unassessed count. The board derives the same interpretation for historical saved
outputs while preserving their frozen records. Existing profile scoring rules stay
unchanged.

Regression checks cover closing versus historical evidence, partial quote batches,
queue reuse/deadline/success, rejected versus unknown support setups, and historical
board projection. Existing query, manual review, scorecard board and audit-evidence
tests cover compatible execution and saved outputs.
