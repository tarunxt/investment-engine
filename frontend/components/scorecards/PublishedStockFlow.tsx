"use client";

import { useEffect, useState } from "react";
import { scorecardApi, type CardFinal } from "@/lib/independentScorecards";
import type { apiService } from "@/services/api";
import type { AutoRebalancePortfolioKey } from "@/types/api";

export function PublishedStockFlow({ client, sequence, finalId, portfolio="india" }: {
  client: Pick<typeof apiService, "get" | "post">;
  sequence: number;
  finalId: number;
  portfolio?: AutoRebalancePortfolioKey;
}) {
  const [final, setFinal] = useState<CardFinal | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    scorecardApi(client, portfolio).final(finalId).then(result => {
      if (!current) return;
      if (result.sequence !== sequence || result.id !== finalId) throw new Error("The saved Final belongs to another workflow.");
      setFinal(result);
    }).catch(reason => { if (current) setError(reason instanceof Error ? reason.message : "Could not load the saved Final."); });
    return () => { current = false; };
  }, [client, sequence, finalId, portfolio]);
  if (error) return <p role="alert">{error}</p>;
  if (!final) return <p role="status">Loading Final #{finalId}…</p>;
  const cards = Object.keys(final.attempts) as (keyof CardFinal["attempts"])[];
  const score = (value: number | null | undefined) => value == null ? "—" : value.toLocaleString("en-IN", {maximumFractionDigits: 3});
  return <section className="space-y-3">
    <h3 className="font-semibold">Workflow #{sequence} · Scoring input revision #{final.revision_id} · Final #{final.id}</h3>
    {final.identity_coverage?.blocker && <p role="alert" className="rounded-xl bg-amber-50 p-3 text-sm text-amber-950">{final.identity_coverage.blocker} ({final.identity_coverage.holdings_resolved}/{final.identity_coverage.holdings_expected})</p>}
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <caption className="text-left">{final.rows.length} saved listings</caption>
        <thead><tr>{["Listing", "Stage 1 units", "Screeners", ...cards.map(card => card+" #"+final.attempts[card]), "Final / 100", "Available score weight", "Assessment", "Action"].map(label => <th className="p-2" key={label}>{label}</th>)}</tr></thead>
        <tbody>{final.rows.map(row => <tr key={row.listing} className="border-t">
          <th scope="row" className="p-2">{row.listing}</th><td>{row.units ?? "—"}</td>
          <td>{row.screeners?.join(", ") || "—"}</td>
          {cards.map(card => <td key={card}>{score(row.scores[card])}</td>)}
          <td>{score(row.final)}</td><td>{score(row.available_weight)}%</td><td>{row.status}</td><td>{row.action ?? "—"}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}
