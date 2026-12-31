"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { ScreenerProvenanceDetails } from "@/components/screeners/ScreenerProvenanceDetails";
import { basketScorecardCells, basketScorecardHeaders } from "@/components/scorecards/BasketScorecardColumns";
import { SavedBasketScore } from "@/components/scorecards/SavedBasketScore";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { formatBasketDisplayCurrency } from "@/lib/basketDisplayCalculations";
import type { BasketFinal, FinalRow } from "@/lib/independentScorecards";
import { basketScorecards } from "@/lib/scorecardBasket";
import type { Board } from "@/lib/scorecardBoard";

const screenerNames: Record<string, string> = {
  "trend-pullback": "Trend & Pullback Scan",
  "tight-base": "Tight Base Scan",
  "base-reclaim": "Base & Reclaim Scan",
  swing: "Swing Scan",
  csv: "CSV Screener",
};

const heldUnits = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 8 });
const header = "whitespace-nowrap px-4 py-2 font-semibold";
const cell = "whitespace-nowrap px-4 py-3 tabular-nums";

export function AnalysisOnlyBasketPreview({ final, market, compact, board, onOpenScore, riskCell }: {
  final: BasketFinal;
  market: "india" | "us";
  compact: boolean;
  board?: Board | null;
  onOpenScore: (listing: string) => void;
  riskCell: (row: FinalRow) => ReactNode;
}) {
  const { rows, sequence, stage2_coverage: coverage } = final;
  const scorecards = compact ? [] : basketScorecards(final, rows);
  const scored = rows.filter(row => row.final != null).length;
  const incompleteSources = Object.entries(coverage?.sources ?? {}).filter(([, source]) => source.status !== "completed");
  const currency = market === "india" ? "INR" : "USD";
  const run = `${market === "india" ? "India" : "US"} run #${sequence}`;
  const route = market === "india" ? "zerodha" : "indmoneyUs";

  return (
    <>
      <section data-basket-v2-section="orders blocked" aria-label="Saved basket analysis" className="my-3 text-sm">
        <h3 className="mb-1 text-base font-semibold">Order Basket · Saved analysis</h3>
        <p className="mb-3">{scored} saved scores · {rows.length} listings · 0 executable orders</p>
        <div className="basket-preview-scroll overflow-x-auto rounded-xl border border-slate-200"
          tabIndex={0} role="region" aria-label="Saved basket table, scroll to inspect">
          <SortableDataTable aria-label="Order preview" className="w-full text-left">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th data-basket-column="Stock" className={header}>Stock</th>
                <th data-basket-column="Risk Exit Status" className={header}>Risk Exit Status</th>
                <th data-basket-column="Screener" className={header}>Screener</th>
                <th data-basket-column="Score" className={header}>Current Workflow final score</th>
                {basketScorecardHeaders(scorecards, board)}
                <th data-basket-column="Rank" className={header}>Rank</th>
                <th data-basket-column="Signal" className={header}>Saved signal</th>
                {!compact && <th data-basket-column="Held units" className={header}>Held units</th>}
                {!compact && <th data-basket-column="Saved reference price" className={header}>Saved reference price</th>}
                {!compact && <th data-basket-column="Saved holding value" className={header}>Saved holding value</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map(row => (
                <tr key={row.listing} className="border-b border-slate-100 last:border-b-0">
                  <td className={cell} data-sort-value={row.listing}>
                    <TradingViewSymbolLink symbol={row.symbol} market={market} exchange={row.exchange} className="font-semibold">
                      {row.listing}
                    </TradingViewSymbolLink>
                    {row.name && row.name !== row.symbol && <small className="block text-slate-600">{row.name}</small>}
                  </td>
                  <td className={cell}>{riskCell(row)}</td>
                  <td className={cell}>
                    {row.screeners?.length ? row.screeners.map(label => <div key={label}>{label}</div>) : "—"}
                    {!compact && <ScreenerProvenanceDetails items={row.screener_provenance} />}
                  </td>
                  <td className={cell} data-sort-value={row.final ?? ""}>
                    <SavedBasketScore row={row} onOpen={() => onOpenScore(row.listing)} />
                  </td>
                  {basketScorecardCells(scorecards, row)}
                  <td className={cell} data-sort-value={row.rank ?? ""}>{row.rank ?? "—"}</td>
                  <td className={cell}>{row.analysis_action ?? "—"}</td>
                  {!compact && <td className={cell} data-sort-value={row.units ?? ""}>{row.units == null ? "—" : heldUnits.format(row.units)}</td>}
                  {!compact && <td className={cell} data-sort-value={row.price ?? ""}>{formatBasketDisplayCurrency(row.price, currency)}</td>}
                  {!compact && <td className={cell} data-sort-value={row.value ?? ""}>{formatBasketDisplayCurrency(row.value, currency)}</td>}
                </tr>
              ))}
              {!rows.length && <tr><td colSpan={compact ? 6 : 9 + scorecards.length} className="px-4 py-3">
                No saved listings to preview for {run}.
              </td></tr>}
            </tbody>
          </SortableDataTable>
        </div>
      </section>
      <p data-basket-v2-section="portfolio allocation" className="my-3 text-sm">
        Portfolio targets and strategy allocations require a verified workflow final.
      </p>
      <section data-basket-v2-section="orders blocked audit" className="my-3 space-y-2 rounded-xl border border-slate-200 p-3 text-sm">
        {coverage?.holdings_available === false && (
          <p>Stage 1 holdings evidence is unavailable{coverage.rejected_holdings_receipt?.reason
            ? ` · ${coverage.rejected_holdings_receipt.reason}` : "."}</p>
        )}
        {coverage && <p>Stage 2 has usable results from {coverage.successful} of {coverage.selected} selected sources.</p>}
        {incompleteSources.length > 0 && (
          <ul aria-label="Incomplete Stage 2 sources" className="list-disc space-y-1 pl-5">
            {incompleteSources.map(([key, source]) => (
              <li key={key}>
                <span className="font-medium">{screenerNames[key] ?? key}</span>
                {" · "}{source.error || source.status}
              </li>
            ))}
          </ul>
        )}
        <Link href={`/console/auto-rebalance-runs/${route}/${sequence}`} prefetch={false} className="text-blue-700 underline">
          View {run} evidence
        </Link>
        <p className="text-xs text-slate-600">Scoring input #{final.revision_id}{final.id != null && ` · Saved result #${final.id}`}</p>
      </section>
    </>
  );
}
