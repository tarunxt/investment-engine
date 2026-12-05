import { indmoneyHolding, kiteHoldingQuantity, stockIdentity, validDisplayPrice } from "./basketDisplayCalculations.ts";
import type { IndMoneyUsPortfolioSnapshotDetail, ZerodhaPortfolioSnapshotDetail } from "../types/api";

export type BuyHistoryMarket = "india" | "us";
export type BuyHistoryListing = {symbol: string; exchange: string; isin?: string; aliases?: string[]};
export type BuyHistoryFill = {
  id: string; symbol: string; exchange: string; trade_date: string; executed_at: string | null;
  side: "BUY" | "SELL"; quantity: number; price: number;
  purchase_score: number | null; purchase_score_count: number;
  buy_screeners?: string[];
  buy_signal_sequence?: number | null;
  buy_signal_at?: string | null;
  buy_screener_source?: "linked_order" | "saved_buy_signal" | null;
};
export type BuyHistoryResponse = Record<string, BuyHistoryFill[]>;
type BasketListing = BuyHistoryListing & {
  usIdentityIssue?: boolean;
  group?: {isin: string; listings: string[]};
};
type Holding = {
  listing: BuyHistoryListing;
  quantity: number;
  averagePrice: number | null;
  lastPrice: number | null;
  dayChange: number | null;
};

const indiaVenue = (exchange: string) => exchange === "NSE" || exchange === "BSE";
const validIsin = (value: string | null | undefined): value is string => /^[A-Z]{2}[A-Z0-9]{9}[0-9]$/.test(value ?? "");
const finite = (value: number | null | undefined): value is number => typeof value === "number" && Number.isFinite(value);
const cost = (value: number | null | undefined) => finite(value) && value >= 0 ? value : null;

export function basketBuyHoldings(
  snapshot: ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail | null,
  market: BuyHistoryMarket,
  candidates: BasketListing[],
) {
  const result = new Map<string, Holding>();
  if (!snapshot || !Array.isArray(snapshot.holdings)) return result;
  if (market === "us") {
    if (!("parse_status" in snapshot)) return result;
    for (const {symbol, exchange, usIdentityIssue} of candidates) {
      if (usIdentityIssue) continue;
      const holding = indmoneyHolding(snapshot, symbol, exchange, candidates);
      if (!holding || !finite(holding.quantity) || holding.quantity <= 0) continue;
      const row = snapshot.holdings.find(item => item.symbol.trim().toUpperCase() === symbol);
      if (!row) continue;
      result.set(stockIdentity(symbol, exchange), {
        listing: {symbol, exchange}, quantity: holding.quantity,
        averagePrice: cost(row.average_price ?? (finite(row.invested_value) ? row.invested_value / holding.quantity : null)),
        lastPrice: validDisplayPrice(row.market_price),
        dayChange: finite(row.market_change_percent) ? row.market_change_percent : null,
      });
    }
    return result;
  }
  if (!("holdings_market_value" in snapshot)) return result;
  const held = (row: BasketListing) => kiteHoldingQuantity(snapshot, row.symbol, row.exchange)?.quantity;
  const activeKeys = new Set(candidates.filter(row => (held(row) ?? 0) > 0).map(row => stockIdentity(row.symbol, row.exchange)));
  for (const {symbol, exchange, group} of candidates) {
    if (!indiaVenue(exchange)) continue;
    const key = stockIdentity(symbol, exchange);
    const holdingKey = (row: ZerodhaPortfolioSnapshotDetail["holdings"][number]) =>
      stockIdentity(row.tradingsymbol.trim(), row.exchange.trim());
    const exact = snapshot.holdings.filter(row => holdingKey(row) === key);
    const verifiedAliases = group?.listings.filter(alias => alias !== key && !activeKeys.has(alias)) ?? [];
    const related = snapshot.holdings.filter(row => validIsin(row.isin) && row.isin === group?.isin &&
      verifiedAliases.includes(holdingKey(row)));
    const rows = [...exact, ...related].filter(row => finite(row.quantity) && finite(row.t1_quantity) &&
      row.quantity >= 0 && row.t1_quantity >= 0 && row.quantity + row.t1_quantity > 0);
    if (!rows.length || (held({symbol, exchange}) === undefined)) continue;
    const quantity = rows.reduce((sum, row) => sum + row.quantity! + row.t1_quantity!, 0);
    const isins = new Set(rows.map(row => row.isin));
    const isin = isins.size === 1 ? rows[0].isin : null;
    const separatePosition = validIsin(isin) && snapshot.holdings.some(row =>
      row.isin === isin && holdingKey(row) !== key && activeKeys.has(holdingKey(row)));
    const sources = {symbol, exchange, ...(validIsin(isin) && !separatePosition ? {isin, aliases: verifiedAliases} : {})};
    const valuation = exact.find(row => validDisplayPrice(row.last_price) !== null) ?? rows[0];
    const averagePrice = rows.every(row => finite(row.average_price) && row.average_price >= 0 && !row.discrepancy)
      ? rows.reduce((sum, row) => sum + (row.quantity! + row.t1_quantity!) * row.average_price!, 0) / quantity : null;
    result.set(key, {
      listing: sources, quantity, averagePrice, lastPrice: validDisplayPrice(valuation.last_price),
      dayChange: finite(valuation.day_change_percentage) ? valuation.day_change_percentage : null,
    });
  }
  return result;
}

export type BuyHistoryMetrics = {
  quantity: number; price: number | null; buyAmount: number | null; currentValue: number | null;
  profit: number | null; netChange: number | null; dayChange: number | null;
};

function metrics(quantity: number, price: number | null, ltp: number | null, dayChange: number | null,
  salePrice?: number): BuyHistoryMetrics {
  const buyAmount = price === null ? null : quantity * price;
  const currentValue = ltp === null ? null : quantity * ltp;
  const proceeds = salePrice === undefined ? currentValue : quantity * salePrice;
  const profit = proceeds === null || buyAmount === null ? null : proceeds - buyAmount;
  return {quantity, price, buyAmount, currentValue, profit, netChange: profit !== null && buyAmount
    ? 100 * profit / buyAmount : null, dayChange};
}

function near(left: number, right: number) {
  return Math.abs(left - right) <= Math.max(5e-13, Math.abs(right) * 1e-10);
}

export function basketBuyHistory(holding: Holding, ltp: number | null, fills: BuyHistoryFill[]) {
  const lastPrice = validDisplayPrice(ltp) ?? holding.lastPrice;
  const ordered = [...fills].sort((first, second) => first.trade_date.localeCompare(second.trade_date) ||
    (first.executed_at ?? "").localeCompare(second.executed_at ?? "") || first.id.localeCompare(second.id));
  const lots: {fill: BuyHistoryFill; remaining: number}[] = [];
  const sales = new Map<string, {price: number; basis: BuyHistoryFill[]}>();
  const dayTrades = new Map<string, {buys: Set<string | null>; sells: Set<string | null>}>();
  let queueIndex = 0;
  let unmatchedSale = false;
  for (const fill of ordered) {
    const day = dayTrades.get(fill.trade_date) ?? {buys: new Set(), sells: new Set()};
    dayTrades.set(fill.trade_date, day);
    if (fill.side === "BUY") {
      day.buys.add(fill.executed_at);
      lots.push({fill, remaining: fill.quantity});
      continue;
    }
    day.sells.add(fill.executed_at);
    const basis: BuyHistoryFill[] = [];
    let stillToMatch = fill.quantity;
    let totalCost = 0;
    while (queueIndex < lots.length && !near(stillToMatch, 0)) {
      const lot = lots[queueIndex];
      const matched = Math.min(lot.remaining, stillToMatch);
      totalCost += matched * lot.fill.price;
      basis.push(lot.fill);
      lot.remaining -= matched;
      stillToMatch -= matched;
      if (near(lot.remaining, 0)) queueIndex += 1;
    }
    if (near(stillToMatch, 0)) sales.set(fill.id, {price: totalCost / fill.quantity, basis});
    else unmatchedSale = true;
  }
  const uncertainOrder = [...dayTrades.values()].some(({buys, sells}) => buys.size > 0 && sells.size > 0 &&
    (buys.has(null) || sells.has(null) || [...buys].some(stamp => sells.has(stamp))));
  const openQuantity = lots.slice(queueIndex).reduce((sum, lot) => sum + lot.remaining, 0);
  const openCost = lots.slice(queueIndex).reduce((sum, lot) => sum + lot.remaining * lot.fill.price, 0);
  // A quantity match alone can hide a missing buy and sell, a split, or a
  // transfer. Compare against the broker's cost before displaying realized P&L.
  const reconciled = !unmatchedSale && !uncertainOrder && openQuantity > 0 && near(openQuantity, holding.quantity) &&
    holding.averagePrice !== null && Math.abs(openCost / openQuantity - holding.averagePrice) <= 0.02;
  const transactions = ordered.reverse().map(fill => {
    const sale = fill.side === "SELL";
    const matched = sale && reconciled ? sales.get(fill.id) : undefined;
    const basis = matched?.basis ?? (sale ? [] : [fill]);
    const scores = [...new Set(basis.map(lot => lot.purchase_score))];
    const score = scores.length === 1 ? scores[0] : null;
    return {
      fill,
      metrics: metrics(fill.quantity, sale ? matched?.price ?? null : fill.price, lastPrice, holding.dayChange,
        sale ? fill.price : undefined),
      score, basis, mixedPurchaseScores: scores.length > 1,
    };
  });
  const single = transactions.length === 1 && transactions[0].fill.side === "BUY" && reconciled;
  return {
    summary: metrics(holding.quantity, holding.averagePrice, lastPrice, transactions.length > 0 ? null : holding.dayChange),
    primary: single ? transactions[0] : null,
    transactions: single ? [] : transactions,
    reconciled,
  };
}
