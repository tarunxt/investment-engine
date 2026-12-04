"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { WorkflowTileHeader } from "@/components/shared/WorkflowTileMenu";
import { csvScreenerId } from "@/lib/screenerLibrary";
import { csvApi, csvDate, csvHref, encodeCsv, type CsvClient, type CsvScope, type CsvState } from "./csvScreener";

export const csvButton = "inline-flex items-center rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50 disabled:cursor-not-allowed disabled:opacity-50";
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
    window.addEventListener(eventName, refresh);
    return () => window.removeEventListener(eventName, refresh);
  }, [path]);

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

export function CsvScreenerControls({ scope, model, onRemove, assigned, workflowRecord }: {
  scope: CsvScope; model: Model; onRemove?: () => void; assigned: boolean; workflowRecord?: number;
}) {
  const { value, busy, issue, notice, retry, change } = model;
  const input = useRef<HTMLInputElement>(null);
  const active = value?.active;
  return <div className="mt-2 space-y-2">
    {!value && !issue && <p role="status" className="text-sm text-slate-600">Loading CSV imports…</p>}
    {value && !active && <p className="text-sm text-slate-600">No CSV uploaded.</p>}
    {active && value && <div className="text-sm">
      <p className="break-all font-medium text-slate-900">{active.filename}</p>
      <p className="text-xs text-slate-600">Uploaded {csvDate(active.uploaded_at, value.market.timezone)} · {active.source}</p>
      <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-700">
        {([["Records", active.records], ["Valid stocks", active.valid], ["Duplicates", active.duplicate],
          ["Unmatched", active.unmatched], ["Parameters", active.parameters]] as const).map(([label, count]) =>
          <div key={label} className="flex gap-1"><dt>{label}</dt><dd className="font-semibold tabular-nums">{count}</dd></div>)}
      </dl>
    </div>}
    <div className="flex flex-wrap gap-2">
      <input ref={input} type="file" accept=".csv,text/csv" aria-label={active ? "Replace CSV" : "Upload CSV"}
        className="sr-only" tabIndex={-1} disabled={!value || busy || !assigned} onChange={event => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (file) void change("upload", async () => ({ filename: file.name, content: await encodeCsv(file) }), "CSV imported. Review the matched stocks and column mapping.");
        }}/>
      {assigned && <button type="button" className={csvButton} disabled={!value || busy} onClick={() => input.current?.click()}>
        {active ? "Replace CSV" : "Upload CSV"}
      </button>}
      {active && <>
        <Link className={csvButton} href={csvHref(scope, "preview")}>Preview Imported Data</Link>
        <Link className={csvButton} href={csvHref(scope, "mapping")}>View Column Mapping</Link>
        {assigned && <button type="button" className={csvButton} disabled={!active.valid || busy}
          onClick={() => void change("run", () => ({}), "CSV output published for Stage 3.")}>Run Screener</button>}
      </>}
      {(workflowRecord || value?.output) && <Link className={csvButton} href={csvHref(scope, "output", workflowRecord)}>View Screener Output</Link>}
      <Link className={csvButton} href={csvHref(scope, "history")}>Upload History</Link>
      {active && assigned && <button type="button" className={csvButton} disabled={busy}
        onClick={() => void change("clear", () => ({}), "Current CSV cleared. Previous uploads are available in history.")}>Clear Imported Data</button>}
      {assigned && onRemove && <button type="button" className={csvButton} disabled={busy} onClick={onRemove}>Remove Screener</button>}
    </div>
    {busy && <p role="status" className="text-xs text-slate-600">Saving CSV changes…</p>}
    {notice && <p role="status" className="text-xs text-emerald-800">{notice}</p>}
    {issue && <p role="alert" className="text-sm text-rose-800">{issue} <button type="button" className="underline" onClick={retry}>Refresh</button></p>}
  </div>;
}

export function CsvScreenerTile({ scope, client, onRemove, workflowRecord }: {
  scope: CsvScope; client: CsvClient; onRemove: () => void; workflowRecord?: number;
}) {
  const model = useCsvScreener(client, scope);
  return <article className="mt-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
    <WorkflowTileHeader tileId={scope.strategy === "og" ? `screen/${csvScreenerId}` : undefined}
      title="CSV Screener" openStage={{ href: csvHref(scope) }} actions={[]}/>
    <CsvScreenerControls scope={scope} model={model} onRemove={onRemove} assigned workflowRecord={workflowRecord}/>
  </article>;
}
