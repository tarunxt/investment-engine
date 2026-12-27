"use client";

import { useEffect, useState } from "react";
import { Settings2 } from "lucide-react";
import { apiService } from "@/services/api";
import { URLs } from "@/lib/urls";
import { CredxPopup } from "./BasketMetricPopup";
import { BasketExitReplay } from "./BasketExitReplay";
import { sameChurnPolicy, type ChurnPolicyDraft, type ChurnPolicyValues, type ChurnRow, type Review } from "./BasketAntiChurning";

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
type Gate = { label: string; codes: string[]; field?: keyof ChurnPolicyValues; informational?: boolean; applies?: (row: ChurnRow) => boolean; unknown?: (row: ChurnRow) => boolean };
const held = (r: ChurnRow) => Number(r.holding_quantity) > 0;
const notHeld = (r: ChurnRow) => !held(r);
const common: Gate[] = [
  {label:"Data validation and reconciliation",codes:["data","cross_venue"]},
  {label:"Verified exchange calendar",codes:["calendar"],unknown:r=>!r.calendar_session},
  {label:"Fresh threat assessment",codes:["threat"],unknown:r=>!r.checks.threat ||
    (r.checks.threat.startsWith("Inconclusive") && !r.checks.threat.includes("verified adverse evidence"))},
];
const gates: Record<Side, Gate[]> = {
  entry: [...common,
    {label:"Eligible Stage 4 Buy New / Add More signal",codes:["stage4_entry"]},
    {label:"Recent-sale re-entry protection",codes:["reentry","reentry_unknown"],field:"reentry_sessions"},
    {label:"Entry ranking",codes:["rank"],applies:notHeld},
    {label:"Verified buy setup",codes:["setup"]},
    {label:"Open purchase lots",codes:["lots"],applies:held},
    {label:"New stock capacity",codes:["capacity"],applies:notHeld},
    {label:"Cash reserve",codes:["cash"],field:"cash_reserve_fraction"},
    {label:"Verified price and meaningful position capacity",codes:["weight"],field:"weight_tolerance"},
  ],
  exit: [...common,
    {label:"Eligible Stage 4 Trim / Sell All signal",codes:["stage4_exit"]},
    {label:"Original thesis invalidation",codes:["thesis"],unknown:r=>r.thesis_evidence?.status==="unverified" || r.checks.thesis==="Unverified"},
    {label:"Open purchase lots",codes:["lots"]},
    {label:"FIFO minimum holding period",codes:["fifo"],field:"protection_sessions",unknown:r=>r.mature_fifo_quantity == null},
    {label:"Comparable purchase and current scores",codes:["comparable"],unknown:r=>!r.checks.decline || r.checks.decline==="Unavailable" || r.checks.decline.startsWith("Not comparable")},
    {label:"Score deterioration",codes:["decline"],field:"decline_points",unknown:r=>!r.checks.decline || r.checks.decline==="Unavailable" || r.checks.decline.startsWith("Not comparable")},
    {label:"Signal persistence",codes:["persistence"],field:"confirmation_sessions",unknown:r=>!r.checks.persistence ||
      r.checks.persistence==="Unavailable" || Boolean(r.persistence_evidence?.some(item=>["missing","incomparable","purchase_score_unverified"].includes(item.status)))},
    {label:"Weekly sell budget",codes:["turnover"],field:"weekly_sell_fraction"},
  ],
};
type Outcome = "Passed" | "Failed" | "Unknown" | "N/A";
function status(gate: Gate, row: ChurnRow, side: Side): Outcome {
  if (gate.informational || (gate.applies && !gate.applies(row))) return "N/A";
  const list = side==="entry" ? row.entry_blockers : row.exit_blockers;
  if (!list || gate.unknown?.(row) || (gate.field==="reentry_sessions" && list.some(b=>b.code==="reentry_unknown"))) return "Unknown";
  if (list.some(b=>gate.codes.includes(b.code))) return "Failed";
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
  portfolio: Market; review?: Review; savedReview?: Review; loading: boolean; reviewError?: string;
  previewActive: boolean; onPreview: (draft: ChurnPolicyDraft | null) => void; onOpenChange: (open: boolean) => void;
  candidateRows: {listing:string; side:string|null; action:string; units:number|null; amount:number|null}[];
  currency: string;
  onRefresh: () => void; onSaved: () => void;
  sizingReasons: ReadonlyMap<string,string>; sized: ReadonlyMap<string,{action:string;units:number}>;
  cashTarget: number; maximumStocks: number; maxWeight: number; selectableCount: number;
  rawSellListings?: ReadonlySet<string>;
  disabled?: boolean;
}) {
  const [open,setOpen] = useState(false);
  return <>
    <button type="button" aria-haspopup="dialog" aria-expanded={open} disabled={props.disabled}
      className="ml-2 inline-flex items-center gap-1 rounded-md border border-violet-300 bg-white px-3 py-1.5 text-xs font-semibold text-violet-800 hover:bg-violet-100 disabled:opacity-50"
      onClick={()=>{setOpen(true);props.onOpenChange(true);}}><Settings2 size={15} aria-hidden="true"/> Blockers &amp; Settings</button>
    {open && <PolicyPopup {...props} onClose={()=>{props.onPreview(null);setOpen(false);props.onOpenChange(false);}}/>}
  </>;
}
function PolicyPopup({portfolio,review,savedReview,loading,reviewError,previewActive,onPreview,candidateRows,currency,onRefresh,onSaved,onClose,sizingReasons,sized,cashTarget,maximumStocks,maxWeight,selectableCount,rawSellListings}: Parameters<typeof BasketChurnSettings>[0]&{onClose:()=>void}) {
  const [saved,setSaved] = useState<SettingsRecord>();
  const [draft,setDraft] = useState<Record<keyof ChurnPolicyValues,string>>();
  const [error,setError] = useState<string>();
  const [pending,setPending] = useState(false);
  const [reload,setReload] = useState(0);
  const [side,setSide] = useState<Side>("exit");
  const [listing,setListing] = useState("");
  const [rawOnly,setRawOnly] = useState(Boolean(rawSellListings?.size));
  const [notice,setNotice] = useState("");
  const path = URLs.runs.create()+"/scorecards/"+portfolio+"/anti-churning/settings";
  useEffect(()=>{
    const controller = new AbortController();
    apiService.get<SettingsRecord>(path,{signal:controller.signal,cache:"no-store"}).then(value=>{
      if (!controller.signal.aborted) {setSaved(value);setDraft(blank(value.values));setError(undefined);setNotice("");onPreview(null);}
    }).catch(e=>{if (!controller.signal.aborted) setError(e instanceof Error?e.message:"Settings unavailable");});
    return ()=>controller.abort();
  },[path,reload,onPreview]);
  const values = draft && parse(draft);
  const changed = Boolean(saved && values && !sameChurnPolicy(saved.values, values));
  const revisionMatches = Boolean(saved && review && (previewActive
    ? review.preview && review.base_policy_revision === saved.revision && sameChurnPolicy(review.policy_settings, values)
    : !review.preview && (review.policy_revision ?? 0) === saved.revision && sameChurnPolicy(review.policy_settings, saved.values)));
  // Retain the listing selector while a different preview is being calculated.
  // Never show old counts as a result for new thresholds.
  const rows = Object.entries(review?.rows ?? savedReview?.rows ?? {}).filter(([key,r])=>side==="entry" ||
    (held(r) && (!rawOnly || !rawSellListings || rawSellListings.has(key)))).sort(([a],[b])=>a.localeCompare(b));
  const selected = listing && rows.find(([key])=>key===listing);
  const subset = selected ? [selected] : rows;
  const details = selected ? selected[1] : undefined;
  const currentGates = review?.refinement?.enabled && side==="exit"
    ? gates.exit.filter(g=>!g.codes.some(code=>["threat","stage4_exit","thesis","persistence","comparable","decline"].includes(code)))
    : gates[side];
  const knownCodes = new Set(currentGates.flatMap(g=>g.codes));
  const extraCodes = [...new Set(subset.flatMap(([,row])=>(side==="entry"?row.entry_blockers:row.exit_blockers)?.map(b=>b.code)??[]))].filter(code=>!knownCodes.has(code));
  const otherFields = fields.filter(f => !currentGates.some(g => g.field===f.key));
  const allGates: Gate[] = [...currentGates, ...extraCodes.map(code=>({label:code.replaceAll("_"," "),codes:[code]})),
    ...otherFields.map(f=>({label:f.title + (f.key==="retention_buffer" || f.key==="replacement_points" ? " (review only)" : " (other direction / sizing)"),codes:[],field:f.key,informational:true}))];
  function edit(next: Record<keyof ChurnPolicyValues,string>) {
    if (!saved) return;
    setDraft(next);setNotice("");
    const parsed = parse(next);
    onPreview(parsed && sameChurnPolicy(saved.values, parsed) ? null : {revision:saved.revision,values:parsed,requestId:crypto.randomUUID()});
  }
  const money = (n:number) => new Intl.NumberFormat(currency==="INR"?"en-IN":"en-US",{style:"currency",currency,maximumFractionDigits:2}).format(n);
  function stepField(f:Field, direction:number) {
    if (!draft) return;
    const existing=Number(draft[f.key]);
    const base=draft[f.key].trim() && Number.isFinite(existing)?existing:f.min;
    const next=Math.min(f.max,Math.max(f.min,Number((base+direction*f.step).toFixed(8))));
    edit({...draft,[f.key]:String(next)});
  }
  function editField(key:keyof ChurnPolicyValues) {
    const f=fields.find(f=>f.key===key)!;
    if (!saved || !draft) return <span className="text-slate-500">Loading…</span>;
    const savedValue=blank(saved.values)[key];
    return <div className="min-w-28">
      <div className="flex items-center gap-1">
        <input className="w-20 min-w-0 rounded border bg-white px-2 py-1.5 text-sm font-semibold tabular-nums" aria-label={f.title+" threshold ("+f.unit+")"}
          type="number" min={f.min} max={f.max} step={f.step} disabled={pending} value={draft[key]} onChange={e=>edit({...draft,[key]:e.target.value})}/>
        <div className="flex flex-col">
          <button type="button" className="rounded border px-1 text-[10px] leading-tight disabled:opacity-40" aria-label={"Increase "+f.title} disabled={pending||Number(draft[key])>=f.max} onClick={()=>stepField(f,1)}>▲</button>
          <button type="button" className="rounded border px-1 text-[10px] leading-tight disabled:opacity-40" aria-label={"Decrease "+f.title} disabled={pending||Number(draft[key])<=f.min} onClick={()=>stepField(f,-1)}>▼</button>
        </div>
      </div>
      <div className="text-[10px] text-slate-600">{f.unit} · saved {savedValue}<br/>Default {blank(saved.defaults)[key]} · {f.min}–{f.max}</div>
    </div>;
  }
  async function save(){
    if (!saved || !values || !changed || pending) return;
    setPending(true);setError(undefined);setNotice("");
    try {
      const result = await apiService.put<SettingsRecord>(path,{revision:saved.revision,values},{cache:"no-store",timeoutMs:45_000});
      if (!sameChurnPolicy(result.values,values) || result.revision<=0) throw new Error("The server did not confirm the requested values. Your draft has been retained.");
      const confirmed = await apiService.get<SettingsRecord>(path,{cache:"no-store",timeoutMs:45_000});
      if (confirmed.revision!==result.revision || !sameChurnPolicy(confirmed.values, values)) throw new Error("Could not verify the saved revision. Your draft has been retained.");
      setSaved(confirmed);setDraft(blank(confirmed.values));setNotice("Saved and verified. Rechecking the basket against the committed policy.");
      onPreview(null);onSaved();
    } catch(e) {setError(e instanceof Error?e.message:"Settings could not be saved");}
    finally {setPending(false);}
  }
  const footer = <div className="flex flex-wrap items-center justify-end gap-2">
    <button type="button" disabled={!saved||pending} className="rounded border px-3 py-2 text-sm disabled:opacity-50" onClick={()=>{if(saved)edit(blank(saved.defaults));}}>Reset fields to defaults</button>
    <button type="button" disabled={pending} className="rounded border px-3 py-2 text-sm disabled:opacity-50" onClick={()=>{if(error)onRefresh();onClose();}}>{previewActive?"Discard draft & close":"Close"}</button>
    <button type="button" disabled={!changed||!values||pending} className="rounded bg-violet-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-40" onClick={()=>void save()}>{pending?"Saving…":"Save policy"}</button>
  </div>;
  return <CredxPopup wide title="Anti-Churning Blockers & Settings" eyebrow={portfolio==="india"?"Zerodha India":"INDmoney US"} onClose={()=>{if(!pending){if(error)onRefresh();onClose();}}}
    footer={footer} footerNote={pending?"Saving and verifying…":error?"Save/read failed. Draft retained.":previewActive?"Unsaved preview — no orders or calibration.":"Saved policy · no order submitted."}>
    <div className="space-y-5 text-sm text-slate-800">
      <section className="rounded-lg border border-slate-200 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-bold text-slate-900">Blocker checks & thresholds</h3>
          <button type="button" className="rounded border px-2 py-1 text-xs font-semibold" disabled={loading||pending} onClick={onRefresh}>Refresh review</button>
        </div>
        <p role="status" className="mt-1 text-xs text-slate-600">{loading?"Recalculating against verified evidence…":reviewError?reviewError:!review?"Review unavailable":!revisionMatches?"Waiting for a matching verified review.":`Final #${review.final_id} · checked ${new Date(review.checked_at).toLocaleString()} · ${previewActive?"unsaved preview":"saved policy"}`}</p>
        {reviewError && previewActive && <button type="button" className="mt-1 text-xs underline" disabled={pending} onClick={()=>{onPreview(null);setReload(n=>n+1);onRefresh();}}>Discard draft &amp; reload saved settings</button>}
        {saved&&<p className="mt-1 text-xs text-violet-700">Saved revision {saved.revision||"default"}{previewActive?" · Draft changes not saved":""}</p>}
        {error&&<div role="alert" className="mt-2 rounded border border-red-300 bg-red-50 p-2 text-red-800">{error} <button type="button" disabled={pending} className="underline" onClick={()=>{onPreview(null);setReload(n=>n+1);onRefresh();}}>Discard draft &amp; reload saved settings</button></div>}
        {notice&&<p role="status" className="mt-2 text-emerald-700">{notice}</p>}
        {draft&&!values&&<p role="alert" className="mt-2 text-red-700">Enter a valid threshold within each displayed range to preview or save.</p>}
        <div className="mt-3 grid grid-cols-2 gap-2" aria-live="polite">
          {(["BUY","SELL"] as const).map(direction=>{
            const candidates=candidateRows.filter(r=>r.side===direction);
            return <div key={direction} className={"rounded-lg border p-2 "+(direction==="BUY"?"bg-emerald-50":"bg-red-50")}><p className="text-xs font-semibold">{direction==="BUY"?"Buy / Add More":"Sell / Trim"} · {previewActive?"preview":"saved"}</p>
              <p className="text-lg font-bold">{revisionMatches?candidates.length:"—"} <span className="text-xs font-normal">basket candidates</span></p>
              <p className="text-xs">{revisionMatches && candidates.every(r=>r.amount!=null)?money(candidates.reduce((sum,r)=>sum+(r.amount??0),0)):"Amount unavailable"}</p></div>;
          })}
        </div>
        <p className="mt-2 text-xs text-slate-600">A candidate clears the current guard and basket sizing/selection checks, but still needs final order, quote and broker checks. An isolated green check does not permit a sale or purchase.</p>
        {revisionMatches&&candidateRows.length>0&&<details className="mt-2 rounded border p-2"><summary className="cursor-pointer font-semibold">View {selectableCount} {previewActive?"hypothetical":"saved-policy"} basket candidates</summary><ul className="mt-1 space-y-1 text-xs">{candidateRows.map(r=><li key={r.listing}>{r.listing} · {r.action} · {r.units??"—"} units · {r.amount==null?"—":money(r.amount)}</li>)}</ul></details>}
        <div className="mt-3 flex flex-wrap gap-2">
          <label>Direction <select className="ml-1 rounded border px-2 py-1" value={side} onChange={e=>{setSide(e.target.value as Side);setListing("");}}><option value="entry">Buy / Add more</option><option value="exit">Sell / Trim</option></select></label>
          <label>Listing <select className="ml-1 rounded border px-2 py-1" value={listing} onChange={e=>setListing(e.target.value)}><option value="">All ({rows.length})</option>{rows.map(([key])=><option key={key}>{key}</option>)}</select></label>
          {side==="exit" && rawSellListings && <label className="flex items-center gap-2">
            <input type="checkbox" checked={rawOnly} onChange={e=>{setRawOnly(e.target.checked);setListing("");}}/>
            Raw Sell / Trim proposals ({rawSellListings.size})
          </label>}
        </div>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead><tr className="border-b bg-slate-50"><th scope="col" className="p-2">Check</th><th scope="col" className="p-2">Edit threshold</th><th scope="col" className="p-2 text-emerald-700">Clear this check</th><th scope="col" className="p-2 text-red-700">Blocked by this check</th><th scope="col" className="p-2">Unverified / N/A</th>{details&&<th scope="col" className="p-2">Evidence</th>}</tr></thead>
            <tbody>{allGates.map(g=>{
              const tally:Record<Outcome,number>={Passed:0,Failed:0,Unknown:0,"N/A":0};
              for(const [,row] of subset) tally[g.informational?"N/A":revisionMatches?status(g,row,side):"Unknown"]++;
              const blockers = details && (side==="entry"?details.entry_blockers:details.exit_blockers)?.filter(b=>g.codes.includes(b.code)).map(b=>b.reason);
              return <tr key={g.label} className="border-b border-slate-100"><th scope="row" className="p-2 font-medium">{g.label}</th><td className="p-2">{g.field?editField(g.field):<span className="text-slate-500">Fixed check</span>}</td><td className="p-2"><span className={"rounded px-2 py-1 "+color("Passed")}>{revisionMatches||g.informational?tally.Passed:"—"}</span></td><td className="p-2"><span className={"rounded px-2 py-1 "+color("Failed")}>{revisionMatches||g.informational?tally.Failed:"—"}</span></td><td className="p-2">{revisionMatches||g.informational?tally.Unknown:"—"} / {revisionMatches||g.informational?tally["N/A"]:"—"}</td>{details&&<td className="p-2">{revisionMatches?(blockers?.join(" · ") || (g.informational?"Not a standalone trade gate":status(g,details,side))):"Review pending"}</td>}</tr>;
            })}</tbody>
          </table>
        </div>
        {side==="exit" && rawOnly && rawSellListings && rows.length !== rawSellListings.size && <p className="mt-2 text-xs text-amber-800">{rows.length} of {rawSellListings.size} raw proposals have held listing review rows. Missing review rows are not clear checks.</p>}
        {!subset.length&&<p className="mt-2 text-xs text-amber-800">No verified rows available for this direction.</p>}
        {revisionMatches&&details&&selected&&<div className="mt-3 space-y-1 rounded border bg-slate-50 p-3 text-xs">
          <strong>{selected[0]} · {details.decision}</strong><p>{details.reason}</p>
          <p className="font-semibold">{candidateRows.some(r=>r.listing===selected[0]&&r.side===(side==="entry"?"BUY":"SELL"))
            ? (previewActive?"Hypothetical basket candidate · not executable":"Basket candidate · final order checks required")
            : "Not a basket candidate for this direction"}</p>
          {details.fifo_lots?.map(lot=><p key={lot.purchase_date+":"+lot.quantity}>Purchase {lot.purchase_date} · {lot.quantity} shares · {lot.completed_sessions??"Unknown"} sessions completed · {lot.remaining_sessions??"Unknown"} remaining{lot.projected_expiry?" · after close "+lot.projected_expiry:""}</p>)}
          {details.reentry_remaining_sessions!=null&&<p>Re-entry: {details.reentry_remaining_sessions} sessions remaining{details.reentry_projected_expiry?" · after close "+details.reentry_projected_expiry:""}</p>}
          <p>Score change: {details.checks.decline} · Persistence: {details.checks.persistence}</p>
          {details.persistence_evidence?.map(item=><p key={item.session}>
            {item.session} · {item.status.replaceAll("_"," ")}{item.score!=null&&` · ${item.score.toFixed(2)} / 100`}
            {item.final_id!=null&&` · Final #${item.final_id}`}
          </p>)}
          {details.thesis_evidence&&<p>Original setup · {details.thesis_evidence.status} · {details.thesis_evidence.reason}
            {details.thesis_evidence.support!=null&&` · support ${details.thesis_evidence.support.toFixed(2)}`}</p>}
          {details.exit_caution&&<p className="text-amber-800">{details.exit_caution}</p>}
          <p>Replacement review: {details.checks.replacement}</p>
          <p>Final sizing: {sized.has(selected[0])?`${sized.get(selected[0])?.action} · ${sized.get(selected[0])?.units} units`:sizingReasons.get(selected[0])??"No executable quantity"}</p>
        </div>}
        <p className="mt-2 text-xs text-slate-600">Counts are listings in the selected direction. Clear = this individual condition is satisfied; blocked = this condition prevents that direction; unverified = necessary evidence is missing and cannot authorize a trade; N/A = not applicable or review-only threshold. Some lots can pass FIFO while others remain protected.</p>
      </section>
      {savedReview?.refinement && <BasketExitReplay key={String(savedReview.policy_revision ?? 0)}
        portfolio={portfolio} refinement={savedReview.refinement} revision={savedReview.policy_revision ?? 0} onActivated={onSaved}/>}
      <section className="rounded-lg border border-violet-200 p-3 text-xs">
        <h3 className="font-bold text-slate-900">Portfolio limits & policy scope</h3>
        <p className="mt-1">Maximum {maximumStocks} stocks · {maxWeight}% maximum target weight · {cashTarget}% allocation cash target. The stricter cash target and guard reserve applies.</p>
        <p className="mt-1">Threshold edits recalculate the draft automatically; only Save policy changes the persisted settings for this market. Mandatory evidence and order checks cannot be overridden. Lower protections may increase turnover. Drafts are excluded from calibration and approval.</p>
      </section>
    </div>
  </CredxPopup>;
}
