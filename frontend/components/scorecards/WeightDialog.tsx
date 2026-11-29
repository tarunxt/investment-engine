"use client";
import { useRef, useState } from "react";
import { CheckCircle2, ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { CredxPopup } from "@/components/BasketMetricPopup";
import styles from "@/components/BasketMetricPopup.module.css";
import { cardLabel, initialPercentages, type Board, type Intro } from "@/lib/scorecardBoard";
import type { FinalRow } from "@/lib/independentScorecards";

const format = (value: number | null | undefined) => value == null ? "Unavailable" : value.toLocaleString("en-IN",{maximumFractionDigits:5});
export type WeightReceipt = {message:string; finalId?:number;version?:number};

export function WeightDialog({board, addition, row, weights, onCancel, onSave, basketState, retryBasket}: {
  board?:Board|null; addition?:Intro; row?:FinalRow; weights?:Record<string,number>; onCancel:()=>void;
  onSave?:(weights:Record<string,number>,version:number)=>Promise<WeightReceipt>;
  basketState?:{finalId?:number; ready:boolean; error?:string}; retryBasket?:()=>void;
}) {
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
  const shown = [...new Set([...ids,...Object.keys(scores)])];
  function edit(id:string,value:string) {
    setValues(current=>({...current,[id]:value}));setReceipt(null);setError("");
  }
  const close = () => {if (!submitting.current) onCancel();};
  async function apply() {
    if(submitting.current || !onSave || !valid || points!==10000) return;
    submitting.current=true; setBusy(true); setError(""); setReceipt(null);
    try {
      const result = await onSave(Object.fromEntries(ids.map(id=>[id,Number(values[id])])),version.current);
      if(result.version!=null) version.current=result.version;
      setBaseline({...values}); setReceipt(result);
    } catch(err) {setError(err instanceof Error ? err.message : String(err));}
    finally {submitting.current=false; setBusy(false);}
  }
  return <CredxPopup title={row ? "Current Workflow final score" : "Assign Weightages"} eyebrow={row ? row.listing+" / Workflow" : "OG Strategy / Scorecards"}
    onClose={close} footerNote={board && onSave ? "Weights apply to every listing in this strategy." : "Saved workflow calculation"}
    footer={<button type="button" className={styles.button} disabled={busy} onClick={close}>{dirty ? "Cancel" : "Done"}</button>}>
    {row && <div className={styles.hero}><p className={styles.label}>{row.status} score</p><p className={styles.value}>{format(row.final)} <small>/ 100</small></p>
      <p className={styles.subtitle}>Assessed scorecards carry {format(row.available_weight)}% of the assigned weight.</p></div>}
    <div className="my-4 overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr>
      <th scope="col">Scorecard</th>{row && <th scope="col">Score /100</th>}<th scope="col">Assigned weight</th>{row && <th scope="col">Effective weight</th>}
    </tr></thead><tbody>{shown.map(id=>{
      const name = addition?.id===id ? addition.name : board ? cardLabel(board,id) : id;
      return <tr key={id} className="border-b border-[var(--metric-line)]"><th scope="row" className="py-3 pr-2 font-medium">{name}</th>
        {row && <td>{format(scores[id])}</td>}<td>{ids.includes(id) && onSave ? <span className="inline-flex items-center gap-1"><button type="button" aria-label={"Decrease "+name+" weight"} disabled={busy} onClick={()=>edit(id,String(Math.max(0,(Math.round(Number(values[id])*100)-100)/100)))}><ChevronLeft size={16}/></button><input aria-label={name} type="number" min="0" max="100" step="0.01"
          disabled={busy} value={values[id]} className="w-20 rounded-md border border-[var(--metric-line)] bg-[var(--metric-tile)] p-2 text-right"
          onChange={e=>edit(id,e.target.value)}/><button type="button" aria-label={"Increase "+name+" weight"} disabled={busy} onClick={()=>edit(id,String(Math.min(100,(Math.round(Number(values[id])*100)+100)/100)))}><ChevronRight size={16}/></button></span> : format(weights?.[id])} %</td>
        {row && <td>{scores[id]==null || !row.available_weight ? "Excluded" : weights?.[id] == null ? "Unavailable" : format(100*weights[id]/row.available_weight)+"%"}</td>}</tr>;
    })}</tbody></table></div>
    {row && row.final!=null && weights && <p className={styles.subtitle}>({Object.entries(scores).filter(([k,s])=>s!=null && weights[k]>0).map(([k,s])=>format(s)+" × "+format(weights[k])).join(" + ")}) ÷ {format(row.available_weight)} = {format(row.final)}</p>}
    {onSave && board && <div className="mt-4 flex flex-wrap items-center justify-between gap-2"><strong>Total {(points/100).toFixed(2)} / 100%</strong>
      {dirty && <button type="button" className={styles.button} disabled={busy||!valid||points!==10000} onClick={apply}>
        <RefreshCw size={16} className={busy ? "animate-spin" : ""}/>{busy?"Refreshing…":addition?"Add to Stage 3":"Refresh scores and basket"}</button>}</div>}
    {dirty && points!==10000 && <p className={styles.subtitle}>{points<10000?"Assign":"Remove"} {format(Math.abs(10000-points)/100)}% to refresh.</p>}
    {error && <p role="alert" className={styles.warning}>{error}</p>}
    {receipt && <p role={basketState?.error ? "alert" : "status"} className={styles.notice}>{complete ? <><CheckCircle2 className="mr-2 inline text-emerald-700" size={18}/>{receipt.message}</> :
      basketState?.error ? <>{basketState.error} <button type="button" className="underline" onClick={retryBasket}>Retry basket refresh</button></> : "Refreshing basket calculations…"}</p>}
  </CredxPopup>;
}
