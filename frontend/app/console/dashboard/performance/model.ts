export type Market = "india" | "us";
export type Benchmark = "nifty" | "sensex" | "nasdaq";

export type Mover = {
  symbol: string;
  name: string;
  exchange: string;
  change_pct: number;
};

export type Session = {
  day: string;
  basis: "close" | "intraday";
  portfolio_pct: number | null;
  portfolio_captured_at: string | null;
  benchmarks: Partial<Record<Benchmark, number>>;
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

const dateFormat = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
});
export const formatSession = (day: string) => dateFormat.format(new Date(day + "T00:00:00Z"));

const stampFormat = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", year: "numeric",
  hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata",
});
export const formatCapture = (stamp: string) => stampFormat.format(new Date(stamp)) + " IST";

export function latestComparison(sessions: Session[], indices: readonly Benchmark[], visible: boolean) {
  const hasIndex = (session: Session) => indices.some(index => session.benchmarks[index] != null);
  if (visible) {
    const complete = sessions.find(session =>
      session.portfolio_pct != null && indices.every(index => session.benchmarks[index] != null),
    );
    if (complete) return complete;
    const comparable = sessions.find(session => session.portfolio_pct != null && hasIndex(session));
    if (comparable) return comparable;
  }
  return sessions.find(session => (visible && session.portfolio_pct != null) || hasIndex(session)) ?? sessions[0];
}
