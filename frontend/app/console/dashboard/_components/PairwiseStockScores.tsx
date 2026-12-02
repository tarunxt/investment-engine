"use client";

import { useState } from "react";
import type { CardResult, StockInput } from "@/lib/independentScorecards";
import { pairwiseIsActive, pairwiseTableRows } from "@/lib/pairwisePresentation";
import { Grid } from "./ScorecardResultGrid";

export function PairwiseStockScores({ result, stocks = [], unresolved, loading = false }: {
  result?: CardResult | null;
  stocks?: StockInput[];
  unresolved?: Record<string, unknown>[];
  loading?: boolean;
}) {
  const [showDetails, setShowDetails] = useState(false);
  const rows = pairwiseTableRows(result, stocks, loading || pairwiseIsActive(result));
  const sourceGaps = unresolved ?? result?.intake?.unresolved ?? [];
  const aliases = Object.entries(result?.intake?.listing_aliases ?? {});

  return <section aria-label="Pairwise results" className="space-y-3">
    <div className="flex gap-2" role="group" aria-label="Pairwise score views">
      {["Consolidated scores", "Comparison details"].map((label, index) => {
        const details = index === 1;
        return <button type="button" key={label} aria-pressed={showDetails === details}
          className={showDetails === details ? "rounded bg-teal-800 px-3 py-2 text-white" : "rounded border px-3 py-2"}
          onClick={() => setShowDetails(details)}>{label}</button>;
      })}
    </div>
    {showDetails ? (result?.rows.length ? <Grid rows={result.rows}/> : <p>No comparison details are available yet.</p>) : <>
      <p role="status">{rows.length} listings · {rows.filter(row => row["Pairwise score /100"] != null).length} scored
        {sourceGaps.length ? ` · ${sourceGaps.length} unresolved source records` : ""}</p>
      {rows.length > 0 && <Grid rows={rows}/>}
    </>}
    {aliases.length > 0 && <details><summary>Verified listing aliases</summary>
      <Grid rows={aliases.map(([listing, aliases]) => ({ Listing: listing, Aliases: aliases }))}/>
    </details>}
    {sourceGaps.length > 0 && <details><summary>Unresolved Stage 2 inputs</summary>
      <Grid rows={sourceGaps}/>
    </details>}
  </section>;
}
