"use client";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import Link from "next/link";
import { useEffect, useState } from "react";
import type { apiService } from "@/services/api";
import { screenerApi, screenerHref, type Screener, type Strategy } from "@/lib/screenerLibrary";
import { StageEvidence, WorkflowStageTabs } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { StageRunComparison } from "@/components/shared/StageRunComparison";
import { readStageSection, stageSectionHref } from "@/lib/workflowStageNavigation";
import { scorecardButton, Table } from "@/components/scorecards/ScorecardPresentation";

type Run = {
  status: "queued" | "running" | "partial" | "completed" | "failed";
  market_as_of?: string;
  finished_at?: string;
  error?: string;
  report?: { total: number; universe_size: number; unknown: number; source?: string;
    rows: {symbol: string; exchange: string; name: string; close?: number; drawdown_percent?: number}[] };
};
type HistoryPage = { items: {id:number;status:string;market_as_of?:string;finished_at?:string;matches?:number;unassessed?:number}[]; next_before?: number };

export function ScreenerResults({ id, client, market = "india", strategy = "og", sequence, record, card, section }: {
  id: string; client: typeof apiService; market?: "india" | "us"; sequence?: number;
  strategy?: Strategy; record?: number; card?: Screener; section?: string;
}) {
  const custom = id.startsWith("custom-");
  const root = screenerHref(strategy,id,market);
  const recordLink = (id: number) => root + (root.includes("?") ? "&" : "?") + "record=" + id;
  const navigation = {kind:"rule-screener",href:record ? recordLink(record) : root,parameter:"view"} as const;
  const tab = readStageSection("rule-screener",section);
  const base = screenerApi(market) + "/" + id;
  const resultUrl = base + "/result" + (record ? "?record=" + record : sequence == null ? "" : "?sequence=" + sequence);
  const [run, setRun] = useState<Run | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [limit, setLimit] = useState(50);
  const [before,setBefore] = useState<number>();
  const [history,setHistory] = useState<HistoryPage>();
  const [historyError,setHistoryError] = useState("");
  const pending = run?.status === "queued" || run?.status === "running";
  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const result = await client.get<Run | null>(resultUrl);
        if (!current) return;
        setRun(result); setError("");
        if (result?.status === "queued" || result?.status === "running") timer = setTimeout(read, 4000);
      } catch (reason) { if (current) setError(String(reason)); }
      finally { if (current) setBusy(false); }
    }
    void read();
    return () => { current = false; clearTimeout(timer); };
  }, [resultUrl, client, retry]);
  useEffect(() => {
    if (!custom || tab !== "history") return;
    let active = true;
    client.get<HistoryPage>(screenerApi(market) + "/custom/" + id + "/history" + (before ? "?before=" + before : "")).then(data => {
      if (active) { setHistory(data); setHistoryError(""); }
    }).catch(reason => { if (active) setHistoryError(String(reason)); });
    return () => { active = false; };
  },[client,custom,tab,market,id,before]);
  async function start() {
    if (busy || pending) return;
    setBusy(true); setError(""); setLimit(50);
    try {
      const launch = strategy === "bfs" ? screenerApi(market) + "/bfs/" + id + "/run" : base + "/run";
      setRun(await client.post<Run>(launch, {}));
      setRetry(value => value + 1);
    } catch (reason) { setError(String(reason)); setBusy(false); }
  }
  const report = run?.report;
  const archived = sequence != null || record != null;
  const showOutput = !custom || tab === "output";
  return <>
  {custom && <WorkflowStageTabs navigation={navigation} current={tab}/>}
  {custom && tab === "inputs" && <StageEvidence title="Inputs" rows={[
    ["Market",market], ["Source",report?.source], ["Session",run?.market_as_of], ["Universe",report?.universe_size],
  ]}>{card?.summary && <p>{card.summary}</p>}</StageEvidence>}
  {custom && tab === "rules" && <StageEvidence title="Rules & Filters">
    <pre className="whitespace-pre-wrap break-words text-sm">{card?.query}</pre>
    {card?.latest_results && <p>Requires the latest completed quarter’s results.</p>}
  </StageEvidence>}
  {custom && (tab === "coverage" || tab === "flow" || tab === "duration") && <StageEvidence title={tab === "coverage" ? "Data Coverage" : tab === "flow" ? "Stock Flow" : "Run Details"} rows={[
    ["Status",run?.status],["Universe",report?.universe_size],["Matched",report?.total],["Unassessed",report?.unknown],
    ["Market data",run?.market_as_of],["Finished",run?.finished_at],
  ]}>
    {tab === "duration" && <div id="run-stage" className="scroll-mt-24">
      {archived ? <Link className={scorecardButton} href={stageSectionHref({...navigation,href:root},"duration") + "#run-stage"}>Open current run controls</Link>
        : <button className={scorecardButton} type="button" onClick={() => void start()} disabled={busy || pending}>{pending ? "Running…" : "Run This Stage"}</button>}
    </div>}
  </StageEvidence>}
  {custom && tab === "history" && <StageEvidence title="History">
    {historyError && <p role="alert">{historyError}</p>}
    {!history && !historyError && <p role="status">Loading screener history…</p>}
    {history && <>
      <Table columns={["Run","Status","Market data","Matches","Unassessed"]} empty="No screener results saved yet."
        rows={history.items.map(item => ({key:item.id,cells:[
          <Link key="record" className="text-indigo-700 underline" href={recordLink(item.id)}>#{item.id}</Link>,
          item.status,item.market_as_of ?? "—",item.matches ?? "—",item.unassessed ?? "—",
        ]}))}/>
      <StageRunComparison runs={history.items.map(item => ({id:item.id,facts:{
        Status:item.status,Matches:item.matches,Unassessed:item.unassessed,Session:item.market_as_of,
      }}))}/>
      {before && <button type="button" className={scorecardButton} onClick={() => setBefore(undefined)}>Latest runs</button>}
      {history.next_before && <button type="button" className={scorecardButton} onClick={() => setBefore(history.next_before)}>Older runs</button>}
    </>}
  </StageEvidence>}
  <section className="space-y-3 border-t pt-4">
    {showOutput && <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-lg font-semibold">Stage 2 matches</h2>
      {!archived && <button onClick={() => void start()} disabled={busy || pending} className="rounded-lg bg-indigo-700 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">{pending ? (run.status === "queued" ? "Queued" : "Running…") : "Run screener"}</button>}
      {sequence != null && pending && <p role="status">Workflow #{sequence} · {run.status}</p>}
    </div>}
    {error && <p role="alert" className="text-rose-800">{error} <button className="underline" onClick={() => setRetry(n => n+1)}>Reload</button></p>}
    {run?.error && <p role="alert" className="text-rose-800">{run.error}</p>}
    {showOutput && !error && !busy && !run && <p className="text-sm text-slate-600">{sequence != null
      ? "This workflow has no saved Bottom Fishing run."
      : market === "us" ? "Run this screener to see matching US stocks." : "Run this query to see matching NSE and BSE stocks."}</p>}
    {showOutput && report && <><p className="text-sm">{report.total} matches across {report.universe_size} listings · {report.unknown} with incomplete data
      {run?.market_as_of && " · " + (market === "us" ? "US session " + run.market_as_of.slice(0, 10)
        : new Date(run.market_as_of).toLocaleString("en-IN", {timeZone:"Asia/Kolkata"}) + " IST")}</p>
      {report.source && <p className="text-sm text-slate-600">{report.source}</p>}
      {!!report.rows.length && <StageCsvExport name="screener-results" rows={report.rows}/>}
      {report.rows.length > 0 && <div className="overflow-x-auto"><SortableDataTable className="w-full text-left text-sm"><thead><tr>
        <th scope="col">Listing</th><th scope="col">Company</th>{market === "us" && <><th scope="col">Close (USD)</th><th scope="col">Drawdown</th></>}</tr></thead><tbody>{report.rows.slice(0,limit).map(row =>
          <tr key={row.exchange+":"+row.symbol} className="border-t"><td className="py-2">{row.exchange}:{row.symbol}</td><td>{row.name}</td>
            {market === "us" && <><td>{row.close?.toFixed(2) ?? "—"}</td><td>{row.drawdown_percent == null ? "—" : row.drawdown_percent.toFixed(2) + "%"}</td></>}</tr>)}</tbody></SortableDataTable></div>}
      {report.rows.length > limit && <button className="text-sm text-indigo-700 underline" onClick={() => setLimit(n => n+50)}>Show more matches</button>}
    </>}
  </section></>;
}
