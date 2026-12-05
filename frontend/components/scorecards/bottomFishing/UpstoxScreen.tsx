"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useAuth } from "@/hooks/useAuth";
import { upstoxScreenerName, upstoxScreenerRoute } from "@/lib/screenerLibrary";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { apiService } from "@/services/api";
import { scorecardButton, scorecardPage, scorecardPanel, Status, Table } from "../ScorecardPresentation";
import { apiPath, date, num, pending, route } from "./model";
import { StageHeader } from "./StageHeader";
import { StageEvidence, WorkflowStageTabs } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { StageRunComparison } from "@/components/shared/StageRunComparison";
import { readStageSection, stageSectionHref, type StageSection } from "@/lib/workflowStageNavigation";

type Coverage = {
  universe: number;
  matched: number;
  rejected: number;
  unresolved: number;
};

const comparisonLabels = { matched: "Passed", rejected: "Failed", unresolved: "Awaiting data", unmapped: "Unmapped" };

type UpstoxScreenerResult = {
  enabled: boolean;
  status: "idle" | "queued" | "running" | "completed" | "partial" | "unavailable" | "failed";
  error?: string;
  id?: number;
  as_of?: string;
  requested_at?: string;
  finished_at?: string;
  query?: string;
  codes?: string[];
  report?: Coverage & {
    evidence_gaps?: Record<string, number>;
    warnings?: string[];
    market_sessions?: Record<string, string | null>;
    markets?: Record<string, Coverage>;
    comparison?: {
      code: string;
      listing?: string;
      name?: string;
      status: keyof typeof comparisonLabels;
      reasons: string[];
    }[];
    rows: {
      symbol: string;
      exchange: string;
      name: string;
      price?: number | null;
      price_at?: string;
      roce?: number | null;
      day_return?: number | null;
      macd?: number | null;
    }[];
  };
};

function useUpstoxScreener(owner: WorkflowOwner, record?: number) {
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const [result, setResult] = useState<UpstoxScreenerResult>();
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  const sequence = useRef(0);
  const submitting = useRef(false);
  const active = pending(result?.status);
  const invalidateRequests = useCallback(() => { sequence.current++; }, []);
  const refresh = useCallback(async () => {
    const request = ++sequence.current;
    try {
      const data = await client.get<UpstoxScreenerResult>(apiPath() + "/screen/upstox" + (record ? `?record=${record}` : ""));
      if (request === sequence.current) {
        setResult(data);
        setError("");
      }
    } catch (reason) {
      if (request === sequence.current) setError(String(reason));
    }
  }, [client, record]);

  useEffect(() => {
    const timer = setTimeout(() => void refresh(), 0);
    return () => { clearTimeout(timer); invalidateRequests(); };
  }, [invalidateRequests, refresh]);

  useEffect(() => {
    if (!active) return;
    let stopped = false;
    let timer = setTimeout(poll, 3000);
    async function poll() {
      await refresh();
      if (!stopped) timer = setTimeout(poll, 3000);
    }
    return () => { stopped = true; clearTimeout(timer); };
  }, [active, refresh]);

  async function run(codes?: string[]) {
    if (!result?.enabled || active || submitting.current) return;
    const request = ++sequence.current;
    submitting.current = true;
    setStarting(true);
    setError("");
    try {
      const data = await client.post<UpstoxScreenerResult>(apiPath() + "/screen/upstox", codes ? { codes } : {});
      if (request === sequence.current) setResult(data);
    } catch (reason) {
      if (request === sequence.current) setError(String(reason));
    } finally {
      submitting.current = false;
      setStarting(false);
    }
  }

  return { result, error, starting, active, refresh, run };
}

type ScreenerModel = ReturnType<typeof useUpstoxScreener>;

function RunControl({ model, stage = false }: { model: ScreenerModel; stage?: boolean }) {
  const { active, result, starting, run } = model;
  return <button type="button" aria-label={stage ? "Run This Stage" : `Run ${upstoxScreenerName}`} className={scorecardButton}
    disabled={!result?.enabled || active || starting} onClick={() => void run()}>
    {starting ? "Starting…" : result?.status === "queued" ? "Queued" : active ? "Running…" : stage ? "Run This Stage" : "Run"}
  </button>;
}

function RunMessages({ model }: { model: ScreenerModel }) {
  const { error, result, refresh } = model;
  return <>
    {result?.error && <p role="alert" className="break-words text-sm text-amber-900">{result.error}</p>}
    {error && <p role="alert" className="break-words text-sm text-rose-900">
      {error} <button type="button" onClick={() => void refresh()} className="underline">Refresh status</button>
    </p>}
  </>;
}

function RunStatus({ result }: { result?: UpstoxScreenerResult }) {
  return <div role="status" className="flex flex-wrap items-center gap-2 text-sm text-slate-600">
    {result ? <Status value={result.status === "idle" ? "ready" : result.status}/> : <span>Loading status…</span>}
    {result?.as_of && <span>Captured <time dateTime={result.as_of}>{date(result.as_of)} IST</time></span>}
  </div>;
}

export function UpstoxScreen({ record, view, strategy }: { record?: number; view?: string; strategy?: string } = {}) {
  const { user } = useAuth();
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const tab = readStageSection("rule-screener", view);
  const params = new URLSearchParams();
  if (strategy === "og" || strategy === "bfs") params.set("strategy",strategy);
  if (record) params.set("record",String(record));
  const navigation = {kind:"rule-screener",href:upstoxScreenerRoute + (params.size ? "?" + params : ""),parameter:"view"} as const;
  return <div className={scorecardPage}>
    <StageHeader heading={upstoxScreenerName} workflow={{ label: "Zerodha workflow", href: "/console/zerodha#bfs-screeners" }}
      home={{ label: "Zerodha India", href: "/console/zerodha" }} parent={{ label: "Bottom Fishing", href: route }}/>
    <WorkflowStageTabs navigation={navigation} current={tab}/>
    {owner && owner.id === user?.id ? tab === "history"
      ? <UpstoxHistory key={owner.generation} owner={owner}/>
      : <Results key={`${owner.generation}-${record ?? "latest"}`} owner={owner} record={record} tab={tab}/> : <p role="status">Loading account…</p>}
  </div>;
}

function Results({ owner, record, tab }: { owner: WorkflowOwner; record?: number; tab: StageSection }) {
  const model = useUpstoxScreener(owner, record);
  const [comparisonInput, setComparisonInput] = useState("");
  const { result } = model;
  const report = result?.report;
  const codes = [...new Set(comparisonInput.trim().toUpperCase().split(/[\s,]+/).filter(Boolean))];
  const invalidCodes = codes.length > 50 || codes.some(code => !/^(?:NSE:|BSE:)?[A-Z0-9&._-]{1,64}$/.test(code));
  const gaps = Object.entries(report?.evidence_gaps ?? {}).sort((a, b) => b[1] - a[1]);
  const sessions = Object.entries(report?.market_sessions ?? {});
  const markets = Object.entries(report?.markets ?? {});
  const counts = report && {
    "Eligible listings": report.universe,
    Evaluated: report.matched + report.rejected,
    "Confirmed matches": report.matched,
    "Awaiting data": report.unresolved,
  };
  if (tab === "inputs" || tab === "rules") return <StageEvidence title={tab === "inputs" ? "Inputs" : "Rules & Filters"} rows={[
    ["Provider", "Upstox"], ["Market data (IST)", result?.as_of ? date(result.as_of) : undefined],
    ["Comparison listings", result?.codes?.join(", ")],
  ]}>
    <RunMessages model={model}/>
    {result?.query && <pre className="whitespace-pre-wrap break-words text-sm">{result.query}</pre>}
  </StageEvidence>;
  if (tab === "coverage" || tab === "flow") return <StageEvidence title={tab === "coverage" ? "Data Coverage" : "Stock Flow"}
    rows={counts ? [...Object.entries(counts), ["Excluded", report?.rejected]] : []}>
    <RunMessages model={model}/>
    {gaps.length > 0 && <ul className="list-disc pl-5 text-sm">{gaps.map(([field, count]) => <li key={field}>{field} · {count}</li>)}</ul>}
  </StageEvidence>;
  if (tab === "duration") return <div className="space-y-3">
    <StageEvidence title="Run Details" rows={[
      ["Run", result?.id], ["Status", result?.status],
      ["Requested (IST)", result?.requested_at ? date(result.requested_at) : undefined],
      ["Finished (IST)", result?.finished_at ? date(result.finished_at) : undefined],
    ]}><RunMessages model={model}/></StageEvidence>
    <div id="run-stage" className="scroll-mt-24">
      {record ? <Link className={scorecardButton} href={stageSectionHref({kind:"rule-screener",href:upstoxScreenerRoute,parameter:"view"},"duration") + "#run-stage"}>Open current run controls</Link>
        : <RunControl model={model} stage/>}
    </div>
  </div>;
  return <section className={`${scorecardPanel} space-y-4`} aria-label="Upstox screener results">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <RunStatus result={result}/>
      {record ? <Link href={upstoxScreenerRoute} className={scorecardButton}>Open standalone screener</Link> : <RunControl model={model}/>}
    </div>
    <RunMessages model={model}/>
    {report && (report.rows.length > 0 || !!report.comparison?.length) &&
      <StageCsvExport name="bottom-fishing-upstox" rows={report.comparison ?? report.rows}/>}
    {result?.status === "idle" && <p className="text-sm text-slate-600">Runs the saved Bottom Fishing query using Upstox market and company data.</p>}
    {!record && result?.enabled && <details className="space-y-2 text-sm">
      <summary className="cursor-pointer font-semibold">Compare stock lists</summary>
      <form className="space-y-2" onSubmit={event => { event.preventDefault(); if (codes.length && !invalidCodes) void model.run(codes); }}>
        <label className="block" htmlFor="upstox-comparison">Stock symbols or BSE codes</label>
        <textarea id="upstox-comparison" className="w-full rounded border border-slate-300 p-2" rows={3} maxLength={3500}
          value={comparisonInput} onChange={event => setComparisonInput(event.target.value)}
          aria-describedby="upstox-comparison-help"/>
        <p id="upstox-comparison-help" className={invalidCodes ? "text-rose-800" : "text-slate-600"}>
          Enter up to 50 codes separated by commas or spaces.
        </p>
        <button type="submit" className={scorecardButton} disabled={!codes.length || invalidCodes || model.active || model.starting}>Compare stocks</button>
      </form>
    </details>}
    {result?.query && <details className="text-sm">
      <summary className="cursor-pointer font-semibold">Saved query</summary>
      <pre className="mt-2 whitespace-pre-wrap break-words text-slate-700">{result.query}</pre>
    </details>}
    {report && counts && <>
      {sessions.length > 0 && <dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-slate-700">
        {sessions.map(([venue, day]) => <div key={venue} className="flex gap-2">
          <dt>{venue} market session</dt>
          <dd className="font-semibold">{day ? <time dateTime={day}>{day}</time> : "Unavailable"}</dd>
        </div>)}
      </dl>}
      <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        {Object.entries(counts).map(([label, value]) =>
          <div key={label} className="rounded-lg bg-slate-50 p-3">
            <dt className="text-slate-600">{label}</dt>
            <dd className="text-lg font-semibold tabular-nums">{num(value)}</dd>
          </div>)}
      </dl>
      {report.warnings && report.warnings.length > 0 && <ul aria-label="Data provider warnings"
        className="list-disc space-y-1 rounded-lg bg-amber-50 p-3 pl-7 text-sm text-amber-950">
        {report.warnings.map(warning => <li key={warning}>{warning}</li>)}
      </ul>}
      {markets.length > 0 && <details className="space-y-2 text-sm">
        <summary className="cursor-pointer font-semibold">Coverage by exchange</summary>
        <Table columns={["Exchange", "Eligible", "Evaluated", "Matches", "Pending"]}
          rows={markets.map(([venue, market]) => ({ key: venue, cells: [venue, market.universe,
            market.matched + market.rejected, market.matched, market.unresolved] }))} empty="No exchange coverage recorded."/>
      </details>}
      {gaps.length > 0 && <details className="text-sm">
        <summary className="cursor-pointer font-semibold">Missing data by field</summary>
        <ul className="mt-2 list-disc space-y-1 pl-5">{gaps.map(([field, count]) => <li key={field}>{field} · {num(count)}</li>)}</ul>
      </details>}
      {report.comparison ? <section aria-label="Stock comparison results" className="space-y-2">
        <h2 className="font-semibold">{num(report.comparison.length)} stocks compared</h2>
        <Table columns={["Source code", "Upstox listing", "Company", "Outcome", "Failed filters or missing data"]}
          rows={report.comparison.map(row => ({ key: row.code, cells: [row.code, row.listing ?? "—", row.name ?? "—",
            comparisonLabels[row.status], row.reasons.join(" · ") || "—"] }))} empty="No comparison rows recorded."/>
      </section> : <Table columns={["Company", "Symbol", "Price (₹)", "Quote time (IST)", "Day return (%)", "ROCE (%)", "MACD"]}
        rows={report.rows.map(row => {
          const symbol = `${row.exchange}:${row.symbol}`;
          return { key: symbol, cells: [row.name, symbol, num(row.price), date(row.price_at), num(row.day_return), num(row.roce), num(row.macd)] };
        })} empty={report.unresolved ? "No matches confirmed so far." : "No listings matched this query."}/>}
    </>}
  </section>;
}

type UpstoxHistoryPage = { items: (Coverage & { id: number; status: string; as_of?: string; finished_at?: string })[];
  next_before?: number; error?: string };

function UpstoxHistory({owner}: {owner: WorkflowOwner}) {
  const client = useMemo(() => workflowOwnedApi(apiService,owner),[owner]);
  const [cursor, setCursor] = useState<number>();
  const [value, setValue] = useState<UpstoxHistoryPage>();
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    client.get<UpstoxHistoryPage>(apiPath() + "/screen/upstox/history" + (cursor ? "?before=" + cursor : "")).then(data => {
      if (active) { setValue(data); setError(""); }
    }).catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  },[client,cursor]);
  return <StageEvidence title="History">
    {(error || value?.error) && <p role="alert">{error || value?.error}</p>}
    {!value && !error && <p role="status">Loading saved Upstox runs…</p>}
    {value && <>
      <Table columns={["Run", "Status", "Market data", "Matched", "Unresolved"]} empty="No Upstox runs saved yet."
        rows={value.items.map(run => ({key:run.id,cells:[
          <Link key="run" href={upstoxScreenerRoute+"?record="+run.id} className="text-indigo-700 underline">#{run.id}</Link>,
          run.status, run.as_of ? date(run.as_of) : "—", run.matched ?? "—", run.unresolved ?? "—",
        ]}))}/>
      <StageRunComparison runs={value.items.map(run => ({id:run.id,facts:{
        Status:run.status, Universe:run.universe, Matched:run.matched, Rejected:run.rejected, Unresolved:run.unresolved,
      }}))}/>
      <div className="flex gap-2">
        {cursor && <button type="button" className={scorecardButton} onClick={() => setCursor(undefined)}>Latest runs</button>}
        {value.next_before && <button type="button" className={scorecardButton} onClick={() => setCursor(value.next_before)}>Older runs</button>}
      </div>
    </>}
  </StageEvidence>;
}
