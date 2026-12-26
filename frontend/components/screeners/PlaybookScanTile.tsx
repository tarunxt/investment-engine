"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { RuleTileMetrics } from "@/components/shared/RuleTileMetrics";
import { WorkflowDetailTile } from "@/components/shared/WorkflowDetailTile";
import type { TileRemoval } from "@/components/shared/WorkflowTileMenu";
import { getStageLedgerTone, stageTileBorder, StageStatusIcon, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { playbookScans, screenerHref, usRuleCaptureHref, type PlaybookScan, type WorkflowScreens } from "@/lib/screenerLibrary";
import { csvDate, portfolioCsvApi, portfolioCsvChanged, portfolioCsvHref, scanCsvPath, type CsvClient, type PortfolioCsvUpload } from "./csvScreener";
import { captureTileStatus, captureTileTiming, FreshScanActivity, UnmatchedScanRows } from "./FreshScanActivity";
import { ScreenerQueryEditor } from "./ScreenerQueryEditor";

export function PlaybookScanTile({ scan, market = "india", client, workflow, info, remove, captureSource }: {
  scan: PlaybookScan; market?: "india" | "us"; client: CsvClient; workflow?: WorkflowScreens[string]; info: StageInfo | null; remove: TileRemoval;
  captureSource?: ReactNode;
}) {
  const [queryOpen, setQueryOpen] = useState(false);
  const [latest, setLatest] = useState<PortfolioCsvUpload>();
  useEffect(() => {
    if (workflow || market === "us") return;
    let active = true;
    const read = () => void client.get<PortfolioCsvUpload[]>(scanCsvPath(portfolioCsvApi("india"), scan))
      .then(items => { if (active) setLatest(items[0]); })
      .catch(() => { if (active) setLatest(undefined); });
    read();
    window.addEventListener(portfolioCsvChanged, read);
    return () => { active = false; window.removeEventListener(portfolioCsvChanged, read); };
  }, [client, market, scan, workflow]);
  const status = info ?? { state: "idle" };
  const waiting = workflow?.waiting_for_fresh_scan;
  const tightBase = market === "india" && scan === "tight-base";
  const recovery = market === "india" ? workflow?.chart_recovery : undefined;
  const recoveryStatus = recovery && [recovery.unverified ? `${recovery.unverified.toLocaleString("en-IN")} charts still unverified` : "Chart recheck complete",
    recovery.query_unverified ? `${recovery.query_unverified.toLocaleString("en-IN")} missing query inputs` : ""].filter(Boolean).join(" · ");
  const tileStatus = captureTileStatus(recoveryStatus ? {...status, error: recoveryStatus} : status, workflow, tightBase);
  const at = workflow ? workflow.finished_at ?? workflow.last_run_at : latest?.uploaded_at;
  const captured = workflow ? workflow.market_as_of : latest?.data_as_of;
  const href = market === "us" ? usRuleCaptureHref(scan, workflow?.native_capture ? workflow.id : undefined)
    : waiting ? portfolioCsvHref("india")
      : screenerHref("og", scan) + (workflow?.portfolio_upload_id ? "&record=" + workflow.portfolio_upload_id +
        "&chart_revision=" + (workflow.tight_base_evidence_id ?? workflow.chart_evidence_id ?? 0) : "");
  const priceRecovery = workflow?.price_recovery;
  const directory = market === "us" ? workflow?.directory_provenance : undefined;
  return <WorkflowDetailTile
    className={`mt-2 rounded-lg p-3 ${stageTileBorder(tileStatus, "border border-slate-200")} ${getStageLedgerTone(tileStatus)}`}
    tileId={"screen/" + scan} title={playbookScans[scan]} status={info && <StageStatusIcon info={tileStatus}/>}
    openStage={{ href }} navigation={market === "us" ? { kind: "rule-screener", href, parameter: "view" } : undefined}
    actions={[{ label: "Query", onSelect: () => setQueryOpen(true) }]} remove={remove}
    summary={waiting && workflow ? <FreshScanActivity workflow={workflow}/> : <>
      {priceRecovery?.next_retry_at && <p role="status" className="mt-2 text-xs text-amber-900">
        {directory?.status === "failed" ? "Retrying US listing directory" : priceRecovery.error ? "Retrying after a data recovery error" : priceRecovery.pending ?
          `Recovering daily data for ${priceRecovery.pending} listings` : "Retrying verified US closing data"}
        {!priceRecovery.error && priceRecovery.resolved != null && priceRecovery.universe > 0 &&
          <span className="block">{priceRecovery.resolved}/{priceRecovery.universe} listings resolved on last attempt</span>}
      </p>}
      <RuleTileMetrics kind="screener" at={at} llms={market === "us" ? "0" : "GPT Scheduler"} stocks={workflow ? workflow.count : latest?.valid}
        stocksLabel={recovery ? "Stocks used at merge" : undefined}
        parameters={workflow?.parameters ?? latest?.parameters}
        {...captureTileTiming(tileStatus, workflow, workflow ? undefined : latest?.duration_seconds)}/>
      {directory?.observed_at && directory.status !== "failed" && <p className="mt-1 text-xs text-slate-700">
        {directory.status === "last-known-good" ? "Verified last-known-good listing directory" : "Verified listing directory"}
        {" · "}{csvDate(directory.observed_at, "America/New_York")}
      </p>}
      {workflow?.selection && <div className="mt-2 text-xs text-slate-700">
        <p>{workflow.selection.strict_matches} strict · {workflow.selection.relaxed_matches} relaxed{recovery ? " at merge" : ""}</p>
        {workflow.selection.minimum_target != null && <p>
          {workflow.selection.minimum_shortfall ? `Short of minimum by ${workflow.selection.minimum_shortfall} · target ${workflow.selection.minimum_target}` :
            `Minimum ${workflow.selection.minimum_target} met`} · preferred {workflow.selection.target}
        </p>}
        {workflow.unassessed_listings != null && <p>{workflow.unassessed_listings} unresolved listings · universe {workflow.universe_size}</p>}
        {!!workflow.selection.watchlist_count && <p>{workflow.selection.watchlist_count} review-only chart matches (not merged)</p>}
      </div>}
      <UnmatchedScanRows count={workflow?.unmatched}/>
      {recovery && <p className="mt-1 flex flex-wrap justify-between gap-x-2 text-xs text-slate-700">
        <span>Latest chart recheck</span>
        <Link className="font-medium text-indigo-700 hover:underline" href={href + "&view=output"}>
          {recovery.qualified.toLocaleString("en-IN")} qualified · {csvDate(recovery.checked_at, "Asia/Kolkata")}
        </Link>
      </p>}
      {captured && <p className="mt-1 flex justify-between gap-2 text-xs text-slate-700">
        <span>Data as of</span><time dateTime={captured}>{csvDate(captured, market === "us" ? "America/New_York" : "Asia/Kolkata")}</time>
      </p>}
      {captureSource}
    </>}
    details={<>
      {status.error && (recovery
        ? <p className="text-xs text-slate-700">At merge · {status.error}</p>
        : <p role="alert" className="text-xs text-rose-800">{status.error}</p>)}
      {directory?.status === "failed" && priceRecovery?.next_retry_at && priceRecovery.error && !status.error &&
        <p className="text-xs text-amber-900">{priceRecovery.error}</p>}
      {directory && <p className="text-xs text-slate-700">
        {Object.entries(directory.sources ?? {}).map(([source, attempts]) =>
          source + ": " + (attempts.at(-1)?.status ?? "unavailable")).join(" · ")}
      </p>}
      <Link href={market === "us" ? href : portfolioCsvHref("india")} className="text-xs font-medium text-indigo-700 hover:underline">
        {market === "us" ? "View Screener Output" : "GPT inject Screener output 2"}</Link>
    </>}>
    <ScreenerQueryEditor scan={scan} market={market} client={client} open={queryOpen} onOpenChange={setQueryOpen}/>
  </WorkflowDetailTile>;
}
