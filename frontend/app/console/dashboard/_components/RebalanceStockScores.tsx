"use client";

import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { useRef, useState } from "react";
import { CanonicalRecommendationTable, REBALANCE_HEADER_ORDER } from "@/components/InvestmentRecommendationTable";
import type { CardResult, RebalanceReadiness, StockInput } from "@/lib/independentScorecards";
import { isScorecardRunning, rebalancePresentation } from "@/lib/rebalancePresentation";
import type { ObservationClient } from "@/lib/rebalanceObservation";
import type { AutoRebalancePortfolioKey } from "@/types/api";
import { RebalanceFactorAudit, rebalanceFactorLabels as labels } from "./RebalanceFactorAudit";
import { RebalanceObservationPanel } from "./RebalanceObservationPanel";
import { RebalanceShadowPreview } from "./RebalanceShadowPreview";

export function RebalanceSourceCheck({data}:{data:RebalanceReadiness}) {
  const blockers = new Map<string, {listing:string; reason:string}[]>();
  for (const row of data.rows) {
    for (const [factor, reason] of Object.entries(row.missing)) {
      const entries = blockers.get(factor) ?? [];
      entries.push({listing:row.listing, reason});
      blockers.set(factor, entries);
    }
  }
  return <section aria-label="Rebalance source readiness" className="space-y-2">
    <p><strong>Source readiness</strong> · {data.ready} ready for full scoring · {data.provisional} provisional inputs · {data.awaiting} awaiting evidence</p>
    {[...blockers].sort((a,b)=>b[1].length-a[1].length).map(([factor, entries])=>
      <details key={factor}><summary className="cursor-pointer">{labels[factor] ?? factor} · {entries.length} missing</summary>
        <ul>{entries.map(entry=><li key={entry.listing}><TradingViewSymbolLink symbol={entry.listing} /> · {entry.reason}</li>)}</ul>
      </details>)}
    <details><summary className="cursor-pointer">Evidence by listing ({data.rows.length})</summary>
      <SortableDataTable className="w-full text-left text-sm"><thead><tr><th>Listing</th><th>Verified listing</th><th>Price sessions (20 / 60 / 200)</th><th>Missing evidence</th></tr></thead>
        <tbody>{data.rows.map(row=><tr key={row.listing}><td><TradingViewSymbolLink symbol={row.listing} /></td><td>{row.verified_listing && <TradingViewSymbolLink symbol={row.verified_listing} />}</td>
          <td>{["technical-short","technical-medium","technical-long"].map(f=>row.sessions[f]??"—").join(" / ")}</td>
          <td>{Object.entries(row.missing).map(([f,why])=><div key={f}>{labels[f]??f} · {why}</div>)}{row.state==="ready" && "Ready"}</td></tr>)}</tbody></SortableDataTable>
    </details></section>;
}

export function RebalanceStockScores({result:original,stocks,onRecover,onShadowRead,observation}:{
  result:CardResult;stocks?:StockInput[];onRecover?:(id:number)=>Promise<CardResult>;onShadowRead?:(id:number)=>Promise<CardResult>;
  observation?:{client:ObservationClient;portfolio:AutoRebalancePortfolioKey};
}) {
  const [updated,setUpdated]=useState<CardResult|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const result=updated??original;
  const [listing,setListing]=useState<string|null>(null);
  const dialog=useRef<HTMLDialogElement>(null);
  const audit=result.rebalance_audit;
  const current=result.rows.find(row=>row.listing===listing);
  const policy=result.rebalance_policy;
  const originalSaved = result.rebalance_version === 2 && policy?.mode !== "candidate" &&
    !result.recovered_from && !result.repaired_from && !result.evidence_only && !isScorecardRunning(result.status);
  const recoveredPreview = result.evidence_only && result.source_recovered_shadow;
  const preview = originalSaved || recoveredPreview
    ? <RebalanceShadowPreview key={"rules-"+result.id} result={result} read={originalSaved ? onShadowRead : undefined}/>
    : null;
  const trial = observation && originalSaved && ["completed", "partial", "unassessed"].includes(result.status)
    ? <RebalanceObservationPanel key={"trial-"+result.id} baselineId={result.id} {...observation}/>
    : null;
  if (!audit) return <>{preview}{trial}<RebalanceOutputTables result={result} stocks={stocks}/></>;
  const savedTotalWeight=Object.values(audit.weights).reduce((a,b)=>a+b,0);
  const counts=audit.coverage;
  const routing=result.model_routing_runs ?? (result.model_routing ? [{...result.model_routing, job_id:null}] : []);
  return <section className="space-y-3">
    {policy && <p className="text-sm text-slate-600">
      {policy.mode === "candidate" ? "Rule-based scoring" : "Saved scoring with rules preview"}
      {" · "}{policy.market === "india" ? "India" : "US"}{policy.strategy && (policy.strategy === "bfs" ? " · BFS" : " · OG Strategy")}
      {" · "}{policy.version}{policy.profile && " · "+policy.profile}
    </p>}
    {!!routing.length && <details><summary className="cursor-pointer font-semibold">Model request usage</summary>
      {routing.map(run=><p key={run.job_id ?? "latest"}>
        {run.job_id && `Job #${run.job_id} · `}{run.paid_requests}/{run.request_limit} model requests · {run.cache_hits} cached listings · {run.repair_rows} listings retried · {run.unattempted} listings without a request
        {run.stopped_reason && ` · ${run.stopped_reason}`}
      </p>)}
    </details>}
    {result.rebalance_readiness && <RebalanceSourceCheck data={result.rebalance_readiness}/>}
    {result.evidence_only && <p>Evidence-only output #{result.id} · Scores retained from #{result.recovered_from} · 0 model calls</p>}
    {onRecover && !isScorecardRunning(result.status) && counts.complete<result.rows.length && <button type="button" disabled={busy} className="rounded border px-3 py-1" onClick={async()=>{
      setBusy(true);setError("");try {setUpdated(await onRecover(result.id));} catch(e){setError(e instanceof Error?e.message:String(e));} finally {setBusy(false);}
    }}>{busy?"Checking sources…":"Refresh source evidence · no model charge"}</button>}
    {error && <p role="alert">{error}</p>}
    <p>{counts.assessed} assessed · {counts.complete} complete · {counts.provisional} provisional · {counts.unassessed} unassessed</p>
    {counts.unassessed > 0 && <details><summary className="cursor-pointer">Unassessed listings ({counts.unassessed})</summary>
      <ul>{result.rows.filter(row=>row.score == null).map(row=><li key={row.listing}><TradingViewSymbolLink symbol={row.listing} />
        {result.unassessed_trace?.[row.listing]?.map(reason=><span key={reason}> · {reason}</span>)}
        {result.rebalance_readiness?.rows.find(item=>item.listing===row.listing)?.state==="awaiting" && " · Awaiting eligible source evidence"}
      </li>)}</ul></details>}
    <RebalanceOutputTables result={result} stocks={stocks}/>
    {preview}
    {trial}
    <details><summary className="cursor-pointer font-semibold">Score calculations by listing</summary>
    <SortableDataTable className="w-full text-left text-sm">
      <thead><tr>{["Listing","Score /100","Supported weight","Coverage","Action"].map(h=><th key={h} scope="col" className="p-2">{h}</th>)}</tr></thead>
      <tbody>{result.rows.map(row=><tr key={row.listing} className="border-t">
        <td className="p-2"><TradingViewSymbolLink symbol={row.listing} /></td><td><button type="button" className="text-blue-700 underline"
          aria-label={`Score calculation for ${row.listing}`} onClick={()=>{setListing(row.listing);dialog.current?.showModal();}}>
          {row.score?.toFixed(1)??"Unavailable"}</button></td>
        <td>{String(row.available_weight??0)}/{row.expected_weight ?? savedTotalWeight}</td><td>{row.coverage==="Partial"?"Provisional":row.coverage}</td>
        <td>{String(row.action??"—")}</td></tr>)}</tbody>
    </SortableDataTable>
    </details>
    <details><summary className="cursor-pointer font-semibold">Field review by model job</summary>
      {audit.jobs.map(job=><details className="ml-3 mt-2" key={job.job_id}><summary className="cursor-pointer">
        Job #{job.job_id} · {job.model} · {job.listings} listings · {Object.entries(job.counts).map(([k,v])=>v+" "+k).join(" · ")||"All applicable fields present"}
      </summary><ul>{job.fields.map(([k,f,s])=><li key={k+f}>{k} · {labels[f]??f} · {s}</li>)}</ul></details>)}
    </details>
    <dialog ref={dialog} className="fixed inset-0 m-auto max-h-[85vh] w-[min(40rem,94vw)] overflow-auto rounded-xl bg-white p-5 shadow-xl backdrop:bg-black/40" aria-labelledby="rebalance-calc-title">
      <div className="flex justify-between gap-4"><h3 id="rebalance-calc-title" className="font-semibold">{current && <TradingViewSymbolLink symbol={current.listing} />} · Rebalance calculation</h3>
        <button type="button" onClick={()=>dialog.current?.close()}>Close</button></div>
      {current && <RebalanceFactorAudit row={current} savedWeights={audit.weights}/>}
    </dialog>
  </section>;
}

export function RebalanceOutputTables({result,stocks}: {result: CardResult;stocks?:StockInput[]}) {
  const [showModels,setShowModels] = useState(false);
  const rows = rebalancePresentation(result, stocks);
  const tables = (result.model_tables ?? []).filter(table => table.rows.length);
  const canonicalRows = (values: Record<string, unknown>[]) => values.map(row =>
    Object.fromEntries(REBALANCE_HEADER_ORDER.map(header => [header, String(row[header] ?? "—")])),
  );
  return <>
    <p role="status">{rows.length} Stage 2 listings · {rows.filter(row => row.status === "Complete" || row.status === "Provisional").length} scored
      {isScorecardRunning(result.status) && " · Updating as model results are saved"}</p>
    <CanonicalRecommendationTable rowDetails={rows} canonicalTable={{
      title:"Rebalance results by listing", headers:REBALANCE_HEADER_ORDER, rows:canonicalRows(rows.map(row=>row.display)),
    }}/>
    {!!tables.length && <details onToggle={event=>setShowModels(event.currentTarget.open)}>
      <summary className="cursor-pointer font-medium">Saved model outputs ({tables.length})</summary>
      {showModels && <p className="my-2 text-sm text-slate-600">
        {result.rebalance_policy?.mode === "candidate" ? "The listing table shows the rule-based result and any model thesis used." : "The listing table shows one saved analysis per stock."} Model outputs preserve each slot’s original analysis.
      </p>}
      {showModels && tables.map(table => <details key={table.job_id} className="my-2">
        <summary className="cursor-pointer">Slot {table.slot} · {table.model} · Job #{table.job_id} · {table.rows.length} rows</summary>
        <CanonicalRecommendationTable canonicalTable={{headers:REBALANCE_HEADER_ORDER,rows:canonicalRows(table.rows)}}/>
      </details>)}
    </details>}
  </>;
}
