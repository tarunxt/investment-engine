"use client";

import { useEffect, useRef, useState } from "react";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import type { CardResult, CardRow } from "@/lib/independentScorecards";
import type { BoardMarket } from "@/lib/scorecardBoard";
import { Table } from "../ScorecardPresentation";
import { date, labels, type Output, type Row } from "./model";
import { IndiaScoreDetails } from "./ScoreCalculation";

type ScoreResult = Pick<CardResult, "rows"> & Partial<Pick<CardResult,
  "id" | "as_of" | "status" | "error" | "native_output" | "input_count" | "revision_id" | "recovered_from">>;

const outcomes = {
  scored: "Scored",
  no_setup: "No qualifying setup",
  missing: "Missing evidence",
  pending: "Pending",
  unresolved: "Unresolved listing",
  unsupported: "Unsupported listing",
  failed: "Failed",
  cancelled: "Cancelled",
} as const;
type Outcome = keyof typeof outcomes;
type ScoreRow = {
  listing: string;
  name: string;
  outcome: Outcome;
  score: number | null;
  asOf: string;
  source: string;
  reason: string;
  reasonCode: string;
  entryState: string;
  bounceTrace: { first: string; last: string; peakAt: string; peakPrice: number | null } | null;
  points: Record<string, number | null>;
  evidence: Record<string, unknown>;
  native?: Row;
};

const factors = Object.entries(labels);
const factorHeaders = factors.map(([, label]) => label + " points");
const headers = ["Listing", "Company", "Outcome", "Score /100", "Reason", "Evidence cutoff", "Source"];
const text = (value: unknown) => typeof value === "string" ? value : "";
const numeric = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : null;
const object = (value: unknown): Record<string, unknown> =>
  value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const sourceText = (value: unknown) => Array.isArray(value) ? value.map(text).filter(Boolean).join(", ") : text(value);
const evidenceTime = (value: string) => value.length <= 10 || Number.isNaN(Date.parse(value)) ? value : date(value) + " IST";

function outcomeOf(value: unknown, score: number | null): Outcome {
  if (typeof value === "string" && Object.hasOwn(outcomes, value)) return value as Outcome;
  return score == null ? "missing" : "scored";
}

function nativeCardRow(row: Row): CardRow {
  return {
    listing: row.symbol, score: row.score ?? null, coverage: row.score == null ? "Unassessed" : "Complete",
    setup_state: row.setup_state, reason_code: row.reason_code, entry_state: row.entry_state,
    name: row.name, source: row.source, evidence: row.evidence, bounce_trace: row.bounce_trace,
  };
}

function scoreRows(result: ScoreResult): ScoreRow[] {
  const native = new Map(result.native_output?.state.rows?.map(row => [row.symbol, row]));
  const rows = result.rows.length || result.input_count != null ? result.rows : Array.from(native.values(), nativeCardRow);
  return rows.map(row => {
    const legacy = native.get(row.listing);
    const output = object(row.output);
    const evidence = object(row.evidence ?? legacy?.evidence);
    const bounce = object(evidence.bounce_trace ?? row.bounce_trace ?? legacy?.bounce_trace);
    const points = object(row.points ?? legacy?.points);
    const score = numeric(row.score === undefined ? output["Score /100"] : row.score);
    const outcome = outcomeOf(row.setup_state, score);
    return {
      listing: row.listing, name: text(row.name) || text(output.Company), outcome, score,
      asOf: text(evidence.as_of) || text(evidence.session) || text(output.Session) || result.as_of || result.native_output?.state.market_as_of || "",
      source: text(output.Source) || sourceText(row.source) || sourceText(legacy?.source ?? legacy?.sources),
      reason: text(output.Reason) || text(row.reason) || legacy?.reason || outcomes[outcome],
      reasonCode: text(row.reason_code) || legacy?.reason_code || "",
      entryState: text(row.entry_state) || legacy?.entry_state || "",
      bounceTrace: text(bounce.first_touch) && text(bounce.last_touch) ? {
        first: text(bounce.first_touch), last: text(bounce.last_touch),
        peakAt: text(bounce.peak_at), peakPrice: numeric(bounce.peak_price),
      } : null,
      points: Object.fromEntries(factors.map(([key, label]) => [
        key, numeric(points[key] ?? points[label] ?? output[label]),
      ])),
      evidence, native: legacy,
    };
  });
}

function csvValue(value: string | number | null) {
  if (value == null) return "";
  const cell = typeof value === "string" && (/^\s*[=+@-]/.test(value) || /^[\t\r\n]/.test(value)) ? "'" + value : String(value);
  return '"' + cell.replaceAll('"', '""') + '"';
}

export function bottomScoreCsv(result: ScoreResult, market: BoardMarket = "india") {
  const columns = [...headers, "Reason code", "Entry state", ...factorHeaders,
    "Score bounce first touch", "Score bounce second touch", "Score bounce peak time", "Score bounce peak price",
    "Portfolio", "Saved receipt", "Input revision", "Recovered from", "Expected inputs", "Saved status"];
  const rows = scoreRows(result);
  const values = rows.map(row => [
    row.listing, row.name, outcomes[row.outcome], row.score, row.reason, row.asOf, row.source,
    row.reasonCode, row.entryState, ...factors.map(([key]) => row.points[key]),
    row.bounceTrace?.first ?? "", row.bounceTrace?.last ?? "", row.bounceTrace?.peakAt ?? "", row.bounceTrace?.peakPrice ?? null,
    market, result.id ?? null, result.revision_id ?? null, result.recovered_from ?? null,
    result.input_count ?? rows.length, result.status ?? "",
  ]);
  return [columns, ...values].map(items => items.map(csvValue).join(",")).join("\r\n");
}

function download(result: ScoreResult, market: BoardMarket) {
  const url = URL.createObjectURL(new Blob(["\ufeff", bottomScoreCsv(result, market)], {type:"text/csv;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = `bottom-fishing-${market}${result.id ? "-attempt-" + result.id : ""}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function BottomScoreResults({result, market = "india", view = "scores", empty = "No listings were recorded for this run."}: {
  result: ScoreResult;
  market?: BoardMarket;
  view?: "scores" | "calculations" | "flow";
  empty?: string;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [selected, setSelected] = useState<ScoreRow | null>(null);
  const [filter, setFilter] = useState<Outcome | "all">("all");
  const [search, setSearch] = useState("");
  const rows = scoreRows(result);
  const query = search.trim().toLocaleLowerCase();
  const visible = rows.filter(row => (filter === "all" || row.outcome === filter) &&
    (row.listing + " " + row.name).toLocaleLowerCase().includes(query));
  const count = (outcome: Outcome) => rows.filter(row => row.outcome === outcome).length;
  const expected = result.input_count ?? rows.length;
  const standaloneFlow = view === "flow" && result.native_output && result.native_output.mode !== "OG Strategy";
  const columns = [
    ...headers,
    ...(view === "flow" ? ["Entry state"] : []),
    ...(view === "calculations" ? factorHeaders : []),
    ...(standaloneFlow ? ["Discovered (IST)", "Qty"] : []),
  ];

  useEffect(() => {
    if (selected && !dialog.current?.open) dialog.current?.showModal();
  }, [selected]);

  return <div className="space-y-3">
    {result.error && <p role="alert" className="text-sm text-amber-900">{result.error}</p>}
    {rows.length > 0 && <><p className="text-sm text-slate-700">
      {rows.length}/{expected} listings returned · {count("scored")} scored · {count("no_setup")} no setup · {count("pending")} pending · {rows.length - count("scored") - count("no_setup") - count("pending")} unassessed
    </p>
    <div className="flex flex-wrap items-end gap-3 text-sm">
      <label className="grid gap-1">Find a listing
        <input value={search} onChange={event => setSearch(event.target.value)} className="rounded border px-2 py-1" />
      </label>
      <label className="grid gap-1">Outcome
        <select value={filter} onChange={event => setFilter(event.target.value as Outcome | "all")} className="rounded border px-2 py-1">
          <option value="all">All outcomes</option>
          {Object.entries(outcomes).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      {view !== "flow" && <button type="button" className="rounded border border-indigo-200 px-3 py-1 text-indigo-800" onClick={() => download(result, market)}>Export CSV</button>}
    </div></>}
    {expected !== rows.length && <p role="alert">The saved result contains {rows.length} of its {expected} input listings.</p>}
    <Table columns={columns} empty={rows.length ? "No listings match these filters." : empty}
      rows={visible.map(row => ({key:row.listing, cells:[
        <TradingViewSymbolLink key="listing" symbol={row.listing} market={market === "india" ? "india" : "us"}/>,
        row.name || "—",
        outcomes[row.outcome],
        <span key="score" data-sort-value={row.score ?? ""}><button type="button" aria-label={`Score calculation for ${row.listing}`}
          className="text-indigo-700 underline underline-offset-2" onClick={() => setSelected(row)}>{row.score?.toFixed(2) ?? "—"}</button></span>,
        row.reason,
        <span key="cutoff" data-sort-value={row.asOf}>{row.asOf ? evidenceTime(row.asOf) : "—"}</span>,
        row.source || "—",
        ...(view === "flow" ? [row.entryState ? row.entryState.replaceAll("_", " ") : "—"] : []),
        ...(view === "calculations" ? factors.map(([key]) => row.points[key] ?? "—") : []),
        ...(standaloneFlow ? [date(result.native_output?.state.setups?.[row.listing]?.discovered ?? row.native?.discovered), row.native?.qty ?? "—"] : []),
      ]}))}/>
    <dialog ref={dialog} onClose={() => setSelected(null)} aria-label={selected ? `Score calculation for ${selected.listing}` : "Score calculation"}
      className="m-auto max-h-[85vh] w-[min(42rem,94vw)] overflow-auto rounded-xl border p-5 shadow-lg backdrop:bg-slate-900/40">
      {selected && <><div className="mb-3 flex items-center justify-between gap-4">
        <h3 className="text-lg font-semibold">{selected.listing} · Score calculation</h3>
        <button type="button" className="text-indigo-700" onClick={() => dialog.current?.close()}>Close</button>
      </div>
      <p className="mb-2">{outcomes[selected.outcome]} · {selected.reason}</p>
      {selected.entryState && <p className="mb-2 text-sm text-slate-600">Entry state · {selected.entryState.replaceAll("_", " ")}</p>}
      {selected.bounceTrace && <p className="mb-2 text-sm text-slate-600">
        Support touches used for score · {evidenceTime(selected.bounceTrace.first)} and {evidenceTime(selected.bounceTrace.last)}.
        {selected.bounceTrace.peakAt && ` Peak on ${evidenceTime(selected.bounceTrace.peakAt)}`}
        {selected.bounceTrace.peakPrice != null && ` at ${market === "india" ? "₹" : "$"}${selected.bounceTrace.peakPrice.toFixed(2)}`}
        {selected.bounceTrace.peakAt || selected.bounceTrace.peakPrice != null ? "." : ""}
      </p>}
      {market === "india" && selected.native && result.native_output
        ? <IndiaScoreDetails row={selected.native} output={result.native_output}/>
        : <Table columns={["Factor", "Points"]} empty="No factor breakdown was recorded for this listing."
          rows={factors.filter(([key]) => selected.points[key] != null).map(([key, label]) => ({key, cells:[label, selected.points[key]]}))}/>}
      {Object.keys(selected.evidence).length > 0 && <details className="mt-4"><summary>Saved evidence</summary>
        <pre className="mt-2 whitespace-pre-wrap break-words text-xs">{JSON.stringify(selected.evidence, null, 2)}</pre>
      </details>}</>}
    </dialog>
  </div>;
}

export function nativeScoreResult(output: Output): ScoreResult {
  return {
    rows: (output.state.rows ?? []).map(nativeCardRow), native_output: output, id: output.request_id,
    as_of: output.state.market_as_of, input_count: output.state.scorecard_inputs?.candidate_count,
  };
}
