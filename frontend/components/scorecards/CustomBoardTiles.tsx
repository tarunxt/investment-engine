"use client";
import { StageStatusIcon, getStageLedgerTone, stageTileBorder, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { WorkflowTileHeader } from "@/components/shared/WorkflowTileMenu";
import { useState } from "react";
import { additionalBoardCards, libraryPath, type Board } from "@/lib/scorecardBoard";
import { scorecardApi, type CardResult } from "@/lib/independentScorecards";
import type { apiService } from "@/services/api";
import { StageOutput } from "./bottomFishing/StageOutput";
import { Grid } from "@/app/console/dashboard/_components/ScorecardResultGrid";

import { OgBottomScorecardHeader } from "./OgBottomScorecardHeader";

export function CustomBoardTiles({board,issue,reload,client,status,finalSummary,onStockFlow}:{
  board:Board|null;issue:string;reload:()=>void;client:typeof apiService;status:Record<string,string>;
  onStockFlow: () => void;
  finalSummary?: StageInfo["finalSummary"];
}) {
  const [result,setResult]=useState<CardResult|null>(null);
  const [error,setError]=useState("");
  if (issue) return <p role="alert" className="mb-3 text-sm">Couldn’t load your board. <button className="underline" onClick={reload}>Retry</button></p>;
  if (!board) return <p role="status" className="mb-3 text-sm">Loading scorecards…</p>;
  if (!board.enabled.length) return <p className="mb-3 text-sm text-slate-600">Add your first scorecard to Stage 3.</p>;
  return <>{additionalBoardCards(board).map(d=>{
    const last=board.latest?.[d.id];
    const stageHref=libraryPath+"/"+d.id;
    const value = status[d.id] ?? last?.status;
    const recorded = value?.split(" · ")[0].toLowerCase();
    const info: StageInfo = {state:recorded === "processing" || recorded === "running" ? "running"
      : recorded === "queued" || recorded === "pending" ? "queued" : recorded === "completed" || recorded === "partial" ? "completed"
      : value ? "failed" : "idle", runStatus:recorded, error:last?.error ?? value};
    const icon = (value || finalSummary?.contributors?.[d.id]) && <StageStatusIcon info={info} card={d.id} final={finalSummary}/>;
    return <article key={d.id} className={`mb-3 space-y-2 rounded-lg p-3 text-sm ${stageTileBorder(info,"border border-slate-200")} ${getStageLedgerTone(info)}`}>
      {d.id === "bottom" ? <OgBottomScorecardHeader client={client} last={last} status={icon} onStockFlow={onStockFlow}/> :
        <WorkflowTileHeader tileId={"card/"+d.id} title={d.name} status={icon} openStage={{href:stageHref}} actions={[{label:"Inputs",href:stageHref+"#inputs"}]}/>}
      {d.id === "bottom" ? <dl className="mt-2 text-xs">{[
        ["Last Scan", last?.started_at ? new Date(last.started_at).toLocaleString("en-IN",{timeZone:"Asia/Kolkata",day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit",hour12:false}) + " IST" : "—"],
        ["LLMs Used", last ? "0" : "—"],
        ["Model coverage", "Rules-based scorecard"],
        ["Stocks scored", last?.assessed == null ? "—" : last.assessed + " of " + last.expected],
        ["Duration", last?.duration_seconds == null ? "—" : new Date(last.duration_seconds*1000).toISOString().slice(11,19)],
        ["Cost incurred", last ? "₹0 (model cost)" : "—"],
        ["Score Quality", last?.quality ?? "—"],
        ...(last?.error ? [["Error",last.error]] : []),
      ].map(([label,detail])=><div key={label} className="flex justify-between gap-2"><dt>{label}</dt><dd className="text-right">{detail}</dd></div>)}</dl> : <><p>{d.summary}</p><p>{board.weights[d.id]}% weight · {status[d.id] ?? last?.status ?? "Ready for first run"}</p>
      <p>Score Quality · {last?.quality ?? "Awaiting saved scores"}</p></>}
      {d.id !== "bottom" && last&&<button type="button" className="text-indigo-700 underline" onClick={async()=>{
        if(result?.id===last.id){setResult(null);return;}
        try{setError("");setResult(await scorecardApi(client,"india").result(last.id));}catch(e){setError(String(e));}
      }}>Saved output · workflow #{last.sequence}</button>}
      {d.id !== "bottom" && last&&result?.id===last.id&&(result.native_output ? <StageOutput stage="score" output={result.native_output}/> : <Grid rows={result.rows.map(r=>Object.keys(r.output??{}).length?r.output as Record<string,unknown>:{"Listing":r.listing,"Score /100":r.score,"Coverage":r.coverage})}/>)}
    </article>;
  })}{error&&<p role="alert">{error}</p>}</>;
}
