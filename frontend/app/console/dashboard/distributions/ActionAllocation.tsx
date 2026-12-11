"use client";

import { useEffect, useMemo, useState } from "react";
import { useBasketDisplayCalculations, useBasketDisplayQuotes } from "@/components/BasketDisplayCalculations";
import { basketActionGroup, kiteHoldingQuantity, kiteWeightContext, indmoneyBasketHolding, stockIdentity, verifiedFetchedDisplayQuote } from "@/lib/basketDisplayCalculations";
import { editableDraftAmount, suggestedDraftUnits } from "@/lib/basketEditableDraft";
import { parseActionLabel } from "@/lib/actionColorScheme";
import { portfolioParameterAssets, portfolioParameterMargin } from "@/lib/portfolioParameters";
import { scorecardApi, type BasketFinal } from "@/lib/independentScorecards";
import { routeIndiaFinal } from "@/lib/scorecardBasket";
import { resolveUsIdentity, type VerifiedUsListing } from "@/lib/usSecurityIdentity";
import { parseApiTimestamp } from "@/lib/datetime";
import { apiService } from "@/services/api";
import { useMaximumStocksPreference } from "../preferences";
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
type Source = {
  final: BasketFinal;
  snapshot: ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail;
  listings: VerifiedUsListing[];
};

/** Read the saved sources for the default order basket. */
export default function ActionAllocation(props: Props) {
  const [source, setSource] = useState<Source | null>(null);
  useEffect(() => {
    let active = true;
    let inFlight = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const {market, snapshotAt, onChange} = props;
    const india = market === "india";
    onChange({market, snapshotAt, rows: [], loading: true});
    const load = async (): Promise<Source> => {
      if (india) {
        const [final, overview] = await Promise.all([
          scorecardApi(apiService, "india").latestFinal(), apiService.zerodhaPortfolioOverview(),
        ]);
        if (!final || !overview.latest) throw new Error("Saved order basket unavailable.");
        if (!Array.isArray(final.rows)) throw new Error("Saved order basket data is incomplete.");
        if (parseApiTimestamp(overview.latest.captured_at)?.getTime() !== parseApiTimestamp(snapshotAt)?.getTime()) throw new Error("Broker snapshot changed. Select Refresh Portfolios to reload.");
        return {final: routeIndiaFinal(final, overview.latest.holdings)!, snapshot: overview.latest, listings: []};
      }

      const read = scorecardApi(apiService, "indmoney_us");
      const [history, registry] = await Promise.all([
        apiService.getAutoRebalanceHistory("indmoney_us", {limit: 1}), apiService.indmoneyVerifiedListings(),
      ]);
      const sequence = history.items[0]?.sequence;
      const final = (sequence ? await read.usBasket(sequence) : null) ?? await read.latestFinal();
      if (!final?.snapshot_id) throw new Error("No US order basket with a saved broker snapshot is available.");
      if (!Array.isArray(final.rows)) throw new Error("Saved order basket data is incomplete.");
      const snapshot = await apiService.indmoneyUsPortfolioSnapshot(final.snapshot_id);
      if (!snapshot || (final.snapshot_at && parseApiTimestamp(snapshot.captured_at)?.getTime() !== parseApiTimestamp(final.snapshot_at)?.getTime())) {
        throw new Error("The saved US order basket snapshot is unavailable.");
      }
      return {final, snapshot, listings: registry.listings};
    };
    const refresh = async () => {
      if (!active || inFlight || !india && document.visibilityState === "hidden") return;
      inFlight = true;
      clearTimeout(timer);
      try {
        const result = await load();
        if (active) setSource(result);
      } catch (error) {
        if (active) {
          setSource(null);
          onChange({market, snapshotAt, rows: [], error: error instanceof Error ? error.message : "Order basket unavailable."});
        }
      } finally {
        inFlight = false;
        if (active && !india) timer = setTimeout(refresh, 60_000);
      }
    };
    void refresh();
    if (!india) document.addEventListener("visibilitychange", refresh);
    return () => {
      active = false;
      clearTimeout(timer);
      if (!india) document.removeEventListener("visibilitychange", refresh);
    };
  }, [props.market, props.snapshotAt, props.onChange]);
  return source ? <CalculatedAllocation {...props} source={source} /> : null;
}

export function CalculatedAllocation({market, snapshotAt, onChange, source}: Props & {source: Source}) {
  const india = market === "india";
  const [maximumStocks] = useMaximumStocksPreference(market);
  const {final, snapshot, listings} = source;
  const {rows} = final;
  const quote = useBasketDisplayQuotes(true, market, rows.map(row => row.listing),
    String(final.id ?? final.updated_at ?? final.revision_id), { upstoxOnly: india });
  const indiaSnapshot = india ? snapshot as ZerodhaPortfolioSnapshotDetail : null;
  const context = useMemo(() => kiteWeightContext(indiaSnapshot), [indiaSnapshot]);
  const assets = india
    ? {totalAssets: context.totalAssets, portfolioValue: context.portfolioValue,
        availableMargin: indiaSnapshot?.available_margin ?? null}
    : portfolioParameterAssets(snapshot, market, portfolioParameterMargin(snapshot, market));
  const finalRows = useMemo(() => new Map(rows.map(row => [row.listing, row])), [rows]);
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
    const us = india ? null : indmoneyBasketHolding(snapshot as IndMoneyUsPortfolioSnapshotDetail, row, rows, identity?.holdingSafe === true);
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
    };
  });
  const calculations = useBasketDisplayCalculations(true, market, stocks, assets.totalAssets,
    snapshot.captured_at, india ? "Zerodha" : "IndMoney", assets, india ? "issuer-v2" : "listing-final",
    final.id ?? undefined, finalRows, india ? undefined : {
      sequence: final.sequence, at: final.updated_at ?? null, policyKey: JSON.stringify(final.policy?.weights),
    });
  const { setParameters } = calculations;
  useEffect(() => {
    setParameters(previous => previous.maximumStocks === maximumStocks ? previous : { ...previous, maximumStocks });
  }, [maximumStocks, setParameters]);
  const asOf = final.updated_at ?? snapshot.captured_at;
  const revision = final.id ?? final.revision_id;
  const orders = stocks.flatMap((stock): OrderBasketRow[] => {
    const metrics = calculations.metrics(stock);
    const listing = stockIdentity(stock.symbol, stock.exchange);
    const saved = finalRows.get(listing);
    const action = parseActionLabel(basketActionGroup(metrics.comparison.action, metrics.comparison.current, metrics.target));
    if (!action) return [];
    const conflict = !india && "directionConflict" in metrics.actionSizing && metrics.actionSizing.directionConflict;
    const units = action === "Hold" ? 0 : conflict ? null : suggestedDraftUnits(metrics.actionSizing.stocks);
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
