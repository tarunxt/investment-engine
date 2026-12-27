import { indmoneyHolding, kiteHoldingQuantity, stockIdentity, validDisplayPrice } from "./basketDisplayCalculations.ts";
import type { IndMoneyUsPortfolioSnapshotDetail, ZerodhaPortfolioSnapshotDetail } from "../types/api";

export type BuyHistoryMarket = "india" | "us";
export type BuyHistoryListing = {symbol: string; exchange: string; isin?: string; aliases?: string[]};
export type BuyHistoryFill = {
  id: string; symbol: string; exchange: string; trade_date: string; executed_at: string | null;
  side: "BUY" | "SELL"; quantity: number; price: number; delivery_quantity?: number | null;
  purchase_score: number | null; purchase_score_count: number;
  purchase_score_at?: string | null;
  buy_screeners?: string[];
  buy_signal_sequence?: number | null;
  buy_signal_at?: string | null;
  buy_screener_source?: "linked_order" | "saved_buy_signal" | "prior_screener" | "approved_basket" | null;
  purchase_final_score?: number | null;
  purchase_approval_id?: number | null;
  purchase_workflow_final_id?: number | null;
  purchase_workflow_sequence?: number | null;
  purchase_score_window_days?: number | null;
};
export type BuyHistoryResponse = Record<string, BuyHistoryFill[]>;

// Basket-row acquisition evidence must use the holdings capture that supplied
// the saved rows. A failed run has no such capture, even if the broker ledger
// is independently reconciled against a newer snapshot.
type BuyHistorySnapshot = ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail;
export function selectBasketBuyHistorySnapshot(
  market: BuyHistoryMarket, pinned: BuyHistorySnapshot | null,
  current: BuyHistorySnapshot | null | undefined, hasSavedRows: boolean,
): BuyHistorySnapshot | null {
  if (market === "india") return current ?? pinned;
  return hasSavedRows && pinned && "parse_status" in pinned ? pinned : null;
}

export type ReconciliationSnapshot = {id: number; captured_at: string; holdingCount: number};
export function brokerReconciliationSnapshot(snapshot: BuyHistorySnapshot | null | undefined): ReconciliationSnapshot | null {
  if (!snapshot || !("parse_status" in snapshot) || !Array.isArray(snapshot.holdings)
      || !Number.isInteger(snapshot.id) || !Number.isFinite(Date.parse(snapshot.captured_at))) return null;
  return {id: snapshot.id, captured_at: snapshot.captured_at, holdingCount: Math.max(snapshot.holdings.length,
    Number.isInteger(snapshot.holdings_count) ? snapshot.holdings_count : 0,
    Number.isInteger(snapshot.reported_holdings_count) ? snapshot.reported_holdings_count! : 0)};
}

export function reconciliationMatchesSnapshot(
  expected: ReconciliationSnapshot, status: {snapshot_id?: number | null; snapshot_at: string | null;
    holding_count: number; reconciled_count: number; checked_at: string} | null,
): boolean {
  return Boolean(status && status.snapshot_id === expected.id && status.snapshot_at &&
    Number.isFinite(Date.parse(expected.captured_at)) && Date.parse(status.snapshot_at) === Date.parse(expected.captured_at) &&
    Number.isFinite(Date.parse(status.checked_at)) && Date.parse(status.checked_at) >= Date.parse(expected.captured_at) &&
    status.holding_count === expected.holdingCount && Number.isInteger(status.reconciled_count) &&
    status.reconciled_count >= 0 && status.reconciled_count <= status.holding_count);
}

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

function metrics(quantity: number, price: number | null, ltp: number | null, dayChange: number | null): BuyHistoryMetrics {
  const buyAmount = price === null ? null : quantity * price;
  const currentValue = ltp === null ? null : quantity * ltp;
  const profit = currentValue === null || buyAmount === null ? null : currentValue - buyAmount;
  return {quantity, price, buyAmount, currentValue, profit, netChange: profit !== null && buyAmount
    ? 100 * profit / buyAmount : null, dayChange};
}

type OpenBuyLot = {fill: BuyHistoryFill; quantity: number};
type OpenBuyRow = {lots: OpenBuyLot[]; metrics: BuyHistoryMetrics};

// Trade reports support up to 12 fractional share digits.
const shareQuantity = (quantity: number) => Number(quantity.toFixed(12));

export function basketBuyHistory(holding: Holding, ltp: number | null, fills: BuyHistoryFill[] | undefined) {
  const lastPrice = validDisplayPrice(ltp) ?? holding.lastPrice;
  const ordered = [...(fills ?? [])].sort((first, second) => first.trade_date.localeCompare(second.trade_date) ||
    (first.executed_at ?? "").localeCompare(second.executed_at ?? "") || first.id.localeCompare(second.id));
  const lots: {fill: BuyHistoryFill; remaining: number}[] = [];
  const dayTrades = new Map<string, {buys: Set<string | null>; sells: Set<string | null>}>();
  let queueIndex = 0;
  let unmatchedSale = false;
  let adjusted = false;
  for (const fill of ordered) {
    // Only the backend's broker-snapshot corroborated receipt can change
    // remaining delivery quantities. Executed quantities remain raw.
    const delivery = indiaVenue(holding.listing.exchange) ? fill.delivery_quantity : null;
    const units = delivery ?? fill.quantity;
    if (!finite(units) || units < 0 || units > fill.quantity) { unmatchedSale = true; continue; }
    if (delivery != null && delivery !== fill.quantity) adjusted = true;
    if (!units) continue;
    const day = dayTrades.get(fill.trade_date) ?? {buys: new Set(), sells: new Set()};
    dayTrades.set(fill.trade_date, day);
    if (fill.side === "BUY") {
      day.buys.add(fill.executed_at);
      lots.push({fill, remaining: units});
      continue;
    }
    day.sells.add(fill.executed_at);
    let stillToMatch = units;
    while (queueIndex < lots.length && stillToMatch > 0) {
      const lot = lots[queueIndex];
      const matched = Math.min(lot.remaining, stillToMatch);
      lot.remaining = shareQuantity(lot.remaining - matched);
      stillToMatch = shareQuantity(stillToMatch - matched);
      if (lot.remaining === 0) queueIndex += 1;
    }
    if (stillToMatch > 0) unmatchedSale = true;
  }
  const uncertainOrder = [...dayTrades.values()].some(({buys, sells}) => buys.size > 0 && sells.size > 0 &&
    (buys.has(null) || sells.has(null) || [...buys].some(stamp => sells.has(stamp))));
  const openLots = lots.slice(queueIndex);
  const openQuantity = openLots.reduce((sum, lot) => shareQuantity(sum + lot.remaining), 0);
  const openCost = openLots.reduce((sum, lot) => sum + lot.remaining * lot.fill.price, 0);
  // INDmoney holdings and execution reports can round fractional shares differently.
  const quantityTolerance = indiaVenue(holding.listing.exchange) ? 0 : 0.00000001;
  const reconciled = !unmatchedSale && !uncertainOrder && openQuantity > 0 &&
    Math.abs(shareQuantity(openQuantity - holding.quantity)) <= quantityTolerance &&
    holding.averagePrice !== null && Math.abs(openCost / openQuantity - holding.averagePrice) <= 0.02;

  // An excess in the imported history can only reduce the oldest open lots under FIFO.
  const days = new Map<string, OpenBuyLot[]>();
  let unitsToDisplay = shareQuantity(holding.quantity);
  for (let index = openLots.length - 1; index >= 0 && unitsToDisplay > 0; index -= 1) {
    const {fill, remaining} = openLots[index];
    const quantity = Math.min(remaining, unitsToDisplay);
    const day = days.get(fill.trade_date) ?? [];
    day.push({fill, quantity});
    days.set(fill.trade_date, day);
    unitsToDisplay = shareQuantity(unitsToDisplay - quantity);
  }
  const transactions: OpenBuyRow[] = [...days.values()].map(lots => {
    const quantity = lots.reduce((sum, lot) => shareQuantity(sum + lot.quantity), 0);
    const buyAmount = lots.reduce((sum, lot) => sum + lot.quantity * lot.fill.price, 0);
    return {lots, metrics: metrics(quantity, buyAmount / quantity, lastPrice, holding.dayChange)};
  });
  if (fills !== undefined && unitsToDisplay > 0 && (!transactions.length || unitsToDisplay > quantityTolerance)) {
    transactions.push({lots: [], metrics: metrics(unitsToDisplay, null, lastPrice, holding.dayChange)});
  }
  const single = ordered.length === 1 && transactions.length === 1 && reconciled;
  return {
    summary: metrics(holding.quantity, holding.averagePrice, lastPrice, transactions.length > 0 ? null : holding.dayChange),
    primary: single ? transactions[0] : null,
    transactions: single ? [] : transactions,
    reconciled,
    deliveryNetted: adjusted && reconciled,
  };
}


export function buyHistoryCoverage(holdings: Map<string, Holding>, rows: BuyHistoryResponse) {
  const coverage = {total: holdings.size, reconciled: 0, scored: 0, missing: [] as string[], unreconciled: [] as string[]};
  for (const [key, holding] of holdings) {
    const history = basketBuyHistory(holding, null, rows[key] ?? []);
    const transactions = history.primary ? [history.primary] : history.transactions;
    const hasGap = transactions.some(transaction => !transaction.lots.length);
    if (hasGap) coverage.missing.push(key);
    else if (!history.reconciled) coverage.unreconciled.push(key);
    if (history.reconciled) {
      coverage.reconciled++;
      if (transactions.every(transaction => transaction.lots.length > 0 &&
        transaction.lots.every(({fill}) => fill.purchase_score != null))) coverage.scored++;
    }
  }
  return coverage;
}

type FrozenUsHolding = BasketListing & {listing: string; identity?: string; origin: string; settled: number | null; units: number | null};

/** Saved identity may recover acquisition history, never a quote/vendor mapping
 * or execution entitlement. The current and archived broker capture must be
 * the identical immutable snapshot; quantity and unique exact venue must agree. */
export function recoverSavedUsBuyHoldings(
  current: ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail | null,
  pinned: ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail | null,
  holdings: Map<string, Holding>, candidates: BasketListing[], saved: FrozenUsHolding[],
) {
  if (!current || !pinned || !("parse_status" in current) || !("parse_status" in pinned)
      || !Number.isInteger(current.id) || current.id !== pinned.id
      || !Number.isFinite(Date.parse(current.captured_at))
      || Date.parse(current.captured_at) !== Date.parse(pinned.captured_at)) return holdings;
  const mic: Record<string,string> = {NASDAQ:"XNAS", NYSE:"XNYS", NYSEARCA:"ARCX", NYSEAMERICAN:"XASE"};
  const valid = (row: FrozenUsHolding) => {
    if (!["holding", "both"].includes(row.origin) || row.listing !== stockIdentity(row.symbol, row.exchange)
        || !mic[row.exchange] || !row.identity?.startsWith("us:") || !finite(row.settled)
        || row.settled <= 0 || row.settled !== row.units) return false;
    try {
      const parts: unknown = JSON.parse(row.identity.slice(3));
      return Array.isArray(parts) && parts.length === 3 && parts[1] === mic[row.exchange]
        && typeof parts[0] === "string" && Boolean(parts[0].trim())
        && typeof parts[2] === "string" && Boolean(parts[2].trim());
    } catch { return false; }
  };
  const result = new Map(holdings);
  const roster = saved.map(row => ({symbol: row.symbol, exchange: row.exchange,
    usIdentityIssue: !valid(row) || saved.filter(other => other.symbol === row.symbol).length !== 1 ||
      saved.filter(other => other.identity === row.identity).length !== 1 ||
      candidates.some(other => other.symbol === row.symbol && other.exchange !== row.exchange)}));
  for (const [key, holding] of basketBuyHoldings(current, "us", roster)) {
    const row = saved.find(item => item.listing === key);
    if (row && row.settled === holding.quantity && !result.has(key)) result.set(key, holding);
  }
  return result;
}

/** Coverage denominator is the source broker roster, not the mapped subset. */
export function basketBrokerBuyCoverage(
  holdings: Map<string, Holding>, rows: BuyHistoryResponse,
  snapshot: ZerodhaPortfolioSnapshotDetail | IndMoneyUsPortfolioSnapshotDetail | null,
  market: BuyHistoryMarket,
) {
  const coverage = buyHistoryCoverage(holdings, rows);
  const identityGaps: string[] = [];
  if (market !== "us" || !snapshot || !("parse_status" in snapshot) || !Array.isArray(snapshot.holdings)) return {...coverage, identityGaps};
  const total = Math.max(snapshot.holdings.length,
    Number.isInteger(snapshot.holdings_count) ? snapshot.holdings_count : 0,
    Number.isInteger(snapshot.reported_holdings_count) ? snapshot.reported_holdings_count! : 0);
  const matched = [...holdings.values()];
  for (const [index, raw] of snapshot.holdings.entries()) {
    const symbol = typeof raw?.symbol === "string" ? raw.symbol.trim().toUpperCase() : "";
    const unique = Boolean(symbol) && snapshot.holdings.filter(row => typeof row?.symbol === "string" && row.symbol.trim().toUpperCase() === symbol).length === 1;
    if (!unique || matched.filter(row => row.listing.symbol === symbol && row.quantity === raw.quantity).length !== 1)
      identityGaps.push(symbol || `Broker row ${index+1}`);
  }
  if (total > snapshot.holdings.length) identityGaps.push(`${total-snapshot.holdings.length} unparsed broker row(s)`);
  return {...coverage, total, identityGaps};
}



type PartialUsFinal = {
  id: number | null; revision_id: number; sequence: number; analysis_only?: boolean;
  snapshot_id?: number | null; snapshot_at?: string | null;
  stage2_coverage?: {status: string; analysis_only: boolean; holdings: number | null; holdings_available?: boolean};
  rows: (FrozenUsHolding & {trade_eligible?: boolean; suggested_units: number | null})[];
};
export type PartialUsBuyHistoryReceipt = {
  finalId: number; revisionId: number; sequence: number;
  snapshot: IndMoneyUsPortfolioSnapshotDetail; holdings: Map<string, Holding>;
};

/** Historical evidence is separate from the actual basket. Never supply this
 * receipt's snapshot or holdings to an allocation, quote or order path. */
export function partialUsBuyHistoryReceipt(final: PartialUsFinal, snapshot: BuyHistorySnapshot | null,
  expectedSequence?: number): PartialUsBuyHistoryReceipt | null {
  const positiveId = (id: unknown): id is number => typeof id === "number" && Number.isSafeInteger(id) && id > 0;
  if (final.analysis_only !== true || !positiveId(final.id) || !positiveId(final.revision_id) ||
      !positiveId(final.sequence) || (expectedSequence !== undefined && final.sequence !== expectedSequence) ||
      final.stage2_coverage?.status !== "partial" || final.stage2_coverage.analysis_only !== true ||
      final.stage2_coverage.holdings_available === false ||
      !Array.isArray(final.rows) || final.rows.some(row => row.trade_eligible !== false ||
        (row.suggested_units !== null && row.suggested_units !== 0)) ||
      !snapshot || !("parse_status" in snapshot) || snapshot.parse_status !== "parsed" ||
      !positiveId(final.snapshot_id) || snapshot.id !== final.snapshot_id || !final.snapshot_at ||
      !Number.isFinite(Date.parse(final.snapshot_at)) || Date.parse(snapshot.captured_at) !== Date.parse(final.snapshot_at) ||
      !Array.isArray(snapshot.holdings) || !positiveId(snapshot.holdings_count) ||
      snapshot.holdings_count !== snapshot.holdings.length ||
      (snapshot.reported_holdings_count !== null && snapshot.reported_holdings_count !== snapshot.holdings_count) ||
      final.stage2_coverage.holdings !== snapshot.holdings_count) return null;
  const held = final.rows.filter(row => row.origin === "holding" || row.origin === "both");
  if (held.length !== snapshot.holdings_count) return null;
  const holdings = recoverSavedUsBuyHoldings(snapshot, snapshot, new Map(), [], final.rows);
  const coverage = basketBrokerBuyCoverage(holdings, {}, snapshot, "us");
  if (holdings.size !== snapshot.holdings_count || coverage.identityGaps.length) return null;
  return {finalId: final.id, revisionId: final.revision_id, sequence: final.sequence, snapshot, holdings};
}

export function partialUsBuyHistoryCoverage(receipt: PartialUsBuyHistoryReceipt, rows: BuyHistoryResponse) {
  const coverage = basketBrokerBuyCoverage(receipt.holdings, rows, receipt.snapshot, "us");
  const evidence = [...receipt.holdings].map(([listing, holding]) => {
    const history = basketBuyHistory(holding, null, rows[listing] ?? []);
    const transactions = history.primary ? [history.primary] : history.transactions;
    const lots = transactions.flatMap(transaction => transaction.lots);
    const scored = history.reconciled && lots.length > 0 &&
      lots.every(({fill}) => fill.purchase_score !== null && Number.isFinite(fill.purchase_score));
    const screened = history.reconciled && lots.length > 0 &&
      lots.every(({fill}) => Array.isArray(fill.buy_screeners) && fill.buy_screeners.some(label => typeof label === "string" && label.trim()));
    return {listing, reconciled: history.reconciled, scored, screened, lots};
  });
  return {...coverage, scored: evidence.filter(row => row.scored).length,
    screened: evidence.filter(row => row.screened).length, evidence};
}
