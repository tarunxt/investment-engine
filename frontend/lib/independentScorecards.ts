import type { CsvCalculation } from "./csvScorecardCalculation";
import type { WorkflowScreens } from "./screenerLibrary";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import type { AutoRebalancePortfolioKey, ProviderModelTarget } from "@/types/api";
import type { ScoreMatrixFormulaConfig } from "@/app/console/_components/FinalActionablesConsole";
import type { PairwiseCandidatePreview, PairwiseDesign, PairwiseMethod, PairwiseMetrics, PairwiseRankingValidation, PairwiseRollout } from "@/lib/pairwiseValidation";

export const cards = ["rebalance", "technical", "threats", "pairwise"] as const;
export type CardKey = typeof cards[number];
export type CardWeights = Record<CardKey, number> & Record<string, number>;
export const scorecardMean = "scorecard-mean-v1";
export type CardPolicy = { investor_profile?: string|null; formula_version?:string; aggregation?:typeof scorecardMean; redistribute_unavailable?:boolean; rebalance_sizing_version?: 1; weights: CardWeights; factors: Partial<Record<CardKey, Record<string, number>>>; actions?: Record<string, number> };
export const defaultWeights: CardWeights = {rebalance:98*17/22, technical:98*5/22, threats:1, pairwise:1};
export function migratedPolicy(config: ScoreMatrixFormulaConfig): CardPolicy {
  const fields = config.detailedRationaleMultipliers;
  const rebalance = Object.fromEntries(["cruxx","technical-short","technical-medium","technical-long","fundamentals-short","fundamentals-medium-long","action"].map(k => [k, Math.max(0,fields[k==="action"?"mean-mode-action":k] ?? 0)]));
  const technical = {candles: Math.max(0,fields["last-5-candles-trend"]??0), premarket: Math.max(0,fields["premarket-trend"]??0)};
  const rw=Object.values(rebalance).reduce((a,b)=>a+b,0), tw=technical.candles+technical.premarket;
  return {weights:rw+tw ? {rebalance:98*rw/(rw+tw),technical:98*tw/(rw+tw),threats:1,pairwise:1} : {...defaultWeights},
    factors:{...(rw && Object.values(rebalance).some((w,i)=>w!==[3,3,2,1,3,1,4][i])?{rebalance}:{}),...(tw && (technical.candles!==5||technical.premarket!==0)?{technical}:{})},actions:config.actionScores};
}
export type VerifiedListing = {symbol:string;venue:string;security_id:string;share_class:string;source_url:string};
type ImportedCsvRow = {line:number;as_of:string|null;reported_listing:string|null;values:(number|string|null)[];units:(string|null)[]};
type ImportedCsvRun = {filename:string;source:string;uploaded_at:string;records:number;portfolio_upload_id?:number;columns:{name:string;field:string}[]};
export type StockInput = {listing:string;identity?:string;name:string;origin:string;units:number|null;isin?:string;csv_inputs?:Record<string,ImportedCsvRow>};
export type SourceRevision = {id:number;sequence:number;created_at:string};
export type RebalanceReadiness = {leading_factor?:string;affected?:number;ready:number;provisional:number;awaiting:number;repairable?:number;rows:{
  listing:string;verified_listing:string;state:"ready"|"provisional"|"awaiting";sessions:Record<string,number>;missing:Record<string,string>}[]};
export type RebalanceCounts = {assessed:number; complete:number; provisional:number; unassessed:number};
export type RebalanceAudit = {weights:Record<string,number>; coverage:RebalanceCounts; actions:Record<string,number>;
  jobs:{job_id:number;slot:number;model:string;listings:number;counts:Record<string,number>;fields:[string,string,string][]}[]};
export type RebalancePolicy = {
  version:string; mode:"shadow"|"candidate"; market:"india"|"us"; strategy?:"og"|"bfs"; profile?:string|null; route?:string;
};
export type RebalanceFactorSource = {
  method?:string; score?:number|null; why?:string; ref?:string; url?:string; as_of?:string;
};
export type RebalanceRuleProjection = {
  rubric_version?:string; rule_display?:Record<string,unknown>; factor_sources?:Record<string,RebalanceFactorSource>;
  rubric_gaps?:Record<string,string>; rubric_weights?:Record<string,number>; expected_weight?:number;
  signed_terms?:Record<string,number|null>; available_weight?:number;
};
export type RebalanceShadowRow = RebalanceRuleProjection & {
  score:number|null; coverage:string; action?:string|null;
};
export type RebalanceModelRouting = {
  mode:string; request_limit:number; paid_requests:number; cache_hits:number; repair_rows:number; unattempted:number;
  stopped_reason?:string|null;
};
export type RebalanceSizingPlan = {
  version:1; currency:"INR"|"USD"; price:number|null; price_listing?:string|null; price_session?:string|null;
  price_as_of?:string|null; price_source?:string|null; cash_as_of?:string|null; cash_source?:string|null;
  gross_amount:number|null; reserve:number|null; available_cash:number|null; budget_remaining:number|null;
  issuer_cap:number|null; fee_buffer?:number|null; share_increment?:number|null; reason?:string|null;
};
export type PairRecovery = {root:number;output:number;status?:string;phase:string;next_at:number;error?:string|null;listings:Record<string,{needs:string[];reason:string;attempts:number;next_retry:number|null;last_attempt:number|null;last_success:number|null}>};
export const tightBaseScorecard = "tight-base-scorecard";
export type TightBaseChartCounts = { verified: number; csv_only: number; unknown: number };
export type FinalTightBaseChart = { output_id: number; counts: TightBaseChartCounts };

export type FinalCounts = {published_at?:string;analysis_only?:boolean;contributors?:Record<string,{output_id:number;listings:number}>;pending_cards?:string[];scored?:number;pairwise?:{used:number;judged:number;expected:number;completed_output?:number};threats?:FinalThreats;id:number;rebalance_output:number|null;rebalance_inputs:number|null;assessed:number;complete:number;holds:number;eligible:number;blocked:number;action_signals?:number;
  tight_base_chart?: TightBaseChartCounts;
};
export type PairCounts = {scored_stocks?:number;mode:"full"|"balanced";listings:number;ready:number;expected:number;eligible:number;judged:number;returned:number;one_missing:number;both_missing:number;complete_stocks:number;jobs:number;errors:number;benchmark_ready:number;carried?:number};
export type ThreatDiagnostics = {usable?:number; assessed?:number; scoreable:number; without_sources:number; confidence_rejected:number; confidence_recovered:number};
export type ThreatCounts = {expected:number; rendered?:number; assigned?:number; returned:number; assigned_cells?:number; returned_cells?:number; scored:number; complete:number; verified_cells:number; measured_fact_cells?:number; jobs_passed:number};
export type ThreatMeasuredFact = {
  code:string; label:string; value:number|string|boolean; unit:string; method:"filed_fact"|"venue_window"|"reported_event";
  source_id:string; source_url:string; source_as_of:string; period_start?:string; period_end?:string; quote?:string;
};
export type ThreatCatalyst = { event_date:string; trigger:string; category:string; source_id:string; days_until:number };
export type ThreatCategoryAssessment = { status:string; reason?:string };
export type ThreatUnresolvedInput = {exchange?:string;symbol?:string;origin?:string;reason?:string};
export type ThreatReplay = {
  version:number; source_attempt_id:number; archived_jobs:number; provider_calls:0; model_cost_usd:0; reprojected:boolean;
};
export type ThreatMetrics = {
  jobs_planned:number; jobs_terminal:number; input_tokens:number; output_tokens:number; estimated_usd:number|null;
  cost_receipts:number; collection_started_at?:number|null; dispatch_prepared_at?:number|null;
  requests_reserved?:number; requests_observed?:number; requests_finished?:number; requests_reused?:number;
  reserved_paise?:number|null; budget_paise?:number|null; request_limit?:number;
  cache_hit_input_tokens?:number; cache_miss_input_tokens?:number; reasoning_tokens?:number; provider_latency_ms?:number; unknown_cost_requests?:number;
};
type TechnicalMarketArchive = {bars_requested:number;bar_hits:number;bars_available:number;bars_written?:number;public_archive_http_requests:number;public_action_http_requests?:number;supplemental_history_requests?:number};
export type TechnicalCounts = {jobs_dispatched?:number;evidence_gaps?:Record<string,string[]>;timing?:{retrieval_started?:string;first_score?:string|null;last_score?:string|null;commentary_observed_complete?:string;evidence_seconds?:number;score_seconds?:number};expected:number;source_rows?:number;complete:number;provisional:number;insufficient:number;commentary:number;current_commentary?:number;commentary_eligible?:number;commentary_missing?:number;stage4_scored?:number;stage4_method?:string;legacy_scored?:number;legacy_reused?:number;bullish?:number|null;market_archive?:TechnicalMarketArchive};
export type TechnicalRecovery = {state:string;next_retry?:string|null;pending?:Record<string,{attempts:number;reason:string;due:string}>;output_id?:number};
type OutcomeStrategy = {cohorts:number;selected:number;observed:number;mean_net_return:number|null};
export type TechnicalIndependentOutcomes = {
  expected:number;verified:number;pending:number;not_mature:number;unverified:number;rejected:number;
  after_cost:{k:number;cost_bps_per_side:number;candidate:OutcomeStrategy;legacy:OutcomeStrategy;momentum:OutcomeStrategy};
};
export type AvailableOutput = {used_listings?:number;preview?:boolean;leading_factor?:string;affected?:number;phase_seconds?:Partial<Record<'sources'|'model'|'retry',number>>;readiness?:Pick<RebalanceReadiness,"ready"|"provisional"|"awaiting">;recovery?:PairRecovery;threat_counts?:ThreatCounts;threat_diagnostics?:ThreatDiagnostics;technical_counts?:TechnicalCounts;technical_recovery?:TechnicalRecovery;counts?:RebalanceCounts;actions?:Record<string,number>;threat_returned?:number;threat_complete?:number;threat_status?:string;output_id:number;run_id:number|null;pair_counts?:PairCounts;covered:number;expected:number;used_output_id:number|null;final_id:number|null};
export type Stage2PartialCoverage = {status:"partial";analysis_only:true;reason:string;selected:number;successful:number;failed:number;missing?:number;cancelled?:number;holdings:number|null;holdings_available?:boolean;contenders:number;admitted:number;exclusions:number;snapshot_at?:string|null;snapshot_age_at_sync_seconds?:number|null;snapshot_provenance?:string;rejected_holdings_receipt?:{snapshot_id:number;snapshot_at:string;expected:number;reason:string;identity_coverage?:IdentityCoverage};sources:Record<string,{id:number|null;status:string;count:number|null;error:string|null;admitted_listings?:number;started_at?:string;finished_at?:string;market_as_of?:string;last_run_at?:string}>};
export type WorkflowCoverage = {merge_error?:string;stage2_coverage?:Stage2PartialCoverage;revision_id:number|null;listing_count?:number;final_summary?:FinalCounts;cards:Partial<Record<"rebalance"|"technical"|"pairwise"|"threats",AvailableOutput>>};
export type ScorecardAttempt = {
  id: number; sequence: number; status: string; revision_id: number | null;
  created_at: string; started_at: string | null; completed_at: string | null;
  targets: ProviderModelTarget[];
};
export type CardRef = {terminal?:boolean;id:number;card:string;run_id:number|null};
type RunParameterReceipt = { filename: string; records?: number; data_as_of?: string; uploaded_at?: string };
export type IdentityCoverage = {status:"complete"|"partial"|"blocked";holdings_expected:number|null;holdings_resolved:number;holdings_unresolved:number|null;unresolved_candidate_listings:number;blocker?:string};
export type SourceDetail = {id:number;manifest:{market?:"india"|"us";analysis_only?:boolean;stage2_coverage?:Stage2PartialCoverage;identity_coverage?:IdentityCoverage;strategy?:RebalancePolicy["strategy"];us_og_rule_capture?:boolean;screener_inputs?:Record<string,Record<string,number[]>>;screener_runs?:Record<string,{csv?:ImportedCsvRun}>;portfolio_csv_holdings?:{snapshot_id:number;eligible:number;reference?:string;csv?:ImportedCsvRun;rows?:Record<string,ImportedCsvRow>};run_parameters?:{eligible:number;csv?:RunParameterReceipt};sequence:number;as_of:string;snapshot_id:number|null;snapshot_at:string|null;swing_job_ids:number[];verified_listings?:VerifiedListing[];stocks:StockInput[];unresolved:Record<string,unknown>[]};attempts:CardRef[]; finals:{id:number}[]};
export type CardRow = RebalanceRuleProjection & {listing:string;score:number|null;coverage:string;terms?:Record<string,number|null>;
  rubric_shadow?:RebalanceShadowRow; [field:string]:unknown};
export type TechnicalLegacyShadow = {status:string;version:string;limit:number;compared_baskets:number;grade_comparisons?:number;coverage_only_comparisons?:number;baskets:Array<{
  final_id:number;sequence:number;decision_at?:string;status:string;comparison_kind?:string;baseline_difference?:Record<string,unknown>;expected?:number;incumbent_scored?:number;shadow_scored?:number;
  prospective_scored?:number;paired?:number;exact_grade?:number;mean_absolute_change?:number|null;spearman?:number|null;
  top_listings_compared?:number;top_listings_in_common?:number;action_changed?:number;became_eligible?:number;lost_eligibility?:number;
  quantity_changed?:number;basket_rank_changed?:number;unavailable?:Record<string,number>;
}>};
export type SwingListingReview = {complete:number; provisional:number; unassessed:number; excluded:{listing:string;reason:string}[]};
export type ProtectiveShadowProposal = {
  policy: string; card: string; listing: string; identity: string | null; market?: "india" | "us";
  currency?: "INR" | "USD"; basis?: string | null; timeframe?: string; bar_count?: number; atr_method?: string; review_only?: boolean;
  action_sources?: string[]; history_sources?: string[]; last_completed_close?: number;
  status: string; applicability: string; setup?: string; holding_status?: string; structural_status?: string; support: number | null; support_date: string | null;
  resistance: number | null; atr14: string | null; proposed_stop: null; buffer: null; reason: string;
  source_url?: string; decision_at?: string; received_at?: string; bar_revision?: string | null;
  input_cutoff?: string | null; confidence: string; confirmation: string; invalidation?: string;
  research_baseline?: string;
  observation_cutoff?: string | null;
  history_diagnostic?: {raw_count?:number;contiguous_count?:number;accepted_count?:number;reason?:string|null;missing_sessions?:string[]}|null;
  research?: {policy: string; status: string; formula: string; tick: string | null;
    tick_source: string | null; tick_observed_at: string | null; blocker: string;
    scenarios: {k: string; unrounded: string | null; rounded_shadow: string | null;
      buffer: string | null; validation: string}[]};
};
export type ProtectiveHistoryResearch = {receipt_id:number;policy:string;input_revision:number;input_cutoff:string;observed_at:string;rows:ProtectiveShadowProposal[];coverage:{total:number;held:number;contenders:number;statuses:Record<string,number>;held_statuses:Record<string,number>}};
export type CardResult = {protective_history_research?:ProtectiveHistoryResearch;technical_protection?:{policy:string;review_only:true;rows:ProtectiveShadowProposal[];input_count:number;known_supports:number};swing_listing_review?:SwingListingReview; card?:string; weights?:Record<string,number>; method?:string; rebalance_policy?:RebalancePolicy; repaired_from?:number; rubric_shadow_version?:string; source_recovered_shadow?:boolean; model_routing?:RebalanceModelRouting; model_routing_runs?:(RebalanceModelRouting & {job_id:number})[]; threat_metrics?:ThreatMetrics;threat_replay?:ThreatReplay;fact_method_version?:number;unresolved_inputs?:ThreatUnresolvedInput[];batch_diagnostics?:Record<string,unknown>[];pair_diagnostics?:Record<string,unknown>[];intake?:{
  canonical_listings:number;unresolved_count:number;unresolved:Record<string,unknown>[];listing_aliases:Record<string,unknown>;
};scoring_version?:number;error?:string;no_matches?:boolean;native_output?:import("@/components/scorecards/bottomFishing/model").Output;unassessed_trace?:Record<string,string[]>;threat_target?:ProviderModelTarget|null;threat_diagnostics?:ThreatDiagnostics;rebalance_readiness?:RebalanceReadiness;evidence_only?:boolean;recovered_from?:number;rebalance_audit?:RebalanceAudit;rebalance_version?:number;threat_version?:number;threat_counts?:ThreatCounts;id:number;run_id?:number|null;attempt_cost_inr?:number|null;attempt_elapsed_seconds?:number;pair_counts?:PairCounts;evidence_readiness?:Record<string,unknown>[];observed_at?:string;as_of?:string;revision_id?:number;stage4_method?:string;technical_counts?:TechnicalCounts;technical_bullish?:number;us_technical_version?:number;recovery?:TechnicalRecovery|PairRecovery;status:string;research_notices?:string[];rows:CardRow[];jobs:number;completed:number;balanced_schedule?:Record<string,unknown>|null;cost_per_judgment_usd?:number|null;order_checks?:Record<string,unknown>[];recovered_pairs?:Record<string,unknown>[];model_tables?:{job_id:number;slot:number;model:string;rows:Record<string,unknown>[]}[];scored?:number;errors?:{job_id:number;reason:string}[];input_count?:number;assessment?:{expected?:number;returned?:number;scored:number;no_setup:number;assessed:number;missing:number;pending?:number;unresolved?:number;unsupported?:number;failed?:number;cancelled?:number}};
export type ProfileFactor = {raw:number|null; used:number|null; assigned:number; effective:number; evidence:number; points:number; reason:string};
export type ThreatFreshness = "current" | "carried" | "unavailable" | "unverified";
export type ThreatCarryStatus = "eligible" | "expired" | "method_mismatch" | "unverified";
export type FinalThreats = {
  assessment_output_id:number|null; assessment_run_id:number|null; assessment_revision_id:number|null; assessment_as_of:string|null;
  assessment_status:string|null; assessment_freshness?:ThreatFreshness; scoring_output_id:number|null; scoring_run_id?:number|null; scoring_revision_id:number|null; scoring_as_of:string|null;
  scoring_status?:string|null; scoring_freshness:ThreatFreshness; assigned_weight:number; available_weight:number;
  consumption_enabled?:boolean; shadow_review?:boolean; strict_carry?:boolean; carry_hours?:number;
  scoring_carry_status?:ThreatCarryStatus; scoring_excluded_reason?:string;
  assessment_method_version?:[number|null,number|null]|null; scoring_method_version?:[number|null,number|null]|null;
};
export type FinalRowThreats = {
  assessment_status:string; verified_categories:number|null; severe:boolean; effective_weight:number;
  scoring_freshness:ThreatFreshness; assessment_freshness:ThreatFreshness; scoring_carry_status?:ThreatCarryStatus;
  shadow_review?:{reason:"severe_verified_event"|"risk_evidence_incomplete"|null;known_risk_floor:number|null;known_risk_ceiling:number|null};
};
export type ScreenerProvenance = {
  scan: string;
  label: string;
  capture_id: number;
  listing: string;
  match_tier: "strict" | "relaxed" | "not_applicable" | "unavailable";
  source?: string | null;
  data_as_of?: string | null;
  href?: string | null;
};
export type FinalRow = StockInput & {basket_reference?:{listing:string;isin:string;price:number;as_of:string;source:string};research_listing?:string;verified_venues?:{isin:string;listings:string[]};investor_profile?:string|null; formula_version?:string; aggregation?:typeof scorecardMean; score_details?:Record<string,ProfileFactor>;screeners?:string[];screener_provenance?:ScreenerProvenance[];trade_eligible?:boolean;symbol:string;exchange:string;scores:Record<string,number|null>;contributions:Record<CardKey,number|null>;technical_method?:"legacy"|"v3";status:string;rank:number|null;final:number|null;signed:number|null;action:string|null;analysis_action?:string|null;suggested_units:number|null;sizing_reason?:string;sizing_plan?:RebalanceSizingPlan;settled:number|null;price:number|null;value:number|null;available_weight:number;threats?:FinalRowThreats};
type RebalanceSizingShadow = {review_only:true;version:1;rows:Pick<FinalRow,"listing"|"final"|"status"|"action"|"suggested_units"|"sizing_reason"|"sizing_plan">[]};
export type CardFinal = {analysis_only?:boolean;stage2_coverage?:Stage2PartialCoverage;identity_coverage?:IdentityCoverage;dual_venues?:Record<string,{isin:string;listings:string[]}>;updated_at?:string;snapshot_id?:number|null;snapshot_at?:string|null;id:number;sequence:number;revision_id:number;schema:"independent-scorecards-v1";policy:CardPolicy;rows:FinalRow[];attempts:Partial<Record<CardKey | typeof tightBaseScorecard,number>>;source_runs:Partial<Record<CardKey,number|null>>;pending_cards?:string[];selected_cards?:string[];available_weights?:Record<string,number>;threats?:FinalThreats;rebalance_sizing_shadow?:RebalanceSizingShadow};
export type BasketFinal = (CardFinal | (Omit<CardFinal, "id"> & {
  id: null;
  preview: true;
  source_sequences?: Record<string, number>;
  assigned_weights?: Record<string, number>;
  scorecard_input_count?: number;
  preview_from_final_id?: number;
  recovered_technical_output_id?: number;
})) & {
  stage2_chart_rechecks?: Record<string, NonNullable<WorkflowScreens[string]["chart_recovery"]>>;
};
// Leave time for the BFF's bounded 20-second scorecard read.
export const SCORECARD_READ_OPTIONS = { timeoutMs: 22_000 };
const PAIRWISE_VALIDATION_READ_OPTIONS = { timeoutMs: 50_000 };
export type ParameterReadiness = {
  revision_id: number; uploaded: boolean; requested_at?: string; uploaded_at?: string;
  base_revision_id?: number;
  holdings_as_of?: string | null;
  input_state?: "waiting" | "recovering" | "ready" | "partial";
  dispatch_error?: string;
  rule_recovery?: { planned: number; saved: number; legacy: boolean };
  listing_breakdown?: { total: number; groups: { sources: string[]; label: string; count: number }[] };
  coverage?: { expected: number; ready: number; unavailable: {
    listing: string; holding: boolean; missing: string[]; reason: string;
  }[] };
};
export const isCard = (value:string):value is CardKey => (cards as readonly string[]).includes(value);
export function scorecardApi(client: Pick<typeof apiService,"get"|"post">, market: AutoRebalancePortfolioKey) {
  const base=URLs.runs.list()+"/scorecards/"+market;
  return {
    rebalanceReadiness:(revision:number)=>client.post<RebalanceReadiness>(base+"/revisions/"+revision+"/rebalance/readiness",{},{timeoutMs:190_000}),
    prepareSwingSource:(sequence:number)=>client.post<{id:number;sequence:number;listings:number;snapshot_id:number;swing_job_ids:number[]}>(base+"/workflows/"+sequence+"/prepare-swing-source?use_latest=true",{}),
    coverage:(sequence:number)=>client.get<WorkflowCoverage>(base+"/workflows/"+sequence+"/coverage",SCORECARD_READ_OPTIONS),
    degradedMerge:(sequence:number)=>client.post<{revision_id:number;final_id:number;coverage:Stage2PartialCoverage}>(base+"/workflows/"+sequence+"/degraded-merge",{},{timeoutMs:65_000}),
    resumePartialNative:(sequence:number,revision:number)=>client.post<{revision_id:number;final_id:number;coverage:Stage2PartialCoverage;native_request_id:string;native_status:string}>(base+"/workflows/"+sequence+"/degraded-merge?resume_native_revision_id="+revision,{},{timeoutMs:65_000}),
    technicalCoverage:(sequence:number)=>client.get<WorkflowCoverage>(base+"/workflows/"+sequence+"/technical-coverage",SCORECARD_READ_OPTIONS),
    parameterReadiness:(revision:number)=>client.get<ParameterReadiness>(base+"/screener-parameters/ready?revision_id="+revision),
    pendingParameterRuns:()=>client.get<{sequence:number;base_revision_id:number}[]>(base+"/screener-parameters/pending"),
    requestParameters:(revision:number, plan?: {cards: string[]; board_version: number; resume_saved?: boolean})=>client.post<ParameterReadiness>(
      base+"/screener-parameters/request?revision_id="+revision, plan ?? {}),
    publishSavedActionables:(sequence:number)=>client.post<CardFinal>(base+"/workflows/"+sequence+"/publish-saved-actionables",{},{timeoutMs:65_000}),
    technicalExecutions:(rows:Record<string,unknown>[])=>client.post<Record<string,unknown>>(base+"/technical-execution-review",rows),
    pairTrials:()=>client.get<Record<string,unknown>[]>(base+"/pairwise-trials"),
    pairwiseRollout:()=>client.get<PairwiseRollout>(base+"/pairwise-rollout",PAIRWISE_VALIDATION_READ_OPTIONS),
    pairwiseMetrics:()=>client.get<PairwiseMetrics>(base+"/pairwise-metrics?limit=60",SCORECARD_READ_OPTIONS),
    pairwiseRankingValidation:()=>client.get<PairwiseRankingValidation>(base+"/pairwise-ranking-validation",PAIRWISE_VALIDATION_READ_OPTIONS),
    pairwiseDesign:()=>client.get<PairwiseDesign>(base+"/pairwise-design",SCORECARD_READ_OPTIONS),
    pairwiseCandidatePreview:(final:number,method:PairwiseMethod)=>client.get<PairwiseCandidatePreview>(base+"/finals/"+final+"/pairwise-preview?method="+method,SCORECARD_READ_OPTIONS),
    technicalValidation:()=>client.get<{status:string;holdout_start:string|null;holdout_end_exclusive:string|null;monitoring:{dates:number;qualifying_dates:number;expected:number;scored:number;unknown_outcomes:number};independent_outcomes?:TechnicalIndependentOutcomes;vintage_coverage?:Record<"prospective"|"later reconstruction"|"unknown",number>;holdout_open:boolean;holdout:Record<string,unknown>;development_sensitivities:Record<string,{paired_dates:number;mean_change:number}>;calibration:{status:string;training_rows:number;test_rows:number;brier?:number;baseline_brier?:number;bins:{decile:number;n:number;predicted:number;observed:number;wilson_95:number[]}[]}}>(base+"/technical-validation",SCORECARD_READ_OPTIONS),
    technicalMetrics:()=>client.get<{portfolio:string;samples:number;sample_limit:number;summary:Record<string,unknown>[];rows:Record<string,unknown>[]}>(base+"/technical-metrics",SCORECARD_READ_OPTIONS),
    technicalLegacyShadow:()=>client.get<TechnicalLegacyShadow>(base+"/technical-legacy-shadow",SCORECARD_READ_OPTIONS),
    performance:()=>client.get<{eligible_workflows:number;rows:Record<string,unknown>[];coverage_aware_rows?:Record<string,unknown>[];currency?:string;top_n:number;one_way_cost_bps:number;benchmark:string}>(base+"/research-performance"),
    savedPolicy:()=>client.get<CardPolicy|null>(base+"/saved-policy"),
    latestFinal:(seq?:number)=>client.get<CardFinal|null>(base+"/latest-final"+(seq?"?sequence="+seq:""),SCORECARD_READ_OPTIONS),
    usBasket:(sequence:number)=>client.get<BasketFinal|null>(base+"/latest-basket?sequence="+sequence,SCORECARD_READ_OPTIONS),
    latestBasket:(selected: string[], sequence?: number) => {
      const query = new URLSearchParams(selected.map(card => ["cards", card]));
      if (sequence != null) query.set("sequence", String(sequence));
      return client.get<BasketFinal | null>(base + "/latest-basket?" + query, SCORECARD_READ_OPTIONS);
    },
    recoveredBasket:(sequence:number, selected:string[]) => {
      const query = new URLSearchParams({sequence:String(sequence),include_recoveries:"true"});
      for (const card of selected) query.append("cards",card);
      return client.get<BasketFinal|null>(base+"/latest-basket?"+query,SCORECARD_READ_OPTIONS);
    },
    prompt:(revision:number,card:CardKey)=>client.get<{prompt:string}>(base+"/revisions/"+revision+"/"+card+"/prompt"),
    list:()=>client.get<SourceRevision[]>(base+"/revisions",SCORECARD_READ_OPTIONS),
    read:(id:number,card?:string,latestParameters=false,signal?:AbortSignal)=>{
      const query = new URLSearchParams();
      if (card) query.set("card", card);
      if (latestParameters) query.set("latest_parameters", "true");
      return client.get<SourceDetail>(base+"/revisions/"+id+(query.size?"?"+query:""),{...SCORECARD_READ_OPTIONS,signal});
    },
    refreshScreeners:(id:number)=>client.post<{id:number}>(base+"/revisions/"+id+"/refresh-screeners",{}),
    publish:(data:{request_key:string;sequence:number;snapshot_id?:number;captured_at?:string;swing_job_ids:number[];workflow_swing_id?:number;workflow_screen_batch?:boolean;include_run_parameters?:boolean;strict_workflow_merge?:boolean;parameter_plan?:{cards:string[];board_version:number};verified_listings?:VerifiedListing[];strategy?:RebalancePolicy["strategy"]})=>client.post<{id:number}>(base+"/revisions",{...data,use_screeners:true},{timeoutMs:65_000}),
    start:(revision:number,card:CardKey,data:{sequence:number;request_key:string;targets:ProviderModelTarget[];retry_attempt_id?:number;check_pair_order?:boolean;pair_mode?:"full"|"balanced";estimated_budget_inr?:number;evidence_only?:boolean;technical_mode?:"auto"|"commentary";score_supported_factors?:boolean;rebalance_mode?:RebalancePolicy["mode"];strategy?:RebalancePolicy["strategy"]})=>client.post<{id:number;run_id:number|null;scoring_version?:number;evidence_id?:number}>(base+"/revisions/"+revision+"/"+card+"/start",data,{timeoutMs:card==="rebalance"?190_000:65_000}),
    repairThreats:(id:number)=>client.post<CardResult>(base+"/attempts/"+id+"/repair-threat-evidence",{},{timeoutMs:110_000}),
    repairPairs:(id:number)=>client.post<CardResult>(base+"/attempts/"+id+"/repair-pair-evidence",{},{timeoutMs:110_000}),
    recover:(id:number)=>client.post<CardResult>(base+"/attempts/"+id+"/recover",{},{timeoutMs:190_000}),
    history:(card:string)=>client.get<ScorecardAttempt[]>(base+"/card-history/"+encodeURIComponent(card),SCORECARD_READ_OPTIONS),
    csvCalculation:(id:number, listing:string, factor?:string, signal?:AbortSignal)=>{
      const query = new URLSearchParams({listing});
      if (factor) query.set("factor", factor);
      return client.get<CsvCalculation>(base+"/attempts/"+id+"/csv-calculation?"+query, {timeoutMs:22_000, signal});
    },
    result:(id:number,reviewSwing=false,signal?:AbortSignal)=>client.get<CardResult>(base+"/attempts/"+id+(reviewSwing?"?review_swing=true":""),{timeoutMs:22_000,signal}),
    rebalanceShadow:(id:number)=>client.get<CardResult>(base+"/attempts/"+id+"/rebalance-shadow?view=compact",SCORECARD_READ_OPTIONS),
    final:(id:number)=>client.get<CardFinal>(base+"/finals/"+id,SCORECARD_READ_OPTIONS),
    finalTightBaseChart:(id:number)=>client.get<FinalTightBaseChart|null>(base+"/finals/"+id+"/tight-base-chart",SCORECARD_READ_OPTIONS),
    refreshTechnicalFinal:(id:number)=>client.post<CardFinal>(base+"/finals/"+id+"/refresh-technical",{},{timeoutMs:65_000}),
    compare:(revision:number,sequence:number,attempts:Partial<Record<CardKey,number>>,config:CardPolicy,previous:ScoreMatrixFormulaConfig)=>client.post<{comparison:Record<string,unknown>[]}>(base+"/revisions/"+revision+"/final",{sequence,attempts,...config,compare_with:previous}),
    finalize:(revision:number,sequence:number,attempts:Partial<Record<CardKey,number>>,config:CardPolicy,includeRecoveries=false,pendingCards?:string[],selectedCards?:string[])=>client.post<CardFinal>(base+"/revisions/"+revision+"/final",{sequence,attempts,...config,include_recoveries:includeRecoveries,selected_cards:selectedCards,...(pendingCards ? {redistribute_unavailable:true,pending_cards:pendingCards} : {})}),
  };
}
