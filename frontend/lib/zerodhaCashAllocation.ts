const STT_RATE = 0.001;
const SEBI_RATE = 0.000001;
const STAMP_RATE = 0.00015;
const GST_RATE = 0.18;
const DP_FEE_PAISE = 1534;
const exchangeRate = (listing: string) => listing.startsWith("BSE:") ? 0.0000375 : 0.0000307;

// Equity delivery estimate in paise. Standard resident tariff: https://zerodha.com/charges
export function deliveryCostPaise(listing: string, trade: number) {
  if (trade === 0) return 0;
  const turnover = Math.abs(trade);
  const stampRate = trade > 0 ? STAMP_RATE : 0;
  // Budget a DP debit per sale listing (conservative for a dual-listed ISIN).
  return Math.ceil(turnover * (STT_RATE + stampRate + (exchangeRate(listing) + SEBI_RATE) * (1 + GST_RATE)))
    + (trade < 0 ? DP_FEE_PAISE : 0);
}

export function zerodhaMinimumCashPaise(assets: number, cashPct: number) {
  return Math.ceil(assets * cashPct / 100 - 1e-7);
}

function cashCoversPurchases(cash: number, buys: number, minimum: number) {
  return cash >= minimum && (buys === 0 || cash >= Math.max(5000, Math.ceil(buys * 0.01)));
}

type SelectableOrder = { id: string; side: string; exchange: string; amount: number | null };

/** Use only eligible sales to fund full draft buys, in the caller's priority order. */
export function fundedZerodhaSelection(orders: SelectableOrder[], margin: number | null, assets: number | null, cashPct: number) {
  const sells = orders.filter(order => order.side === "SELL");
  const selected = sells.map(order => order.id);
  if (margin == null || assets == null || !Number.isFinite(margin) || !Number.isFinite(assets) || assets <= 0 ||
      !Number.isFinite(cashPct) || cashPct < 0 || cashPct > 100) return selected;

  const minimum = zerodhaMinimumCashPaise(Math.round(assets * 100), cashPct);
  let cash = Math.round(margin * 100);
  for (const order of sells) {
    const sale = Math.round((order.amount ?? NaN) * 100);
    if (!Number.isSafeInteger(sale) || sale <= 0) return selected;
    cash += sale - deliveryCostPaise(order.exchange + ":", -sale);
  }
  let buys = 0;
  for (const order of orders) {
    if (order.side !== "BUY") continue;
    const cost = Math.round((order.amount ?? NaN) * 100);
    if (!Number.isSafeInteger(cost) || cost <= 0) continue;
    const after = cash - cost - deliveryCostPaise(order.exchange + ":", cost);
    if (cashCoversPurchases(after, buys + cost, minimum)) {
      selected.push(order.id);
      cash = after;
      buys += cost;
    }
  }
  return selected;
}

type Position = {
  key: string; issuer: string; holding: number; price: number; budget: number; shares: number;
};
type Totals = { cash: number; fees: number; buys: number };
export type CashPlan = {
  cash: number; fees: number; reason: string; quantities: Map<string, number>;
  feeBreakdown: ReturnType<typeof deliveryFeeBreakdown>;
};

function deliveryFeeBreakdown(rows: Position[], quantities: Map<string, number>, feesPaise: number) {
  let buyTurnover = 0, sellTurnover = 0, exchangeCharges = 0, saleListings = 0;
  for (const row of rows) {
    const trade = (quantities.get(row.key)! - row.holding) * row.price;
    buyTurnover += Math.max(0, trade);
    sellTurnover += Math.max(0, -trade);
    exchangeCharges += Math.abs(trade) * exchangeRate(row.key);
    if (trade < 0) saleListings++;
  }
  const turnover = buyTurnover + sellTurnover;
  const sebiCharges = turnover * SEBI_RATE;
  const components = {
    stt: Math.round(turnover * STT_RATE),
    exchange: Math.round(exchangeCharges),
    sebi: Math.round(sebiCharges),
    gst: Math.round((exchangeCharges + sebiCharges) * GST_RATE),
    stamp: Math.round(buyTurnover * STAMP_RATE),
    dp: saleListings * DP_FEE_PAISE,
  };
  // Reconcile rounded component totals to the cash planner's per-listing estimate.
  const rounding = feesPaise - Object.values(components).reduce((sum, value) => sum + value, 0);
  return { buyTurnover, sellTurnover, saleListings, components, rounding };
}

// Inputs and cash constraints are integer paise. Tracking error is the sum of
// squared rupee deviations, equivalent to squared weight errors at fixed NAV.
export function planZerodhaCash(rows: Position[], assets: number, margin: number, cashPct: number, capPct: number): CashPlan | null {
  if (![assets, margin].every(Number.isSafeInteger) || assets <= 0 || ![cashPct, capPct].every(p => Number.isFinite(p) && p >= 0 && p <= 100)) return null;
  const minimum = zerodhaMinimumCashPaise(assets, cashPct);
  const upper = Math.min(assets, minimum + Math.floor(assets * 0.0025));
  const cap = Math.floor(assets * capPct / 100 + 1e-7);
  const totals: Totals = { cash: margin, fees: 0, buys: 0 };
  const quantities = new Map<string, number>();
  const exposures = new Map<string, number>();
  function trade(row: Position, q: number) {
    const gross = (q - row.holding) * row.price;
    const fees = deliveryCostPaise(row.key, gross);
    return { cash: -gross - fees, fees, buys: Math.max(0, gross) };
  }
  const feasible = (cash: number, buys: number) => cashCoversPurchases(cash, buys, minimum);
  for (const r of rows) {
    if (![r.price,r.budget,r.shares,r.holding].every(n => Number.isSafeInteger(n) && n >= 0) ||
        (r.price === 0 && (r.budget || r.shares || r.holding)) || quantities.has(r.key)) return null;
    const t = trade(r, r.shares);
    totals.cash += t.cash; totals.fees += t.fees; totals.buys += t.buys;
    quantities.set(r.key, r.shares);
    exposures.set(r.issuer, (exposures.get(r.issuer) ?? 0) + r.price * r.shares);
  }
  if (![totals.cash,totals.fees,totals.buys].every(Number.isSafeInteger)) return null;
  // When even all floors exceed funding, scale only proposed purchases down.
  // Preserve sale quantities and then reconsider one marginal share per buy.
  if (!feasible(totals.cash, totals.buys)) {
    const buys = rows.filter(r => r.shares > r.holding);
    const scaled = (factor: number, apply: boolean) => {
      const trial = {...totals};
      for (const r of buys) {
        const q = r.holding + Math.floor((r.shares - r.holding) * factor);
        const before = trade(r, r.shares), after = trade(r, q);
        trial.cash += after.cash - before.cash;
        trial.buys += after.buys - before.buys;
        trial.fees += after.fees - before.fees;
        if (apply) {
          quantities.set(r.key, q);
          exposures.set(r.issuer, exposures.get(r.issuer)! - (r.shares - q) * r.price);
        }
      }
      return trial;
    };
    const zero = scaled(0, false);
    if (!feasible(zero.cash, zero.buys)) return null;
    let lo = 0, hi = 1;
    for (let i = 0; i < 52; i++) {
      const mid = (lo + hi) / 2, trial = scaled(mid, false);
      if (feasible(trial.cash, trial.buys)) lo = mid; else hi = mid;
    }
    Object.assign(totals, scaled(lo, true));
  }
  const candidates = rows.flatMap(r => {
    const q = quantities.get(r.key)!;
    if (q * r.price >= r.budget || r.price <= 0 || exposures.get(r.issuer)! + r.price > cap) return [];
    const before = trade(r, q), after = trade(r, q + 1);
    const gap = r.budget - q * r.price;
    return [{r, cash: before.cash - after.cash, fees: after.fees - before.fees,
      buys: after.buys - before.buys, error: r.price * (r.price - 2 * gap)}];
  }).sort((a,b) => a.error - b.error || a.r.key.localeCompare(b.r.key));
  // Search nearest-tracking combinations first. Bound work for unusually large user-defined baskets.
  const savings = Array(candidates.length + 1).fill(0) as number[];
  const improvement = [...savings];
  for (let i = candidates.length - 1; i >= 0; i--) {
    savings[i] = savings[i+1] + Math.max(0, candidates[i].cash);
    improvement[i] = improvement[i+1] + Math.min(0, candidates[i].error);
  }
  let best = {...totals, error: 0}, picked: number[] = [], visits = 0;
  const path: number[] = [];
  const excess = (cash: number) => Math.max(0, cash - upper);
  const search = (i: number, cash: number, buys: number, fees: number, error: number) => {
    if (++visits > 250000 || !feasible(cash, buys)) return;
    const gap = excess(cash), bestGap = excess(best.cash);
    if (gap < bestGap || gap === bestGap && (error < best.error || error === best.error && fees < best.fees)) {
      best = {cash, buys, fees, error}; picked = [...path];
    }
    if (i === candidates.length || excess(cash - savings[i]) > excess(best.cash) ||
        (excess(cash - savings[i]) === excess(best.cash) && error + improvement[i] >= best.error)) return;
    const c = candidates[i], used = exposures.get(c.r.issuer)!;
    if (used + c.r.price <= cap) {
      path.push(i); exposures.set(c.r.issuer, used + c.r.price);
      search(i+1, cash-c.cash, buys+c.buys, fees+c.fees, error+c.error);
      path.pop(); exposures.set(c.r.issuer, used);
    }
    search(i+1, cash, buys, fees, error);
  };
  search(0, totals.cash, totals.buys, totals.fees, 0);
  for (const i of picked) {
    const {key} = candidates[i].r;
    quantities.set(key, quantities.get(key)! + 1);
  }
  const reason = best.cash <= upper ? "Within the preferred cash range." : visits > 250000
    ? "The bounded whole-share search retained the best feasible basket it found."
    : "Additional eligible whole shares within the target allocations, issuer caps and buying power could not reach the preferred range.";
  return {quantities, cash: best.cash / 100, fees: best.fees / 100, reason,
    feeBreakdown: deliveryFeeBreakdown(rows, quantities, best.fees)};
}
