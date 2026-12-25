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
