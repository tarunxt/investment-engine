"use client";

import Link from "next/link";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { nativeScreeners, screenerHref, screenerApi, type WorkflowScreens, type Strategy } from "@/lib/screenerLibrary";
import { getStageLedgerTone, stageTileBorder, StageStatusIcon, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { useScreenerLibrary } from "./useScreenerLibrary";

type LaneProps = {
  strategy: Strategy;
  sequence?: number | null;
  active?: boolean;
  waitingState?: "idle" | "queued";
};

function screenInfo(status: string): StageInfo {
  if (status === "partial") return { state: "completed", runStatus: "partial" };
  if (status === "completed" || status === "running" || status === "failed" || status === "queued") {
    return { state: status };
  }
  return { state: "idle", runStatus: status };
}

function AssignedTiles({ owner, strategy, sequence, active: workflowActive, waitingState }: LaneProps & { owner: WorkflowOwner }) {
  const { library, client, error, reload } = useScreenerLibrary(owner);
  const [outputs, setOutputs] = useState<WorkflowScreens>({});
  const [readFailed, setReadFailed] = useState(false);
  useEffect(() => {
    if (waitingState || strategy !== "og" || !sequence || !library?.assigned.og.some(id => id !== "swing")) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const data = await client.get<WorkflowScreens>(screenerApi() + "/workflow/" + sequence);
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
  }, [client, library, sequence, strategy, workflowActive, waitingState]);
  if (error) return <p role="alert" className="my-2 text-xs text-rose-800">Couldn’t load added screeners. <button className="underline" onClick={reload}>Retry</button></p>;
  return library?.assigned?.[strategy]?.filter(id => id !== nativeScreeners[strategy]).map(id => {
    const card = library.screeners.find(item => item.id === id);
    if (!card) return null;
    const output = outputs[id];
    const info = waitingState ? { state: waitingState } : output ? { ...screenInfo(output.status), error:output.error }
      : workflowActive ? { state: "queued" as const } : null;
    const detail = waitingState ? null : readFailed ? "Couldn’t refresh screener status."
      : output ? [output.status, output.count != null ? output.count + " matches" : null, output.error].filter(Boolean).join(" · ")
      : workflowActive ? "Waiting for screener launch" : card.summary;
    const tone = info ? getStageLedgerTone(info) : "bg-slate-50";
    const border = info ? stageTileBorder(info, "border border-slate-200") : "border border-slate-200";
    return <Link key={id} href={screenerHref(strategy, id)} className={`mt-2 block rounded-lg p-3 hover:border-indigo-300 ${border} ${tone}`}>
      <strong className="text-sm">{card.name}</strong>{info && <StageStatusIcon info={info} />}
      {detail && <p className="mt-1 text-xs text-slate-600">{detail}</p>}
    </Link>;
  });
}

export function ScreenerLane({ strategy, sequence, active, waitingState }: LaneProps) {
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const anchor = useRef<HTMLDivElement>(null);
  const id = strategy + "-screeners";
  useEffect(() => {
    if (window.location.hash === "#" + id) anchor.current?.closest("section")?.scrollIntoView({block:"center"});
  }, [id]);
  return <>
    {owner && <AssignedTiles key={`${owner.generation}-${sequence ?? "idle"}`} owner={owner} strategy={strategy} sequence={sequence} active={active} waitingState={waitingState}/>}
    <div ref={anchor} id={id} className="mt-auto scroll-mt-20 pt-3">
      <Link href={screenerHref(strategy)} className="inline-flex rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50">Add Screener</Link>
    </div>
  </>;
}
