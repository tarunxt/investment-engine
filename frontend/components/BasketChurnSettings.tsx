"use client";

import { useEffect, useState } from "react";
import { Settings2 } from "lucide-react";
import { apiService } from "@/services/api";
import { URLs } from "@/lib/urls";
import { CredxPopup } from "./BasketMetricPopup";
import type { ChurnPolicyValues, ChurnRow, Review } from "./BasketAntiChurning";

type Market = "india" | "indmoney_us";
type SettingsRecord = { revision: number; values: ChurnPolicyValues; defaults: ChurnPolicyValues };
type Side = "entry" | "exit";
type Field = { key: keyof ChurnPolicyValues; title: string; unit: string; min: number; max: number; step: number; percent?: boolean };
const fields: Field[] = [
  {key:"protection_sessions", title:"FIFO minimum holding period", unit:"completed sessions", min:1, max:30, step:1},
  {key:"reentry_sessions", title:"Recent-sale re-entry protection", unit:"completed sessions", min:1, max:30, step:1},
  {key:"decline_points", title:"Score deterioration", unit:"score points", min:0.1, max:100, step:0.1},
  {key:"confirmation_sessions", title:"Signal persistence", unit:"completed sessions", min:1, max:10, step:1},
  {key:"retention_buffer", title:"Retention ranking buffer", unit:"extra ranks", min:0, max:100, step:1},
  {key:"replacement_points", title:"Replacement review advantage", unit:"score points", min:0.1, max:100, step:0.1},
  {key:"weight_tolerance", title:"Minimum meaningful weight adjustment", unit:"%", min:0.1, max:10, step:0.1, percent:true},
  {key:"weekly_sell_fraction", title:"Weekly sell budget", unit:"% of assets", min:0.1, max:100, step:0.1, percent:true},
  {key:"cash_reserve_fraction", title:"Minimum cash reserve", unit:"% of assets", min:0, max:100, step:0.1, percent:true},
];
type Gate = { label: string; codes: string[]; applies?: (row: ChurnRow) => boolean; unknown?: (row: ChurnRow) => boolean };
const held = (r: ChurnRow) => Number(r.holding_quantity) > 0;
const notHeld = (r: ChurnRow) => !held(r);
const common: Gate[] = [
  {label:"Data validation and reconciliation",codes:["data","cross_venue"]},
  {label:"Verified exchange calendar",codes:["calendar"],unknown:r=>!r.calendar_session},
  {label:"Fresh threat assessment",codes:["threat"],unknown:r=>!r.checks.threat},
];
const gates: Record<Side, Gate[]> = {
  entry: [...common,
    {label:"Eligible Stage 4 Buy New / Add More signal",codes:["stage4_entry"]},
    {label:"Recent-sale re-entry protection",codes:["reentry","reentry_unknown"]},
    {label:"Entry ranking",codes:["rank"],applies:notHeld},
    {label:"Verified buy setup",codes:["setup"]},
    {label:"Open purchase lots",codes:["lots"],applies:held},
    {label:"New stock capacity",codes:["capacity"],applies:notHeld},
    {label:"Cash reserve",codes:["cash"]},
    {label:"Verified price and meaningful position capacity",codes:["weight"]},
  ],
  exit: [...common,
    {label:"Eligible Stage 4 Trim / Sell All signal",codes:["stage4_exit"]},
    {label:"Original thesis invalidation",codes:["thesis"]},
    {label:"Open purchase lots",codes:["lots"]},
    {label:"FIFO minimum holding period",codes:["fifo"],unknown:r=>r.mature_fifo_quantity == null},
    {label:"Comparable purchase and current scores",codes:["comparable"],unknown:r=>!r.checks.decline || r.checks.decline==="Unavailable"},
    {label:"Score deterioration",codes:["decline"],unknown:r=>!r.checks.decline || r.checks.decline==="Unavailable" || r.checks.decline.startsWith("Not comparable")},
    {label:"Signal persistence",codes:["persistence"],unknown:r=>!r.checks.persistence || r.checks.persistence==="Unavailable"},
    {label:"Weekly sell budget",codes:["turnover"]},
  ],
};
type Outcome = "Passed" | "Failed" | "Unknown" | "N/A";
function status(gate: Gate, row: ChurnRow, side: Side): Outcome {
  if (gate.applies && !gate.applies(row)) return "N/A";
  const list = side==="entry" ? row.entry_blockers : row.exit_blockers;
  if (list?.some(b=>gate.codes.includes(b.code))) return "Failed";
  if (!list || gate.unknown?.(row)) return "Unknown";
  return "Passed";
}
function color(value: Outcome) {
  return value==="Passed" ? "text-emerald-700 bg-emerald-50" : value==="Failed" ? "text-red-700 bg-red-50" :
    value==="Unknown" ? "text-amber-800 bg-amber-50" : "text-slate-500 bg-slate-100";
}
const blank = (values: ChurnPolicyValues) => Object.fromEntries(fields.map(f=>[f.key, String(Number((values[f.key]*(f.percent?100:1)).toFixed(8)))])) as Record<keyof ChurnPolicyValues,string>;
function parse(draft: Record<keyof ChurnPolicyValues,string>) {
  const values = {} as ChurnPolicyValues;
  for (const f of fields) {
    const n = Number(draft[f.key]);
    if (!draft[f.key].trim() || !Number.isFinite(n) || n < f.min || n > f.max || (f.step===1 && !Number.isInteger(n))) return null;
    values[f.key] = f.percent ? Number((n / 100).toFixed(8)) : n;
  }
  return values;
}

export function BasketChurnSettings(props: {
  portfolio: Market; review?: Review; loading: boolean; reviewError?: string;
  onRefresh: () => void; onSaved: () => void;
  sizingReasons: ReadonlyMap<string,string>; sized: ReadonlyMap<string,{action:string;units:number}>;
  cashTarget: number; maximumStocks: number; maxWeight: number; selectableCount: number;
  disabled?: boolean;
}) {
  const [open,setOpen] = useState(false);
  return <>
    <button type="button" aria-haspopup="dialog" aria-expanded={open} disabled={props.disabled}
      className="ml-2 inline-flex items-center gap-1 rounded-md border border-violet-300 bg-white px-3 py-1.5 text-xs font-semibold text-violet-800 hover:bg-violet-100 disabled:opacity-50"
      onClick={()=>setOpen(true)}><Settings2 size={15} aria-hidden="true"/> Blockers &amp; Settings</button>
    {open && <PolicyPopup {...props} onClose={()=>setOpen(false)}/>}
  </>;
}
function PolicyPopup({portfolio,review,loading,reviewError,onRefresh,onSaved,onClose,sizingReasons,sized,cashTarget,maximumStocks,maxWeight,selectableCount}: Parameters<typeof BasketChurnSettings>[0]&{onClose:()=>void}) {
  const [saved,setSaved] = useState<SettingsRecord>();
  const [draft,setDraft] = useState<Record<keyof ChurnPolicyValues,string>>();
  const [error,setError] = useState<string>();
  const [pending,setPending] = useState(false);
  const [reload,setReload] = useState(0);
  const [side,setSide] = useState<Side>("exit");
  const [listing,setListing] = useState("");
  const [notice,setNotice] = useState("");
  const path = URLs.runs.create()+"/scorecards/"+portfolio+"/anti-churning/settings";
  useEffect(()=>{
    const controller = new AbortController();
    apiService.get<SettingsRecord>(path,{signal:controller.signal}).then(value=>{
      if (!controller.signal.aborted) {setSaved(value);setDraft(blank(value.values));setError(undefined);}
    }).catch(e=>{if (!controller.signal.aborted) setError(e instanceof Error?e.message:"Settings unavailable");});
    return ()=>controller.abort();
  },[path,reload]);
  const values = draft && parse(draft);
  const changed = Boolean(saved && values && fields.some(f=>values[f.key]!==saved.values[f.key]));
  const revisionMatches = Boolean(saved && review && (review.policy_revision ?? 0) === saved.revision);
  const rows = Object.entries(review?.rows ?? {}).filter(([,r])=>side==="entry" || held(r)).sort(([a],[b])=>a.localeCompare(b));
  const selected = listing && rows.find(([key])=>key===listing);
  const subset = selected ? [selected] : rows;
  const details = selected ? selected[1] : undefined;
  const knownCodes = new Set(gates[side].flatMap(g=>g.codes));
  const extraCodes = [...new Set(subset.flatMap(([,row])=>(side==="entry"?row.entry_blockers:row.exit_blockers)?.map(b=>b.code)??[]))].filter(code=>!knownCodes.has(code));
  const allGates = [...gates[side], ...extraCodes.map(code=>({label:code.replaceAll("_"," "),codes:[code]}))];
  async function save(){
    if (!saved || !values || !changed || pending) return;
    setPending(true);setError(undefined);setNotice("");
    try {
      const result = await apiService.put<SettingsRecord>(path,{revision:saved.revision,values});
      setSaved(result);setDraft(blank(result.values));setNotice("Settings saved. Rechecking the basket against the new policy.");
      onSaved();
    } catch(e) {setError(e instanceof Error?e.message:"Settings could not be saved");}
    finally {setPending(false);}
  }
  const footer = <div className="flex flex-wrap items-center justify-end gap-2">
    <button type="button" disabled={!saved||pending} className="rounded border px-3 py-2 text-sm disabled:opacity-50" onClick={()=>{if(saved)setDraft(blank(saved.defaults));}}>Reset fields to defaults</button>
    <button type="button" disabled={pending} className="rounded border px-3 py-2 text-sm disabled:opacity-50" onClick={onClose}>Close</button>
    <button type="button" disabled={!changed||!values||pending} className="rounded bg-violet-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-40" onClick={()=>void save()}>{pending?"Saving…":"Save & recalculate"}</button>
  </div>;
  return <CredxPopup wide title="Anti-Churning Blockers & Settings" eyebrow={portfolio==="india"?"Zerodha India":"INDmoney US"} onClose={()=>{if(!pending)onClose();}}
    footer={footer} footerNote="Saving changes the guard policy for this market only. No order is submitted.">
    <div className="space-y-5 text-sm text-slate-800">
      <section className="rounded-lg border border-slate-200 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-bold text-slate-900">Verified blockers</h3>
          <button type="button" className="rounded border px-2 py-1 text-xs font-semibold" disabled={loading||pending} onClick={()=>{setReload(n=>n+1);onRefresh();}}>Refresh review</button>
        </div>
        <p role="status" className="mt-1 text-xs text-slate-600">{loading?"Rechecking verified evidence…":reviewError?reviewError:!review?"Review unavailable":!revisionMatches?"Displayed review has not yet been verified against the current saved settings.":`Final #${review.final_id} · checked ${new Date(review.checked_at).toLocaleString()} · ${selectableCount} selectable trades`}</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <label>Direction <select className="ml-1 rounded border px-2 py-1" value={side} onChange={e=>{setSide(e.target.value as Side);setListing("");}}><option value="entry">Buy / Add more</option><option value="exit">Sell / Trim</option></select></label>
          <label>Listing <select className="ml-1 rounded border px-2 py-1" value={listing} onChange={e=>setListing(e.target.value)}><option value="">All ({rows.length})</option>{rows.map(([key])=><option key={key}>{key}</option>)}</select></label>
        </div>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead><tr className="border-b bg-slate-50"><th className="p-2">Check</th><th className="p-2 text-emerald-700">Passed</th><th className="p-2 text-red-700">Failed</th><th className="p-2">Unknown / N/A</th>{details&&<th className="p-2">Evidence</th>}</tr></thead>
            <tbody>{allGates.map(g=>{
              const tally:Record<Outcome,number>={Passed:0,Failed:0,Unknown:0,"N/A":0};
              for(const [,row] of subset) tally[revisionMatches?status(g,row,side):"Unknown"]++;
              const blockers = details && (side==="entry"?details.entry_blockers:details.exit_blockers)?.filter(b=>g.codes.includes(b.code)).map(b=>b.reason);
              return <tr key={g.label} className="border-b border-slate-100"><th className="p-2 font-medium">{g.label}</th><td className="p-2"><span className={"rounded px-2 py-1 "+color("Passed")}>{tally.Passed}</span></td><td className="p-2"><span className={"rounded px-2 py-1 "+color("Failed")}>{tally.Failed}</span></td><td className="p-2">{tally.Unknown} / {tally["N/A"]}</td>{details&&<td className="p-2">{blockers?.join(" · ") || (revisionMatches?status(g,details,side):"Review pending")}</td>}</tr>;
            })}</tbody>
          </table>
        </div>
        {!subset.length&&<p className="mt-2 text-xs text-amber-800">No verified rows available for this direction.</p>}
        {details&&selected&&<div className="mt-3 space-y-1 rounded border bg-slate-50 p-3 text-xs">
          <strong>{selected[0]} · {details.decision}</strong><p>{details.reason}</p>
          {details.fifo_lots?.map(lot=><p key={lot.purchase_date+":"+lot.quantity}>Purchase {lot.purchase_date} · {lot.quantity} shares · {lot.completed_sessions??"Unknown"} sessions completed · {lot.remaining_sessions??"Unknown"} remaining{lot.projected_expiry?" · after close "+lot.projected_expiry:""}</p>)}
          {details.reentry_remaining_sessions!=null&&<p>Re-entry: {details.reentry_remaining_sessions} sessions remaining{details.reentry_projected_expiry?" · after close "+details.reentry_projected_expiry:""}</p>}
          <p>Score change: {details.checks.decline} · Persistence: {details.checks.persistence}</p>
          <p>Replacement review: {details.checks.replacement}</p>
          <p>Final sizing: {sized.has(selected[0])?`${sized.get(selected[0])?.action} · ${sized.get(selected[0])?.units} units`:sizingReasons.get(selected[0])??"No executable quantity"}</p>
        </div>}
        <p className="mt-2 text-xs text-slate-600">Counts are directional checks, not executable orders. Missing/unverified evidence cannot be overridden. Final order checks and broker sizing still apply.</p>
      </section>
      <section className="rounded-lg border border-violet-200 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-bold text-slate-900">Editable policy thresholds</h3>{saved&&<span className="text-xs text-violet-700">Saved revision {saved.revision||"default"}</span>}</div>
        <p className="mt-1 text-xs text-slate-600">Changes apply to future basket reviews and server validation in this market; the other market is unaffected. Lowering protections can increase turnover. Unsaved edits do not change the review above.</p>
        {draft&&saved?<div className="mt-3 grid gap-2 sm:grid-cols-2">
          {fields.map(f=><label key={f.key} className="grid gap-1 rounded-md border border-slate-200 p-2"><span className="font-medium">{f.title}</span>
            <div className="flex items-center gap-2"><input className="w-24 rounded border bg-white px-2 py-1.5" type="number" min={f.min} max={f.max} step={f.step} disabled={pending} value={draft[f.key]} onChange={e=>setDraft({...draft,[f.key]:e.target.value})}/><span className="text-xs text-slate-600">{f.unit}</span></div>
            <span className="text-xs text-slate-500">Saved: {blank(saved.values)[f.key]} · Default: {blank(saved.defaults)[f.key]} · Range {f.min}–{f.max}</span>
          </label>)}
        </div>:<p className="mt-2" role="status">{error?"Settings unavailable":"Loading saved settings…"}</p>}
        {draft&&!values&&<p role="alert" className="mt-2 text-red-700">Enter valid values within all displayed ranges.</p>}
        <div className="mt-3 rounded border bg-slate-50 p-2 text-xs">
          <p>Basket portfolio limits: maximum {maximumStocks} stocks · {maxWeight}% maximum target weight · {cashTarget}% allocation cash target.</p>
          <p>The stricter cash target and guard reserve applies; the guard also retains the existing 10% issuer cap. Verification, broker readiness and manual-review requirements remain mandatory.</p>
          <p>Historical calibration retains its separately frozen default-policy cohort; custom policies are captured without mixing into that cohort.</p>
        </div>
        {error&&<p className="mt-2 text-red-700" role="alert">{error} <button type="button" disabled={pending} className="underline" onClick={()=>setReload(n=>n+1)}>Reload saved settings</button></p>}
        {notice&&<p className="mt-2 text-emerald-700" role="status">{notice}</p>}
      </section>
    </div>
  </CredxPopup>;
}
