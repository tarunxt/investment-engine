# OG final sizing acceptance — India #361 / US #192 (26 Dec 2026)

Run #361 final #3477: 105 scored listings; six buy/add signals but zero suggested buy quantities. Rule-only OG intentionally does not run Rebalance, so the legacy Stage 4 sizing path searched an absent card. US #192 did not reach Stage 4: same shared OG path is applicable only after verified Stage 2 recovery.

- [ ] Exact new candidate head: India and US rule-only mean preserves scores/ranks, uses existing native-currency sizing version, integer India and fractional US precision, no generic margin/wallet or sale-proceeds funding, unchanged reserve and concentration cap.
- [ ] Closed-session price: only exact server archive listing, identity, currency, provenance, appropriate price basis and actual receipt at/before frozen decision cutoff. No model/CSV substitution, cross-venue substitution, or after-cutoff/older-session borrowing. Missing prices/cash/valuation are explicit blockers.
- [ ] No order-eligible quantity until pending selected scorecards complete. Incomplete inputs, US research-only snapshots, unresolved holdings, and subsequent basket eligibility/anti-churn remain blocked. No order execution.
- [ ] Existing historical final documents are immutable. Newly calculated final pins version in policy digest. Review older results against original evidence without changing historical snapshots or initiating a paid run.
- [ ] Run exact-head regression, entire existing suite and deployment check.
- [ ] Verify served backend/frontend build, authenticated India and US Stage 4 and V1/V2/preview reconciliation, progressive versus final, refresh and persistence. If actual data cannot satisfy price/identity/cash/Stage 2 gates, record blocker rather than forcing a trade.
- [ ] Keep existing Technical Protection 60-session and screener 127-session gates, containment, no paid calls, no new orders or security access changes. No changes to ranking or anti-churning thresholds.
- [ ] Update both Master Excels and relevant PDF after observed production evidence, distinguishing engineering from live acceptance.

Status: candidate engineering only; tests, release, and production evidence required.
