# Pairwise release validation

Use the Pairwise history page for each portfolio to review saved evidence. The read-only validation endpoints use the signed-in owner and selected portfolio. Ranking previews use a saved Stage 4 final and its frozen revision and scorecard attempts. They neither dispatch model work nor publish a basket.

| Evidence | Review |
| --- | --- |
| Cost and runtime | Compare identical frozen revisions, eligible edges and executed model. Separate complete provider bills from tariff and job estimates. First scored time begins at the saved attempt record. Missing historical milestones or provider bills leave the relevant gate pending. |
| Comparison design | Replay 8, 16 and 24 pairs per batch, packet reuse and Balanced graph coverage. Prompt size is measured in serialized bytes. Position balance is simulated and reversal agreement requires both archived verdicts. |
| Ranking | Compare the saved final with rules-only, selective judging, Bradley–Terry and Stage 4 without Pairwise. Check each listing's saved and candidate score, action and quantity. The paid-pair figures in this replay are simulated. |
| Forward performance | Compare the matched five-name baskets at the next archived market open. The report uses completed sessions, normalized price archives and modeled one-way trading costs. Four weeks is the primary decision window. The 2-, 8- and 12-week results provide context. |

Qualification is per market. Require complete listing reconciliation with zero losses of previously scored listings, at least 20 distinct decision sessions with 90% top-five agreement and at least 20 mature matched primary-window outcomes. The lower bound of the 95% interval for candidate minus incumbent net return must be at least −0.25 percentage points. The worst paired drawdown difference must be at least −1 percentage point. The compact prompt needs at least five comparable frozen market sessions for each of actual billed cost and time to the first persisted scored table. Targets are at least 50% improvements in median paired cost and p95 latency.

Before any active scoring change, review the account's missing judgments, graph support, position-bias evidence and Stage 4 action changes. Schedule and approve canary spend per portfolio. Keep use of the existing ranking for live scoring until that portfolio clears the gates and its canary is reviewed. Store the original method and exact evidence lineage with all canary artifacts so an affected portfolio can return to its previous scoring method without changing archived finals.
