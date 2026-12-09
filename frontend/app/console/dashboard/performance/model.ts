export type Market = "india" | "us";
export type Benchmark = "nifty" | "sensex" | "nasdaq";

export type Mover = {
  symbol: string;
  name: string;
  exchange: string;
  change_pct: number;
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
};

export type Performance = {
  market: Market;
  movers: {
    captured_at: string;
    gainers: Mover[];
    losers: Mover[];
    missing_changes: number;
    partial_holdings: boolean;
  } | null;
  sessions: Session[];
  benchmark_status: "pending" | "ready" | "unavailable";
};

export type MarketState = {
  data?: Performance;
  failed?: boolean;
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
  backfilled_sessions?: number;
  backfill_status?: "queued" | "running" | "complete" | "partial" | "failed" | null;
  backfill_message?: string | null;
  days: {
    day: string; pnl: number | null; cumulative: number | null; return_pct?: number | null; cumulative_pct?: number | null;
    source: "broker" | "estimate" | "reconstructed" | null;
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
  const pnl = close ? close.pnl : session.portfolio_day_pnl ?? null;
  const dailyReturn = close ? close.return_pct ?? null : session.portfolio_pct;
  const source = pnl == null ? null : close?.source ?? (session.us_estimate ? "estimate" : "broker");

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
    days: [{ day, pnl, cumulative: pnl, source, return_pct: dailyReturn, cumulative_pct: dailyReturn }],
    benchmarks: history.benchmarks.map(benchmark => {
      const end = benchmark.points[day];
      const start = previous ? benchmark.points[previous.day] : 0;
      // The stored index points share a baseline. Divide their growth factors to get this day's return.
      const daily = end != null && start != null && start > -100
        ? (end - start) / (1 + start / 100)
        : undefined;
      const value = close ? daily : session.benchmarks[benchmark.key as Benchmark];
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
    benchmarks: ["nasdaq"],
  },
} as const;

export const benchmarks = {
  nifty: { label: "Nifty 50", color: "#0f8a72" },
  sensex: { label: "Sensex", color: "#c7780a" },
  nasdaq: { label: "Nasdaq Composite", color: "#0284b9" },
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
