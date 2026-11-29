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

export type Row = {
  symbol: string;
  exchange?: string;
  name: string;
  quantity: number | null;
  average: number | null;
  price: number | null;
  cost: number | null;
  value: number | null;
  pnl: number | null;
  day: number | null;
  pct: number | null;
  weight: number | null;
  dayPct: number | null;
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
    history: before(history, s.captured_at),
  });
  return {
    market: "india",
    key: s.snapshot_date,
    at: s.captured_at,
    source: s.source,
    balance,
    latest,
    complete: s.holdings.length === s.holdings_count,
    history: history.map((h) => ({
      key: h.snapshot_date,
      at: h.captured_at,
      value: h.holdings_market_value,
    })),
    rows: s.holdings.map((h) => ({
      symbol: h.tradingsymbol,
      exchange: h.exchange,
      name: h.exchange,
      quantity: h.quantity,
      average: h.average_price,
      price: h.last_price,
      cost: h.invested_value,
      value: h.market_value,
      pnl: h.pnl,
      day: h.day_change_value,
      pct: null,
      weight:
        h.market_value != null && s.holdings_market_value > 0
          ? (100 * h.market_value) / s.holdings_market_value
          : null,
      dayPct: h.day_change_percentage,
    })),
    metrics: [
      { label: "Holdings P&L", value: s.holdings_pnl },
      { label: "Day change", value: s.holdings_day_change_value },
      { label: "Net position M2M", value: s.positions_m2m },
      {
        label: "Settled holdings",
        value: String(s.holdings_count),
        hint: "Excludes T1 quantity",
      },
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
      name:
        !h.company_name?.trim() ||
        /^(reports?|dashboard|portfolio|holdings|home|watchlist)$/i.test(
          h.company_name.trim(),
        )
          ? "Display name needs review"
          : h.company_name,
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
