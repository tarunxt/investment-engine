# Audit 7 — OG Place Order Basket anti-churning acceptance

Scope: Zerodha India and INDmoney US OG scorecard-mean workflows, exact owned saved final, latest broker holdings, current verified market calendar/chart archive, reconciled execution ledger. Existing Swing and unrelated manual order flows are not changed. Never submit a live broker order during verification.

## Reproduce and verify
- Compare saved Stage 4 action and trade eligibility with raw model weight/quantity and the separately guarded draft. A rank-only zero target must not force liquidation. Record both final IDs and actual snapshot IDs.
- Test 10 completed exchange-session FIFO lot protection, including top-ups and holidays; do not count a purchase session, repeated same-day scans, or intraday score observations as separate confirmations.
- Require matched purchase final, original score methodology and covered components, an eight-point deterioration, and two consecutive completed-session observations. Unavailable or changed evidence is an explicit review state.
- Test threat evidence receipt, source, cutoff, listing identity and categories. Missing/stale threat coverage is not clearance; severe verified threats and generic support breaks are urgent manual reviews, not automatic orders.
- Verify original setup invalidation from comparable corporate-action-normalized completed bars and original setup tags. No inferred invalidation without archived evidence.
- Test ranking buffer (entry cap + 10), same-issuer identity, replacement score advantage disclosure, no replacement on an unverified net benefit, recent sale protection.
- Verify 1 percentage-point minimum meaningful trade, 5% available cash reserve, 10% max position weight and 10% executed weekly sale cap; no hypothetical proceeds; no forced sales when already above stock cap. Fractional US and whole India rounding.
- Test hidden/shown anti-churning columns, scoped preference persistence, raw and guarded action/amount distinctions, loading and unavailable states. No selected or editable blocked row; validate aggregate quantities/cash on backend including frozen approval and protected/publisher paths.
- Reopen and refresh both markets; inspect user-visible errors and network response. Validate no stale final or another owner's data, and no submission during review.
- Freeze only test-fixture approvals; verify policy version, final ID, snapshot ID, evidence and decisions remain in immutable receipt.

## Required release gates
- Production read-only preview against latest live snapshots and archived evidence for both portfolios.
- Record accepted, blocked and manual-review outcomes, reconciliation coverage, verified session dates, quote sources, budget usage, and before/after turnover; no fabricated results.
- Confirm budgeted, source-grounded recurring threat assessment independently of Stage 4 score aggregation, including evidence coverage and failures; ensure no hidden paid calls on basket open.
- Calibrate thresholds with out-of-sample historical replay (after costs) before changing defaults. A projected replacement score gap is not a verified net benefit.
- Confirm actual live regression after deployment; do not mark closed on unit tests alone.

Initial local implementation does not establish that recurring threat generation, complete archived coverage, or historical replay/calibration are operational. Release status remains open until every applicable gate has evidence.

### Independent risk queue and historical diagnostic
- Verify owner and market opt-in is persisted, off for other accounts, optional to disable, and finite (INR 5 per workflow, still subject to the shared run and daily ceilings).
- Reopen the basket without enabling risk: no new model job. With opt-in, fresh saved OG final can admit one exact-revision attempt; a stale cutoff or unverifiable pricing blocks dispatch. Verify restart relay and no scorecard rank mutation, duplicate jobs or broker orders.
- Historical FIFO screen counts actual sale fragments inside the protection window over up to 30 completed sessions. Check missing/ambiguous lots and notional against the broker ledger; 10/25 bp fees are sensitivity only, not actual charges or net counterfactual performance.
- A full after-cost benchmark still requires point-in-time comparable prices, corporate-action histories, actual costs and correct historical raw/guarded decisions. Do not infer a positive performance benefit from the protection diagnostic.
