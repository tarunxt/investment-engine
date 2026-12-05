"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { StageHeader } from "@/components/scorecards/bottomFishing/StageHeader";
import { ColumnEditor, type ColumnCatalog } from "@/components/scorecards/bottomFishing/ManageColumns";
import { date as dateIST } from "@/components/scorecards/bottomFishing/model";
import { scorecardButton, scorecardPage, scorecardPanel, Status, Table } from "@/components/scorecards/ScorecardPresentation";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { StageEvidence, WorkflowStageTabs } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { StageRunComparison } from "@/components/shared/StageRunComparison";
import { readStageSection } from "@/lib/workflowStageNavigation";
import { screenerApi, usScreenerPath, type Screener } from "@/lib/screenerLibrary";
import type { apiService } from "@/services/api";

const base = screenerApi("us") + "/bottom";
const path = usScreenerPath + "/bottom";
const portfolio = "/console/indmoney-us";
const filters = [
  ["minimum_price", "Minimum price"],
  ["drawdown", "Drawdown ≥ 12%"],
  ["near_low", "Within 12% of low"],
  ["up_day", "Positive session"],
  ["reclaimed_average", "5-session average reclaimed"],
] as const;

type Listing = {
  exchange: string;
  symbol: string;
  name: string;
  outcome?: "matched" | "excluded" | "unassessed";
  close?: number;
  drawdown_percent?: number;
  prior_high?: number;
  prior_low?: number;
  prior_average?: number;
  day_change_percent?: number;
  market_cap?: number;
  price_source?: string;
  provider_errors?: Record<string, string>;
  filters?: Partial<Record<typeof filters[number][0], boolean>>;
};
type Run = {
  status: string;
  error?: string;
  market_as_of?: string;
  finished_at?: string;
  report?: {
    total: number;
    universe_size: number;
    unknown: number;
    stale?: boolean;
    source?: string;
    summary?: string;
    methodology?: string;
    rows: Listing[];
    assessments?: Listing[];
  };
};
type HistoryItem = {
  id: number;
  sequence: number | null;
  status: string;
  finished_at: string;
  market_as_of?: string;
  total?: number;
  universe_size?: number;
  unknown?: number;
};

const metrics = [
  ["Close (USD)", "close", "Recent", "price"],
  ["Drawdown", "drawdown_percent", "Historical", "price"],
  ["Market capitalization (USD)", "market_cap", "Recent", "listing"],
  ["Prior 20-session high (USD)", "prior_high", "Historical", "price"],
  ["Prior 20-session low (USD)", "prior_low", "Historical", "price"],
  ["Prior 5-session average (USD)", "prior_average", "Preceding", "price"],
  ["Day change", "day_change_percent", "Recent", "price"],
  ["Price source", "price_source", "Recent", "listing"],
] as const;
const defaults: string[] = metrics.slice(0, 2).map(([name]) => name);
const catalog: ColumnCatalog = metrics.map(([name, , period, group]) => [name, "most_used " + group, period, name]);
const categories = [["most_used", "Most Used"], ["price", "Price"], ["listing", "Listing"]];
const number = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const pending = (run: Run | null) => run?.status === "queued" || run?.status === "running";
const instrument = (row: Listing) => row.exchange + ":" + row.symbol;

function href(view = "", sequence?: number, record?: number) {
  const p = new URLSearchParams();
  if (sequence != null) p.set("sequence", String(sequence));
  if (record != null) p.set("record", String(record));
  if (view) p.set("view", view);
  return path + (p.size ? "?" + p : "");
}

function metric(row: Listing, name: string) {
  const entry = metrics.find(([label]) => label === name);
  const value = entry ? row[entry[1]] : undefined;
  if (typeof value !== "number") return value ?? "—";
  return number.format(value) + (entry?.[1].endsWith("_percent") ? "%" : "");
}

function Symbol({ row }: { row: Listing }) {
  return <TradingViewSymbolLink symbol={instrument(row)}/>;
}

export function UsBottomFishingStage({ client, card, sequence, record, view, ownerId, assigned, assignment, issue, notice, reload }: {
  client: typeof apiService;
  card?: Screener;
  sequence?: number;
  record?: number;
  view?: string;
  ownerId: number;
  assigned: boolean;
  assignment?: ReactNode;
  issue?: string;
  notice?: string;
  reload: () => void;
}) {
  const router = useRouter();
  const columnsKey = "indmoney-us:bottom-fishing:columns:" + ownerId;
  const [columns, setColumns] = useState(() => {
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(columnsKey) ?? "null");
      return Array.isArray(saved) ? [...new Set(saved.filter((name): name is string =>
        typeof name === "string" && catalog.some(([label]) => label === name)))]: defaults;
    } catch { return defaults; }
  });
  const tab = readStageSection("rule-screener", view === "stock-flow" ? "flow" : view);
  const currentView = view === "columns" ? view : tab === "output" ? "" : tab === "flow" ? "stock-flow" : tab;
  const archived = sequence != null || record != null;
  const pageHref = (v: string) => href(v, sequence, record);
  const heading = "Bottom Fishing Screener";
  return <div className={scorecardPage}>
    <StageHeader heading={heading}
      workflow={{ label: "Back to IndMoney US · Stage 2", href: portfolio + "#us-screeners" }}
      home={{ label: "IndMoney US", href: portfolio }}
      parent={{ label: "Bottom Fishing", href: path }}/>
    <WorkflowStageTabs navigation={{kind:"rule-screener",href:pageHref(""),parameter:"view"}} current={tab}/>
    {issue && <p role="alert" className="text-rose-800">{issue} <button className="underline" onClick={reload}>Retry</button></p>}
    {notice && <p role="status">{notice}</p>}
    {currentView === "columns" ? <ColumnEditor catalog={catalog} names={columns} defaults={defaults} categories={categories}
      filterLabel="Filter columns" cancelHref={pageHref("")} saveNames={async names => {
        localStorage.setItem(columnsKey, JSON.stringify(names));
        setColumns(names);
        router.push(pageHref(""));
      }}/> : currentView === "history" ? <History client={client}/> :
      <>
        {!currentView && <div className="flex flex-wrap gap-2">
          <Link className={scorecardButton} href={pageHref("columns")}>Edit Columns</Link>
          <Link className={scorecardButton} href={usScreenerPath}>Explore Screeners</Link>
          {archived && <Link className={scorecardButton} href={path}>Live results</Link>}
        </div>}
        <Results key={`${sequence ?? ""}:${record ?? ""}`} client={client} card={card} assigned={assigned}
          sequence={sequence} record={record} view={currentView} columns={columns} assignment={assignment}/>
      </>}
  </div>;
}

function Results({ client, card, assigned, sequence, record, view, columns, assignment }: {
  client: typeof apiService; card?: Screener; assigned: boolean; sequence?: number; record?: number;
  view?: string; columns: string[]; assignment?: ReactNode;
}) {
  const archived = sequence != null || record != null;
  const resultUrl = base + "/result" + (sequence != null ? "?sequence=" + sequence : record != null ? "?record=" + record : "");
  const [run, setRun] = useState<Run | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!assigned && !archived) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const result = await client.get<Run | null>(resultUrl);
        if (!alive) return;
        setRun(result);
        setError("");
        if (pending(result)) timer = setTimeout(load, 4000);
      } catch (reason) { if (alive) setError(String(reason)); }
      finally { if (alive) setBusy(false); }
    }
    void load();
    return () => { alive = false; clearTimeout(timer); };
  }, [archived, assigned, client, resultUrl, revision]);

  async function start() {
    if (busy || pending(run)) return;
    setBusy(true);
    setError("");
    try {
      setRun(await client.post<Run>(base + "/run", {}));
      setRevision(value => value + 1);
    } catch (reason) {
      setError(String(reason));
      setBusy(false);
    }
  }

  const report = run?.report;
  const runLabel = sequence != null ? "Workflow #" + sequence : record != null ? "Saved run #" + record : "";
  if (view === "inputs" || view === "rules") return <section className={scorecardPanel + " space-y-3"}>
    <h2 className="text-lg font-semibold">{view === "rules" ? "Rules & Filters" : "Inputs"}</h2>
    {runLabel && <p className="text-sm text-slate-600">{runLabel}</p>}
    {(!archived || report?.summary) ? <><p>{report?.summary ?? card?.summary}</p>
      {view === "rules" && <p>{report?.methodology ?? card?.methodology}</p>}</> : <p>
      {busy ? "Loading saved inputs…" : "This run did not record the screening inputs."}</p>}
    {!archived && assignment}
    {error && <p role="alert">{error}</p>}
  </section>;
  if (view === "coverage") return <StageEvidence title="Data Coverage" rows={[
    ["Universe", report?.universe_size], ["Matches", report?.total], ["Unassessed", report?.unknown],
    ["Source", report?.source], ["Market session", run?.market_as_of], ["Status", run?.status],
  ]}>
    {error && <p role="alert">{error}</p>}
    {run?.error && <p role="alert">{run.error}</p>}
    {report && <MissingEvidence rows={report.assessments ?? []}/>}
  </StageEvidence>;
  if (view === "duration") return <div className="space-y-3">
    <StageEvidence title="Run Details" rows={[
      ["Status", run?.status], ["Source", report?.source],
      ["Market session", run?.market_as_of], ["Finished", run?.finished_at ? dateIST(run.finished_at) : undefined],
    ]}>
      {(error || run?.error) && <p role="alert">{error || run?.error}</p>}
      {error && <button className="underline" type="button" onClick={() => setRevision(value => value + 1)}>Retry</button>}
    </StageEvidence>
    <section id="run-stage" className={scorecardPanel + " scroll-mt-24 space-y-2"}>
      {archived ? <Link className={scorecardButton} href={href("duration") + "#run-stage"}>Open current run controls</Link>
        : assigned ? <button className={scorecardButton} type="button" disabled={busy || pending(run)} onClick={() => void start()}>
          {pending(run) ? "Running…" : "Run This Stage"}</button> : assignment}
    </section>
  </div>;

  return <section className={scorecardPanel + " space-y-4"}>
    <div className="flex flex-wrap items-center gap-3">
      <h2 className="text-lg font-semibold">{view === "stock-flow" ? "Stock Flow" : archived ? "Saved query matches" : "Live query matches"}</h2>
      {runLabel && <p className="text-sm text-slate-600">{runLabel}</p>}
      {run && <Status value={run.status}/>}
      {!archived && <div className="ml-auto">
        {assigned ? <button className={scorecardButton} onClick={() => void start()} disabled={busy || pending(run)}>
          {pending(run) ? run?.status === "queued" ? "Queued" : "Running…" : "Run screener"}
        </button> : assignment}
      </div>}
    </div>
    {error && <p role="alert" className="text-rose-800">{error}{" "}
      <button className="underline" onClick={() => setRevision(value => value + 1)}>Reload</button></p>}
    {run?.error && <p role="alert" className="text-amber-900">{run.error}</p>}
    {busy && !run && (assigned || archived) && <p role="status">Loading saved output…</p>}
    {!busy && !run && !error && <p>{archived ? "This run has no saved Bottom Fishing output." : "Run this screener to see matching US stocks."}</p>}
    {report && <>
      <p className="text-sm">{report.total} {report.stale ? "prior-session matches" : "matches"} across {report.universe_size} listings · {report.unknown} unassessed
        {run.market_as_of && <> · US session {run.market_as_of.slice(0, 10)} · Candle cutoff {dateIST(run.market_as_of)} IST</>}
      </p>
      {report.source && <p className="text-sm text-slate-600">{report.source}</p>}
      {view === "stock-flow" ? <StockFlow report={report}/> : <>
        {report.rows.length > 0 && <StageCsvExport name="bottom-fishing-us" rows={report.rows}/>}
        {(report.methodology ?? card?.methodology) && <details>
          <summary className="cursor-pointer text-indigo-700">{report.methodology ? "Query used in this run" : "Current query"}</summary>
          <p className="mt-2 text-sm">{report.methodology ?? card?.methodology}</p>
        </details>}
        <Table columns={["Company", "Symbol", "Universe", ...filters.map(([, label]) => label), "All five", ...columns]}
          rows={report.rows.map(row => ({ key: instrument(row), cells: [
            row.name, <Symbol key={instrument(row)} row={row}/>, "✓ Pass",
            ...filters.map(([filter]) => row.filters?.[filter] == null ? "—" : row.filters[filter] ? "✓ Pass" : "✕ Fail"),
            "✓ Qualified (5/5)", ...columns.map(name => metric(row, name)),
          ] }))}
          empty={report.unknown ? "No confirmed matches yet. Coverage is incomplete." : "No stocks matched this query."}/>
        <MissingEvidence rows={report.assessments ?? []}/>
      </>}
    </>}
  </section>;
}

function StockFlow({ report }: { report: NonNullable<Run["report"]> }) {
  const rows = report.assessments ?? report.rows;
  return <>
    {!report.assessments && <p className="text-sm text-slate-600">This saved run retained matches and aggregate coverage.</p>}
    <Table columns={["Company", "Symbol", "Stage 2 outcome", "Filters passed", "Price source"]}
      rows={rows.map(row => ({ key: instrument(row), cells: [
        row.name, <Symbol key={instrument(row)} row={row}/>,
        row.outcome === "unassessed" ? "Unassessed" : row.outcome === "excluded" ? "Excluded" : "Matched",
        row.filters ? Object.values(row.filters).filter(Boolean).length + "/5" : "—",
        row.price_source ?? "—",
      ] }))}
      empty="No listings were recorded."/>
    <MissingEvidence rows={rows}/>
  </>;
}

function MissingEvidence({ rows }: { rows: Listing[] }) {
  const missing = rows.filter(row => row.provider_errors);
  if (!missing.length) return null;
  return <details>
    <summary className="cursor-pointer text-indigo-700">Missing query evidence ({missing.length})</summary>
    <div className="mt-2"><Table columns={["Symbol", "Provider diagnostics"]}
      rows={missing.map(row => ({ key: instrument(row), cells: [<Symbol key={instrument(row)} row={row}/>,
        Object.entries(row.provider_errors ?? {}).map(([source, issue]) => source + " · " + issue).join(" / "),
      ] }))}
      empty="No listings are missing price evidence."/></div>
  </details>;
}

function History({ client }: { client: typeof apiService }) {
  const [cursor, setCursor] = useState<number | null>(null);
  const [history, setHistory] = useState<{ items: HistoryItem[]; next_before?: number } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    setHistory(null);
    setError("");
    client.get<{ items: HistoryItem[]; next_before?: number }>(base + "/history" + (cursor ? "?before=" + cursor : ""))
      .then(value => { if (alive) setHistory(value); }).catch(reason => { if (alive) setError(String(reason)); });
    return () => { alive = false; };
  }, [client, cursor]);
  if (error) return <p role="alert">{error}</p>;
  if (!history) return <p role="status">Loading history…</p>;
  return <section className={scorecardPanel + " space-y-3"}>
    <h2 className="text-lg font-semibold">History</h2>
    <Table columns={["Saved run", "Mode", "Status", "US session", "Matches", "Unassessed"]}
      rows={history.items.map(item => ({ key: item.id, cells: [
        <Link key="run" className="text-indigo-700 underline"
          href={href("", item.sequence ?? undefined, item.sequence == null ? item.id : undefined)}>
          {dateIST(item.finished_at)} IST · #{item.sequence ?? item.id}
        </Link>,
        item.sequence == null ? "Standalone" : "OG Strategy",
        <Status key="status" value={item.status}/>,
        item.market_as_of?.slice(0, 10) ?? "—", item.total ?? "—", item.unknown ?? "—",
      ] }))}
      empty="No saved runs yet."/>
    <StageRunComparison runs={history.items.map(item => ({id:item.id,facts:{
      Status:item.status, Matches:item.total, Universe:item.universe_size, Unassessed:item.unknown, Session:item.market_as_of,
    }}))}/>
    <div className="flex gap-3">
      {cursor && <button className={scorecardButton} onClick={() => setCursor(null)}>Latest runs</button>}
      {history.next_before && <button className={scorecardButton} onClick={() => setCursor(history.next_before ?? null)}>Older runs</button>}
    </div>
  </section>;
}
