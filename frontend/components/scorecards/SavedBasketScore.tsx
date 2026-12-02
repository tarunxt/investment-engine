"use client";
import { useState } from "react";
import type { FinalRow } from "@/lib/independentScorecards";

export function SavedBasketScore({row,onOpen}: {row:FinalRow; onOpen:()=>void}) {
  const [expanded,setExpanded] = useState(false);
  return <div>
    <button type="button" aria-label={expanded ? "Collapse scorecards" : "Expand scorecards"} aria-expanded={expanded}
      onClick={()=>setExpanded(!expanded)}>{expanded ? "▾" : "▸"}</button>{" "}
    <button type="button" aria-haspopup="dialog" className="font-semibold" onClick={onOpen}>
      {row.final == null ? "Unavailable" : row.final.toFixed(2)+" / 100"}</button>
    <small className="block text-slate-600">{row.status}{row.score_details && " · "+Number(row.available_weight.toFixed(1))+"% effective score weight"}</small>
    {expanded && Object.entries(row.scores).map(([card,score])=><div key={card}>{card} · {score == null ? "Unavailable" : score.toLocaleString("en-IN",{maximumFractionDigits:5})}</div>)}
  </div>;
}
