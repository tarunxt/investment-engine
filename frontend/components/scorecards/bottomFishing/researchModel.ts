import type { BoardMarket } from "@/lib/scorecardBoard";

export type RunScope = "og" | "paper";
export type ReviewLink = { attempt?: string | string[]; paper?: string | string[]; scope?: string | string[] };

export const bottomMarketPath = (market: BoardMarket) =>
  "/console/" + (market === "india" ? "zerodha" : "indmoney-us") + "/bottom-fishing";

export function bottomResearchLink(market: BoardMarket, scope: RunScope = "og", receipt?: number) {
  const params = new URLSearchParams();
  if (scope === "paper") params.set("scope", scope);
  if (receipt != null) params.set(scope === "og" ? "attempt" : "paper", String(receipt));
  return bottomMarketPath(market) + "/validation" + (params.size ? "?" + params : "");
}

const receipt = (value: string | string[] | undefined) =>
  typeof value === "string" && /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value)) ? Number(value) : undefined;

export function bottomResearchRoute(search: ReviewLink) {
  const scope: RunScope = search.scope === "paper" ? "paper" : "og";
  return { scope, receiptId: receipt(scope === "paper" ? search.paper : search.attempt) };
}

export type ResearchQuery = { start: string; as_of: string; top: number; cost_bps: number };

export type ValidationReport = {
  version: number;
  portfolio: BoardMarket;
  status: string;
  benchmark: string;
  as_of: string;
  start: string;
  top_n: number;
  one_way_cost_bps: number;
  horizons: number[];
  evidence: {
    source: string;
    scope?: string;
    attempts: number;
    decision_sessions: number;
    shadow_rows: number;
    paired_scores: number;
    verified_identities: number;
    technical_packets: number;
    invalid_cutoffs: number;
    query_limited: boolean;
    label_coverage?: {horizon_sessions: number; paired_score_dates: number; maturity_unconfirmed_dates: number;
      labeled_dates: number; missing_labels_dates: number}[];
  };
  metrics: {
    window: string;
    horizon_sessions: number;
    variant: string;
    cohorts: number;
    mean_excess_pct: number | null;
    mean_net_pct: number | null;
    hit_rate_pct: number | null;
    worst_drawdown_pct: number | null;
    mean_adverse_excursion_pct: number | null;
    mean_turnover_pct: number | null;
    mean_selection_coverage_pct: number | null;
  }[];
  gate: {
    status: string;
    reason: string;
    eligible_for_review: boolean;
    promoted: boolean;
    holdout_start: string | null;
    holdout_end: string | null;
    primary_horizon: number;
    paired_cohorts: number;
    baseline_coverage_pct: number | null;
    candidate_coverage_pct: number | null;
    paired_excess_lift_pct: number | null;
    paired_lift_ci95: [number, number] | null;
  };
};

type Distribution = { n: number; p50: number | null; p95: number | null };
export type PerformanceCohort = {
  attempts: number;
  lifecycle_ms: Distribution;
  worker_ms: Distribution;
  queue_ms: Distribution;
  first_table_ready_ms: Distribution;
  provider_requests: {
    n: number;
    total: number | null;
    by_provider: Record<string, number>;
    per_input: number | null;
    rate_limited: number | null;
  };
  coverage: { inputs: number | null; returned: number | null; assessed: number | null; missing: number | null; row_parity_failures: number };
  model_requests: number | null;
  model_cost_usd: number | null;
  market_data_cost_usd: number | null;
};
export type PerformanceReport = {
  market: BoardMarket;
  scope: RunScope;
  window_days: number;
  sample_limit: number;
  truncated: boolean;
  cohorts: {
    original: PerformanceCohort;
    unmetered: PerformanceCohort;
    current: PerformanceCohort;
    warm: PerformanceCohort;
    cold: PerformanceCohort;
    mixed: PerformanceCohort;
    unknown_cache: PerformanceCohort;
  };
  comparison: {
    latency_p95_reduction_pct: number | null;
    provider_requests_per_input_reduction_pct: number | null;
    provider_baseline_status: string;
    matched_input_ranges: Record<string, PerformanceComparison & {original_n: number}>;
    warm_vs_measured_cold: Record<string, PerformanceComparison & {cold_n: number}>;
  };
  targets: {first_table_ready_p95_ms: number; warm_lifecycle_p95_ms: number; provider_requests_reduction_pct: number; maximum_inputs: number};
};

type PerformanceComparison = {warm_n: number; latency_p95_reduction_pct: number | null; provider_requests_per_input_reduction_pct: number | null};
