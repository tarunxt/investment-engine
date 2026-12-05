"use client";

import Link from "next/link";
import { useEffect, useId, useState, type ReactNode } from "react";
import { scorecardButton, scorecardPanel, Table } from "@/components/scorecards/ScorecardPresentation";
import { StageEvidence, WorkflowStageTabs } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { StageRunComparison } from "@/components/shared/StageRunComparison";
import { readStageSection, type StageSection } from "@/lib/workflowStageNavigation";
import { ClosingProgress } from "@/components/scorecards/bottomFishing/ClosingProgress";
import { date } from "@/components/scorecards/bottomFishing/model";
import { bulkScreenerHref, bulkScreenerName, type Strategy } from "@/lib/screenerLibrary";
import { ScreenMetrics } from "./ScreenMetrics";
import {
  bulkBusy, bulkCanRun, bulkEndpoint, bulkMatchCount, bulkStatusLabel, useBulkScreener,
  type BulkClient, type BulkHistoryItem, type BulkMarket, type PrivateWatchlist,
} from "./useBulkScreener";

type HistoryPage = { items: BulkHistoryItem[]; next_before?: number | null };

export function BulkScreenerStage({ client, market, strategy, view, record, sequence, back, boardName, assignment,
  problem, notice }: {
  client: BulkClient; market: BulkMarket; strategy: Strategy; view?: string; record?: number; sequence?: number;
  back: string; boardName: string; assignment?: (canAssign: boolean) => ReactNode; problem: string; notice: string;
}) {
  const tab = readStageSection("rule-screener", view);
  const selected = record != null ? { record } : { sequence };
  return <main className="mx-auto min-w-0 max-w-5xl space-y-5 p-4 text-slate-900 sm:p-7">
    <Link href={back} className="text-sm font-medium text-indigo-700 hover:underline">Back to {boardName} · Stage 2</Link>
    <header>
      <h1 className="text-3xl font-semibold tracking-tight">{bulkScreenerName}</h1>
      <p className="mt-1 text-sm text-slate-600">{market === "india" ? "India · NSE and BSE" : "US · INDmoney"} · Bulk-data screener</p>
    </header>
    <WorkflowStageTabs navigation={{kind:"rule-screener",href:bulkScreenerHref(market,strategy,selected),parameter:"view"}} current={tab}/>
    {problem && <p role="alert" className="text-sm text-rose-900">{problem}</p>}
    {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}
    {tab === "history" ? <BulkHistory client={client} market={market} strategy={strategy}/>
      : <BulkDetails client={client} market={market} strategy={strategy} view={tab}
        record={record} sequence={sequence} assignment={assignment}/>}
  </main>;
}

function BulkDetails({ client, market, strategy, view, record, sequence, assignment }: {
  client: BulkClient; market: BulkMarket; strategy: Strategy; view: StageSection; record?: number; sequence?: number;
  assignment?: (canAssign: boolean) => ReactNode;
}) {
  const { result, error, launching, refresh, run, saveWatchlist, savingWatchlist } = useBulkScreener(client, market, { record, sequence });
  const [requested, setRequested] = useState<string>();
  const saved = record != null || sequence != null;
  const requestKey = result?.market_as_of;
  const verifiedMatches = bulkMatchCount(result);
  const isVerified = verifiedMatches !== undefined;
  const rows = isVerified ? result?.report?.rows ?? [] : [];
  const currency = market === "india" ? "₹" : "$";
  const privateWatchlist = result?.private;
  const busy = launching || savingWatchlist || bulkBusy(result?.status);
  const coverage = result?.report?.query_coverage;
  const showDiscovery = market === "india" && !privateWatchlist;

  return <section className={scorecardPanel + " space-y-4"}>
    <div className="flex flex-wrap items-center gap-3">
      <h2 className="text-lg font-semibold">{view === "inputs" ? "Inputs" : view === "rules" ? "Rules & Filters" : view === "coverage" ? "Data Coverage"
        : view === "flow" ? "Stock Flow" : view === "duration" ? "Run Details"
        : record != null ? `Saved screen #${record}` : sequence != null ? `OG Strategy #${sequence}` : "Closing results"}</h2>
      {result && <span role="status" className={"rounded-full px-3 py-1 text-xs font-semibold "
        + (isVerified ? "bg-emerald-100 text-emerald-900" : "bg-amber-100 text-amber-950")}>
        {bulkStatusLabel(result.status)}</span>}
    </div>
    {error && <p role="alert" className="break-words text-sm text-rose-900">{error} <button
      type="button" className="underline" onClick={refresh}>Retry</button></p>}
    {!error && !result && <p role="status" className="text-sm text-slate-600">Loading bulk screener status…</p>}
    {result?.error && <p className="break-words text-sm text-amber-950">{result.error}</p>}
    {privateWatchlist && <div className="space-y-2 rounded-lg border border-indigo-100 bg-indigo-50/50 p-3 text-sm">
      <h3 className="font-semibold">Private watchlist</h3>
      <p>{privateWatchlist.symbols.length} {privateWatchlist.symbols.length === 1 ? "listing" : "listings"}</p>
      {coverage && <p>{coverage.matched} matched · {coverage.rejected} rejected · {coverage.unresolved} unresolved</p>}
      {!saved && privateWatchlist.ready_at && !bulkCanRun(result) && result?.status === "awaiting_data" &&
        <p>Closing data from {date(privateWatchlist.ready_at)} IST</p>}
      {!saved && <details open={view === "inputs" || undefined}>
        <summary className="w-fit cursor-pointer font-medium text-indigo-800">Edit watchlist</summary>
        <PrivateWatchlistEditor market={market} watchlist={privateWatchlist} busy={busy}
          saving={savingWatchlist} onSave={saveWatchlist}/>
      </details>}
    </div>}
    {(view === "inputs" || view === "rules") && <>
      <p className="text-sm text-slate-700">{privateWatchlist
        ? "Uses completed daily closes for the listings in your private watchlist."
        : market === "india"
        ? "Uses validated NSE and BSE closing prices, corporate actions and timely issuer observations."
        : "Uses 21 verified sessions of raw and adjusted closing prices for the frozen top 100 eligible US listings."}</p>
      {(result?.inputs?.source ?? result?.report?.source) && <p className="text-sm">
        Source · {result?.inputs?.source ?? result?.report?.source}</p>}
      {result?.inputs?.rule_version && <p className="text-sm">Rule version · {result.inputs.rule_version}</p>}
      {result?.inputs?.query && <div><h3 className="font-semibold">Screening query</h3>
        <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-sm">{result.inputs.query}</pre>
      </div>}
      {result?.inputs?.latest_results && <p className="text-sm">Requires results for the latest completed quarter.</p>}
      {result?.inputs?.discovery && <p className="whitespace-pre-wrap break-words text-sm">{result.inputs.discovery}</p>}
    </>}
    {(view === "output" || view === "duration") && <>
      {!saved && <div id="run-stage" className="flex scroll-mt-24 flex-wrap items-center gap-3">
        <button type="button" className={scorecardButton} onClick={() => void run()}
          disabled={!bulkCanRun(result) || busy}>{launching ? "Starting Screener 2…" : view === "duration" ? "Run This Stage" : "Run Screener 2"}</button>
        {!privateWatchlist && market === "india" && result?.enabled && !result.can_run && requestKey && (requested === requestKey
          ? <span role="status" className="text-sm text-slate-700">Evaluation requested for this session.</span>
          : <button type="button" className={scorecardButton} disabled={launching || bulkBusy(result.status)} onClick={async () => {
            if (await run(true)) setRequested(requestKey);
          }}>Request evaluation</button>)}
        {(market === "india" || !privateWatchlist) && assignment?.(market === "india" || (result?.enabled === true && result.can_run === true))}
        {result?.id != null && <Link className={scorecardButton} href={bulkScreenerHref(market, strategy, { record: result.id })}>
          View receipt #{result.id}</Link>}
      </div>}
      {saved && view === "duration" && <Link id="run-stage" className={scorecardButton}
        href={bulkScreenerHref(market,strategy) + (bulkScreenerHref(market,strategy).includes("?") ? "&" : "?") + "view=duration#run-stage"}>Open current run controls</Link>}
      {result?.market_as_of && <dl className="max-w-sm space-y-1 text-sm">
        <ScreenMetrics marketAt={result.market_as_of} runAt={result.finished_at} count={verifiedMatches}/>
      </dl>}
      {result?.report && <ClosingProgress report={result.report}/>}
      {view === "output" && rows.length > 0 && <StageCsvExport name="bottom-fishing-screener-2" rows={rows}/>}
      {view === "output" && isVerified && <Table columns={["Listing", "Company", `Close (${currency})`, ...(showDiscovery ? ["Discovery"] : [])]}
        empty="This verified edition has no matches."
        rows={rows.map(row => ({ key: `${row.exchange}:${row.symbol}`, cells: [
          `${row.exchange}:${row.symbol}`, row.name, row.close == null ? "—" : row.close.toFixed(2),
          ...(showDiscovery ? [row.qualified === true ? "Qualified" : row.qualified === false ? "Rejected" : "—"] : []),
        ] }))}/>}
    </>}
    {(view === "coverage" || view === "flow") && <StageEvidence title={view === "coverage" ? "Coverage by outcome" : "Stage 2 listing flow"} rows={[
      ["Matched", coverage?.matched], ["Rejected", coverage?.rejected],
      ["Unresolved", coverage?.unresolved], ["Verified matches", verifiedMatches],
      ["Qualified by discovery", showDiscovery && rows.length ? rows.filter(row => row.qualified === true).length : undefined],
    ]}>{result?.report && <ClosingProgress report={result.report}/>}</StageEvidence>}
  </section>;
}

function PrivateWatchlistEditor({ market, watchlist, busy, saving, onSave }: {
  market: BulkMarket; watchlist: PrivateWatchlist; busy: boolean; saving: boolean;
  onSave: (symbols: string[]) => Promise<void>;
}) {
  const id = useId();
  const [draft, setDraft] = useState<string>();
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const value = draft ?? watchlist.symbols.join(", ");
  async function save() {
    if (busy) return;
    const symbols = [...new Set(value.toUpperCase().split(/[\s,]+/).filter(Boolean))];
    setNotice("");
    if (symbols.length === 0 || symbols.length > watchlist.max_symbols) {
      setError(`Enter between 1 and ${watchlist.max_symbols} distinct symbols.`);
      return;
    }
    setError("");
    try {
      await onSave(symbols);
      setDraft(undefined);
      setNotice("Private watchlist saved.");
    } catch (reason) {
      setError(String(reason));
    }
  }
  return <form className="mt-2 space-y-2" onSubmit={event => { event.preventDefault(); void save(); }}>
    <label htmlFor={id} className="block font-medium">Watchlist symbols</label>
    <p id={`${id}-hint`} className="text-slate-600">
      Enter up to {watchlist.max_symbols} symbols separated by commas or new lines.
      {market === "india" ? " For example, NSE:INFY, BSE:500325." : " For example, NASDAQ:AAPL, NYSE:JPM."}
    </p>
    {watchlist.available_symbols?.length ? <details className="text-slate-600">
      <summary className="cursor-pointer font-medium">Available verified US listings</summary>
      <p className="mt-1 break-words">{watchlist.available_symbols.join(", ")}</p>
    </details> : null}
    <textarea id={id} aria-describedby={`${id}-hint`} rows={3} value={value} disabled={saving}
      onChange={event => { setDraft(event.target.value); setNotice(""); }}
      className="w-full max-w-lg rounded-md border border-slate-300 bg-white px-3 py-2"/>
    <div><button type="submit" className={scorecardButton} disabled={busy}>
      {saving ? "Saving watchlist…" : "Save watchlist"}
    </button></div>
    {error && <p role="alert" className="break-words text-rose-900">{error}</p>}
    {notice && <p role="status" className="text-emerald-800">{notice}</p>}
  </form>;
}

function BulkHistory({ client, market, strategy }: { client: BulkClient; market: BulkMarket; strategy: Strategy }) {
  const [cursors, setCursors] = useState<number[]>([]);
  const [revision, setRevision] = useState(0);
  const before = cursors.at(-1);
  const endpoint = bulkEndpoint(market, "history") + (before == null ? "" : `?before=${before}`);
  const [saved, setSaved] = useState<{ endpoint: string; page?: HistoryPage; error?: string }>();
  const current = saved?.endpoint === endpoint ? saved : undefined;
  const next = current?.page?.next_before;
  useEffect(() => {
    let active = true;
    client.get<HistoryPage>(endpoint).then(page => {
      if (active) setSaved({ endpoint, page });
    }).catch(reason => {
      if (active) setSaved({ endpoint, error: String(reason) });
    });
    return () => { active = false; };
  }, [client, endpoint, revision]);

  return <section className={scorecardPanel + " space-y-4"}>
    <h2 className="text-lg font-semibold">Screen receipts</h2>
    {current?.error && <p role="alert" className="text-sm text-rose-900">{current.error} <button
      type="button" className="underline" onClick={() => setRevision(value => value + 1)}>Retry</button></p>}
    {!current && <p role="status" className="text-sm text-slate-600">Loading screen history…</p>}
    {current?.page && <>
      <Table columns={["Receipt", "Source", "Market data (IST)", "Status", "Matches", "Unresolved"]}
        empty="No Screener 2 receipts saved yet."
        rows={current.page.items.map(item => ({ key: item.id, cells: [
          <Link key="receipt" className="text-indigo-800 underline" href={bulkScreenerHref(market, strategy, { record: item.id })}>#{item.id}</Link>,
          item.private ? "Private watchlist" : item.sequence == null ? "Standalone" : `OG Strategy #${item.sequence}`, date(item.market_as_of),
          bulkStatusLabel(item.status), item.status === "completed" ? item.total ?? "—" : "—", item.unknown ?? "—",
        ] }))}/>
      <StageRunComparison runs={current.page.items.map(item => ({id:item.id,facts:{
        Status:bulkStatusLabel(item.status), Matches:item.total, Unresolved:item.unknown, Session:item.market_as_of,
      }}))}/>
      <div className="flex gap-2">
        {before != null && <button type="button" className={scorecardButton} onClick={() => setCursors(values => values.slice(0, -1))}>Newer</button>}
        {next != null && <button type="button" className={scorecardButton}
          onClick={() => setCursors(values => [...values, next])}>Older</button>}
      </div>
    </>}
  </section>;
}
