import { planZerodhaCash, type CashPlan } from "./zerodhaCashAllocation.ts";
import { allocateStrategySlots, type StrategyAllocation, type StrategyMatches } from "./basketStrategyAllocation.ts";
import { DEFAULT_MAXIMUM_STOCKS } from "./portfolioParameters.ts";
/** Versioned allocation interpretation only. Raw formula arithmetic and frozen snapshots are unchanged. */
export const ALLOCATION_SCORE_POLICY = 'score-matrix-raw-effective-v2' as const;
export function allocationScoreContract(rawScore: number | null | undefined) {
  const raw = typeof rawScore === 'number' && Number.isFinite(rawScore) ? rawScore : null;
  return { scorePolicy: ALLOCATION_SCORE_POLICY, rawScore: raw, effectiveScore: raw === null ? null : Math.min(3, Math.max(-3, raw)) };
}
export type AllocationScoreContract = ReturnType<typeof allocationScoreContract>;
export type ExcludedScoreObservation = { row: SavedScoreObservation; reason: string };
export type SavedScoreObservation = { id: number | string; run_id: number; symbol: string; exchange: string | null; covered_at: string; score: number | null; action: string | null; formula_version: string; completed: boolean; eligible?: boolean; run_status?: string; coverage_status: string; source_run_ids?: number[]; rawScore?: number | null; effectiveScore?: number | null; scorePolicy?: string };
export type CurrentScoreCalculation = Partial<AllocationScoreContract> & { symbol: string; exchange: string; market: 'india' | 'us'; score: number | null; action?: string | null; calculatedAt: string; sources: { runId: number; createdAt: string; completed: boolean; status?: string; market: 'india' | 'us' | null }[] };
export type WorkflowCalculation = {
  kind: "weighted" | "signed" | "coverage" | "mean"; investor_profile?:string; formula_version?:string; terms: {raw?:number|null;assigned?:number;evidence?:number;points?:number; name: string; score: number | null; weight: number | null}[];
  divisor?: number | null; signed?: number | null; rationale?: number | null; mean_action?: number | null;
  pairwise?: number | null; threat?: number | null;
};
export type WorkflowFinalObservation = { calculation?: WorkflowCalculation; sequence: number; symbol: string; exchange: string; covered_at: string; score: number | null; currentBasket?: boolean; source?: "published" | "analysis_only"; final_id?: number };
export type WorkflowScoreChartData = {
  start: string;
  end: string;
  scores: (WorkflowFinalObservation & { score: number })[];
  purchases: {
    date: string;
    listing: string;
    quantity: number;
    captured_at?: string;
    price?: number | null;
    amount?: number | null;
  }[];
};
export type BasketScoreHistory = { basis?: 'workflow_final' | 'analysis_workflow_final'; analysis_final_id?: number; workflow_finals?: WorkflowFinalObservation[]; market: 'india' | 'us'; symbols: string[]; as_of: string; window_start: string; timezone: string; days: number; truncated: boolean; observations: SavedScoreObservation[]; notes: string[] };
export type BasketScoreHistoryRequest = Pick<BasketScoreHistory, "market" | "symbols" | "days" | "basis" | "analysis_final_id"> & { as_of?: string };
export type DisplayParameters = { maximumStocks: number; days: number; cash: number; normalised: number; valid: boolean };
export const defaultDisplayParameters = (): DisplayParameters => ({ maximumStocks: DEFAULT_MAXIMUM_STOCKS, days: 5, cash: 5, normalised: 9.5, valid: true });
export const stockIdentity = (symbol: string, exchange: string) => `${exchange.toUpperCase()}:${symbol.toUpperCase()}`;
export const BASKET_QUOTE_MAX_AGE_MS = 120_000;
export function workflowFinalMean(history: BasketScoreHistory, symbol: string, exchange: string, current?: WorkflowFinalObservation) {
  const start = Date.parse(history.window_start), end = Date.parse(history.as_of);
  const eligible = (row: WorkflowFinalObservation): row is WorkflowFinalObservation & {score:number} =>
    row.symbol === symbol && row.exchange === exchange && Number.isSafeInteger(row.sequence) && row.sequence > 0 &&
    typeof row.score === "number" && Number.isFinite(row.score) && row.score >= 0 && row.score <= 100 &&
    Date.parse(row.covered_at) > start && Date.parse(row.covered_at) <= end;
  const saved = (history.basis === 'workflow_final' || history.basis === 'analysis_workflow_final' ? history.workflow_finals ?? [] : []).filter(eligible);
  const rows = current && eligible(current) && !history.truncated
    ? [...saved.filter(row => row.sequence !== current.sequence), {...current, currentBasket: true}]
    : saved;
  const sum = rows.reduce((total, row) => total + row.score, 0);
  const complete = !history.truncated && rows.length > 0 && new Set(rows.map(row => row.sequence)).size === rows.length;
  return { rows, sum, score: complete ? sum / rows.length : null };
}
export function historicalMean(history: BasketScoreHistory, symbol: string, exchange: string, current?: CurrentScoreCalculation, verifiedIdentity?: {securityId:string;exchangeAliases:readonly string[]}) {
  const start = Date.parse(history.window_start), end = Date.parse(history.as_of);
  const acceptedVenues = new Set([exchange.toUpperCase(), ...(history.market === 'us' && verifiedIdentity?.securityId ? verifiedIdentity.exchangeAliases.filter(value => value === 'US') : [])]);
  const seen = new Set<number>();
  const excludedRows: ExcludedScoreObservation[] = [];
  // New current observations explicitly opt into the versioned effective-score contract.
  // No such interpretation is ever applied to original saved observations.
  const contract = allocationScoreContract(current?.score);
  const effectiveCurrent = current?.scorePolicy === ALLOCATION_SCORE_POLICY
    && current.rawScore === current.score && current.effectiveScore === contract.effectiveScore;
  const currentScore = effectiveCurrent ? contract.effectiveScore : current?.score;
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start || !Array.isArray(history.observations)) return { rows: [], sum: 0, score: null, excludedRows };
  const currentTime = Date.parse(current?.calculatedAt ?? '');
  const validCurrent = current && current.symbol.toUpperCase() === symbol.toUpperCase() && current.exchange.toUpperCase() === exchange.toUpperCase() && current.market === history.market && typeof currentScore === 'number' && Number.isFinite(currentScore) && currentScore >= -3 && currentScore <= 3 && (!current.scorePolicy || effectiveCurrent) && currentTime > start && currentTime <= end && current.sources.length > 0 && current.sources.every(source => Number.isSafeInteger(source.runId) && source.runId > 0 && (source.completed === true || source.status === 'partial') && source.market === history.market && Date.parse(source.createdAt) > start && Date.parse(source.createdAt) <= end);
  const currentIds = new Set(validCurrent ? current.sources.map(source => source.runId) : []);
  const fingerprints = new Map<number, Set<string>>();
  for (const row of history.observations) {
    const time = Date.parse(row?.covered_at ?? '');
    if (history.market === 'us' && verifiedIdentity?.securityId && row?.symbol?.toUpperCase() === symbol.toUpperCase() && acceptedVenues.has(row.exchange?.toUpperCase() ?? '') && time > start && time <= end && (row.completed || row.eligible) && row.coverage_status === 'suggested' && typeof row.score === 'number' && Number.isFinite(row.score)) {
      const values = fingerprints.get(row.run_id) ?? new Set<string>(); values.add(JSON.stringify([row.score,row.action])); fingerprints.set(row.run_id,values);
    }
  }
  const rows = history.observations.filter(row => {
    if (!row || typeof row.symbol !== 'string' || typeof row.exchange !== 'string') return false;
    const time = Date.parse(row.covered_at);
    if ((fingerprints.get(row.run_id)?.size ?? 0) > 1 && row.symbol.toUpperCase() === symbol.toUpperCase() && acceptedVenues.has(row.exchange.toUpperCase())) {
      excludedRows.push({row,reason:'Conflicting saved alias observations from the same run; original scores and identities are preserved and no observation is chosen.'}); return false;
    }
    if (row.symbol?.toUpperCase() === symbol.toUpperCase() && acceptedVenues.has(row.exchange?.toUpperCase())
      && Number.isFinite(time) && time > start && time <= end && typeof row.score === 'number' && Number.isFinite(row.score) && (row.score < -3 || row.score > 3)) {
      excludedRows.push({ row, reason: 'Original saved score is outside −3 through +3. Legacy eligibility is unchanged; no effective score has been substituted.' });
    }
    if (!row || typeof row.symbol !== 'string' || typeof row.exchange !== 'string' || !Number.isSafeInteger(row.run_id) || seen.has(row.run_id) || row.symbol.toUpperCase() !== symbol.toUpperCase() || !acceptedVenues.has(row.exchange?.toUpperCase()) || (row.completed !== true && row.eligible !== true) || row.coverage_status !== 'suggested' || typeof row.score !== 'number' || !Number.isFinite(row.score) || row.score < -3 || row.score > 3 || time <= start || time > end || !Number.isFinite(time)) return false;
    if (currentIds.has(row.run_id)) return false;
    seen.add(row.run_id); return true;
  });
  if (validCurrent) rows.unshift({ id: `current:${[...currentIds].sort((a,b)=>a-b).join(',')}`, run_id: Math.max(...currentIds), source_run_ids: [...currentIds].sort((a,b)=>a-b), symbol, exchange, covered_at: current.calculatedAt, score: currentScore!, ...(effectiveCurrent ? contract : {}), action: ['Sell All', 'Trim', 'Hold', 'Add more', 'Buy New'].includes(current.action ?? '') ? current.action! : null, formula_version: `Current calculation · ${effectiveCurrent ? ALLOCATION_SCORE_POLICY + ' · effective allocation score' : 'displayed basket Score'}${current.sources.some(source => source.status === 'partial') ? ' · partially usable source output' : ''}; not an original saved decision`, completed: true, coverage_status: 'suggested' });
  const sum = rows.reduce((sum, row) => sum + row.score!, 0);
  return { rows, sum, score: history.truncated || !rows.length ? null : sum / rows.length, excludedRows };
}
/** Display-only diagnostics. Never relax historicalMean eligibility or date bounds. */
export function scoreSourceIssues(history: BasketScoreHistory, sources: CurrentScoreCalculation['sources']) {
  if (!sources.length) return ['No saved source-run provenance is available for the displayed calculation.'];
  const start = Date.parse(history.window_start), end = Date.parse(history.as_of);
  return sources.flatMap(source => {
    const label = `Run #${source.runId}`, time = Date.parse(source.createdAt);
    const issues: string[] = [];
    if (!Number.isSafeInteger(source.runId) || source.runId <= 0) issues.push('Source run identity is invalid.');
    if (source.market !== history.market) issues.push(`${label}: market provenance is missing or does not match this basket.`);
    if (!source.completed && source.status !== 'partial') issues.push(`${label}: status ${source.status ?? 'unknown'} is not eligible completed or partial output.`);
    if (!Number.isFinite(time)) issues.push(`${label}: source timestamp is unavailable.`);
    else if (time <= start) issues.push(`${label}: recorded ${source.createdAt}, outside the selected ${history.days}-day window (too old).`);
    else if (time > end) issues.push(`${label}: recorded ${source.createdAt}, after this score window.`);
    return issues;
  });
}
type RankedStock = { key: string; score: number };

function rankDisplayScores(stocks: { key: string; score: number | null }[], parameters: DisplayParameters) {
  if (!parameters.valid || !Number.isSafeInteger(parameters.maximumStocks) || parameters.maximumStocks <= 0) return [];
  return stocks.filter((row): row is RankedStock => typeof row.score === 'number' && Number.isFinite(row.score) && row.score > 0)
    .sort((a, b) => b.score - a.score || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
}

function weighDisplayScores(selected: RankedStock[], parameters: DisplayParameters, reservedWeight = 0) {
  const denominator = selected.reduce((sum, row) => sum + row.score, 0);
  const weights = new Map<string, number>();
  if (Number.isFinite(denominator) && denominator > 0 && parameters.cash >= 0 && parameters.cash <= 100 && parameters.normalised >= 0 && parameters.normalised <= 100) {
    const availableWeight = Math.max(0, 1 - parameters.cash / 100 - reservedWeight);
    for (const row of selected) weights.set(row.key, Math.min(row.score * availableWeight / denominator, parameters.normalised / 100));
  }
  return { denominator, weights };
}

export function allocateDisplayScores(stocks: { key: string; score: number | null }[], parameters: DisplayParameters, reservedWeight = 0) {
  const ranked = rankDisplayScores(stocks, parameters);
  const selected = ranked.slice(0, parameters.maximumStocks);
  return { ...weighDisplayScores(selected, parameters, reservedWeight), selected, ranked };
}

export function allocateUsWorkflowBasket(
  stocks: {key: string; score: number; currentValue: number; matches?: StrategyMatches}[],
  parameters: DisplayParameters,
  assets: number | null,
  portfolioValue: number | null,
  setupAllocation?: StrategyAllocation,
) {
  const allocatedHoldings = stocks.reduce((sum, stock) => sum + stock.currentValue, 0);
  if (!parameters.valid || !Number.isSafeInteger(parameters.maximumStocks) || parameters.maximumStocks <= 0
    || !Number.isFinite(parameters.cash) || parameters.cash < 0 || parameters.cash > 100
    || !Number.isFinite(parameters.normalised) || parameters.normalised < 0 || parameters.normalised > 100
    || assets == null || !Number.isFinite(assets) || assets <= 0
    || portfolioValue == null || !Number.isFinite(portfolioValue) || portfolioValue < 0
    || allocatedHoldings > portfolioValue + 1e-7) return null;

  const carried = Math.max(0, portfolioValue - allocatedHoldings);
  // Cap each target against total assets and size the scored portion from the
  // funds remaining after reserving cash and the value of untouched positions.
  const ranked = rankDisplayScores(stocks, parameters);
  const strategies = setupAllocation ? allocateStrategySlots(ranked, stocks.map(stock => ({
    key: stock.key, issuer: stock.key, matches: stock.matches,
  })), setupAllocation, parameters.maximumStocks) : undefined;
  const selected = strategies ? ranked.filter(stock => strategies.selected.has(stock.key)) : ranked.slice(0, parameters.maximumStocks);
  const allocation = { ...weighDisplayScores(selected, parameters, carried / assets), ranked, selected };
  const targetWeight = [...allocation.weights.values()].reduce((sum, weight) => sum + weight, 0);
  const investments = carried + targetWeight * assets;
  return { allocation, carried, investments, cash: assets - investments, strategies };
}
// Excel ROUND(x, 0): halfway values round away from zero. Display allocations are nonnegative.
export const excelRound = (value: number) => Math.sign(value) * Math.floor(Math.abs(value) + 0.5);
export function brokerDisplayAllocation(weight: number | undefined, assets: number | null, ltp: number | null, market: 'india' | 'us') {
  if (weight === undefined || !Number.isFinite(weight) || weight < 0 || assets === null || !Number.isFinite(assets) || assets < 0) return null;
  const unroundedAmount = weight * assets;
  if (!Number.isFinite(unroundedAmount)) return null;
  const validPrice = ltp !== null && Number.isFinite(ltp) && ltp > 0;
  if (market === 'us') {
    const amount = unroundedAmount;
    const stocks = validPrice && Number.isFinite(amount / ltp!) ? amount / ltp! : null;
    return { unroundedAmount, unroundedStocks: stocks, amount, stocks };
  }
  if (!validPrice) return { unroundedAmount, unroundedStocks: null, amount: null, stocks: null };
  const unroundedStocks = unroundedAmount / ltp!, stocks = excelRound(unroundedStocks);
  return { unroundedAmount, unroundedStocks, amount: stocks * ltp!, stocks };
}
export function displayScoreAccepted(score: number | null, lower: number, upper: number, showAll: boolean) {
  return showAll || typeof score === 'number' && Number.isFinite(score) && score >= -3 && score <= 3 && (score <= lower || score >= upper);
}

export function toggleVisibleSelection(current: Set<string>, eligibleIds: string[]) {
  const ids = [...new Set(eligibleIds)], next = new Set(current);
  if (!ids.length) return next;
  const allSelected = ids.every(id => current.has(id));
  ids.forEach(id => { if (allSelected) next.delete(id); else next.add(id); });
  return next;
}
export function verifiedDisplayQuote(snapshot: unknown, market: 'india' | 'us', symbol: string, exchange: string): { price: number; asOf: string; source: string } | null {
  if (!snapshot || typeof snapshot !== 'object') return null;
  const data = snapshot as Record<string, unknown>;
  if (typeof data.captured_at !== 'string' || !Number.isFinite(Date.parse(data.captured_at)) || !Array.isArray(data.holdings)) return null;
  if (market === 'india' ? !('holdings_market_value' in data) : data.parse_status !== 'parsed') return null;
  const venue = exchange.trim().toUpperCase();
  const canonical = (value: unknown) => {
    if (typeof value !== 'string') return '';
    let text = value.trim().toUpperCase();
    const prefix = /^([A-Z]+):(.+)$/.exec(text);
    if (prefix) { if (prefix[1] !== venue) return ''; text = prefix[2]; }
    if (market === 'india') {
      if (text.endsWith('.NS') && venue !== 'NSE' || text.endsWith('.BO') && venue !== 'BSE') return '';
      text = text.replace(/\.(?:NS|BO)$/, '');
    }
    return text;
  };
  if (!venue || !canonical(symbol)) return null;
  const matches = data.holdings.filter(holding => holding && typeof holding === 'object' && canonical(market === 'india' ? holding.tradingsymbol : holding.symbol) === canonical(symbol) && typeof holding.exchange === 'string' && holding.exchange.trim().toUpperCase() === venue);
  // No symbol-only fallback, purchase average, previous close, or guessed venue.
  if (matches.length !== 1) return null;
  const price = market === 'india' ? matches[0].last_price : matches[0].market_price;
  return typeof price === 'number' && Number.isFinite(price) && price > 0 ? { price, asOf: data.captured_at, source: market === 'india' ? 'Zerodha holdings last_price · exact venue' : 'IndMoney holdings market_price · explicit exact venue' } : null;
}

export function formatBasketDisplayCurrency(value: number | null | undefined, currency: 'INR' | 'USD' = 'INR') {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return new Intl.NumberFormat(currency === 'USD' ? 'en-US' : 'en-IN', { style: 'currency', currency, maximumFractionDigits: 2 }).format(value);
}

export function verifiedFetchedDisplayQuote(quotes: { instrument: string; isin?: string; price: number; as_of: string; source: string }[], symbol: string, exchange: string) {
  const matches = quotes.filter(quote => quote.instrument === `${exchange.toUpperCase()}:${symbol.toUpperCase()}`);
  if (matches.length !== 1) return null;
  const quote = matches[0];
  return typeof quote.price === 'number' && Number.isFinite(quote.price) && quote.price > 0 && Number.isFinite(Date.parse(quote.as_of)) && typeof quote.source === 'string' && quote.source ? { price: quote.price, asOf: quote.as_of, source: quote.source, ...(quote.isin ? { isin: quote.isin } : {}) } : null;
}

export function validDisplayPrice(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : null;
}
export function displaySizingPrice(quoted: number | null | undefined, limit: number | null | undefined) {
  const quote = validDisplayPrice(quoted), estimate = validDisplayPrice(limit);
  return quote !== null ? { price: quote, basis: 'quoted_ltp', label: 'Quoted LTP shown in this row' } : estimate !== null ? { price: estimate, basis: 'limit_estimate', label: 'Estimate using Limit Price; not live LTP' } : { price: null, basis: 'unavailable', label: 'No valid Quoted LTP or Limit Price is available' };
}

export function kiteHoldingQuantity(snapshot: { holdings: { exchange: string; tradingsymbol: string; quantity: number | null; t1_quantity: number | null }[]; holdings_count: number; captured_at: string } | null, symbol: string, exchange: string) {
  if (!snapshot || !Array.isArray(snapshot.holdings) || snapshot.holdings_count !== snapshot.holdings.length || !Number.isFinite(Date.parse(snapshot.captured_at))) return null;
  if (typeof symbol !== "string" || typeof exchange !== "string" ||
      snapshot.holdings.some(row => typeof row?.tradingsymbol !== "string" || typeof row.exchange !== "string")) return null;
  const matches = snapshot.holdings.filter(row => stockIdentity(row.tradingsymbol.trim(), row.exchange.trim()) === stockIdentity(symbol.trim(), exchange.trim()));
  let quantity = 0;
  for (const row of matches) {
    if (row.quantity == null || row.t1_quantity == null) return null;
    if (![row.quantity, row.t1_quantity].every(value => typeof value === 'number' && Number.isFinite(value) && value >= 0)) return null;
    quantity += row.quantity + row.t1_quantity;
  }
  if (!Number.isFinite(quantity)) return null;
  return { quantity, asOf: snapshot.captured_at, source: 'Kite portfolio snapshot · exact venue · settled quantity + T1 quantity; display total, not a sellable-quantity assertion' };
}

export function sellHoldingDisplay(stock: { action?: string | null; holdingQuantity?: number | null; holdingAsOf?: string; holdingSource?: string; ltp: number | null; ltpAsOf?: string; ltpSource?: string; upstoxLtp?: number | null; upstoxAsOf?: string; upstoxSource?: string }) {
  if (stock.action !== 'Sell All' && stock.action !== 'Trim') return null;
  const stocks = typeof stock.holdingQuantity === 'number' && Number.isFinite(stock.holdingQuantity) && stock.holdingQuantity >= 0 ? stock.holdingQuantity : null;
  const quoted = validDisplayPrice(stock.ltp), price = quoted ?? validDisplayPrice(stock.upstoxLtp);
  const value = stocks !== null && price !== null ? stocks * price : null;
  return { stocks, amount: value !== null && Number.isFinite(value) ? value : null, price,
    source: quoted !== null ? stock.ltpSource ?? 'Quoted LTP shown in this exact row' : stock.upstoxSource ?? 'No genuine price available',
    asOf: quoted !== null ? stock.ltpAsOf : stock.upstoxAsOf,
    explanation: 'Current exact-venue Kite holding quantity × Quoted LTP, falling back to genuine Upstox LTP. No Limit Price estimate. Display only; executable Units and Amount unchanged.' };
}

/** Current Kite exposure includes unsettled T1 units, valued at the saved holding LTP. */
export function kiteWeightContext(snapshot: { holdings: { exchange: string; tradingsymbol: string; quantity: number | null; t1_quantity: number | null; last_price: number | null }[]; holdings_count: number; captured_at: string; available_margin: number | null } | null) {
  const values = new Map<string, number>();
  if (!snapshot || snapshot.holdings_count !== snapshot.holdings.length || !Number.isFinite(Date.parse(snapshot.captured_at)) || snapshot.available_margin === null || !Number.isFinite(snapshot.available_margin)) return { values, portfolioValue: null, totalAssets: null, valid: false };
  let portfolioCents = 0;
  for (const holding of snapshot.holdings) {
    if (holding.quantity == null || holding.t1_quantity == null || holding.last_price == null) return { values: new Map<string, number>(), portfolioValue: null, totalAssets: null, valid: false };
    const units = holding.quantity + holding.t1_quantity;
    if (![holding.quantity, holding.t1_quantity, holding.last_price].every(Number.isFinite) || holding.quantity < 0 || holding.t1_quantity < 0 || units < 0 || (units > 0 && holding.last_price <= 0) || !["NSE", "BSE"].includes(holding.exchange?.trim().toUpperCase()) || !holding.tradingsymbol?.trim()) return { values: new Map<string, number>(), portfolioValue: null, totalAssets: null, valid: false };
    const cents = Math.round(units * holding.last_price * 100);
    if (!Number.isSafeInteger(cents) || !Number.isSafeInteger(portfolioCents + cents)) return { values: new Map<string, number>(), portfolioValue: null, totalAssets: null, valid: false };
    const value = cents / 100;
    const key = stockIdentity(holding.tradingsymbol.trim(), holding.exchange.trim());
    values.set(key, (values.get(key) ?? 0) + value);
    portfolioCents += cents;
  }
  const portfolioValue = portfolioCents / 100;
  const totalAssets = portfolioValue + snapshot.available_margin;
  return { values, portfolioValue, totalAssets: Number.isFinite(totalAssets) && totalAssets > 0 ? totalAssets : null, valid: Number.isFinite(totalAssets) && totalAssets > 0 };
}

export function weightComparison(currentValue: number | null | undefined, totalAssets: number | null, target: number | null | undefined) {
  const current = typeof currentValue === 'number' && Number.isFinite(currentValue) && currentValue >= 0 && totalAssets !== null && Number.isFinite(totalAssets) && totalAssets > 0 ? currentValue / totalAssets : null;
  const difference = current !== null && typeof target === 'number' && Number.isFinite(target) && target >= 0 ? target - current : null;
  const delta = difference !== null && Math.abs(difference) < 1e-12 ? 0 : difference;
  const action = delta === null ? null : current! > 0 && target === 0 ? 'Sell All' : delta > 0 ? current === 0 ? 'Buy New' : 'Add More' : delta < 0 ? 'Trim' : 'Hold';
  return { current, difference: delta, action };
}

/** Integer presentation only; calculation values remain unchanged. Halves round away from zero. */
export function formatBasketIntegerCurrency(value: number | null | undefined, signed = false) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'Unavailable';
  const rounded = excelRound(value), normalized = Object.is(rounded, -0) ? 0 : rounded;
  return `${signed && normalized > 0 ? '+' : ''}${new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 0 }).format(normalized)}`;
}

export function basketActionGroup(action: string | null | undefined, current?: number | null, target?: number | null): string {
  if (current === 0 && target === 0) return 'No Action';
  return action === 'Add More' ? 'Add more' : ['Sell All', 'Trim', 'Buy New', 'Add more', 'Hold'].includes(action ?? '') ? action! : 'Unavailable';
}
export function actionQuantityMatchesDraft(quantity: number | null | undefined, side: string, units: number | null | undefined) {
  return typeof quantity === 'number' && Number.isFinite(quantity) && typeof units === 'number' && Number.isFinite(units) && units > 0
    && (side === 'BUY' && quantity > 0 && quantity === units || side === 'SELL' && quantity < 0 && -quantity === units);
}

/** Disclosure only: aggregate calculated targets; never redistribute or alter sizing. */
export function allocationDisclosure(weights: Map<string, number>, amounts: (number | null)[], assets: number | null, complete: boolean) {
  const sumWeight = complete && [...weights.values()].every(value => Number.isFinite(value) && value >= 0) ? [...weights.values()].reduce((sum, value) => sum + value, 0) : null;
  const weight = sumWeight !== null && Number.isFinite(sumWeight) ? sumWeight : null;
  const sumAmount = weight !== null && assets !== null && Number.isFinite(assets) && assets >= 0 && amounts.length === weights.size && amounts.every(value => value !== null && Number.isFinite(value)) ? amounts.reduce<number>((sum, value) => sum + value!, 0) : null;
  const roundedAmount = sumAmount !== null && Number.isFinite(sumAmount) ? sumAmount : null;
  return { weight, residualWeight: weight === null ? null : 1 - weight, roundedAmount, roundedResidual: roundedAmount === null || assets === null ? null : assets - roundedAmount };
}

/** Display-only reconciliation between the snapshot/cash accounting basis and marked model rows. */
export function allocationValuationBridge(snapshotBasis: number | null | undefined, markedTargets: number | null | undefined) {
  if (typeof snapshotBasis !== "number" || !Number.isFinite(snapshotBasis) || snapshotBasis < 0 ||
      typeof markedTargets !== "number" || !Number.isFinite(markedTargets) || markedTargets < 0) return null;
  return { snapshotBasis, markedTargets, difference: Math.round((snapshotBasis - markedTargets) * 100) / 100 };
}

/** USD calculations preserve fractional shares and full intermediate precision. */
export function indmoneyActionSizing(targetWeight: number | null, totalAssets: number | null, invested: number | null, vendorLtp: number | null) {
  const valid = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
  const targetAmount = valid(targetWeight) && targetWeight >= 0 && targetWeight <= 1 && valid(totalAssets) && totalAssets >= 0 && valid(targetWeight * totalAssets) ? targetWeight * totalAssets : null;
  const price = valid(vendorLtp) && vendorLtp > 0 ? vendorLtp : null;
  const amount = targetAmount !== null && valid(invested) && invested >= 0 && valid(targetAmount - invested) ? targetAmount - invested : null;
  const stocks = amount !== null && price !== null && valid(amount / price) ? amount / price : null;
  return { targetAmount, targetStocks: targetAmount !== null && price !== null && valid(targetAmount / price) ? targetAmount / price : null, amount, stocks, price };
}

/** Size the US workflow draft from actual held shares at the same quote as the target. */
export function indmoneyPositionSizing(targetWeight: number | null, totalAssets: number | null, held: number | null, vendorLtp: number | null, weightDifference: number | null, snapshotValue: number | null = null) {
  const { targetAmount, targetStocks: quotedTarget, price } = indmoneyActionSizing(targetWeight, totalAssets, null, vendorLtp);
  const targetStocks = targetAmount === 0 ? 0 : quotedTarget;
  const raw = targetStocks !== null && held !== null && Number.isFinite(held) && held >= 0 ? targetStocks - held : null;
  const stocks = raw !== null && Math.abs(raw) < 1e-10 ? 0 : raw;
  const difference = stocks !== null && weightDifference !== null && Math.sign(stocks) !== Math.sign(weightDifference);
  const directionConflict = Boolean(difference && stocks !== 0);
  const snapshotDelta = price === null && targetAmount !== null && snapshotValue !== null
    && Number.isFinite(snapshotValue) && snapshotValue >= 0 ? targetAmount - snapshotValue : null;
  const amount = stocks === 0 ? 0 : stocks !== null && price !== null ? stocks * price : snapshotDelta;
  return { targetAmount, targetStocks, stocks, amount, price, directionConflict };
}

/** A pasted holding has no venue. Attach it only to a unique explicit US listing in the basket. */
export function indmoneyHolding(snapshot: { parse_status: string; captured_at: string; holdings_count: number; reported_holdings_count: number | null; holdings: { symbol: string; current_value: number | null; invested_value: number | null; quantity: number | null }[] } | null, symbol: string, exchange: string, universe: { symbol: string; exchange: string }[]) {
  if (!snapshot || snapshot.parse_status !== 'parsed' || !Number.isFinite(Date.parse(snapshot.captured_at)) || snapshot.holdings_count !== snapshot.holdings.length || snapshot.reported_holdings_count !== null && snapshot.reported_holdings_count !== snapshot.holdings.length) return null;
  if (typeof symbol !== "string" || typeof exchange !== "string" ||
      universe.some(row => typeof row?.symbol !== "string" || typeof row.exchange !== "string") ||
      snapshot.holdings.some(row => typeof row?.symbol !== "string" || !row.symbol.trim())) return null;
  const key = symbol.trim().toUpperCase(), venue = exchange.trim().toUpperCase();
  const venues = new Set(universe.filter(row => row.symbol.trim().toUpperCase() === key).map(row => row.exchange.trim().toUpperCase()));
  if (!['NASDAQ', 'NYSE', 'NYSEARCA', 'NYSEAMERICAN'].includes(venue) || venues.size !== 1 || !venues.has(venue)) return null;
  const matches = snapshot.holdings.filter(row => row.symbol.trim().toUpperCase() === key);
  if (matches.length > 1) return null;
  const holding = matches[0];
  const value = (input: number | null | undefined) => typeof input === 'number' && Number.isFinite(input) && input >= 0 ? input : null;
  return holding ? { currentValue: value(holding.current_value), investedValue: value(holding.invested_value), quantity: value(holding.quantity) } : { currentValue: 0, investedValue: 0, quantity: 0 };
}

export function indmoneyBasketHolding(
  snapshot: Parameters<typeof indmoneyHolding>[0],
  row: {symbol: string; exchange: string; settled: number | null},
  universe: Parameters<typeof indmoneyHolding>[3],
  identitySafe: boolean,
) {
  if (!identitySafe || row.settled == null) return null;
  const holding = indmoneyHolding(snapshot, row.symbol, row.exchange, universe);
  return holding?.quantity === row.settled ? holding : null;
}

export type IndiaAllocationListing = {
  key: string; isin: string | null; score: number | null; price: number | null; holding: number | null; matches?: StrategyMatches;
};
type IndiaVenueTarget = {
  issuer: string; issuerScore: number | null; issuerWeight: number; weight: number;
  shares: number | null; price: number | null; reason: string; budgetPaise: number | null;
};

// Rank the equity once. Keep existing positions first and route new shares to one venue.
export function allocateIndiaEquities(listings: IndiaAllocationListing[], parameters: DisplayParameters, assets: number | null, availableMargin?: number | null, setupAllocation?: StrategyAllocation) {
  const groups = new Map<string, IndiaAllocationListing[]>();
  const venues = new Map<string, IndiaVenueTarget>();
  const setupSources = [];
  for (const row of listings) {
    const issuer = row.isin && /^[A-Z]{2}[A-Z0-9]{9}[0-9]$/.test(row.isin) ? row.isin : null;
    if (setupAllocation) setupSources.push({ key: row.key, issuer: issuer ?? row.key, matches: row.matches });
    if (!issuer) continue;
    // A flat, unusable venue has no exposure to reserve at another venue of this issuer.
    if (availableMargin !== undefined && row.holding === 0 && (row.score == null || !Number.isFinite(row.score)
        || row.price == null || !Number.isSafeInteger(Math.round(row.price * 100)) || Math.round(row.price * 100) <= 0)) continue;
    const members = groups.get(issuer) ?? [];
    members.push(row);
    groups.set(issuer, members);
  }
  const scores = Array.from(groups, ([key, rows]) => ({
    key, score: rows.every(row => row.score != null && Number.isFinite(row.score)
      && (availableMargin === undefined || row.holding != null && Number.isSafeInteger(row.holding) && row.holding >= 0
        && row.price != null && Number.isSafeInteger(Math.round(row.price * 100)) && Math.round(row.price * 100) > 0))
      ? rows.reduce((sum, row) => sum + row.score!, 0) / rows.length : null,
  }));
  const ranked = rankDisplayScores(scores, parameters);
  const maximumStocks = Number.isSafeInteger(parameters.maximumStocks) && parameters.maximumStocks > 0 ? parameters.maximumStocks : 0;
  const strategies = setupAllocation ? allocateStrategySlots(ranked, setupSources, setupAllocation, maximumStocks) : null;
  const selected = strategies ? ranked.filter(({ key }) => strategies.selected.has(key)) : ranked.slice(0, maximumStocks);
  const allocation = weighDisplayScores(selected, parameters);
  for (const {key: issuer, score} of scores) {
    const members = groups.get(issuer)!.slice().sort((left, right) =>
      (right.holding ?? 0) - (left.holding ?? 0) || left.key.localeCompare(right.key));
    const weight = allocation.weights.get(issuer) ?? 0;
    const eligible = score != null && parameters.valid && (!strategies || selected.length > 0);
    const pricesPaise = members.map(row => Math.round((row.price ?? 0) * 100));
    const priced = assets != null && Number.isFinite(assets) && assets > 0 && members.every((row, i) =>
      row.holding != null && Number.isSafeInteger(row.holding) && row.holding >= 0 &&
      (Number.isSafeInteger(pricesPaise[i]) && pricesPaise[i] > 0 || row.holding === 0 && weight === 0));
    const reason = !eligible ? (strategies && score != null && parameters.valid ? "No eligible setup allocation" : "Issuer score or parameters unavailable") : score <= 0 ? "Nonpositive issuer score" :
      !allocation.weights.has(issuer) ? (strategies ? "Outside reserved and redistributed strategy slots" : "Outside positive-score rank cutoff") :
      weight === parameters.normalised / 100 ? "Issuer weight cap applied" : "Proportional issuer allocation";
    // Work in paise. Floor the budget and whole-share targets so even one share cannot breach the cap.
    const budget = priced && eligible ? Math.floor(weight * assets! * 100 + 1e-7) : null;
    const amounts = members.map(() => 0);
    if (budget != null) {
      let remaining = budget;
      members.forEach((row, i) => {
        const held = row.holding! * pricesPaise[i];
        amounts[i] = Math.min(remaining, held);
        remaining -= amounts[i];
      });
      amounts[0] += remaining;
    }
    members.forEach((row, i) => {
      const candidateShares = eligible && weight === 0 ? 0 : budget == null || !row.price ? null :
        Math.floor(amounts[i] / pricesPaise[i]);
      const shares = candidateShares != null && Number.isSafeInteger(candidateShares) && candidateShares >= 0 ? candidateShares : null;
      const venueWeight = members.length === 1 ? weight : budget && assets ? amounts[i] / (assets * 100) : 0;
      venues.set(row.key, {issuer, issuerScore: score, issuerWeight: weight, weight: venueWeight, shares,
        price: row.price, budgetPaise: budget === null ? null : amounts[i], reason: weight > 0 && shares === null ? "Verified prices and quantities required at each venue" : reason});
    });
  }
  // Unversioned callers replay legacy floor-sized valuation captures. Live previews
  // pass the snapshot cash explicitly, including null when funding is unavailable.
  let cashPlan: CashPlan | null = null;
  if (availableMargin !== undefined) {
    const positions = listings.flatMap(row => {
      const venue = venues.get(row.key);
      if (!venue || venue.shares == null || venue.issuerScore == null || row.holding == null ||
          (venue.budgetPaise == null && (venue.weight > 0 || row.holding > 0))) return [];
      return [{key: row.key, issuer: venue.issuer, holding: row.holding, shares: venue.shares,
        price: Math.round((row.price ?? 0) * 100), budget: venue.budgetPaise ?? 0}];
    });
    if (assets != null && availableMargin != null && positions.length) {
      cashPlan = planZerodhaCash(positions, Math.round(assets * 100), Math.round(availableMargin * 100),
        parameters.cash, parameters.normalised);
    }
    for (const [key, venue] of venues) venue.shares = cashPlan?.quantities.get(key) ?? null;
  }
  return {
    venues, cashPlan, denominator: allocation.denominator,
    ranks: new Map(ranked.map((row, i) => [row.key, i + 1])),
    cutoff: selected.at(-1) ?? null,
    strategies,
  };
}
