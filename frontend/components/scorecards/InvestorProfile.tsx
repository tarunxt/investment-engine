"use client";
import {useEffect, useRef, useState} from "react";
import {cardLabel, type Board, type PackageEdit} from "@/lib/scorecardBoard";

const defaultRisk = "Moderately aggressive";
const defaultHorizon = "3–6 months";
const defaultName = defaultRisk+" / "+defaultHorizon;
const prefix = "Custom / ";
export const strategyRiskHorizonLabel = "Strategy Risk & Horizon";
type Props = {board:Board; finalId:number; saved?:string|null; autoApply?:boolean; showHeading?:boolean;
  onPending?:(pending:boolean)=>void; onApply:(weights:Record<string,number>,version:number,profile:string,edit?:PackageEdit)=>Promise<unknown>};

export function InvestorProfile({board,finalId,saved,onPending,onApply,autoApply=true,showHeading=true}:Props) {
  const presets=board.investor_presets ?? {};
  const packages=board.saved_profiles ?? {};
  const profiles={...presets,...packages};
  const name=board.investor_profile ?? (board.manual_weights ? "" : saved ?? defaultName);
  const weights=profiles[name] ?? board.weights;
  const [risk,horizon]=name.split(" / ");
  const cards=Object.keys(Object.values(presets)[0] ?? {});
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
    }catch(reason){setError(String(reason));onPending?.(Boolean(editor || name && name!==saved));}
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
  function cancel(){setEditor(null);setDeleting(null);setError("");onPending?.(Boolean(name && name!==saved));}
  const options=(label:string,values:string[],selected:string,select:(v:string)=>void)=><fieldset className="mt-3">
    <legend className="text-xs font-semibold text-slate-600">{label}</legend>
    <div className="mt-1 flex flex-wrap gap-1">{values.map(value=><button key={value} type="button" aria-pressed={selected===value}
      disabled={busy || !cards.length || Boolean(editor || deleting)} onClick={()=>select(value)} className={"rounded-md border px-2 py-1 text-sm "+(selected===value?"border-teal-800 bg-teal-800 text-white":"border-slate-300 bg-white text-slate-800")}>{value}</button>)}</div></fieldset>;
  const ids=Object.keys(presets);
  const activeCustom=name.startsWith(prefix) ? name.slice(prefix.length) : "";
  return <section aria-label={strategyRiskHorizonLabel} className="my-3 rounded-xl border border-slate-200 bg-white p-4">
    {showHeading && <h3 className="font-semibold">{strategyRiskHorizonLabel}</h3>}
    <div className="grid gap-4 md:grid-cols-2"><div>
      {options("Risk appetite",[...new Set(ids.map(id=>id.split(" / ")[0]))],risk,v=>{if(v!==risk)void apply(v+" / "+(activeCustom || !horizon?defaultHorizon:horizon));})}
      {options("Holding horizon",[...new Set(ids.map(id=>id.split(" / ")[1]))],activeCustom?"":horizon,v=>{if(v!==horizon || activeCustom)void apply((activeCustom || !risk?defaultRisk:risk)+" / "+v);})}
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
      <table className="w-full text-sm"><thead><tr><th className="text-left">Scorecard</th><th className="text-right">Weight</th></tr></thead>
      <tbody>{(editor ? cards : Array.from(new Set([...(name ? cards : []), ...board.enabled]))).map(id=><tr key={id}><td>{cardLabel(board,id)}</td><td className="text-right">{editor ? <input aria-label={cardLabel(board,id)+" weight (%)"} type="number" min="0" max="100" step="0.01" disabled={busy} value={editor.values[id]} onChange={e=>setEditor({...editor,values:{...editor.values,[id]:e.target.value}})} className="w-20 rounded border px-2 text-right"/> : (weights[id] ?? 0)+"%"}</td></tr>)}</tbody></table>
      <p className="text-right text-sm font-semibold">Total {editor?(Number.isFinite(total)?total:0):100}%</p></div></div>
    {editor && <div className="mt-3 flex flex-wrap items-center gap-2">
      <label>Package name <input className="rounded border px-2" value={editor.label} maxLength={80} disabled={busy} onChange={e=>setEditor({...editor,label:e.target.value})}/></label>
      <button type="button" disabled={busy||!valid} onClick={()=>apply(prefix+editor.label.trim(),Object.fromEntries(cards.map(k=>[k,Number(editor.values[k])])),editor.original?{operation:"update",original:editor.original}:{operation:"create"})}>Save package</button>
      <button type="button" disabled={busy} onClick={cancel}>Cancel</button></div>}
    {busy && <p role="status">Saving profile and updating basket…</p>}
    {error && <p role="alert" className="text-sm text-red-700">{error} {!editor && !deleting && Boolean(name && name!==saved) && <button onClick={()=>apply(name)}>Retry</button>}</p>}
  </section>;
}
