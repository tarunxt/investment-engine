"use client";
import { StageStatusIcon, getStageLedgerTone, stageTileBorder, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { WorkflowTileHeader } from "@/components/shared/WorkflowTileMenu";
import { useState } from "react";
import { additionalBoardCards, libraryPath, type Board } from "@/lib/scorecardBoard";
import { scorecardApi, type CardResult } from "@/lib/independentScorecards";
import type { apiService } from "@/services/api";
import { StageOutput } from "./bottomFishing/StageOutput";
import { Grid } from "@/app/console/dashboard/_components/ScorecardResultGrid";

export function CustomBoardTiles({board,issue,reload,client,status,finalSummary,selectable,selected,toggle}:{
  board:Board|null;issue:string;reload:()=>void;client:typeof apiService;status:Record<string,string>;
  finalSummary?: StageInfo["finalSummary"]; selectable:boolean;selected:string[];toggle:(id:string)=>void;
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
      : value ? "failed" : "idle", runStatus:recorded, error:value};
    const used = finalSummary?.contributors?.[d.id];
    if (last && used && used.output_id===last.id && finalSummary) {
      info.published={output_id:last.id, used_output_id:last.id, used_listings:used.listings, final_id:finalSummary.id,
        run_id:null,covered:used.listings,expected:finalSummary.assessed};
    }
    return <article key={d.id} className={`mb-3 space-y-2 rounded-lg p-3 text-sm ${stageTileBorder(info,"border border-slate-200")} ${getStageLedgerTone(info)}`}>
      <WorkflowTileHeader title={d.name} status={value && <StageStatusIcon info={info}/>} openStage={{href:stageHref}} actions={[{label:"Inputs",href:stageHref+"#inputs"}]}/>
      <p>{d.summary}</p><p>{board.weights[d.id]}% weight · {status[d.id] ?? last?.status ?? "Ready for first run"}</p>
      <p>Score Quality · {last?.quality ?? "Awaiting saved scores"}</p>
      {selectable&&<label className="block"><input type="checkbox" checked={selected.includes(d.id)} onChange={()=>toggle(d.id)}/> Select for next run</label>}
      {last&&<button type="button" className="text-indigo-700 underline" onClick={async()=>{
        if(result?.id===last.id){setResult(null);return;}
        try{setError("");setResult(await scorecardApi(client,"india").result(last.id));}catch(e){setError(String(e));}
      }}>Saved output · workflow #{last.sequence}</button>}
      {last&&result?.id===last.id&&(result.native_output ? <StageOutput stage="score" output={result.native_output}/> : <Grid rows={result.rows.map(r=>Object.keys(r.output??{}).length?r.output as Record<string,unknown>:{"Listing":r.listing,"Score /100":r.score,"Coverage":r.coverage})}/>)}
    </article>;
  })}{error&&<p role="alert">{error}</p>}</>;
}
