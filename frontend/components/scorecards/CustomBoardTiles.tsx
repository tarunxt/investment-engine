"use client";
import { StageStatusIcon, getStageLedgerTone, stageTileBorder, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { WorkflowTileHeader } from "@/components/shared/WorkflowTileMenu";
import { WorkflowTileGroup } from "@/components/shared/WorkflowTileGroup";
import { useEffect, useState, type ReactNode } from "react";
import { additionalBoardCards, boardApi, csvScorecardId, libraryPath, usLibraryPath, type Board, type BoardMarket } from "@/lib/scorecardBoard";
import { scorecardDetailHref } from "@/lib/scorecardNavigation";
import { isCard, scorecardApi, type CardResult } from "@/lib/independentScorecards";
import type { apiService } from "@/services/api";
import { StageOutput } from "./bottomFishing/StageOutput";
import { Grid } from "@/app/console/dashboard/_components/ScorecardResultGrid";

import { OgBottomScorecardHeader } from "./OgBottomScorecardHeader";
import { StrategyRiskHorizon } from "./StrategyRiskHorizon";

export function CustomBoardTiles({board,issue,reload,client,status,finalSummary,onStockFlow,sequence,active,selected,market="india",children}:{
  board:Board|null;issue:string;reload:()=>void;client:typeof apiService;status:Record<string,string>;
  children?: ReactNode;
  market?: BoardMarket;
  sequence?: number | null;
  active: boolean;
  selected: (id: string) => boolean;
  onStockFlow: () => void;
  finalSummary?: StageInfo["finalSummary"];
}) {
  const [result,setResult]=useState<CardResult|null>(null);
  const [error,setError]=useState("");
  const [saved, setSaved] = useState<{sequence: number; latest: Board["latest"]}>();
  const bottomAttempt = saved?.sequence === sequence ? saved?.latest?.bottom : board?.latest?.bottom;
  const continuePolling = active || (bottomAttempt?.sequence === sequence &&
    ["queued", "pending", "scheduled", "processing", "running"].includes(bottomAttempt?.status ?? ""));
  useEffect(() => {
    if (!sequence || !board) return;
    let current = true;
    let pending = false;
    const read = () => {
      if (pending) return;
      pending = true;
      void boardApi(client,market).read(sequence).then(value => {
        if (current) setSaved({sequence, latest: value.latest});
      }).catch(() => { /* The current run can still show its locally recorded state. */ })
        .finally(() => { pending = false; });
    };
    read();
    const timer = continuePolling ? window.setInterval(read, 8000) : undefined;
    return () => { current = false; window.clearInterval(timer); };
  }, [sequence, continuePolling, client, board, market]);
  const tiles = board && !issue ? additionalBoardCards(board).map(d=>{
    const latest = board.latest?.[d.id];
    const scoped = saved?.sequence === sequence ? saved?.latest?.[d.id] : undefined;
    const last = latest && (!sequence || latest.sequence === sequence) && (!scoped || latest.id > scoped.id) ? latest : scoped;
    const stageHref=(market==="india" ? libraryPath : usLibraryPath)+"/"+d.id;
    const bottom = d.id==="bottom";
    const local = status[d.id];
    const value = (bottom ? last?.status : undefined) ?? (local !== "queued" || active ? local : undefined) ?? last?.status ??
      (active && selected(d.id) ? "queued" : undefined);
    const recorded = value?.split(" · ")[0].toLowerCase();
    const info: StageInfo = {state:recorded === "processing" || recorded === "running" ? "running"
      : recorded === "queued" || recorded === "pending" || recorded === "scheduled" ? "queued" : recorded === "completed" || recorded === "partial" || recorded === "unassessed" ? "completed"
      : value ? "failed" : "idle", runStatus:recorded === "unassessed" ? "partial" : recorded, error:recorded === "queued" ? undefined : last?.error ?? value};
    const icon = <StageStatusIcon info={info} card={d.id} final={info.state === "completed" ? finalSummary : undefined}/>;
    const tile = <article key={d.id} className={`mb-3 space-y-2 rounded-lg p-3 text-sm ${stageTileBorder(info,"border border-slate-200")} ${getStageLedgerTone(info)}`}>
      {bottom ? <OgBottomScorecardHeader client={client} last={last} status={icon} onStockFlow={onStockFlow} market={market}/> :
        <WorkflowTileHeader tileId={"card/"+d.id} title={d.name} status={icon} openStage={{href:stageHref}} actions={[{label:"Inputs",href:scorecardDetailHref(stageHref,"inputs")},
          ...(last ? [{label:"View attempt",href:scorecardDetailHref(stageHref,"output",last.id)}] : [])]}/>}
      {d.id === "bottom" && market === "indmoney_us" && <StrategyRiskHorizon market={market} strategy="Bottom Fishing" compact />}
      {d.id === "bottom" ? info.state !== "queued" && (last || info.error && info.state === "failed") && <dl className="mt-2 text-xs">{[
        ["Last Scan", last?.started_at ? new Date(last.started_at).toLocaleString("en-IN",{timeZone:"Asia/Kolkata",day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit",hour12:false}) + " IST" : "—"],
        ["LLMs Used", last ? "0" : "—"],
        ["Model coverage", "Rules-based scorecard"],
        ["Listings returned", last?.expected == null ? "—" : (last.returned ?? "—") + " of " + last.expected],
        ["Listings assessed", last?.assessed == null ? "—" : last.assessed + " of " + last.expected],
        ["Duration", last?.duration_seconds == null ? "—" : new Date(last.duration_seconds*1000).toISOString().slice(11,19)],
        ["Cost incurred", last ? (market==="india" ? "₹0" : "$0") + " (model cost)" : "—"],
        ["Score Quality", last?.quality ?? "—"],
        ...(info.state === "failed" && info.error ? [["Error",info.error]] : last?.error ? [["Error",last.error]] : []),
      ].map(([label,detail])=><div key={label} className="flex justify-between gap-2"><dt>{label}</dt><dd className="text-right">{detail}</dd></div>)}</dl> : <><p>{d.summary}</p><p>{board.weights[d.id]}% weight · {value ?? "Ready for first run"}</p>
      <p>Score Quality · {last?.quality ?? "Awaiting saved scores"}</p></>}
      {!bottom && last && last.status!=="processing" && <button type="button" className="text-indigo-700 underline" onClick={async()=>{
        if(result?.id===last.id){setResult(null);return;}
        try{setError("");setResult(await scorecardApi(client,market).result(last.id));}catch(e){setError(String(e));}
      }}>Saved output · workflow #{last.sequence}</button>}
      {!bottom && last&&result?.id===last.id&&(result.native_output ? <StageOutput stage="score" output={result.native_output}/> : result.rows.length
        ? <Grid rows={result.rows.map(r=>Object.keys(r.output??{}).length?r.output as Record<string,unknown>:{"Listing":r.listing,"Score /100":r.score,"Coverage":r.coverage})}/>
        : <p>{result.error ?? "No listings in this run."}</p>)}
    </article>;
    return { id: "card/" + d.id, ruleBased: bottom || d.id === csvScorecardId, tile };
  }) : [];
  return <>
    <WorkflowTileGroup title="AI based Scorecards" ids={board && !issue ? [...board.enabled.filter(isCard), ...tiles.filter(tile => !tile.ruleBased).map(tile => tile.id)] : []}>
      {children}
      {tiles.filter(({ruleBased}) => !ruleBased).map(({tile}) => tile)}
    </WorkflowTileGroup>
    <WorkflowTileGroup title="Rule Based Scorecards" ids={tiles.filter(tile => tile.ruleBased).map(tile => tile.id)}>
      {tiles.filter(({ruleBased}) => ruleBased).map(({tile}) => tile)}
    </WorkflowTileGroup>
    {issue ? <p role="alert" className="mb-3 text-sm">Couldn’t load your board. <button className="underline" onClick={reload}>Retry</button></p>
      : !board ? <p role="status" className="mb-3 text-sm">Loading scorecards…</p>
      : !board.enabled.length ? <p className="mb-3 text-sm text-slate-600">Add your first scorecard to Stage 3.</p> : null}
    {error && <p role="alert">{error}</p>}
  </>;
}
