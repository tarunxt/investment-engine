import { URLs } from "@/lib/urls";

export const names = ["Momentum", "Base Breakout", "Reversal"] as const;
export type Playbook = (typeof names)[number];
export const scorecardName = "Swing Rank Scorecard";
export const horizon = "1 week–3 months";
export const weights: Record<Playbook, readonly [number, number, number]> = {
  Momentum: [45, 30, 15],
  "Base Breakout": [45, 35, 10],
  Reversal: [40, 30, 20],
};
export const capFields = [
  ["cashFloor", "Cash reserve"],
  ["maxIssuerValue", "Max issuer exposure"],
  ["maxSectorValue", "Max sector exposure"],
  ["maxTradeRisk", "Max risk per trade"],
  ["maxTotalRisk", "Max total risk"],
] as const;
export type RiskBudget = Record<(typeof capFields)[number][0], number> & { shares: Record<Playbook, number> };
export type Settings = { revision: number; horizon: string; riskBudget: RiskBudget | null; holdingStops?: Record<string, number>; evidenceReview?: boolean };

export const screens = ["Trend & Pullback Scan", "Tight Base Scan", "Base & Reclaim Scan"] as const;
export type Screen = (typeof screens)[number];
export type Stage = "Portfolio & Risk" | Screen | typeof scorecardName | "AI Evidence Review" | "Final Actionables";
export const scanRules: Record<Screen, string> = {
  "Trend & Pullback Scan": "Established advance, rising 50-session average, positive 20- and 60-session benchmark-relative returns, and a higher low, bull flag or pause near highs.",
  "Tight Base Scan": "A 15–60 session base, two or more ceiling touches, a defined trigger and recent range compression. Confirmation also requires volume.",
  "Base & Reclaim Scan": "Prior decline, support holding and a failed breakdown or higher low. Relative strength is improving or downside pressure is easing.",
};
export const isScreen = (stage: Stage): stage is Screen => (screens as readonly string[]).includes(stage);
export type Source = {
  source: string | null; asOf: string | null; verified: boolean;
  uploadId?: string | number; line?: number; contentSha256?: string; publishedAt?: string;
  historyHash?: string; instrumentIsin?: string; missingSessions?: string[];
  lastTradeAt?: string; marketClosesAt?: string; availableQuantity?: number;
};

export type Holding = {
  market: string;
  instrument: string;
  name?: string;
  symbol?: string;
  quantity: number;
  marketValue: number | null;
  issuer?: string | null;
  sector?: string | null;
  openRisk?: number | null;
};
export type Evidence = {
  status: string;
  rankWeight?: number;
  document?: string | null;
  publishedAt?: string | null;
  excerpt?: string | null;
  reviewedBy?: string | null;
  reason?: string | null;
};
export type Decision = {
  listing: string;
  market: string;
  instrument: string;
  symbol: string;
  name: string;
  strategy: string;
  sourceTags: string[];
  held: boolean;
  score: number | null;
  setup: number | null;
  entry: number | null;
  quality: number | null;
  trigger: number | null;
  entryCeiling: number | null;
  stop: number | null;
  setupStatus: string;
  evidenceOutcome: string;
  action: string;
  quantity: number;
  reason: string;
  nextPrice: number | null;
  observedPrice?: number | null;
  risk: number | null;
  cost: number | null;
  quoteSource?: Source | null;
  lotSize?: number | null;
  tickSize?: number | null;
  sizingLimits?: Record<string, number>;
};
type Candidate = {
  listing: string;
  name: string;
  status: string;
  held: boolean;
  sourceTags: string[];
};
export type Ranked = Candidate & {
  strategy: string | null;
  issuer?: string | null;
  sector?: string | null;
  rawScore: number | null;
  setup: number | null;
  entry: number | null;
  quality: number | null;
  setupStatus?: string;
  plan?: { trigger: number | null; entryCeiling: number | null; plannedPrice: number | null; stop: number | null };
  provenance?: Record<string, Source | null>;
  setupDetails?: Record<string, string | number | boolean | null>;
  issues?: string[];
  importChecks?: {
    completedBars?: number;
    discardedBars?: number;
    benchmarkBars?: number;
    csvFields?: number;
    rawCsvFields?: number;
    expectedRawCsvFields?: number;
    rankFields?: number;
    missingDiagnostics?: string[];
    verified?: boolean;
  };
};
export type RunSummary = {
  holdings: number;
  cashReady: boolean;
  uniqueListings: number;
  candidates: number;
  ready: number;
  scored: number;
  needsData: number;
  shortlist: number;
  reviewed: number;
  materialRisks: number;
  buyNew: number;
  wait: number;
  review: number;
  allocatedCash: number;
  totalRisk: number;
};
export type RunResult = {
  runId: string;
  cutoff: string;
  portfolio: {
    status: string;
    issues: string[];
    holdings: Holding[];
    availableCash: number | null;
    asOf: string | null;
    source: string | null;
    riskBudget: RiskBudget | null;
  };
  universe: Candidate[];
  screeners: Record<string, { candidates: string[]; dataReady: number; needsData: number }>;
  ranked: Ranked[];
  evidence: Record<string, Evidence>;
  actionables: Decision[];
  basket: {
    status: string;
    lastUpdated: string | null;
    reason?: string;
    orders: { listing: string; quantity: number; price: number; transactionType: "BUY" | "SELL" }[];
  };
  audit: { stage: string; listing: string | null; status: string; detail: string }[];
  summary: RunSummary;
  sourceIssues?: string[];
  sourceLineage?: Record<string, unknown>;
  inputHash?: string;
  evidenceReview?: {
    status: string; assigned: number; reviewed: number; provider?: string; model?: string;
    listingsWithDocuments?: number; attempts?: number; tokensIn?: number; tokensOut?: number;
    costUsd?: number; latencySeconds?: number; requestId?: string; notices?: string[];
  };
};

export type Run = {
  id: string;
  status: "queued" | "running" | "completed" | "failed";
  stage: string;
  createdAt: string;
  updatedAt: string;
  cutoff: string | null;
  settings: Settings;
  result: RunResult | null;
  summary?: RunSummary | null;
  error: string | null;
};
export type Board = {
  settings: Settings;
  latestRun: Run | null;
  capabilities: Record<string, string | boolean>;
};

export const endpoint = () => URLs.runs.list().replace(/\/runs\/?$/, "/swing-playbooks");
export const pending = (run: Run | null) => run?.status === "queued" || run?.status === "running";
export const value = (input: string | number | null | undefined) => input ?? "—";
