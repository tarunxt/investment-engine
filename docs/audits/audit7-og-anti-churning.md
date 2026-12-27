# Audit 7 — OG Place Order Basket anti-churning acceptance

Scope: Zerodha India and INDmoney US OG scorecard-mean workflows, exact owned saved final, latest broker holdings, current verified market calendar/chart archive, reconciled execution ledger. Existing Swing and unrelated manual order flows are not changed. Never submit a live broker order during verification.

## Reproduce and verify
- Compare saved Stage 4 action and trade eligibility with raw model weight/quantity and the separately guarded draft. A rank-only zero target must not force liquidation. Record both final IDs and actual snapshot IDs.
- Test 10 completed exchange-session FIFO lot protection, including top-ups and holidays; do not count a purchase session, repeated same-day scans, or intraday score observations as separate confirmations.
- Require matched purchase final, original score methodology and covered components, an eight-point deterioration, and two consecutive completed-session observations. Unavailable or changed evidence is an explicit review state.
- Test threat evidence receipt, source, cutoff, listing identity and categories. Missing/stale threat coverage is not clearance; severe verified threats and generic support breaks are urgent manual reviews, not automatic orders.
- Verify original setup invalidation from comparable corporate-action-normalized completed bars and original setup tags. No inferred invalidation without archived evidence.
- Test ranking buffer (entry cap + 10), same-issuer identity, comparable replacement score advantage against the eight-point threshold, no replacement on an unverified net benefit, recent sale protection.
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

### Historical outcome acceptance (India and US)

- Count each frozen listing/session/identity request once. Expose distinct exclusion counts for immature/calendar windows, benchmark failures, stock price provenance/volume, corporate-action coverage and return continuity. Missing is not a zero return, a bad trade, or proof of a failed thesis.
- For US, first validate the newest-per-session view; if its adjusted-price capture is mixed or incomplete, select a bounded older independently complete capture by evidence coverage/receipt chronology, never by observed return. No future receipt or cross-capture stitching. Prioritize pinned completed OG buy signals while retaining a full public-universe sweep.
- For India, rotate contiguous calendar-day corporate-action partitions of at most 30 days, retaining independently observed, verified NSE receipts. Every required calendar day and exact venue candle remains mandatory; a failed request is not an empty action ledger.
- Require chronologically separated, point-in-time raw/guarded policy decisions, verified transaction costs, comparable completed windows and a genuine untouched holdout before changing policy parameters. A recommendation gross-return table or FIFO protection sensitivity alone cannot calibrate the anti-churning strategy.
- The DeepSeek public USD rate card is not a verified account-specific all-in INR request ceiling. Keep paid risk-only admissions blocked until an enforceable valid ceiling with documented tool, tax and FX treatment is verified; do not substitute an indicative FX estimate or historical average charge.


### Direction-specific protection and year rollover (2026-12-22)
- Reproduce the 41 raw sales/trims and 30 raw new entries from India OG #346 / US OG #171 using the saved final and owner-scoped broker ledger; never assume a blocked sale should be forced. Keep raw model target distinct from executable draft.
- A verified Add more is not a disposal: a recent open purchase lot or unavailable historical purchase-score comparison alone must not veto it. Require reconciled holdings, eligible Stage 4 entry, completed calendar, no recent-sale reversal, fresh threat/setup evidence, aligned allocation, meaningful sizing, available existing cash and position headroom. A held listing consumes no new slot. Recent-sale cooldown also applies to a proposed add after a trim; never fund the add from hypothetical sale proceeds.
- Verified original-thesis invalidation without mature comparable persistent deterioration must be urgent Manual Review; keep qualified mature FIFO exit drafts subject to all existing gates. Test both young and mature lots and out-of-rank raw sells. No live order is executed.
- Verify dated annual Indian provider calendar events are read from the existing Technical archive cache by both preview and independent-risk preflight, with NSE/BSE closures respected. At the year boundary, use the saved next-year publication if available; missing/malformed calendar is a visible blocker, never inferred weekdays or a fabricated expiry. Test pre/post close, weekends, Dec/Jan rollover, expiry after tenth completed session, and US shortened session.
- Inspect collapsed/expanded shield group for distinct entry and exit blockers, FIFO mature/protected amounts, lot/re-entry remaining sessions and clearly labeled projected dates. A missing or uncertain date says unverified; no expiry permits an order by itself. Compare final reason with allocation alignment, cash, slot, turnover and rounding; displayed non-executable rows must not falsely advertise an entry/exit.
- Verify policy version and both market previews after deployment. Thresholds, paid-call ceilings and holdout acceptance unchanged; the 22 Dec fixture is not historical calibration.
- Rollover durability extension: when the Tech3 annual cache is evicted, reuse the existing reviewed India calendar and current/previous receipt-year public archive (latest revision known at the cutoff). Verify a next-year publication stored in the preceding year; exclude a later revision from historical results. Strategy Analytics and default OG chart archive reads must use the same dated evidence without borrowing today's untimestamped cache for a historical observation. Missing benchmark and calendar are distinct; never manufacture outcomes.
- The India historical outcome collector must use the dated calendar for both venues and obtain each corporate-action partition through the existing official NSE host fallback. A timeout, empty market-wide response or malformed ledger must leave the requested evidence unavailable.
- Check the NSE corporate-action request from the analysis worker through the same-date official redirect. For bhavcopies, confirm the official archive mirror and retain the host that actually supplied the exact venue, date, and ISIN. Test a failed mirror against the existing alternate host.
- Live #346 HEXT regression: raw Add More with Stage 4 Hold may have sale-protected FIFO lots, but the always-visible primary reason must be the entry gate (not FIFO); urgent manual review retains its verified risk reason. Test raw sell, raw add, recent-sale cooldown and collapsed evidence group.


### Owner policy settings and blocker review
- Both OG baskets expose a Blockers & Settings dialog. Directional counts use the server's entry/exit blocker codes, distinguish unknown/not applicable from passed, and allow inspecting a specific listing, lot expiry, purchase score evidence and final sizing reason.
- Default policy settings remain identical. Editable thresholds are persisted per authenticated owner and market with bounded validation, append-only revisions, and a stale-write check. Settings changes clear draft selections and trigger a fresh review; they neither request AI spend nor submit a broker order.
- The same settings are used for the live server review, guarded approval validation, cash/weight sizing, and historical FIFO diagnostics. Evidence requirements cannot be disabled from the dialog.
- Freeze the effective settings and revision in paired baskets and approvals. Keep non-default policy receipts for audit, but exclude them from the pre-registered default-policy after-cost calibration cohort. No policy edit is a calibrated investment recommendation or changes the existing ₹5 risk-only assessment ceiling.

### Refined exit replay

- The existing policy and the proposed exit policy receive the same repaired evidence. The latest comparable saved observation is selected per listing and completed input session. A narrower later final cannot erase another listing's score. An intraday input cannot confirm the still-open session.
- Preserve original support in the approved purchase evidence. Recover legacy evidence from verified pre-purchase charts on the same price basis, with a targeted extended lookback for older lots. Unavailable support and incomparable scores remain visible.
- A routine trim can reduce up to 20% of the held shares for persistent comparable deterioration or a verified exposure above the 10% cap plus the saved weight tolerance. Cap sizing at the justified quantity, mature FIFO shares, settled shares, and remaining weekly sell budget. Partial threat coverage requires individual review. Verified adverse evidence goes to urgent review.
- Full exits require an eligible Stage 4 Sell All signal, a verified original thesis break, clear threat evidence, and persistent deterioration covering the settled holding. A model weight change alone supplies no exit signal.
- Capture current and refined exit quantities prospectively against the same reconciled holdings and verified prices. Preserve original holding-period receipts. Use broker-linked paid charges when available and comparable earlier sell charges for hypothetical quantities. Compare next-session-open to tenth-close contributions and turnover on 12 complete development decisions and a separate untouched 12-decision holdout with no overlap between periods.
- Only a passing, recorded holdout can activate the refined rules for the same owner, market and settings revision. Old receipts do not establish the proposed rule's historical decisions. The live basket must show candidate quantities and replay availability even while the market remains on the current rules.


### Raw exit cohort reconciliation (both markets)

- A raw allocation exit is not a Stage 4 exit signal or an order. Count distinct execution listings; compare raw Sell All/Trim only with actual selectable SELL rows in that same cohort. Report independent/refined sell rows outside that cohort and all-direction trade totals separately.
- Reconcile each raw exit to exactly one of: selectable sale, Hold, Manual Review (urgent subset), another non-selectable outcome, or unavailable guard review. Blocker counts overlap and must never be added as disjoint outcomes. Missing evidence must never appear as clear or a zero proposal count.
- Regression reproduces 29 raw / zero selectable sales with 4 Holds and 25 manual reviews, including one urgent support-break review. All 29 lack an eligible Stage 4 exit signal and full threat/thesis evidence. Test both market identities, duplicates, buy rows, independent sells and missing reviews; V1/V2 use the same reconciliation. Do not reduce thresholds, bypass evidence or activate unqualified refined rules merely to produce nonzero orders.
- Live acceptance: compare both markets' V1/V2 order readiness, raw-only blocker cohort, exact saved final and reviewed listings; verify refresh, provisional/failed inputs, explicit unavailable state and unchanged disabled order controls. No new paid workflow, setting change or broker submission. Backend, scheduler, settlement, after-cost replay and qualification rules are unchanged.
