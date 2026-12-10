"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { TileRemoval } from "@/components/shared/WorkflowTileMenu";
import { WorkflowDetailTile } from "@/components/shared/WorkflowDetailTile";
import { RuleTileMetrics } from "@/components/shared/RuleTileMetrics";
import { getStageLedgerTone, stageTileBorder, StageStatusIcon, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { csvScreenerId, usRuleCaptureHref, type WorkflowScreens } from "@/lib/screenerLibrary";
import { csvApi, csvDate, csvHref, encodeCsv, portfolioCsvChanged, portfolioCsvHref, type CsvClient, type CsvScope, type CsvState } from "./csvScreener";

export const csvButton = "inline-flex items-center rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50 disabled:cursor-not-allowed disabled:opacity-50";
import { captureTileStatus, FreshScanActivity, UnmatchedScanRows } from "./FreshScanActivity";
import { ScreenerQueryEditor } from "./ScreenerQueryEditor";

const eventName = "csv-screener-changed";

export function useCsvScreener(client: CsvClient, scope: CsvScope) {
  const path = csvApi(scope);
  const [value, setValue] = useState<CsvState>();
  const [issue, setIssue] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [revision, setRevision] = useState(0);
  const requestInProgress = useRef(false);

  useEffect(() => {
    let current = true;
    client.get<CsvState>(path).then(result => {
      if (current) setValue(prior => !prior || result.version >= prior.version ? result : prior);
    }).catch(error => { if (current) setIssue(String(error)); });
    return () => { current = false; };
  }, [client, path, revision]);

  useEffect(() => {
    const refresh = (event: Event) => {
      if ((event as CustomEvent<string>).detail === path) setRevision(value => value + 1);
    };
    const refreshPortfolio = (event: Event) => {
      if ((event as CustomEvent<string>).detail === scope.market) setRevision(value => value + 1);
    };
    window.addEventListener(eventName, refresh);
    window.addEventListener(portfolioCsvChanged, refreshPortfolio);
    return () => {
      window.removeEventListener(eventName, refresh);
      window.removeEventListener(portfolioCsvChanged, refreshPortfolio);
    };
  }, [path, scope.market]);

  async function change(action: string, body: () => object | Promise<object>, message: string) {
    if (!value || requestInProgress.current) return false;
    requestInProgress.current = true;
    setBusy(true);
    setIssue("");
    setNotice("");
    try {
      const next = await client.post<CsvState>(`${path}/${action}`, { version: value.version, ...await body() }, { timeoutMs: 45_000 });
      setValue(next);
      setNotice(message);
      window.dispatchEvent(new CustomEvent(eventName, { detail: path }));
      return true;
    } catch (error) {
      setIssue(String(error));
      if ((error as { status?: number })?.status === 409) setRevision(value => value + 1);
      return false;
    } finally {
      requestInProgress.current = false;
      setBusy(false);
    }
  }

  return { value, issue, busy, notice, change, retry: () => { setIssue(""); setRevision(value => value + 1); } };
}

type Model = ReturnType<typeof useCsvScreener>;

export function CsvScreenerControls({ scope, model, onRemove, assigned, workflowRecord, tile = false }: {
  scope: CsvScope; model: Model; onRemove?: () => void; assigned: boolean; workflowRecord?: number; tile?: boolean;
}) {
  const { value, busy, issue, notice, retry, change } = model;
  const input = useRef<HTMLInputElement>(null);
  const active = value?.active;
  const portfolio = value?.portfolio_csv;
  return <div className="mt-2 space-y-2">
    {!value && !issue && <p role="status" className="text-sm text-slate-600">Loading CSV imports…</p>}
    {value && !active && !portfolio && <p className="text-sm text-slate-600">No CSV uploaded.</p>}
    {value && (tile || portfolio) && <p className="text-xs text-slate-600">
      <Link className="font-medium text-indigo-700 hover:underline" href={portfolioCsvHref(scope.market)}>GPT inject Screener output 2</Link>
      {portfolio && active?.portfolio_upload_id !== portfolio.id &&
        <> · {portfolio.filename} · {portfolio.records.toLocaleString()} records</>}
    </p>}
    {active && value && (!tile || !portfolio || active.portfolio_upload_id === portfolio.id) && <div className="text-sm">
      <p className="break-all font-medium text-slate-900">{active.filename}</p>
      <p className="text-xs text-slate-600">Uploaded {csvDate(active.uploaded_at, value.market.timezone)} · {active.source}</p>
      <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-700">
        {([["Records", active.records], ["Valid stocks", active.valid], ["Duplicates", active.duplicate],
          ["Unmatched", active.unmatched], ["Parameters", active.parameters]] as const).map(([label, count]) =>
          <div key={label} className="flex gap-1"><dt>{label}</dt><dd className="font-semibold tabular-nums">{count}</dd></div>)}
      </dl>
    </div>}
    <div className="flex flex-wrap gap-2">
      {!tile && <input ref={input} type="file" accept=".csv,text/csv" aria-label={active ? "Replace CSV" : "Upload CSV"}
        className="sr-only" tabIndex={-1} disabled={!value || busy || !assigned} onChange={event => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (file) void change("upload", async () => ({ filename: file.name, content: await encodeCsv(file) }), "CSV imported. Review the matched stocks and column mapping.");
        }}/>}
      {!tile && assigned && <button type="button" className={csvButton} disabled={!value || busy} onClick={() => input.current?.click()}>
        {active ? "Replace CSV" : "Upload CSV"}
      </button>}
      {active && <>
        <Link className={csvButton} href={csvHref(scope, "preview")}>Preview Imported Data</Link>
        <Link className={csvButton} href={csvHref(scope, "mapping")}>View Column Mapping</Link>
      </>}
      {assigned && (portfolio || active) && <button type="button" className={csvButton} disabled={!(portfolio || active?.valid) || busy}
        onClick={() => void change("run", () => ({}), "CSV output published for Stage 3.")}>Run Screener</button>}
      {(workflowRecord || value?.output) && <Link className={csvButton} href={csvHref(scope, "output", workflowRecord)}>View Screener Output</Link>}
      {!tile && <Link className={csvButton} href={csvHref(scope, "history")}>Upload History</Link>}
      {active && assigned && (!tile || !portfolio) && <button type="button" className={csvButton} disabled={busy}
        onClick={() => void change("clear", () => ({}), "Current CSV cleared. Previous uploads are available in history.")}>Clear Imported Data</button>}
      {assigned && onRemove && <button type="button" className={csvButton} disabled={busy} onClick={onRemove}>Remove Screener</button>}
    </div>
    {busy && <p role="status" className="text-xs text-slate-600">Saving CSV changes…</p>}
    {notice && <p role="status" className="text-xs text-emerald-800">{notice}</p>}
    {issue && <p role="alert" className="text-sm text-rose-800">{issue} <button type="button" className="underline" onClick={retry}>Refresh</button></p>}
  </div>;
}

export function CsvScreenerTile({ scope, client, workflow, info, remove, captureSource }: {
  scope: CsvScope; client: CsvClient; workflow?: WorkflowScreens[string]; info: StageInfo | null; remove: TileRemoval;
  captureSource?: ReactNode;
}) {
  const model = useCsvScreener(client, scope);
  const [queryOpen, setQueryOpen] = useState(false);
  const empty = model.value && !model.value.active && !model.value.portfolio_csv;
  const native = scope.market === "us" && scope.strategy === "og";
  const status: StageInfo = !native && !workflow && empty && info?.state === "queued"
    ? { state: "idle", runStatus: "skipped" } : info ?? { state: "idle" };
  const waiting = workflow?.waiting_for_fresh_scan;
  const tileStatus = captureTileStatus(status, workflow);
  const { active, output, portfolio_csv: portfolio } = model.value ?? {};
  const matchingAnalysis = workflow ? [output, active].find(item => item?.id === workflow.id) : undefined;
  const saved = output ?? active;
  const fromWorkflowPortfolio = workflow?.portfolio_upload_id ?? matchingAnalysis?.portfolio_upload_id;
  const fromPortfolio = workflow ? !!fromWorkflowPortfolio : Boolean(portfolio);
  const matchingPortfolio = portfolio && (workflow ? portfolio.id === fromWorkflowPortfolio : true) ? portfolio : undefined;
  const source = workflow ? matchingAnalysis ?? matchingPortfolio
    : saved?.portfolio_upload_id === portfolio?.id ? saved : portfolio ?? saved;
  const at = workflow ? workflow.finished_at ?? workflow.last_run_at : portfolio?.uploaded_at ?? output?.run_at ?? active?.uploaded_at;
  const captured = workflow?.market_as_of ?? source?.data_as_of;
  const timezone = scope.market === "india" ? "Asia/Kolkata" : "America/New_York";
  return <WorkflowDetailTile
    className={`mt-2 rounded-lg p-3 ${stageTileBorder(tileStatus, "border border-slate-200")} ${getStageLedgerTone(tileStatus)}`}
    tileId={scope.strategy === "og" ? `screen/${csvScreenerId}` : undefined}
    title="CSV Screener" status={info && <StageStatusIcon info={tileStatus}/>}
    openStage={waiting ? {href:portfolioCsvHref(scope.market)} : undefined}
    navigation={waiting ? undefined : {kind:"rule-screener",href:native ? usRuleCaptureHref(csvScreenerId, workflow?.native_capture ? workflow.id : undefined)
      : csvHref(scope,undefined,workflow?.id),parameter:"view"}} remove={remove}
    actions={scope.market === "india" || native ? [{ label: "Query", onSelect: () => setQueryOpen(true) }] : []}
    summary={waiting && workflow ? <FreshScanActivity workflow={workflow}/>
      : <>
        <RuleTileMetrics kind="screener" at={at} llms={fromPortfolio ? "GPT Scheduler" : saved || workflow ? "0" : null}
          stocks={workflow ? workflow.count : source?.valid} parameters={workflow?.parameters ?? source?.parameters}
          startedAt={workflow?.started_at} finishedAt={workflow?.finished_at}
          seconds={workflow?.started_at ? undefined : workflow?.duration_seconds ?? source?.duration_seconds ?? matchingPortfolio?.duration_seconds}/>
        <UnmatchedScanRows count={workflow?.unmatched}/>
        {captured && <p className="mt-1 flex justify-between gap-2 text-xs text-slate-700">
          <span>Data as of</span><time dateTime={captured}>{csvDate(captured, timezone)}</time>
        </p>}
        {captureSource}
      </>}
    details={<>
      {status.error && <p role="alert" className="mt-2 text-xs text-rose-800">{status.error}</p>}
      {native && <Link href={usRuleCaptureHref(csvScreenerId, workflow?.native_capture ? workflow.id : undefined)}
        className={csvButton}>View Screener Output</Link>}
      {waiting ? <Link className={csvButton} href={portfolioCsvHref(scope.market)}>View Fresh Scan requests</Link>
        : <CsvScreenerControls scope={scope} model={model} assigned tile workflowRecord={native ? undefined : workflow?.id}/>}
    </>}>
    {(scope.market === "india" || native) && <ScreenerQueryEditor scan={csvScreenerId} market={scope.market} client={client} open={queryOpen} onOpenChange={setQueryOpen}/>}
  </WorkflowDetailTile>;
}
