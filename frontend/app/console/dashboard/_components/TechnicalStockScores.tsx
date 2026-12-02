"use client";

import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { technicalReason } from "@/lib/technicalReason";

import { useEffect, useRef, useState } from "react";
import type { CardResult, CardRow } from "@/lib/independentScorecards";

type Factor = {weight:number; value:number|null; points:number|null; reason:string|null; inputs:Record<string,number>};
type Source = {instrument?:string; history_hash?:string; tick?:number; master?:string; calendar?:string; action_url?:string;
  actions?: {date:string; kind:string; multiplier:number|null}[]; last_bar?:{as_of:string; url:string; received_at?:string; published_at?:string}};
type Ledger = {canonical_listing?:string;identity_source?:string;version:number; direction:string; coverage_pct:number; range:[number,number]|null; as_of:string; session:string|null;
  input_hash:string; observed_at?:string; vintage:string; flags:string[]; reason:string; readiness:Record<string,string|number|null>;
  factors:Record<string,Factor>; sources:{stock:Source; benchmark:Source}};
type UsCandleEvidence = {candles:{as_of:string;close:number;url:string}[];rule_based:boolean;move:number;average_true_range:number};
type Market = "india" | "us";
const fmt = (n:unknown, digits=1) => typeof n==="number" && Number.isFinite(n) ? n.toFixed(digits) : "—";
function at(s?: string, market: Market = "india") {
  if (!s) return "—";
  const time = new Date(s);
  if (!Number.isFinite(time.getTime())) return "—";
  const timeZone = market === "us" ? "America/New_York" : "Asia/Kolkata";
  const suffix = market === "us" ? "ET" : "IST";
  return `${new Intl.DateTimeFormat(market === "us" ? "en-US" : "en-IN", { dateStyle:"medium", timeStyle:"short", timeZone }).format(time)} ${suffix}`;
}
function lines(row:CardRow) {return row.technical_v3 as Ledger|undefined;}
const cell="border-b border-slate-200 px-3 py-2 align-top";
const link="font-semibold text-indigo-800 underline underline-offset-2";

function Evidence({name,source,market}:{name:string;source:Source;market:Market}) {
  const last=source.last_bar;
  return <details className="rounded-lg border p-3"><summary className="cursor-pointer font-semibold">{name} evidence · {source.instrument??"Unknown instrument"}</summary>
    <p>Last candle {at(last?.as_of,market)} · received {at(last?.received_at,market)} · published {at(last?.published_at,market)}</p>
    <div className="flex flex-wrap gap-3">{([["Candle",last?.url],["Calendar",source.calendar],["Corporate actions",source.action_url],["Instrument master",source.master]] as const).map(([label,url])=>
      url?.startsWith("https://")&&<a className={link} key={label} href={url} target="_blank" rel="noreferrer">{label}</a>)}</div>
    {source.actions?.map(a=><p key={a.date+a.kind}>{a.date} · {a.kind} · share multiplier {a.multiplier??"unresolved"}</p>)}
    <p className="break-all text-xs">History hash {source.history_hash??"—"}</p></details>;
}

export function TechnicalStockScores({result,revision,market="india",onRecover,onRetryCommentary}:{result:CardResult;revision?:number;market?:Market;
  onRecover?:(id:number)=>Promise<CardResult>;onRetryCommentary?:(id:number)=>Promise<void>}) {
  const [selection,setSelection]=useState<CardRow|null>(null);
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{if(selection&&!dialog.current?.open) dialog.current?.showModal();},[selection]);
  const [recovered,setRecovered]=useState<{from:number;data:CardResult}|null>(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const current=recovered?.from===result.id?recovered.data:result;
  const recovery=current.recovery && "state" in current.recovery ? current.recovery : undefined;
  const counts=current.technical_counts;
  const archive=counts?.market_archive;
  const data=selection&&lines(selection);
  const usEvidence=selection?.us_candle_evidence as UsCandleEvidence|undefined;
  const legacyShadow=selection?.legacy_shadow as {score:number|null;reason?:string;sessions?:string[]}|undefined;
  const legacyReuse=selection?.legacy_reuse as {attempt_id:number;job_id:number;model:string}|undefined;
  const original=selection?.original_annotation as {row:Record<string,string>;job:number}|undefined;
  const annotation=(selection?.raw_rows as Record<string,string>[]|undefined)?.[0]??original?.row;
  const rank={Complete:0,Provisional:1};
  const ordered=counts?[...current.rows].sort((a,b)=>(rank[a.coverage as keyof typeof rank]??2)-(rank[b.coverage as keyof typeof rank]??2)
    || (b.score??-1)-(a.score??-1)):current.rows;
  const unfilled=current.rows.filter(r=>r.score==null).length;
  const eligible = counts?.commentary_eligible ?? current.rows.length - unfilled;
  const annotated = counts?.current_commentary ?? counts?.commentary ?? 0;
  const commentaryMissing = counts?.commentary_missing ?? current.rows.filter(r =>
    r.score != null && (!Array.isArray(r.raw_rows) || !r.raw_rows.length || r.model_disagreement === true)).length;
  const stage4Method = current.stage4_method ?? counts?.stage4_method;
  const stage4Scored = counts?.stage4_scored ?? (stage4Method === "legacy"
    ? current.rows.filter(r => typeof r.legacy_score === "number" && Number.isFinite(r.legacy_score)).length
    : current.rows.length - unfilled);
  const decisionZone = market === "us" ? "ET" : "IST";
  return <div className="space-y-3 py-2 text-sm">
    <p className="font-semibold">{counts?`${counts.source_rows??counts.expected} source rows · ${counts.expected} unique listings · ${counts.complete} complete · ${counts.provisional} provisional · ${counts.insufficient} insufficient`:
      `${current.rows.length} expected · ${current.rows.length-unfilled} saved scores · ${unfilled} without a score`}</p>
    {recovery?.state&&<p role="status">Evidence recovery · {recovery.state}{recovery.next_retry&&" · next check "+at(recovery.next_retry)}</p>}
    {current.us_technical_version ? <p>Five completed US sessions · Stage 2 #{revision??current.revision_id} · Output #{current.id}</p> :
      counts&&<p>20-session direction · Stage 2 #{revision??current.revision_id} · Output #{current.id}</p>}
    <p>Ready for Stage 4 · {stage4Scored}/{counts?.source_rows ?? counts?.expected ?? current.rows.length}{stage4Method === "legacy" ? " · Five-candle score" : stage4Method === "v3" ? " · 20-session score" : ""}</p>
    {Boolean(counts?.legacy_reused)&&<p>{counts?.legacy_reused} five-candle grades reused from matching saved evidence.</p>}
    {counts&&<p>Model commentary · {annotated}/{eligible} eligible rows{current.jobs > current.completed ? " · In progress" : ""}</p>}
    {archive&&<details><summary className="cursor-pointer font-semibold">Market data retrieval</summary>
      <p>{archive.bar_hits}/{archive.bars_requested} bars reused from the archive · {archive.bars_available} available · {archive.bars_written ?? 0} new versions saved.</p>
      <p>{archive.public_archive_http_requests} public history requests{archive.public_action_http_requests != null ? ` · ${archive.public_action_http_requests} corporate-action requests` : ""}{archive.supplemental_history_requests != null ? ` · ${archive.supplemental_history_requests} supplemental history requests` : ""}{counts?.timing?.evidence_seconds != null ? ` · Evidence retrieval ${fmt(counts.timing.evidence_seconds, 2)} s` : ""}</p>
    </details>}
    <div className="overflow-x-auto"><SortableDataTable className="w-full text-left"><thead className="bg-slate-100"><tr>
      {["Listing","Score /100","Coverage","Decision session","Setup / entry","Reason"].map(k=><th key={k} className={cell}>{k}</th>)}</tr></thead>
      <tbody>{ordered.map(r=>{const v=lines(r);const previous=r.previous_close_score as {score:number;session:string}|undefined;const ready=r.readiness as {setup?:string;entry?:string}|undefined;
        return <tr key={r.listing}><th scope="row" className={cell}><TradingViewSymbolLink symbol={r.listing} /></th><td className={cell}><button type="button" className={link}
          aria-label={`Show calculation for ${r.listing}`} onClick={()=>setSelection(r)}>{fmt(r.score)} ↗</button>
          {previous&&<div>Last verified {fmt(previous.score)} /100 · {previous.session}</div>}</td>
          <td className={cell}>{typeof r.closing_pending==="string" ? `${r.closing_pending} closing data pending` : r.coverage}{v&&` · ${v.coverage_pct}%`}</td>
          <td className={cell}>{v?.session ? `${v.session} ${decisionZone}` : "—"}</td><td className={cell}>{ready?.setup??"—"} · {ready?.entry??"—"}</td>
          <td className={cell}>{technicalReason(v?.reason||String(r.reason??v?.direction??"—"))}</td></tr>;})}</tbody></SortableDataTable></div>
    {onRecover&&(!counts||counts.provisional+counts.insufficient>0)&&<button className={link} disabled={busy} onClick={async()=>{
      setBusy(true);try{const next=await onRecover(current.id);setRecovered({from:result.id,data:next});setMessage(next.id===current.id?"No new verified evidence available.":`Showing recovered output #${next.id}.`);}catch(e){setMessage(String(e));}finally{setBusy(false);}
    }}>{busy?"Checking history…":"Recover missing evidence · no model call"}</button>}
    {onRetryCommentary&&counts&&commentaryMissing>0&&<button className={link} disabled={busy||current.jobs>current.completed} onClick={async()=>{
      setBusy(true);try{await onRetryCommentary(current.id);setMessage("Commentary queued.");}catch(e){setMessage(String(e));}finally{setBusy(false);}
    }}>{annotated ? "Retry missing model commentary" : "Generate optional model commentary"} · {commentaryMissing} eligible</button>}
    {message&&<p role="status">{message}</p>}
    {selection&&<dialog ref={dialog} onClose={()=>setSelection(null)} aria-label={"Technical calculation for "+selection.listing}
      className="fixed inset-0 m-auto max-h-[85vh] w-[min(90vw,58rem)] resize overflow-auto rounded-2xl border border-slate-200 bg-white p-5 text-slate-900 shadow-xl backdrop:bg-black/40">
      <div className="sticky top-0 flex items-center justify-between bg-white py-2"><h3 className="font-semibold"><TradingViewSymbolLink symbol={selection.listing} /> · {fmt(selection.score)} /100</h3>
      <button type="button" className={link} onClick={()=>dialog.current?.close()}>Close calculation</button></div>
      <div className="space-y-3 p-3 text-sm"><p>Output #{current.id} · Stage 2 #{current.revision_id??revision} · {selection.coverage}</p>
      {original&&<p>Original commentary from job #{original.job} refers to the earlier evidence revision.</p>}
      {data?.canonical_listing&&<p>Verified source alias for <TradingViewSymbolLink symbol={data.canonical_listing} />. <a href={data.identity_source} className={link}>Exchange identity record</a></p>}
      {data?<><p>{data.direction} · Cutoff {at(data.as_of,market)} · Decision session {data.session??"—"} · {data.vintage}{data.observed_at&&" · Evidence checked "+at(data.observed_at,market)}</p>
        <div className="overflow-x-auto"><SortableDataTable className="w-full text-left"><thead><tr>{["Factor","Score /100","Weight","Points from 50","Inputs"].map(k=><th key={k} className={cell}>{k}</th>)}</tr></thead>
        <tbody>{Object.entries(data.factors).map(([name,f])=><tr key={name}><th className={cell}>{name}</th><td className={cell}>{fmt(f.value)}</td><td className={cell}>{fmt(100*f.weight,0)}%</td>
          <td className={cell}>{fmt(f.points,2)}</td><td className={cell}>{f.reason||Object.entries(f.inputs).map(([k,v])=>k.replaceAll("_"," ")+" = "+Number(v.toPrecision(6))).join(" · ")}</td></tr>)}</tbody></SortableDataTable></div>
        {selection.score!=null&&<p className="rounded-lg bg-sky-50 p-3 font-mono">50 {Object.values(data.factors).filter(f=>f.points!=null).map(f=>(f.points!<0?"− ":"+ ")+fmt(Math.abs(f.points!),3)).join(" ")} ≈ {fmt(selection.score)} /100</p>}
        <p>Factor coverage {data.coverage_pct}% · possible full score {data.range?.map(x=>fmt(x)).join("–")??"—"}</p>
        <p>{Object.entries(data.readiness).filter(([,v])=>v!=null).map(([k,v])=>k+" "+v).join(" · ")}</p>
        {data.reason&&<p>{technicalReason(data.reason)}</p>}{data.flags.length>0&&<p>{data.flags.join(" · ")}</p>}
        <p>Legacy comparison {fmt(selection.legacy_score)} /100{selection.legacy_grade_job ? ` · grade from job #${selection.legacy_grade_job}` : ""}{selection.commentary_job ? ` · commentary from job #${selection.commentary_job}` : ""}{selection.model_disagreement?" · model value disagreed with the backend":""}</p>
        {legacyReuse&&<p>Grade reused from output #{legacyReuse.attempt_id}, job #{legacyReuse.job_id} · {legacyReuse.model}</p>}
        {legacyShadow&&<p>Rule-based five-candle comparison · {legacyShadow.score==null ? legacyShadow.reason : `${fmt(legacyShadow.score)} /100 · from ${legacyShadow.sessions?.[0]} through ${legacyShadow.sessions?.at(-1)}`} · Research only</p>}
        {annotation&&<dl>{["Strongest driver","Contrary evidence or missing input","Trigger / invalidation","Evidence IDs"].map(k=><div key={k}><dt className="font-semibold">{k}</dt><dd>{annotation[k]??"—"}</dd></div>)}</dl>}
        <Evidence name="Stock" source={data.sources.stock??{}} market={market}/><Evidence name="Benchmark" source={data.sources.benchmark??{}} market={market}/>
        <p className="break-all text-xs">Calculation input hash {data.input_hash}</p></>:
        usEvidence ? <><p>{usEvidence.rule_based?"Five-candle rule":"Model trend based on verified candles"} · Trend {fmt((selection.signed_terms as {candles?:number}|undefined)?.candles,0)} · Score {fmt(selection.score)} /100.</p>
          {usEvidence.rule_based&&<p>Net move {fmt(usEvidence.move,2)} USD · Average true range {fmt(usEvidence.average_true_range,2)} USD.</p>}
          <p>Completed session closes</p>
          <ul className="list-disc pl-5">{usEvidence.candles.map(candle=><li key={candle.as_of}>{candle.as_of.slice(0,10)} ET · {fmt(candle.close,2)} USD</li>)}</ul>
          {usEvidence.candles.at(-1)?.url.startsWith("https://")&&<a className={link} href={usEvidence.candles.at(-1)?.url} target="_blank" rel="noreferrer">Candle source</a>}</>:
        <><p>Score = (mean accepted last-five-candle trend + 3) × 100 ÷ 6.</p><p>Mean trend {fmt((selection.signed_terms as {candles?:number}|undefined)?.candles,2)} · saved score {fmt(selection.score)}. Catalogue ratings have zero weight in this saved score.</p>
        {selection.features!=null&&<details><summary>Saved technical indicators</summary><dl>{Object.entries(selection.features).map(([key,value])=><div key={key}><dt className="font-semibold">{key.replaceAll("_"," ")}</dt><dd>{typeof value==="number"?fmt(value,3):JSON.stringify(value)??"—"}</dd></div>)}</dl></details>}
        {selection.reason!=null&&<p>{technicalReason(String(selection.reason))}</p>}</>}
      </div></dialog>}
  </div>;
}
