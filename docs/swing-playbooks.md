# Swing Playbooks workflow

Swing Playbooks is an account-scoped India cash-equity strategy for positions held roughly one week to three months. It uses the owner’s verified Zerodha and Screener.in records. Each analysis saves its cutoff, settings revision, input hash, source receipts, ranked rows, evidence review, and Final Actionables. The existing Zerodha workflow keeps its own history and basket inputs.

## Data flow

```mermaid
flowchart TD
    A["Authenticated Run Swing Playbooks"] --> B["Freeze settings revision and decision cutoff"]
    B --> C["Owned Kite holdings and cash-only receipt"]
    B --> D["Owned Screener.in candidate and holdings publications"]
    B --> E["Exchange calendars, instruments, daily bars and corporate actions"]
    D --> F["Verify publication hash, 33 headers, units and listing identity"]
    E --> G["Verify and align 61 closed stock and benchmark sessions"]
    C --> H["Merge by exact NSE or BSE listing"]
    F --> H
    G --> H
    H --> I["Trend and Pullback"]
    H --> J["Tight Base"]
    H --> K["Base and Reclaim"]
    I --> L["Choose one playbook and record all source tags"]
    J --> L
    K --> L
    L --> M["Swing Rank Scorecard"]
    M --> N["Check ready setup, rank and entry thresholds"]
    N --> O["Collect primary issuer filings for the shortlist"]
    O --> P["Run the evidence model on verified passages"]
    P --> Q["Validate filing, exact quotation and evidence outcome"]
    C --> R["Verify portfolio exposure and usable cash"]
    E --> S["Verify venue, tick, lot and quote session"]
    R --> T["Final Actionables"]
    S --> T
    Q --> T
    N --> T
    T --> U["Saved Buy New, Wait and Review rows"]
    U --> V["Original Zerodha basket widget with Swing inputs"]
```

| Stage | Processing and audit |
| --- | --- |
| 1 · Portfolio Sync | Reads the latest complete owned holdings snapshot at the cutoff and checks a separate cash-only delivery receipt tied to that snapshot. It records holdings quantities, instrument identity, portfolio valuation, net-position completeness, and the cash receipt. |
| 2 · Playbook Screeners | Reads the owner’s current candidate and holdings publications. Checks the unmodified source file hash, canonical input headers, data and publication times, exact security identity and usable units. Pulls completed exchange candles and verified splits, bonuses and other applicable corporate actions. Aligns stocks with the benchmark and identifies Momentum, Base Breakout or Reversal. |
| 3 · Swing Rank Scorecard | Normalizes 12 setup factors, 2 entry factors and 6 business quality factors into 0–100 values. Retains original source metrics for diagnosis. Missing or invalid required inputs leave the row unscored. Captures the trigger, entry ceiling, invalidation stop and selected playbook. |
| 3 · AI Evidence Review | Reviews only shortlisted, verified issuer identities. The source collector matches exchange publications to the issuer before supplying dated attachments to one tool-free model. The server verifies document hashes and verbatim excerpts. Coverage and model failures leave the review pending. A verified material event blocks a new position. |
| 4 · Final Actionables | Uses the saved rank, entry range, evidence outcome, account risk settings, and timestamped executable quote. It computes proposed quantities from cash, the issuer and industry limits, per-trade risk, playbook allocation and total available risk. Existing holdings are marked Review. The basket displays the saved decision and source data. |

### Rank and risk

| Playbook | Setup components | Score composition |
| --- | --- | --- |
| Momentum | Trend strength, relative strength, pullback quality, volume support | `(45 × Setup + 30 × Entry + 15 × Business quality) ÷ 90` |
| Base Breakout | Compression, base structure, volume dry-up, participation | `(45 × Setup + 35 × Entry + 10 × Business quality) ÷ 90` |
| Reversal | Reversal structure, easing downside, relative improvement, reclaim demand | `(40 × Setup + 30 × Entry + 20 × Business quality) ÷ 90` |

The Trading Horizon is one week to three months. Swing Rank contributes 100% of the numerical ranking. AI Evidence Review contributes 0% and can still block a proposed buy. A Ready setup, a rank of at least 67, and an Entry score of at least 60 are required before a new listing proceeds to evidence review. These thresholds apply to unrounded scores.

Strategy Risk & Horizon controls how much portfolio risk can be used after ranking. It records the desired cash floor, maximum issuer and industry exposure, total open risk, maximum trade risk, and the share of risk available to each playbook. These allocations are budgets for potential loss measured against the protective stop. Any configured holding stop contributes to the existing risk calculation using observed holding data. Updating the settings creates a new revision for the next run.

### Actionable staging

```mermaid
flowchart TD
    A["Use saved rank and candidate state"] --> B{"Existing holding?"}
    B -->|Yes| C["Review holding"]
    B -->|No| D{"Ready and above rank thresholds?"}
    D -->|No| E["Wait with exact reason"]
    D -->|Yes| F{"Issuer evidence cleared?"}
    F -->|No| E
    F -->|Yes| G{"Fresh exact-venue ask inside entry range?"}
    G -->|No| E
    G -->|Yes| H{"Risk, cash and concentration room?"}
    H -->|No| E
    H -->|Yes| I["Round proposed quantity to supported lot"]
    I --> J["Save Buy New row and draft basket"]
```

| Gate | Required inputs |
| --- | --- |
| Account and cash | An owned holdings snapshot and associated cash-only delivery receipt, reconciled positions and verified exposure and protective-stop data for each holding. |
| Instrument | Exact venue and instrument, verified sector, executable lot and tick metadata. Same-issuer holdings count together against the issuer cap. |
| Quote | Authenticated Kite best ask, sufficient posted depth, a recent exchange trade and quote timestamp, and a verified regular equities session. The final price must be at or above the trigger, at or below the entry ceiling, and above the stop. |
| Allocation | Free verified cash after reserve, issuer and sector room, total portfolio and per-trade risk room, and remaining risk in the selected playbook. Quantity is bounded by the smallest of these limits and rounded down to an allowed lot. |
| Publication | The queue claims a run once. The worker stores bounded analysis receipts and advances status. An expired or failed run cannot publish results. Final Actionables and the basket are account-scoped saved previews. |

Candidate records are limited to 500 exact listings per run, with owned holdings taking priority. The evidence model receives at most eight ranked eligible issuers per run. Those outside evidence review remain visible with their current decision and reason. The Stage 2 source intake is based on the existing owner-scoped publication, which defines the universe scanned by this workflow.

### Source and replay details

| Input | Scope and lineage retained |
| --- | --- |
| Screener.in | Account-owned candidate and holdings publications from the India CSV scheduler, checked against the original content hash and source cutoff. The 33 columns are imported as raw evidence. The 20 normalized scoring factors are computed from verified OHLCV and applicable financial inputs. They are separate from the 33 import columns. Raw balance sheet, income and cash-flow values may feed more than one independent composite rule. |
| Exchange market data | Existing market collectors and verified archive readers are reused for stock and benchmark candles, trading calendars, issuer identity and corporate actions. The captured lineage includes missing sessions and the benchmark decision session. Momentum, Base Breakout and Reversal share this verified input capture. |
| Cash and positions | Uses the owner’s existing Kite snapshot, cash-only receipt, position validation and configured stops. Portfolio snapshots with missing risk, breached stops, unsettled exposure that cannot be reconciled, or cash identity ambiguity block sizing. |
| Industry and trading | The NSE published constituent taxonomy supplies industry and ordinary cash lot evidence where verified. Listings with missing authoritative industry, lot or tick details remain research-only. Executable prices and depth come from the owner’s read-only Kite quote request. |
| Evidence and outcome | The shortlist is bounded to eight issuers and one configured model call. The response stores the model, timing, token usage, cost, verified documents and rejected or pending coverage states. The saved basket consumes the final preview and provides review only. |

The backend owner isolation test exercises authentication, settings revision conflicts, duplicate run requests, worker claiming, persistence, history and missing-evidence behavior. The source adapter and rule engine tests cover import integrity, market and exposure gates, deterministic ranking and final preview construction. To verify a deployed run, open Swing Playbooks, start analysis, inspect the saved cutoff and source receipts, then compare the Final Actionables totals and per-row reasons with the same run’s original basket widget. In the absence of current source evidence or executable conditions, the saved preview should explain the pending or unavailable inputs.
