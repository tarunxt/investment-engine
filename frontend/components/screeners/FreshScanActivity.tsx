import { RuleTileDuration, TileMetrics } from "@/components/shared/RuleTileMetrics";
import type { StageInfo } from "@/components/shared/WorkflowStageTile";
import type { WorkflowScreens } from "@/lib/screenerLibrary";

export function FreshScanActivity({ workflow }: { workflow: WorkflowScreens[string] }) {
  const { capture_received_at, captures_received, captures_total, started_at, count } = workflow;
  const message = capture_received_at
    ? `Screener.in snapshot received${count == null ? "" : ` · ${count.toLocaleString("en-IN")} ${count === 1 ? "listing" : "listings"}`}`
    : "Waiting for a fresh Screener.in snapshot…";
  const progress = captures_total != null && captures_received != null
    ? `${captures_received} of ${captures_total} snapshots received` : null;
  return <>
    <p role="status" className="mt-2 text-xs text-slate-700">
      {message}{progress && <span className="block">{progress}</span>}
    </p>
    <TileMetrics rows={[["Duration", <RuleTileDuration startedAt={started_at} finishedAt={capture_received_at} live/>]]}/>
  </>;
}


export function captureTileStatus(status: StageInfo, workflow?: WorkflowScreens[string]): StageInfo {
  if (workflow?.waiting_for_fresh_scan) return { state: "running" };
  if (workflow?.status === "partial" && workflow.portfolio_upload_id && (workflow.count ?? 0) > 0) {
    return { state: "completed" };
  }
  return status;
}

export function UnmatchedScanRows({ count }: { count?: number }) {
  if (!count) return null;
  return <p className="mt-1 text-xs text-amber-900">
    {count.toLocaleString("en-IN")} {count === 1 ? "source row" : "source rows"} excluded pending listing verification
  </p>;
}
