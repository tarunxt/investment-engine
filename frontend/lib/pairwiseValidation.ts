import type { AutoRebalancePortfolioKey } from "@/types/api";

export type PairwiseRollout = {
  portfolio: AutoRebalancePortfolioKey;
  policy_version: string;
  active_method: string;
  candidate: { method: string; status: string };
  status: "insufficient_evidence" | "review_required" | "qualification_passed";
  gates: { id: string; label: string; status: "pass" | "pending" | "fail"; detail: string }[];
};

export type PairwiseMethod = "bradley_terry" | "deterministic" | "selective" | "without_pairwise";

export type PairwiseCandidatePreview = {
  portfolio: AutoRebalancePortfolioKey;
  method: PairwiseMethod;
  mode: "shadow";
  final: number;
  pairwise_output: number;
  as_of: string | null;
  methodology: string;
  rows: {
    listing: string;
    saved_score: number | null;
    candidate_score: number | null;
    saved_action: string | null;
    candidate_action: string | null;
    saved_quantity: number | null;
    candidate_quantity: number | null;
  }[];
};

type RankingResult = {
  method: PairwiseMethod;
  scored: number;
  top5_agreement_pct: number | null;
  simulated_paid_pairs: number | null;
};

export type PairwiseRankingValidation = {
  portfolio: AutoRebalancePortfolioKey;
  reviewed_workflows: number;
  earliest_as_of: string | null;
  latest_as_of: string | null;
  methods: (RankingResult & {
    sample_workflows: number;
    session_count: number;
    listing_count: number;
    action_changes: number;
    quantity_changes: number;
    forward: {
      weeks: number;
      matured_sessions: number;
      paired_workflows: number;
      mean_net_difference_pct: number | null;
      net_difference_ci95_pct: [number, number] | null;
      worst_drawdown_difference_pct: number | null;
      mean_changed_names_pct: number | null;
    }[];
    forward_quality: { status: string; detail: string };
    quality_gate: { status: "insufficient_evidence" | "review_required"; reasons: string[] };
  })[];
  evidence: {
    minimum_sessions: number;
    minimum_top5_agreement_pct: number;
    qualified_for_live: boolean;
    methodology: string;
    one_way_cost_bps: number;
    primary_weeks: number;
    benchmark: string;
  };
  trials: {
    final: number;
    pairwise_output: number;
    as_of: string | null;
    plan_mode: string;
    judged_pairs: number;
    expected_pairs: number;
    components: number;
    unranked: number;
    variants: (RankingResult & { action_changes: string[]; quantity_changes: string[] })[];
  }[];
};

type PairwiseGraph = {
  expected_pairs: number;
  eligible_pairs: number;
  judged_pairs: number;
  components: number;
  isolated_listings: number;
  minimum_judged_degree: number | null;
  listings_below_target_degree: number;
};

type PairwiseBatching = {
  status: string;
  schedule?: string;
  eligible_pairs?: number;
  horizon?: string | [number, number];
  benchmark?: string;
  variants?: { max_pairs: number; grouping: string; batches: number; pairs: number; listing_packet_instances: number; total_prompt_bytes: number; max_prompt_bytes: number }[];
  planned_orientation?: { listings_in_only_one_position: number; max_position_count_gap: number };
};

export type PairwiseDesign = {
  portfolio: AutoRebalancePortfolioKey;
  sample_size: number;
  paid_jobs: number;
  exclusions: Record<string, number>;
  samples: {
    attempt_id: number;
    revision_id: number;
    schedule: string;
    policy_status: string;
    policy: { horizon: string | [number, number]; horizon_basis: string; benchmark: string; protocol: string } | null;
    packet_status: string;
    ready_listings: number | null;
    compact_ready_listings: number | null;
    graph: {
      status: string;
      saved_schedule?: PairwiseGraph;
      balanced_replay?: PairwiseGraph;
      bridge_replay?: { status: string; added_pairs: [string, string][]; after: PairwiseGraph };
    };
    batching: PairwiseBatching & { balanced_candidate?: PairwiseBatching };
    order_checks: { status: string; pairs: number; comparable: number; agreed: number; changed: number; ambiguous: number; agreement_pct: number | null };
  }[];
};

export type PairwiseMetrics = {
  portfolio: AutoRebalancePortfolioKey;
  limit: number;
  history_limited: boolean;
  observation_truncated: boolean;
  attempts: {
    attempt_id: number;
    sequence: number;
    revision_id: number;
    started_at: string | null;
    market_date: string | null;
    protocol: string;
    schedule: string | null;
    provider: string | null;
    model: string | null;
    status: string;
    listings: number | null;
    planned: number | null;
    eligible: number | null;
    judged: number | null;
    abstained: number | null;
    retry_rescued: number | null;
    linked_jobs: number | null;
    provider_calls: number | null;
    cache_observed_calls: number | null;
    cache_read_share: number | null;
    provider_billed_usd: number | null;
    provider_estimated_usd: number | null;
    job_estimated_usd: number | null;
    job_estimated_inr: number | null;
    first_preview_seconds: number | null;
    first_scored_seconds: number | null;
    terminal_seconds: number | null;
    estimated_usd_per_judgment: number | null;
  }[];
  cohorts: {
    protocol: string;
    schedule: string | null;
    provider: string | null;
    model: string | null;
    attempts: number;
    workflow_days: number;
    sampled: number;
    median_job_estimated_usd: number | null;
    p95_terminal_seconds: number | null;
    median_first_preview_seconds: number | null;
    billing_complete_attempts: number;
  }[];
  matched: {
    baseline_attempt_id: number;
    current_attempt_id: number;
    evidence_session: string | null;
    actual_model_match: boolean | null;
    schedule: string;
    provider: string | null;
    model: string | null;
    judged_baseline: number | null;
    judged_current: number | null;
    baseline_provider_billed_usd: number | null;
    current_provider_billed_usd: number | null;
    baseline_job_estimated_usd: number | null;
    current_job_estimated_usd: number | null;
    baseline_terminal_seconds: number | null;
    current_terminal_seconds: number | null;
    baseline_first_scored_seconds: number | null;
    current_first_scored_seconds: number | null;
  }[];
  source_notes: string[];
};
