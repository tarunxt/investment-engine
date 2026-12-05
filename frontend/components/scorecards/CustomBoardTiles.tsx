"use client";
import { getLlmStageTileRows, StageStatusIcon, getStageLedgerTone, stageTileBorder, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { WorkflowTileHeader, type TileRemoval } from "@/components/shared/WorkflowTileMenu";
import { RuleTileMetrics, TileMetrics } from "@/components/shared/RuleTileMetrics";
import { WorkflowTileGroup } from "@/components/shared/WorkflowTileGroup";
import { useEffect, useId, useState, type ReactNode } from "react";
import { additionalBoardCards, boardApi, csvScorecardId, libraryPath, usLibraryPath, type Board, type BoardMarket } from "@/lib/scorecardBoard";
import { scorecardDetailHref } from "@/lib/scorecardNavigation";
import { isCard, scorecardApi, type CardResult } from "@/lib/independentScorecards";
import type { apiService } from "@/services/api";
import { StageOutput } from "./bottomFishing/StageOutput";
import { Grid } from "@/app/console/dashboard/_components/ScorecardResultGrid";
import { compactAiTileRows } from "@/components/shared/aiTileMetrics";

import { OgBottomScorecardHeader } from "./OgBottomScorecardHeader";
import { StrategyRiskHorizon } from "./StrategyRiskHorizon";

export function CustomBoardTiles({board,issue,reload,client,status,finalSummary,onStockFlow,sequence,active,selected,market="india",children,removal}:{
  board:Board|null;issue:string;reload:()=>void;client:typeof apiService;status:Record<string,string>;
  children?: ReactNode;
  market?: BoardMarket;
  sequence?: number | null;
  active: boolean;
  selected: (id: string) => boolean;
  onStockFlow: () => void;
  finalSummary?: StageInfo["finalSummary"];
  removal?: (id: string) => TileRemoval;
}) {
  const [result,setResult]=useState<CardResult|null>(null);
  const [error,setError]=useState("");
  const [saved, setSaved] = useState<{sequence: number; latest: Board["latest"]}>();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const detailId = useId();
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
    const ruleBased = bottom || d.id === csvScorecardId;
    const local = status[d.id];
    const value = (bottom ? last?.status : undefined) ?? (local !== "queued" || active ? local : undefined) ?? last?.status ??
      (active && selected(d.id) ? "queued" : undefined);
    const recorded = value?.split(" · ")[0].toLowerCase();
    const info: StageInfo = {state:recorded === "processing" || recorded === "running" ? "running"
      : recorded === "queued" || recorded === "pending" || recorded === "scheduled" ? "queued" : recorded === "completed" || recorded === "partial" || recorded === "unassessed" ? "completed"
      : value ? "failed" : "idle", runStatus:recorded === "unassessed" ? "partial" : recorded,
      error:last?.error ?? (recorded === "failed" ? value : undefined), startedAt:last?.started_at,
      completedAt:last?.finished_at,
      evidenceCoverage:last?.assessed == null || last.expected == null ? undefined : `${last.assessed}/${last.expected} scored`};
    const icon = <StageStatusIcon info={info} card={d.id} final={info.state === "completed" ? finalSummary : undefined}/>;
    const expanded = Boolean(open[d.id]);
    const controls = detailId + "-" + d.id;
    const disclosure = { expanded, controls, onToggle: () => setOpen(prior => ({ ...prior, [d.id]: !prior[d.id] })) };
    const remove = removal?.(d.id);
    const tile = <article key={d.id} className={`mb-3 space-y-2 rounded-lg p-3 text-sm ${stageTileBorder(info,"border border-slate-200")} ${getStageLedgerTone(info)}`}>
      {bottom ? <OgBottomScorecardHeader client={client} last={last} status={icon} onStockFlow={onStockFlow} market={market}
        disclosure={disclosure} remove={remove}/> :
        <WorkflowTileHeader tileId={"card/"+d.id} title={d.name} status={icon} disclosure={disclosure} remove={remove}
          openStage={{href:stageHref}} actions={[{label:"Inputs",href:scorecardDetailHref(stageHref,"inputs")},
          ...(last ? [{label:"View attempt",href:scorecardDetailHref(stageHref,"output",last.id)}] : [])]}/>}
      {ruleBased ? <RuleTileMetrics kind="scorecard" at={last?.finished_at ?? last?.started_at} llms={last ? "0" : null}
        stocks={last?.scored ?? (bottom ? null : last?.assessed)} quality={last?.quality} seconds={last?.duration_seconds}/>
        : <TileMetrics rows={compactAiTileRows(getLlmStageTileRows(info, 0), info, true)
          .map(row => [row.label, row.value])}/>}
      <div id={controls} hidden={!expanded}>
      {expanded && <>
      <p className="mt-2 text-xs">{d.summary}</p><p className="text-xs">{board.weights[d.id]}% weight · {value ?? "Ready for first run"}</p>
      {bottom && market === "indmoney_us" && <StrategyRiskHorizon market={market} strategy="Bottom Fishing" compact />}
      {bottom && <TileMetrics rows={[
        ["Model coverage", "Rules-based scorecard"],
        ["Listings returned", last?.expected == null ? "—" : (last.returned ?? "—") + " of " + last.expected],
        ["Listings assessed", last?.assessed == null ? "—" : last.assessed + " of " + last.expected],
        ["Cost incurred", last ? (market==="india" ? "₹0" : "$0") + " (model cost)" : null],
      ]}/>}
      {ruleBased && info.error && <p role="alert" className="text-xs">{info.error}</p>}
      {!bottom && last && last.status!=="processing" && <button type="button" className="text-indigo-700 underline" onClick={async()=>{
        if(result?.id===last.id){setResult(null);return;}
        try{setError("");setResult(await scorecardApi(client,market).result(last.id));}catch(e){setError(String(e));}
      }}>Saved output · workflow #{last.sequence}</button>}
      {!bottom && last&&result?.id===last.id&&(result.native_output ? <StageOutput stage="score" output={result.native_output}/> : result.rows.length
        ? <Grid rows={result.rows.map(r=>Object.keys(r.output??{}).length?r.output as Record<string,unknown>:{"Listing":r.listing,"Score /100":r.score,"Coverage":r.coverage})}/>
        : <p>{result.error ?? "No listings in this run."}</p>)}
      </>}
      </div>
    </article>;
    return { id: "card/" + d.id, ruleBased, tile };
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
