import { useId } from "react";
import { renderAllocationBalance } from "./BasketAllocationTable";
import {
  strategyExposure, strategySetups, type allocateStrategySlots,
  type StrategyAllocationDraft, type StrategyExposure, type StrategySetup,
} from "@/lib/basketStrategyAllocation";

type Props = {
  draft: StrategyAllocationDraft;
  onChange: (id: StrategySetup, value: string) => void;
  inputTotal: number | null;
  plan: ReturnType<typeof allocateStrategySlots> | null | undefined;
  current: StrategyExposure[] | null;
  recommendedTrades: StrategyExposure[] | null;
  selectedTrades: StrategyExposure[];
  totalAssets: number | null;
  maximumStocks: number;
  ready: boolean;
  currency?: "INR" | "USD";
};

export function BasketStrategySetups({
  draft, onChange, inputTotal, plan, current, recommendedTrades, selectedTrades, totalAssets, maximumStocks, ready, currency = "INR",
}: Props) {
  const helpId = useId();
  const currentAmount = strategyExposure(current);
  const recommendedAmount = strategyExposure(current, recommendedTrades);
  const selectedAmount = strategyExposure(current, selectedTrades);
  const showUnmapped = Boolean(plan?.unmappedCount ||
    [currentAmount, recommendedAmount, selectedAmount].some(amount => amount?.get(undefined)));
  const rows = [...strategySetups.map(({ id, label }) => ({id, label})), ...(showUnmapped ? [{id: undefined, label: "N/A"}] : [])];
  const filled = plan?.selected.size;
  const balance = (amount: typeof currentAmount, setup: StrategySetup | undefined, tone: string) =>
    renderAllocationBalance(amount ? amount.get(setup) ?? 0 : null, totalAssets, currency, tone);
  return <section aria-label="Strategy Setups" className="mb-3 rounded-xl border border-slate-200 p-3 text-sm text-slate-900">
    <h4 className="font-bold">Strategy Setups</h4>
    <h5 className="mt-1 text-xs font-semibold text-slate-600">Strategy allocation</h5>
    <div className="mt-2 overflow-x-auto rounded-lg border border-slate-200">
      <table aria-label="Strategy allocation" className="w-full border-collapse tabular-nums">
        <thead><tr className="font-bold">
          <th scope="col" className="bg-slate-100 px-3 py-2 text-left">Strategy Setup</th>
          <th scope="col" className="bg-sky-100 px-3 py-2 text-right text-sky-950">Current</th>
          <th scope="col" className="bg-violet-100 px-3 py-2 text-right text-violet-950">Recommended</th>
          <th scope="col" className="bg-emerald-100 px-3 py-2 text-right text-emerald-950">Selected</th>
        </tr></thead>
        <tbody className="divide-y divide-slate-200">
          {rows.map(({ id, label }) => <tr key={label}>
            <th scope="row" className="bg-slate-50 px-3 py-2 text-left font-semibold">{label}</th>
            <td className="whitespace-nowrap bg-sky-50/40 px-3 py-2 text-right font-semibold">{balance(currentAmount, id, "bg-sky-600")}</td>
            <td className="bg-violet-50/50 px-3 py-2 text-right">
              {id && <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
                {plan && <span className="text-xs text-violet-800">
                  {ready ? `${plan.filled[id]} / ` : ""}{plan.quotas[id]} reserved slots
                  {ready && plan.redistributedFilled[id] > 0 && ` + ${plan.redistributedFilled[id]} redistributed`}
                </span>}
                <label className="inline-flex items-center gap-1 rounded-md border border-violet-300 bg-white px-2 text-violet-950 focus-within:ring-2 focus-within:ring-violet-500">
                  <input aria-label={`Recommended allocation for ${label}`} aria-describedby={helpId}
                    aria-invalid={inputTotal !== 10000} type="number" inputMode="decimal" min="0" max="100" step="0.01"
                    className="w-16 py-1 text-right outline-none" value={draft[id]} onChange={event => onChange(id, event.target.value)} />
                  <span aria-hidden="true">%</span>
                </label>
              </div>}
              {!id && Boolean(plan?.unmappedCount) && <div className="text-xs text-violet-800">{plan?.unmappedCount} redistributed slots</div>}
              <div className="mt-1 whitespace-nowrap text-xs font-semibold">{balance(recommendedAmount, id, "bg-violet-600")}</div>
            </td>
            <td className="whitespace-nowrap bg-emerald-50/40 px-3 py-2 text-right font-semibold">{balance(selectedAmount, id, "bg-emerald-600")}</td>
          </tr>)}
        </tbody>
      </table>
    </div>
    <div id={helpId} className="mt-2 flex flex-wrap justify-between gap-x-4 gap-y-1 text-xs text-slate-600">
      {inputTotal === 10000 ? <span>Percentages set reserved stock slots. Unused slots go to the highest-scoring remaining eligible stocks, irrespective of screener. Values are shown as a share of total assets.</span>
        : <span role="status" className="font-semibold text-amber-800">
          {inputTotal == null ? "Enter a percentage from 0 to 100 in each row." : `Total ${inputTotal / 100}%. Enter allocations that add up to 100%.`}
          {" "}The basket uses the last valid allocation until then.
        </span>}
      {ready && filled != null && <output aria-label="Assigned strategy slots" className="font-semibold text-violet-950">{filled} of {maximumStocks} slots assigned{Boolean(plan?.redistributed.size) && ` · ${plan?.redistributed.size} redistributed`}</output>}
    </div>
  </section>;
}
