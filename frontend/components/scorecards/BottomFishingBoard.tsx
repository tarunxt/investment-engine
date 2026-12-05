"use client";
import {ActionablesResult} from "./bottomFishing/ActionablesResult";
import Link from "next/link";
import { ScreenerLane } from "@/components/screeners/ScreenerLane";
import {useScreenerLibrary} from "@/components/screeners/useScreenerLibrary";
import {ScreenMetrics} from "@/components/screeners/ScreenMetrics";
import {ClosingProgress} from "./bottomFishing/ClosingProgress";
import {runBfsScreener, type BfsScreenerResult} from "@/components/screeners/runBfsScreeners";
import {TileRunSelection} from "@/components/shared/TileRunSelection";
import {useId,useRef,useState,useSyncExternalStore} from "react";
import {Play} from "lucide-react";
import {WorkflowTileHeader,type TileAction} from "@/components/shared/WorkflowTileMenu";
import {WorkflowBasketButton} from "@/components/shared/WorkflowBasketButton";
import {SavedOutputDialog} from "@/components/shared/SavedOutputDialog";
import {StageStatusIcon,getStageLedgerTone,stageTileBorder,type StageInfo} from "@/components/shared/WorkflowStageTile";
import {StageErrorDetails} from "@/components/shared/StageErrorDetails";
import {RuleTileMetrics} from "@/components/shared/RuleTileMetrics";
import {tileError} from "./bottomFishing/tileError";
import {Button} from "@/components/ui/button";
import {useAuth} from "@/hooks/useAuth";
import {captureWorkflowOwner,onWorkflowOwnerInvalidated,type WorkflowOwner} from "@/lib/workflowOwnerLifetime";
import {bulkScreenerId, csvScreenerId} from "@/lib/screenerLibrary";
import {date,stageLastRun,stageOutput,latestOutput,route,stages,titles,type Manual,type Stage} from "./bottomFishing/model";
import {useBottomFishing} from "./bottomFishing/useBottomFishing";
import {Inputs} from "./bottomFishing/Inputs";
import {CloudResults,StageOutput,StockFlow} from "./bottomFishing/StageOutput";
import {Basket} from "./bottomFishing/Basket";
import {StrategyRiskHorizon} from "./StrategyRiskHorizon";
import {formatCompactStageTime} from "@/lib/datetime";
import {libraryPath} from "@/lib/scorecardBoard";
import {useScorecardBoard} from "./useScorecardBoard";
import {useScorecardRemoval} from "./useScorecardRemoval";
import {scorecardButton} from "./ScorecardPresentation";

type Section = "Live results"|"Inputs"|"Weights"|"Saved output"|"Stock Flow";
type Selection = {stage:Stage;section:Section};
const headings = ["Sync portfolio","Screeners","Scorecards","Final Actionables"];
const details = ["Sync Kite holdings, positions and margins for the connected account.","Screen against the prior 20 completed NSE sessions.","Eight technical and fundamental factors total 100 points.","Review entry decisions, quantities, stops and targets."];
const viewNames = {"Live results":"","Inputs":"inputs","Weights":"weights","Stock Flow":"stock-flow","Saved output":""};

function kiteSyncInfo(manual: Manual | undefined, capturedAt?: string): StageInfo {
  if (capturedAt) return {state:"completed"};
  if (manual?.status === "queued") return {state:"queued"};
  if (manual?.stage === "sync" && (manual.status === "running" || manual.status === "failed")) {
    return {state:manual.status};
  }
  return {state:"idle"};
}

export function BottomFishingBoard(){
  const {user}=useAuth();
  const owner=useSyncExternalStore(onWorkflowOwnerInvalidated,captureWorkflowOwner,()=>null);
  return owner&&owner.id===user?.id?<Board key={owner.generation} owner={owner}/>:null;
}
function Board({owner}:{owner:WorkflowOwner}){
  const model=useBottomFishing(owner);
  const {data,active,sending}=model;
  const {library,error:libraryError,remove:removeScreener,removing:removingScreener,removeError:screenerRemoveError}=useScreenerLibrary(owner);
  const {board:scorecardBoard, issue:scorecardIssue, setBoard, reload}=useScorecardBoard(model.client);
  const scorecards=useScorecardRemoval({client:model.client,board:scorecardBoard,market:"india",ownerId:owner.id,setBoard,reload});
  const [excluded,setExcluded]=useState<string[]>([]);
  const [extraStatus,setExtraStatus]=useState<Record<string,BfsScreenerResult>>({});
  const [starting,setStarting]=useState(false);
  const [startError,setStartError]=useState("");
  const submitting=useRef(false);
  const checked=(id:string)=>!excluded.includes(id);
  const screenerEnabled=library?.assigned.bfs.includes("bottom");
  const scorecardEnabled=scorecardBoard?.enabled.includes("bottom");
  const native=stages.filter(stage=>checked(stage) && (stage==="screen" ? screenerEnabled : stage==="score" ? scorecardEnabled : true));
  const extras=(library?.assigned.bfs ?? []).filter(id=>id!=="bottom" && id!==bulkScreenerId && id!==csvScreenerId && checked("screen/"+id));
  const busy=active||sending||starting;
  async function runSelected(){
    if (busy || submitting.current || !library || !scorecardBoard || (!native.length && !extras.length)) return;
    submitting.current=true;
    setStarting(true);
    setStartError("");
    try {
      const results=await Promise.allSettled(extras.map(async id=>{
        setExtraStatus(old=>({...old,[id]:{status:"running"}}));
        try {
          const status=await runBfsScreener(model.client,owner.id,id);
          setExtraStatus(old=>({...old,[id]:status}));
        } catch (error) {
          setExtraStatus(old=>({...old,[id]:{status:"failed",error:String(error)}}));
          throw error;
        }
      }));
      const errors=results.flatMap(result=>result.status==="rejected"?[String(result.reason)]:[]);
      if (errors.length) throw new Error(errors.join(" · "));
      if (native.length) await model.run(data?.version,undefined,native);
    } catch (error) { setStartError(String(error)); }
    finally { submitting.current=false;setStarting(false); }
  }
  const manual=data?.manual;
  const output=data?latestOutput(data):{mode:"Manual review",state:{}};
  const state=output.state;
  const lastRunId=manual?.id ?? output.request_id;
  const lastRunAt=manual?.started_at ?? manual?.finished_at ?? (manual ? undefined : output.finished_at);
  const [expanded,setExpanded]=useState<Partial<Record<Stage,boolean>>>({});
  const detailId=useId();
  const [selection,setSelection]=useState<Selection|null>(null);
  const [basket,setBasket]=useState(false);
  const sameReview = !manual || manual.id === output.request_id;
  const kite = manual?.kite_sync ?? data?.stage_outputs?.sync?.state.kite_sync ?? (sameReview ? state.kite_sync : undefined);
  const screen=data && stageOutput(data,"screen");
  const score=data && stageOutput(data,"score");
  const scoreRows=score?.state.rows;
  const scored=scoreRows?.filter(row=>row.score!=null).length ?? 0;
  const noSetup=scoreRows?.filter(row=>row.setup_state==="no_setup").length ?? 0;
  const selected=selection && data ? stageOutput(data,selection.stage) : output;
  const dates=[kite?.captured_at,screen?.state.market_as_of,score?.state.at,state.at];
  const metrics=[
    ["Kite holdings",kite?.holdings_count],["Query matches",screen?.state.original_results?.rows.length],
    ["Scored listings",scoreRows ? scored : undefined],["Sized entries",state.rows?.filter(r=>r.qty).length]
  ] as const;
  const currentStage=manual?.stage?stages.indexOf(manual.stage):-1;
  const sectionRoute=selection?route+"/"+selection.stage+(viewNames[selection.section]?"?view="+viewNames[selection.section]:""):"";
  return <TileRunSelection.Provider value={{checked,disabled:busy,toggle:id=>setExcluded(old=>old.includes(id)?old.filter(key=>key!==id):[...old,id])}}><section aria-label="Bottom fishing strategy" className="mt-6 min-w-0 rounded-2xl border border-indigo-200 bg-indigo-50/50 p-4">
    <div className="flex flex-col gap-4 md:flex-row md:flex-wrap md:items-start md:justify-between">
      <div className="min-w-0 md:flex-[1_1_12rem]">
        <h2 className="text-xl font-medium text-slate-950">Bottom fishing</h2>
        <p className="mt-2 text-base leading-6 text-slate-500">
          Last/Current run{lastRunId ? ` #${lastRunId}` : ""}: {formatCompactStageTime(lastRunAt)}
        </p>
        {manual&&<p role="status" className="mt-2 text-sm">{manual.status==="queued"?"Queued for immediate analysis using the latest completed NSE candle.":manual.status==="running"?"Running · "+(manual.stage?titles[manual.stage]:"Market data"):"Latest manual run · "+manual.status}{active&&data?.review?" · Showing the previous saved output.":""}</p>}
      </div>
      <StrategyRiskHorizon market="india" strategy="Bottom Fishing" />
      <Button type="button" aria-label="Run Bottom fishing" disabled={!data||!library||!scorecardBoard||busy||(!native.length&&!extras.length)} onClick={()=>void runSelected()}
        className="h-11 justify-center gap-3 rounded-full bg-slate-950 px-7 text-xs font-extrabold uppercase tracking-[0.18em] text-white shadow-lg shadow-slate-950/15 hover:bg-slate-900 disabled:opacity-50">
        <Play className="size-4"/>{starting||sending?"Submitting…":active?(manual?.status==="running"?"Running":"Queued"):"Run"}
      </Button>
    </div>
    {(startError||libraryError||screenerRemoveError||scorecards.removeError||model.error||manual?.error||(!active&&state.error))&&
      <p role="alert" className="text-sm text-red-700">{startError||libraryError||screenerRemoveError||scorecards.removeError||model.error||manual?.error||state.error}</p>}
    {scorecardIssue && <p role="alert" className="text-sm text-red-700">{scorecardIssue} <button className="underline" onClick={reload}>Retry</button></p>}
    <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{stages.map((stage,i)=>{
      const liveStatus=stage==="screen" ? screen?.state.screen_status ?? screen?.state.status : score?.state.score_status;
      const isCloudStage=stage==="screen" || (stage==="score" && (score?.state.score_status || score?.mode==="Cloud screen"));
      const savedStatus = stage === "actionables" ? state.actionables?.status ?? state.status : state.status;
      const included=manual?.stages?.includes(stage) ?? true;
      const info:StageInfo=stage==="sync"?kiteSyncInfo(included?manual:undefined,kite?.captured_at)
        :isCloudStage?{state:liveStatus==="failed"?"failed":liveStatus?"completed":"idle",runStatus:liveStatus==="partial"?"partial":undefined}:active&&included?{state:manual?.status==="queued"||i>currentStage?"queued":i===currentStage?"running":"completed"}
        :included&&manual?.status==="failed"&&currentStage>=0?{state:i===currentStage?"failed":i<currentStage?"completed":"idle"}
        :{state:stage==="actionables" && savedStatus==="failed"?"failed":dates[i]?"completed":"idle",runStatus:savedStatus==="partial"?"partial":undefined};
      const source = (stage === "screen" ? screen : stage === "score" ? score : output) ?? output;
      const failedJob = !isCloudStage && manual?.status === "failed" && manual.stage === stage ? manual : undefined;
      const errorRow = tileError(stage, info, source, failedJob);
      const tileInfo = errorRow ? {...info, error:[errorRow.value, errorRow.detail].filter(Boolean).join("\n")} : info;
      const title=titles[stage];
      const stageHref=route+"/"+stage;
      const ruleTile=stage==="screen" || stage==="score";
      const assigned=stage==="screen" ? screenerEnabled : stage==="score" ? scorecardEnabled : true;
      const showTile=assigned!==false;
      const open=Boolean(expanded[stage]);
      const controls=detailId+"-"+stage;
      const remove=stage==="screen" && assigned ? {onSelect:()=>void removeScreener("bottom","bfs"),disabled:busy||removingScreener}
        : stage==="score" && assigned ? {onSelect:()=>void scorecards.remove("bottom"),disabled:busy||scorecards.removing} : undefined;
      const dialogAction=(section:Section):TileAction=>({label:section,onSelect:()=>setSelection({stage,section})});
      const actions:TileAction[]=[dialogAction("Inputs"),...(stage==="score"?[dialogAction("Weights")]:[]),dialogAction(stage==="screen"?"Live results":"Saved output"),dialogAction("Stock Flow"),
        {label:"History",href:stageHref+"?view=history"},...(stage==="score"?[{label:"Scorecard history",href:route+"/score?view=scorecard-history"}]:[])];
      return <section key={stage} className="flex min-w-0 flex-col rounded-xl border border-slate-200 bg-white p-3">
        <h3 className="mb-3 font-semibold">{i+1} · {headings[i]}</h3>
        {showTile && <article className={`rounded-lg p-3 ${stageTileBorder(tileInfo,"border border-slate-200")} ${getStageLedgerTone(tileInfo)}`}>
          <WorkflowTileHeader tileId={stage} title={title} status={<StageStatusIcon info={tileInfo}/>} openStage={{href:stageHref}} actions={actions} remove={remove}
            navigation={ruleTile ? {href:stageHref,kind:stage==="screen"?"rule-screener":"rule-scorecard",parameter:"view"} : undefined}
            disclosure={{expanded:open,controls,onToggle:()=>setExpanded(v=>({...v,[stage]:!v[stage]}))}}/>
          {ruleTile && <RuleTileMetrics kind={stage==="screen"?"screener":"scorecard"}
            at={data ? stageLastRun(data,stage) : undefined} llms={dates[i] ? "0" : null}
            stocks={dates[i] ? metrics[i][1] : undefined}
            quality={stage==="score" && scoreRows ? `${scored} scored · ${noSetup} no setup · ${scoreRows.length-scored-noSetup} unassessed` : null}
            seconds={source.duration_seconds}/>}
          <div id={controls}>
          {(!ruleTile || open) && <>
          <dl className="mt-2 text-xs">{stage==="screen" ? <ScreenMetrics marketAt={dates[i]} runAt={data ? stageLastRun(data,stage) : undefined} count={dates[i]?screen?.state.original_results?.rows.length:undefined}/> : <><div className="flex justify-between gap-2"><dt>{stage==="sync"?"Kite sync (IST)":"Market data (IST)"}</dt><dd>{date(dates[i])}</dd></div>
            <div className="flex justify-between gap-2"><dt>Last run (IST)</dt><dd>{date(data ? stageLastRun(data,stage) : undefined)}</dd></div>
            <div className="flex justify-between gap-2"><dt>{metrics[i][0]}</dt><dd>{dates[i]?metrics[i][1]??"—":"—"}</dd></div></>}
            {errorRow && <div className="mt-1 flex items-baseline justify-between gap-2 text-slate-700">
              <dt className="font-semibold">{errorRow.label}</dt>
              <dd className="flex min-w-0 items-center gap-1 text-right"><span className="line-clamp-2 break-words">{errorRow.value}</span> <StageErrorDetails stageLabel={title}
                info={{...tileInfo,lastRunId:failedJob?.id ?? source.request_id}} row={errorRow}/></dd>
            </div>}
          </dl>
          {stage==="screen" && screen?.state.original_results && <ClosingProgress report={screen.state.original_results} compact/>}
          {stage==="actionables" && !active && manual?.status!=="failed" && <ActionablesResult state={state}/>}
          {open&&<p className="mt-2 text-xs">{details[i]}</p>}
          </>}
          </div>
        </article>}
        {stage==="screen" && <ScreenerLane strategy="bfs" extraStatus={extraStatus}/>}
        {stage==="score" && !showTile && <Link className={scorecardButton+" self-start"} href={libraryPath}>Add Scorecard</Link>}
        {stage==="actionables" && <WorkflowBasketButton ready={!!state.at&&!active&&state.status!=="failed"} onClick={()=>setBasket(true)}>View Final Basket</WorkflowBasketButton>}
      </section>;
    })}</div>
    {basket&&<Basket key={output.request_id ?? output.state.at ?? "pending"} owner={owner} output={output} onClose={()=>setBasket(false)}/>}
    {selection&&<SavedOutputDialog title={titles[selection.stage]+" · "+selection.section} sectionLabel={selection.section}
      savedAt={selection.section==="Live results"||selection.section==="Inputs"||selection.section==="Weights"?undefined:selected.finished_at??selected.state.at} provenance={selection.section==="Live results"?selected.mode:selection.section==="Inputs"||selection.section==="Weights"?"Current strategy settings":selected.mode}
      routeUrl={sectionRoute} onClose={()=>setSelection(null)} onRetry={()=>void model.refresh()} loading={!data}>
      <div className="space-y-3 p-5 text-sm">{!data?<p>Loading strategy…</p>:selection.section==="Inputs"||selection.section==="Weights"?
        <Inputs stage={selection.stage} weights={selection.section==="Weights"} data={data} save={model.save} run={model.run} active={model.active||model.sending}/>:
        selection.section==="Live results"?<CloudResults output={screen} model={model}/>:selection.section==="Stock Flow"?<StockFlow output={selected} stage={selection.stage}/>:<StageOutput stage={selection.stage} output={stageOutput(data,selection.stage)}/>}</div>
    </SavedOutputDialog>}
  </section></TileRunSelection.Provider>;
}
