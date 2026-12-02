"use client";

import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { useRef, useState } from "react";
import { formatApiTimestamp } from "@/lib/datetime";
import type { CardResult, CardRow, ThreatCatalyst, ThreatCategoryAssessment, ThreatMeasuredFact } from "@/lib/independentScorecards";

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
  provider_unavailable: "Provider unavailable",
  deadline: "Assessment deadline reached",
  budget_limited: "Model budget reached",
};
type Stage4Reference = { outputId: number | null; finalId: number | null };
const numbers = new Intl.NumberFormat("en-IN", {maximumFractionDigits:6});
const dollars = (amount:number) => `US$${amount.toFixed(6).replace(/\.?0+$/, "")}`;
const paise = (amount:number) => `₹${numbers.format(amount / 100)}`;
const counted = (amount:number,noun:string) => `${numbers.format(amount)} ${noun}${amount===1?"":"s"}`;
const horizon = (days:number) => days === 0 ? "On the cutoff date" : `${counted(days,"day")} after cutoff`;
const categoryDecisions = (row:CardRow) => row.category_assessments as Record<string,ThreatCategoryAssessment> | undefined;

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
  if (usable) return `${usable} candidate categories · awaiting verification`;
  const references = Object.values((row.source_ids ?? {}) as Record<string, string[]>);
  return references.some(ids => ids.length)
    ? "Source references found · missing usable issuer evidence"
    : "No source references assigned";
}

export function ThreatMeasuredFacts({ facts }: { facts:ThreatMeasuredFact[] }) {
  if (!facts.length) return null;
  const methods = {filed_fact:"Filing data", venue_window:"Verified trading sessions", reported_event:"Reported event"};
  return <div className="mt-2 rounded-md border border-slate-200 p-2">
    <p className="font-semibold">Measured evidence</p>
    <ul className="space-y-2">
      {facts.map(fact => <li key={fact.code}>
        <p>{fact.label} · <strong>
          {typeof fact.value === "number" ? numbers.format(fact.value) : typeof fact.value === "boolean" ? (fact.value ? "Yes" : "No") : fact.value}
          {fact.unit && fact.unit !== "boolean" && ` ${fact.unit}`}
        </strong></p>
        <p className="text-xs">{methods[fact.method]} · {formatApiTimestamp(fact.source_as_of)}
          {fact.period_end && (fact.period_start ? ` · Period ${fact.period_start} to ${fact.period_end}` : ` · Period ending ${fact.period_end}`)}
          {sourceUrl(fact.source_url) && <> · <a className="text-blue-700 underline" href={fact.source_url} target="_blank" rel="noreferrer">Source</a></>}
        </p>
        {fact.quote && <details className="text-sm"><summary>Evidence excerpt</summary><p>{fact.quote}</p></details>}
      </li>)}
    </ul>
    <p className="mt-1 text-xs">Measured evidence is reported separately from the category risk score.</p>
  </div>;
}

function ThreatCoverageSummary({ result }: {result:CardResult}) {
  const statuses = new Map<string,number>();
  for (const row of result.rows) {
    for (const decision of Object.values(categoryDecisions(row) ?? {})) {
      if (decision.status === "verified" || !categoryStates[decision.status]) continue;
      statuses.set(decision.status, (statuses.get(decision.status) ?? 0) + 1);
    }
  }
  const diagnostics = result.threat_diagnostics;
  if (!diagnostics && !statuses.size) return null;
  return <details className="text-sm">
    <summary className="font-medium">Candidate evidence and coverage gaps</summary>
    {diagnostics && <div className="space-y-1 p-2">
      <p>{counted(diagnostics.scoreable,"listing")} had candidate or verified evidence in at least three categories. {diagnostics.without_sources} had no source references.</p>
      {diagnostics.confidence_rejected > 0 && <p>{diagnostics.confidence_rejected} rejected confidence values</p>}
      {diagnostics.confidence_recovered > 0 && <p>{diagnostics.confidence_recovered} accepted confidence conversions</p>}
    </div>}
    {statuses.size > 0 && <dl className="grid gap-1 p-2 sm:grid-cols-2">
      {[...statuses].map(([status,count])=><div key={status}>
        <dt className="inline">{categoryStates[status]} · </dt><dd className="inline">{count} {count===1?"cell":"cells"}</dd>
      </div>)}
    </dl>}
  </details>;
}

function ThreatRunReceipt({ result }: {result:CardResult}) {
  const replay = result.threat_replay;
  const metrics = result.threat_metrics;
  const modelFree = !["pending","queued","processing","running"].includes(result.status)
    && metrics?.jobs_planned === 0 && metrics.requests_observed === 0;
  const collection = metrics?.collection_started_at != null && metrics.dispatch_prepared_at != null
    ? metrics.dispatch_prepared_at - metrics.collection_started_at : null;
  const rows = metrics ? [
    ["Model jobs completed / planned", `${metrics.jobs_terminal}/${metrics.jobs_planned}`],
    ["Provider requests reserved", metrics.requests_reserved],
    ["Provider requests observed", metrics.requests_observed],
    ["Provider requests finished", metrics.requests_finished],
    ["Prior model responses reused", metrics.requests_reused],
    ["Provider request limit", metrics.request_limit],
    ["Model budget", metrics.budget_paise == null ? null : paise(metrics.budget_paise)],
    ["Reserved budget", metrics.reserved_paise == null ? null : paise(metrics.reserved_paise)],
    ["Input tokens", metrics.input_tokens],
    ["Output tokens", metrics.output_tokens],
    ["Cache-hit input tokens", metrics.cache_hit_input_tokens],
    ["Cache-miss input tokens", metrics.cache_miss_input_tokens],
    ["Reasoning tokens", metrics.reasoning_tokens],
    ["Estimated model cost", metrics.estimated_usd == null ? "Unavailable" : dollars(metrics.estimated_usd)],
    ["Cost receipts", metrics.cost_receipts],
    ["Requests without measured cost", metrics.unknown_cost_requests],
    ["Evidence collection and batch preparation", collection != null && collection >= 0 ? `${collection} s` : null],
    ["Total provider request latency", metrics.provider_latency_ms != null ? `${numbers.format(metrics.provider_latency_ms / 1000)} s` : null],
  ] as const : [];
  return <details className="text-sm">
    <summary className="font-medium">Execution and cost receipt</summary>
    {replay && <div className="space-y-1 p-2">
      <p>{replay.reprojected ? "Saved responses revalidated" : replay.archived_jobs === 0 ? "No saved model responses to revalidate" : "Saved validation reused"} from Output #{replay.source_attempt_id}.</p>
      <p>{counted(replay.archived_jobs,"archived job")} · {counted(replay.provider_calls,"new provider request")} · {dollars(replay.model_cost_usd)} new model cost.</p>
    </div>}
    {modelFree && !replay && <p className="px-2 py-1">{metrics.requests_reused
      ? "This attempt reused saved model responses without a new provider request."
      : "This attempt completed without model requests."}</p>}
    {metrics ? <>
      {replay && <p className="px-2 font-medium">Recorded execution usage</p>}
      <dl className="grid gap-1 p-2 sm:grid-cols-2">
        {rows.map(([label,amount]) => amount != null && <div key={label}>
          <dt className="inline">{label} · </dt><dd className="inline">{typeof amount==="number"?numbers.format(amount):amount}</dd>
        </div>)}
      </dl>
    </> : <p className="p-2">Execution usage was not archived with this output.</p>}
  </details>;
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
  const decisions = active && categoryDecisions(active);
  const activeFacts = active?.measured_facts as Record<string,ThreatMeasuredFact[]> | undefined;
  const catalysts = active?.catalysts as ThreatCatalyst[] | undefined;
  const ranked = Object.values(values).filter((v):v is number=>typeof v==="number" && Number.isFinite(v)).sort((a,b)=>b-a);
  async function act(action:"score"|"refresh"|"replay") {
    setBusy(true); setMessage("");
    try {
      if(action==="score" && onRetry) {await onRetry(saved.id); setMessage("Recovery requested.");}
      else {
        const next = await (action==="refresh" ? onRefresh : onRecover)(saved.id);
        setRecovered(next);
        const label = action==="refresh" ? "Missing sources checked"
          : next.threat_replay?.reprojected ? "Saved responses revalidated"
          : next.threat_replay?.archived_jobs === 0 ? "No saved model responses to revalidate"
          : next.id===saved.id ? "Current validation already applied" : "Saved evidence rechecked";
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
    {!!saved.unresolved_inputs?.length && <details className="text-sm">
      <summary className="font-medium">Stage 2 inputs awaiting identity review · {saved.unresolved_inputs.length}</summary>
      <p className="py-1">The score table covers listings with a resolved identity.</p>
      <ul className="list-disc space-y-1 pl-5">{saved.unresolved_inputs.map((input,index)=><li key={`${input.exchange}:${input.symbol}:${index}`}>
        {[input.exchange,input.symbol].filter(Boolean).join(":") || "Unknown listing"}{input.origin && ` · ${input.origin}`} · {input.reason || "No identity detail was recorded."}
      </li>)}</ul>
    </details>}
    {counts?.assigned_cells != null && counts.returned_cells != null
      ? <p className="text-sm">Model category decisions returned {counts.returned_cells}/{counts.assigned_cells} assigned.</p>
      : !processing && <p className="text-sm">Model assignment details are unavailable in this saved output.</p>}
    {counts?.measured_fact_cells != null && <p className="text-sm">Measured evidence in {counted(counts.measured_fact_cells,"listing-category cell")}.</p>}
    {processing && <p role="status">Assessment in progress. Verified results appear as they become available.</p>}
    <div className="flex flex-wrap gap-2">
      <button type="button" disabled={busy || processing} className={control} onClick={()=>void act("replay")}>Recheck saved evidence · no model call</button>
      {hasGaps && <button type="button" disabled={busy || processing} className={control} onClick={()=>void act("refresh")}>Collect missing sources · no model call</button>}
      {onRetry && hasGaps && <button type="button" disabled={busy || processing} className={control} onClick={()=>void act("score")}>Score eligible gaps · uses selected model</button>}
    </div>
    <ThreatCoverageSummary result={saved} />
    <ThreatRunReceipt result={saved} />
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
          const future = leading && (row.catalysts as ThreatCatalyst[] | undefined)?.find(
            catalyst => catalyst.trigger===leading.trigger && catalyst.event_date===leading.event_date);
          return <tr key={row.listing} className="border-t">
            <th scope="row"><TradingViewSymbolLink symbol={row.listing} /> <button type="button" aria-label={"Explain Threats score for "+row.listing}
              className="whitespace-nowrap py-1 text-blue-700 underline"
              onClick={() => {setActiveListing(row.listing); dialog.current?.showModal();}}>Explain score</button></th>
            {view === "Sub-scores" ? categories.map(name => <td key={name} className="px-2">{value(categoryScores[name])}</td>) :
              <><td>{value(row.stock_threat)}</td><td>{value(row.score)}</td><td className="max-w-80 px-2 py-1">
                {leading?.trigger ?? "—"}{leading?.event_date && <small className="block">{leading.event_date}{future && ` · ${horizon(future.days_until)}`}</small>}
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
        {!!catalysts?.length && <section className="mt-3"><h4 className="font-semibold">Dated catalysts at or after the decision cutoff</h4>
          <ul className="space-y-1">{catalysts.map(catalyst=><li key={`${catalyst.category}:${catalyst.source_id}:${catalyst.event_date}:${catalyst.trigger}`}>
            {catalyst.event_date} · {horizon(catalyst.days_until)} · {catalyst.category} · {catalyst.trigger}
          </li>)}</ul>
        </section>}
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
            {candidates[cat]?.length > 0 && <p>{candidates[cat].length} candidate {candidates[cat].length===1?"source":"sources"}</p>}
            {activeFacts?.[cat] && <ThreatMeasuredFacts facts={activeFacts[cat]} />}
            {reported.length > 0 && <p>Archived model value {reported.map(String).join(", ")}</p>}
            {audit.map((e,j)=><div className="mt-1 text-sm" key={j}><strong>{String(e.Disposition)}</strong> · {String(e.Scenario??"")} · {String(e["Publication timestamp"]??e["As of"]??"Date unavailable")} {e.Likelihood!=null && e.Impact!=null && <>· likelihood {String(e.Likelihood)}, impact {String(e.Impact)}</>}<p>{String(e.Rationale??"")}</p>{Boolean(e["Confidence normalized"]) && <p>Reported confidence {String(e["Confidence reported"])} · accepted as {String(e.Confidence)}</p>}{typeof e.exposure_quote==="string" && <p>Issuer exposure · {e.exposure_quote} {sourceUrl(e.exposure_url) && <a href={e.exposure_url} target="_blank" rel="noreferrer">Issuer filing</a>}</p>}{typeof e.excerpt==="string" && <details><summary>{String(e.source_title??"Source excerpt")}</summary><p>{e.excerpt}</p></details>}{sourceUrl(e.Source) && <a className="text-blue-700 underline" href={e.Source} target="_blank" rel="noreferrer">Source document</a>}</div>)}
          </section>;
        })}
      </>}
    </dialog>
  </div>;
}
