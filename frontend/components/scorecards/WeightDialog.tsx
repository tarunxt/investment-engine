"use client";
import { useRef, useState } from "react";
import { AlertCircle, CheckCircle2, ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { CredxPopup } from "@/components/BasketMetricPopup";
import styles from "@/components/BasketMetricPopup.module.css";
import { cardLabel, initialPercentages, type Board, type Intro } from "@/lib/scorecardBoard";
import { scorecardMean, type FinalRow } from "@/lib/independentScorecards";
import { formatApiTimestamp } from "@/lib/datetime";
import { formatRebalanceMoney } from "@/lib/rebalancePresentation";

const format = (value: number | null | undefined) => value == null ? "Unavailable" : value.toLocaleString("en-IN",{maximumFractionDigits:5});
export type WeightReceipt = {message:string; finalId?:number;version?:number};

export function WeightDialog({board, addition, row, weights, onCancel, onSave: saveWeights, basketState, retryBasket, presetNote}: {
  board?:Board|null; addition?:Intro; row?:FinalRow; weights?:Record<string,number>; onCancel:()=>void;
  onSave?:(weights:Record<string,number>,version:number)=>Promise<WeightReceipt>;
  basketState?:{finalId?:number; ready:boolean; error?:string}; retryBasket?:()=>void; presetNote?:string;
}) {
  const equalScores = row?.aggregation === scorecardMean;
  const onSave = equalScores ? undefined : saveWeights;
  const initial = () => board ? initialPercentages(board, addition?.id) : {};
  const [values,setValues] = useState(initial);
  const [baseline,setBaseline] = useState(initial);
  const [receipt,setReceipt] = useState<WeightReceipt|null>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const version = useRef(board?.version ?? 0);
  const submitting = useRef(false);
  const ids = Object.keys(values);
  const dirty = !!addition || ids.some(id=>Number(values[id])!==Number(baseline[id]) || values[id]==="");
  const valid = ids.every(id=>/^\d{1,3}(\.\d{1,2})?$/.test(values[id]) && Number(values[id])<=100);
  const points = ids.reduce((sum,id)=>sum+Math.round((Number(values[id])||0)*100),0);
  const complete = !!receipt && (!basketState || (basketState.finalId===receipt.finalId && basketState.ready));
  const scores:Record<string,number|null> = row?.scores ?? {};
  const covered = Object.values(scores).filter(score => score != null);
  const shown = [...new Set([...ids,...Object.keys(scores)])];
  const assigned:Record<string,number|undefined> = board && onSave
    ? Object.fromEntries(ids.map(id=>[id,Number(values[id])]))
    : weights ?? {};
  const assessedWeight = Object.entries(scores).reduce((sum,[id,score])=>
    score == null ? sum : sum+(assigned[id] ?? 0),0);
  const pendingWeights = !!row && !!weights && shown.some(id=>(assigned[id] ?? 0)!==(weights[id] ?? 0));
  const canRefresh = dirty || pendingWeights;
  const difference = Math.abs(10000-points)/100;
  const validation = !valid ? "Enter a weight from 0 to 100 with up to two decimal places."
    : points!==10000 ? (points<10000?"Add ":"Remove ")+format(difference)+(difference===1?" percentage point":" percentage points")+" to reach 100%." : "";
  const waitingForBasket = !!receipt && !complete && !basketState?.error;
  const refreshing = busy || waitingForBasket;
  const issue = error || (receipt && !complete ? basketState?.error : "");
  const plan = row?.sizing_plan;
  function edit(id:string,value:string) {
    setValues(current=>({...current,[id]:value}));setReceipt(null);setError("");
  }
  const close = () => {if (!submitting.current) onCancel();};
  async function apply() {
    if(submitting.current || refreshing || !onSave) return;
    if(validation) { setError("Refresh could not start. "+validation); return; }
    submitting.current=true; setBusy(true); setError(""); setReceipt(null);
    try {
      const result = await onSave(Object.fromEntries(ids.map(id=>[id,Number(values[id])])),version.current);
      if(result.version!=null) version.current=result.version;
      setBaseline({...values}); setReceipt(result);
    } catch(err) {setError(err instanceof Error ? err.message : String(err));}
    finally {submitting.current=false; setBusy(false);}
  }
  return <CredxPopup title={row ? "Current Workflow final score" : presetNote ? "Edit preset weights" : "Assign Weightages"} eyebrow={row ? row.listing+" / Workflow" : "OG Strategy / Scorecards"}
    onClose={close} footerNote={presetNote ?? (board && onSave ? "Weights apply to every listing in this strategy." : "Saved workflow calculation")}
    footer={<button type="button" className={styles.button} disabled={busy} onClick={close}>{dirty ? "Cancel" : "Done"}</button>}
    footerExtra={onSave && board && <>
      <div className="flex flex-wrap items-center justify-between gap-2"><strong>Total {(points/100).toFixed(2)} / 100%</strong>
        {canRefresh && !receipt && <button type="button" className={styles.button} disabled={refreshing || (!!addition && !!validation)} onClick={apply}>
          <RefreshCw size={16} aria-hidden="true"/>{addition?"Add to Stage 3":presetNote?"Save preset weights":"Refresh scores and basket"}</button>}
      </div>
      {validation && !issue && <p className={styles.subtitle}>{validation}</p>}
      {refreshing && <p role="status" className={styles.notice}><RefreshCw size={16} aria-hidden="true" className="mr-2 inline animate-spin"/>
        {busy ? (presetNote ? "Saving preset weights…" : "Recalculating workflow scores…") : "Updating the place-order basket…"}</p>}
      {issue && <p role="alert" className={styles.warning}><AlertCircle size={16} className="mr-2 inline" aria-hidden="true"/>{issue}
        {receipt && retryBasket && <> <button type="button" className="underline" onClick={retryBasket}>Retry basket refresh</button></>}</p>}
      {complete && <p role="status" className={styles.notice}><CheckCircle2 className="mr-2 inline text-emerald-700" size={18}/>{receipt?.message}</p>}
    </>}>
    {row?.score_details && <section aria-label="Evidence-adjusted score" className="overflow-x-auto">
      <p className={styles.label}>{row.status} · {format(row.available_weight)}% effective score weight</p>
      <p className={styles.value}>{format(row.final)} <small>/ 100</small></p><p>{row.investor_profile ?? "Custom weights"} · {row.formula_version}</p>
      <table className="my-3 w-full text-left text-sm"><thead><tr>{["Scorecard","Raw","Used","Assigned %","Evidence %","Effective %","Points"].map(h=><th key={h} className="pr-2">{h}</th>)}</tr></thead>
        <tbody>{Object.entries(row.score_details).map(([id,d])=><tr key={id}><th className="py-2 pr-2">{board ? cardLabel(board,id) : id}<small className="block font-normal">{id === "technical" && row.technical_method === "v3" ? "20-session · " : ""}{d.reason}</small></th>
          {[d.raw,d.used,d.assigned,100*d.evidence,d.effective,d.points].map((v,i)=><td key={i}>{format(v)}</td>)}</tr>)}</tbody></table>
      {row.final!=null && <p>50 + ({Object.values(row.score_details).map(d=>format(d.points)).join(" + ")}) = {format(row.final)}</p>}
      </section>}
    {row && !row.score_details && <div className={styles.hero}><p className={styles.label}>{row.status} score</p><p className={styles.value}>{format(row.final)} <small>/ 100</small></p>
      <p className={styles.subtitle}>{equalScores ? "Simple average of the scorecards that scored this stock."
        : valid ? "Assessed scorecards carry "+format(assessedWeight)+"% of the assigned weight." : "Enter valid weights to preview effective weights."}</p></div>}
    {plan && <details className="my-3 rounded border border-slate-200 p-2 text-sm">
      <summary className="cursor-pointer font-semibold">Saved sizing plan v{plan.version}</summary>
      <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1">
        <dt>Suggested units</dt><dd>{format(row?.suggested_units)}</dd>
        {([
          ["Verified price", plan.price], ["Planned amount", plan.gross_amount], ["Spendable cash", plan.available_cash],
          ["Cash reserve", plan.reserve], ["Remaining budget", plan.budget_remaining], ["Issuer limit", plan.issuer_cap], ["Fee allowance", plan.fee_buffer],
        ] as const).map(([label, value])=><div className="contents" key={label}>
          <dt>{label}</dt><dd>{formatRebalanceMoney(value, plan.currency) ?? "Unavailable"}</dd>
        </div>)}
        {plan.price_listing && <><dt>Priced listing</dt><dd>{plan.price_listing}</dd></>}
        {plan.price_as_of && <><dt>Price as of</dt><dd>{formatApiTimestamp(plan.price_as_of)}</dd></>}
        {plan.cash_as_of && <><dt>Cash as of</dt><dd>{formatApiTimestamp(plan.cash_as_of)}</dd></>}
      </dl>
      {plan.price_source && /^https:\/\//i.test(plan.price_source) && <a href={plan.price_source} target="_blank" rel="noreferrer" className="underline">Price source</a>}
      {(row?.sizing_reason ?? plan.reason) && <p className={styles.subtitle}>{row?.sizing_reason ?? plan.reason}</p>}
    </details>}
    {(!row?.score_details || onSave) && <div className="my-4 overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr>
      <th scope="col">Scorecard</th>{row && <th scope="col">Score /100</th>}{!equalScores && <th scope="col">Assigned weight</th>}{row && !row.score_details && <th scope="col">Effective weight</th>}
    </tr></thead><tbody>{shown.map(id=>{
      const name = addition?.id===id ? addition.name : board ? cardLabel(board,id) : id;
      return <tr key={id} className="border-b border-[var(--metric-line)]"><th scope="row" className="py-3 pr-2 font-medium">{name}</th>
        {row && <td>{format(scores[id])}</td>}{!equalScores && <td>{ids.includes(id) && onSave ? <span className="inline-flex items-center gap-1"><button type="button" aria-label={"Decrease "+name+" weight"} disabled={refreshing} onClick={()=>edit(id,String(Math.max(0,(Math.round(Number(values[id])*100)-100)/100)))}><ChevronLeft size={16}/></button><input aria-label={name} type="number" min="0" max="100" step="0.01"
          disabled={refreshing} value={values[id]} className="w-20 rounded-md border border-[var(--metric-line)] bg-[var(--metric-tile)] p-2 text-right"
          onChange={e=>edit(id,e.target.value)}/><button type="button" aria-label={"Increase "+name+" weight"} disabled={refreshing} onClick={()=>edit(id,String(Math.min(100,(Math.round(Number(values[id])*100)+100)/100)))}><ChevronRight size={16}/></button></span> : format(weights?.[id])} %</td>}
        {row && !row.score_details && <td>{scores[id]==null ? "Excluded" : equalScores ? format(100/covered.length)+"%"
          : !valid || assigned[id]==null ? "Unavailable" : assessedWeight===0 ? "Excluded" : format(100*assigned[id]/assessedWeight)+"%"}</td>}</tr>;
    })}</tbody></table></div>}
    {equalScores && row?.final != null && <p aria-label="Score calculation" className={styles.subtitle}>({covered.map(format).join(" + ")}) ÷ {covered.length} = {format(row.final)}</p>}
    {!equalScores && row && !row.score_details && row.final!=null && weights && <p aria-label="Last refreshed calculation" className={styles.subtitle}>({Object.entries(scores).filter(([k,s])=>s!=null && weights[k]>0).map(([k,s])=>format(s)+" × "+format(weights[k])).join(" + ")}) ÷ {format(row.available_weight)} = {format(row.final)}</p>}
  </CredxPopup>;
}
