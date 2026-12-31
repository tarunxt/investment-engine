"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { CredxPopup } from "./BasketMetricPopup";
import styles from "./BasketMetricPopup.module.css";
import { SortableDataTable } from "./shared/SortableDataTable";
import { apiService } from "@/services/api";
import type { BasketScoreHistory, WorkflowFinalObservation as Score, WorkflowScoreChartData, workflowFinalMean } from "@/lib/basketDisplayCalculations";

const day = 86_400_000;
const dayIST = (time: number) => Math.floor((time + 19_800_000) / day);
const stamp = new Intl.DateTimeFormat("en-IN", {timeZone:"Asia/Kolkata", day:"2-digit", month:"short", year:"numeric", hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false});
const date = new Intl.DateTimeFormat("en-IN", {timeZone:"Asia/Kolkata", day:"numeric", month:"short"});
const num = (n?: number | null) => n == null ? "Unavailable" : n.toLocaleString("en-IN", {maximumFractionDigits:12});
const latest = (a: Score, b: Score) => Date.parse(b.covered_at) - Date.parse(a.covered_at) || b.sequence - a.sequence;
const link = "text-[var(--metric-accent)] underline underline-offset-2";
type TableRow = {end: number; score?: Score};
export const workflowStamp = (iso: string) => stamp.format(Date.parse(iso)) + " IST";

function ScoreTable({rows, onSelect}: {rows: TableRow[]; onSelect: (score: Score) => void}) {
  return <SortableDataTable><thead><tr><th>24 hours ending (IST)</th><th>Workflow · recorded at (IST)</th><th>Score / 100</th></tr></thead>
    <tbody>{rows.map(({end,score}) => <tr key={score ? "run"+score.sequence : end}>
      <td data-sort-value={end}>{stamp.format(end)}</td>
      <td data-sort-value={score ? Date.parse(score.covered_at) : ""}>{score ? <>{"#"+score.sequence+" · "+stamp.format(Date.parse(score.covered_at))}
        <small className="block">{score.currentBasket ? "Current basket · " : ""}{score.source === "analysis_only" ? "Analysis only · " : score.source === "published" ? "Published · " : ""}{score.calculation?.investor_profile ?? "Custom weights"} · {score.calculation?.formula_version ?? "Legacy formula"}</small></> : "No saved score"}</td>
      <td data-sort-value={score?.score}>{score ? <button type="button" className={link} aria-haspopup="dialog" onClick={()=>onSelect(score)}>{num(score.score)}</button> : "—"}</td>
    </tr>)}</tbody></SortableDataTable>;
}

type Point = WorkflowScoreChartData["scores"][number];
type Purchase = WorkflowScoreChartData["purchases"][number];

function ChartRange({asOf,symbol,exchange,peers}: {asOf:string;symbol:string;exchange:string;peers:string}) {
  const [period,setPeriod] = useState("3m");
  const [retry,setRetry] = useState(0);
  const request = useMemo(() => ({ symbol, exchange, period, as_of: asOf, peers }), [symbol, exchange, period, asOf, peers]);
  const [result,setResult] = useState<{request: typeof request; data?: WorkflowScoreChartData; error?: string}>();
  useEffect(() => {
    const controller = new AbortController();
    void apiService.getWorkflowScoreChart(request, controller.signal).then(data => {
      if (!controller.signal.aborted) setResult({ request, data });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setResult({ request, error: error instanceof Error ? error.message : "Could not load chart." });
    });
    return () => controller.abort();
  }, [request, retry]);
  const current = result?.request === request ? result : undefined;
  return <figure className="my-4"><div className="flex flex-wrap items-center justify-between gap-2">
    <figcaption className="font-semibold">Workflow scores by day (IST)</figcaption>
    <label>Chart range <select className="rounded border p-1" value={period} onChange={e=>setPeriod(e.target.value)}>
      <option value="5d">5 days</option><option value="1m">1 month</option><option value="3m">3 months</option>
      <option value="6m">6 months</option><option value="1y">1 year</option>
    </select></label></div>
    {current?.data ? <WorkflowScorePlot data={current.data} showPurchases={exchange === "NSE" || exchange === "BSE"}/> : current?.error ? <p role="alert">{current.error} <button className={link} onClick={()=>{setResult(undefined);setRetry(v=>v+1);}}>Retry chart</button></p> : <p role="status">Loading chart…</p>}
  </figure>;
}

export function WorkflowScorePlot({data, showPurchases=true}: {data: WorkflowScoreChartData; showPurchases?:boolean}) {
  const [hover,setHover] = useState<string|null>(null);
  const [pinned,setPinned] = useState<string|null>(null);
  const rows = data.scores, last=dayIST(Date.parse(data.end)), first=dayIST(Date.parse(data.start));
  const buys = new Map<string,Purchase[]>();
  for(const purchase of data.purchases) {
    const items = buys.get(purchase.date) ?? [];
    items.push(purchase);
    buys.set(purchase.date,items);
  }
  const tickCount = Math.min(7, last-first+1);
  const tickDays = Array.from({length:tickCount}, (_,i)=>last-Math.round(i*(last-first)/Math.max(1,tickCount-1)));
  const plotted = new Map<string,Point[]>();
  for (const row of rows) {
    const key = dayIST(Date.parse(row.covered_at))+":"+row.score;
    const points = plotted.get(key) ?? [];
    points.push(row);
    plotted.set(key,points);
  }
  const x = (d:number) => 48 + (last-d)*422/Math.max(1,last-first);
  const y = (score:number) => 151-1.24*score;
  const key = pinned ?? hover ?? "";
  const active = plotted.get(key), purchases = buys.get(key);
  const popup = useRef<HTMLElement>(null);
  const close = () => {setPinned(null);setHover(null);};
  useEffect(()=>{
    if(!key)return;
    const outside = (event:PointerEvent)=>{
      if(event.target instanceof Node && !popup.current?.contains(event.target))close();
    };
    const escape = (event:KeyboardEvent)=>{if(event.key==="Escape"){event.stopPropagation();close();}};
    document.addEventListener("pointerdown",outside,true);document.addEventListener("keydown",escape,true);
    return ()=>{document.removeEventListener("pointerdown",outside,true);document.removeEventListener("keydown",escape,true);};
  },[key]);
  const marker = (id:string) => ({
    role:"button", tabIndex:0, className:"cursor-pointer",
    onMouseEnter:()=>{setPinned(null);setHover(id);}, onFocus:()=>setHover(id),
    onClick:()=>setPinned(id), onKeyDown:(e:React.KeyboardEvent)=>{
      if(e.key==="Enter" || e.key===" "){e.preventDefault();setPinned(id);}
    }
  });
  return <div className="relative" onMouseLeave={()=>setHover(null)}>
    <svg viewBox="0 0 510 187" className="w-full" role="group" aria-label="Workflow final scores from 0 to 100 by IST date, newest day on the left">
      <text x="6" y="13" fill="currentColor" fontSize="10">Score / 100</text>
      {[0,25,50,75,100].map(t=><g key={t}><line x1="45" x2="475" y1={y(t)} y2={y(t)} stroke="var(--metric-line)"/><text x="36" y={y(t)+4} textAnchor="end" fill="currentColor" fontSize="11">{t}</text></g>)}
      {tickDays.map(d=><g key={d}>
        <line x1={x(d)} x2={x(d)} y1="27" y2="151" stroke="var(--metric-line)" strokeDasharray="2 3"/>
        <text x={x(d)} y="173" textAnchor="middle" fill="currentColor" fontSize="11">{date.format(d*day)}</text>
      </g>)}
      {Array.from(buys,([d])=><text key={d} {...marker(d)} aria-label={"Delivery purchases on "+d} x={x(dayIST(Date.parse(d)))} y="22" textAnchor="middle" fill="#2563eb" fontSize="17">★</text>)}
      {Array.from(plotted,([key,points])=><g key={key} {...marker(key)} aria-label={points.map(p=>"Workflow "+p.sequence+", "+workflowStamp(p.covered_at)+", score "+num(p.score)).join(". ")}>
        <title>{points.map(row=>"#"+row.sequence+" · "+workflowStamp(row.covered_at)+" · "+num(row.score)).join("\n")}</title>
        <circle cx={x(dayIST(Date.parse(points[0].covered_at)))} cy={y(points[0].score)} r="4" fill="var(--metric-accent)"/>
        {points.length>1 && <text x={x(dayIST(Date.parse(points[0].covered_at)))+6} y={y(points[0].score)-3} fill="currentColor" fontSize="10">×{points.length}</text>}
      </g>)}
    </svg>
    {(active || purchases) && <aside ref={popup} aria-label={active?"Saved score calculation":"Delivery purchase details"} className="absolute z-10 max-h-64 w-[min(28rem,98%)] overflow-auto rounded-lg border border-slate-200 bg-white p-3 text-xs shadow-lg"
      style={{[x(dayIST(Date.parse(active?.[0].covered_at ?? key)))>245?"right":"left"]:"1%",top:active?Math.max(12,y(active[0].score)/187*85)+"%":"13%"}}>
      <button type="button" className="float-right px-2" aria-label={active?"Close score calculation":"Close purchase details"} onClick={close}>×</button>
      {active?.map(row=><section key={row.sequence}><strong>Workflow #{row.sequence} · {workflowStamp(row.covered_at)}</strong><ScoreCalculation row={row}/></section>)}
      {purchases?.map((p,i)=><section key={p.listing+i}><strong>{p.listing} · Delivery purchase · {p.date} (IST)</strong>
        <p>Quantity {num(p.quantity)} · Average buy price {p.price==null?"Unavailable":"₹"+num(p.price)}</p>
        <p>Gross purchase amount {p.amount==null?"Unavailable":"₹"+num(p.amount)}</p>
        <p>Fill time unavailable in Kite day positions.</p>
        {p.captured_at && <p>Snapshot recorded {workflowStamp(p.captured_at)}</p>}</section>)}
    </aside>}
    {!rows.length && <p>No saved scores in this range.</p>}
    {showPurchases && <small><span className="text-blue-600">★</span> Delivery buys recorded in saved Kite day positions</small>}
  </div>;
}

export function WorkflowMeanCalculation({history, mean, symbol, exchange, peers="", onSelect}: {
  history: BasketScoreHistory; mean: ReturnType<typeof workflowFinalMean>; symbol: string; exchange: string; peers?:string; onSelect: (score: Score)=>void;
}) {
  const [open,setOpen] = useState(false);
  const [older,setOlder] = useState<Score[]>();
  const [error,setError] = useState("");
  const [attempt,setAttempt] = useState(0);
  const analysis = history.basis === "analysis_workflow_final";
  const { as_of: asOf, window_start: before } = history;
  const end = Date.parse(asOf);
  const start = Date.parse(before);
  useEffect(() => {
    if (!open || older !== undefined) return;
    const controller = new AbortController();
    void apiService.getOlderWorkflowScores({ symbol, exchange, before, as_of: asOf }, controller.signal).then(rows => {
      if (!controller.signal.aborted) setOlder(rows);
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setError(error instanceof Error ? error.message : "Could not load older scores.");
    });
    return () => controller.abort();
  }, [open, older, symbol, exchange, before, asOf, attempt]);
  const rows = mean.rows.slice().sort(latest);
  const bucketEnd = (iso:string) => start + Math.ceil((Date.parse(iso)-start)/day)*day;
  const groups = new Map<number, TableRow[]>();
  const included = new Set(rows.map(row => row.sequence));
  const unavailable=(history.workflow_finals ?? []).filter(row=>row.exchange===exchange && row.symbol===symbol && row.score==null && !included.has(row.sequence));
  for (const score of [...rows,...unavailable].sort(latest)) {
    const bucket = bucketEnd(score.covered_at);
    const items = groups.get(bucket) ?? [];
    items.push({end:bucket,score});
    groups.set(bucket,items);
  }
  const table = Array.from({length:history.days},(_,i)=>groups.get(end-i*day) ?? [{end:end-i*day}]).flat();
  table.sort((a,b)=>Number(Boolean(b.score))-Number(Boolean(a.score)));
  return <section aria-label="Workflow mean calculation">
    <h3>Scores in the {history.days}-day window</h3>
    <p>{analysis ? "The mean uses original saved scores, with one score per workflow. Analysis-only scores are provisional."
      : "Historical scores use the current Strategy Risk & Horizon settings and each workflow’s saved evidence."} {rows.some(row => row.currentBasket) && "This basket contributes its displayed score once."}</p>
    <ScoreTable rows={table} onSelect={onSelect}/>
    {mean.score != null && <p><strong>Mean</strong> = ({mean.rows.map(r=>num(r.score)).join(" + ")}) ÷ {rows.length} = {num(mean.sum)} ÷ {rows.length} = <strong>{num(mean.score)}</strong> / 100.</p>}
    {analysis && <p className="mt-4">The chart and older scores show published history under the current Strategy Risk &amp; Horizon settings.</p>}
    <ChartRange asOf={history.as_of} symbol={symbol} exchange={exchange} peers={peers}/>
    <button type="button" className={link} aria-expanded={open} onClick={()=>setOpen(!open)}>{open ? "Hide older scores" : "Show older scores"}</button>
    {open && <div className="mt-3"><h3>Previous 20 saved scores</h3>
      {older ? older.length ? <ScoreTable rows={older.map(score=>({end:bucketEnd(score.covered_at),score}))} onSelect={onSelect}/> : <p>No earlier score was saved for this listing.</p>
        : error ? <p role="alert">{error} <button className={link} onClick={()=>{setError("");setAttempt(n=>n+1);}}>Retry</button></p> : <p role="status">Loading older scores…</p>}
    </div>}
  </section>;
}

export function WorkflowScoreDetail({row,onClose}: {row: Score; onClose: ()=>void}) {
  return <CredxPopup title="Workflow final score calculation" eyebrow={row.exchange+":"+row.symbol+" / Workflow #"+row.sequence} details onClose={onClose}
    footerNote={workflowStamp(row.covered_at)} footer={<button type="button" className={styles.button} onClick={onClose}>Back to scores</button>}>
    <ScoreCalculation row={row}/>
  </CredxPopup>;
}

function ScoreCalculation({row}:{row:Score}) {
  const calc = row.calculation;
  const weighted = calc?.kind==="weighted" || calc?.kind==="coverage" || calc?.kind==="mean";
  const terms = calc?.terms ?? [];
  const used = terms.filter(t=>t.score!=null && t.weight!=null && t.weight>0);
  const base = calc?.rationale ?? calc?.mean_action;
  const legacyParts = base == null ? [] : [
    [Math.max(-3,Math.min(3,base))*100/6+50,98],
    ...(calc?.pairwise!=null ? [[calc.pairwise,1]] : []),
    ...(calc?.threat!=null ? [[100-calc.threat,1]] : [])];
  return <div className={styles.calculation}><h3>{num(row.score)} / 100</h3>
      {calc?.kind==="coverage" && <><p>{calc.investor_profile ?? "Custom weights"} · {calc.formula_version} · {num(calc.divisor)}% evidence coverage</p>
        <p>Points = (score used − 50) × effective weight ÷ 100.</p><p>{row.score==null?"Insufficient saved scorecard evidence.":"Final = 50 + ("+terms.map(t=>num(t.points)).join(" + ")+") = "+num(row.score)+"."}</p></>}
      {terms.length>0 && <div className="overflow-x-auto"><table><thead><tr><th>{weighted ? "Scorecard" : "Saved factor"}</th>{calc?.kind==="coverage" && <><th>Raw / 100</th><th>Assigned %</th><th>Evidence %</th></>}<th>{weighted ? "Score used / 100" : "Score"}</th><th>{calc?.kind==="coverage" || calc?.kind==="mean" ? "Effective weight (%)" : weighted ? "Assigned weight (%)" : "Multiplier"}</th>{calc?.kind==="coverage" && <th>Points</th>}</tr></thead>
        <tbody>{terms.map(t=><tr key={t.name}><td className="capitalize">{t.name}</td>{calc?.kind==="coverage" && <><td>{num(t.raw)}</td><td>{num(t.assigned)}</td><td>{num(t.evidence==null?null:t.evidence*100)}</td></>}<td>{num(t.score)}</td><td>{num(t.weight)}</td>{calc?.kind==="coverage" && <td>{num(t.points)}</td>}</tr>)}</tbody></table></div>}
      {calc?.kind==="weighted" && used.length>0 && !!calc?.divisor && <p>Final = ({used.map(t=>num(t.score)+" × "+num(t.weight)).join(" + ")}) ÷ {num(calc.divisor)} = <strong>{num(row.score)} / 100</strong>.</p>}
      {calc?.kind==="mean" && used.length>0 && <p>Final = ({used.map(t=>num(t.score)).join(" + ")}) ÷ {used.length} = <strong>{num(row.score)} / 100</strong>.</p>}
      {!weighted && calc?.kind==="signed" && <>
        {calc.rationale!=null && <p>Saved rationale score = {num(calc.rationale)}{calc.divisor!=null && " (divisor "+num(calc.divisor)+")"}.</p>}
        {legacyParts.length>0 && <p>Base score / 100 = (clamp({num(base)}, −3, 3) + 3) × 100 ÷ 6 = {num(legacyParts[0][0])}.</p>}
        {calc.pairwise!=null && <p>Pairwise = {num(calc.pairwise)} / 100.</p>}
        {calc.threat!=null && <p>Stock safety = 100 − {num(calc.threat)} = {num(100-calc.threat)} / 100.</p>}
        {legacyParts.length>1 && <p>Weighted score = ({legacyParts.map(([v,w])=>num(v)+" × "+w).join(" + ")}) ÷ {legacyParts.reduce((s,[,w])=>s+w,0)} = {num(row.score)} / 100.</p>}
        {calc.signed!=null && legacyParts.length<=1 && <p>Final = (clamp({num(calc.signed)}, −3, 3) + 3) × 100 ÷ 6 = {num(row.score)} / 100.</p>}
      </>}
      {!terms.length && <p>This capture has no saved individual scorecard values.</p>}
    </div>;
}
