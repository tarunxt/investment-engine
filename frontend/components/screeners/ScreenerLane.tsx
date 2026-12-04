"use client";

import {TileRunCheckbox,TileRunSelection} from "@/components/shared/TileRunSelection";
import {ScreenMetrics} from "./ScreenMetrics";
import { WorkflowTileHeader } from "@/components/shared/WorkflowTileMenu";
import { route as bottomFishingRoute } from "@/components/scorecards/bottomFishing/model";
import {ClosingProgress} from "@/components/scorecards/bottomFishing/ClosingProgress";
import Link from "next/link";
import { useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { bulkScreenerId, csvScreenerId, nativeScreeners, screenerHref, screenerApi, upstoxScreenerId, upstoxScreenerRoute, type WorkflowScreens, type Strategy } from "@/lib/screenerLibrary";
import { getStageLedgerTone, stageTileBorder, StageStatusIcon, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { useScreenerLibrary } from "./useScreenerLibrary";
import { WorkflowTileGroup } from "@/components/shared/WorkflowTileGroup";
import { StrategyRiskHorizon } from "@/components/scorecards/StrategyRiskHorizon";
import { BulkScreenerTile } from "./BulkScreenerTile";
import { CsvScreenerTile } from "./CsvScreenerTile";

type LaneProps = {
  strategy: Strategy;
  extraStatus?:Record<string,string>;
  sequence?: number | null;
  active?: boolean;
  waitingState?: "idle" | "queued";
  groupLabel?: string;
};

function screenInfo(status: string): StageInfo {
  if (status === "partial") return { state: "completed", runStatus: "partial" };
  if (status === "completed" || status === "running" || status === "failed" || status === "queued") {
    return { state: status };
  }
  return { state: "idle", runStatus: status };
}

function AssignedTiles({ owner, strategy, extraStatus, sequence, active: workflowActive, waitingState, market, groupLabel }: LaneProps & { owner: WorkflowOwner; market: "india" | "us" }) {
  const selection = useContext(TileRunSelection);
  const { library, client, error, reload } = useScreenerLibrary(owner, market);
  const [outputs, setOutputs] = useState<WorkflowScreens>({});
  const [readFailed, setReadFailed] = useState(false);
  useEffect(() => {
    if (waitingState || strategy !== "og" || !sequence || !library?.assigned.og.some(id => id !== "swing")) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const data = await client.get<WorkflowScreens>(screenerApi(market) + "/workflow/" + sequence);
        if (!active) return;
        setOutputs(data);
        setReadFailed(false);
        const rows = Object.values(data);
        if (rows.length && rows.every(row => ["completed", "partial", "failed"].includes(row.status))) return;
        if (!workflowActive && !rows.length) return;
      } catch {
        if (!active) return;
        setReadFailed(true);
        if (!workflowActive) return;
      }
      timer = setTimeout(read, 5000);
    };
    void read();
    return () => { active = false; clearTimeout(timer); };
  }, [client, library, market, sequence, strategy, workflowActive, waitingState]);
  const assigned = library?.assigned?.[strategy] ?? [];
  const ids = assigned.filter(id => id !== nativeScreeners[strategy] && library?.screeners.some(card => card.id === id));
  const content = error ? <p role="alert" className="my-2 text-xs text-rose-800">Couldn’t load added screeners. <button className="underline" onClick={reload}>Retry</button></p> : <>
    {library?.assigned?.[strategy]?.filter(id => id !== nativeScreeners[strategy] && id !== bulkScreenerId).map(id => {
    const card = library.screeners.find(item => item.id === id);
    if (!card) return null;
    const output = outputs[id];
    const skipped = workflowActive && selection && !selection.checked("screen/"+id);
    const info = skipped ? {state:"idle" as const} : extraStatus?.[id] ? screenInfo(extraStatus[id]) : waitingState ? { state: waitingState } : output ? { ...screenInfo(output.status), error:output.error }
      : workflowActive ? { state: "queued" as const } : null;
    if (id === csvScreenerId) return <CsvScreenerTile key={id} scope={{ market, strategy }} client={client}
      workflow={skipped ? undefined : output} info={skipped ? { state: "idle", runStatus: "skipped" } : info}/>;
    const detail = skipped ? "Skipped for this run" : extraStatus?.[id] ?? (waitingState ? null : readFailed ? "Couldn’t refresh screener status."
      : output ? [output.status, output.count != null ? output.count + " matches" : null, output.error].filter(Boolean).join(" · ")
      : workflowActive ? "Waiting for screener launch" : card.summary);
    const tone = info ? getStageLedgerTone(info) : "bg-slate-50";
    const border = info ? stageTileBorder(info, "border border-slate-200") : "border border-slate-200";
    if (id === upstoxScreenerId) {
      const results = output ? `${upstoxScreenerRoute}?record=${output.id}` : upstoxScreenerRoute;
      return <article key={id} className={`mt-2 rounded-lg p-3 ${border} ${tone}`}>
        <WorkflowTileHeader tileId={"screen/" + id} title={card.name} status={info && <StageStatusIcon info={info}/>}
          openStage={{href:results}} actions={[{label:"Run screener on its own",href:upstoxScreenerRoute}]}/>
        {output && <dl className="mt-2 text-xs"><ScreenMetrics marketAt={output.market_as_of} runAt={output.last_run_at} count={output.count}/></dl>}
        {detail && <p className="mt-1 text-xs text-slate-600">{detail}</p>}
      </article>;
    }
    if (market === "us") {
      const stage = screenerHref(strategy, id, market);
      const results = sequence && (output || workflowActive) ? stage + "?sequence=" + sequence : stage;
      const view = (name: string) => results + (results.includes("?") ? "&" : "?") + "view=" + name;
      return <article key={id} className={`mt-2 rounded-lg p-3 ${border} ${tone}`}>
        <WorkflowTileHeader tileId={"screen/" + id} title={card.name} status={info && <StageStatusIcon info={info}/>}
          openStage={{href:results}} actions={[
            {label:"Inputs",href:view("inputs")},
            {label:results === stage ? "Live results" : "Saved output",href:results},
            {label:"Stock Flow",href:view("stock-flow")},
            {label:"History",href:view("history")},
            {label:"Run screener on its own",href:stage},
          ]}/>
        {output && <dl className="mt-2 text-xs"><ScreenMetrics marketAt={output.market_as_of} runAt={output.last_run_at} count={output.count}/></dl>}
        {output?.error && extraStatus?.[id] && <p role="alert" className="text-xs">{output.error}</p>}
        {detail && <p className="mt-1 text-xs text-slate-600">{detail}</p>}
        {id === "bottom" && <div className="mt-2"><StrategyRiskHorizon market="indmoney_us" strategy="Bottom Fishing" compact /></div>}
      </article>;
    }
    return <article key={id} className={`mt-2 block rounded-lg p-3 hover:border-indigo-300 ${border} ${tone}`}>
      {id==="bottom" && strategy==="og" ? <WorkflowTileHeader tileId={"screen/"+id} title={card.name}
        status={info && <StageStatusIcon info={info}/>} openStage={{href:bottomFishingRoute+"/screen/"}} actions={[
          {label:"Inputs",href:bottomFishingRoute+"/screen/?view=inputs"},
          {label:"Live results",href:bottomFishingRoute+"/screen/"},
          {label:"Stock Flow",href:bottomFishingRoute+"/screen/?view=stock-flow"},
          {label:"History",href:bottomFishingRoute+"/screen/?view=history"},
        ]}/> : <><TileRunCheckbox id={"screen/"+id} title={card.name}/><Link href={screenerHref(strategy,id)} className="text-sm font-semibold hover:underline">{card.name}{info && <StageStatusIcon info={info} />}</Link></>}
      {id==="bottom" && <dl className="mt-2 text-xs"><ScreenMetrics marketAt={output?.market_as_of} runAt={output?.last_run_at} count={output?.count}/></dl>}
      {id==="bottom" && output && <ClosingProgress report={output} compact/>}
      {id==="bottom" && (readFailed || output?.error) && <p role="alert" className="text-xs">{readFailed?"Couldn’t refresh screener status.":output?.error}</p>}
      {id!=="bottom" && detail && <p className="mt-1 text-xs text-slate-600">{detail}</p>}
    </article>;
  })}
    {library && (market === "india" ? library.assigned[strategy].includes(bulkScreenerId)
      : library.screeners.some(item => item.id === bulkScreenerId)) && <BulkScreenerTile client={client} market={market} strategy={strategy}
      assigned={library.assigned[strategy].includes(bulkScreenerId)} sequence={sequence ?? undefined} workflow={outputs[bulkScreenerId]}/>}
  </>;
  return groupLabel ? <WorkflowTileGroup title={groupLabel} ids={error ? [] : ids.map(id => "screen/" + id)}>{content}</WorkflowTileGroup>
    : content;
}

export function ScreenerLane({ strategy, extraStatus, sequence, active, waitingState, market="india", groupLabel }: LaneProps & {market?: "india" | "us"; groupLabel?: string}) {
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const anchor = useRef<HTMLDivElement>(null);
  const id = (market === "us" ? strategy === "og" ? "us" : "us-bfs" : strategy) + "-screeners";
  useEffect(() => {
    if (window.location.hash === "#" + id) anchor.current?.closest("section")?.scrollIntoView({block:"center"});
  }, [id]);
  const tiles = owner && <AssignedTiles key={`${owner.generation}-${sequence ?? "idle"}`} owner={owner} extraStatus={extraStatus} strategy={strategy} sequence={sequence} active={active} waitingState={waitingState} market={market} groupLabel={groupLabel}/>;
  return <>
    {tiles}
    <div ref={anchor} id={id} className={groupLabel ? "scroll-mt-20" : "mt-auto scroll-mt-20 pt-3"}>
      <Link href={screenerHref(strategy,"",market)} className="inline-flex rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50">Add Screener</Link>
    </div>
  </>;
}
