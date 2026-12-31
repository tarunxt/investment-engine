"use client";

import { useEffect, useMemo, useState } from "react";
import { workflowFinalMean, type BasketScoreHistory, type WorkflowFinalObservation } from "@/lib/basketDisplayCalculations";
import type { BasketFinal, FinalRow } from "@/lib/independentScorecards";
import { apiService } from "@/services/api";
import { BasketMetricPopup } from "./BasketMetricPopup";
import { WorkflowMeanCalculation, WorkflowScoreDetail } from "./WorkflowScoreHistory";

const days = 5;
const label = `${days}-day mean of Workflow final score`;
const format = (score: number) => score.toLocaleString("en-IN", { minimumFractionDigits: 5, maximumFractionDigits: 5 });

export function useAnalysisBasketScoreHistory(final: BasketFinal, market: BasketScoreHistory["market"]) {
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState<{ scope: string; listing: string }>();
  const [scoreDetail, setScoreDetail] = useState<WorkflowFinalObservation>();
  const { id, sequence, updated_at: asOf } = final;
  const symbols = [...new Set(final.rows.map(row => row.symbol))].sort().join(",");
  const scope = `${market}:${id}:${sequence}:${asOf}`;
  const request = useMemo(() => ({ scope, symbols, retry }), [scope, symbols, retry]);
  const [response, setResponse] = useState<{ request: typeof request; data?: BasketScoreHistory; error?: string }>();
  const timestamp = Date.parse(asOf ?? "");
  const ready = id !== null && Boolean(symbols) && Number.isFinite(timestamp);

  useEffect(() => {
    if (!ready || id === null) return;
    const controller = new AbortController();
    void apiService.getBasketScoreHistory({ market, symbols: symbols.split(","), days, as_of: asOf,
      basis: "analysis_workflow_final", analysis_final_id: id }, controller.signal).then(data => {
      if (controller.signal.aborted) return;
      if (data.basis !== "analysis_workflow_final" || data.analysis_final_id !== id || data.market !== market
        || data.days !== days || Date.parse(data.as_of) !== timestamp || Date.parse(data.window_start) !== timestamp - days * 86400000
        || !Array.isArray(data.symbols) || data.symbols.slice().sort().join(",") !== symbols
        || !Array.isArray(data.workflow_finals) || typeof data.truncated !== "boolean") {
        throw new Error("Historical score response scope does not match this basket.");
      }
      setResponse({ request, data: { ...data, workflow_finals: data.workflow_finals.map(row => ({
        ...row, currentBasket: row.source === "analysis_only" && row.final_id === id && row.sequence === sequence,
      })) } });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setResponse({ request, error: error instanceof Error ? error.message : "Historical scores could not be loaded." });
    });
    return () => controller.abort();
  }, [request, ready, id, asOf, timestamp, market, symbols, sequence]);

  const active = response?.request === request ? response : undefined;
  const data = active?.data;
  const loading = ready && !active;
  const means = useMemo(() => new Map(data ? final.rows.map(row => [row.listing, workflowFinalMean(data, row.symbol, row.exchange)]) : []), [data, final.rows]);
  const listing = selected?.scope === scope ? final.rows.find(row => row.listing === selected.listing) : undefined;
  const activeMean = listing && means.get(listing.listing);
  const missing = active?.error || !ready ? "History unavailable" : data?.truncated ? "History incomplete" : "No eligible score";

  const cell = (row: FinalRow) => {
    const mean = means.get(row.listing);
    const count = mean?.rows.length ?? 0;
    const partial = mean?.rows.filter(score => score.source === "analysis_only").length ?? 0;
    return <td className="whitespace-nowrap px-4 py-3" data-column-label="Historical Weighted Score"
      data-sort-value={mean?.score ?? ""}>
      <button type="button" className="rounded text-blue-700 hover:text-blue-500 focus-visible:ring-2 focus-visible:ring-blue-400"
        aria-label={`${row.symbol} Historical Weighted Score calculation`} aria-haspopup="dialog"
        onClick={() => { setSelected({ scope, listing: row.listing }); setScoreDetail(undefined); }}>
        {loading ? "Loading…" : mean?.score == null ? missing : format(mean.score)}
      </button>
      {mean?.score != null && <small className="block text-slate-600">
        {count} {count === 1 ? "workflow" : "workflows"}{partial > 0 && ` · ${partial} analysis only`}
      </small>}
    </td>;
  };

  const popup = listing && <>
    <BasketMetricPopup title={label} eyebrow={listing.listing} wide covered={Boolean(scoreDetail)} onClose={() => setSelected(undefined)}
      summary={{ label: "Mean Workflow final score", value: loading ? "Loading…" : activeMean?.score == null ? missing : format(activeMean.score),
        subtitle: "Out of 100 · equal weight per workflow", metrics: [{ label: "Lookback", value: `${days} days` },
          { label: "Workflows", value: String(activeMean?.rows.length ?? 0) }],
        notice: active?.error || (activeMean?.score == null ? missing : "From saved scores available in this five-day window."),
        warning: !loading && activeMean?.score == null, status: loading ? "loading" : active?.error ? "error" : undefined }}
      calculation={data && activeMean && <WorkflowMeanCalculation history={data} mean={activeMean} symbol={listing.symbol}
        exchange={listing.exchange} onSelect={setScoreDetail} />}>
      {active?.error && <button type="button" className="underline" onClick={() => setRetry(value => value + 1)}>Retry saved scores</button>}
      {data && <p>Window ({data.window_start}, {data.as_of}]</p>}
    </BasketMetricPopup>
    {scoreDetail && <WorkflowScoreDetail row={scoreDetail} onClose={() => setScoreDetail(undefined)} />}
  </>;
  return { cell, popup, popupOpen: Boolean(listing) };
}
