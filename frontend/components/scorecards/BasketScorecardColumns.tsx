"use client";

import { ChevronDown, ChevronRight } from "lucide-react";
import type { FinalRow } from "@/lib/independentScorecards";
import { basketScorecardScore, type BasketScorecard } from "@/lib/scorecardBasket";
import { cardLabel, csvScorecardId, type Board } from "@/lib/scorecardBoard";

const columnId = (id: string) => `scorecard:${id}`;
const builtInNames: Record<string, string> = {
  rebalance: "Rebalance", technical: "Technical", threats: "Threats", pairwise: "Pairwise",
  [csvScorecardId]: "CSV", bottom: "Bottom Fishing Scorecard",
};

export function basketScorecardColumns(cards: BasketScorecard[]) {
  return { after: "Score", labels: cards.map(card => columnId(card.id)) };
}

export function BasketScorecardToggle({expanded, bodyId, onToggle}: {
  expanded: boolean;
  bodyId: string;
  onToggle: () => void;
}) {
  const label = expanded ? "Hide scorecard columns" : "Show scorecard columns";
  const Icon = expanded ? ChevronDown : ChevronRight;
  return <button type="button" aria-label={label} title={label} aria-expanded={expanded} aria-controls={bodyId}
    onClick={onToggle} className="inline-flex size-7 shrink-0 items-center justify-center rounded-md border border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100 focus-visible:ring-2 focus-visible:ring-blue-500">
    <Icon size={15} aria-hidden="true" />
  </button>;
}

export function basketScorecardHeaders(cards: BasketScorecard[], board?: Board | null) {
  return cards.map(({id, weight, scored, inputs, equalShare}) => {
    const name = builtInNames[id] ?? (board ? cardLabel(board, id) : id);
    const percent = weight === null ? "—" : weight.toLocaleString("en", {maximumFractionDigits: 2}) + "%";
    return <th key={id} data-column-label={columnId(id)} className="min-w-24 whitespace-nowrap px-4 py-2 font-semibold normal-case">
      <span className="block">{name}</span>
      <span className="block text-[11px] font-medium tabular-nums tracking-normal"
        title={`${equalShare ? "Equal share where scored" : "Assigned weight " + percent} · ${scored} of ${inputs} input stocks scored`}>
        {equalShare ? `${scored}/${inputs} scored` : `${percent} - ${scored}/${inputs}`}</span>
    </th>;
  });
}

export function basketScorecardCells(cards: BasketScorecard[], row?: FinalRow) {
  return cards.map(({id, pending, weight}) => {
    const score = basketScorecardScore(row, id);
    const detail = row?.score_details?.[id];
    const missingReason = pending ? "This scorecard is still pending for this run."
      : weight === 0 ? "This scorecard has zero weight in the selected profile."
      : detail?.reason ?? "No saved score from this scorecard for this stock.";
    const title = score === null ? missingReason : detail?.used != null && detail.used !== score
      ? `Evidence-adjusted input to final score ${detail.used.toFixed(2)} / 100`
      : undefined;
    return <td key={id} className="whitespace-nowrap px-4 py-2 tabular-nums" data-sort-value={score ?? ""} title={title}>
      {score === null ? <span className="text-xs text-slate-600">{pending ? "Pending" : "Unavailable"}</span> : score.toFixed(2) + " / 100"}
    </td>;
  });
}
