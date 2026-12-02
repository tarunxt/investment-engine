"use client";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import {useState} from "react";
import type {scorecardApi, TechnicalIndependentOutcomes, TechnicalLegacyShadow} from "@/lib/independentScorecards";
import {Grid as ValidationTable} from "./ScorecardResultGrid";
type Read = ReturnType<typeof scorecardApi>["technicalValidation"];
type ReadShadow = ReturnType<typeof scorecardApi>["technicalLegacyShadow"];
type ReadMetrics = ReturnType<typeof scorecardApi>["technicalMetrics"];

function RuntimeMetrics({read}:{read:ReadMetrics}) {
  const [result,setResult]=useState<Awaited<ReturnType<ReadMetrics>>|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  return <details className="my-2">
    <summary className="cursor-pointer font-semibold">Runtime and model cost</summary>
    <button className="my-2 rounded border px-3 py-2" disabled={busy} onClick={async()=>{
      setBusy(true);setError("");
      try{setResult(await read());}catch(err){setError(String(err));}finally{setBusy(false);}
    }}>{busy?"Loading…":"Review saved runtime and cost"}</button>
    {error&&<p role="alert">{error}</p>}
    {result&&<><p>{result.samples} recent saved outputs. Timings cover recorded evidence retrieval and calculation. Costs are per-output USD estimates. Missing measurements remain blank.</p>
      <ValidationTable rows={result.summary.map(row=>{
        const timing=row.processing_seconds as {n:number;p50:number|null;p95:number|null};
        return {
          "Cache":row.cache,"Saved outputs":row.outputs,"Timed outputs":timing.n,
          "Retrieval + calculation p50 (s)":timing.p50,"Retrieval + calculation p95 (s)":timing.p95,
          "Expected rows":row.expected,"Complete rows":row.complete,"Provisional rows":row.provisional,
          "Model jobs":row.jobs,"Estimated model cost (USD)":row.estimated_model_usd,
          "Outputs without a cost estimate":row.outputs_without_cost_estimate,
          "Reused grades":row.reused_grades,"Public requests":row.public_requests,
        };
      })}/>
      <details><summary>Output measurements</summary><ValidationTable rows={result.rows}/></details>
    </>}
  </details>;
}

function IndependentOutcomes({data}:{data:TechnicalIndependentOutcomes}) {
  const {after_cost:returns}=data;
  const methods = [
    ["Technical v3", returns.candidate],
    ["Legacy Technical", returns.legacy],
    ["Five-session momentum", returns.momentum],
  ] as const;
  return <details className="my-2">
    <summary className="cursor-pointer font-semibold">Independent outcome coverage</summary>
    <p>{data.verified}/{data.expected} verified · {data.not_mature} awaiting twentieth session · {data.pending} queued or eligible for collection · {data.unverified} missing verified evidence · {data.rejected} rejected.</p>
    <p>Top {returns.k} development-cohort selections with {returns.cost_bps_per_side} basis points of estimated cost per side. Mean return uses dates with verified outcomes for every selection.</p>
    <ValidationTable rows={methods.map(([method,result])=>({
      "Method":method,"Decision dates":result.cohorts,"Selected listings":result.selected,
      "Verified outcomes":result.observed,"Mean net return (%)":result.mean_net_return == null ? null : 100*result.mean_net_return,
    }))}/>
  </details>;
}

function LegacyShadow({read}:{read:ReadShadow}) {
  const [result,setResult]=useState<TechnicalLegacyShadow|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  return <details className="my-2">
    <summary className="cursor-pointer font-semibold">India five-candle comparison</summary>
    <p>Research only. The replay uses the saved basket policy and includes verified evidence reconstructed after the decision. Decision-time coverage is shown separately.</p>
    <button className="my-2 rounded border px-3 py-2" disabled={busy} onClick={async () => {
      setBusy(true);
      setError("");
      try {setResult(await read());} catch (err) {setError(String(err));} finally {setBusy(false);}
    }}>{busy?"Comparing…":"Compare frozen baskets"}</button>
    {error&&<p role="alert">{error}</p>}
    {result&&<><p role="status">{result.baskets.length ? `${result.compared_baskets}/${result.baskets.length} published baskets replayed · ${result.grade_comparisons ?? 0} grade comparisons · ${result.coverage_only_comparisons ?? 0} coverage-loss simulations` : "No published baskets with a saved Technical output"}.</p>
      {result.baskets.length>0&&<ValidationTable rows={result.baskets.map(row=>({
        "Run":row.sequence,"Final output":row.final_id,"Decision":row.decision_at?.slice(0,10),"Replay":row.status,
        "Comparison":row.comparison_kind,"Baseline difference":row.baseline_difference,
        "Expected":row.expected,"Incumbent grades":row.incumbent_scored,"Rule-based grades":row.shadow_scored,"Decision-time rule grades":row.prospective_scored,
        "Paired grades":row.paired,"Exact matches":row.exact_grade,"Mean score change (absolute)":row.mean_absolute_change,
        "Rank correlation":row.spearman,"Top listings in common":row.top_listings_compared ? `${row.top_listings_in_common}/${row.top_listings_compared}` : null,
        "Actions changed":row.action_changed,"Became eligible":row.became_eligible,"Lost eligibility":row.lost_eligibility,
        "Quantities changed":row.quantity_changed,"Basket ranks changed":row.basket_rank_changed,"Unavailable evidence":row.unavailable,
      }))}/>}
    </>}
  </details>;
}

export function TechnicalValidation({read,executions,shadow,metrics}:{read:Read;executions?:ReturnType<typeof scorecardApi>["technicalExecutions"];shadow?:ReadShadow;metrics?:ReadMetrics}) {
  const [validation,setValidation]=useState<Awaited<ReturnType<Read>>|null>(null);
  const [busy,setBusy]=useState(false);
  const [review,setReview]=useState<Record<string,unknown>|null>(null);
  const [error,setError]=useState("");
  async function evaluate() {
    setBusy(true);setError("");
    try {setValidation(await read());} catch(e) {setError(String(e));} finally {setBusy(false);}
  }
  return <details><summary className="cursor-pointer font-semibold">20-session accuracy test</summary>{metrics&&<RuntimeMetrics read={metrics}/>} {shadow&&<LegacyShadow read={shadow}/>}<button className="my-2 rounded border px-3 py-2" disabled={busy} onClick={()=>void evaluate()}>{busy?"Evaluating…":"Evaluate frozen Technical scores"}</button>
    {error&&<p role="alert">{error}</p>}
        {validation&&<><p>{validation.status} · {validation.monitoring.dates} decision dates · {validation.monitoring.qualifying_dates} qualified for rank comparison · {validation.monitoring.unknown_outcomes} missing outcomes.</p>{validation.holdout_start&&validation.holdout_end_exclusive&&<p>Reserved test window {validation.holdout_start} to {validation.holdout_end_exclusive} (exclusive).</p>}<ValidationTable rows={[validation.monitoring]}/>{validation.holdout_open&&<ValidationTable rows={[validation.holdout]}/>}
        {validation.vintage_coverage&&<p>Saved evidence · {validation.vintage_coverage.prospective ?? 0} captured at decision time · {validation.vintage_coverage["later reconstruction"] ?? 0} reconstructed later · {validation.vintage_coverage.unknown ?? 0} without a verified timestamp.</p>}
        {validation.independent_outcomes&&<IndependentOutcomes data={validation.independent_outcomes}/>}
        <details><summary>Factor and parameter sensitivity</summary><ValidationTable rows={Object.entries(validation.development_sensitivities).map(([variant,stats])=>({variant,...stats}))}/></details>
        <details><summary>Probability calibration</summary><p>{validation.calibration.status} · {validation.calibration.training_rows} training observations · {validation.calibration.test_rows} test observations.</p>
        {validation.calibration.brier!=null&&<p>Brier score {validation.calibration.brier.toFixed(4)} · prior up-rate benchmark {validation.calibration.baseline_brier?.toFixed(4)}. Lower values indicate smaller probability errors.</p>}
        {validation.calibration.bins.length>0&&<SortableDataTable className="w-full text-left"><caption>Held-out reliability by predicted probability</caption><thead><tr>{["Count","Predicted","Observed","Observed 95% interval"].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>{validation.calibration.bins.map(b=><tr key={b.decile}><td>{b.n}</td><td><meter min={0} max={1} value={b.predicted}/> {(100*b.predicted).toFixed(1)}%</td><td><meter min={0} max={1} value={b.observed}/> {(100*b.observed).toFixed(1)}%</td><td>{b.wilson_95.map(v=>(100*v).toFixed(1)+"%").join(" – ")}</td></tr>)}</tbody></SortableDataTable>}</details></>}
      {executions&&<details><summary>Realised trade economics</summary><p>Compare next-session entry fills and twentieth-session exits for bullish signals. Include per-share fees from each dated fill and its executable reference price. Missing records, skipped orders and unfilled orders are counted separately.</p>
      <details><summary>Execution file format (JSON)</summary><pre className="overflow-auto">{JSON.stringify([{decision:"YYYY-MM-DD",listing:"NSE:SYMBOL",status:"filled",entry_session:"YYYY-MM-DD",exit_session:"YYYY-MM-DD",entry_fill:100,exit_fill:105,entry_reference:99.9,exit_reference:105.1,entry_fees_per_share:0.1,exit_fees_per_share:0.1}],null,2)}</pre><p>A skipped or unfilled observation needs only the decision date, listing and status.</p></details>
      <label>Dated executions <input type="file" accept="application/json,.json" disabled={busy} onChange={async e=>{const f=e.target.files?.[0];if(!f)return;setBusy(true);setError("");setReview(null);
      try{if(f.size>2500000)throw Error("Maximum file size is 2.5 MB");const rows=JSON.parse(await f.text());if(!Array.isArray(rows))throw Error("Expected a JSON array");setReview(await executions(rows));}catch(err){setError(String(err));}finally{setBusy(false);}}}/></label>
      {review&&<ValidationTable rows={[review]}/>}</details>}</details>;
}
