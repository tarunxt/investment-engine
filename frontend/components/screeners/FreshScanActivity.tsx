import Link from "next/link";
import { RuleTileDuration, TileMetrics } from "@/components/shared/RuleTileMetrics";
import type { StageInfo } from "@/components/shared/WorkflowStageTile";
import type { WorkflowScreens } from "@/lib/screenerLibrary";
import { portfolioCsvHref } from "./csvScreener";

export function FreshScanActivity({ workflow }: { workflow: WorkflowScreens[string] }) {
  const { capture_received_at, captures_received, captures_total, started_at, count, capture_overdue, relay_retried,
    checking_tight_base_charts } = workflow;
  const checkingCharts = workflow.checking_setup_charts || checking_tight_base_charts;
  const message = capture_received_at
    ? `Screener.in snapshot received${count == null ? "" : ` · ${count.toLocaleString("en-IN")} ${count === 1 ? "listing" : "listings"}`}`
    : "Waiting for a fresh Screener.in snapshot…";
  const progress = captures_total != null && captures_received != null
    ? `${captures_received} of ${captures_total} snapshots received` : null;
  return <>
    <p role="status" className="mt-2 text-xs text-slate-700">
      {message}{progress && <span className="block">{progress}</span>}
      {checkingCharts && <span className="block">Recovering verified six-month chart data…</span>}
    </p>
    {capture_overdue && <p className="mt-1 text-xs text-amber-900">
      {relay_retried
        ? "Scheduler retry requested. Check that the scheduler’s browser is signed in to Cred-X and Screener.in. "
        : "Capture delayed. "}
      <Link href={portfolioCsvHref("india")} className="font-medium underline">Review pending requests</Link>
    </p>}
    <TileMetrics rows={[["Duration", <RuleTileDuration key="duration" startedAt={started_at} live/>]]}/>
  </>;
}


export function captureTileStatus(status: StageInfo, workflow?: WorkflowScreens[string], requireCompleteCoverage = false): StageInfo {
  const retryingDailyData = workflow?.status === "queued" && Boolean(workflow.price_recovery?.next_retry_at);
  if (workflow?.waiting_for_fresh_scan || retryingDailyData) return { state: "running" };
  if (!requireCompleteCoverage && workflow?.status === "partial" && workflow.portfolio_upload_id &&
      !workflow.chart_coverage_missing && (workflow.count ?? 0) > 0) {
    return { state: "completed" };
  }
  return status;
}

// The timer and the status icon must describe the same attempt. A queued retry
// with price recovery is presented as running by captureTileStatus, so it keeps
// counting from the persisted start, including time spent waiting for retries.
export function captureTileTiming(status: StageInfo, workflow?: WorkflowScreens[string], fallbackSeconds?: number | null) {
  if (status.state === "running") {
    const activeReceipt = workflow && ["running", "queued"].includes(workflow.status);
    return { live: true, startedAt: (activeReceipt ? workflow.started_at : undefined) ?? status.startedAt };
  }
  if (status.state === "queued") return { live: false };
  return { live: false, startedAt: workflow?.started_at, finishedAt: workflow?.finished_at,
    seconds: workflow?.started_at ? undefined : workflow?.duration_seconds ?? fallbackSeconds };
}

export function UnmatchedScanRows({ count }: { count?: number }) {
  if (!count) return null;
  return <p className="mt-1 text-xs text-amber-900">
    {count.toLocaleString("en-IN")} {count === 1 ? "source row" : "source rows"} excluded pending listing verification
  </p>;
}
