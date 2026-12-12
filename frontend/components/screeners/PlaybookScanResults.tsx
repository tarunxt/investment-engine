"use client";

import { useEffect, useState } from "react";
import { StageEvidence } from "@/components/shared/WorkflowStageNavigation";
import { portfolioCsvApi, scanCsvPath, type CsvClient, type PortfolioCsvDataset, type PortfolioCsvUpload } from "./csvScreener";
import { screenerHref, type PlaybookScan } from "@/lib/screenerLibrary";
import { CaptureSourceDisclosure } from "./CaptureSourceDisclosure";
import { ChartFitPanel, chartFitScan } from "./ChartFitPanel";
import { PortfolioCsvTable } from "./PortfolioCsvTable";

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
    {coverage && <StageEvidence title="Chart coverage" rows={[
      ["Screener.in candidates", coverage.candidates], ["Qualified", coverage.qualified],
      ["Six-month history unverified", coverage.unverified],
    ]}/>}
    <PortfolioCsvTable data={result.data} market="india"/>
  </>;
}
