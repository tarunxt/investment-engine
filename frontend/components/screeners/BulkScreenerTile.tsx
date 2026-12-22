"use client";

import { ClosingProgress } from "@/components/scorecards/bottomFishing/ClosingProgress";
import { date } from "@/components/scorecards/bottomFishing/model";
import type { TileRemoval } from "@/components/shared/WorkflowTileMenu";
import { WorkflowDetailTile } from "@/components/shared/WorkflowDetailTile";
import { RuleTileMetrics } from "@/components/shared/RuleTileMetrics";
import { getStageLedgerTone, StageStatusIcon } from "@/components/shared/WorkflowStageTile";
import { bulkScreenerHref, bulkScreenerId, bulkScreenerName, type Strategy, type WorkflowScreens } from "@/lib/screenerLibrary";
import { ScreenMetrics } from "./ScreenMetrics";
import { bulkBusy, bulkCanRun, bulkMatchCount, bulkStatusLabel, useBulkScreener, type BulkClient, type BulkMarket } from "./useBulkScreener";

export function BulkScreenerTile({ market, strategy, client, assigned, sequence, workflow, remove }: {
  market: BulkMarket; strategy: Strategy; client: BulkClient; assigned?: boolean;
  sequence?: number; workflow?: WorkflowScreens[string]; remove: TileRemoval;
}) {
  const { result, error, launching, refresh, run } = useBulkScreener(client, market);
  const selection = workflow && sequence != null ? { sequence } : {};
  const link = bulkScreenerHref(market, strategy, selection);
  const privateWatchlist = workflow ? undefined : result?.private;
  const report = workflow ?? result?.report;
  const canRun = bulkCanRun(result) && !(result?.private && workflow) && !bulkBusy(result?.status) && !launching;
  const status = workflow?.status ?? result?.status;
  const message = workflow ? workflow.error : result?.error;
  const activity = status === "running" ? { state: "running" as const } : undefined;
  const metrics = workflow ? { marketAt: workflow.market_as_of, runAt: workflow.last_run_at,
    count: workflow.status === "completed" ? workflow.count : undefined }
    : { marketAt: result?.market_as_of, runAt: result?.finished_at, count: bulkMatchCount(result) };
  return <WorkflowDetailTile className={`mt-2 min-w-0 rounded-lg border border-indigo-200 p-3 ${activity ? getStageLedgerTone(activity) : "bg-white"}`}
    tileId={strategy === "og" && assigned && (market === "india" || !result?.private) ? "screen/" + bulkScreenerId : undefined}
      title={bulkScreenerName} status={activity && <StageStatusIcon info={activity}/>} navigation={{kind:"rule-screener",href:link,parameter:"view"}} remove={remove}
    summary={<>
      {activity && <p role="status" className="mt-2 text-xs text-slate-700">Evaluating bulk screener rules…</p>}
      <RuleTileMetrics kind="screener" at={metrics.runAt} llms={result || workflow ? "0" : null} stocks={metrics.count}
        parameters={workflow?.parameters} seconds={workflow ? workflow.duration_seconds : result?.duration_seconds}
        startedAt={workflow ? workflow.started_at : result?.started_at}
        finishedAt={activity ? undefined : workflow ? workflow.finished_at : result?.finished_at}
        live={!!activity}/>
    </>}
    details={<>
    <p className="mt-1 break-words text-xs text-slate-700">
      {privateWatchlist ? `Private watchlist · ${privateWatchlist.symbols.length} ${privateWatchlist.symbols.length === 1 ? "listing" : "listings"}` : "Bulk-data screener"}
      {" · "}{status ? bulkStatusLabel(status) : error ? "Status unavailable" : "Loading status…"}
    </p>
    {privateWatchlist?.ready_at && !canRun && status === "awaiting_data" &&
      <p className="mt-1 text-xs text-slate-600">Closing data from {date(privateWatchlist.ready_at)} IST</p>}
    {metrics.marketAt && <dl className="mt-2 text-xs"><ScreenMetrics {...metrics}/></dl>}
    {report && <ClosingProgress report={report} compact/>}
    {message && <p className="mt-1 break-words text-xs text-amber-900">{message}</p>}
    {error && <p role="alert" className="mt-1 text-xs text-rose-900">Couldn’t refresh the bulk screener. <button
      type="button" onClick={refresh} className="underline">Retry</button></p>}
    <button type="button" disabled={!canRun} onClick={() => void run()}
      className="mt-2 min-h-9 rounded-md border border-indigo-200 bg-white px-3 py-1 text-xs font-medium text-indigo-800 hover:bg-indigo-50 disabled:opacity-50">
      {launching ? "Starting Screener 2…" : "Run Screener 2"}
    </button>
    </>}/>;
}
