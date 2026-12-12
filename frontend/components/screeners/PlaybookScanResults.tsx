"use client";

import { useEffect, useState } from "react";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { StageEvidence } from "@/components/shared/WorkflowStageNavigation";
import { csvDate, portfolioCsvApi, scanCsvPath, tightBaseEmptyMessage, type CsvClient, type PortfolioCsvDataset, type PortfolioCsvUpload,
  type TightBaseCoverage } from "./csvScreener";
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

function ChartCoverage({ client, capture, coverage }: { client: CsvClient; capture: number; coverage: TightBaseCoverage }) {
  const [recheck, setRecheck] = useState<{ coverage: TightBaseCoverage; error?: string; checked_at: string;
    qualified_listings?: string[] }>();
  const [checking, setChecking] = useState(false);
  const [issue, setIssue] = useState("");
  const stats = recheck?.coverage ?? coverage;
  const check = async () => {
    setChecking(true);
    setIssue("");
    try {
      setRecheck(await client.post(portfolioCsvApi("india") + `/${capture}/recheck-tight-base`, {}, { timeoutMs: 40_000 }));
    } catch (error) {
      setIssue(String(error));
    } finally {
      setChecking(false);
    }
  };
  return <StageEvidence title={recheck ? "Rechecked chart coverage" : "Chart coverage"} rows={[
    ["Screener.in candidates", stats.candidates], ["Qualified", stats.qualified],
    ["Six-month history unverified", stats.unverified], ["Source rows excluded", stats.excluded],
    ["Listings with fewer than 127 sessions", stats.history_ineligible],
    ["Rejected by verified compression or volume checks", stats.verified_short_window_rejections],
    ["Missing exchange sessions", stats.gaps?.bars], ["Missing corporate-action evidence", stats.gaps?.actions],
    ["Exchange calendar incomplete", stats.gaps?.calendar], ["Unusable price basis or volume", stats.gaps?.basis_or_volume],
    ["NSE action archive", stats.archive_check?.actions],
    ["Corporate-action dates requested", stats.archive_check?.action_window],
    ["Corporate-action histories verified via Upstox", stats.archive_check?.private_action_windows],
    ["Candle histories verified via Upstox", stats.archive_check?.private_candle_windows],
    ["Upstox recovery status", stats.archive_check?.private_stop && recoveryStatus[stats.archive_check.private_stop]],
    ["Session files needed at start of check", stats.archive_check?.session_files_needed],
    ["Session files checked", stats.archive_check?.session_files_attempted],
    ["Session files used in check", stats.archive_check?.session_files_used],
    ["Session files waiting to retry", stats.archive_check?.session_files_deferred],
    ...Object.entries(stats.archive_check?.session_file_failures ?? {}),
  ]}>
    {stats.unverified > 0 && <button type="button" className="text-sm text-indigo-700 underline disabled:opacity-60"
      onClick={check} disabled={checking}>{checking ? "Rechecking chart coverage…" : "Recheck chart coverage"}</button>}
    {recheck && <p role="status" className="text-sm">{csvDate(recheck.checked_at, "Asia/Kolkata")} · {recheck.error || "Chart coverage complete."}
      {" "}The saved output below reflects the original run.</p>}
    {!!recheck?.qualified_listings?.length && <div className="flex flex-wrap items-center gap-2 text-sm">
      <span>Qualified on recheck</span>
      {recheck.qualified_listings.map(listing => <TradingViewSymbolLink key={listing} symbol={listing} market="india"/>)}
    </div>}
    {issue && <p role="alert" className="text-sm text-rose-800">{issue}</p>}
  </StageEvidence>;
}

export function PlaybookScanResults({ client, scan, record, showResults = true }: {
  client: CsvClient; scan: PlaybookScan; record?: number; showResults?: boolean;
}) {
  const [result, setResult] = useState<{ id: number; data: PortfolioCsvDataset } | null>();
  const [issue, setIssue] = useState("");
  useEffect(() => {
    let active = true;
    const base = portfolioCsvApi("india");
    const id = record ? Promise.resolve(record)
      : client.get<PortfolioCsvUpload[]>(scanCsvPath(base, scan)).then(items => items[0]?.id);
    id.then(async id => id ? { id, data: await client.get<PortfolioCsvDataset>(scanCsvPath(base + "/" + id, scan)) } : null)
      .then(data => { if (active) setResult(data); })
      .catch(error => { if (active) setIssue(String(error)); });
    return () => { active = false; };
  }, [client, record, scan]);
  if (issue) return <p role="alert" className="text-sm text-rose-800">{issue}</p>;
  if (result === undefined) return <p role="status" className="text-sm">Loading Screener.in results…</p>;
  if (!result) return <p className="text-sm">No Screener.in capture has been published for this scan.</p>;
  const coverage = result.data.capture?.tight_base_coverage;
  if (!showResults) return <StageEvidence title="Rules & Filters">
    {result.data.capture?.query
      ? <pre className="whitespace-pre-wrap break-words text-sm">{result.data.capture.query}</pre>
      : <p className="text-sm text-slate-600">Saved query unavailable for this capture.</p>}
    {result.data.capture?.required_query && <>
      <h3 className="font-medium">Required chart filter</h3>
      <pre className="whitespace-pre-wrap break-words text-sm">{result.data.capture.required_query}</pre>
    </>}
    {chartFitScan(scan) && <ChartFitPanel client={client} market="india" scan={scan}
      record={result.id} listings={result.data.rows.map(row => row.listing)}/>}
  </StageEvidence>;
  return <>
    <CaptureSourceDisclosure id={result.id} source={result.data.capture?.source} at={result.data.capture?.data_as_of}
      market="india" href={screenerHref("og", scan) + "&record=" + result.id}/>
    {coverage && <ChartCoverage key={result.id} client={client} capture={result.id} coverage={coverage}/>}
    <PortfolioCsvTable data={result.data} market="india" empty={coverage && tightBaseEmptyMessage(coverage)}/>
  </>;
}
