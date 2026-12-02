"use client";

import { useRef, useState } from "react";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import type { CardResult } from "@/lib/independentScorecards";
import { rebalanceShadowComparison } from "@/lib/rebalancePresentation";
import { RebalanceFactorAudit } from "./RebalanceFactorAudit";

const score = (value: number | null) => value == null ? "Unavailable" : value.toFixed(1);

export function RebalanceShadowPreview({ result, read }: {
  result: CardResult;
  read?: (id: number) => Promise<CardResult>;
}) {
  const [preview, setPreview] = useState<CardResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [listing, setListing] = useState<string | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const output = preview ?? result;
  const comparison = rebalanceShadowComparison(output);
  const current = output.rows.find(row => row.listing === listing)?.rubric_shadow;
  if (!read && !comparison.length) return null;

  async function loadPreview() {
    if (!read) return;
    setBusy(true);
    setError("");
    try {
      const next = await read(result.id);
      if (next.id !== result.id || (result.revision_id != null && next.revision_id !== result.revision_id)) {
        throw new Error("The preview returned a different saved output.");
      }
      setPreview(next);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load the rules preview.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="rounded-lg border border-slate-200 p-3 text-sm">
      <summary className="cursor-pointer font-semibold">Rule-based score comparison</summary>
      <p className="my-2 text-slate-600">{result.source_recovered_shadow
        ? "Compare using recovered sources for the saved cutoff."
        : `Compare with the same frozen evidence for output #${result.id}.`} Preview only · 0 model calls
        {output.rubric_shadow_version && ` · ${output.rubric_shadow_version}`}</p>
      {!comparison.length && !preview && read && <button type="button" disabled={busy}
        className="rounded border px-3 py-1 disabled:opacity-50" onClick={() => void loadPreview()}>
        {busy ? "Calculating…" : "Load comparison"}
      </button>}
      {error && <p role="alert">{error}</p>}
      {preview && !comparison.length && <p role="status">Rule-based scores are unavailable for this output.</p>}
      {comparison.length > 0 && <div className="max-h-96 overflow-auto">
        <SortableDataTable className="w-full text-left">
          <caption className="sr-only">Rule-based and saved scores by listing</caption>
          <thead><tr>
            {["Listing", "Saved /100", "Rule-based /100", "Change", "Saved action", "Rule-based action", "Evidence"].map(label =>
              <th key={label} scope="col" className="p-2">{label}</th>)}
          </tr></thead>
          <tbody>{comparison.map(row => <tr key={row.listing} className="border-t">
            <td className="p-2"><TradingViewSymbolLink symbol={row.listing} /></td>
            <td>{score(row.savedScore)}</td><td><button type="button" className="text-blue-700 underline"
              aria-label={`Rule-based calculation for ${row.listing}`} onClick={() => { setListing(row.listing); dialog.current?.showModal(); }}>
              {score(row.ruleScore)}</button></td>
            <td>{row.difference == null ? "—" : (row.difference > 0 ? "+" : "") + row.difference.toFixed(1)}</td>
            <td>{row.savedAction ?? "—"}</td><td>{row.ruleAction ?? "—"}</td>
            <td className="py-1">{row.coverage === "Partial" ? "Provisional" : row.coverage}
              {!!row.reasons.length && <small className="block text-slate-600">{row.reasons.join(" · ")}</small>}</td>
          </tr>)}</tbody>
        </SortableDataTable>
      </div>}
      <dialog ref={dialog} className="fixed inset-0 m-auto max-h-[85vh] w-[min(40rem,94vw)] overflow-auto rounded-xl bg-white p-5 shadow-xl backdrop:bg-black/40" aria-label="Rule-based score calculation">
        <div className="flex justify-between gap-4"><h3 className="font-semibold">{listing && <TradingViewSymbolLink symbol={listing} />} · Rule-based calculation</h3>
          <button type="button" onClick={() => dialog.current?.close()}>Close</button></div>
        {current && <RebalanceFactorAudit row={current} />}
      </dialog>
    </details>
  );
}
