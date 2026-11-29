"use client";
import {useEffect, useState} from "react";
import {apiService} from "@/services/api";
import {boardApi, boardChanged, cardLabel, type Board} from "@/lib/scorecardBoard";
import type {FinalRow} from "@/lib/independentScorecards";

export type ProfilePreview = {finalId:number; name:string; weights:Record<string,number>; rows:FinalRow[]};
type Props = {board:Board; finalId:number; saved?:string|null; onPreview:(preview:ProfilePreview|null)=>void;
  onPending:(pending:boolean)=>void; onApply:(weights:Record<string,number>,version:number,profile:string)=>Promise<unknown>};

export function InvestorProfile({board,finalId,saved,onPreview,onPending,onApply}:Props) {
  const customPrefix = "Custom / ";
  const [risk,setRisk]=useState(saved?.split(" / ")[0] ?? "");
  const [horizon,setHorizon]=useState(saved?.split(" / ").slice(1).join(" / ") ?? "");
  const [editing,setEditing]=useState(false);
  const [packageName,setPackageName]=useState("");
  const [draft,setDraft]=useState<Record<string,string>>({});
  const [updatedBoard,setUpdatedBoard]=useState<Board|null>(null);
  const current = updatedBoard && updatedBoard.version > board.version ? updatedBoard : board;
  const [ready,setReady]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [retry,setRetry]=useState(0);
  const presets=board.investor_presets ?? {};
  const name=risk+" / "+horizon;
  const packages=current.saved_profiles ?? {};
  const weights=editing ? undefined : risk==="Custom" ? packages[name] : presets[name];
  const cards=Object.keys(Object.values(presets)[0] ?? {});
  const total=cards.reduce((sum,id)=>sum+Math.round(Number(draft[id])*100),0)/100;
  const valid=cards.length===5 && total===100 && cards.every(id=>/^\d+(?:\.\d{1,2})?$/.test(draft[id] ?? "") && Number(draft[id])<=100);
  function reset(){
    setEditing(false);setRisk(saved?.split(" / ")[0] ?? "");setHorizon(saved?.split(" / ").slice(1).join(" / ") ?? "");
  }
  function editPackage(){
    const initial=weights ?? current.weights;
    setDraft(Object.fromEntries(cards.map(id=>[id,String(initial[id] ?? 0)])));
    setPackageName("");setError("");setEditing(true);onPending(true);
  }
  async function savePackage(){
    if(!valid || !packageName.trim() || busy)return;
    setBusy(true);setError("");
    try{
      const label=packageName.trim();
      const next=await boardApi(apiService).savePackage(current.version,label,Object.fromEntries(cards.map(id=>[id,Number(draft[id])])));
      setUpdatedBoard(next);setRisk("Custom");setHorizon(label);setEditing(false);
      window.dispatchEvent(new Event(boardChanged));
    }catch(reason){setError(String(reason));}finally{setBusy(false);}
  }
  const dirty=Boolean(weights && name!==saved);
  useEffect(()=>{
    let active=true;
    setReady(""); setError(""); onPreview(null); onPending(dirty || editing);
    if(dirty && weights) {
      boardApi(apiService).preview(finalId,name).then(result=>{
        if(active){onPreview({finalId,name,weights,rows:result.rows});setReady(name);}
      }).catch(reason=>{if(active)setError(String(reason));});
    }
    return ()=>{active=false;};
  },[finalId,name,dirty,onPending,onPreview,retry,risk,horizon,editing,weights]);
  const ids=Object.keys(presets);
  const options=(label:string,values:string[],selected:string,select:(v:string)=>void)=><fieldset className="mt-3">
    <legend className="text-xs font-semibold text-slate-600">{label}</legend>
    <div className="mt-1 flex flex-wrap gap-1">{values.map(value=><button key={value} type="button" aria-pressed={selected===value}
      disabled={busy} onClick={()=>{if(value!==selected){onPending(true);select(value);}}} className={"rounded-md border px-2 py-1 text-sm "+(selected===value?"border-teal-800 bg-teal-800 text-white":"border-slate-300 bg-white text-slate-800")}>{value}</button>)}</div></fieldset>;
  async function apply(){
    if(!weights || ready!==name || busy)return;
    setBusy(true);setError("");
    try{await onApply({...Object.fromEntries(current.enabled.map(k=>[k,0])),...weights},current.version,name);}
    catch(reason){setError(String(reason));}
    finally{setBusy(false);}
  }
  return <section aria-label="Investor profile" className="my-3 rounded-xl border border-slate-200 bg-white p-4">
    <h3 className="font-semibold">Investor profile</h3>
    <div className="grid gap-4 md:grid-cols-2"><div>
      {options("Risk appetite",[...new Set(ids.map(id=>id.split(" / ")[0]))],editing?"":risk,v=>{setEditing(false);if(risk==="Custom")setHorizon("");setRisk(v)})}
      {options("Holding horizon",[...new Set(ids.map(id=>id.split(" / ")[1]))],editing || risk==="Custom"?"":horizon,v=>{setEditing(false);if(risk==="Custom")setRisk("");setHorizon(v)})}
      <button type="button" disabled={busy} aria-pressed={editing} className="mt-3 rounded-md border px-3 py-1 text-sm" onClick={editPackage}>Custom</button>
      {Object.keys(packages).length>0 && options("Saved",Object.keys(packages).map(key=>key.slice(customPrefix.length)),risk==="Custom"&&!editing?horizon:"",label=>{setEditing(false);setRisk("Custom");setHorizon(label)})}
      {["6–12 months",">1 year"].includes(horizon) && <p className="mt-2 text-xs">Entry assessment for this holding horizon.</p>}
    </div><div className="mt-2 border-slate-200 md:border-l md:pl-4">
      <table className="w-full text-sm"><thead><tr><th className="text-left">Scorecard</th><th className="text-right">Weight</th></tr></thead>
      <tbody>{cards.map(id=><tr key={id}><td>{cardLabel(board,id)}</td><td className="text-right">{editing ? <input aria-label={cardLabel(board,id)+" weight (%)"} type="number" min="0" max="100" step="0.01" disabled={busy} value={draft[id] ?? ""} onChange={e=>setDraft({...draft,[id]:e.target.value})} className="w-20 rounded border px-2 text-right"/> : weights ? weights[id]+"%" : "—"}</td></tr>)}</tbody></table>
      {weights && <p className="text-right text-sm font-semibold">Total 100%</p>}</div></div>
    {editing && <div className="mt-3 flex flex-wrap items-center gap-2">
      <label>Package name <input className="rounded border px-2" value={packageName} maxLength={80} disabled={busy} onChange={e=>setPackageName(e.target.value)}/></label>
      <span>Total {Number.isFinite(total)?total:0}% / 100%</span>
      <button type="button" disabled={busy||!valid||!packageName.trim()} onClick={savePackage}>Save package</button>
      <button type="button" disabled={busy} onClick={reset}>Cancel</button></div>}
    {!weights && !editing && <p className="mt-2 text-sm">Choose a risk appetite and a holding horizon.</p>}
    {dirty && <div className="mt-2 flex items-center gap-3 text-sm">
      <span role="status">{busy?"Saving profile…":ready===name?"Preview from saved scorecards":error?"Preview unavailable":"Calculating preview…"}</span>
      <button type="button" className="rounded-md border px-3 py-1" disabled={ready!==name || busy} onClick={apply}>Apply profile</button>
      <button type="button" disabled={busy} onClick={reset}>Cancel</button>
    </div>}
    {error && <p role="alert" className="text-sm text-red-700">{error} <button type="button" onClick={editing ? savePackage : ()=>setRetry(v=>v+1)}>Retry</button></p>}
  </section>;
}
