"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { screenerHref } from "@/lib/screenerLibrary";
import { CsvScreenerControls, csvButton, useCsvScreener } from "./CsvScreenerTile";
import { csvApi, csvDate, csvHref, mappingField, type CsvClient, type CsvDetails, type CsvHistory,
  type CsvMapping, type CsvScope, type CsvState, type CsvSummary } from "./csvScreener";

const inputStyle = "block w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-900";
const sectionStyle = "space-y-3 rounded-xl border border-slate-200 bg-white p-4";

function useCsvRead<T>(client: CsvClient, path: string | null) {
  const [reply, setReply] = useState<{ path: string; value?: T; issue?: string }>();
  useEffect(() => {
    if (!path) return;
    let current = true;
    client.get<T>(path).then(value => { if (current) setReply({ path, value }); }, error => {
      if (current) setReply({ path, issue: String(error) });
    });
    return () => { current = false; };
  }, [client, path]);
  return reply?.path === path ? reply : undefined;
}

export function CsvScreenerStage({ client, scope, back, boardName, assigned, assignment, onRemove, view, record }: {
  client: CsvClient; scope: CsvScope; back: string; boardName: string; assigned: boolean; assignment?: ReactNode;
  onRemove: () => void; view?: string; record?: number;
}) {
  const model = useCsvScreener(client, scope);
  const historyReceipt = useCsvRead<CsvSummary>(client, view === "history" && record ? `${csvApi(scope)}/history/${record}` : null);
  const analysis = view === "output" ? record ?? model.value?.output?.id
    : view === "history" ? historyReceipt?.value?.id : model.value?.active?.id;
  return <main className="mx-auto max-w-6xl space-y-4 p-4 text-slate-900 sm:p-7">
    <div className="flex flex-wrap items-center gap-4 text-sm font-medium text-indigo-700">
      <Link href={back} className="hover:underline">Back to {boardName} · Stage 2</Link>
      <Link href={screenerHref(scope.strategy, "", scope.market)} className="hover:underline">Screener Catalogue</Link>
    </div>
    <section className={sectionStyle}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-semibold">CSV Screener</h1>
        {assignment}
      </div>
      {model.value && <div className="space-y-1 text-sm text-slate-600">
        <p>Sources {model.value.market.sources.join(", ")} and other CSV exports · Currency {model.value.market.currency}</p>
        <p>Benchmarks {model.value.market.benchmarks.join(", ")}</p>
      </div>}
      <CsvScreenerControls scope={scope} model={model} assigned={assigned} onRemove={onRemove}/>
    </section>
    {view === "history" && <History client={client} scope={scope} model={model} assigned={assigned}/>}
    {historyReceipt?.issue && <p role="alert" className="text-rose-800">{historyReceipt.issue}</p>}
    {analysis && model.value && <Review key={`${view}-${analysis}`} client={client} scope={scope} analysis={analysis}
      model={model} view={view} assigned={assigned}/>}
  </main>;
}

function History({ client, scope, model, assigned }: { client: CsvClient; scope: CsvScope; model: ReturnType<typeof useCsvScreener>; assigned: boolean }) {
  const [pages, setPages] = useState<number[]>([]);
  const before = pages.at(-1);
  const [searchVersion, setSearchVersion] = useState(0);
  const reply = useCsvRead<CsvHistory>(client, `${csvApi(scope)}/history?${before ? `before=${before}&` : ""}v=${model.value?.version ?? 0}-${searchVersion}`);
  return <section className={sectionStyle}>
    <h2 className="text-lg font-semibold">Upload history</h2>
    {!reply && <p role="status">Loading upload history…</p>}
    {reply?.issue && <p role="alert" className="text-rose-800">{reply.issue} <button className="underline" type="button" onClick={() => setSearchVersion(value => value + 1)}>Retry</button></p>}
    {reply?.value?.items.length === 0 && <p className="text-sm text-slate-600">No CSV uploads saved for this strategy.</p>}
    {reply?.value?.items.map(item => <div key={item.id} className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3 text-sm">
      <span className="mr-auto break-all font-medium">{item.filename}{model.value && <small className="block text-slate-600">{csvDate(item.uploaded_at, model.value.market.timezone)}</small>}</span>
      <Link className={csvButton} href={csvHref(scope, "history", item.id)}>View import</Link>
      {assigned && <button className={csvButton} type="button" disabled={model.busy || model.value?.active?.upload_id === item.id}
        onClick={() => void model.change("reuse", () => ({ upload_id: item.id }), "Saved CSV restored for this strategy.")}>Reuse import</button>}
    </div>)}
    {(before || reply?.value?.next_before) && <div className="flex gap-2">
      <button type="button" className={csvButton} disabled={!before} onClick={() => setPages(value => value.slice(0, -1))}>Newer</button>
      <button type="button" className={csvButton} disabled={!reply?.value?.next_before}
        onClick={() => { if (reply?.value?.next_before) setPages(value => [...value, reply.value!.next_before!]); }}>Older</button>
    </div>}
  </section>;
}

function Review({ client, scope, analysis, model, view, assigned }: {
  client: CsvClient; scope: CsvScope; analysis: number; model: ReturnType<typeof useCsvScreener>; view?: string; assigned: boolean;
}) {
  const [offset, setOffset] = useState(0);
  const output = view === "output";
  const reply = useCsvRead<CsvDetails>(client, `${csvApi(scope)}/analyses/${analysis}?offset=${offset}&view=${output ? "output" : "preview"}`);
  const data = reply?.value;
  if (reply?.issue) return <p role="alert" className="text-rose-800">{reply.issue}</p>;
  if (!data || !model.value) return <p role="status">Loading CSV data…</p>;
  return <section className={sectionStyle}>
    <h2 className="text-lg font-semibold">{view === "mapping" ? "Column mapping" : output ? "Screener output" : "Imported data"}</h2>
    <p className="break-all text-sm text-slate-600">{data.summary.filename} · {data.summary.source}</p>
    {data.warnings.length > 0 && <ul className="list-disc space-y-1 rounded-md bg-amber-50 py-2 pl-7 pr-3 text-sm text-amber-950">
      {data.warnings.map(warning => <li key={warning}>{warning}</li>)}
    </ul>}
    {view === "mapping" ? <MappingForm data={data} state={model.value} disabled={model.busy || !assigned}
      market={scope.market} save={mapping => void model.change("mapping", () => ({ mapping }), "Column mapping applied.")}/>
      : <>
        <CsvTable data={data} output={output} timezone={model.value.market.timezone}/>
        {data.total > 15 && <div className="flex flex-wrap items-center gap-2 text-sm">
          <button type="button" className={csvButton} disabled={offset === 0} onClick={() => setOffset(value => value - 15)}>Previous</button>
          <span>Rows {data.offset + 1}–{data.offset + data.rows.length} of {data.total}</span>
          <button type="button" className={csvButton} disabled={offset + 15 >= data.total} onClick={() => setOffset(value => value + 15)}>Next</button>
        </div>}
      </>}
  </section>;
}

function CsvTable({ data, output, timezone }: { data: CsvDetails; output: boolean; timezone: string }) {
  const columns = output ? data.columns.filter(column => column.kind === "parameter") : data.columns;
  const cell = "min-w-32 max-w-72 whitespace-pre-wrap break-words px-3 py-2 align-top";
  return <div className="overflow-x-auto rounded-lg border border-slate-200" tabIndex={0} aria-label="CSV data table">
    <table className="min-w-full text-left text-sm">
      <thead className="bg-slate-50"><tr>
        <th scope="col" className="px-3 py-2">CSV row</th><th scope="col" className={cell}>{output ? "Verified listing" : "Match status"}</th>
        {output && <><th scope="col" className={cell}>Data timestamp</th><th scope="col" className={cell}>Benchmarks</th></>}
        {columns.map(column => <th key={column.index} scope="col" className={cell}>{column.name}</th>)}
      </tr></thead>
      <tbody>{data.rows.map(row => <tr key={row.line} className="border-t border-slate-200">
        <td className="px-3 py-2 align-top tabular-nums">{row.line}</td>
        <td className={cell}>
          {row.security && <p className="font-medium">{row.security.exchange}:{row.security.symbol}</p>}
          {!output && <p className={row.status === "unmatched" ? "text-rose-800" : "text-slate-600"}>
            {row.status === "valid" ? "Matched" : row.status === "duplicate" ? "Duplicate" : "Unmatched"}{row.reason && ` · ${row.reason}`}</p>}
          {row.warning && <p className="text-amber-900">{row.warning}</p>}
        </td>
        {output && <><td className={cell}>{row.imported.as_of ? csvDate(row.imported.as_of, timezone) : "Unspecified"}</td>
          <td className={cell}>{row.imported.benchmarks?.join(", ") || "—"}</td></>}
        {columns.map((column, i) => {
          const value = output ? row.imported.values[i] : row.raw[column.index];
          const formatted = typeof value === "number" ? value.toLocaleString("en-IN", { maximumSignificantDigits: 14 }) : value;
          const unit = output && row.imported.units[i];
          return <td key={column.index} className={cell}>{formatted ?? "—"}{unit && unit !== "number" && ` ${unit}`}</td>;
        })}
      </tr>)}</tbody>
    </table>
  </div>;
}

function MappingForm({ data, state, disabled, market, save }: {
  data: CsvDetails; state: CsvState; disabled: boolean; market: CsvScope["market"]; save: (mapping: CsvMapping) => void;
}) {
  const units = ["auto", "absolute", "percent", "ratio", ...(market === "india" ? ["crore", "lakh crore"] : ["million", "billion"])];
  return <form className="space-y-4" onSubmit={event => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const columns = Object.fromEntries(data.columns.map(column => [column.index, {
      field: String(form.get(`field-${column.index}`)), unit: String(form.get(`unit-${column.index}`)),
    }]));
    save({ columns, source: String(form.get("source")), as_of: String(form.get("as_of")).trim() });
  }}>
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="space-y-1 text-sm font-medium">Export source
        <select name="source" className={inputStyle} defaultValue={data.summary.source}>
          {[...state.market.sources, "CSV upload"].map(name => <option key={name}>{name}</option>)}
        </select>
      </label>
      <label className="space-y-1 text-sm font-medium">Default data date or timestamp
        <input name="as_of" className={inputStyle} placeholder="YYYY-MM-DD" maxLength={40} defaultValue={data.mapping.as_of ?? ""}/>
      </label>
    </div>
    <p className="text-sm text-slate-600">A row’s data date takes precedence. Unmapped parameters keep their original column headers and values.</p>
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {data.columns.map(column => <fieldset key={column.index} className="space-y-2 rounded-lg border border-slate-200 p-2">
        <legend className="max-w-full break-words px-1 text-sm font-medium">{column.name}</legend>
        <label className="block text-xs text-slate-700">Field
          <select name={`field-${column.index}`} className={inputStyle} defaultValue={column.field}>
            {["parameter", ...state.fields].map(field => <option key={field} value={field}>{mappingField(field)}</option>)}
          </select>
        </label>
        <label className="block text-xs text-slate-700">Unit
          <select name={`unit-${column.index}`} className={inputStyle} defaultValue={column.unit}>
            {[...new Set([...units, column.unit])].map(unit => <option key={unit}>{unit}</option>)}
          </select>
        </label>
      </fieldset>)}
    </div>
    <button type="submit" className={csvButton} disabled={disabled}>Apply column mapping</button>
  </form>;
}
