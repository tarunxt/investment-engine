"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import DashboardDetailDialog from "@/app/console/dashboard/_components/DashboardDetailDialog";
import { WorkflowBasketButton } from "@/components/shared/WorkflowBasketButton";
import { getStageLedgerTone, StageStatusIcon, type StageInfo } from "@/components/shared/WorkflowStageTile";
import { WorkflowTileHeader, type TileAction } from "@/components/shared/WorkflowTileMenu";
import { formatCompactStageTime } from "@/lib/datetime";
import { boardApi, isCsvScorecard } from "@/lib/scorecardBoard";
import { isUsOgScreener, screenerApi, type Library } from "@/lib/screenerLibrary";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { apiService } from "@/services/api";
import { newStrategyName, type StrategyTemplate, type TemplateChoice, type TemplateStage } from "./zerodhaStrategyPreferences";

export type ZerodhaTemplateSync = {
  latest: { captured_at: string; holdings_count: number } | null;
  running: boolean;
  error: string | null;
  action: TileAction;
};

const laneClass = "min-w-0 space-y-2 rounded-xl border border-slate-200 bg-white p-3";
const tileClass = "rounded-lg border border-slate-200 p-3 text-sm";
const buttonClass = "rounded-lg border border-indigo-200 px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50 focus-visible:ring-2 focus-visible:ring-indigo-600";
const labels = { screeners: "Add Screeners", scorecards: "Add Scorecards" };
const empty = { state: "idle" } as const;

function CatalogChoices({ owner, market, stage, selected, onSelect }: {
  owner: WorkflowOwner;
  market: "india" | "us";
  stage: TemplateStage;
  selected: TemplateChoice[];
  onSelect: (choice: TemplateChoice, checked: boolean) => void;
}) {
  const [result, setResult] = useState<{ choices: TemplateChoice[] } | { failed: true } | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const client = workflowOwnedApi(apiService, owner);
    let current = true;
    const load = stage === "screeners"
      ? client.get<Library>(screenerApi(market)).then(library => library.screeners.filter(card => market === "india" || isUsOgScreener(card.id)))
      : boardApi(client, market === "india" ? "india" : "indmoney_us").read()
        .then(board => [...board.catalog, ...board.custom].filter(card => market === "india" || isCsvScorecard(card.id)));
    load.then(choices => { if (current) setResult({ choices }); })
      .catch(() => { if (current) setResult({ failed: true }); });
    return () => { current = false; };
  }, [owner, market, retry, stage]);

  if (!result) return <p role="status" className="text-sm">Loading {stage}…</p>;
  if ("failed" in result) return <p role="alert" className="text-sm text-rose-800">Couldn’t load {stage}.{" "}
    <button type="button" className="underline" onClick={() => { setResult(null); setRetry(value => value + 1); }}>Retry</button>
  </p>;
  if (!result.choices.length) return <p className="text-sm">Your library has no {stage} available.</p>;
  return <div className="mb-4 grid gap-1" role="group" aria-label={`Available ${stage}`}>
    {result.choices.map(choice => <label key={choice.id} className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-2 text-sm hover:bg-indigo-50">
      <input type="checkbox" className="size-4 shrink-0 accent-indigo-700" checked={selected.some(item => item.id === choice.id)}
        onChange={event => onSelect(choice, event.target.checked)} />
      {choice.name}
    </label>)}
  </div>;
}

export function PortfolioStrategyTemplate({ template, userId, market, sync, onSelect }: {
  template: StrategyTemplate;
  userId: number;
  market: "india" | "us";
  sync: ZerodhaTemplateSync;
  onSelect: (stage: TemplateStage, choice: TemplateChoice, checked: boolean) => void;
}) {
  const [dialog, setDialog] = useState<{ kind: TemplateStage | "basket"; trigger: HTMLElement | null } | null>(null);
  const kind = dialog?.kind;
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const section = useRef<HTMLElement | null>(null);
  const syncInfo: StageInfo = { state: sync.running ? "running" : sync.error ? "failed" : sync.latest ? "completed" : "idle" };
  const open = (kind: TemplateStage | "basket") => {
    setDialog({ kind, trigger: document.activeElement instanceof HTMLElement ? document.activeElement : null });
  };

  useEffect(() => {
    if (window.location.hash === `#${template.id}`) section.current?.scrollIntoView({ block: "start" });
  }, [template.id]);

  return <section ref={section} id={template.id} aria-labelledby={`${template.id}-title`}
    className="my-4 scroll-mt-16 rounded-2xl border border-slate-200 bg-slate-50 p-3 md:p-4">
    <h2 id={`${template.id}-title`} className="mb-3 text-lg font-semibold text-slate-950">{newStrategyName}</h2>
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <section className={laneClass}>
        <h3 className="font-semibold">1 · Sync portfolio</h3>
        <article className={`${tileClass} ${getStageLedgerTone(syncInfo)}`}>
          <WorkflowTileHeader title={market === "us" ? "Sync IndMoney Portfolio" : "Sync Kite Portfolio"} status={!sync.error && <StageStatusIcon info={syncInfo} />}
            openStage={{ href: "#broker-portfolio" }} actions={[sync.action]} />
          <dl className="mt-2 text-xs">
            <div className="flex justify-between gap-2"><dt>Latest sync</dt><dd>{sync.latest ? formatCompactStageTime(sync.latest.captured_at) : "—"}</dd></div>
            <div className="flex justify-between gap-2"><dt>Stocks synced</dt><dd>{sync.latest?.holdings_count ?? "—"}</dd></div>
          </dl>
          {sync.error && <p role="alert" className="mt-2 text-xs text-rose-800">{sync.error}</p>}
        </article>
      </section>
      {(["screeners", "scorecards"] as const).map((stage, index) => <section key={stage} className={laneClass}>
        <h3 className="font-semibold capitalize">{index + 2} · {stage}</h3>
        {template[stage].map(choice => <article key={choice.id} className={`${tileClass} ${getStageLedgerTone(empty)}`}>
          <WorkflowTileHeader title={choice.name} remove={{ onSelect: () => onSelect(stage, choice, false) }} />
        </article>)}
        <button type="button" className={buttonClass} onClick={() => open(stage)}>{labels[stage]}</button>
      </section>)}
      <section className={laneClass}>
        <h3 className="font-semibold">4 · Final Actionables</h3>
        <article className={`${tileClass} ${getStageLedgerTone(empty)}`}>
          <WorkflowTileHeader title="Actionables" status={<StageStatusIcon info={empty} />} openStage={{ onSelect: () => open("basket") }} />
        </article>
        <WorkflowBasketButton ready={false} onClick={() => open("basket")}>View Final Basket</WorkflowBasketButton>
      </section>
    </div>
    {dialog && kind && <DashboardDetailDialog title={kind === "basket" ? `${newStrategyName} · Final Basket` : labels[kind]}
      description={kind === "basket" ? "This strategy template has no saved basket." : "Choose from your Cred-X library."}
      overlay="fixed inset-0 z-50 bg-slate-950/45"
      panel="fixed left-1/2 top-1/2 z-50 max-h-[85vh] w-[calc(100%-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 overflow-auto rounded-xl border border-slate-200 bg-white p-5 shadow-xl"
      closeClass={buttonClass} onClose={() => setDialog(null)} trigger={dialog.trigger}>
      {kind !== "basket" && (owner?.id === userId
        ? <CatalogChoices key={`${owner.generation}:${kind}`} owner={owner} market={market} stage={kind} selected={template[kind]}
            onSelect={(choice, checked) => onSelect(kind, choice, checked)} />
        : <p role="status" className="text-sm">Checking account…</p>)}
    </DashboardDetailDialog>}
  </section>;
}
