"use client";
import {useEffect, useRef, useState, type ReactNode} from "react";
import {Button} from "@/components/ui/button";
import {cardLabel, type Board, type PackageEdit} from "@/lib/scorecardBoard";

const defaultRisk = "Moderately aggressive";
const defaultHorizon = "3–6 months";
const defaultName = defaultRisk+" / "+defaultHorizon;
const prefix = "Custom / ";
export const strategyRiskHorizonLabel = "Strategy Risk & Horizon";
type Props = {board:Board; finalId:number; saved?:string|null; autoApply?:boolean; showHeading?:boolean; collapsible?:boolean; weightHeading?:string;
  onPending?:(pending:boolean)=>void; onApply:(weights:Record<string,number>,version:number,profile:string,edit?:PackageEdit)=>Promise<unknown>};

export function StrategyRiskHorizonDisclosure({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <details className={`rounded-xl border border-slate-200 bg-white px-4 py-3 ${className}`}>
      <summary className="cursor-pointer rounded-sm font-semibold marker:text-slate-600 focus-visible:outline-2 focus-visible:outline-blue-600">
        {strategyRiskHorizonLabel}
      </summary>
      {children}
    </details>
  );
}

export function InvestorProfile({board,finalId,saved,onPending,onApply,autoApply=true,showHeading=true,collapsible=false,weightHeading="Weight"}:Props) {
  const presets=board.investor_presets ?? {};
  const packages=board.saved_profiles ?? {};
  const profiles={...presets,...packages};
  const name=board.investor_profile ?? (board.manual_weights ? "" : saved ?? defaultName);
  const weights=profiles[name] ?? board.weights;
  const [risk,horizon]=name.split(" / ");
  const owesBasketRefresh = finalId > 0 && Boolean(name && name !== saved);
  const cards=Array.from(new Set([...Object.keys(Object.values(presets)[0] ?? {}), ...board.enabled]));
  const risks = [...new Set(Object.keys(presets).map(id => id.split(" / ")[0]))];
  const horizons = [...new Set(Object.keys(presets).map(id => id.split(" / ")[1]))];
  const [editor,setEditor]=useState<{original?:string;label:string;values:Record<string,string>}|null>(null);
  const [deleting,setDeleting]=useState<string|null>(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const inFlight=useRef(false);
  const initialized=useRef<number|null>(null);
  const total=cards.reduce((sum,id)=>sum+Math.round(Number(editor?.values[id])*100),0)/100;
  const valid=editor && cards.length>0 && total===100 && editor.label.trim() && cards.every(id=>/^\d+(?:\.\d{1,2})?$/.test(editor.values[id] ?? "") && Number(editor.values[id])<=100);

  async function apply(next:string, values=profiles[next], edit?:PackageEdit){
    if(!values || !Object.keys(values).length || inFlight.current)return;
    inFlight.current=true;setBusy(true);setError("");onPending?.(true);
    try{
      await onApply({...Object.fromEntries(board.enabled.map(k=>[k,0])),...values},board.version,next,edit);
      setEditor(null);setDeleting(null);onPending?.(false);
    }catch(reason){setError(String(reason));onPending?.(Boolean(editor || owesBasketRefresh));}
    finally{inFlight.current=false;setBusy(false);}
  }
  useEffect(()=>{
    if(initialized.current===finalId || !profiles[name])return;
    initialized.current=finalId;
    if(autoApply && name && name!==saved)void apply(name);
    else onPending?.(false);
  },[finalId,name,saved,board.version,autoApply]);

  function edit(original?:string){
    const values=original ? packages[prefix+original] : weights;
    setEditor({original,label:original ?? "",values:Object.fromEntries(cards.map(k=>[k,String(values[k] ?? 0)]))});
    setDeleting(null);setError("");onPending?.(true);
  }
  function cancel(){setEditor(null);setDeleting(null);setError("");onPending?.(owesBasketRefresh);}
  const options=(label:string,values:string[],selected:string,select:(v:string)=>void)=><fieldset className="mt-3">
    <legend className="text-xs font-semibold text-slate-600">{label}</legend>
    <div className="mt-1 flex flex-wrap gap-1">{values.map(value=><button key={value} type="button" aria-pressed={selected===value}
      disabled={busy || !cards.length || Boolean(editor || deleting)} onClick={()=>select(value)} className={"rounded-md border px-2 py-1 text-sm "+(selected===value?"border-teal-800 bg-teal-800 text-white":"border-slate-300 bg-white text-slate-800")}>{value}</button>)}</div></fieldset>;
  const activeCustom=name.startsWith(prefix) ? name.slice(prefix.length) : "";
  const content = <>
    <div className="grid gap-4 md:grid-cols-2"><div>
      {options("Risk appetite",risks,risk,v=>{if(v!==risk)void apply(v+" / "+(activeCustom || !horizon?defaultHorizon:horizon));})}
      {options("Holding horizon",horizons,activeCustom?"":horizon,v=>{if(v!==horizon || activeCustom)void apply((activeCustom || !risk?defaultRisk:risk)+" / "+v);})}
      {!autoApply && finalId > 0 && name && name!==saved && <button type="button" disabled={busy} className="mt-2 rounded border px-3 py-1 text-sm" onClick={()=>void apply(name)}>Apply profile to saved final</button>}
      <section aria-label="Custom strategy presets" className="mt-4 border-t border-violet-200 pt-3">
        <button type="button" disabled={busy || !cards.length} className="rounded-lg bg-violet-700 px-4 py-1.5 text-sm font-semibold text-white" onClick={()=>edit()}>Custom</button>
        {Object.keys(packages).length>0 && options("Saved",Object.keys(packages).map(key=>key.slice(prefix.length)),activeCustom,label=>{if(label!==activeCustom)void apply(prefix+label);})}
        {activeCustom && !editor && !deleting && <div className="mt-2 flex gap-3 text-sm text-violet-800">
          <button type="button" disabled={busy} onClick={()=>edit(activeCustom)}>Rename / edit</button>
          <button type="button" disabled={busy} onClick={()=>setDeleting(activeCustom)}>Delete</button></div>}
        {deleting && <div className="mt-2 text-sm">Delete “{deleting}” and switch to {defaultName}?{" "}
          <button type="button" className="text-red-700 underline" disabled={busy} onClick={()=>apply(defaultName,presets[defaultName],{operation:"delete",original:deleting})}>Confirm delete</button>{" "}
          <button type="button" disabled={busy} onClick={cancel}>Cancel</button></div>}
      </section>
    </div><div className="mt-2 border-slate-200 md:border-l md:pl-4">
      <table className="w-full text-sm"><thead><tr><th className="text-left">Scorecard</th><th className="text-right">{weightHeading}</th></tr></thead>
      <tbody>{cards.map(id=><tr key={id}><td>{cardLabel(board,id)}</td><td className="text-right">{editor ? <input aria-label={cardLabel(board,id)+" weight (%)"} type="number" min="0" max="100" step="0.01" disabled={busy} value={editor.values[id]} onChange={e=>setEditor({...editor,values:{...editor.values,[id]:e.target.value}})} className="w-20 rounded border px-2 text-right"/> : (weights[id] ?? 0)+"%"}</td></tr>)}</tbody></table>
      <p className="text-right text-sm font-semibold">Total {editor?(Number.isFinite(total)?total:0):100}%</p></div></div>
    {editor && <div className="mt-3 flex flex-wrap items-center gap-2">
      <label>Package name <input className="rounded border px-2" value={editor.label} maxLength={80} disabled={busy} onChange={e=>setEditor({...editor,label:e.target.value})}/></label>
      <Button size="sm" className="rounded-md normal-case tracking-normal" disabled={busy||!valid} onClick={()=>apply(prefix+editor.label.trim(),Object.fromEntries(cards.map(k=>[k,Number(editor.values[k])])),editor.original?{operation:"update",original:editor.original}:{operation:"create"})}>Save package</Button>
      <Button size="sm" variant="outline" className="rounded-md normal-case tracking-normal" disabled={busy} onClick={cancel}>Cancel</Button></div>}
    {risks.length > 0 && <details className="mt-4 border-t pt-3 text-sm">
      <summary className="cursor-pointer font-medium text-indigo-800">View preset weight tables</summary>
      {risks.map(riskName => <div key={riskName} className="mt-3 overflow-x-auto" tabIndex={0} aria-label={riskName + " preset weights"}>
        <table className="w-full whitespace-nowrap text-left">
          <caption className="mb-1 text-left font-semibold">{riskName}</caption>
          <thead className="border-b"><tr><th scope="col" className="py-2 pr-3">Holding horizon</th>
            {cards.map(id => <th key={id} scope="col" className="px-2 text-right">{cardLabel(board,id)}</th>)}
          </tr></thead>
          <tbody>{horizons.map(period => <tr key={period} className="border-b last:border-0">
            <th scope="row" className="py-1.5 pr-3 font-normal">{period}</th>
            {cards.map(id => <td key={id} className="px-2 text-right">{presets[riskName+" / "+period]?.[id] ?? 0}%</td>)}
          </tr>)}</tbody>
        </table>
      </div>)}
    </details>}
    {busy && <p role="status">Saving profile and updating basket…</p>}
    {error && <p role="alert" className="text-sm text-red-700">{error} {!editor && !deleting && Boolean(name && name!==saved) && <button onClick={()=>apply(name)}>Retry</button>}</p>}
  </>;
  if (collapsible) return <StrategyRiskHorizonDisclosure className="my-3">{content}</StrategyRiskHorizonDisclosure>;
  return <section aria-label={strategyRiskHorizonLabel} className="my-3 rounded-xl border border-slate-200 bg-white p-4">
    {showHeading && <h3 className="font-semibold">{strategyRiskHorizonLabel}</h3>}
    {content}
  </section>;
}
