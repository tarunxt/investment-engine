# Protective exit activation follow-up — India and US — 2026-12-25 IST

Scope frozen before edits at https://github.com/tarunxt/investment-engine/pull/1947#issuecomment-8055415322.
This is independent protective-risk review only; never place an order, buy a
feed, weaken containment, invent membership/cost/corporate-action evidence, or
activate a paid assessment above the written ₹5/workflow admission cap.

## Production baseline observed

Served revision d66f45b6e332c329e7884d910c715b44773bd943.
Authenticated Exit Scans: India 31/31 holdings, 30 exact shadow links, one
unlinked holding; US 25/25 holdings, 25 exact links. Both zero active levels
and zero active events; technical and threat activation blocked. Executed
trades after-cost archive India #2382 (workflow #357): 51 raw, zero guarded,
zero charge receipts linked to approved baskets; US #2387 (workflow #187):
10 raw, zero guarded, one receipt, zero linked. These are not complete
holdout cohorts. Christmas is a closed market day. Never promote yesterday's
quote or an IEX-only non-observation to market-wide clearance.

## Acceptance and regression

| ID | Engineering requirement | Verification and remaining gate |
|---|---|---|
| A1 | Frozen separate India/US after-cost replay; explicit market/listing/currency, decision-time support, received session bars, action and matched-charge receipts; conservative range/gap marks; immutable digest; no winner selected | Fixture tests compare independent cohorts, reject overlap/missing charge basis, future support, missing sessions and mismatched denomination. Real paired raw/guarded baskets and charge receipts still needed. Model assumes an unchanged frozen holding through horizon (not full ordinary-policy performance); report counterfactual marks, not executable fills, and require independent after-cost acceptance before activation. |
| A2 | Runtime admission renewal, independent of rebalance, exact owner, capture, lifecycle and same denomination; preserve original stop/history and unresolved event; explicit reviewed venue/session including US early close and DST | Fixture tests include changed policy/corporate action, wrong session/receipt, out-of-order calendar, idempotent renewal and cross-session breach; calendar normalization consumes a reviewed exact venue/date receipt, never infers open day. Real server adapter and current verified broker, calendar and continuity receipts still required. |
| A3 | Source and membership revalidation during live session; no purchases, no drop-in midpoint, no full US clearance using IEX | Runtime rejects stale, unqualified or mismatched capture/feed/calendar/trade, missing stored admission. Existing free-path source verification remains subject to owner account eligibility and exact trade data. |
| A4 | Durable urgent risk event/email independent of rebalance, repeat/recovery and acknowledgement semantics | Synthetic transactional tests. No genuine incident or delivery has been verified; require real qualified breach and observed prompt mailbox delivery (or separately authorized non-trading test distinct from real events); 48h no-rebalance proof. |
| A5 | Existing ₹5 admission, no broker orders, no paid provider/job, no containment change | No provider/SMTP dispatch or new scheduler is enabled by this patch. Paid threat admission awaits written price proof. |
| A6 | CI, merge, served SHA and owner-scoped India/US UI/API parity | Run protective runtime regression tests and established release workflow. Record actual served fingerprint, both responses, active/blocked counts and rollback readiness; do not substitute CI green for deployed service proof. |

Deployment of replay/renewal helpers is **not** live monitor activation. The
functions are trusted domain operations, not public endpoints permitting users
to attest prices, calendar, calibration or membership. Track any future
activation separately with the real evidence and precise measured latency.

## Protective historical coverage controls - 25 December 2026

These extend the existing 25 December retrospective controls; their adoption
is not an audit completion or a live-monitor activation. Preserve concurrent
Threat Analysis, US directory PR #1953, mobile #1948 and navigation #1952 work.

| Existing control | Recurring acceptance, both India and US |
|---|---|
| REG-A5-03 | Reconcile every frozen listing by venue, ISIN or security/MIC/share-class and currency. Record raw/contiguous/adjusted counts, date range, special-session calendar close, source and actual receipt/normalization vintage, action interval and missing exact sessions. Reparse an official venue file for a wrong close label into a new version; never relabel an old receipt or borrow NSE prices for BSE. A complete 60-session adjusted ending window is sufficient when older action evidence is absent. Reject 59 bars, duplicates/conflicts, missing final close, stale or future receipt, invalid OHLCV, unresolved action basis, and genuinely short history. |
| REG-A7-03 / REG-A7-04 | Preserve original Stage 1/2 roster, Stage 3 input, all four numeric attempts and their digests. Recover holdings first and retain every candidate in a separate input-bound research receipt. Each card must reconcile total = held + contenders = supports + setup N/A + evidence pending; unconfirmed or failed setup thresholds with valid history are N/A, not missing input. No Run/Pause/Kill or ordinary score/strategy changes. |
| REG-A10-03 | Independently check Wilder ATR14 on at least 60 adjusted completed sessions, support date, exact source/adjustment vintage, and predeclared sensitivity scenarios. US split-adjusted captures must be coherent; a later short refresh cannot fracture an earlier full capture. A post-decision US adjustment vintage without an explicit split witness is inadmissible. Shadow support, uncalibrated candidate research and calibrated active stop are distinct. After-cost independent holdout, qualified market/session/entitlement, tick and lifecycle admission remain mandatory. |
| REG-A11-01 / REG-A11-03 | Bound and deduplicate free recovery requests, keep per-listing HTTP/entitlement failures, append normalized provenance and immutable research revisions, retry safely without changing source attempts. Verify exact reviewed/served SHA and authenticated refreshed scorecard plus Exit Scans readback in each market. A changed current capture must not inherit another run's research. Preserve manual audit cadence, existing schedulers, containment, alerts and broker/order controls. |

Regression suite: `backend/tests/test_protective_history.py`, existing protective
math/runtime, portfolio risk and market archive suites. Operator procedure:
`scripts/recover-protective-history.py --owner-id OWNER --portfolio india|indmoney_us --revision-id REVISION [--repair]`.
No new paid provider, subscription, alerts or activation path is introduced.

Protective history acceptance follow-up: freeze request creation, routes and
shared read-projection clocks consistently in offline scheduler fixtures.
Verify queued-before-deadline and explicit failed-after-expiry in both markets;
never extend production expiry to accommodate a fixture. The requirement and
live evidence crosswalk is `docs/audits/protective-history-acceptance.md`.
