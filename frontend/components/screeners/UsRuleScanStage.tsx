"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { WorkflowStageTabs, StageEvidence } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { readStageSection } from "@/lib/workflowStageNavigation";
import { csvScreenerId, playbookScans, screenerApi, screenerHref, usRuleCaptureHref, type ScreenerInScan } from "@/lib/screenerLibrary";
import { PortfolioCsvTable } from "./PortfolioCsvTable";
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
  started_at?: string;
  finished_at: string;
  history: { id: number; market_as_of: string; count: number; status: string }[];
};

export function UsRuleScanStage({ client, scan, record, view, assignment }: {
  client: CsvClient; scan: ScreenerInScan; record?: number; view?: string; assignment: ReactNode;
}) {
  const [capture, setCapture] = useState<Capture | null>();
  const [error, setError] = useState("");
  const [queryOpen, setQueryOpen] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    client.get<Capture | null>(screenerApi("us") + "/capture/" + scan + (record ? "?record=" + record : ""))
      .then(result => { if (active) { setCapture(result); setError(""); } })
      .catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [client, scan, record, retry]);
  const tab = readStageSection("rule-screener", view, "output");
  const navigation = { kind: "rule-screener", href: usRuleCaptureHref(scan, record), parameter: "view" } as const;
  const stamp = (value?: string) => value ? csvDate(value, "America/New_York") : undefined;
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
    {capture === undefined && !error && <p role="status">Loading screener results…</p>}
    {capture === null && <p>No saved US capture for this scan. Select the scan on the OG Strategy board and run it.</p>}
    {capture?.error && <p className="text-sm text-amber-900">{capture.error}</p>}
    {tab === "inputs" && <StageEvidence title="Inputs" rows={[
      ["Source", capture?.source], ["Completed session", stamp(capture?.data_as_of)], ["Currency", "USD"],
    ]}/>}
    {tab === "coverage" && <StageEvidence title="Data Coverage" rows={[
      ["Universe", capture?.universe_size], ["Matched listings", capture?.records], ["Input parameters", capture?.parameters],
    ]}/>}
    {tab === "rules" && <StageEvidence title="Rules & Filters">
      {capture?.query && <pre className="whitespace-pre-wrap break-words text-sm">{capture.query}</pre>}
    </StageEvidence>}
    {tab === "flow" && <StageEvidence title="Stock Flow" rows={[
      ["Verified universe", capture?.universe_size], ["Passed the query", capture?.records],
    ]}/>}
    {tab === "duration" && <StageEvidence title="Run Details" rows={[
      ["Capture started", stamp(capture?.started_at)], ["Capture finished", stamp(capture?.finished_at)],
    ]}><Link id="run-stage" className={csvButton} href="/console/indmoney-us#us-screeners">Open run controls</Link></StageEvidence>}
    {tab === "history" && <StageEvidence title="History">
      {record && <Link className={csvButton} href={usRuleCaptureHref(scan) + "&view=history"}>Show other captures</Link>}
      {capture?.history.map(item => <div key={item.id} className="py-1 text-sm">
        <Link className="text-indigo-700 underline" href={usRuleCaptureHref(scan, item.id)}>
          {stamp(item.market_as_of)} · {item.count} matches · {item.status}
        </Link>
      </div>)}
    </StageEvidence>}
    {tab === "output" && capture && <>
      <StageCsvExport name={capture.filename.replace(/\.csv$/, "")} rows={capture.rows.map(row => Object.fromEntries(
        capture.columns.map((column, index) => [column, index >= 4 && row.cells[index] !== "" ? Number(row.cells[index]) : row.cells[index]]),
      ))}/>
      <PortfolioCsvTable data={capture} market="us"/>
    </>}
    <ScreenerQueryEditor scan={scan} market="us" client={client} open={queryOpen} onOpenChange={setQueryOpen}/>
  </main>;
}
