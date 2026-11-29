"use client";
import {useEffect, useState} from "react";
import {apiService} from "@/services/api";
import {boardApi, cardLabel, type Board} from "@/lib/scorecardBoard";
import type {FinalRow} from "@/lib/independentScorecards";

export type ProfilePreview = {finalId:number; name:string; rows:FinalRow[]};
type Props = {board:Board; finalId:number; saved?:string|null; onPreview:(preview:ProfilePreview|null)=>void;
  onPending:(pending:boolean)=>void; onApply:(weights:Record<string,number>,version:number,profile:string)=>Promise<unknown>};

export function InvestorProfile({board,finalId,saved,onPreview,onPending,onApply}:Props) {
  const [risk,setRisk]=useState(saved?.split(" / ")[0] ?? "");
  const [horizon,setHorizon]=useState(saved?.split(" / ")[1] ?? "");
  const [ready,setReady]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [retry,setRetry]=useState(0);
  const presets=board.investor_presets ?? {};
  const name=risk+" / "+horizon;
  const weights=presets[name];
  const dirty=Boolean(weights && name!==saved);
  useEffect(()=>{
    let active=true;
    setReady(""); setError(""); onPreview(null); onPending(dirty);
    if(dirty) {
      boardApi(apiService).preview(finalId,name).then(result=>{
        if(active){onPreview({finalId,name,rows:result.rows});setReady(name);}
      }).catch(reason=>{if(active)setError(String(reason));});
    }
    return ()=>{active=false;};
  },[finalId,name,dirty,onPending,onPreview,retry,risk,horizon]);
  const ids=Object.keys(presets);
  const options=(label:string,values:string[],selected:string,select:(v:string)=>void)=><fieldset className="mt-3">
    <legend className="text-xs font-semibold text-slate-600">{label}</legend>
    <div className="mt-1 flex flex-wrap gap-1">{values.map(value=><button key={value} type="button" aria-pressed={selected===value}
      disabled={busy} onClick={()=>{if(value!==selected){onPending(true);select(value);}}} className={"rounded-md border px-2 py-1 text-sm "+(selected===value?"border-teal-800 bg-teal-800 text-white":"border-slate-300 bg-white text-slate-800")}>{value}</button>)}</div></fieldset>;
  async function apply(){
    if(!weights || ready!==name || busy)return;
    setBusy(true);setError("");
    try{await onApply({...Object.fromEntries(board.enabled.map(k=>[k,0])),...weights},board.version,name);}
    catch(reason){setError(String(reason));}
    finally{setBusy(false);}
  }
  return <section aria-label="Investor profile" className="my-3 rounded-xl border border-slate-200 bg-white p-4">
    <h3 className="font-semibold">Investor profile</h3>
    <div className="grid gap-4 md:grid-cols-2"><div>
      {options("Risk appetite",[...new Set(ids.map(id=>id.split(" / ")[0]))],risk,setRisk)}
      {options("Holding horizon",[...new Set(ids.map(id=>id.split(" / ")[1]))],horizon,setHorizon)}
      {["6–12 months",">1 year"].includes(horizon) && <p className="mt-2 text-xs">Entry assessment for this holding horizon.</p>}
    </div><div className="mt-2 border-slate-200 md:border-l md:pl-4">
      <table className="w-full text-sm"><thead><tr><th className="text-left">Scorecard</th><th className="text-right">Weight</th></tr></thead>
      <tbody>{Object.keys(weights ?? Object.values(presets)[0] ?? {}).map(id=><tr key={id}><td>{cardLabel(board,id)}</td><td className="text-right">{weights ? weights[id]+"%" : "—"}</td></tr>)}</tbody></table>
      {weights && <p className="text-right text-sm font-semibold">Total 100%</p>}</div></div>
    {!weights && <p className="mt-2 text-sm">Choose a risk appetite and a holding horizon.</p>}
    {dirty && <div className="mt-2 flex items-center gap-3 text-sm">
      <span role="status">{busy?"Saving profile…":ready===name?"Preview from saved scorecards":error?"Preview unavailable":"Calculating preview…"}</span>
      <button type="button" className="rounded-md border px-3 py-1" disabled={ready!==name || busy} onClick={apply}>Apply profile</button>
      <button type="button" disabled={busy} onClick={()=>{setRisk(saved?.split(" / ")[0]??"");setHorizon(saved?.split(" / ")[1]??"");}}>Cancel</button>
    </div>}
    {error && <p role="alert" className="text-sm text-red-700">{error} <button type="button" onClick={()=>setRetry(v=>v+1)}>Retry</button></p>}
  </section>;
}
