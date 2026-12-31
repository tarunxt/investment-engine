"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { WorkflowStageTabs, StageEvidence, StageRun } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { readStageSection } from "@/lib/workflowStageNavigation";
import { SCORECARD_READ_OPTIONS } from "@/lib/independentScorecards";
import { csvScreenerId, playbookScans, screenerApi, screenerHref, usRuleCaptureHref, usRuleCaptureRefreshPath, type CandidateSelection, type DirectoryProvenance, type PriceHistoryCheck, type ScreenerInScan, type UsRuleCaptureRefresh } from "@/lib/screenerLibrary";
import { PortfolioCsvTable } from "./PortfolioCsvTable";
import { ChartFitPanel, chartFitScan } from "./ChartFitPanel";
import { CaptureSourceDisclosure } from "./CaptureSourceDisclosure";
import { ScreenerQueryEditor } from "./ScreenerQueryEditor";
import { csvButton } from "./CsvScreenerTile";
import { csvDate, type CsvClient, type PortfolioCsvDataset } from "./csvScreener";

type Capture = PortfolioCsvDataset & {
  id: number;
  filename: string;
  source: string;
  data_as_of: string;
  records: number;
  parameters: number;
  universe_size: number;
  query: string;
  error?: string;
  unassessed_listings?: number | null;
  setup_policy?: string;
  setup_coverage?: Record<string, number>;
  history_ineligible_listings?: number | null;
  listing_coverage?: ListingCoverage[] | null;
  price_history_checks?: PriceHistoryCheck[];
  directory_provenance?: DirectoryProvenance;
  selection?: CandidateSelection;
  started_at?: string;
  finished_at: string;
  history: { id: number; market_as_of: string; count: number; status: string }[];
};

type FailedCapture = {
  id: number; failure: true; error?: string; market_as_of?: string; started_at?: string; finished_at?: string;
  directory_provenance?: DirectoryProvenance | null;
};

function DirectoryEvidence({ directory }: { directory: DirectoryProvenance }) {
  return <StageEvidence title="Listing directory" rows={[
    ["Recovery status", directory.status === "last-known-good" ? "Verified last-known-good" : directory.status],
    ["Directory observed", directory.observed_at ? csvDate(directory.observed_at, "America/New_York") : undefined],
    ["Verified roster", directory.roster_size],
    ["Snapshot SHA-256", directory.sha256],
    ...Object.entries(directory.coverage ?? {}).map(([venue, counts]) =>
      [venue, `${counts.nasdaq_rows} Nasdaq rows · ${counts.sec_identities} SEC identities · ${counts.eligible_exact_matches} eligible exact matches`] as [string, string]),
    ...Object.entries(directory.sources ?? {}).map(([source, attempts]) =>
      [source, attempts.map(attempt => `#${attempt.attempt} ${attempt.status}${attempt.duration_ms == null ? "" : ` (${attempt.duration_ms} ms)`}`).join(" · ")] as [string, string]),
    ["Validation error", directory.validation_error],
    ["Cache diagnostic", directory.cache_error],
    ["Live retrieval", directory.live_skip],
  ]}/>;
}

type ListingCoverage = {
  listing: string;
  missing_fields: string[];
  missing_sessions: string[];
  iex_volume: boolean;
  source: string | null;
  restored_fields: string[];
  backfilled_sessions: string[];
  history_wait?: { first_trade: string; completed: number; required: number; fields?: string[] };
};

const feedNames: Record<string, string> = {
  "yahoo-venue-chart": "Yahoo Finance",
  "nasdaq-history": "Nasdaq",
  "alpaca-sip": "Alpaca SIP",
  "alpaca-iex": "Alpaca IEX",
  yahoo_chart: "Yahoo Finance",
  nasdaq_history: "Nasdaq",
  alpaca_sip: "Alpaca SIP",
  alpaca_iex: "Alpaca IEX",
};

const outcomes: Record<string, string> = {
  received: "Data received", window_close_missing: "Close missing", timeout: "Timed out",
  request_failed: "Request failed", unverified_response: "Unverified response", unavailable: "Unavailable",
};

function PriceHistoryChecks({ checks }: { checks: PriceHistoryCheck[] }) {
  if (!checks.length) return null;
  return <details className="text-sm">
    <summary className="cursor-pointer font-medium">Price-history recovery attempts</summary>
    <ul className="mt-2 space-y-3">
      {checks.map(check => <li key={check.attempt}>
        <p>Attempt {check.attempt} · {check.pending} listings still missing required daily inputs</p>
        {check.error && <p className="text-amber-900">{check.error}</p>}
        {check.provider_stats.archive_read_seconds != null && <p>Archive read: {check.provider_stats.archive_read_seconds}s ·
          {" "}{check.provider_stats.archive_read_listings_attempted}/{check.provider_stats.archive_read_listings_total} listings attempted</p>}
        {check.provider_stats.archive_write_seconds != null && <p>Archive write: {check.provider_stats.archive_write_seconds}s ·
          {" "}{check.provider_stats.archive_unconfirmed_listings?.length ?? 0} listings require archive confirmation</p>}
        {!!check.provider_stats.history_deadline_exceeded && <p>
          {check.provider_stats.history_deadline_exceeded} requests exceeded the scan deadline
        </p>}
        {Object.entries(check.provider_stats.provider_outcomes ?? {}).map(([provider, statuses]) => <p key={provider}>
          {feedNames[provider] ?? provider} · {Object.entries(statuses).map(([status, count]) =>
            `${outcomes[status] ?? status.replace("http_", "HTTP ")} (${count})`).join(" · ")}
        </p>)}
      </li>)}
    </ul>
  </details>;
}

function SessionDates({ dates }: { dates: string[] }) {
  return dates.length > 5 ? <details>
    <summary className="cursor-pointer">{dates.length} sessions</summary>
    {dates.join(", ")}
  </details> : <>{dates.join(", ")}</>;
}

function ListingCoverageTable({ items }: { items: ListingCoverage[] }) {
  if (!items.length) return null;
  return <div className="overflow-x-auto">
    <table aria-label="Listing input coverage" className="w-full min-w-[38rem] text-left text-sm">
      <thead className="border-b border-slate-200 bg-slate-50">
        <tr>{["Listing", "Daily data source", "Input coverage", "Recovered inputs"].map(column =>
          <th key={column} scope="col" className="p-2">{column}</th>)}</tr>
      </thead>
      <tbody>{items.map(item => <tr key={item.listing} className="border-b border-slate-100 align-top">
        <th scope="row" className="whitespace-nowrap p-2 font-medium">{item.listing}</th>
        <td className="p-2">{item.source ? feedNames[item.source] ?? item.source : "Unavailable"}</td>
        <td className="p-2">
          {item.missing_fields.length ? item.missing_fields.join(", ") : !item.history_wait && "—"}
          {item.iex_volume && <div className="mt-1 text-amber-900">Full-market volume unavailable</div>}
          {item.history_wait && <div className={item.history_wait.fields ? "text-slate-700" : "mt-1 text-amber-900"}>
            {item.history_wait.fields && <div>Excluded until enough history · {item.history_wait.fields.join(", ")}</div>}
            First trade {item.history_wait.first_trade} · {item.history_wait.completed} of {item.history_wait.required} required sessions
          </div>}
          {item.missing_sessions.length > 0 && <div className="mt-1 text-slate-600">
            <SessionDates dates={item.missing_sessions}/>
          </div>}
        </td>
        <td className="p-2">
          {item.restored_fields.join(", ") || "—"}
          {item.backfilled_sessions.length > 0 && <div className="mt-1 text-slate-600">
            <SessionDates dates={item.backfilled_sessions}/>
          </div>}
        </td>
      </tr>)}</tbody>
    </table>
  </div>;
}

export function UsRuleScanStage({ client, scan, record, view, assignment }: {
  client: CsvClient; scan: ScreenerInScan; record?: number; view?: string; assignment: ReactNode;
}) {
  const [result, setCapture] = useState<Capture | FailedCapture | null>();
  const failure = result && "failure" in result ? result : undefined;
  const capture = result && "failure" in result ? undefined : result;
  const directory = failure?.directory_provenance ?? capture?.directory_provenance;
  const [error, setError] = useState("");
  const [queryOpen, setQueryOpen] = useState(false);
  const [retry, setRetry] = useState(0);
  const [refresh, setRefresh] = useState<UsRuleCaptureRefresh | null>();
  const [refreshError, setRefreshError] = useState("");
  const tab = readStageSection("rule-screener", view, "output");
  const refreshing = refresh?.status === "queued" || refresh?.status === "running";
  useEffect(() => {
    if (tab !== "duration") return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function poll() {
      try {
        const task = await client.get<UsRuleCaptureRefresh | null>(usRuleCaptureRefreshPath);
        if (!active) return;
        setRefresh(task);
        setRefreshError("");
        if (task?.status === "queued" || task?.status === "running") timer = setTimeout(poll, 2000);
      } catch (reason) {
        if (!active) return;
        setRefreshError(String(reason));
        if (refreshing) timer = setTimeout(poll, 4000);
      }
    }
    timer = setTimeout(poll, refreshing ? 2000 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [client, tab, refreshing]);
  useEffect(() => {
    let active = true;
    client.get<Capture | FailedCapture | null>(
      screenerApi("us") + "/capture/" + scan + (record ? "?record=" + record : ""),
      SCORECARD_READ_OPTIONS,
    )
      .then(result => { if (active) { setCapture(result); setError(""); } })
      .catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [client, scan, record, retry]);
  const navigation = { kind: "rule-screener", href: usRuleCaptureHref(scan, record), parameter: "view" } as const;
  const stamp = (value?: string) => value ? csvDate(value, "America/New_York") : undefined;
  const selection = capture?.selection;
  const historyChecks = capture?.price_history_checks ?? [];
  const lastCheck = historyChecks.at(-1);
  const refreshRecovery = refresh?.outputs?.[scan]?.price_recovery;
  return <main className="mx-auto max-w-6xl space-y-4 p-4 text-slate-900 sm:p-7">
    <div className="flex flex-wrap gap-4 text-sm font-medium text-indigo-700">
      <Link className="hover:underline" href="/console/indmoney-us#us-screeners">Back to OG Strategy · Stage 2</Link>
      <Link className="hover:underline" href={screenerHref("og", "", "us")}>Screener Catalogue</Link>
    </div>
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
      <h1 className="text-2xl font-semibold">{scan === csvScreenerId ? "CSV Screener" : playbookScans[scan]}</h1>
      <div className="flex flex-wrap items-center gap-3">
        {assignment}
        <button className={csvButton} onClick={() => setQueryOpen(true)}>Query</button>
        {scan === csvScreenerId && <Link className={csvButton} href={screenerHref("og", csvScreenerId, "us")}>Import CSV</Link>}
      </div>
    </section>
    <WorkflowStageTabs navigation={navigation} current={tab}/>
    {error && <p role="alert" className="text-sm text-rose-800">{error} <button className="underline" onClick={() => setRetry(value => value + 1)}>Retry</button></p>}
    {result === undefined && !error && <p role="status">Loading screener results…</p>}
    {result === null && <p>No saved US capture for this scan. Select the scan on the OG Strategy board and run it.</p>}
    {failure && <p role="alert" className="text-sm text-rose-800">
      Capture #{failure.id} failed · {failure.error || "Source unavailable"}. No verified scan result.
    </p>}
    {directory && <DirectoryEvidence directory={directory}/>}
    {capture?.error && <p className="text-sm text-amber-900">{capture.error}</p>}
    {!!selection?.shortfall && <p role="status" className="text-sm text-amber-900">
      {capture?.records} of {selection.target} candidates qualified. This scan is short by {selection.shortfall}.
    </p>}
    {tab === "inputs" && <StageEvidence title="Inputs" rows={[
      ["Source", capture?.source], ["Completed session", stamp(capture?.data_as_of)], ["Currency", "USD"],
    ]}/>}
    {tab === "coverage" && <StageEvidence title="Data Coverage" rows={[
      ["Universe", capture?.universe_size], ["Matched listings", capture?.records], ["Input parameters", capture?.parameters],
      ["Unassessed listings", capture?.unassessed_listings], ["Awaiting trading history", capture?.history_ineligible_listings],
      ["Listings missing the completed close", lastCheck?.latest_close_missing],
    ]}>
      <PriceHistoryChecks checks={historyChecks}/>
      {capture?.listing_coverage && <ListingCoverageTable items={capture.listing_coverage}/>}
    </StageEvidence>}
    {tab === "rules" && <StageEvidence title="Rules & Filters">
      {selection && <h3 className="font-medium">Strict query</h3>}
      {capture?.query && <pre className="whitespace-pre-wrap break-words text-sm">{capture.query}</pre>}
      {selection?.relaxed_query && <>
        <h3 className="font-medium">Relaxed query</h3>
        <p className="text-sm">Applies below {selection.target} strict matches. Candidates are ranked by the scorecard’s technical factors.</p>
        <pre className="whitespace-pre-wrap break-words text-sm">{selection.relaxed_query}</pre>
      </>}
      {capture && chartFitScan(scan) && <ChartFitPanel key={capture.id} client={client} market="us" scan={scan}
        record={capture.id} listings={capture.rows.map(row => row.listing)}/>}
    </StageEvidence>}
    {tab === "flow" && <StageEvidence title="Stock Flow" rows={[
      ["Verified universe", capture?.universe_size], ["Passed the query", capture?.records],
      ["Preferred candidate target", selection?.target], ["Minimum candidate target", selection?.minimum_target],
      ["Minimum shortfall", selection?.minimum_shortfall], ["Strict matches", selection?.strict_matches],
      ["Relaxed matches added", selection?.relaxed_matches],
      ...Object.entries(capture?.setup_coverage ?? {}).map(([status, count]) => [`Chart: ${status}`, count] as [string, number]),
    ]}/>}
    {tab === "duration" && <StageEvidence title="Run Details" rows={[
      ["Capture started", stamp(capture?.started_at)], ["Capture finished", stamp(capture?.finished_at)],
    ]}/>}
    {tab === "duration" && <div id="run-stage">
      <StageRun label="Refresh US rule screeners" disabled={refreshing || refresh === undefined && !refreshError} run={async () => {
        setRefresh(await client.post<UsRuleCaptureRefresh>(usRuleCaptureRefreshPath, {}));
        setRefreshError("");
        return false;
      }}>
        {refreshing && <p role="status" className="text-sm">Refresh {refresh.status} · Capture #{refresh.id}
          {refreshRecovery?.next_retry_at && (refreshRecovery.pending
            ? ` · Retrying daily data for ${refreshRecovery.pending} listings` : " · Retrying verified US closing data")}
        </p>}
        {!refreshing && refresh?.scans[scan] && !refresh.error && <Link className={csvButton}
          href={usRuleCaptureHref(scan, refresh.id) + "&view=coverage"}>View refreshed coverage · {refresh.scans[scan]}</Link>}
        {(refreshError || refresh?.error) && <p role="alert" className="text-sm text-rose-800">{refreshError || refresh?.error}</p>}
      </StageRun>
    </div>}
    {tab === "history" && <StageEvidence title="History">
      {record && <Link className={csvButton} href={usRuleCaptureHref(scan) + "&view=history"}>Show other captures</Link>}
      {capture?.history.map(item => <div key={item.id} className="py-1 text-sm">
        <Link className="text-indigo-700 underline" href={usRuleCaptureHref(scan, item.id)}>
          {stamp(item.market_as_of)} · {item.count} matches · {item.status}
        </Link>
      </div>)}
    </StageEvidence>}
    {tab === "output" && capture && <>
      {selection && <p className="text-sm">{selection.strict_matches} strict matches · {selection.relaxed_matches} relaxed matches</p>}
      <CaptureSourceDisclosure id={capture.id} source={capture.source} at={capture.data_as_of} market="us"
        href={usRuleCaptureHref(scan, capture.id)}/>
      <StageCsvExport name={capture.filename.replace(/\.csv$/, "")} rows={capture.rows.map(row => Object.fromEntries(
        capture.columns.map((column, index) => [column, index >= 4 && row.cells[index] !== "" ? Number(row.cells[index]) : row.cells[index]]),
      ))}/>
      {!!selection?.watchlist_count && <StageEvidence title="Review-only chart watchlist" rows={[
        ["Total review-only", selection.watchlist_count],
        ["First listings (not merged)", selection.watchlist?.join(", ")],
      ]}><p className="text-sm">Verified chart and liquidity conditions, but the saved numerical query did not pass. Not recommendations.</p></StageEvidence>}
      <PortfolioCsvTable data={capture} market="us" showMatchTier empty={capture.unassessed_listings
        ? "No verified matches. Some listings lack required screener inputs."
        : "No listings passed the saved screener rules."}/>
    </>}
    <ScreenerQueryEditor scan={scan} market="us" client={client} open={queryOpen} onOpenChange={setQueryOpen}/>
  </main>;
}
