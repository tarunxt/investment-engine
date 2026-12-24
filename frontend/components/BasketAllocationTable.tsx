import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { formatBasketDisplayCurrency } from "@/lib/basketDisplayCalculations";

type Amount = number | null | undefined;
type Allocation = { investments: Amount; cash: Amount };

export function renderAllocationBalance(amount: Amount, totalAssets: Amount, currency: "INR" | "USD", bar: string) {
  if (amount == null || !Number.isFinite(amount)) return "Unavailable";
  const percentage = totalAssets != null && totalAssets > 0 ? 100 * amount / totalAssets : null;
  const formatted = formatBasketDisplayCurrency(amount, currency) + (percentage == null ? " (—)" : ` (${percentage.toFixed(2)}%)`);
  return <>{formatted}
    {percentage != null && percentage >= 0 && percentage <= 100 && <div aria-hidden="true" className="mt-1 h-1 overflow-hidden rounded-full bg-slate-100">
      <div className={`h-full rounded-full ${bar}`} style={{ width: `${percentage}%` }} />
    </div>}
  </>;
}

export function renderBasketAllocation(
  current: Allocation, recommended: Allocation, selected: Allocation, totalAssets: Amount, currency: "INR" | "USD",
  recommendedPending = false,
  presentation: "v1" | "v2" = "v1",
) {
  const columns = [
    { label: "Current", tone: "bg-sky-100 text-sky-950", bar: "bg-sky-600", ...current },
    { label: "Recommended", tone: "bg-violet-100 text-violet-950", bar: "bg-violet-600", ...recommended },
    { label: "Selected", tone: "bg-emerald-100 text-emerald-950", bar: "bg-emerald-600", ...selected },
  ];
  if (presentation === "v2") {
    // Only the three native aggregates are exposed. A separate scorecard-only
    // portfolio aggregate/cash denominator is not exposed; never derive one.
    const cards = [
      { ...columns[0], title: "Current Portfolio", detail: "Existing holdings and cash", color: "current" },
      { label: "Saved Scorecard Target", title: "Saved Scorecard Target", detail: "Independent saved aggregate not exposed", color: "target", investments: null, cash: null, bar: "" },
      { ...columns[1], title: "Basket Recommended", detail: "Existing recommendation · native calculation basis", color: "recommended" },
      { ...columns[2], title: "After Selected Orders", detail: "Projection using the existing selected orders", color: "selected" },
    ];
    return <div className="basket-v2-cards" aria-label="Portfolio allocation">
      {cards.map(card => <section key={card.label} data-card={card.color} aria-label={card.title} className="basket-v2-card">
        <h4>{card.title}</h4><p>{card.detail}</p>
        <dl>{(["investments", "cash"] as const).map(key => <div key={key}><dt>{key === "investments" ? "Investments" : "Cash"}</dt>
          <dd data-basket-balance={key}>{card.label === "Recommended" && recommendedPending ? "Calculating…" : renderAllocationBalance(card[key], totalAssets, currency, card.bar)}</dd></div>)}</dl>
      </section>)}
    </div>;
  }
  return <div className="mb-3 overflow-x-auto rounded-xl border border-slate-200">
        <SortableDataTable aria-label="Portfolio allocation" className="w-full border-collapse text-sm tabular-nums">
          <thead><tr>{columns.map(column => <th key={column.label} scope="colgroup" colSpan={2} className={`p-2 text-center font-bold ${column.tone}`}>{column.label}</th>)}</tr></thead>
          <tbody>{(["investments", "cash"] as const).map(key => <tr key={key}>
            {columns.flatMap(column => [
              <td key={column.label + "-label"} className="border-t border-slate-200 px-3 py-2 text-slate-600">{key === "investments" ? "Investments" : "Cash"}</td>,
              <td key={column.label} className="whitespace-nowrap border-t border-slate-200 px-3 py-2 text-right font-semibold">
                {column.label === "Recommended" && recommendedPending
                  ? "Calculating…"
                  : renderAllocationBalance(column[key], totalAssets, currency, column.bar)}
              </td>
            ])}
          </tr>)}</tbody>
        </SortableDataTable>
      </div>;
}
