export type Market = "india" | "us";
export type Benchmark = string;
export type LiveSource = "kite" | "upstox" | "alpaca_iex" | "yahoo_finance";

export type Mover = {
  symbol: string;
  name: string;
  exchange: string;
  change_pct: number;
};

export type MoversData = {
  captured_at: string;
  gainers: Mover[];
  losers: Mover[];
  missing_changes: number;
  partial_holdings: boolean;
};

type LiveIndex = { level: number; change_pct: number | null; as_of: string; source: LiveSource };
export type LiveHolding = {
  symbol: string;
  exchange: string;
  quantity: number | null;
  pending_quantity: number | null;
  average: number | null;
  price: number | null;
  cost: number | null;
  value: number | null;
  pnl: number | null;
  day_pnl: number | null;
  day_pct: number | null;
  as_of: string | null;
  source: LiveSource | null;
};
export type LivePortfolio = {
  as_of: string;
  sources: LiveSource[];
  day_pnl: number | null;
  day_pct: number | null;
  total_pnl: number | null;
  total_pct: number | null;
  holdings_as_of: string | null;
  movers: MoversData | null;
  holdings?: LiveHolding[] | null;
};
export type LivePerformance = {
  day: string | null;
  market_open: boolean;
  regular_close?: boolean;
  checked_at: string;
  refreshed_at?: string | null;
  refresh_lane?: "dedicated" | "fallback" | null;
  indices: Partial<Record<Benchmark, LiveIndex>>;
  portfolio: LivePortfolio | null;
  portfolio_status: "waiting" | "ready" | "reconnect_kite" | "import_holdings";
};

export type UsPortfolioEstimate = {
  snapshot_id: number;
  quantities_captured_at: string;
  holdings_count: number;
  priced_count: number;
  market_value: number | null;
  first_price_at: string | null;
  last_price_at: string | null;
  price_sources?: ("yahoo_finance" | "imported")[];
};

export type Session = {
  day: string;
  basis: "close" | "intraday";
  portfolio_pct: number | null;
  portfolio_day_pnl?: number | null;
  portfolio_captured_at: string | null;
  benchmarks: Partial<Record<Benchmark, number>>;
  us_estimate?: UsPortfolioEstimate | null;
  live_indices?: LivePerformance["indices"];
  live_portfolio?: LivePortfolio;
};

export type Performance = {
  market: Market;
  movers: MoversData | null;
  sessions: Session[];
  benchmark_status: "pending" | "ready" | "unavailable";
};

export type MarketState = {
  data?: Performance;
  failed?: boolean;
};

export function mergeLivePerformance(market: Market, state: MarketState, live?: LivePerformance): MarketState {
  if (!live?.day || (!state.data && !live.market_open && !live.portfolio && !Object.keys(live.indices).length)) return state;
  // Older responses can contain an intraday cache even after the exchange closes.
  if (!live.market_open && !live.regular_close) return state;
  const data: Performance = state.data ?? { market, movers: null, sessions: [], benchmark_status: "pending" };
  const day = live.day;
  const saved = data.sessions.find(item => item.day === day);
  if (data.sessions.some(item => item.day > day)) return state;
  const session: Session = saved ?? {
    day, basis: "intraday", portfolio_pct: null, portfolio_captured_at: null, benchmarks: {},
  };
  const liveIndices: LivePerformance["indices"] = {};
  const values = { ...session.benchmarks };
  for (const key of Object.keys(live.indices)) {
    const mark = live.indices[key];
    if (mark) {
      liveIndices[key] = mark;
      // Show the verified level even when the previous close is not yet known.
      values[key] = mark.change_pct ?? undefined;
    }
  }
  const savedAt = session.portfolio_captured_at ?? session.us_estimate?.first_price_at;
  const portfolio = live.portfolio ?? undefined;
  const currentHoldings = !portfolio?.holdings_as_of || !data.movers || Date.parse(portfolio.holdings_as_of) >= Date.parse(data.movers.captured_at);
  const useLiveDay = portfolio?.day_pct != null && currentHoldings && (!live.market_open || !savedAt || Date.parse(portfolio.as_of) >= Date.parse(savedAt));
  const next: Session = {
    ...session, benchmarks: values, live_indices: liveIndices, live_portfolio: currentHoldings ? portfolio : undefined,
    ...(useLiveDay ? {
      basis: live.market_open ? "intraday" : "close", portfolio_pct: portfolio.day_pct, portfolio_day_pnl: portfolio.day_pnl,
      portfolio_captured_at: portfolio.as_of, us_estimate: null,
    } : {}),
  };
  const useLiveMovers = portfolio?.movers && (!data.movers
    || (!!portfolio.holdings_as_of && Date.parse(portfolio.holdings_as_of) >= Date.parse(data.movers.captured_at))
    || Date.parse(portfolio.movers.captured_at) >= Date.parse(data.movers.captured_at));
  return {
    ...state,
    data: {
      ...data, movers: useLiveMovers ? portfolio.movers : data.movers,
      sessions: [next, ...data.sessions.filter(item => item.day !== day)].slice(0, 30),
    },
  };
}

export const liveSourceLabels: Record<LiveSource, string> = {
  kite: "Kite",
  upstox: "Upstox",
  alpaca_iex: "Alpaca IEX",
  yahoo_finance: "Yahoo Finance",
};

export const pnlPeriods = {
  "7d": "Last 7 days",
  "30d": "Last 30 days",
  "3mo": "Last 3 months",
  "6mo": "Last 6 months",
  "1y": "Last year",
} as const;

export type PnlPeriod = keyof typeof pnlPeriods;
export const isPnlPeriod = (value: string): value is PnlPeriod => Object.hasOwn(pnlPeriods, value);

export type PnlHistory = {
  start: string;
  end: string;
  total: number | null;
  broker_sessions: number;
  estimated_sessions: number;
  total_return_pct?: number | null;
  return_sessions?: number;
  value_sessions?: number;
  backfilled_sessions?: number;
  backfill_status?: "queued" | "running" | "complete" | "partial" | "failed" | null;
  backfill_message?: string | null;
  backfill_start?: string | null;
  backfill_end?: string | null;
  days: {
    day: string; pnl: number | null; cumulative: number | null; return_pct?: number | null; cumulative_pct?: number | null;
    source: "broker" | "estimate" | "reconstructed" | null;
    market_value?: number | null; value_source?: "broker" | "estimate" | "reconstructed" | null;
  }[];
  options: { key: string; name: string; symbol: string }[];
  benchmarks: {
    key: string;
    status: "ready" | "pending" | "unavailable";
    points: Partial<Record<string, number>>;
  }[];
};

export type PnlState = { data?: PnlHistory; failed?: boolean };

export function pnlForTradingDay(history: PnlHistory, session: Session): PnlHistory {
  const { day } = session;
  const index = history.days.findIndex(row => row.day === day);
  const close = history.days[index];
  const previous = history.days[index - 1];
  const pnl = close?.pnl ?? session.portfolio_day_pnl ?? null;
  const dailyReturn = close?.return_pct ?? session.portfolio_pct;
  const source = pnl == null ? null : close?.source ?? (session.us_estimate || session.live_portfolio?.holdings_as_of ? "estimate" : "broker");

  return {
    ...history,
    start: day,
    end: day,
    total: pnl,
    total_return_pct: dailyReturn,
    return_sessions: dailyReturn == null ? 0 : 1,
    backfilled_sessions: source === "reconstructed" ? 1 : 0,
    broker_sessions: source === "broker" ? 1 : 0,
    estimated_sessions: source === "estimate" ? 1 : 0,
    days: [{ day, pnl, cumulative: pnl, source, return_pct: dailyReturn, cumulative_pct: dailyReturn,
      market_value: close?.market_value ?? null, value_source: close?.value_source ?? null }],
    benchmarks: history.benchmarks.map(benchmark => {
      const end = benchmark.points[day];
      const start = previous ? benchmark.points[previous.day] : 0;
      // The stored index points share a baseline. Divide their growth factors to get this day's return.
      const daily = end != null && start != null && start > -100
        ? (end - start) / (1 + start / 100)
        : undefined;
      const value = session.benchmarks[benchmark.key as Benchmark] ?? daily;
      return {
        key: benchmark.key,
        points: value == null ? {} : { [day]: value },
        status: value != null ? "ready" : benchmark.status === "pending" ? "pending" : "unavailable",
      };
    }),
  };
}

export const markets = {
  india: {
    name: "India",
    broker: "Zerodha",
    currency: "INR",
    color: "#2563eb",
    benchmarks: ["nifty", "sensex"],
  },
  us: {
    name: "US",
    broker: "INDmoney",
    currency: "USD",
    color: "#7c3aed",
    benchmarks: ["nasdaq", "sp500", "dow"],
  },
} as const;

export const benchmarks: Record<string, { label: string; color: string }> = {
  nifty: { label: "Nifty 50", color: "#0f8a72" },
  sensex: { label: "Sensex", color: "#c7780a" },
  nasdaq: { label: "Nasdaq Composite", color: "#0284b9" },
  sp500: { label: "S&P 500", color: "#b45309" },
  dow: { label: "Dow Jones Industrial Average", color: "#be185d" },
};

const signed = new Intl.NumberFormat("en-IN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
  signDisplay: "exceptZero",
});
export const percentChange = (value: number) => signed.format(value) + "%";

export const formatDayPnl = (market: Market, value: number) => new Intl.NumberFormat(
  market === "india" ? "en-IN" : "en-US", { style: "currency", currency: markets[market].currency },
).format(value);

const dateFormat = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
});
export const formatSession = (day: string) => dateFormat.format(new Date(day + "T00:00:00Z"));

const stampFormat = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", year: "numeric",
  hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata",
});
export const formatCapture = (stamp: string) => stampFormat.format(new Date(stamp)) + " IST";

const quoteTime = new Intl.DateTimeFormat("en-IN", {
  hour: "numeric", minute: "2-digit", second: "2-digit", timeZone: "Asia/Kolkata",
});
export const formatQuoteTime = (stamp: string) => quoteTime.format(new Date(stamp)) + " IST";

/** Rebase an index's cumulative percentage series to the actual first-session
 * equity value. Both index and portfolio use the same currency and start date. */
export function rebasedIndexValue(baseValue: number | null | undefined, basePct: number | null | undefined, pct: number | null | undefined) {
  if (baseValue == null || basePct == null || pct == null || basePct <= -100 || pct < -100) return null;
  const value = baseValue * (1 + pct / 100) / (1 + basePct / 100);
  return Number.isFinite(value) ? value : null;
}
