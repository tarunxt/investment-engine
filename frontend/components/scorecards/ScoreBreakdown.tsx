"use client";

import { useState } from "react";
import { Grid } from "@/app/console/dashboard/_components/ScorecardResultGrid";
import type { CardRow } from "@/lib/independentScorecards";
import { scorecardPanel } from "./ScorecardPresentation";

export function ScoreBreakdown({ rows }: { rows: CardRow[] }) {
  const [listing, setListing] = useState("");
  const row = rows.find(item => item.listing === listing) ?? rows[0];
  if (!row) return null;
  const fields = [
    ["Score /100", row.score], ["Coverage", row.coverage], ["Reason", row.reason],
    ["Factors", row.terms ?? row.signed_terms ?? row.points], ["Risk categories", row.categories],
    ["Model count", row.model_count], ["Available weight", row.available_weight],
    ["Wins", row.wins], ["Ties", row.ties], ["Losses", row.losses],
    ["Valid comparisons", row.valid], ["Expected comparisons", row.expected],
  ] as const;
  return <details className={scorecardPanel + " space-y-3"}>
    <summary className="cursor-pointer font-semibold">Score Breakdown</summary>
    <label className="block text-sm">Listing{" "}
      <select className="rounded border bg-white px-2 py-1" value={row.listing} onChange={event => setListing(event.target.value)}>
        {rows.map(item => <option key={item.listing} value={item.listing}>{item.listing}</option>)}
      </select>
    </label>
    <Grid rows={fields.filter(([,value]) => value != null).map(([name,value]) => ({Metric:name,Value:value}))}/>
  </details>;
}
