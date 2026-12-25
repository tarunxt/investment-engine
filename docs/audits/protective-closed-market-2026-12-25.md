# Protective exits: closed-market acceptance (25 Dec 2026 IST)

Frozen scope: [prior acceptance checklist](https://github.com/tarunxt/investment-engine/pull/1949#issuecomment-8056769663).
Base: 0b9a02418daaf4cfabd5cc29dcb4582eb076882b. No order, provider purchase,
paid model, security rule, schedule admission or recovery-mode change.

| Requirement | Acceptance / prevention |
|---|---|
| Held roster | Separate immutable receipt tied to the saved capture and input revision, explicit exact-identity gaps; 31 India and 25 US in the observed saved roster, not a guarantee of current holdings. |
| Research formula | Predeclared exploratory multiplier grid 0.5/1/1.5/2; Wilder ATR14 over already verified completed daily bars; floor((support-max(k*ATR,tick))/tick)*tick. No selected multiplier. Exact INR master tick with existing six-hour freshness, exact ISIN and source; no US assumed tick. No positive level means unavailable. Never activate from research. |
| Shadow linkage | Preserve original scorecard/receipt; separately recover exact held listing from archive at original cutoff only; no transfer across venues and no invented historical entry. Persist all four card results (including N/A/unverified) for every saved roster row. Repeated POST returns the same receipt; GET reads only; no quote/source network calls. |
| Membership | Reconcile current saved owner/capture, exact row, identity, and positive units before existing admitted quote adapter; reject absent, duplicate, changed units/identity, capture replacement; renew only with reviewed lifecycle/denomination/policy/entitlement and exact regular session receipt. |
| Replay | No fabricated costs, hypothetical live fills, look-ahead or calendar substitution. Current observed India #2382 (51 raw/0 guarded), US #2387 (10 raw/0 guarded), no matched charge receipts on either; one US charge receipt not linked. Independent frozen replay remains gated, not a completed real study. |
| Mail | Isolated retry and idempotency tests stay required. Existing production recovery and private mail admission remain closed. Never make a fake protective event to test SMTP. Written dedicated non-incident test route/admission and real mailbox receipt required before declaring production test delivery. |
| Session | Existing 30s monitor / 15s outbox only after admission, no forced live test on a holiday. IEX absence cannot demonstrate consolidated no-risk. Record next regular session verification separately; require genuine incident and 48h operation without rebalance to accept. |

Automated tests: test_protective_runtime.py (shadow grid and membership),
test_portfolio_risk.py (immutable separate receipt and existing provenance).
Production approval requires deployed SHA, route read-back, both markets,
refresh parity and persisted receipt ID. Do not count fixture alerts or
calculated sensitivity as active protection.
