import {URLs} from "@/lib/urls";
import type {BoardMarket} from "@/lib/scorecardBoard";
import type {PortfolioCsvReference} from "@/components/screeners/csvScreener";

export const apiPath = () => URLs.runs.list() + "/scorecards/india/bottom-fishing";
export const route = "/console/zerodha/bottom-fishing";
export const usApiPath = (suffix = "") => URLs.runs.list() + "/scorecards/indmoney_us/bottom-fishing" + suffix;
export const usRoute = "/console/indmoney-us/bottom-fishing";
export const scoreAttemptPath = (market:BoardMarket, attempt:number) =>
  (market === "india" ? route : usRoute) + "/attempts/" + attempt;
export const stages = ["sync", "screen", "score", "actionables"] as const;
export type Stage = typeof stages[number];
export const titles = {sync:"Sync Kite portfolio", screen:"Bottom Fishing Screen", score:"Bottom Fishing Scorecard", actionables:"Bottom Fishing Actionables"};
export const labels: Record<string,string> = {bounce:"Support bounce", proximity:"Floor proximity", strength:"Relative strength", recovery:"Recovery", roce:"ROCE", sales:"Sales growth", profit:"Profit growth", leverage:"Debt / equity"};
export type Discovery={lookback:number;min_touches:number;touch_gap:number;minimum:number;formulas:Record<string,string>};
export type Settings = {discovery?:Discovery;screen_query?:string; latest_results?:boolean; inputs:string[]; capital:number; weights:Record<string,number>};
type Sizing = {capital:number;cash:number;reserved_risk:number;order_cap:number;cash_cap:number;trade_risk_cap:number;portfolio_risk_cap:number};
export type Row = {financials?:{basis?:string;quarter?:string;balance?:string;roce_period?:string;source?:string;error?:string}|null;previous_close?:number|null; sizing?:Sizing; symbol:string; sources:string[]; discovered?:string; score?:number|null; price?:number; breakout?:number; max_buy?:number; stop?:number; target?:number; rr?:number; risk?:number; qty?:number; reason:string; points?:Record<string,number>; setup_state?:string; reason_code?:string; entry_state?:string; name?:string; source?:string|string[]; evidence?:Record<string,unknown>; bounce_trace?:Record<string,unknown>};
type Setup = {tick?:number; breakout_highs?:number[]; discovered:string; discovery:number; low:number; high:number; invalid?:boolean};
type Coverage = {at:string; universe:number; covered:number; patterns?:number; current_candles?:number; query_passed?:number; query_excluded?:number; query_missing?:number};
type KiteHolding = {tradingsymbol:string; exchange:string; quantity:number; average_price:number;
  last_price:number; invested_value:number; market_value:number; pnl:number; day_change_percentage?:number};
type KiteSync = {captured_at:string; holdings_count?:number; holdings?:KiteHolding[];
  holdings_market_value?:number; holdings_pnl?:number; available_margin?:number};
export type ScreenMatch = {column_status?:Record<string,"ready"|"retry"|"loading"|"insufficient_history"|"missing_price">;issuer_observed_at?:string;issuer_quarter?:string;columns?:Record<string,number>;qualified?:boolean;name:string; symbol:string; exchange?:string; universe?:boolean; liquidity?:boolean; touches?:boolean;
  rebound?:boolean; proximity?:boolean; close?:number};
export type Actionables = {status:"completed"|"partial"; evaluated:number; sized:number; blocked:{symbol:string; reason:string}[]} | {status:"failed"};
export type ClosingStatus = {
  edition?: {id:string; revision:number; ready:boolean; published_at?:string; next_retry_at?:string|null; replaying?:boolean};
  publication_service_level?: {
    target_at:string; deadline_at:string; first_verified_at?:string|null;
    phase:"collecting"|"retrying"|"deadline_missed"|"verified"|"on_time"|"recovered"|"late";
  };
  last_verified?: {market_as_of:string; edition_id?:string; total:number; qualified:number; rows?:Pick<ScreenMatch,"symbol"|"exchange"|"name"|"qualified">[]};
  query_coverage?: {universe:number; matched:number; rejected:number; unresolved:number; accounted:number};
  discovery_coverage?: {qualified:number; rejected:number; unresolved:number};
  external_matches_only?:boolean;
};
export type State = {actionables?:Actionables; scorecard_inputs?:{current_bottom:boolean;runs:Record<string,number[]>;candidate_count?:number;evaluated_count?:number;scored?:number;no_setup?:number;missing?:number;unsupported?:number;csv_imports?:PortfolioCsvReference[]};screen_status?:string; score_status?:string; scored_at?:string; original_results?:ClosingStatus&{closing_edition?:boolean;closing_export?:{session:string;total:number;excluded:string[];unresolved:string[]};missing_counts?:Record<string,number>;pending_sample?:Record<string,string[]>;pending_inputs?:Record<string,{missing:string[]}>;discovery_undecided?:number;column_names?:string[];minimum?:number;column_schema?:number;at:string; source?:string; unknown?:number; universe_size?:number; total?:number; complete:boolean; error?:string; rows:ScreenMatch[]}; kite_sync?:KiteSync; screen_query?:{text:string;latest_results:boolean}; sync?:Coverage; at?:string; market_as_of?:string; error?:string; status?:string; scans?:Coverage[]; rows?:Row[]; setups?:Record<string,Setup>;
  setup_shadow?:{version:number;paper_preview?:{evaluated:number;sized:number;rows:Pick<Row,"symbol"|"score"|"reason"|"qty">[]}};
  positions?:Record<string,{qty:number; entry:string; price:number; stop:number; target:number}>; realized?:number; closed?:{symbol:string; qty:number; reason:string; pnl:number; end:string}[]};
export type Output = {version?:number; request_id?:number; finished_at?:string; duration_seconds?:number; mode:string; settings?:Settings; state:State};
export type Manual = {stages?:Stage[];last_run_at?:Partial<Record<Stage,string>>; started_at?:string; finished_at?:string; kite_sync?:KiteSync; id:number; status:string; stage?:Stage; error?:string};
export type Snapshot = {stage_outputs?:Partial<Record<Stage,Output>>;columns?:{names:string[];version:number;session:string;imported:Record<string,Record<string,number>>};live?:Output|null; query_fields?:string[]; version:number; settings:Settings; state:State; manual?:Manual; review?:Output};
export const num = (x?:number|null) => x == null ? "—" : x.toLocaleString("en-IN",{maximumFractionDigits:2});
export const date = (x?:string) => x ? new Date(x).toLocaleString("en-IN",{timeZone:"Asia/Kolkata",hour12:false}) : "—";
export const latestOutput = (data:Snapshot):Output => data.stage_outputs?.actionables ?? data.review ?? {mode:"Kite portfolio", state:{}};
export function stageOutput(data:Snapshot, stage:Stage):Output {
  const scoped = data.stage_outputs?.[stage];
  if (scoped && (stage==="sync" || stage==="actionables" || scoped.version===data.version &&
      (!data.live || (scoped.state.market_as_of ?? "") > (data.live.state.market_as_of ?? "") ||
       scoped.state.market_as_of===data.live.state.market_as_of && (scoped.finished_at ?? "") >= (data.live.finished_at ?? "")))) return scoped;
  if (stage === "screen" || stage === "score") {
    const live = data.live;
    const review = data.review;
    if (review?.version === data.version && review.state.scored_at &&
        (!live || (review.state.market_as_of ?? "") > (live.state.market_as_of ?? "") ||
         review.state.market_as_of === live.state.market_as_of &&
         (review.state.original_results?.at ?? "") > (live.state.original_results?.at ?? live.finished_at ?? ""))) {
      return review;
    }
    if (live) return live;
  }
  const job = data.manual;
  if (stage === "sync" && job?.kite_sync && pending(job.status)) {
    return {mode:"Manual review",request_id:job.id,state:{kite_sync:job.kite_sync,status:"completed"}};
  }
  return data.review ?? {mode:"Manual review",state:{}};
}
export const pending = (status?:string) => status === "queued" || status === "running";

/** Wall-clock receipts for the work each tile performed, including a failed attempt. */
export function stageLastRun(data: Snapshot, stage: Stage): string | undefined {
  const {manual, review, live} = data;
  const times = [manual?.last_run_at?.[stage], data.stage_outputs?.[stage]?.finished_at];
  if (manual?.stage === stage && manual.status === "failed") times.push(manual.finished_at);
  if (stage === "sync") {
    times.push(manual?.kite_sync?.captured_at, review?.state.kite_sync?.captured_at);
    if (manual?.stage === "sync" && manual.status === "running") times.push(manual.started_at);
  } else if (stage === "actionables") {
    if (review?.state.actionables) times.push(review.finished_at);
  } else {
    for (const output of [live, review]) {
      if (!output) continue;
      const state = output.state;
      if (stage === "score") {
        times.push(state.scored_at);
      } else {
        if (state.original_results?.source === "Cred-X cloud") times.push(state.original_results.at);
        if (output === live && state.status === "failed") times.push(output.finished_at);
      }
    }
  }
  let latest: string | undefined;
  for (const time of times) {
    if (time && Date.parse(time) > (latest ? Date.parse(latest) : -Infinity)) latest = time;
  }
  return latest;
}
