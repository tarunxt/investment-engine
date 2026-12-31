"use client";

import Link from "next/link";
import { Fragment, type ComponentProps, type ReactNode } from "react";
import { BasketColumnTable } from "@/components/BasketColumnPicker";
import { basketV2CompactColumns } from "@/components/BasketV2Presentation";
import { buyHistoryCells, buyHistoryColumns, buyHistoryHeaders, buyHistoryTransactionRows } from "@/components/BasketBuyHistory";
import { useBasketDisplayCalculations } from "@/components/BasketDisplayCalculations";
import { ScreenerProvenanceDetails } from "@/components/screeners/ScreenerProvenanceDetails";
import { BasketScorecardToggle, basketScorecardCells, basketScorecardColumns, basketScorecardHeaders } from "@/components/scorecards/BasketScorecardColumns";
import { SavedBasketScore } from "@/components/scorecards/SavedBasketScore";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { formatBasketDisplayCurrency, kiteWeightContext, weightComparison } from "@/lib/basketDisplayCalculations";
import type { basketBuyHistory } from "@/lib/basketBuyHistory";
import { draftDirection } from "@/lib/basketEditableDraft";
import { basketOrderColumnIds } from "@/lib/basketOrderColumns";
import { parseApiTimestamp } from "@/lib/datetime";
import type { BasketFinal, FinalRow } from "@/lib/independentScorecards";
import { portfolioParameterAssets, portfolioParameterMargin } from "@/lib/portfolioParameters";
import { basketScorecards } from "@/lib/scorecardBasket";
import type { Board } from "@/lib/scorecardBoard";
import type { IndMoneyUsPortfolioSnapshotDetail, ZerodhaPortfolioSnapshotDetail } from "@/types/api";

const screenerNames: Record<string, string> = {
  "trend-pullback": "Trend & Pullback Scan",
  "tight-base": "Tight Base Scan",
  "base-reclaim": "Base & Reclaim Scan",
  swing: "Swing Scan",
  csv: "CSV Screener",
};

const header = "whitespace-nowrap px-4 py-3 font-semibold";
const cell = "whitespace-nowrap px-4 py-3 tabular-nums";

export function AnalysisOnlyBasketPreview({
  final, market, compact, board, snapshot, columns, buyHistory, scorecardsExpanded, onToggleScorecards, onOpenScore, riskCell,
}: {
  final: BasketFinal;
  market: "india" | "us";
  compact: boolean;
  board?: Board | null;
  snapshot: ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail | null;
  columns: Pick<ComponentProps<typeof BasketColumnTable>, "hidden" | "order" | "names" | "onOpen" | "onRequestRename">;
  buyHistory: {
    shown: boolean;
    bodyId: string;
    toggle: () => void;
    forListing: (symbol: string, exchange: string) => ReturnType<typeof basketBuyHistory> | null;
    loading: boolean;
    error?: string;
    retry: () => void;
  };
  scorecardsExpanded: boolean;
  onToggleScorecards: () => void;
  onOpenScore: (listing: string) => void;
  riskCell: (row: FinalRow) => ReactNode;
}) {
  const { rows, sequence, stage2_coverage: coverage } = final;
  const scorecards = basketScorecards(final, rows);
  const shownScorecards = scorecardsExpanded ? scorecards : [];
  const scored = rows.filter(row => row.final != null).length;
  const incompleteSources = Object.entries(coverage?.sources ?? {}).filter(([, source]) => source.status !== "completed");
  const currency = market === "india" ? "INR" : "USD";
  const broker = market === "india" ? "Zerodha" : "IndMoney";
  const run = `${market === "india" ? "India" : "US"} run #${sequence}`;
  const route = market === "india" ? "zerodha" : "indmoneyUs";
  const ids = basketOrderColumnIds(market);
  const historyAt = parseApiTimestamp(final.updated_at)?.toISOString();
  // Read the published score archive at this final's timestamp. Partial
  // scores, quotes, holdings and order sizing never enter this calculation.
  const historyStocks = rows.map(({ symbol, exchange }) => ({ symbol, exchange, score: null, ltp: null }));
  const history = useBasketDisplayCalculations(
    Boolean(historyAt), market, historyStocks, null, null, broker, undefined,
    "listing-final", undefined, undefined, undefined, historyAt,
  );
  const indiaWeights = snapshot && "holdings_market_value" in snapshot ? kiteWeightContext(snapshot) : null;
  const savedAssets = indiaWeights
    ? indiaWeights.totalAssets
    : portfolioParameterAssets(snapshot, market, portfolioParameterMargin(snapshot, market)).totalAssets;

  return (
    <>
      <section data-basket-v2-section="orders blocked" aria-label="Saved basket analysis" className="my-3 text-sm"
        inert={history.popupOpen || undefined}>
        <h3 className="mb-1 text-lg font-bold">Order Basket · Saved analysis</h3>
        <p className="mb-3">{scored} saved scores · {rows.length} listings · 0 executable orders</p>
        {buyHistory.shown && <div className="mb-3 text-xs">
          {!snapshot && <p role="status">Buy history requires the exact saved holdings capture for this run.</p>}
          {buyHistory.loading && <p role="status">Checking saved acquisition history…</p>}
          {buyHistory.error && <p role="alert">Saved acquisition history is unavailable. <button type="button" onClick={buyHistory.retry} className="underline">Retry</button></p>}
        </div>}
        <div className="basket-preview-scroll overflow-auto rounded-2xl border border-slate-200"
          tabIndex={0} role="region" aria-label="Saved basket table, scroll to inspect">
          <BasketColumnTable {...columns}
            presentationColumns={compact && !buyHistory.shown && !scorecardsExpanded ? basketV2CompactColumns : undefined}
            attached={[buyHistoryColumns(buyHistory.shown), basketScorecardColumns(shownScorecards), { before: "Current Weight", labels: ["Entry"] }]}>
            <SortableDataTable aria-label="Order preview" className="w-full min-w-[92rem] border-separate border-spacing-0 text-sm"
              headerLeadingControls={scorecards.length ? { Score: <BasketScorecardToggle expanded={scorecardsExpanded}
                bodyId={buyHistory.bodyId} onToggle={onToggleScorecards} /> } : undefined}>
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
                  {ids.map(id => <Fragment key={id}>
                    <th data-column-label={id} className={header}>
                      {id === "Selection"
                        ? <input type="checkbox" checked={false} disabled readOnly aria-label="Select or deselect all basket rows" />
                        : id}
                    </th>
                    {id === "Stock" && buyHistoryHeaders(buyHistory.shown, buyHistory.bodyId, buyHistory.toggle)}
                    {id === "Score" && basketScorecardHeaders(shownScorecards, board)}
                  </Fragment>)}
                </tr>
              </thead>
              <tbody id={buyHistory.bodyId} className="divide-y divide-slate-100">
                {rows.map((row, index) => {
                  const acquired = buyHistory.forListing(row.symbol, row.exchange);
                  const holdingValue = indiaWeights ? indiaWeights.values.get(row.listing) ?? (row.units === 0 ? 0 : null) : row.value;
                  const current = weightComparison(holdingValue, savedAssets, null).current;
                  const reference = row.basket_reference?.listing === row.listing ? row.basket_reference : undefined;
                  const fields: Record<string, ReactNode> = {
                    "Selection": <input type="checkbox" checked={false} disabled readOnly aria-label={`Select ${row.exchange} ${row.symbol}`} />,
                    "Stock": <>
                      <TradingViewSymbolLink symbol={row.symbol} market={market} exchange={row.exchange} className="font-semibold">
                        {row.listing}
                      </TradingViewSymbolLink>
                      {row.name && row.name !== row.symbol && <small className="block text-slate-600">{row.name}</small>}
                      {riskCell(row)}
                    </>,
                    "Screener": <>
                      {row.screeners?.length ? row.screeners.map(label => <div key={label}>{label}</div>) : "—"}
                      <ScreenerProvenanceDetails items={row.screener_provenance} />
                    </>,
                    "Score": <SavedBasketScore row={row} onOpen={() => onOpenScore(row.listing)} />,
                    "Side": draftDirection(row.analysis_action) ?? "—",
                    "Current Weight": current === null ? "—" : `${(current * 100).toFixed(2)}%`,
                    "Action New": row.analysis_action ?? "—",
                    "Quoted LTP": reference && <span title={`${reference.source} · ${reference.as_of}`}>{formatBasketDisplayCurrency(reference.price, currency)}<small className="block">Saved reference</small></span>,
                    "Status": "Analysis only",
                  };
                  return <Fragment key={row.listing}>
                    <tr className="bg-white" data-analysis-listing>
                      {ids.map(id => <Fragment key={id}>
                        {id === "Historical Weighted Score"
                          ? history.historyCell(historyStocks[index])
                          : <td data-column-label={id} className={cell}
                              data-sort-value={id === "Score" ? row.final ?? "" : id === "Stock" ? row.listing : undefined}>
                              {fields[id] ?? "—"}
                            </td>}
                        {id === "Stock" && buyHistoryCells(buyHistory.shown, currency, acquired?.primary?.metrics ?? acquired?.summary,
                          acquired?.primary ?? undefined, Boolean(acquired?.transactions.length))}
                        {id === "Score" && basketScorecardCells(shownScorecards, row)}
                      </Fragment>)}
                    </tr>
                    {buyHistoryTransactionRows(acquired, currency, row.screeners ?? [])}
                  </Fragment>;
                })}
                {!rows.length && <tr><td colSpan={ids.length + shownScorecards.length + 1} className="px-4 py-3">
                  No saved listings to preview for {run}.
                </td></tr>}
              </tbody>
            </SortableDataTable>
          </BasketColumnTable>
        </div>
      </section>
      {history.renderPopup()}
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
