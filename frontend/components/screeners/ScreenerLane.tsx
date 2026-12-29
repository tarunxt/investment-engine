"use client";

import {TileRunSelection} from "@/components/shared/TileRunSelection";
import {ScreenMetrics} from "./ScreenMetrics";
import { WorkflowDetailTile } from "@/components/shared/WorkflowDetailTile";
import { RuleTileMetrics, TileMetrics } from "@/components/shared/RuleTileMetrics";
import { compactAiTileRows } from "@/components/shared/aiTileMetrics";
import { route as bottomFishingRoute } from "@/components/scorecards/bottomFishing/model";
import {ClosingProgress} from "@/components/scorecards/bottomFishing/ClosingProgress";
import Link from "next/link";
import { Check, CheckCheck } from "lucide-react";
import { useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { bulkScreenerId, csvScreenerId, isPlaybookScan, nativeScreen, nativeScreeners, screenerHref, screenerApi, screenerOnBoard, upstoxScreenerId, upstoxScreenerRoute, usRuleCaptureHref, usRuleCaptureRefreshPath, type UsRuleCaptureRefresh, type WorkflowScreens, type Strategy } from "@/lib/screenerLibrary";
import { getIdleStageRows, getStageLedgerTone, stageTileBorder, StageStatusIcon, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { useScreenerLibrary } from "./useScreenerLibrary";
import { WorkflowTileGroup } from "@/components/shared/WorkflowTileGroup";
import { StrategyRiskHorizon } from "@/components/scorecards/StrategyRiskHorizon";
import { BulkScreenerTile } from "./BulkScreenerTile";
import { CsvScreenerTile } from "./CsvScreenerTile";
import { PlaybookScanTile } from "./PlaybookScanTile";
import type { BfsScreenerResult } from "./runBfsScreeners";

type LaneProps = {
  strategy: Strategy;
  extraStatus?:Record<string,BfsScreenerResult>;
  sequence?: number | null;
  active?: boolean;
  waitingState?: "idle" | "queued";
  groupLabel?: string;
};

type FreshScanEmailStatus = "sent" | "processed" | null;
type ScreenerBoard = { outputs: WorkflowScreens; fresh_scan_email_status: FreshScanEmailStatus };

function screenInfo(status: string): StageInfo {
  if (status === "partial") return { state: "completed", runStatus: "partial" };
  if (status === "completed" || status === "running" || status === "failed" || status === "queued") {
    return { state: status };
  }
  return { state: "idle", runStatus: status };
}

function FreshScanGmailStatus({ market, status }: {
  market: "india" | "us";
  status: FreshScanEmailStatus;
}) {
  const label = status === "processed" ? "Gmail: Fresh Scan request fully processed"
    : status === "sent" ? "Gmail: Fresh Scan request sent"
    : market === "us" ? "Gmail: US rule scans run directly in Cred-X"
    : "Gmail: No Fresh Scan request sent for this run";
  return <span role="img" aria-label={label} title={label} className="ml-auto inline-flex shrink-0 items-center gap-1">
    <svg aria-hidden="true" viewBox="0 0 24 20" className="h-3.5 w-4" fill="none" strokeWidth="3.5" strokeLinejoin="round">
      <path d="M2 18V3" stroke={status ? "#4285f4" : "#64748b"}/>
      <path d="M22 18V3" stroke={status ? "#34a853" : "#64748b"}/>
      <path d="M2 8V3l10 8 10-8v5" stroke={status ? "#ea4335" : "#64748b"}/>
      {status && <><path d="M2 4.5V3l3 2.4" stroke="#c5221f"/><path d="M19 5.4l3-2.4v1.5" stroke="#fbbc04"/></>}
    </svg>
    {status === "sent" && <Check aria-hidden="true" className="size-3.5 text-green-700"/>}
    {status === "processed" && <CheckCheck aria-hidden="true" className="size-4 text-green-700"/>}
  </span>;
}

function AssignedTiles({ owner, strategy, extraStatus, sequence, active: workflowActive, waitingState, market, groupLabel }: LaneProps & { owner: WorkflowOwner; market: "india" | "us" }) {
  const selection = useContext(TileRunSelection);
  const { library, client, error, reload, remove, removing, removeError } = useScreenerLibrary(owner, market);
  const [outputs, setOutputs] = useState<WorkflowScreens | null>(null);
  const [gmailStatus, setGmailStatus] = useState<FreshScanEmailStatus>(null);
  const [standalone, setStandalone] = useState<WorkflowScreens>({});
  const [readFailed, setReadFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const pending = useRef(false);
  const includeGmailStatus = market === "india" && Boolean(groupLabel);
  const showLatestUsCapture = market === "us" && strategy === "og" && !workflowActive && !waitingState
    && Boolean(library?.assigned.og.some(id => id === csvScreenerId || isPlaybookScan(id)));
  useEffect(() => {
    if (waitingState || strategy !== "og" || !sequence || (!includeGmailStatus && !library?.assigned.og.some(id => id !== "swing"))) return;
    let active = true;
    let recoveringCharts = false;
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      if (recoveringCharts && !pending.current && document.visibilityState === "hidden") {
        timer = setTimeout(read, 30_000);
        return;
      }
      try {
        const path = screenerApi(market) + "/workflow/" + sequence;
        const response = await client.get<ScreenerBoard | WorkflowScreens>(path +
          (includeGmailStatus ? "?include_fresh_scan_email=true" : ""), { cache: "no-store" });
        if (!active) return;
        const board = includeGmailStatus && "fresh_scan_email_status" in response ? response as ScreenerBoard : null;
        const data = board ? board.outputs : response as WorkflowScreens;
        setOutputs(data);
        setGmailStatus(board?.fresh_scan_email_status ?? null);
        setReadFailed(false);
        const rows = Object.values(data);
        pending.current = rows.some(row => !["completed", "partial", "failed", "cancelled"].includes(row.status));
        recoveringCharts = market === "india" && rows.some(row => {
          const unchecked = row.chart_recovery?.unverified ?? row.setup_coverage?.unverified ?? row.tight_base_coverage?.unverified ?? 0;
          const checkedAt = Date.parse(row.chart_recovery?.checked_at ?? row.finished_at ?? "");
          return unchecked > 0 && Date.now() - checkedAt < 4 * 86_400_000;
        });
        if (rows.length && !pending.current && !recoveringCharts) return;
        if (!workflowActive && !rows.length) return;
      } catch {
        if (!active) return;
        setReadFailed(true);
        // A saved run can still be progressing in another tab or on the server.
        if (!workflowActive && !pending.current && !recoveringCharts) return;
      }
      timer = setTimeout(read, recoveringCharts && !pending.current ? 30_000 : 5000);
    };
    void read();
    return () => { active = false; clearTimeout(timer); };
  }, [client, includeGmailStatus, library, market, retry, sequence, strategy, workflowActive, waitingState]);
  useEffect(() => {
    if (!showLatestUsCapture) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const refresh = await client.get<UsRuleCaptureRefresh | null>(usRuleCaptureRefreshPath, { cache: "no-store" });
        if (!active) return;
        setStandalone(refresh?.outputs ?? {});
        if (refresh?.status === "queued" || refresh?.status === "running") timer = setTimeout(read, 5000);
      } catch {
        if (active) setStandalone({});
      }
    };
    void read();
    return () => { active = false; clearTimeout(timer); };
  }, [client, showLatestUsCapture]);
  const assigned = library?.assigned?.[strategy] ?? [];
  const ids = assigned.filter(id => id !== nativeScreeners[strategy] && library?.screeners.some(card => card.id === id));
  const removal = (id: string) => ({ onSelect: () => void remove(id, strategy), disabled: removing || workflowActive || selection?.disabled });
  const content = error ? <p role="alert" className="my-2 text-xs text-rose-800">Couldn’t load added screeners. <button className="underline" onClick={reload}>Retry</button></p> : <>
    {readFailed && <p role="alert" className="my-2 text-xs text-rose-800">Couldn’t refresh screener status. <button type="button" className="underline" onClick={() => setRetry(value => value + 1)}>Retry screener status</button></p>}
    {removeError && <p role="alert" className="my-2 text-xs text-rose-800">{removeError}</p>}
    {library?.assigned?.[strategy]?.filter(id => id !== nativeScreeners[strategy] && id !== bulkScreenerId).map(id => {
    const card = library.screeners.find(item => item.id === id);
    if (!card) return null;
    const saved = outputs?.[id];
    const latest = showLatestUsCapture && (!sequence || outputs) ? standalone[id] : undefined;
    const refreshed = latest && (!saved || (
      Date.parse(latest.finished_at ?? "") > Date.parse(saved.last_run_at ?? "") &&
      (!saved.market_as_of || Date.parse(latest.market_as_of ?? "") >= Date.parse(saved.market_as_of))
    ));
    const output = refreshed ? latest : saved;
    const local = extraStatus?.[id];
    const skipped = workflowActive && selection && !selection.checked("screen/"+id);
    const info = skipped ? {state:"idle" as const} : local ? { ...screenInfo(local.status), error: local.error, ...local.info }
      : waitingState ? { state: waitingState } : output ? { ...screenInfo(output.status), error:output.error }
      : workflowActive ? { state: "queued" as const } : null;
    const captureSource = refreshed && (id === csvScreenerId || isPlaybookScan(id)) ? <p className="mt-1 text-xs text-slate-700">
      Standalone refresh{saved?.native_capture && <> · <Link className="text-indigo-700 underline"
        href={usRuleCaptureHref(id, saved.id) + "&view=coverage"}>Workflow capture</Link></>}
    </p> : undefined;
    if (id === csvScreenerId) return <CsvScreenerTile key={id} scope={{ market, strategy }} client={client} captureSource={captureSource}
      remove={removal(id)} workflow={skipped ? undefined : output} info={skipped ? { state: "idle", runStatus: "skipped" } : info}/>;
    if (isPlaybookScan(id)) return <PlaybookScanTile key={id} scan={id} market={market} client={client} remove={removal(id)} captureSource={captureSource}
      workflow={skipped ? undefined : output} info={skipped ? { state: "idle", runStatus: "skipped" } : info}/>;
    const detail = skipped ? "Skipped for this run" : local ? [local.status, local.error].filter(Boolean).join(" · ") : (waitingState ? null
      : output ? [output.status, output.count != null ? output.count + " matches" : null, output.error].filter(Boolean).join(" · ")
      : workflowActive ? "Waiting for screener launch" : card.summary);
    const tone = info ? getStageLedgerTone(info) : "bg-slate-50";
    const border = info ? stageTileBorder(info, "border border-slate-200") : "border border-slate-200";
    const stage = screenerHref(strategy,id,market);
    const query = stage.includes("?") ? "&" : "?";
    let href = stage;
    if (id === "swing") {
      href = nativeScreen(id,market) + "?strategy=" + strategy + (local?.info?.lastRunId ? "&execution=" + local.info.lastRunId : "");
    } else if (id === upstoxScreenerId) {
      const record = output?.id ?? local?.info?.lastRunId;
      href = upstoxScreenerRoute + "?strategy=" + strategy + (record ? "&record=" + record : "");
    } else if (market === "us" && id === "bottom" && sequence && (output || workflowActive)) {
      href += query + "sequence=" + sequence;
    } else if (market === "india" && id === "bottom") {
      href = bottomFishingRoute + "/screen?strategy=" + strategy;
    } else if (output) {
      href += query + "record=" + output.id;
    }
    const aiInfo = info ?? { state: "idle" as const };
    const running = info?.state === "running";
    const queued = info?.state === "queued";
    const activeRule = id !== "swing" && (running || queued);
    return <WorkflowDetailTile key={id} className={`mt-2 rounded-lg p-3 ${border} ${tone}`}
      tileId={"screen/" + id} title={card.name} status={info && <StageStatusIcon info={info}/>}
      navigation={id === "swing" ? {kind:"ai-screener",href} : {kind:"rule-screener",href,parameter:"view"}} remove={removal(id)}
      summary={id === "swing" ? <TileMetrics rows={compactAiTileRows(getIdleStageRows("swing", aiInfo, 0), aiInfo, false)
        .map(row => [row.label, row.value])}/> : <>
        {activeRule && <p role="status" className="mt-2 text-xs text-slate-700">
          {running ? "Evaluating screener rules…" : "Waiting for screener launch…"}
        </p>}
        <RuleTileMetrics kind="screener" at={output?.last_run_at ?? local?.at}
          llms={output || local ? "0" : null} stocks={output?.count ?? local?.count} parameters={output?.parameters}
          seconds={activeRule ? undefined : output?.duration_seconds} startedAt={output?.started_at ?? local?.info?.startedAt}
          finishedAt={activeRule ? undefined : output?.finished_at ?? local?.info?.completedAt} live={running}/>
      </>}
      details={<>
        {output && <dl className="mt-2 text-xs"><ScreenMetrics marketAt={output.market_as_of} runAt={output.last_run_at} count={output.count}/></dl>}
        {id === "bottom" && output && <ClosingProgress report={output} compact/>}
        {detail && <p className="mt-1 text-xs text-slate-600">{detail}</p>}
        {id === "bottom" && market === "us" && <div className="mt-2"><StrategyRiskHorizon market="indmoney_us" strategy="Bottom Fishing" compact /></div>}
      </>}/>;
  })}
    {library && library.screeners.some(item => item.id === bulkScreenerId) && screenerOnBoard(library, market, strategy, bulkScreenerId)
      && <BulkScreenerTile client={client} market={market} strategy={strategy} remove={removal(bulkScreenerId)}
      assigned={library.assigned[strategy].includes(bulkScreenerId)} sequence={sequence ?? undefined} workflow={outputs?.[bulkScreenerId]}/>}
  </>;
  return groupLabel ? <WorkflowTileGroup title={groupLabel} ids={error ? [] : ids.map(id => "screen/" + id)}
    headingStatus={<FreshScanGmailStatus market={market} status={waitingState ? null : gmailStatus}/>}>{content}</WorkflowTileGroup>
    : content;
}

export function AddScreenerLink({ strategy, market }: { strategy: Strategy; market: "india" | "us" }) {
  return <Link href={screenerHref(strategy, "", market)} className="inline-flex rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50">Add Screener</Link>;
}

export function ScreenerLane({ strategy, extraStatus, sequence, active, waitingState, market="india", groupLabel }: LaneProps & {market?: "india" | "us"; groupLabel?: string}) {
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const anchor = useRef<HTMLDivElement>(null);
  const id = (market === "us" ? strategy === "og" ? "us" : "us-bfs" : strategy) + "-screeners";
  useEffect(() => {
    if (window.location.hash === "#" + id) anchor.current?.closest("section")?.scrollIntoView({block:"center"});
  }, [id]);
  const tiles = owner && <AssignedTiles key={`${owner.generation}-${market}-${sequence ?? "idle"}`} owner={owner} extraStatus={extraStatus} strategy={strategy} sequence={sequence} active={active} waitingState={waitingState} market={market} groupLabel={groupLabel}/>;
  return <>
    {tiles}
    <div ref={anchor} id={id} className={groupLabel ? "scroll-mt-20" : "mt-auto scroll-mt-20 pt-3"}>
      {!groupLabel && <AddScreenerLink strategy={strategy} market={market}/>}
    </div>
  </>;
}
