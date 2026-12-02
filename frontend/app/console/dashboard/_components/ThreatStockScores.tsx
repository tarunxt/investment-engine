"use client";

import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { useRef, useState } from "react";
import { formatApiTimestamp } from "@/lib/datetime";
import type { CardResult, CardRow } from "@/lib/independentScorecards";

const categories = ["Geopolitics/trade","Global financial conditions","Domestic economy","Domestic policy","Sector/technology","Company/governance","Physical/operational","Liquidity/positioning"];
const control = "rounded-md border border-slate-300 px-3 py-1.5 text-sm disabled:opacity-50";
const value = (n:unknown) => typeof n === "number" && Number.isFinite(n) ? Number(n.toFixed(2)).toString() : "—";
const verified = (row: CardRow) => typeof row.assessed === "number" ? row.assessed : 0;
const sourceUrl = (url: unknown): url is string => typeof url === "string" && /^https?:\/\//i.test(url);
const categoryStates: Record<string, string> = {
  pending: "Assessment pending",
  response_missing: "Model response missing",
  response_invalid: "Model response failed validation",
  evidence_rejected: "Supporting evidence failed validation",
  inconclusive: "Evidence inconclusive",
  not_dispatched: "No evidence eligible for assessment",
  source_unavailable: "Usable source unavailable",
  reviewed_no_material_event: "Reviewed · no material event found",
};
type CategoryAssessment = { status: string; reason?: string };
type Stage4Reference = { outputId: number | null; finalId: number | null };

export function leadingVerifiedThreat(row: CardRow) {
  const projected = row.leading_threat as {trigger?:string;event_date?:string} | undefined;
  if (projected?.trigger) return projected;
  const audit = Array.isArray(row.evidence) ? row.evidence as Record<string, unknown>[] : [];
  let best: {trigger:string;event_date?:string} | undefined;
  let maximum = 0;
  for (const event of audit) {
    if (event.Disposition !== "Accepted" || typeof event.Trigger !== "string") continue;
    const rank = Number(event.Likelihood) * Number(event.Impact);
    if (!Number.isFinite(rank) || rank <= maximum) continue;
    best = {trigger:event.Trigger,event_date:typeof event.event_date === "string" ? event.event_date : undefined};
    maximum = rank;
  }
  return best;
}

function assessment(row: CardRow) {
  if (row.score != null) return row.coverage;
  if (row.coverage === "Pending") return typeof row.reason === "string" ? row.reason : "Assessment pending";
  const count = verified(row);
  if (count > 0 && count < 3) return `${count} verified · ${3 - count} more needed for a consolidated score`;
  if (typeof row.reason === "string" && row.reason !== "Insufficient verified risk categories") return row.reason;
  if (!Array.isArray(row.sourced_categories)) return row.coverage;
  const usable = row.sourced_categories.length;
  if (usable) return `${usable} supported · awaiting verified assessment`;
  const references = Object.values((row.source_ids ?? {}) as Record<string, string[]>);
  return references.some(ids => ids.length)
    ? "Source references found · missing usable issuer evidence"
    : "No source references assigned";
}

export function ThreatStockScores({ result, stage4, onRecover, onRefresh, onRetry }: {
  result:CardResult; stage4?:Stage4Reference; onRecover:(id:number)=>Promise<CardResult>; onRefresh:(id:number)=>Promise<CardResult>; onRetry?:(id:number)=>Promise<void>;
}) {
  const [recovered,setRecovered] = useState<CardResult|null>(null);
  const [view, setView] = useState<"Consolidated scores" | "Sub-scores">("Consolidated scores");
  const [activeListing,setActiveListing] = useState<string|null>(null);
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const saved = recovered ?? result;
  const processing = saved.status === "processing";
  const active = saved.rows.find(row => row.listing === activeListing);
  const counts = saved.threat_counts;
  const expected = counts?.expected ?? saved.rows.length;
  const rawCount = saved.rows.filter(r=>Array.isArray(r.raw_rows) && r.raw_rows.length>0).length;
  const complete = counts?.complete ?? saved.rows.filter(r=>r.coverage==="Complete").length;
  const scored = counts?.scored ?? saved.rows.filter(r=>r.score!=null).length;
  const verifiedCells = counts?.verified_cells ?? saved.rows.reduce((sum,row)=>sum+verified(row),0);
  const returned = counts?.returned ?? rawCount;
  const hasGaps = complete < expected;
  const values = (active?.categories??{}) as Record<string,number|null>;
  const raw = (active?.raw_rows??[]) as Record<string,unknown>[];
  const evidence = (active?.evidence??[]) as Record<string,unknown>[];
  const trace = active?.issuer_trace as Record<string,string> | undefined;
  const candidates = (active?.source_ids??{}) as Record<string,string[]>;
  const decisions = active?.category_assessments as Record<string, CategoryAssessment> | undefined;
  const ranked = Object.values(values).filter((v):v is number=>typeof v==="number" && Number.isFinite(v)).sort((a,b)=>b-a);
  async function act(action:"score"|"refresh"|"replay") {
    setBusy(true); setMessage("");
    try {
      if(action==="score" && onRetry) {await onRetry(saved.id); setMessage("Recovery requested.");}
      else {
        const next = await (action==="refresh" ? onRefresh : onRecover)(saved.id);
        setRecovered(next);
        const label = action==="refresh" ? "Missing sources checked" : next.id===saved.id ? "Current validation already applied" : "Saved evidence rechecked";
        setMessage(`${label} · Output #${next.id}`);
      }
    } catch (err) {setMessage(err instanceof Error ? err.message : "Recovery failed");}
    finally {setBusy(false);}
  }
  return <div className="space-y-3">
    <p>Output #{saved.id}{saved.revision_id != null && ` · Stage 2 #${saved.revision_id}`}{saved.as_of && ` · Evidence cutoff ${formatApiTimestamp(saved.as_of)}`}</p>
    {stage4 && <p>{stage4.outputId == null ? "Stage 4 has no saved Threats reference."
      : `Stage 4 used Threats output #${stage4.outputId}${stage4.finalId == null ? "" : ` in Final #${stage4.finalId}`}${stage4.outputId === saved.id ? "." : ` · viewing output #${saved.id}.`}`}</p>}
    <dl className="grid grid-cols-2 gap-3 rounded-md border border-slate-200 p-3 text-sm md:grid-cols-5">
      <div><dt>Table rows</dt><dd className="font-semibold">{saved.rows.length}/{expected}</dd></div>
      <div><dt>Model listings returned</dt><dd className="font-semibold">{returned}{counts?.assigned != null && `/${counts.assigned} assigned`}</dd></div>
      <div><dt>Verified category cells</dt><dd className="font-semibold">{verifiedCells}/{expected * categories.length}</dd></div>
      <div><dt>Consolidated scores</dt><dd className="font-semibold">{scored}/{expected}</dd></div>
      <div><dt>Fully assessed</dt><dd className="font-semibold">{complete}/{expected}</dd></div>
    </dl>
    {counts?.assigned_cells != null && <p className="text-sm">Model category decisions returned {counts.returned_cells ?? 0}/{counts.assigned_cells} assigned.</p>}
    {processing && <p role="status">Assessment in progress. Verified results appear as they become available.</p>}
    <div className="flex flex-wrap gap-2">
      <button type="button" disabled={busy || processing} className={control} onClick={()=>void act("replay")}>Recheck saved evidence · no model call</button>
      {hasGaps && <button type="button" disabled={busy || processing} className={control} onClick={()=>void act("refresh")}>Collect missing sources · no model call</button>}
      {onRetry && hasGaps && <button type="button" disabled={busy || processing} className={control} onClick={()=>void act("score")}>Score eligible gaps · uses selected model</button>}
    </div>
    {saved.threat_diagnostics && <p>{saved.threat_diagnostics.scoreable}/{expected} listings have sources for at least three categories · {saved.threat_diagnostics.without_sources} without sources
      {saved.threat_diagnostics.confidence_rejected > 0 && ` · ${saved.threat_diagnostics.confidence_rejected} confidence rejections`}
      {saved.threat_diagnostics.confidence_recovered > 0 && ` · ${saved.threat_diagnostics.confidence_recovered} confidence conversions accepted`}</p>}
    {!!saved.research_notices?.length && <details><summary>Evidence collection notes</summary><ul className="list-disc pl-5">{saved.research_notices.map((notice,index)=><li key={index}>{notice}</li>)}</ul></details>}
    {message && <p role="status">{message}</p>}
    <div role="group" aria-label="Threats score view" className="flex gap-2">
      {(["Consolidated scores", "Sub-scores"] as const).map(label => (
        <button key={label} type="button" aria-pressed={view === label} onClick={() => setView(label)}
          className={control + (view === label ? " bg-slate-900 text-white" : "")}>{label}</button>
      ))}
    </div>
    <div className="overflow-x-auto">
      <SortableDataTable aria-label={view} className="w-full border-collapse text-left text-sm">
        <caption className="pb-2 text-left">{view === "Sub-scores"
          ? "Category risk /100 · Higher means greater risk. A dash means the category has no verified score."
          : "Threat risk and safety /100 · Higher safety means lower risk. A dash means the score is unavailable."}</caption>
        <thead><tr>
          <th scope="col">Listing</th>
          {view === "Sub-scores" ? categories.map(name => <th scope="col" key={name} className="min-w-28 px-2">{name}</th>) :
            <><th scope="col">Threat risk /100</th><th scope="col">Safety /100</th><th scope="col" className="px-2">Leading verified threat</th></>}
          <th scope="col">Verified categories</th><th scope="col">Assessment</th>
        </tr></thead>
        <tbody>{saved.rows.map(row => {
          const categoryScores = (row.categories ?? {}) as Record<string, number | null>;
          const leading = view === "Consolidated scores" ? leadingVerifiedThreat(row) : undefined;
          return <tr key={row.listing} className="border-t">
            <th scope="row"><TradingViewSymbolLink symbol={row.listing} /> <button type="button" aria-label={"Explain Threats score for "+row.listing}
              className="whitespace-nowrap py-1 text-blue-700 underline"
              onClick={() => {setActiveListing(row.listing); dialog.current?.showModal();}}>Explain score</button></th>
            {view === "Sub-scores" ? categories.map(name => <td key={name} className="px-2">{value(categoryScores[name])}</td>) :
              <><td>{value(row.stock_threat)}</td><td>{value(row.score)}</td><td className="max-w-80 px-2 py-1">
                {leading?.trigger ?? "—"}{leading?.event_date && <small className="block">{leading.event_date}</small>}
              </td></>}
            <td>{verified(row)}/8</td><td>{assessment(row)}
              {row.extreme === true && <span className="block font-semibold text-red-800">Verified severe event</span>}</td>
          </tr>;
        })}</tbody>
      </SortableDataTable>
    </div>
    <dialog ref={dialog} aria-label="Threats score calculation" className="m-auto max-h-[85vh] w-[min(58rem,94vw)] overflow-auto rounded-xl border p-5 backdrop:bg-black/40">
      {active && <><button type="button" className={control+" float-right"} onClick={()=>dialog.current?.close()}>Close</button>
        <h3 className="text-lg font-semibold"><TradingViewSymbolLink symbol={active.listing} /> · Threats score {value(active.score)}</h3>
        {active.extreme === true && <p className="font-semibold text-red-800">Verified severe event</p>}
        <p>Event risk = 4 × likelihood × impact. Each category uses its highest accepted event.</p>
        {ranked.length<3 ? <p>{3-ranked.length} more verified {3-ranked.length===1?"category":"categories"} needed to calculate a stock score.</p> :
          <p>Top three risks · {ranked.slice(0,3).map((v,i)=>[70,20,10][i]+"% × "+value(v)).join(" + ")}. Saved threat risk {value(active.stock_threat)}. Basket score = 100 − {value(active.stock_threat)} = {value(active.score)}.</p>}
        {trace && <section className="mt-3"><h4 className="font-semibold">Issuer filing recovery</h4>
          <dl>{[["Issuer identity","identity"],["Filing lookup","lookup"],["BSE lookup","bse_lookup"],["Technical session reuse","technical_history"],["Attachment","attachment"],["Excerpt","excerpt"]].map(([label,key]) => trace[key] && <div key={key}><dt className="inline font-medium">{label} · </dt><dd className="inline">{trace[key]}</dd></div>)}</dl>
          {sourceUrl(trace.url) && <details><summary>Filing dated {trace.as_of}</summary><p>{trace.text}</p><a className="text-blue-700 underline" href={trace.url} target="_blank" rel="noreferrer">Open issuer filing</a></details>}
        </section>}
        {Boolean(active.history_gap) && <p>Venue history · {String((active.history_gap as {reason?:string}).reason)} · {((active.history_gap as {missing_sessions?:string[]}).missing_sessions??[]).join(", ")}</p>}
        {categories.map((name,i)=>{
          const cat="C"+(i+1);
          const audit=evidence.filter(e=>String(e["Category ID"]??e.Category??"").replace(/^C/i,"")===String(i+1));
          const reported=raw.map(r=>r[cat]).filter(v=>v!=null && v!=="—");
          const decision=decisions?.[cat];
          const decisionLabel=decision && categoryStates[decision.status];
          return <section className="mt-3 border-t pt-2" key={cat}><h4 className="font-semibold">{cat} · {name} · {value(values[name])}</h4>
            <p>{values[name]!=null ? "Verified category score." : decisionLabel ?? (audit.length?"No accepted score.":(candidates[cat]?.length?(Array.isArray(active.sourced_categories) && !active.sourced_categories.includes(cat) ? "Source assigned but missing usable issuer evidence." : "Source assigned, no verified assessment."):"No verified supporting evidence recorded."))}</p>
            {decision?.reason && <p>{decision.reason}</p>}
            {reported.length > 0 && <p>Archived model value {reported.map(String).join(", ")}</p>}
            {audit.map((e,j)=><div className="mt-1 text-sm" key={j}><strong>{String(e.Disposition)}</strong> · {String(e.Scenario??"")} · {String(e["Publication timestamp"]??e["As of"]??"Date unavailable")} {e.Likelihood!=null && e.Impact!=null && <>· likelihood {String(e.Likelihood)}, impact {String(e.Impact)}</>}<p>{String(e.Rationale??"")}</p>{Boolean(e["Confidence normalized"]) && <p>Reported confidence {String(e["Confidence reported"])} · accepted as {String(e.Confidence)}</p>}{typeof e.exposure_quote==="string" && <p>Issuer exposure · {e.exposure_quote} {sourceUrl(e.exposure_url) && <a href={e.exposure_url} target="_blank" rel="noreferrer">Issuer filing</a>}</p>}{typeof e.excerpt==="string" && <details><summary>{String(e.source_title??"Source excerpt")}</summary><p>{e.excerpt}</p></details>}{sourceUrl(e.Source) && <a className="text-blue-700 underline" href={e.Source} target="_blank" rel="noreferrer">Source document</a>}</div>)}
          </section>;
        })}
      </>}
    </dialog>
  </div>;
}
