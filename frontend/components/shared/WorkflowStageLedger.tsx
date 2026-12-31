"use client";

import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { LoaderCircle } from "lucide-react";
import { useContext, useId, useState, type ComponentProps, type ReactElement, type ReactNode } from "react";
import type { RankedListing } from "@/lib/workflowScorecardRanking";
import { StageDurationBreakdownDialog } from "@/app/console/dashboard/_components/StageDurationBreakdownDialog";
import { TileRunSelection } from "./TileRunSelection";
import { WorkflowBasketButton } from "./WorkflowBasketButton";
import { NativeThreatStage } from "./NativeThreatStage";
import { WorkflowTileGroup } from "./WorkflowTileGroup";
import { WorkflowTileHeader, stageMenuActions, type StageDestination, type TileAction, type TileRemoval } from "./WorkflowTileMenu";
import { compactAiTileRows } from "./aiTileMetrics";
import { StageErrorDetails } from "./StageErrorDetails";
import { StageStatusIcon, stageTileBorder, formatDuration, parseTimestampMs, getStageClasses, getStageLedgerTone, getIdleStageRows, getStageOutcome, getStageTileLabel, STAGE_METADATA, type WorkflowStageTile } from "./WorkflowStageTile";

import { AddScreenerLink, ScreenerLane } from "@/components/screeners/ScreenerLane";
import { screenerParametersHref } from "@/components/screeners/csvScreener";
import Link from "next/link";
import { isCard, type CardKey } from "@/lib/independentScorecards";
import { libraryPath, usLibraryPath, type Board } from "@/lib/scorecardBoard";
import { cardNames, scorecardHref } from "@/lib/scorecardNavigation";
import type { StageNavigation } from "@/lib/workflowStageNavigation";
import { formatCompactStageTime } from "@/lib/datetime";
import { mergeExecutionStatus } from "@/lib/mergeExecutionStatus";

type Stage = ComponentProps<typeof WorkflowStageTile>;
const compactFields = new Set([
  "Holdings snapshot", "Workflow sync finished", "Latest sync", "Stocks synced", "Last Scan", "Last evidence update", "Last update",
  "Final published", "Workflow stage time",
  "Workflow", "Model jobs launched", "Model batches", "LLMs Used", "Model jobs", "Model coverage", "Score coverage",
  "With usable category evidence", "Sources for ≥3 categories",
  "Leading blocker", "Commentary", "Rebalance inputs", "Stocks recommended", "Duration", "Cost incurred",
  "Stocks with action signals", "Sized workflow actions", "Assessed with available scorecards",
  "Fully assessed", "Complete scorecard coverage", "Tight Base chart evidence", "Score Quality", "Stage 4 score coverage", "Next evidence retry", "Next check", "Error", "Assessment", "Evidence status", "Coverage issue",
]);

function kiteBoardRows(item: Stage, rebalance: Stage["info"] | undefined) {
  if (item.stage !== "technical" && isCard(item.stage)) {
    const sameWorkflow = item.info.workflowSequence === rebalance?.workflowSequence;
    const recommendedStocks = sameWorkflow ? rebalance?.recommendedStocks : null;
    return getIdleStageRows(item.stage, { ...item.info, recommendedStocks }, item.now);
  }
  const rows = getIdleStageRows(item.stage, item.info, item.now);
  if (item.stage === "sync") {
    rows.splice(1, 0, { label: "Stocks synced", value: String(item.info.portfolioStockCount ?? "n/a") });
  }
  return rows;
}

function sameSequencePartial(info: Stage["info"] | undefined, sequence?: number | null) {
  return sequence != null && info?.workflowSequence === sequence ? info.stage2Partial : undefined;
}

function mergeSummary(info: Stage["info"], kite: boolean, expanded: boolean) {
  if (kite && info.sourceRevision != null) {
    const revision = info.sourceMergeRevision;
    const count = info.sourceListingCount;
    if (expanded && revision != null) {
      return count == null ? `Revision #${revision}` : `Revision #${revision} · ${count} merged listings`;
    }
    return count == null ? "Contenders merged" : `${count} unique listings`;
  }
  if (info.recommendedStocks == null) return "Waiting for selected screeners";
  return kite ? `${info.recommendedStocks} Swing listings · Stage 2 inputs pending` : `${info.recommendedStocks} unique listings`;
}

function evidenceLabel(item: Stage) {
  if (item.info.runStatus === "not started") return null;
  if (item.info.evidence?.kind === "derived") return "Derived summary · saved final execution not established";
  if (item.info.evidence?.kind === "saved") return null;
  return item.info.state === "idle" ? "Source unavailable" : null;
}

function RunParametersTile({ info, sequence, now, destination }: { info: Stage["info"]; sequence?: number | null; now: number; destination: StageDestination }) {
  const [expanded, setExpanded] = useState(false);
  const detailsId = useId();
  const waitsForCsv = useContext(TileRunSelection)?.checked("parameters");
  const csv = info.parameterCsv?.sequence === sequence ? info.parameterCsv : undefined;
  const tone = csv?.status === "requesting" || csv?.status === "waiting" || csv?.status === "recovering" ? "running"
    : csv?.status === "accepted" ? "completed" : csv?.status === "failed" ? "failed" : "idle";
  const duration = formatDuration(csv?.startedAt, csv?.endedAt,
    tone === "running" ? Math.max(now, parseTimestampMs(csv?.startedAt)) : 0);
  const breakdown = csv?.status === "accepted" ? csv.listingBreakdown : undefined;
  const listings = breakdown?.total ?? info.sourceListingCount;
  const detail = csv?.status === "requesting" ? "Requesting run CSV…"
    : csv?.status === "waiting" ? "CSV requested · Waiting for run file"
    : csv?.status === "recovering" ? "Recovering verified Stage 3 inputs"
    : csv?.status === "accepted" ? csv.missing ? `${csv.missing} listings missing required inputs · Revision #${csv.revision}`
      : `CSV accepted · Revision #${csv.revision}`
    : csv?.status === "failed" ? "Could not request or check the run CSV."
    : waitsForCsv ? "The Stage 3 input CSV follows the Stage 2 merge."
    : "Select to wait for the 33-input CSV before Stage 3.";
  const update = csv?.status === "accepted" && csv.missing;
  const surface = update ? "border-amber-200 bg-amber-50" : tone === "idle" ? "border-indigo-200 bg-indigo-50" : getStageClasses(tone);
  return <article className={`mt-2 rounded-lg border p-3 text-sm ${surface}`}>
    <WorkflowTileHeader tileId="parameters" title="Get Technical and Fundamental parameters" openStage={destination}
      disclosure={{ expanded, controls: detailsId, onToggle: () => setExpanded(value => !value) }}
      status={tone === "running" && <LoaderCircle aria-hidden="true" className="ml-1 inline-block size-4 align-middle motion-safe:animate-spin" />} />
    <p role="status" className={`mt-1 text-xs ${tone === "idle" ? "text-slate-600" : ""}`}>
      {detail}{listings != null && (tone === "running" || tone === "completed") ? ` · ${listings} listings` : ""}
    </p>
    <div id={detailsId} hidden={!expanded} className="mt-2 text-xs">
      {breakdown ? <dl aria-label="Listings by source" className="space-y-0.5">
        {breakdown.groups.map(group => <div key={JSON.stringify(group.sources)} className="flex justify-between gap-2">
          <dt className="min-w-0 break-words">{group.label}:</dt><dd className="shrink-0 tabular-nums">{group.count}</dd>
        </div>)}
      </dl> : <p className="text-slate-600">
        {csv?.status === "accepted" ? "Listing breakdown unavailable for this revision."
          : "The listing breakdown appears when the CSV is accepted."}
      </p>}
    </div>
    <dl className="mt-1 flex justify-between gap-2 text-xs">
      <dt>Duration</dt><dd className="tabular-nums">{duration ?? "—"}</dd>
    </dl>
  </article>;
}

export type WorkflowLedgerView = "ledger" | "evidence" | "execution";
export function WorkflowStageLedgerViews({ market, view, onChange, portfolioOnly = false }: {
  market: "zerodha" | "indmoneyUs";
  portfolioOnly?: boolean;
  view: WorkflowLedgerView;
  onChange: (market: "zerodha" | "indmoneyUs", view: WorkflowLedgerView) => void;
}) {
  if (portfolioOnly) return null;
  return <nav aria-label="Automated rebalance views" className="mb-3 flex flex-wrap gap-2">
    {([
      { label: "India stage ledger", market: "zerodha", view: "ledger" },
      { label: "US stage ledger", market: "indmoneyUs", view: "ledger" },
      { label: "Saved evidence and configuration", market, view: "evidence" },
      { label: "Run and order controls", market, view: "execution" },
    ] as const).map(item => {
      const active = market === item.market && view === item.view;
      return <button key={item.label} type="button" aria-pressed={active}
        onClick={() => onChange(item.market, item.view)}
        className={`min-h-10 rounded-lg border px-3 py-2 text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600 focus-visible:ring-offset-2 ${active ? "border-indigo-700 bg-indigo-700 text-white" : "border-indigo-200 bg-indigo-50 text-indigo-800 hover:bg-indigo-100"}`}>
        {item.label}
      </button>;
    })}
  </nav>;
}
const control = "inline-flex min-h-9 items-center rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600 focus-visible:ring-offset-2";

/** Presentation adapter: the workflow continues to own every value and callback. */
export function WorkflowStageLedger({ workflowSequence, children, enabled, view = "ledger", historyHref, onStockFlowClick, onManageSource, onManageCard, onOpenStage, market, active = false, basketReady = false, board = false, scorecardBoard, renderScorecards, swingAssigned, swingRemoval, scorecardRemoval, recoverPartial, resumePartialThreat }: {
  workflowSequence?: number | null;
  children: ReactElement<Stage>[];
  enabled: boolean;
  basketReady?: boolean;
  board?: boolean;
  scorecardBoard?: Board | null;
  swingAssigned?: boolean;
  swingRemoval?: TileRemoval;
  scorecardRemoval?: (id: CardKey) => TileRemoval;
  recoverPartial?: () => Promise<void>;
  resumePartialThreat?: (revisionId:number) => Promise<string>;
  renderScorecards?: (tiles: ReactNode) => ReactNode;
  active?: boolean;
  view?: WorkflowLedgerView;
  market?: "zerodha" | "indmoneyUs";
  historyHref: string;
  onStockFlowClick: () => void;
  onManageSource?: () => void;
  onOpenStage?: (stage: Stage["stage"]) => void;
  onManageCard?: (card: CardKey) => void;
}) {
  const [selectedStage, setSelectedStage] = useState("sync");
  const [partialRecovering, setPartialRecovering] = useState(false);
  const [partialError, setPartialError] = useState<string|null>(null);
  const [nativeReceipt, setNativeReceipt] = useState<{sequence:number|null|undefined;revision:number;text:string}|null>(null);
  const [durationStage, setDurationStage] = useState<Stage | null>(null);
  const [expandedTiles, setExpandedTiles] = useState<Record<string, boolean>>({});
  const detailId = useId();
  if (!enabled) return <div className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{children}</div>;
  const stages = children.map(child => {
    const item = child.props;
    // Upcoming stages have no current execution evidence, including restored tabs.
    return active && (item.info.state === "idle" || item.info.state === "queued")
      ? { ...item, info: { state: item.info.state } } : item;
  });
  if (!board) stages.sort((a, b) => STAGE_METADATA[a.stage].step.localeCompare(STAGE_METADATA[b.stage].step));
  if (board && view !== "ledger") {
    for (let index = stages.length - 1; index >= 0; index--) {
      const key = stages[index].stage;
      if (key === "swing" && swingAssigned === false || isCard(key) && scorecardBoard && !scorecardBoard.enabled.includes(key)) stages.splice(index, 1);
    }
  }
  const selected = stages.find(item => item.stage === selectedStage) ?? stages[0];
  const openDuration = (item: Stage) => {
    setDurationStage(item);
  };
  const evidenceActions = (item: Stage): TileAction[] => {
    const controls: [string, (() => void) | undefined][] = [
      ["Inputs", item.onInputClick], ["Models", item.onInfoClick], ["Prompt", item.onPromptClick],
      ["Saved output", item.onOutputClick],
      ["Duration", getIdleStageRows(item.stage, item.info, item.now).some(row => row.label === "Duration") ? () => openDuration(item) : undefined],
      ["Calculation", item.onCalculationsClick], ["Stock Flow", onStockFlowClick],
    ];
    const actions: TileAction[] = controls.flatMap(([label, onSelect]) => onSelect ? [{ label, onSelect }] : []);
    actions.push({ label: "History", href: historyHref });
    const card = item.stage;
    if (market && isCard(card)) {
      actions.push({label:"Scorecard history",href:scorecardHref(market,card)});
      if (onManageCard) actions.push({label:"Scorecard controls",onSelect:() => onManageCard(card)});
    }
    return actions;
  };
  const stageDestination = (item: Stage): StageDestination | undefined => {
    if (onOpenStage) return { onSelect: () => onOpenStage(item.stage) };
    if (!item.selectable && item.onClick) return { onSelect: item.onClick };
  };
  const final = stages.find(item => item.stage === "actionables")?.info.finalSummary;
  const tileHeader = (key: string, title: string, actions: TileAction[], info: Stage["info"], openStage: StageDestination | undefined, remove?: TileRemoval, navigation?: StageNavigation) => {
    const expanded = Boolean(expandedTiles[key]);
    return <WorkflowTileHeader tileId={key} title={title} status={<StageStatusIcon info={info} card={key} final={final} />}
      openStage={openStage} actions={actions} remove={remove} navigation={navigation} disclosure={market ? {
        expanded, controls: `${detailId}-${key}`,
        onToggle: () => setExpandedTiles(previous => ({ ...previous, [key]: !previous[key] })),
      } : undefined}/>;
  };
  if (board && view === "ledger") {
    const rebalance = stages.find(item => item.stage === "rebalance")?.info;
    const swing = stages.find(item => item.stage === "swing");
    const parameterStage = children.find(child => child.props.stage === "swing")?.props;
    const mergeInfo = active && workflowSequence != null && parameterStage?.info.workflowSequence === workflowSequence
      ? parameterStage.info : swing?.info;
    const partial = sameSequencePartial(mergeInfo, workflowSequence);
    const rejectedHoldings = partial?.rejected_holdings_receipt;
    const mergeState = mergeExecutionStatus({
      sequence: mergeInfo?.workflowSequence, displayedSequence: workflowSequence,
      revision: mergeInfo?.sourceMergeRevision ?? mergeInfo?.sourceRevision, listingCount: mergeInfo?.sourceListingCount,
      partialAdmitted: partial?.admitted, active,
      sourceFailed: Boolean(mergeInfo && (mergeInfo.sourceMergeError || getStageOutcome(mergeInfo) === "failed")),
    });
    const merged = mergeState === "completed";
    const mergeBlocked = mergeState === "failed";
    const screenerMarket = market === "zerodha" ? "india" : market === "indmoneyUs" ? "us" : undefined;
    const parametersLink = screenerMarket ? { href: screenerParametersHref(screenerMarket, workflowSequence) } : undefined;
    const lanes = [
      { title: "Sync portfolio", keys: ["sync"] },
      { title: "Screeners", keys: ["swing"] },
      { title: "Scorecards", keys: ["rebalance", "technical", "threats", "pairwise"] },
      { title: "Final Actionables", keys: ["actionables"] },
    ];
    return <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4" aria-label="Rebalance workflow">
      {lanes.map((lane, index) => {
        const tiles = lane.keys.map(key => {
          if (key === "swing" && swingAssigned === false) return null;
          if (isCard(key) && (market === "zerodha" ? scorecardBoard !== undefined && !scorecardBoard?.enabled.includes(key)
            : scorecardBoard && !scorecardBoard.enabled.includes(key))) return null;
          const item = stages.find(stage => stage.stage === key);
          if (!item) return null;
          const rows = kiteBoardRows(item, market === "zerodha" ? rebalance : item.info);
          const compact = Boolean(market) && !expandedTiles[key];
          const ai = key === "swing" || isCard(key);
          const visibleRows = !compact ? rows : ai ? compactAiTileRows(rows, item.info, isCard(key))
            : rows.filter(row => compactFields.has(row.label));
          let title = getStageTileLabel(item.stage);
          if (market === "zerodha") {
            if (item.stage === "sync") title = "Sync Kite Portfolio";
            if (item.stage !== "technical" && isCard(item.stage)) title = cardNames[item.stage];
          }
          if (market === "indmoneyUs") {
            if (item.stage === "sync") title = "Sync IndMoney Portfolio";
            if (item.stage !== "technical" && isCard(item.stage)) title = cardNames[item.stage];
          }
          const ranking = item.info.frozenFinal?.actionable_ranking as { rows?: RankedListing[] } | undefined;
          const label = evidenceLabel(item);
          const upcoming = active && (item.info.state === "idle" || item.info.state === "queued");
          const actions = evidenceActions(item);
          const remove = key === "swing" ? swingRemoval : isCard(key) ? scorecardRemoval?.(key) : undefined;
          if (item.onSyncNowClick) actions.push({ label: "Sync Now", onSelect: item.onSyncNowClick });
          const sequence = item.info.workflowSequence ?? workflowSequence;
          const navigation = market && isCard(key)
            ? { kind: "ai-scorecard" as const, href: scorecardHref(market, key, sequence) }
            : market && key === "swing"
              ? { kind: "ai-screener" as const, href: "/console/" + (market === "zerodha" ? "zerodha" : "indmoney-us") +
                "/swing-trade" + (sequence ? "?sequence=" + sequence : "") } : undefined;
          return <div key={key} className="mb-3">
            <article className={`rounded-lg p-3 ${stageTileBorder(item.info, "border border-slate-200")} ${getStageLedgerTone(item.info)}`}>
              {tileHeader(key, title, actions, item.info, stageDestination(item), remove, navigation)}
              <div id={`${detailId}-${key}`}>
                {item.stage === "actionables" && item.info.partialNotice && <p className="mt-2 text-xs">{item.info.partialNotice}</p>}
                {!upcoming && <>{label && (!ai || !compact) && <p className="text-xs">{label}</p>}
                  <dl className="mt-2 text-xs">{visibleRows.map(row => <div key={row.label} className="flex justify-between gap-2">
                    <dt>{row.label}</dt><dd>{["LLMs Used", "Model batches"].includes(row.label) && market ? <button type="button"
                      data-auto-rebalance-llm-metric="true" data-workflow-stage={item.stage}
                      data-workflow-portfolio={market === "zerodha" ? "india" : "indmoney_us"}
                      data-workflow-total={item.info.totalLlms ?? undefined} data-workflow-run-id={item.info.activeRunId ?? item.info.lastRunId ?? undefined}
                      data-workflow-job-id={item.info.jobId ?? undefined} data-workflow-sequence={item.info.workflowSequence ?? undefined}
                      data-workflow-passed={item.info.passedLlms ?? undefined} data-workflow-partial={item.info.partialLlms ?? undefined}
                      data-workflow-failed={item.info.failedLlms ?? undefined} className="text-indigo-700 underline">{row.value}</button> : row.value}{row.label === "Cost incurred" && row.value.endsWith("still running") && <span aria-hidden="true" className="ml-1 inline-block size-3 animate-spin rounded-full border border-current border-r-transparent" />}{row.detail && <StageErrorDetails stageLabel={title} info={item.info} row={row} />}</dd>
                  </div>)}</dl></>}
                {!compact && !rows.some(row => row.label === "Recorded execution") && <dl className="mt-1 text-xs">
                  <div className="flex justify-between gap-2"><dt>Stage status</dt><dd>{item.info.runStatus ?? item.info.state}</dd></div>
                  {item.info.workflowSequence != null && <div className="flex justify-between gap-2"><dt>Workflow run</dt><dd>#{item.info.workflowSequence}</dd></div>}
                </dl>}
                {!compact && item.stage === "actionables" && ranking?.rows && <details className="mt-2 text-xs">
                  <summary>Final scores · {ranking.rows.length} stocks</summary>
                  <SortableDataTable className="my-2 w-full text-left"><thead><tr><th>Listing</th><th>Pairwise</th><th>Threat</th><th>Final /100</th></tr></thead>
                    <tbody>{ranking.rows.map(row => <tr key={row.listing}><th>{row.listing}</th><td>{row.pairwise?.toFixed(1) ?? "—"}</td>
                      <td>{row.stock_threat?.toFixed(1) ?? "—"}</td><td>{row.score?.toFixed(2) ?? "—"}</td></tr>)}</tbody></SortableDataTable>
                </details>}
                {!compact && item.info.portfolioThreat && <p className="mt-2 text-sm">Portfolio Threat · {item.info.portfolioThreat}</p>}
              </div>
            </article>
            {item.onPlaceOrderClick && (item.onPlaceOrderV2Click ? <div className="flex flex-wrap items-center justify-center gap-2">
              <WorkflowBasketButton ready={basketReady} unavailable={item.placeOrderUnavailable} onClick={item.onPlaceOrderClick}>{item.placeOrderLabel ?? "Place Order"}</WorkflowBasketButton>
              <WorkflowBasketButton ready={basketReady} unavailable={item.placeOrderUnavailable} onClick={item.onPlaceOrderV2Click}>View Final Basket 2</WorkflowBasketButton>
            </div> : <WorkflowBasketButton ready={basketReady} unavailable={item.placeOrderUnavailable} onClick={item.onPlaceOrderClick}>{item.placeOrderLabel ?? "Place Order"}</WorkflowBasketButton>)}
          </div>;
        });
        return <section key={lane.title} className="flex min-w-0 flex-col items-stretch rounded-xl border border-slate-200 bg-white p-3">
          <h3 className="mb-3 font-semibold">{index + 1} · {lane.title === "Scorecards" && market ? <Link className="text-indigo-800 underline-offset-4 hover:underline" href={scorecardHref(market)}>Scorecards</Link> : lane.title}</h3>
          {lane.title === "Screeners" && market ? <WorkflowTileGroup title="AI based Screeners" ids={swing && swingAssigned !== false ? ["swing"] : []}>{tiles}</WorkflowTileGroup>
            : lane.title === "Scorecards" && renderScorecards ? renderScorecards(tiles) : tiles}
          {lane.title === "Screeners" && swing && mergeInfo && <>
            {screenerMarket && <ScreenerLane strategy="og" groupLabel="Rule based Screeners" market={screenerMarket} sequence={workflowSequence}
              active={active || swing.info.state === "running"}
              waitingState={stages.some(stage => stage.stage === "sync" && stage.info.state === "running")
                ? swing.info.state === "queued" ? "queued" : "idle" : undefined}/>}
            <div className={`mt-4 rounded-lg border-t-2 p-3 text-sm ${mergeState === "idle" ? "border-indigo-300 bg-indigo-50" : getStageClasses(mergeState)}`}>
              <p className={`mb-1 text-xs font-semibold ${merged ? "text-emerald-800" : mergeBlocked ? "text-red-800" : "text-indigo-700"}`}>Stage 2 output</p>
              {tileHeader("merge", "Merge contenders", [...(onManageSource ? [{label:"Manage Stage 2 inputs",onSelect:onManageSource}] : []), ...(parametersLink ? [{label:"Get Technical and Fundamental parameters", ...parametersLink}] : []), { label: "Stock Flow", onSelect: onStockFlowClick }, { label: "History", href: historyHref }], { state: mergeState }, onManageSource ? { onSelect: onManageSource } : undefined)}
              <div id={`${detailId}-merge`}>
                {partial && <p className="my-2 inline-flex rounded-md border border-amber-400 bg-amber-50 px-2 py-1 text-xs font-semibold text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">Partial source coverage · {partial.successful}/{partial.selected} sources usable · PARTIAL / ANALYSIS-ONLY</p>}
                <p>{partial && merged ? `${partial.admitted} verified listings · ${partial.successful}/${partial.selected} sources usable · ${partial.failed} failed · ${partial.missing ?? 0} missing · ${partial.cancelled ?? 0} cancelled · 0 executable orders` : mergeBlocked ? (mergeInfo.sourceMergeError || "Merge blocked: no valid same-run roster") : merged ? mergeSummary(mergeInfo, true, Boolean(expandedTiles.merge)) : "Waiting for a verified same-run merge"}</p>
                {partial && <>
                  <p className="mt-2 text-xs">{partial.holdings_available === false ? "Holdings unavailable · " + partial.contenders + " verified candidate listings" : partial.holdings + " held listings · " + partial.contenders + " additional contenders"}</p><p className="text-xs">Holdings capture: {partial.snapshot_at ? formatCompactStageTime(partial.snapshot_at) + " IST" : "Not available"} · Age at sync: {partial.snapshot_age_at_sync_seconds != null && partial.snapshot_age_at_sync_seconds >= 0 ? Math.floor(partial.snapshot_age_at_sync_seconds / 3600) + "h " + Math.floor(partial.snapshot_age_at_sync_seconds % 3600 / 60) + "m" : "Not available"}{partial.snapshot_provenance ? " · " + partial.snapshot_provenance : ""}</p>
                  {rejectedHoldings && <p className="mt-2 text-xs">
                    Rejected holdings snapshot #{rejectedHoldings.snapshot_id} · {formatCompactStageTime(rejectedHoldings.snapshot_at)} IST ·{" "}
                    {rejectedHoldings.identity_coverage
                      ? `${rejectedHoldings.identity_coverage.holdings_resolved}/${rejectedHoldings.expected} holding identities resolved`
                      : `${rejectedHoldings.expected} holdings expected · verified count unavailable`}
                  </p>}
                  <details className="mt-2 text-xs"><summary>Same-run source coverage and exclusions ({partial.exclusions})</summary><ul>{Object.entries(partial.sources).map(([key, source]) => <li key={key}>{key}: {source.status} · {source.count == null ? "not available" : source.count} rows{source.admitted_listings != null ? " · " + source.admitted_listings + " admitted" : ""}{source.finished_at || source.last_run_at ? " · receipt " + formatCompactStageTime(source.finished_at ?? source.last_run_at!) + " IST" : ""}{source.market_as_of ? " · data " + source.market_as_of : ""}{source.error ? " · " + source.error : ""}</li>)}</ul></details>
                </>}
                {!partial && recoverPartial && <button type="button" disabled={partialRecovering} className={control+" mt-2"} onClick={async () => {setPartialRecovering(true);setPartialError(null);try {await recoverPartial();} catch (error) {setPartialError(error instanceof Error ? error.message : "Partial recovery unavailable");} finally {setPartialRecovering(false);}}}>{partialRecovering ? "Checking saved sources…" : "Recover saved sources (analysis only)"}</button>}
                {partial && resumePartialThreat && (mergeInfo?.sourceMergeRevision ?? mergeInfo?.sourceRevision) != null && <button type="button" disabled={partialRecovering} className={control+" mt-2"} onClick={async () => {
                  const revision = (mergeInfo.sourceMergeRevision ?? mergeInfo.sourceRevision)!;
                  setPartialRecovering(true); setPartialError(null); setNativeReceipt(null);
                  try { const text = await resumePartialThreat(revision); setNativeReceipt({sequence:workflowSequence,revision,text}); }
                  catch (error) { setPartialError(error instanceof Error ? error.message : "Native saved receipt unavailable"); }
                  finally { setPartialRecovering(false); }
                }}>{partialRecovering ? "Checking native receipt…" : "Resume missing native Threat receipt (analysis only)"}</button>}
                {nativeReceipt && nativeReceipt.sequence === workflowSequence && nativeReceipt.revision === (mergeInfo?.sourceMergeRevision ?? mergeInfo?.sourceRevision) && <p role="status" className="mt-2 text-xs">{nativeReceipt.text}</p>}
                {partialError && <p role="alert" className="mt-2 text-xs text-red-700">{partialError}</p>}
                {expandedTiles.merge && <p className="text-xs">Swing listings · {mergeInfo.recommendedStocks ?? "Not available"}</p>}
              </div>
            </div>
            {parametersLink && parameterStage && <RunParametersTile info={parameterStage.info} sequence={workflowSequence} now={parameterStage.now} destination={parametersLink} />}
            {screenerMarket && <div className="mt-auto pt-3"><AddScreenerLink strategy="og" market={screenerMarket}/></div>}
          </>}
          {lane.title === "Scorecards" && screenerMarket && <div className="mt-1 border-t border-slate-200 pt-3">
            <NativeThreatStage market={screenerMarket} sequence={workflowSequence} />
          </div>}
          {lane.title === "Scorecards" && market && <Link href={market === "zerodha" ? libraryPath : usLibraryPath} className={control+" self-start"}>Add Scorecard</Link>}
        </section>;
      })}
      <StageDurationBreakdownDialog open={Boolean(durationStage)} stageLabel={durationStage ? STAGE_METADATA[durationStage.stage].idle : ""} info={durationStage?.info ?? { state: "idle" }} now={durationStage?.now ?? 0} onClose={() => setDurationStage(null)} />
    </div>;
  }
  const rowValue = (item: Stage, label: string, fallback = "—") => getIdleStageRows(item.stage, item.info, item.now).find(row => row.label === label)?.value ?? fallback;
  const syncedStockCount = market === "zerodha" ? stages.find(item => item.stage === "sync")?.info.portfolioStockCount : undefined;
  return <div className="mt-4 min-w-0 space-y-3 text-sm text-slate-600">
    {view === "ledger" ? <div role="region" aria-label="Saved stage ledger, scroll for all columns" tabIndex={0} className="overflow-x-auto rounded-xl border border-indigo-100 bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600">
      <SortableDataTable className="w-full min-w-[790px] border-collapse text-left text-sm">
        <caption className="sr-only">Saved workflow stages. Select a stage to inspect its evidence; execution controls are separate.</caption>
        <thead className="bg-slate-100 text-xs text-slate-700"><tr>{["Stage", "Evidence time", "Completion / inputs", "Stocks", "Duration", "Error"].map(label => <th key={label} scope="col" className="px-3 py-2 font-semibold">{label}</th>)}</tr></thead>
        <tbody>{stages.map(item => {
          const label = evidenceLabel(item);
          const upcoming = active && (item.info.state === "idle" || item.info.state === "queued");
          const rows = getIdleStageRows(item.stage, item.info, item.now);
          const error = rows.find(row => row.label === "Error");
          const time = rows[0].value;
          const inspecting = selected.stage === item.stage;
          const usesSyncStockCount = market === "zerodha" && item.stage === "sync";
          const stockCell = usesSyncStockCount ? String(syncedStockCount ?? "n/a")
            : rowValue(item, "Stocks with action signals", rowValue(item, "Stocks recommended"));
          return <tr key={item.stage} className={`border-t border-slate-200 align-top ${getStageLedgerTone(item.info)}`}>
            <th scope="row" className={`px-3 py-2 font-normal ${inspecting ? "bg-blue-100 shadow-[inset_3px_0_0_var(--color-blue-600)] dark:bg-blue-950/65" : ""}`}>
              <div className="flex items-start gap-2">
                {item.selectable ? <input type="checkbox" checked={Boolean(item.selected)} onChange={item.onClick} aria-label={`Select ${getStageTileLabel(item.stage)} for the next run`} className="mt-2 size-4 accent-indigo-700" /> : null}
                <button type="button" className="rounded text-left font-semibold text-slate-900 hover:text-indigo-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600" aria-pressed={inspecting} aria-controls={detailId} onClick={() => setSelectedStage(item.stage)}>
                  {STAGE_METADATA[item.stage].step} {getStageTileLabel(item.stage)}
                  <StageStatusIcon info={item.info} card={item.stage} final={final} />
                  {label && <span className="mt-0.5 block text-xs font-normal text-slate-600">{label}</span>}
                </button>
              </div>
            </th>
            <td className="px-3 py-2 whitespace-nowrap">{upcoming ? null : time}</td>
            <td className="max-w-56 px-3 py-2">{!upcoming && <>{market && ["threats", "swing", "rebalance", "technical", "pairwise"].includes(item.stage) ? <button type="button" data-auto-rebalance-llm-metric="true" data-workflow-stage={item.stage} data-workflow-portfolio={market === "zerodha" ? "india" : "indmoney_us"} data-workflow-total={item.info.totalLlms ?? undefined}
              data-workflow-run-id={item.info.activeRunId ?? item.info.lastRunId ?? undefined}
              data-workflow-job-id={item.info.jobId ?? undefined}
              data-workflow-sequence={item.info.workflowSequence ?? undefined}
              data-workflow-passed={item.info.passedLlms ?? undefined}
              data-workflow-failed={item.info.failedLlms ?? undefined}
              data-workflow-partial={item.info.partialLlms ?? undefined}
              aria-label={`Open ${STAGE_METADATA[item.stage].idle} LLM details`} aria-haspopup="dialog" className="rounded text-indigo-700 underline decoration-dotted underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600">{rowValue(item, item.stage === "pairwise" ? "Model batches" : "LLMs Used")}</button> : rowValue(item, "LLMs Used", item.stage === "actionables" ? `Rebalance inputs ${rowValue(item, "Rebalance inputs")}` : "—")}{rows.some(row => row.label === "Cost incurred") ? <span className="mt-1 block text-xs text-slate-500">Cost incurred: {rowValue(item, "Cost incurred")}</span> : null}</>}</td>
            <td className="px-3 py-2" title={usesSyncStockCount ? "Holdings count from the latest saved Zerodha portfolio snapshot" : undefined}>{upcoming ? null : stockCell}</td>
            <td className="px-3 py-2 whitespace-nowrap">{upcoming ? null : rows.some(row => row.label === "Duration") ? <button type="button" aria-haspopup="dialog" aria-label={`Show duration breakdown for ${STAGE_METADATA[item.stage].idle}`} className="rounded text-indigo-700 underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600" onClick={() => openDuration(item)}>{rowValue(item, "Duration")}</button> : "—"}</td>
            <td className={`max-w-44 px-3 py-2 ${error?.detail ? "text-amber-900" : ""}`}>{upcoming ? null : error?.value}{!upcoming && error?.detail ? <StageErrorDetails stageLabel={STAGE_METADATA[item.stage].idle} info={item.info} row={error} /> : null}</td>
          </tr>;
        })}</tbody>
      </SortableDataTable>
    </div> : null}
    {view !== "execution" ? <section id={detailId} aria-label="Saved evidence and configuration" className="rounded-xl border border-indigo-100 bg-white p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold text-slate-900">Saved evidence and configuration · {getStageTileLabel(selected.stage)}</h3>
        {view === "evidence" ? <label className="text-xs">Stage <select aria-label="Stage" value={selected.stage} onChange={event => setSelectedStage(event.target.value)} className="ml-2 rounded border border-indigo-200 bg-white p-2 text-sm text-slate-900">{stages.map(item => <option key={item.stage} value={item.stage}>{STAGE_METADATA[item.stage].step} {getStageTileLabel(item.stage)}</option>)}</select></label> : null}
      </div>
      {selected.stage !== "sync" && <p className="mt-1 text-xs">{STAGE_METADATA[selected.stage].tileDescription}</p>}
      <ul aria-label="Evidence sources" className="mt-1 text-xs">
        {(selected.info.evidence?.references ?? [
          selected.info.activeRunId || selected.info.lastRunId ? `Run #${selected.info.activeRunId || selected.info.lastRunId}` : null,
          selected.info.jobId ? `Job #${selected.info.jobId}` : null,
        ].filter((value): value is string => Boolean(value))).map((reference, index) => <li key={index}>{reference}</li>)}
      </ul>
      <div className="mt-3 flex flex-wrap gap-1">{stageMenuActions(evidenceActions(selected), stageDestination(selected)).map(action => "href" in action
        ? <Link key={action.label} className={control} href={action.href}>{action.label}</Link>
        : <button key={action.label} type="button" className={control} onClick={action.onSelect}>{action.label}</button>)}</div>
    </section> : null}
    <section aria-label="Sync and order controls" className="rounded-xl border border-slate-300 bg-slate-50 p-3">
      <h3 className="font-semibold text-slate-900">Run and order controls</h3>
      <p className="mt-1 text-xs">Next run: {stages.some(item => item.selectable) ? stages.filter(item => item.selected).map(item => getStageTileLabel(item.stage)).join(", ") || "No stages selected" : "Use the Run controls above"}.</p>
      {view === "execution" && stages.some(item => item.selectable) ? <fieldset className="mt-2 flex flex-wrap gap-3">
        <legend className="mb-1 text-xs font-semibold">Run specific Stages</legend>
        {stages.map(item => <label key={item.stage} className="inline-flex items-center gap-2 text-xs"><input type="checkbox" disabled={!item.selectable} checked={Boolean(item.selected)} onChange={item.onClick} className="size-4 accent-indigo-700" />{getStageTileLabel(item.stage)}</label>)}
      </fieldset> : null}
      <div className="mt-3 flex flex-wrap gap-2">{stages.map(item => <span key={item.stage}>
        {item.onSyncNowClick ? <button type="button" className={control} onClick={item.onSyncNowClick}>Sync Now</button> : null}
        {item.onPlaceOrderClick ? <button type="button" disabled={Boolean(item.placeOrderUnavailable)} title={item.placeOrderUnavailable} className="inline-flex min-h-9 items-center rounded-lg border border-indigo-700 bg-indigo-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600 focus-visible:ring-offset-2 disabled:opacity-50" onClick={item.onPlaceOrderClick}>{item.placeOrderLabel ?? "Place Order"}</button> : null}
        {item.onPlaceOrderV2Click ? <button type="button" disabled={Boolean(item.placeOrderUnavailable)} title={item.placeOrderUnavailable} className="ml-2 inline-flex min-h-9 items-center rounded-lg border border-indigo-700 px-3 py-1.5 text-sm font-medium text-indigo-700 hover:bg-indigo-50 focus-visible:ring-2 focus-visible:ring-indigo-600 disabled:opacity-50" onClick={item.onPlaceOrderV2Click}>View Final Basket 2</button> : null}
      </span>)}</div>
    </section>
    <StageDurationBreakdownDialog open={Boolean(durationStage)} stageLabel={durationStage ? STAGE_METADATA[durationStage.stage].idle : ""} info={durationStage?.info ?? { state: "idle" }} now={durationStage?.now ?? 0} onClose={() => setDurationStage(null)} />
  </div>;
}
