import type { StandardActionCategory } from "@/lib/actionColorScheme";

export type Market = "india" | "us";
export type Scope = Market | "combined";
export type Basis = "cost" | "value";
export type Style = "Doughnuts" | "100% bars" | "Tables";
export const evidencePollInterval = 12_000;
export const evidenceRefreshInterval = 10 * 60_000;
export type Family = "cap" | "industry" | "valuation" | "technical" | "action";
export type Facts = Partial<
  Record<
    | "cap"
    | "industry"
    | "valuation"
    | "technical"
    | "source_industry"
    | "metric"
    | "cap_asof"
    | "cap_source"
    | "industry_asof"
    | "industry_source"
    | "valuation_asof"
    | "valuation_period"
    | "valuation_reason"
    | "valuation_source"
    | "technical_asof"
    | "technical_reason"
    | "technical_source",
    string
  >
> &
  Partial<
    Record<
      "peers" | "median" | "multiple" | "close" | "sma50" | "sma200",
      number
    >
  >;
export type Holding = {
  listing: string;
  symbol: string;
  name: string;
  cost: number | null;
  value: number | null;
  facts: Facts;
  bfs_signal?: Holding["signal"];
  signal: {
    action: string | null;
    score: number | null;
    status: string;
    as_of: string;
    revision: number;
    source?: string;
    previous_tag?: { action: string; as_of: string; revision: number };
  } | null;
};
type History = {
  day: string;
  at: string;
  cost: number | null;
  value: number | null;
  cash: number | null;
};
export type Snapshot = {
  market: Market;
  snapshot: number | null;
  at?: string;
  rows?: Holding[];
  cash?: number | null;
  cash_at?: string | null;
  complete?: boolean;
  reported_cost?: number | null;
  reported_value?: number | null;
  enriched_at?: string | null;
  bfs_state?: "ready" | "unavailable" | "pending";
  action_state?: "ready" | "unavailable" | "pending";
  details_state?: "ready" | "unavailable" | "pending";
  details_updated_at?: string | null;
  history_state?: "ready" | "unavailable" | "pending";
  evidence_state?: "pending" | "ready" | "unavailable";
  history?: History[];
  fx_history?: Record<string, number>;
};
export type Piece = {
  market: Market;
  value: number;
  holding?: Holding;
  cash: boolean;
  at: string;
  basket?: { units: number | null; amountUnavailable: boolean };
};
export type Slice = {
  label: string;
  color: string;
  amount: number;
  items: Piece[];
  amountUnavailable?: boolean;
};
export type OrderBasketRow = {
  listing: string;
  orderListing: string;
  symbol: string;
  action: StandardActionCategory;
  units: number | null;
  amount: number | null;
  score: number | null;
  revision: number;
};
export const marketNames = { india: "India", us: "US", combined: "Combined" };
export const families: Family[] = [
  "cap",
  "industry",
  "valuation",
  "technical",
  "action",
];
export const titles: Record<Family, string> = {
  cap: "Market capitalisation",
  industry: "Industry exposure",
  valuation: "Valuation vs industry peers",
  technical: "Technical setup",
  action: "Latest action tags",
};
const categories: Record<Family, string[]> = {
  cap: ["Large cap", "Mid cap", "Small cap"],
  industry: [],
  valuation: ["Discount", "In line", "Premium"],
  technical: ["Above both", "Pullback", "Recovery", "Below both"],
  action: [
    "Sell All",
    "Trim",
    "Buy New",
    "Add more",
    "Hold",
    "Scored · tag pending",
  ],
};
const palette: Record<Family, string[]> = {
  cap: ["#93cddc", "#ac9ee0", "#edb383"],
  industry: ["#5886b0", "#8d7bb7", "#50a799", "#e4a66c", "#96af96"],
  valuation: ["#53ac96", "#91b2d1", "#edae83"],
  technical: ["#54a58d", "#e3a35b", "#6f9fc6", "#cc7b79"],
  action: ["#c97478", "#eca35b", "#648ebb", "#53ab90", "#a99dd6", "#ae9472"],
};
export const unknown: Record<Family, string> = {
  cap: "Funds / unmapped",
  industry: "Funds / unmapped",
  valuation: "Unrated",
  technical: "Price history unavailable",
  action: "No saved score or tag",
};
export const sum = (rows: Piece[]) => rows.reduce((n, r) => n + r.value, 0);
export const money = (n: number, visible: boolean) =>
  visible
    ? "₹" +
      (n / 100000).toLocaleString("en-IN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }) +
      "L"
    : "••••";
export const percent = (v: number, t: number) =>
  t > 0 ? ((100 * v) / t).toFixed(2) + "%" : "—";
export const known = (n: number | null | undefined): n is number =>
  typeof n === "number" && Number.isFinite(n);
export function pieces(
  snap: Snapshot | undefined,
  basis: Basis,
  cash: boolean,
  fx: number | null,
  nativeCurrency = false,
): { items: Piece[]; error: string | null } {
  if (!snap?.snapshot || !snap.complete || !snap.rows)
    return { items: [], error: "Complete broker snapshot unavailable" };
  const rate = nativeCurrency || snap.market === "india" ? 1 : fx;
  if (!known(rate) || rate <= 0)
    return { items: [], error: "USD/INR unavailable" };
  const items: Piece[] = [];
  for (const holding of snap.rows) {
    const v = holding[basis];
    if (!known(v) || v < 0)
      return { items: [], error: "Holding amount missing or invalid" };
    items.push({
      market: snap.market,
      value: v * rate,
      holding,
      cash: false,
      at: snap.at ?? "",
    });
  }
  if (cash) {
    if (!known(snap.cash))
      return { items: [], error: "Cash balance unavailable" };
    items.push({
      market: snap.market,
      value: snap.cash * rate,
      cash: true,
      at: snap.cash_at ?? "",
    });
  }
  return { items, error: null };
}
export function industries(items: Piece[]) {
  const totals = new Map<string, number>();
  for (const row of items) {
    const k = row.holding?.facts.industry;
    if (k) totals.set(k, (totals.get(k) ?? 0) + row.value);
  }
  return [...totals]
    .sort(([a, x], [b, y]) => y - x || a.localeCompare(b))
    .map(([n]) => n);
}
export const industryColor = (i: number) =>
  i < 5 ? palette.industry[i] : `hsl(${(i * 137.5) % 360} 38% 52%)`;
export function breakdown(
  family: Family,
  items: Piece[],
  top: string[],
  cash: boolean,
): Slice[] {
  const names =
    family === "industry"
      ? top.filter((name) =>
          items.some((p) => p.holding?.facts.industry === name),
        )
      : family === "action" && items.some(p => p.holding?.signal?.source === "BFS Final Basket")
        ? [...new Set(items.filter(p => !p.cash).map(p => p.holding?.signal?.action ??
            p.holding?.signal?.previous_tag?.action ?? (p.holding?.signal?.score != null ? "Scored · tag pending" : null))
            .filter((label): label is string => !!label))]
        : categories[family];
  const rows: Slice[] = [
    ...names,
    unknown[family],
    ...(cash ? ["Cash"] : []),
  ].map((label, i) => ({
    label,
    amount: 0,
    items: [],
    color:
      label === "Cash"
        ? "#d0ae5b"
        : label === unknown[family]
          ? "#b7c4cb"
          : family === "industry"
            ? industryColor(top.indexOf(label))
            : palette[family][i % palette[family].length],
  }));
  for (const p of items) {
    const group = p.cash
      ? "Cash"
      : family === "action"
        ? (p.holding?.signal?.action ??
          p.holding?.signal?.previous_tag?.action ??
          (p.holding?.signal?.score != null
            ? "Scored · tag pending"
            : undefined))
        : p.holding?.facts[family];

    const target =
      rows.find((r) => r.label === group) ??
      rows.find((r) => r.label === unknown[family])!;
    target.items.push(p);
    target.amount += p.value;
  }
  return rows;
}
export function orderBasketSlices(
  baskets: { market: Market; at: string; asOf?: string; rows: OrderBasketRow[] }[],
  scope: Scope,
  fx: number | null,
): Slice[] {
  const items = baskets.flatMap(({market, at, asOf, rows}) => rows.map((row): Piece => {
    const rate = scope === "combined" && market === "us" ? fx : 1;
    const amount = row.amount === 0 ? 0 : row.amount != null && rate != null && rate > 0 ? row.amount * rate : null;
    const status = [
      ...(row.listing !== row.orderListing ? ["Order via " + row.orderListing.split(":")[0]] : []),
      row.units === 0 ? "No trade" : amount === null ? "Estimate unavailable" : "Suggested trade",
    ].join(" · ");
    return {
      market, at, cash: false, value: amount ?? 0,
      basket: { units: row.units, amountUnavailable: amount === null },
      holding: {
        listing: row.listing, symbol: row.symbol, name: row.symbol, cost: null, value: null, facts: {},
        signal: { action: row.action, score: row.score, status, as_of: asOf ?? at,
          revision: row.revision, source: "OG Strategy order basket" },
      },
    };
  }));
  return breakdown("action", items, [], false)
    .filter(slice => slice.label !== "Scored · tag pending" && slice.label !== unknown.action)
    .map(slice => ({ ...slice, amountUnavailable: slice.items.some(item => item.basket?.amountUnavailable) }));
}
export function sourceDetail(
  p: Piece,
  family: Family | "region" | "positions",
  visible: boolean,
) {
  if (p.cash)
    return p.market === "india"
      ? "Zerodha available margin"
      : "INDmoney wallet balance";
  const h = p.holding!;
  const f = h.facts;
  if (family === "action")
    return h.signal
      ? `${h.signal.source ?? "OGS Final"} #${h.signal.revision} · ${h.signal.status} · score ${h.signal.score ?? "—"} · ${ist(h.signal.as_of)}${h.signal.previous_tag ? " · Last published tag " + h.signal.previous_tag.action + " (" + ist(h.signal.previous_tag.as_of) + ")" : ""}`
      : "No published tag for this listing";
  if (family === "technical" && f.technical && !visible)
    return `${f.technical_source} · ${f.technical_asof}`;
  if (family === "technical" && f.technical)
    return `${f.technical_source} · ${f.technical_asof} · close ${f.close?.toFixed(2)} · DMA 50 / 200 ${f.sma50?.toFixed(2)} / ${f.sma200?.toFixed(2)}`;
  if (family === "technical")
    return f.technical_reason ?? "Verified 200-session daily price history unavailable";
  if (family === "valuation" && f.valuation)
    return `${f.metric} ${f.multiple?.toFixed(2)}× · peer median ${f.median?.toFixed(2)}× · ${f.peers} peers · ${f.valuation_asof} · ${f.valuation_source}${f.valuation_period ? ` · Filing period ended ${f.valuation_period}` : ""}`;
  if (family === "valuation" && f.valuation_reason) return f.valuation_reason;
  if (family === "cap" && f.cap) return `${f.cap_source} · ${f.cap_asof}`;
  if (family === "industry" && f.industry)
    return `${f.source_industry} · ${f.industry_source} · ${f.industry_asof}`;
  if (family === "region" || family === "positions")
    return `Broker snapshot · ${ist(p.at)}`;
  return "Eligible, verified classification unavailable";
}

const dateTime = new Intl.DateTimeFormat("en-IN", {
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: true,
  timeZone: "Asia/Kolkata",
});
export function ist(input?: string | null, showZone = true) {
  if (!input) return "Unavailable";
  if (/^\d{4}-\d{2}-\d{2}$/.test(input)) return input + " (source date)";
  const value = new Date(
    /(Z|[+-]\d\d:\d\d)$/i.test(input) ? input : input + "Z",
  );
  return Number.isFinite(value.getTime())
    ? dateTime.format(value) + (showZone ? " IST" : "")
    : "Unavailable";
}
