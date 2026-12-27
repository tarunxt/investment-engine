"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { scorecardButton, scorecardPanel, scorecardTab } from "@/components/scorecards/ScorecardPresentation";
import { APIError, apiService } from "@/services/api";
import { PortfolioCsvTable } from "./PortfolioCsvTable";
import { csvDate, encodeCsv, MAX_RUN_CSV_BYTES, screenerParametersApi, screenerParametersHref, type CsvScope, type RunParameterCsv } from "./csvScreener";

const fieldStyle = "w-full rounded-md border border-slate-300 bg-white p-2 text-slate-950";

function downloadCsv(data: RunParameterCsv) {
  const escape = (cell: string) => '"' + cell.replaceAll('"', '""') + '"';
  const rows = data.rows.map(({ cells }) => cells.map((cell, index) =>
    escape(index === 0 && /^[\s]*[=+@-]/.test(cell) ? "'" + cell : cell)));
  const content = [data.columns.map(escape), ...rows].map(row => row.join(",")).join("\r\n") + "\r\n";
  const url = URL.createObjectURL(new Blob([content], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = data.upload?.filename ?? `run-${data.sequence}-33-input.csv`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function ParameterTable({ market, initial, waitingOnly }: {
  market: CsvScope["market"]; initial: RunParameterCsv; waitingOnly: boolean;
}) {
  const [data, setData] = useState(initial);
  const [selected, setSelected] = useState(new Set(initial.tabs.map(tab => tab.id)));
  const [pasteOpen, setPasteOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const timezone = market === "india" ? "Asia/Kolkata" : "America/New_York";
  const runTime = (stamp: string) => csvDate(stamp, timezone) + (market === "us" ? " ET" : "");
  const rows = selected.size === data.tabs.length ? data.rows : data.rows.filter(row => row.sources.some(source => selected.has(source)));
  const counts = new Map<string, number>();
  for (const row of data.rows) for (const source of row.sources) counts.set(source, (counts.get(source) ?? 0) + 1);
  const metricCounts = data.rows.map(row => ({ holding: row.holding, populated: row.cells.slice(4).filter(cell => cell !== "").length }));
  const heldRows = metricCounts.filter(row => row.holding);
  const emptyHeld = heldRows.filter(row => row.populated === 0).length;
  const fullHeld = heldRows.filter(row => row.populated === 33).length;
  const readiness = data.input_readiness;
  const coverage = readiness?.coverage;
  const savedRecovery = data.saved_recovery;
  const retryingSaved = savedRecovery?.status === "queued" || savedRecovery?.status === "running";
  const recovering = readiness?.input_state === "recovering" || retryingSaved;
  useEffect(() => {
    if (!recovering || busy) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      apiService.get<RunParameterCsv>(screenerParametersApi(market, initial.sequence), { signal: controller.signal })
        .then(next => { if (!controller.signal.aborted) setData(next); }).catch(() => {});
    }, 12_000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [market, initial.sequence, recovering, busy]);

  async function requestPartialCapture() {
    if (busy || data.upload) return;
    setBusy(true);
    setIssue("");
    try {
      await apiService.post(screenerParametersApi(market) + "/request?revision_id=" + data.base_revision_id, {});
      setData(await apiService.get<RunParameterCsv>(screenerParametersApi(market, data.sequence)));
    } catch (error) {
      setIssue(error instanceof Error ? error.message : "Could not request the exact saved partial roster.");
    } finally {
      setBusy(false);
    }
  }

  async function recoverSaved() {
    if (busy || retryingSaved) return;
    setBusy(true);
    setIssue("");
    try {
      const url = screenerParametersApi(market) + `/recover-saved?sequence=${data.sequence}`;
      setData(await apiService.post<RunParameterCsv>(url, {}));
    } catch (error) {
      setIssue(error instanceof Error ? error.message : "Could not queue the saved run recheck.");
    } finally {
      setBusy(false);
    }
  }

  async function publish(file: File) {
    if (busy) return;
    setBusy(true);
    setIssue("");
    try {
      const content = await encodeCsv(file, MAX_RUN_CSV_BYTES);
      const saved = await apiService.post<RunParameterCsv>(screenerParametersApi(market, data.sequence), {
        filename: file.name, content, base_revision_id: data.base_revision_id,
        ...(waitingOnly ? { waiting_run_only: true } : {}),
      }, { timeoutMs: 45_000 });
      setData(saved);
      setPasteOpen(false);
    } catch (error) {
      setIssue(error instanceof Error ? error.message : "Could not save the run CSV.");
    } finally {
      setBusy(false);
    }
  }

  function publishText(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const name = String(fields.get("filename") ?? "").trim();
    const content = String(fields.get("csv") ?? "");
    if (!content.trim()) {
      setIssue("Paste a CSV with the run's header and stock rows.");
      return;
    }
    void publish(new File([content], name, { type: "text/csv" }));
  }

  return <section className={`${scorecardPanel} min-w-0 space-y-4`} aria-label={`Run #${data.sequence} parameters`}>
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="space-y-1 text-sm text-slate-700">
        <h2 className="text-base font-semibold text-slate-950">Run #{data.sequence}</h2>
        <p>{data.rows.length.toLocaleString()} unique listings · 33 parameters · {data.blank_values.toLocaleString()} blank values</p>
        <p>Holdings metric coverage · {fullHeld}/{heldRows.length} all 33 populated; {emptyHeld} have no populated metrics. Population is not evidence qualification.</p>
        <p>Stage 1 snapshot · {data.holdings_as_of ? <time dateTime={data.holdings_as_of}>{runTime(data.holdings_as_of)}</time> : "Unavailable"}</p>
        <p>Merge revision #{data.base_revision_id}</p>
        {data.analysis_only && <p className="rounded border border-amber-400 bg-amber-50 px-2 py-1 text-amber-900">
          Partial source coverage · PARTIAL / ANALYSIS-ONLY · 0 executable orders
        </p>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <input className="sr-only" ref={fileInput} tabIndex={-1} type="file" accept=".csv,text/csv" aria-label="Run CSV file"
          disabled={busy || !data.rows.length} onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void publish(file);
          }} />
        <button type="button" className={scorecardButton} disabled={!data.rows.length}
          onClick={() => downloadCsv(data)}>Download CSV</button>
        <button type="button" className={scorecardButton} disabled={busy || !data.rows.length}
          onClick={() => fileInput.current?.click()}>Upload CSV</button>
        <button type="button" className={scorecardButton} disabled={busy || !data.rows.length} aria-expanded={pasteOpen}
          onClick={() => { setPasteOpen(open => !open); setIssue(""); }}>Paste CSV</button>
        {data.analysis_only && !data.upload && <button type="button"
          className={scorecardButton} disabled={busy || !data.rows.length}
          onClick={() => void requestPartialCapture()}>{readiness?.requested_at ? "Retry pending Stage 3 CSV wakeup (analysis only)" : "Resume Stage 3 CSV capture (analysis only)"}</button>}
        {savedRecovery?.available && <button type="button" className={scorecardButton} disabled={busy || retryingSaved}
          onClick={() => void recoverSaved()}>Recover inputs and recalculate scores</button>}
      </div>
    </div>
    <div className="flex flex-wrap gap-2" role="group" aria-label="CSV lists">
      {data.tabs.map(tab => <button key={tab.id} type="button" aria-pressed={selected.has(tab.id)}
        className={scorecardTab(selected.has(tab.id))} onClick={() => setSelected(current => {
          const next = new Set(current);
          if (next.has(tab.id)) next.delete(tab.id);
          else next.add(tab.id);
          return next;
        })}>{tab.name} <span className="tabular-nums">({counts.get(tab.id) ?? 0})</span></button>)}
    </div>
    {pasteOpen && <form onSubmit={publishText} className="grid gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
      <label className="grid gap-1 font-medium">
        CSV filename
        <input name="filename" className={fieldStyle} defaultValue={`run-${data.sequence}-33-input.csv`} required maxLength={240} disabled={busy} />
      </label>
      <label className="grid gap-1 font-medium">
        CSV content
        <textarea name="csv" className={`${fieldStyle} font-mono`} rows={5} required disabled={busy} />
      </label>
      <button type="submit" disabled={busy} className={`${scorecardButton} justify-self-start`}>Save CSV</button>
    </form>}
    {busy && <p role="status" className="text-sm text-slate-600">Saving run CSV…</p>}
    {issue && <p role="alert" className="text-sm text-red-700">{issue}</p>}
    <div className="text-sm text-slate-700" role="status">
      {data.upload ? <p className="break-words">{data.upload.filename} · Saved <time dateTime={data.upload.uploaded_at}>{runTime(data.upload.uploaded_at)}</time>
        {recovering ? " · Recovering missing inputs" : ` · Stage 3 input revision #${data.revision_id}`}</p>
        : <p>{recovering ? "Recovering verified Stage 3 inputs." : "Run CSV awaiting upload. Showing data already saved with the merged listings."}</p>}
      {data.upload?.recovered_from && <p>Recovered from saved input revision #{data.upload.recovered_from}.</p>}
      {coverage && <p>{coverage.ready}/{coverage.expected} listings have the required scorecard inputs.
        {readiness?.input_state === "partial" && " The remaining listings are unassessed."}</p>}
      {data.analysis_only && readiness?.rule_recovery && <p>Rule scorecards saved: {readiness.rule_recovery.saved}/{readiness.rule_recovery.planned}</p>}
      {retryingSaved && <p>Rechecking the original session for this saved run.</p>}
      {savedRecovery?.final_id && <p>Recalculated from verified inputs · Final #{savedRecovery.final_id}.</p>}
      {savedRecovery?.status === "unchanged" && <p>{savedRecovery.error ?? "Verified inputs are still unavailable for the remaining listings."}</p>}
    </div>
    {!!data.same_run_held_evidence?.length && <details className="text-sm text-slate-700">
      <summary className="cursor-pointer font-medium">{data.same_run_held_evidence.length} held listings use separate same-run archived observations (analysis only)</summary>
      <ul className="mt-2 space-y-1">
        {data.same_run_held_evidence.map(item => <li key={item.listing}>
          <strong>{item.listing}</strong> · {runTime(item.as_of)} · {item.source_reference} · capture #{item.portfolio_upload_id}. Not a screener match.
        </li>)}
      </ul>
    </details>}
    {readiness?.dispatch_error && <p role="alert" className="text-sm text-amber-800">{readiness.dispatch_error}</p>}
    {!!coverage?.unavailable.length && <details open={readiness?.input_state === "partial"} className="text-sm text-slate-700">
      <summary className="cursor-pointer font-medium">{coverage.unavailable.length} listings missing required inputs</summary>
      <ul className="mt-2 space-y-1" aria-label="Listings missing scorecard inputs">
        {coverage.unavailable.map(item => <li key={item.listing}>
          <strong>{item.listing}</strong> · {item.missing.join(", ")}. {item.reason}
        </li>)}
      </ul>
    </details>}
    {selected.size ? <PortfolioCsvTable key={[...selected].join("/")} data={{ ...data, rows }} market={market} />
      : <p className="text-sm text-slate-600">Select a list to view its stocks.</p>}
  </section>;
}

export function RunScreenerParameters({ market }: { market: CsvScope["market"] }) {
  const [anchor, setAnchor] = useState<string>();
  const [waitingOnly, setWaitingOnly] = useState(false);
  const [pending, setPending] = useState<{ sequence: number; base_revision_id: number }[]>();
  const [pendingError, setPendingError] = useState(false);
  const [trigger, setTrigger] = useState<{ available: boolean; enabled: boolean }>();
  const [triggerBusy, setTriggerBusy] = useState(false);
  const [triggerIssue, setTriggerIssue] = useState(false);
  const [result, setResult] = useState<{ anchor: string; data?: RunParameterCsv; error?: string }>();
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const update = () => {
      setAnchor(window.location.hash.slice(1));
      setWaitingOnly(new URLSearchParams(window.location.search).get("waiting") === "1");
    };
    update();
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  useEffect(() => {
    if (anchor !== "") return;
    const controller = new AbortController();
    apiService.get<{ sequence: number; base_revision_id: number }[]>(screenerParametersApi(market) + "/pending",
      { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) { setPending(data); setPendingError(false); }
    }).catch(() => { if (!controller.signal.aborted) setPendingError(true); });
    apiService.get<{ available: boolean; enabled: boolean }>(screenerParametersApi(market) + "/gpt-trigger",
      { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) setTrigger(data);
    }).catch(() => { if (!controller.signal.aborted) setTriggerIssue(true); });
    return () => controller.abort();
  }, [anchor, market]);

  async function changeTrigger(enabled: boolean) {
    setTriggerBusy(true);
    setTriggerIssue(false);
    try {
      const saved = await apiService.put<{ available: boolean; enabled: boolean }>(
        screenerParametersApi(market) + "/gpt-trigger", { enabled });
      setTrigger(saved);
    } catch {
      setTriggerIssue(true);
    } finally {
      setTriggerBusy(false);
    }
  }
  useEffect(() => {
    if (anchor === undefined) return;
    const run = anchor && /^(?:run-)?([1-9]\d*)$/.exec(anchor);
    const sequence = run ? Number(run[1]) : undefined;
    if (anchor && (!sequence || !Number.isSafeInteger(sequence))) return;
    const controller = new AbortController();
    apiService.get<RunParameterCsv>(screenerParametersApi(market, sequence), { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setResult({ anchor, data }); })
      .catch(error => {
        if (controller.signal.aborted) return;
        const message = error instanceof APIError && error.status === 404
          ? "Merge contenders needs to finish before this run's parameter table is available."
          : "Could not load the run's parameter table.";
        setResult({ anchor, error: message });
      });
    return () => controller.abort();
  }, [anchor, market, reload]);
  const current = result?.anchor === anchor ? result : undefined;
  const invalid = Boolean(anchor && (!/^(?:run-)?[1-9]\d*$/.test(anchor) ||
    !Number.isSafeInteger(Number(anchor.replace(/^run-/, "")))));
  const broker = market === "india" ? "zerodha#india-workflow" : "indmoney-us#us-workflow";
  return <div className="min-w-0 space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold text-slate-950">Get Technical and Fundamental parameters</h1>
      <Link className={scorecardButton} href={`/console/${broker}`}>Back to workflow</Link>
    </div>
    {anchor === "" && <section className={scorecardPanel} aria-label="Runs waiting for Stage 3 inputs">
      <h2 className="text-sm font-semibold text-slate-950">Runs waiting for Stage 3 inputs</h2>
      {trigger?.available && <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={trigger.enabled} disabled={triggerBusy}
          onChange={event => void changeTrigger(event.target.checked)} />
        Trigger GPT after Merge contenders
      </label>}
      {triggerIssue && <p role="alert">Could not load or save the GPT trigger setting.</p>}
      {pendingError && <p role="alert">Could not check waiting runs.</p>}
      {!pendingError && (pending ? (pending.length
        ? <ul className="space-y-1">{pending.map(run => <li key={run.base_revision_id}>
          <a className="text-indigo-700 underline"
            href={`${screenerParametersHref(market)}?waiting=1#run-${run.sequence}`}>Run #{run.sequence}</a>
        </li>)}</ul>
        : <p>No runs are waiting for a parameter CSV.</p>) : <p role="status">Checking waiting runs…</p>)}
    </section>}
    {invalid && <p role="alert">Open a valid run number from the workflow.</p>}
    {!invalid && !current && <p role="status" className="text-sm text-slate-600">Loading run parameters…</p>}
    {!invalid && current?.error && <p role="alert" className="text-sm text-slate-700">{current.error}{" "}
      <button className="underline" type="button" onClick={() => { setResult(undefined); setReload(value => value + 1); }}>Retry</button>
    </p>}
    {current?.data && <ParameterTable key={current.data.base_revision_id} initial={current.data}
      market={market} waitingOnly={waitingOnly} />}
  </div>;
}
