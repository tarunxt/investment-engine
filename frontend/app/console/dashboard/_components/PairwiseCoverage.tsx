"use client";

import { useMemo, useState } from "react";
import type {CardResult} from "@/lib/independentScorecards";
import { activePairRecovery, pairwiseIsActive, unjudgedPairwiseRows } from "@/lib/pairwisePresentation";
import {Grid} from "./ScorecardResultGrid";

const rowsPerPage = 24;
const pageButton = "rounded border px-2 py-1 disabled:opacity-50";

function UnjudgedComparisons({ result, remaining }: { result: CardResult; remaining: number }) {
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState(0);
  const rows = useMemo(() => open ? unjudgedPairwiseRows(result) : [], [open, result]);
  const lastPage = Math.max(0, Math.ceil(rows.length / rowsPerPage) - 1);
  const current = Math.min(page, lastPage);
  const start = current * rowsPerPage;
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer font-medium">Unjudged comparisons ({remaining})</summary>
    {open && <div className="mt-2 space-y-2">
      {rows.length !== remaining && <p>Pair-level records identify {rows.length} of {remaining} unjudged comparisons for this output.</p>}
      {rows.length > 0 && <Grid rows={rows.slice(start, start + rowsPerPage)} />}
      {lastPage > 0 && <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={pageButton} disabled={current === 0} onClick={() => setPage(current - 1)}>Previous comparisons</button>
        <span aria-live="polite">{start + 1}–{Math.min(start + rowsPerPage, rows.length)} of {rows.length}</span>
        <button type="button" className={pageButton} disabled={current === lastPage} onClick={() => setPage(current + 1)}>Next comparisons</button>
      </div>}
    </div>}
  </details>;
}

export function PairwiseCoverage({result,market}:{result:CardResult;market:"zerodha"|"indmoneyUs"}) {
  const c=result.pair_counts;
  if (!c) return null;
  const recovery = result.recovery && "phase" in result.recovery ? result.recovery : undefined;
  const active = pairwiseIsActive(result);
  const retryLabel = recovery?.next_at && activePairRecovery(recovery) ? new Date(recovery.next_at * 1000).toLocaleString(
    market === "indmoneyUs" ? "en-US" : "en-IN", {
      timeZone: market === "indmoneyUs" ? "America/New_York" : "Asia/Kolkata", timeZoneName: "short",
    },
  ) : null;
  const unresolved = Math.max(0, c.eligible - c.judged);
  const unjudged = Math.max(0, c.expected - c.judged);
  const sources = (result.evidence_readiness ?? []).filter(row => typeof row.closing_candle === "string");
  return <section aria-label="Pairwise evidence coverage" className="space-y-2 rounded-lg border p-3 text-sm">
    <h3 className="font-semibold">{c.mode==="balanced" ? "Balanced trial" : "Full round robin"} · {c.judged}/{c.expected} pairs judged</h3>
    <p>{c.ready}/{c.listings} listings have usable evidence. {c.complete_stocks}/{c.listings} have all scheduled opponents judged.</p>
    <p>{unresolved} eligible pairs {active ? "await a judgment" : "remain unresolved"}. {c.one_missing} pairs lack evidence on one side and {c.both_missing} on both. {c.benchmark_ready}/{c.listings} have benchmark-relative returns.</p>
    {unjudged > 0 && <UnjudgedComparisons key={result.id} result={result} remaining={unjudged} />}
    {!!sources.length && <p>Closing candles · {sources.filter(row=>String(row.closing_candle).startsWith("Reused from")).length} reused from earlier runs · {sources.filter(row=>row.closing_candle==="Verified in this run").length} verified in this run · {sources.filter(row=>row.closing_candle==="Still missing").length} missing.</p>}
    {c.jobs===0 && unresolved>0 && <p>{active ? "Waiting for a model batch." : "No model batch was recorded for the unresolved pairs."}</p>}
    <p>{c.returned} pairs have a recorded response. {c.jobs} model jobs in this attempt{c.carried ? ` · ${c.carried} previous judgments retained` : ""}.</p>
    {result.attempt_cost_inr!=null && <p>Estimated LLM cost ₹{result.attempt_cost_inr.toFixed(2)}{result.attempt_elapsed_seconds!=null ? ` · ${Math.round(result.attempt_elapsed_seconds)} seconds` : ""}.</p>}
    {!!result.observed_at && <p>Decision cutoff {result.as_of} · evidence retrieved {result.observed_at}</p>}
    {recovery && <div>
      <p>Recovery · {recovery.phase}{retryLabel ? " · next check "+retryLabel : ""}</p>
      {recovery.error && <p>{recovery.error}</p>}
      {Object.keys(recovery.listings).length>0 && <details><summary>Recovery by listing</summary>
        <Grid rows={Object.entries(recovery.listings).map(([listing,gap])=>({
          Listing:listing, Missing:gap.needs.join(", "), Reason:gap.reason, Attempts:gap.attempts,
          "Last attempt":gap.last_attempt ? new Date(gap.last_attempt*1000).toISOString() : null,
          "Last recovered component":gap.last_success ? new Date(gap.last_success*1000).toISOString() : null,
          "Next retry":gap.next_retry ? new Date(gap.next_retry*1000).toISOString() : null,
        }))}/></details>}
    </div>}
    {!!result.batch_diagnostics?.length && <details><summary>Model batch diagnostics</summary><Grid rows={result.batch_diagnostics}/></details>}
    {!!result.pair_diagnostics?.length && <details><summary>Comparison validation diagnostics</summary><Grid rows={result.pair_diagnostics}/></details>}
    {!!result.evidence_readiness?.length && <details><summary>Evidence by listing</summary><Grid rows={result.evidence_readiness}/></details>}
  </section>;
}
