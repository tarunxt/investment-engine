"use client";

import { useEffect, useMemo, useState } from "react";
import { useBasketDisplayCalculations, useBasketDisplayQuotes } from "@/components/BasketDisplayCalculations";
import { basketActionGroup, kiteHoldingQuantity, kiteWeightContext, indmoneyHolding, stockIdentity, verifiedFetchedDisplayQuote } from "@/lib/basketDisplayCalculations";
import { editableDraftAmount, suggestedDraftUnits } from "@/lib/basketEditableDraft";
import { parseActionLabel } from "@/lib/actionColorScheme";
import { portfolioParameterAssets, portfolioParameterMargin } from "@/lib/portfolioParameters";
import { scorecardApi, type CardFinal, type FinalRow } from "@/lib/independentScorecards";
import { routeIndiaFinal } from "@/lib/scorecardBasket";
import { isAnalysisRunForStage } from "@/lib/rebalanceRunIdentity";
import { resolveUsIdentity, type VerifiedUsListing } from "@/lib/usSecurityIdentity";
import { parseApiTimestamp } from "@/lib/datetime";
import { apiService } from "@/services/api";
import type { IndMoneyUsPortfolioSnapshotDetail, ZerodhaPortfolioSnapshotDetail } from "@/types/api";
import type { Market, OrderBasketRow } from "./model";

type Stock = Parameters<typeof useBasketDisplayCalculations>[2][number];
export type AllocationResult = {
  market: Market;
  snapshotAt: string;
  rows: OrderBasketRow[];
  asOf?: string;
  error?: string;
  loading?: boolean;
};
type Props = {
  market: Market;
  snapshotAt: string;
  onChange: (result: AllocationResult) => void;
};
type ProjectionRow = Pick<FinalRow, "listing" | "symbol" | "exchange" | "signed" | "action"> &
  Partial<Pick<FinalRow, "verified_venues">> & {sourceRunIds?: number[]};
type Source = {
  final: CardFinal | null;
  rows: ProjectionRow[];
  snapshot: ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail;
  listings: VerifiedUsListing[];
  runs: Awaited<ReturnType<typeof apiService.getRun>>[];
};

/** Read the saved sources for the default order basket. */
export default function ActionAllocation(props: Props) {
  const [source, setSource] = useState<Source | null>(null);
  useEffect(() => {
    let active = true;
    const {market, snapshotAt, onChange} = props;
    onChange({market, snapshotAt, rows: [], loading: true});
    async function read() {
      const india = market === "india";
      const [final, overview, registry] = await Promise.all([
        scorecardApi(apiService, india ? "india" : "indmoney_us").latestFinal(),
        india ? apiService.zerodhaPortfolioOverview() : apiService.indmoneyUsPortfolioOverview(),
        india ? Promise.resolve({listings: []}) : apiService.indmoneyVerifiedListings(),
      ]);
      if (!overview.latest || india && !final) throw new Error("Saved order basket unavailable.");
      if (parseApiTimestamp(overview.latest.captured_at)?.getTime() !== parseApiTimestamp(snapshotAt)?.getTime()) throw new Error("Broker snapshot changed. Refresh Board to reload.");
      const snapshot = overview.latest;
      if (!final) {
        const [flow, helpers] = await Promise.all([
          import("../_components/StockFlowTabs").then(module => module.fetchRebalanceStockFlowSource("indmoneyUs")),
          import("@/app/console/_components/FinalActionablesConsole"),
        ]);
        if (flow.warning) throw new Error(flow.warning);
        const rebalance = helpers.getLatestMatchingRuns(flow.runs, "us");
        const stocks = helpers.buildConsensusRows(rebalance, "us", snapshot, flow.runs, flow.verifiedUsListings ?? []);
        const scans = helpers.buildTechnicalScanMap(flow.runs);
        let formula = helpers.loadScoreMatrixFormulaConfig();
        let actionRows = helpers.buildDashboardActionRows(stocks, "us", scans, formula);
        const technicalIds = new Set(actionRows.map(row => row.detail.technicalScanSourceRunId));
        const technical = technicalIds.size === 1 ? flow.runs.find(run => technicalIds.has(run.id)) : null;
        if (technical?.auto_rebalance_sequence) {
          const verification = await apiService.getScoreVerification("indmoney_us", technical.auto_rebalance_sequence);
          if (verification.verified && verification.record?.formula) {
            formula = helpers.normalizeScoreMatrixFormulaConfig(verification.record.formula);
            actionRows = helpers.buildDashboardActionRows(stocks, "us", scans, formula);
          }
        }
        if (!actionRows.length) throw new Error("Saved US order basket unavailable.");
        const rows = actionRows.map(row => ({
          listing: row.stock.exchange + ":" + row.stock.symbol, symbol: row.stock.symbol, exchange: row.stock.exchange,
          signed: row.formulaScore, action: row.formulaAction,
          sourceRunIds: [...new Set([...row.stock.rows.map(source => source.meta.runId),
            ...(row.detail.technicalScanSourceRunId ? [row.detail.technicalScanSourceRunId] : [])])],
        }));
        if (active) setSource({final: null, rows, snapshot, listings: registry.listings, runs: flow.runs});
        return;
      }
      const routed = india ? routeIndiaFinal(final, (snapshot as ZerodhaPortfolioSnapshotDetail).holdings)! : final;
      const runs = india ? [] : await Promise.all([...new Set([final.source_runs.rebalance, final.source_runs.technical]
        .filter((id): id is number => id != null))].map(id => apiService.getRun(id)));
      if (active) setSource({final: routed, rows: routed.rows, snapshot, listings: registry.listings, runs});
    }
    void read().catch(error => {
      if (active) props.onChange({market: props.market, snapshotAt: props.snapshotAt, rows: [],
        error: error instanceof Error ? error.message : "Order basket unavailable."});
    });
    return () => { active = false; };
  }, [props.market, props.snapshotAt, props.onChange]);
  return source ? <CalculatedAllocation {...props} source={source} /> : null;
}

export function CalculatedAllocation({market, snapshotAt, onChange, source}: Props & {source: Source}) {
  const india = market === "india";
  const {final, rows, snapshot, listings, runs} = source;
  const quote = useBasketDisplayQuotes(true, market, rows.map(row => row.listing), String(final?.id ?? snapshotAt));
  const indiaSnapshot = india ? snapshot as ZerodhaPortfolioSnapshotDetail : null;
  const context = useMemo(() => kiteWeightContext(indiaSnapshot), [indiaSnapshot]);
  const assets = india
    ? {totalAssets: context.totalAssets, portfolioValue: context.portfolioValue,
        availableMargin: indiaSnapshot?.available_margin ?? null}
    : portfolioParameterAssets(snapshot, market, portfolioParameterMargin(snapshot, market));
  const finalRows = useMemo(() => new Map((final?.rows ?? []).map(row => [row.listing, row])), [final]);
  const stocks: Stock[] = rows.map(row => {
    const key = row.listing;
    const display = verifiedFetchedDisplayQuote(quote.quotes, row.symbol, row.exchange);
    const upstox = verifiedFetchedDisplayQuote(quote.upstoxQuotes, row.symbol, row.exchange);
    const exact = indiaSnapshot?.holdings.filter(h => stockIdentity(h.tradingsymbol, h.exchange) === key) ?? [];
    const ids = new Set([...exact.map(h => h.isin), upstox?.isin].filter((v): v is string => !!v));
    const isin = ids.size === 1 ? [...ids][0] : null;
    const venues = isin && row.verified_venues?.isin === isin ? row.verified_venues.listings : [key];
    const quantities = india ? venues.map(venue => {
      const [exchange, symbol] = venue.split(":");
      return kiteHoldingQuantity(indiaSnapshot, symbol, exchange);
    }) : [];
    const outside = isin && indiaSnapshot?.holdings.some(h => h.isin === isin &&
      !venues.includes(h.exchange + ":" + h.tradingsymbol) &&
      !finalRows.has(h.exchange + ":" + h.tradingsymbol));
    const identity = !india ? resolveUsIdentity(row, listings) : null;
    const us = !india && identity?.holdingSafe
      ? indmoneyHolding(snapshot as IndMoneyUsPortfolioSnapshotDetail, row.symbol, row.exchange, rows)
      : null;
    return {
      symbol: row.symbol, exchange: row.exchange, score: row.signed, action: row.action,
      ltp: display?.price ?? null, ltpAsOf: display?.asOf, ltpSource: display?.source,
      isin: outside || row.verified_venues && row.verified_venues.isin !== isin ? null : isin,
      currentValue: india ? context.valid ? venues.reduce((sum, venue) => sum + (context.values.get(venue) ?? 0), 0) : null : us?.currentValue ?? null,
      holdingQuantity: india ? quantities.every(holding => holding != null)
        ? quantities.reduce((sum, holding) => sum + (holding?.quantity ?? 0), 0) : null : us?.quantity ?? null,
      upstoxLtp: upstox?.price ?? null, upstoxSource: upstox?.source, upstoxAsOf: upstox?.asOf,
      investedValue: us?.investedValue ?? null,
      identityIssue: identity?.issue,
      verifiedUsIdentity: identity?.listing ? {securityId: identity.listing.security_id,
        exchangeAliases: identity.holdingSafe ? ["US"] : []} : undefined,
      vendorLtp: !india ? display?.price ?? null : null, vendorAsOf: display?.asOf, vendorSource: display?.source,
      scoreSources: runs.filter(run => !row.sourceRunIds || row.sourceRunIds.includes(run.id)).map(run => ({
        runId: run.id, createdAt: /(?:Z|[+-]\d\d:\d\d)$/i.test(run.created_at) ? run.created_at : run.created_at + "Z",
        completed: run.status === "completed", status: run.status,
        market: (["rebalance", "technical", "swing", "threats"] as const)
          .some(stage => isAnalysisRunForStage(run, stage, market)) ? market : null,
      })),
    };
  });
  const calculations = useBasketDisplayCalculations(true, market, stocks, assets.totalAssets,
    snapshotAt, india ? "Zerodha" : "INDmoney", assets, india ? "issuer-v2" : "listing-v1",
    final?.id, final ? finalRows : undefined);
  const asOf = final?.updated_at ?? runs.map(run => parseApiTimestamp(run.created_at)?.toISOString())
    .filter((date): date is string => !!date).sort().at(-1) ?? snapshotAt;
  const revision = final?.id ?? Math.max(0, ...runs.map(run => run.id));
  const orders = stocks.flatMap((stock): OrderBasketRow[] => {
    const metrics = calculations.metrics(stock);
    const listing = stockIdentity(stock.symbol, stock.exchange);
    const saved = finalRows.get(listing);
    const action = parseActionLabel(!india && saved ? saved.action ?? "" : basketActionGroup(
      metrics.comparison.action, india ? metrics.comparison.current : undefined, india ? metrics.target : undefined,
    ));
    if (!action) return [];
    const units = action === "Hold" ? 0 : suggestedDraftUnits(metrics.actionSizing.stocks);
    return [{
      listing: saved?.research_listing ?? listing, orderListing: listing, symbol: stock.symbol,
      action, units, amount: units === 0 ? 0 : editableDraftAmount(units, metrics.actionSizing.price),
      score: metrics.mean?.score ?? null, revision,
    }];
  });
  const result = JSON.stringify({
    market, snapshotAt, asOf, rows: orders,
    loading: calculations.loading || quote.loading,
    error: calculations.historyIssue || (!orders.length ? quote.error : undefined),
  });
  useEffect(() => { onChange(JSON.parse(result)); }, [result, onChange]);
  return null;
}
