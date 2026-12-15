import type {
  IndMoneyUsPortfolioSnapshotDetail as US,
  IndMoneyUsPortfolioSnapshotSummary as USSummary,
  ZerodhaPortfolioSnapshotDetail as India,
  ZerodhaPortfolioSnapshotSummary as IndiaSummary,
  IndMoneyUsReconciliationItem,
} from "@/types/api";
import {
  indiaBalance,
  usBalance,
  type Balance,
} from "../../dashboard/_components/dashboardBalances";
import type { Market } from "../../dashboard/distributions/model";
import type { LivePerformance, LiveSource } from "../../dashboard/performance/model";
import { usCompanyNameForDisplay } from "@/lib/usSecurityIdentity";

export type Row = {
  symbol: string;
  exchange?: string;
  name: string;
  quantity: number | null;
  pendingQuantity?: number | null;
  average: number | null;
  price: number | null;
  cost: number | null;
  value: number | null;
  pnl: number | null;
  day: number | null;
  pct: number | null;
  weight: number | null;
  dayPct: number | null;
  quoteAt?: string | null;
  quoteSource?: LiveSource | null;
};
export type Capture = { key: string; at: string; value: number | null };
export type Metric = {
  label: string;
  value: number | string | null;
  hint?: string;
};
export type Portfolio = {
  market: Market;
  key: string;
  at: string;
  marketSessionDate?: string | null;
  source: string;
  balance: Balance;
  rows: Row[];
  metrics: Metric[];
  warnings: string[];
  reconciliation?: IndMoneyUsReconciliationItem[];
  history: Capture[];
  latest: boolean;
  complete: boolean;
};
export function money(market: Market, value: number | null | undefined) {
  if (value == null || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat(market === "india" ? "en-IN" : "en-US", {
    style: "currency",
    currency: market === "india" ? "INR" : "USD",
  }).format(value);
}
export const percentage = (n: number | null) =>
  n == null || !Number.isFinite(n) ? "—" : n.toFixed(2) + "%";
function before<T extends { captured_at: string }>(items: T[], at: string) {
  return items.filter((r) => Date.parse(r.captured_at) <= Date.parse(at));
}
export function indiaPortfolio(
  s: India,
  history: IndiaSummary[],
  latest: boolean,
): Portfolio {
  const balance = indiaBalance({
    latest: s,
    history: [],
  });
  const currentValue = s.kite_holdings?.market_value ?? null;
  return {
    market: "india",
    key: s.snapshot_date,
    at: s.captured_at,
    marketSessionDate: s.market_session_date,
    source: s.source,
    balance,
    latest,
    complete: s.holdings.length === s.holdings_count,
    history: history.map((h) => ({
      key: h.snapshot_date,
      at: h.captured_at,
      value: h.kite_holdings?.market_value ?? null,
    })),
    rows: s.holdings.map((h) => ({
      symbol: h.tradingsymbol,
      exchange: h.exchange,
      name: h.exchange,
      quantity: h.kite?.quantity ?? null,
      pendingQuantity: h.t1_quantity,
      average: h.average_price,
      price: h.last_price,
      cost: h.kite?.invested_value ?? null,
      value: h.kite?.market_value ?? null,
      pnl: h.pnl,
      day: h.kite?.day_change_value ?? null,
      pct: null,
      weight:
        h.kite?.market_value != null && currentValue != null && currentValue > 0
          ? (100 * h.kite.market_value) / currentValue
          : null,
      dayPct: h.day_change_percentage,
    })),
    metrics: [
      { label: "Invested value", value: s.kite_holdings?.invested_value ?? null },
      { label: "Holdings P&L", value: s.holdings_pnl },
      { label: "Day change", value: s.kite_holdings?.day_change_value ?? null },
      {
        label: "Holdings",
        value: String(s.holdings_count),
      },
      { label: "Net position M2M", value: s.positions_m2m },
    ],
    warnings: [],
  };
}
export function usPortfolio(
  s: US,
  history: USSummary[],
  latest: boolean,
): Portfolio {
  const conflict =
    s.total_return_percent != null &&
    s.total_return_value != null &&
    s.total_return_percent * s.total_return_value < 0;
  const balance = usBalance({
    latest: s,
    history: before(history, s.captured_at),
  });
  const warnings = [...s.parse_warnings];
  if (conflict)
    warnings.push(
      "Reported return amount and percentage have opposite signs. Review the saved source.",
    );
  return {
    market: "us",
    key: String(s.id),
    at: s.captured_at,
    marketSessionDate: s.market_session_date,
    source: s.source,
    balance,
    latest,
    complete:
      s.parse_status === "parsed" &&
      s.holdings.length === (s.reported_holdings_count ?? s.holdings_count),
    history: history.map((h) => ({
      key: String(h.id),
      at: h.captured_at,
      value: h.current_value,
    })),
    rows: s.holdings.map((h) => ({
      symbol: h.symbol,
      name: usCompanyNameForDisplay(h.company_name),
      quantity: h.quantity,
      average: h.average_price,
      price: h.market_price,
      cost: h.invested_value,
      value: h.current_value,
      pnl: h.total_pnl,
      day: null,
      pct: h.total_pnl_percent,
      dayPct: h.market_change_percent,
      weight: h.portfolio_weight_percent,
    })),
    metrics: [
      { label: "Invested value", value: s.invested_value },
      {
        label: "Total returns",
        value: s.total_return_value,
        hint: conflict
          ? "Return % needs review"
          : percentage(s.total_return_percent),
      },
      {
        label: "1D returns",
        value: s.day_return_value,
        hint: percentage(s.day_return_percent),
      },
      {
        label: "Holdings parsed",
        value: s.holdings_count + " / " + (s.reported_holdings_count ?? "—"),
        hint:
          s.derived.profitable_holdings_count +
          " profitable · " +
          s.derived.loss_making_holdings_count +
          " losing",
      },
    ],
    warnings,
    reconciliation: s.derived.reconciliation,
  };
}

// Keep historical broker captures immutable. Live quantities are authoritative only
// for Kite; US quantity/cost must come from the matching saved INDmoney capture.
export function liveHoldingRows(p: Portfolio, live?: LivePerformance): Row[] | null {
  const quote = live?.portfolio;
  if (!p.latest || !quote?.holdings || !live?.day) return null;
  if (p.market === "india" && !quote.holdings_as_of && Date.parse(quote.as_of) < Date.parse(p.at)) return null;
  if ((p.market === "us" || quote.holdings_as_of) && (Date.parse(quote.holdings_as_of ?? "") !== Date.parse(p.at) ||
    (!live.market_open && Date.parse(quote.as_of) < Date.parse(p.at)))) return null;
  const existing = new Map(p.rows.map(row => [row.symbol.toUpperCase(), row]));
  const marks = quote.holdings.map(mark => {
    const saved = existing.get(mark.symbol.toUpperCase());
    const noQuote = mark.price == null && (mark.quantity ?? 0) > 0;
    return {
      symbol: mark.symbol,
      exchange: mark.exchange,
      name: saved?.name ?? mark.exchange,
      quantity: mark.quantity,
      pendingQuantity: mark.pending_quantity ?? undefined,
      average: p.market === "us" ? saved?.average ?? mark.average : mark.average,
      price: mark.price,
      cost: mark.cost,
      value: noQuote ? null : mark.value,
      pnl: mark.pnl,
      day: mark.day_pnl,
      dayPct: mark.day_pct,
      pct: mark.pnl != null && mark.cost != null && mark.cost > 0 ? mark.pnl / mark.cost * 100 : null,
      weight: null,
      quoteAt: mark.as_of,
      quoteSource: mark.source,
    };
  });
  const complete = marks.every(row => row.value != null);
  const total = complete ? marks.reduce((sum, row) => sum + (row.value ?? 0), 0) : 0;
  return marks.map(row => ({ ...row, weight: total > 0 && row.value != null ? row.value / total * 100 : null }));
}
