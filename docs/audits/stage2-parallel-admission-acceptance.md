# Stage 2 independent Swing admission — India and US

## Regression and contract
PR #2002 serialized browser Swing admission on selected rule outputs and required completed rule receipts on the server. A standalone Swing is now admitted concurrently with the rule batch, with the existing Stage 1, model/provider, cost, containment, cancellation and idempotent run checks. Selection identity is frozen independently of completion. The existing complete-source execution gate and #2006 terminal saved-source analysis-only merge and parameter handoff remain unchanged. A fresh India capture that has still not arrived after 30 minutes is frozen as a failed receipt; accepted siblings remain eligible under the existing evidence rules. This permits the existing 12-minute single relay retry without making a missing CSV an unbounded wait.

The old observer is not authorized to start a job. No production paid test or new workflow is part of verification. A failed terminal run may only use existing saved-source recovery; no paid restart. A release must be held while the production safety preflight is nonzero or effective containment is unverified.

## Evidence, 28 December 2026 IST
- Base production and main SHA: 6397372179d03d214feefbfb35255f3bfe57b2bb.
- India #364: parent processing at Swing; sync completed; zero saved runs/jobs/usage attempt events at read-only check.
- US #195: parent failed at Swing; sync completed; one terminal rule receipt and batch; zero saved runs/jobs/usage attempt events. Saved history shows Nasdaq listing-directory timeout, no validated directory and Swing not launched.
- Scoped production preflight returned four active job rows and one active free-screener receipt across the host. Deployment is not yet safe. No live restart or order was performed. Base env inspection alone is not proof of effective containment.
- Local focused backend: 30 tests passed. Broader run: 418 passed, 5 unavailable due to missing fakeredis dependency (CI installs it). Local frontend: 149 tests passed, including explicit spend-refusal and runtime resilience tests.
