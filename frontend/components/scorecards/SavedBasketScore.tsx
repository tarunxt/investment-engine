"use client";

import { useId, useRef, useState } from "react";
import type { FinalRow } from "@/lib/independentScorecards";

export function SavedBasketScore({row, weights}: {row: FinalRow; weights?: Record<string,number>}) {
  const [expanded,setExpanded] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const components = Object.entries(row.scores);
  const format = (value: number|null|undefined) => value == null ? "Unavailable" : value.toLocaleString("en-IN",{maximumFractionDigits:5});
  return <div>
    <button type="button" aria-label={expanded ? "Collapse scorecards" : "Expand scorecards"} aria-expanded={expanded}
      onClick={()=>setExpanded(!expanded)}>{expanded ? "▾" : "▸"}</button>{" "}
    <button type="button" aria-expanded={expanded} className="font-semibold" onClick={()=>{
      if (expanded) dialog.current?.showModal();
      else setExpanded(true);
    }}>{row.final == null ? "Unavailable" : row.final.toFixed(2)+" / 100"}</button>
    <small className="block text-slate-600">{row.status}</small>
    {expanded && components.map(([card,score])=><div key={card}>{card} · {format(score)}</div>)}
    <dialog ref={dialog} aria-labelledby={title} className="m-auto max-w-lg rounded-xl border bg-white p-5 shadow-xl backdrop:bg-slate-900/40"
      onKeyDown={event=>{if(event.key==="Escape")event.stopPropagation();}}>
      <h3 id={title} className="font-semibold">Current Workflow final score · {row.listing}</h3>
      <table className="my-3 w-full text-left"><thead><tr><th>Scorecard</th><th>Score /100</th><th>Saved weight</th><th>Effective weight</th></tr></thead>
        <tbody>{components.map(([card,score])=><tr key={card}><td>{card}</td><td>{format(score)}</td><td>{weights?.[card] == null ? "Unavailable" : format(weights[card])+"%"}</td><td>{score == null || !row.available_weight ? "Excluded" : weights?.[card] == null ? "Unavailable" : format(100*weights[card]/row.available_weight)+"%"}</td></tr>)}</tbody></table>
      {row.final != null && weights && <p>({components.filter(([k,s])=>s!=null && weights[k]>0).map(([k,s])=>format(s)+" × "+format(weights[k])).join(" + ")}) ÷ {format(row.available_weight)} = <strong>{format(row.final)} / 100</strong></p>}
      {row.final == null && <p>No positively weighted score was available for this listing.</p>}
      <button type="button" className="mt-4 rounded border px-3 py-1" onClick={()=>dialog.current?.close()}>Close</button>
    </dialog>
  </div>;
}
