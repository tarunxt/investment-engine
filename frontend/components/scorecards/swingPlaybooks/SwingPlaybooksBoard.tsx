"use client";

import { useState, useSyncExternalStore, type ComponentProps, type ReactNode } from "react";
import { WorkflowDetailTile } from "@/components/shared/WorkflowDetailTile";
import { basketV2Enabled, type BasketPresentation } from "@/components/BasketV2Presentation";
import { WorkflowBasketButton } from "@/components/shared/WorkflowBasketButton";
import { getStageLedgerTone, stageTileBorder, StageStatusIcon, type StageInfo } from "@/components/shared/WorkflowStageTile";
import type { TileAction } from "@/components/shared/WorkflowTileMenu";
import { Status, scorecardButton } from "@/components/scorecards/ScorecardPresentation";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import {
  SwingPlaybooksBasketDialog, type SwingPlaybooksBasketRun,
} from "@/app/console/dashboard/_components/RebalanceWorkflowSections";
import { capFields, horizon, scorecardName, screens, value, type Run, type Stage } from "./model";
import { detailSections, sectionName, SwingPlaybooksDetails, time, type Selection } from "./SwingPlaybooksDetails";
import { swingStageProgress } from "./stageProgress";
import { useSwingPlaybooks } from "./useSwingPlaybooks";

const portfolio = "Portfolio & Risk";
const evidence = "AI Evidence Review";
const final = "Final Actionables";
const panels = ["1 · Portfolio", "2 · Screeners", "3 · Scorecards", "4 · Final Actionables"];
const shell = "min-w-0 space-y-2 rounded-xl border border-slate-200 bg-white p-2.5";
const money = (amount?: number | null) => amount == null ? "—" : "₹" + amount.toLocaleString("en-IN", { maximumFractionDigits: 2 });

function basketRun(run: Run | null): SwingPlaybooksBasketRun {
  const result = run?.result;
  const portfolio = result?.portfolio;
  const budget = portfolio?.riskBudget;
  const holdings = new Map(portfolio?.holdings.map(holding => [holding.market + ":" + holding.instrument, holding]));
  const orders = new Map(result?.basket.orders.map(order => [order.listing, order]));
  const quotedPortfolio = [...holdings.values()].map(holding => holding.marketValue);
  const cash = portfolio?.availableCash ?? null;
  const portfolioValue = portfolio && quotedPortfolio.every(amount => amount != null)
    ? quotedPortfolio.reduce<number>((total, amount) => total + (amount ?? 0), 0)
    : null;
  const assets = portfolioValue != null && cash != null ? portfolioValue + cash : null;
  let rank = 0;
  return {
    id: run ? "swing:" + run.id : "swing:unsaved",
    capturedAt: result?.basket.lastUpdated ?? run?.updatedAt ?? "",
    riskAppetite: "Saved risk limits",
    holdingHorizon: run?.settings.horizon ?? horizon,
    availableCash: cash,
    portfolioValue,
    snapshotAt: portfolio?.asOf,
    limits: { cashReserve: budget?.cashFloor, maxTradeRisk: budget?.maxTradeRisk, maxPortfolioRisk: budget?.maxTotalRisk },
    submissionBlocker: result?.basket.reason ?? (run ? "This run has no saved basket yet." : "Run Swing Playbooks to generate a saved basket."),
    rows: (result?.actionables ?? []).map(row => {
      const order = orders.get(row.listing);
      const holding = holdings.get(row.listing);
      const currentUnits = holding?.quantity ?? (portfolio?.status === "Synced" ? 0 : null);
      const currentValue = holding ? holding.marketValue : (portfolio?.status === "Synced" ? 0 : null);
      return {
        listing: row.listing, symbol: row.symbol, exchange: row.market, name: row.name,
        playbook: row.strategy, score: row.score, rank: row.score == null ? null : ++rank,
        status: row.setupStatus, action: row.action, reason: row.reason, evidenceStatus: row.evidenceOutcome,
        currentUnits, currentValue,
        price: row.nextPrice, quoteAt: row.quoteSource?.asOf, quoteSource: row.quoteSource?.source,
        entryQuality: row.entry, setup: row.setup, quality: row.quality, stop: row.stop, risk: row.risk,
        targetUnits: currentUnits == null ? null : currentUnits + (order?.quantity ?? 0),
        targetWeight: assets && currentValue != null ? (currentValue + (order ? row.cost ?? 0 : 0)) / assets * 100 : null,
        draft: order ? { units: order.quantity, price: order.price, amount: row.cost ?? order.quantity * order.price, side: order.transactionType } : null,
      };
    }),
  };
}

function Metrics({ rows }: { rows: [string, ReactNode][] }) {
  return <dl className="mt-2 space-y-1">
    {rows.map(([label, metric]) => <div key={label} className="flex justify-between gap-3">
      <dt className="text-slate-600">{label}</dt>
      <dd className="text-right font-medium tabular-nums">{metric}</dd>
    </div>)}
  </dl>;
}

function SwingStageTile({ info, ...props }: Omit<ComponentProps<typeof WorkflowDetailTile>, "className" | "status"> & { info: StageInfo }) {
  return <WorkflowDetailTile {...props} status={<StageStatusIcon info={info} />}
    className={`rounded-lg p-3 text-sm ${stageTileBorder(info, "border border-slate-200")} ${getStageLedgerTone(info)}`} />;
}

function SwingPlaybooksForOwner({ owner }: { owner: WorkflowOwner }) {
  const api = useSwingPlaybooks(owner);
  const { board, active, sending } = api;
  const run = board?.latestRun ?? null;
  const result = sending ? undefined : run?.result;
  const progress = swingStageProgress(run, sending);
  const { summary } = progress;
  const [view, setView] = useState<Selection | null>(null);
  const [basket, setBasket] = useState<SwingPlaybooksBasketRun | null>(null);
  const [basketPresentation, setBasketPresentation] = useState<BasketPresentation>("v1");
  const busy = active || sending;
  const runStatus = sending ? "queued" : run?.status;
  const commonDetails = [["Decision cutoff", time(run?.cutoff)], ["Saved run", run ? "#" + run.id : "—"]] satisfies [string, ReactNode][];

  function menu(stage: Stage): TileAction[] {
    const openStage = { label: "Open Stage", onSelect: () => setView({ stage, section: "output" }), disabled: !board };
    const sections = detailSections(stage).map(section => ({
      label: stage === portfolio && section === "output" ? "Saved output" : stage === final && section === "output" ? "Saved output" : sectionName(section),
      onSelect: () => setView({ stage, section }), disabled: !board,
    }));
    return stage === portfolio || stage === final ? [...sections, openStage] : [openStage, ...sections];
  }

  return <section id="swing-playbooks" aria-labelledby="swing-playbooks-title" className="my-4 scroll-mt-16 rounded-2xl border border-slate-200 bg-slate-50 p-3 md:p-4">
    <header className="mb-3 flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="swing-playbooks-title" className="text-lg font-semibold text-slate-950">Swing Playbooks Strategy</h2>
        <span className="text-sm text-slate-600">{horizon}</span>
        {runStatus === "completed" && progress.final.partialNotice
          ? <span className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-semibold text-amber-950">Completed · data incomplete</span>
          : runStatus && <Status value={runStatus} />}
      </div>
      <button type="button" className={scorecardButton} disabled={!board || busy} onClick={() => void api.run()}>
        {busy ? "Swing Playbooks running…" : "Run Swing Playbooks"}
      </button>
    </header>
    {api.error && <p role="alert" className="mb-3 rounded-lg bg-rose-50 p-2 text-sm text-rose-900">
      {api.error} <button type="button" onClick={() => void api.refresh()} className="ml-2 underline">Retry</button>
    </p>}
    {run?.error && <p role="alert" className="mb-3 rounded-lg bg-rose-50 p-2 text-sm text-rose-900">{run.error}</p>}
    <div className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
      <div className={shell}>
        <h3 className="text-sm font-semibold">{panels[0]}</h3>
        <SwingStageTile info={progress.portfolio} title={portfolio} actions={menu(portfolio)}
          summary={<Metrics rows={[["Holdings", value(summary?.holdings)], ["Risk settings", board?.settings.riskBudget ? "Saved" : "Required"]]} />}
          details={<Metrics rows={[
            ["Snapshot", time(result?.portfolio.asOf)], ["Available cash", money(result?.portfolio.availableCash)],
            ["Portfolio gate", result?.portfolio.status ?? "—"],
            ...capFields.map(([key, label]): [string, ReactNode] => [label, money(result?.portfolio.riskBudget?.[key])]),
            ...commonDetails,
          ]} />} />
      </div>
      <div className={shell}>
        <h3 className="text-sm font-semibold">{panels[1]}</h3>
        {(progress.fresh != null || Boolean(summary?.needsData)) && <p className="text-xs text-slate-700">
          {[
            progress.fresh != null && `${progress.fresh} CSV candidates imported`,
            Boolean(summary?.needsData) && `${summary?.needsData} listings need data`,
          ].filter(Boolean).join(" · ")}
        </p>}
        {screens.map(stage => {
          const scan = result?.screeners[stage];
          return <SwingStageTile key={stage} info={progress.screen(stage)} title={stage} actions={menu(stage)}
            summary={<Metrics rows={[["Matched setups", value(scan?.candidates.length)], ["Data ready", value(scan?.dataReady)]]} />}
            details={<Metrics rows={[
              ["Matched setups needing data", value(scan?.needsData)], ["Unique routed listings", value(summary?.uniqueListings)], ...commonDetails,
            ]} />} />;
        })}
      </div>
      <div className={shell}>
        <h3 className="text-sm font-semibold">{panels[2]}</h3>
        <SwingStageTile info={progress.rank} title={scorecardName} actions={menu(scorecardName)}
          summary={<Metrics rows={[["Weight", "100%"], ["Scored", value(summary?.scored)]]} />}
          details={<Metrics rows={[["Needs data", value(summary?.needsData)], ["Shortlisted", value(summary?.shortlist)], ...commonDetails]} />} />
        <SwingStageTile info={progress.evidence} title={evidence} actions={menu(evidence)}
          summary={<Metrics rows={[["Rank weight", "0%"], progress.evidenceNote
            ? ["Review status", progress.evidenceNote] : ["Reviewed", value(summary?.reviewed)]]} />}
          details={<Metrics rows={[
            ["Role", "Draft eligibility"], ["Material risks", value(summary?.materialRisks)], ["Shortlisted", value(summary?.shortlist)], ...commonDetails,
          ]} />} />
      </div>
      <div className={shell}>
        <h3 className="text-sm font-semibold">{panels[3]}</h3>
        <SwingStageTile info={progress.final} title={final} actions={menu(final)}
          summary={<Metrics rows={[["Buy drafts", value(summary?.buyNew)], ["Wait / review", summary ? summary.wait + " / " + summary.review : "—"]]} />}
          details={<Metrics rows={[
            ["Allocated cash", money(summary?.allocatedCash)], ["Total risk", money(summary?.totalRisk)],
            ["Basket", result?.basket.status ?? "No saved output"], ...commonDetails,
          ]} />}
        />
        <div className="flex flex-wrap gap-2">
          <WorkflowBasketButton ready={Boolean(summary?.buyNew)} onClick={() => { setBasketPresentation("v1"); setBasket(basketRun(run)); }}>View Final Basket</WorkflowBasketButton>
          {basketV2Enabled && <WorkflowBasketButton ready={Boolean(summary?.buyNew)} onClick={() => { setBasketPresentation("v2"); setBasket(basketRun(run)); }}>View Final Basket 2</WorkflowBasketButton>}
        </div>
      </div>
    </div>
    {view && board && <SwingPlaybooksDetails view={view} onView={setView} onClose={() => setView(null)} board={board}
      run={run} loading={busy} refresh={api.refresh} start={api.run} history={api.history} getRun={api.getRun}
      save={api.save} syncPortfolio={api.syncPortfolio} />}
    {basket && <SwingPlaybooksBasketDialog open run={basket} initialPresentation={basketPresentation} onClose={() => setBasket(null)} />}
  </section>;
}

export function SwingPlaybooksBoard({ userId }: { userId: number }) {
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  return owner?.id === userId ? <SwingPlaybooksForOwner key={owner.generation} owner={owner} /> : null;
}
