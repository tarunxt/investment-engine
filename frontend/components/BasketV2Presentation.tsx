"use client";

export type BasketPresentation = "v1" | "v2";
export type BasketV2Tab = "orders" | "blocked" | "portfolio" | "allocation" | "audit";

/** Build-time presentation kill switch. No API, user preference, or trade state. */
export const basketV2Enabled = process.env.NEXT_PUBLIC_BASKET_V2 === "true";

// A transient display projection. Native saved hidden-column preferences remain
// independent; the chooser and expanded evidence always expose the full table.
export const basketV2CompactColumns: readonly string[] = [
  "Selection", "Stock", "Risk Exit Status", "Buy History", "Screener", "Score", "Entry",
  "Current Weight", "Target Weight", "Guarded Target Weight", "Anti-Churning", "Stage 4 Signal", "Action New",
  "Anti-Churning Decision", "Anti-Churning Reason", "Action", "Side",
  "Units", "Upstox LTP", "Vendor LTP", "Amount", "Order Type", "Status",
];

const tabs: ReadonlyArray<[BasketV2Tab, string]> = [
  ["orders", "Orders"],
  ["blocked", "Holds & Blocked"],
  ["portfolio", "Portfolio Comparison"],
  ["allocation", "Strategy Allocation"],
  ["audit", "Calculations & Audit"],
];

export function BasketV2Navigation({tab, onTab, compact, onCompact}: {
  tab: BasketV2Tab;
  onTab: (tab: BasketV2Tab) => void;
  compact: boolean;
  onCompact: (compact: boolean) => void;
}) {
  return <nav aria-label="Basket presentation sections" className="basket-v2-nav">
    <div className="basket-v2-tabs">
      {tabs.map(([id, label]) => <button key={id} type="button" aria-pressed={tab === id} onClick={() => onTab(id)}>{label}</button>)}
    </div>
    {(tab === "orders" || tab === "blocked") && <div className="basket-v2-tabs" aria-label="Displayed column density">
      <button type="button" aria-pressed={compact} onClick={() => onCompact(true)}>Compact</button>
      <button type="button" aria-pressed={!compact} onClick={() => onCompact(false)}>All columns</button>
    </div>}
  </nav>;
}
