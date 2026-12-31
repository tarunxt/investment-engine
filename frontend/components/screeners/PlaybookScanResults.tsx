"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { StageEvidence } from "@/components/shared/WorkflowStageNavigation";
import { SCORECARD_READ_OPTIONS } from "@/lib/independentScorecards";
import { csvDate, portfolioCsvApi, scanCsvPath, tightBaseEmptyMessage, type CsvClient, type PortfolioCsvDataset, type PortfolioCsvUpload,
  type TightBaseCoverage, type TightBaseGapReason } from "./csvScreener";
import { screenerHref, type PlaybookScan } from "@/lib/screenerLibrary";
import { CaptureSourceDisclosure } from "./CaptureSourceDisclosure";
import { ChartFitPanel, chartFitScan } from "./ChartFitPanel";
import { PortfolioCsvTable } from "./PortfolioCsvTable";

const recoveryStatus = {
  budget: "Read quota reached",
  rate_limit: "Provider requested a retry later",
  access: "Upstox rejected the read connection",
  connection: "Private Upstox connection unavailable",
};

const gapReason: Record<TightBaseGapReason, string> = {
  calendar: "Exchange calendar incomplete",
  bars: "Trading sessions missing",
  actions: "Corporate-action history unverified",
  basis_or_volume: "Price basis or volume unverified",
};

const providerIssue: Record<string, string> = {
  actions_invalid_response: "Upstox action history contained records that could not be verified",
  actions_unavailable: "Upstox could not supply the corporate-action history",
  actions_retry: "Upstox action history is waiting to retry",
  candles_invalid_response: "Upstox returned an unusable daily candle series",
  candles_missing_sessions: "Upstox candle series also lacks trading sessions",
  candles_unavailable: "Upstox could not supply the candle history",
  candles_retry: "Upstox candle history is waiting to retry",
  candle_basis: "Upstox candles could not be reconciled to the exchange price and volume basis",
};

function ChartCoverage({ client, scan, capture, coverage, verifiedAt, revision, recoveredRevision, progress }: {
  scan: PlaybookScan;
  client: CsvClient; capture: number; coverage: TightBaseCoverage; verifiedAt?: string; revision?: number; recoveredRevision?: number;
  progress?: { coverage: TightBaseCoverage; checked_at: string };
}) {
  const [recheck, setRecheck] = useState<{ coverage: TightBaseCoverage; error?: string; checked_at: string;
    qualified_listings?: string[]; chart_revision?: number | null }>();
  const [checking, setChecking] = useState(false);
  const [issue, setIssue] = useState("");
  const latest = recheck ?? progress;
  const stats = latest?.coverage ?? coverage;
  const batch = stats.recovery_batch;
  const verifiedRevision = recheck?.chart_revision ?? recoveredRevision;
  const check = async () => {
    setChecking(true);
    setIssue("");
    try {
      const base = portfolioCsvApi("india") + `/${capture}`;
      const endpoint = scan === "tight-base" ? base + "/recheck-tight-base" : scanCsvPath(base + "/recheck-charts", scan);
      setRecheck(await client.post(endpoint, {}, { timeoutMs: 40_000 }));
    } catch (error) {
      setIssue(String(error));
    } finally {
      setChecking(false);
    }
  };
  return <StageEvidence title={latest ? "Rechecked chart coverage" : "Chart coverage"} rows={[
    ["Screener.in candidates", stats.candidates], ["Qualified", stats.qualified],
    ["Last rechecked", latest && csvDate(latest.checked_at, "Asia/Kolkata")],
    ["Chart evidence verified at", revision && verifiedAt ? csvDate(verifiedAt, "Asia/Kolkata") : undefined],
    ["Six-month history unverified", stats.unverified], ["Source rows excluded", stats.excluded],
    ["Recovery batches", batch?.batches], ["Listings in latest recovery batch", batch?.size],
    ["Unverified listings awaiting a batch this sweep", batch?.remaining_in_sweep],
    ["Listings with fewer than 127 sessions", stats.history_ineligible],
    ["Rejected using a verified shorter window", stats.verified_short_window_rejections],
    ["Missing exchange sessions", stats.gaps?.bars], ["Missing corporate-action evidence", stats.gaps?.actions],
    ["Exchange calendar incomplete", stats.gaps?.calendar], ["Unusable price basis or volume", stats.gaps?.basis_or_volume],
    ["NSE action archive", stats.archive_check?.actions],
    ["Corporate-action dates requested", stats.archive_check?.action_window],
    ["Saved Upstox corporate-action histories reused", stats.archive_check?.private_cached_action_windows],
    ["Corporate-action histories verified via Upstox", stats.archive_check?.private_action_windows],
    ["Candle histories verified via Upstox", stats.archive_check?.private_candle_windows],
    ["Upstox recovery status", stats.archive_check?.private_stop && recoveryStatus[stats.archive_check.private_stop]],
    ["Session files needed at start of check", stats.archive_check?.session_files_needed],
    ["Session files checked", stats.archive_check?.session_files_attempted],
    ["Session files used in check", stats.archive_check?.session_files_used],
    ["Session files waiting to retry", stats.archive_check?.session_files_deferred],
    ...Object.entries(stats.archive_check?.session_file_failures ?? {}),
  ]}>
    {!!stats.unverified_listings?.length && <details className="text-sm">
      <summary className="cursor-pointer font-medium">Listings with unverified chart data</summary>
      <ul className="mt-2 space-y-1">
        {stats.unverified_listings.map(({ listing, reason, provider_issue }) => <li key={listing}>
          <TradingViewSymbolLink symbol={listing} market="india"/> · {gapReason[reason]}
          {provider_issue && providerIssue[provider_issue] ? ` · ${providerIssue[provider_issue]}` : ""}
        </li>)}
      </ul>
    </details>}
    {stats.unverified > 0 && !verifiedRevision && <button type="button" className="text-sm text-indigo-700 underline disabled:opacity-60"
      onClick={check} disabled={checking}>{checking ? "Rechecking chart coverage…" : "Recheck chart coverage"}</button>}
    {recheck && <p role="status" className="text-sm">{csvDate(recheck.checked_at, "Asia/Kolkata")} · {recheck.error || "Chart coverage complete."}
    </p>}
    {verifiedRevision && <Link className="text-sm text-indigo-700 underline" href={
      screenerHref("og", scan) + `&record=${capture}&chart_revision=${verifiedRevision}&view=output`
    }>Open verified results</Link>}
    {!!recheck?.qualified_listings?.length && <div className="flex flex-wrap items-center gap-2 text-sm">
      <span>Qualified on recheck</span>
      {recheck.qualified_listings.map(listing => <TradingViewSymbolLink key={listing} symbol={listing} market="india"/>)}
    </div>}
    {issue && <p role="alert" className="text-sm text-rose-800">{issue}</p>}
  </StageEvidence>;
}

export function PlaybookScanResults({ client, scan, record, chartRevision, showResults = true }: {
  client: CsvClient; scan: PlaybookScan; record?: number; chartRevision?: number; showResults?: boolean;
}) {
  const [result, setResult] = useState<{ id: number; data: PortfolioCsvDataset } | null>();
  const [issue, setIssue] = useState("");
  useEffect(() => {
    let active = true;
    const base = portfolioCsvApi("india");
    const id = record ? Promise.resolve(record)
      : client.get<PortfolioCsvUpload[]>(scanCsvPath(base, scan), SCORECARD_READ_OPTIONS).then(items => items[0]?.id);
    id.then(async id => id ? { id, data: await client.get<PortfolioCsvDataset>(scanCsvPath(base + "/" + id, scan) +
      (chartRevision != null ? `&chart_revision=${chartRevision}` : ""), SCORECARD_READ_OPTIONS) } : null)
      .then(data => { if (active) setResult(data); })
      .catch(error => { if (active) setIssue(String(error)); });
    return () => { active = false; };
  }, [client, record, scan, chartRevision]);
  if (issue) return <p role="alert" className="text-sm text-rose-800">{issue}</p>;
  if (result === undefined) return <p role="status" className="text-sm">Loading Screener.in results…</p>;
  if (!result) return <p className="text-sm">No Screener.in capture has been published for this scan.</p>;
  const coverage = result.data.capture?.tight_base_coverage;
  const setupCoverage = result.data.capture?.setup_coverage;
  const chartCoverage = setupCoverage ?? coverage;
  if (!showResults) return <StageEvidence title="Rules & Filters">
    {result.data.capture?.query
      ? <pre className="whitespace-pre-wrap break-words text-sm">{result.data.capture.query}</pre>
      : <p className="text-sm text-slate-600">Saved query unavailable for this capture.</p>}
    {result.data.capture?.required_query && <>
      <h3 className="font-medium">Required chart filter</h3>
      <pre className="whitespace-pre-wrap break-words text-sm">{result.data.capture.required_query}</pre>
    </>}
    {chartFitScan(scan) && <ChartFitPanel client={client} market="india" scan={scan}
      record={result.id} listings={result.data.rows.map(row => row.listing)}
      chartRevision={result.data.capture?.chart_revision ?? 0}/>}
  </StageEvidence>;
  return <>
    <CaptureSourceDisclosure id={result.id} source={result.data.capture?.source} at={result.data.capture?.data_as_of}
      market="india" href={screenerHref("og", scan) + "&record=" + result.id}/>
    {setupCoverage && <StageEvidence title="Verified setup selection" rows={[
      ["Source candidates", setupCoverage.candidates], ["Chart-qualified", setupCoverage.chart_qualified ?? setupCoverage.qualified],
      ["Recommended", setupCoverage.qualified], ["Strict", setupCoverage.selection?.strict_matches],
      ["Relaxed", setupCoverage.selection?.relaxed_matches], ["Preferred shortfall", setupCoverage.selection?.shortfall],
      ["Minimum target", setupCoverage.selection?.minimum_target], ["Minimum shortfall", setupCoverage.selection?.minimum_shortfall],
      ["Unverified charts", setupCoverage.unverified], ["Unverified query inputs", setupCoverage.query_unverified],
      ["Unlinked", setupCoverage.excluded], ["Insufficient history", setupCoverage.history_ineligible],
      ...Object.entries(setupCoverage.rejected_reasons ?? {}),
    ]}/>}
    {!!setupCoverage?.selection?.watchlist_count && <StageEvidence title="Review-only chart watchlist" rows={[
      ["Total review-only", setupCoverage.selection.watchlist_count],
      ["First listings (not merged)", setupCoverage.selection.watchlist?.join(", ")],
    ]}><p className="text-sm">Verified charts that failed the numerical query. Not recommendations.</p></StageEvidence>}
    {chartCoverage && <ChartCoverage key={result.id} client={client} scan={scan} capture={result.id} coverage={chartCoverage}
      verifiedAt={result.data.capture?.chart_checked_at} revision={result.data.capture?.chart_revision}
      recoveredRevision={result.data.capture?.recovered_chart_revision} progress={result.data.capture?.chart_recovery}/>}
    <PortfolioCsvTable data={result.data} market="india" empty={coverage ? tightBaseEmptyMessage(coverage) : setupCoverage ? "No candidate met the verified setup and query requirements." : undefined}/>
  </>;
}
