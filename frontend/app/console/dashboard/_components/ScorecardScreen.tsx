"use client";

import { ScorecardDetailTabs } from "@/components/scorecards/ScorecardDetailTabs";
import { StageEvidence } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { StageRunComparison } from "@/components/shared/StageRunComparison";
import { ScorecardAttemptHistory, useScorecardHistory } from "@/components/scorecards/ScorecardAttemptHistory";
import { ScoreBreakdown } from "@/components/scorecards/ScoreBreakdown";
import { ScorecardInputs } from "@/components/screeners/ScorecardInputs";
import { tradingViewText } from "@/components/shared/TradingViewSymbolLink";
import {Status, Table, scorecardButton as button, scorecardPanel as panel, scorecardHeader, scorecardPage, scorecardBreadcrumbs} from "@/components/scorecards/ScorecardPresentation";
import { RebalanceSourceCheck, RebalanceStockScores } from "./RebalanceStockScores";
import { TechnicalValidation } from "./TechnicalValidation";
import { PairwiseStockScores } from "./PairwiseStockScores";
import { PairwiseCoverage } from "./PairwiseCoverage";
import { ThreatStockScores } from "./ThreatStockScores";
import { TechnicalStockScores } from "./TechnicalStockScores";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Activity, ArrowUpRight, ChartCandlestick, GitCompareArrows, ShieldCheck } from "lucide-react";
import { StandardLlmOutputRenderer } from "@/components/shared/StandardLlmOutputRenderer";
import { SavedOutputDialog } from "@/components/shared/SavedOutputDialog";
import { formatDuration } from "@/components/shared/WorkflowStageTile";
import { StageDurationBreakdownDialog } from "./StageDurationBreakdownDialog";
import { useRebalanceCostQuote } from "@/hooks/useRebalanceCostQuote";
import { formatApiTimestamp, formatCompactStageTime } from "@/lib/datetime";
import { cards, scorecardApi, type CardKey, type CardResult } from "@/lib/independentScorecards";
import { isScorecardRunning } from "@/lib/rebalancePresentation";
import { activePairRecovery, pairwiseIsActive } from "@/lib/pairwisePresentation";
import { activeExecution } from "@/components/scorecards/SavedWorkflowControls";
import {
  cardNames,
  inputRevision,
  readScorecardTab,
  scorecardHref,
  scorecardTabs,
  stageExecutions,
  type ScorecardMarket,
  type ScorecardPath,
  type ScorecardTab,
} from "@/lib/scorecardNavigation";
import { formatRebalanceCost } from "@/lib/rebalanceCost";
import { historicalStageInfo } from "@/lib/portfolioStageHistory";
import { bulkScreenerId, bulkScreenerName } from "@/lib/screenerLibrary";
import { URLs } from "@/lib/urls";
import type { apiService } from "@/services/api";
import type {
  AutoRebalanceHistoryItemResponse,
  AutoRebalanceJobDetailResponse,
  RunResponse,
} from "@/types/api";

const PairwiseReleaseEvidence = dynamic(
  () => import("./PairwiseReleaseEvidence").then(module => module.PairwiseReleaseEvidence),
  { loading: () => <div id="pairwise-validation" role="status" className={panel + " scroll-mt-24"}>Loading Pairwise validation…</div> },
);

type Client = typeof apiService;
type Base = { market: ScorecardMarket; client: Client; renderOutput: (run: RunResponse, card: CardKey) => ReactNode };
type Tools = {
  onModels: (card: CardKey) => void;
  onInputs: (card: CardKey) => void;
  onTemplate: (card: Exclude<CardKey, "pairwise">) => void;
  onStockFlow: () => void;
  onManage: (card: CardKey, revision?: number, attempt?: number, launchMode?: "run" | "retry") => void;
};

const tones = {
  rebalance: "border-indigo-200 bg-indigo-50 text-indigo-900",
  technical: "border-sky-200 bg-sky-50 text-sky-900",
  threats: "border-amber-200 bg-amber-50 text-amber-950",
  pairwise: "border-teal-200 bg-teal-50 text-teal-900",
};
const icons = {
  rebalance: Activity,
  technical: ChartCandlestick,
  threats: ShieldCheck,
  pairwise: GitCompareArrows,
};
const brokerKey = (market: ScorecardMarket) => (market === "zerodha" ? "india" : "indmoney_us");
const brokerName = (market: ScorecardMarket) => (market === "zerodha" ? "Zerodha India" : "INDmoney US");
const title = (card: CardKey) => cardNames[card] + " Scorecards";
const elapsed = (start?: string | null, end?: string | null) =>
  start && end ? (formatDuration(start, end) ?? "—") : "—";

// Each result belongs to its exact request, including during rapid navigation and retries.
function useRead<T>(read: () => Promise<T>, enabled = true, pollWhile?: (value:T)=>boolean, keepPrevious = false) {
  const [version, setVersion] = useState(0);
  const [result, setResult] = useState<{ read: typeof read; version: number; value?: T; error?: string }>();
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let lastValue: T | undefined;
    async function poll() {
      try {
        const value = await read();
        if (!active) return;
        lastValue = value;
        setResult({ read, version, value });
      } catch (error) {
        if (!active) return;
        setResult(previous => ({
          read, version, error: error instanceof Error ? error.message : String(error),
          value: lastValue ?? (keepPrevious && previous?.read === read ? previous.value : undefined),
        }));
      }
      if (active && lastValue !== undefined && pollWhile?.(lastValue)) timer = setTimeout(poll, 5000);
    }
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [read, enabled, version, pollWhile, keepPrevious]);
  const retry = useCallback(() => setVersion((n) => n + 1), []);
  const current = enabled && result?.read === read && (keepPrevious || result.version === version) ? result : undefined;
  return {
    data: current?.value,
    error: current?.error,
    loading: enabled && !current,
    retry,
  };
}
const pollScorecardResult = (result: CardResult) => isScorecardRunning(result.status);
function Feedback({ query }: { query: { loading: boolean; error?: string; retry: () => void } }) {
  if (query.loading)
    return (
      <p role="status" className="p-4 text-sm text-indigo-700">
        Loading saved records…
      </p>
    );
  if (query.error)
    return (
      <p role="alert" className="rounded-xl bg-rose-50 p-4 text-rose-900">
        {query.error}{" "}
        <button className={button} onClick={query.retry}>
          Retry
        </button>
      </p>
    );
  return null;
}

function TechnicalCoverage({ item, market }: { item: AutoRebalanceHistoryItemResponse; market: ScorecardMarket }) {
  const output = item.technical_output;
  if (!output) return <p className="mt-1 text-sm">Score coverage unavailable</p>;
  return (
    <div className="mt-1 text-sm">
      <p>{output.scored === null ? "Score coverage unavailable" :
        `${output.scored < output.expected ? "Partial score coverage" : "Score coverage"} · ${output.scored}/${output.expected} stocks scored`}</p>
      {Boolean(output.provisional) && <p>{output.provisional} provisional</p>}
      <Link className="font-semibold underline" href={scorecardHref(market, "technical", item.sequence, "output", output.run_id)}>
        Saved output #{output.output_id}
      </Link>
    </div>
  );
}

function Catalogue({ market, card, client, tab }: Pick<Base, "market" | "client"> & { card?: CardKey; tab?: ScorecardTab }) {
  const { rate } = useRebalanceCostQuote();
  const [page, setPage] = useState(0);
  const size = 25;
  const read = useCallback(
    () => client.getAutoRebalanceHistory(brokerKey(market), { limit: size, offset: page * size, technicalCoverage: !card || card === "technical" }),
    [client, market, page, card],
  );
  const result = useRead(read);
  const items = result.data?.items ?? [];
  const link = (c: CardKey, r: AutoRebalanceHistoryItemResponse) => (
    <Link href={scorecardHref(market, c, r.sequence, tab === "history" ? undefined : tab)} className="font-semibold text-indigo-700 underline">
      Run #{r.sequence}
    </Link>
  );
  return (
    <>
      {!card && (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {cards.map((c) => {
            const item = items.find((i) => i.stages.some((s) => s.stage === c));
            const stage = item?.stages.find((s) => s.stage === c);
            const Icon = icons[c];
            return (
              <div key={c} className={"rounded-2xl border p-5 shadow-sm hover:shadow-md " + tones[c]}>
                <Link href={scorecardHref(market, c)} className="block">
                  <Icon className="mb-4 size-6" />
                  <h2 className="flex items-center justify-between text-lg font-semibold">
                    {title(c)}
                    <ArrowUpRight className="size-4" />
                  </h2>
                  {stage && (
                    <p className="mt-2 text-sm">
                      {formatCompactStageTime(stage.started_at)} · {c === "technical" && "Execution "}{stage.status}
                    </p>
                  )}
                </Link>
                {c === "technical" && item && <TechnicalCoverage item={item} market={market} />}
              </div>
            );
          })}
        </div>
      )}
      {card === "pairwise" && <PairwiseReleaseEvidence market={market} portfolio={brokerKey(market)} client={client} />}
      <section className={panel}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold">{card ? "Run history" : "Scorecard runs"}</h2>
          <button className={button} onClick={result.retry}>
            Refresh
          </button>
        </div>
        <Feedback query={result} />
        {result.data && (
          <>
            <Table
              columns={[
                "Workflow run",
                "Scorecard",
                "Stage status",
                "Started",
                "LLM jobs",
                "Duration",
                "Cost",
              ]}
              empty="No scorecard runs on this page."
              rows={items.flatMap((item) =>
                item.stages.flatMap((stage) => {
                  const c = cards.find((key) => stage.stage === key && (!card || card === key));
                  return c
                    ? [
                        {
                          key: item.sequence + "-" + c,
                          cells: [
                            link(c, item),
                            cardNames[c],
                            c === "technical" ? <div key="status">Execution <Status value={stage.status} />
                              <TechnicalCoverage item={item} market={market} /></div> : <Status key="status" value={stage.status} />,
                            formatCompactStageTime(stage.started_at),
                            stage.provider_count,
                            elapsed(stage.started_at, stage.completed_at),
                            formatRebalanceCost(historicalStageInfo(stage), rate),
                          ],
                        },
                      ]
                    : [];
                }),
              )}
            />
            <div className="mt-4 flex items-center justify-between text-sm">
              <button className={button} disabled={page === 0} onClick={() => setPage((n) => n - 1)}>
                Newer runs
              </button>
              <span>
                Workflow page {page + 1} of {Math.max(1, Math.ceil(result.data.total / size))}
              </span>
              <button
                className={button}
                disabled={(page + 1) * size >= result.data.total}
                onClick={() => setPage((n) => n + 1)}
              >
                Older runs
              </button>
            </div>
          </>
        )}
      </section>
    </>
  );
}

type EvidenceProps = Base & {
  card: CardKey;
  sequence: number;
  tab: ScorecardTab;
  execution: number | null;
  account?: string;
  onTab: (tab: ScorecardTab) => void;
  onExecution: (id: number) => void;
  tools?: Partial<Tools>;
  refresh?: number;
};
function Evidence({
  market,
  client,
  card,
  sequence,
  tab,
  execution,
  account,
  renderOutput,
  onTab,
  onExecution,
  tools,
  refresh = 0,
}: EvidenceProps) {
  const { rate } = useRebalanceCostQuote();
  const [durationOpen, setDurationOpen] = useState(false);
  const [templateOpen, setTemplateOpen] = useState(false);
  const [threatRetry, setThreatRetry] = useState<{
    sourceAttempt: number; id: number; runId: number | null; market: ScorecardMarket;
    sequence: number; execution: number | null; result?: CardResult;
  }>();
  const retryKeys = useRef(new Map<number,string>());
  const api = useMemo(() => scorecardApi(client, brokerKey(market)), [client, market]);
  const readHistory = useCallback(
    () => client.getAutoRebalanceHistoryDetail(brokerKey(market), sequence),
    [client, market, sequence, refresh],
  );
  const history = useRead(readHistory);
  const stage = history.data?.stages.find((s) => s.stage === card);
  const { runs, standalone } =
    history.data && stage ? stageExecutions(history.data, stage) : { runs: [], standalone: [] };
  const readCoverage = useCallback(
    () => card === "technical" ? api.technicalCoverage(sequence) : api.coverage(sequence),
    [api, card, sequence, refresh],
  );
  const coverage = useRead(readCoverage, true, undefined, card === "pairwise");
  const published = coverage.data?.cards[card];
  const run =
    published && execution===null && !published.run_id ? undefined : execution !== null
      ? runs.find((r) => r.id === execution)
      : (runs.find((r) => r.id === (published?.run_id ?? stage?.run_id)) ?? runs[0]);
  const jobs = run?.jobs ?? (execution === null && !(published && !published.run_id) ? standalone : []);
  const runId = run?.id;
  const revision = inputRevision(run?.prompt, card, market) ?? ((card==="technical" || card==="pairwise" || card==="threats" || card==="rebalance") && !runId ? coverage.data?.revision_id : null);
  const [showReadiness,setShowReadiness]=useState(false);
  const readReadiness=useCallback(()=>api.rebalanceReadiness(revision!),[api,revision]);
  const readiness=useRead(readReadiness,!!revision && showReadiness && card==="rebalance" && tab==="inputs");
  const readTemplate = useCallback(() => api.prompt(revision!, card), [api, revision, card]);
  const template = useRead(readTemplate, !!revision && tab === "prompts" && templateOpen);
  const readSource = useCallback(() => api.read(revision!,market==="zerodha"?card:undefined), [api, revision, refresh, market, card]);
  const source = useRead(readSource, !!revision, undefined, card === "pairwise");
  const attempts=source.data?.attempts.filter(a=>a.card===card)??[];
  const matching=attempts.filter(a=>runId?a.run_id===runId:a.id===published?.output_id);
  const attempt=matching.find(a=>a.id===published?.output_id)??matching[0];
  const sourceAttemptId = attempt?.id ?? ((card === "technical" || card === "threats" || card === "pairwise") && execution === null ? published?.output_id : undefined);
  const activeThreatRetry = card === "threats" && threatRetry?.sourceAttempt === sourceAttemptId &&
    threatRetry?.market === market && threatRetry.sequence === sequence && threatRetry.execution === execution ? threatRetry : null;
  const attemptId = activeThreatRetry?.id ?? sourceAttemptId;
  const showScores = tab === "flow" || tab === "output" || tab === "scoring" || tab === "duration";
  // Saved recovery POSTs return the full committed result. Polling is only needed for queued work.
  const recoveredResult = showScores ? activeThreatRetry?.result : undefined;
  const readResult = useCallback(() => api.result(attemptId!), [api, attemptId, refresh]);
  const scoreRead = useRead(readResult, !!attemptId && showScores && !recoveredResult, card === "rebalance" || card === "threats" ? pollScorecardResult : undefined, card === "pairwise");
  const scores = recoveredResult ? {data:recoveredResult,loading:false,retry:scoreRead.retry} : scoreRead;
  const outputRunId = activeThreatRetry ? scores.data?.run_id ?? activeThreatRetry.runId : runId;
  const readOutput = useCallback(() => client.getRun(outputRunId!), [client, outputRunId, refresh]);
  const output = useRead(readOutput, !!outputRunId && tab === "output" && (!activeThreatRetry || !!scores.data && !pollScorecardResult(scores.data)));
  const watchingRecovery=card==="technical" && ["scheduled","recovering"].includes(published?.technical_recovery?.state??(scores.data?.recovery && "state" in scores.data.recovery ? scores.data.recovery.state : ""));
  const watchingPairwise = card === "pairwise" && (published?.preview || activePairRecovery(published?.recovery) ||
    pairwiseIsActive(scores.data) || Boolean(stage && activeExecution(stage.status) && !attemptId));
  useEffect(()=>{
    if (!watchingPairwise) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      coverage.retry();
      source.retry();
      scores.retry();
    }, 25000);
    return () => window.clearInterval(timer);
  },[watchingPairwise,coverage.retry,source.retry,scores.retry]);
  useEffect(()=>{
    if(!watchingRecovery)return;
    const timer=window.setInterval(()=>{coverage.retry();source.retry();scores.retry();},20000);
    return ()=>window.clearInterval(timer);
  },[watchingRecovery,sequence,attemptId]);
  const threatTarget=scores.data?.threat_target ?? jobs[0];
  const savedRebalance = card === "rebalance" && Boolean(scores.data?.rebalance_audit || scores.data?.rebalance_version === 2);
  const sharedThreats = card==="threats" && (market==="zerodha" || scores.data?.threat_version===2);
  const selectThreatOutput = (id:number, runId:number|null, result?:CardResult) => {
    if (sourceAttemptId) setThreatRetry({sourceAttempt:sourceAttemptId,id,runId,market,sequence,execution,result});
  };
  const showThreatRecovery = (next: CardResult) => {
    selectThreatOutput(next.id,next.run_id ?? null,pollScorecardResult(next) ? undefined : next);
    return next;
  };
  if (!history.data) return <Feedback query={history} />;
  if (!stage) return <p className={panel}>This workflow has no recorded {cardNames[card]} scorecard.</p>;
  if (execution !== null && !run)
    return (
      <p role="alert" className={panel}>
        Execution #{execution} does not belong to this scorecard run.
      </p>
    );
  const manifest = source.data?.manifest;
  const promptRecords = jobs.length
    ? jobs.map((j) => ({ id: "Job #" + j.id, body: j.prompt }))
    : run
      ? [{ id: "Execution #" + run.id, body: run.prompt }]
      : [];
  const jobsTable = (list: AutoRebalanceJobDetailResponse[]) => (
    <Table
      columns={["Job", "Provider", "Model", "Status", "Runtime", "Cost"]}
      empty="No model jobs were recorded."
      rows={list.map((j) => ({
        key: j.id,
        cells: [
          "#" + j.id,
          j.provider,
          j.model,
          <Status key="status" value={j.status} />,
          elapsed(j.created_at, j.updated_at),
          formatRebalanceCost({ costUsd: j.estimated_cost }, rate),
        ],
      }))}
    />
  );
  const start = run?.created_at ?? stage.started_at,
    end = run?.updated_at ?? stage.completed_at;
  const durationInfo = {
    state: run?.status ?? stage.status,
    startedAt: start,
    endedAt: end,
    lastRunId: runId,
  };
  const workflowUrl = URLs.routes.console.autoRebalanceRunDetail(market, sequence);
  const scoreRows = new Map(scores.data?.rows.map((row) => [row.listing, row]));
  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span>{card === "technical" && "Execution "}{activeThreatRetry && "Recovery "}<Status value={activeThreatRetry ? scores.data?.status ?? "processing" : run?.status ?? stage.status} /></span>
        {runs.length > 0 && (
          <label className="font-medium">
            Execution{" "}
            <select
              className="rounded-lg border bg-white px-2 py-1.5"
              value={runId}
              onChange={(e) => onExecution(Number(e.target.value))}
            >
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  #{r.id} · {r.status}
                </option>
              ))}
            </select>
          </label>
        )}
        <span>{formatCompactStageTime(start)}</span>
        {revision && <span>Stage 2 #{revision}</span>}
        {attemptId && <span>Output #{attemptId}</span>}
        {tools?.onManage && revision && (
          <button className={button} onClick={() => tools.onManage?.(card, revision, attemptId)}>
            Scorecard controls
          </button>
        )}
      </div>
      {published && <p className="text-sm">Available output #{published.output_id} · {published.technical_counts ? published.technical_counts.complete + published.technical_counts.provisional : published.covered}/{published.technical_counts?.expected ?? published.expected} {card==="pairwise"?"pairs judged":"stocks scored"}{published.technical_counts?.stage4_scored != null && ` · ${published.technical_counts.stage4_scored}/${published.technical_counts.source_rows ?? published.technical_counts.expected} ready for Stage 4`} · Stage 4 {published.used_output_id ? `used output #${published.used_output_id} in final #${published.final_id}` : "has no saved reference"}</p>}
      {run && ["failed","partial","cancelled","canceled"].includes(run.status) && jobs.some(j=>j.error_message) && <details className={panel}><summary>Execution #{run.id} diagnostics</summary>{jobs.filter(j=>j.error_message).map(j=><p key={j.id}>Job #{j.id} · {j.error_message}</p>)}</details>}
      {stage.error_message && (!run || (stage.run_id===run.id && !jobs.length)) && (
        <p role="status" className="rounded-xl bg-amber-50 p-3 text-sm text-amber-950">
          Workflow stage · {stage.error_message}
        </p>
      )}
      {tab === "inputs" && (
        <section className={panel}>
          <h2 className="mb-4 text-lg font-semibold">Saved inputs</h2>
          {card==="rebalance" && revision && <div className="mb-3">
            <button className="rounded border px-3 py-1" onClick={()=>setShowReadiness(true)}>Check source readiness before scoring</button>
            {showReadiness && <><Feedback query={readiness}/>{readiness.data && <RebalanceSourceCheck data={readiness.data}/>}</>}
          </div>}
          <Feedback query={source} />
          {manifest ? (
            <>
              <p className="mb-3 text-sm">
                Snapshot #{manifest.snapshot_id} · {formatApiTimestamp(manifest.snapshot_at)} · Swing jobs{" "}
                {manifest.swing_job_ids.map((id) => "#" + id).join(", ") || "—"}
              </p>
              {manifest.screener_inputs?.[card] && <p className="mb-3 text-sm">Frozen screener runs · {Object.entries(manifest.screener_inputs[card]).map(([key,ids])=>(key==="swing"?"Swing Scan":key==="bottom"?"Bottom Fishing Screen":key===bulkScreenerId?bulkScreenerName:key)+" "+(ids.map(id=>"#"+id).join(", ")||"(none)")).join(" · ")}</p>}
              <Table
                columns={["Listing", "Company", "Source", "Held units"]}
                rows={manifest.stocks.map((s) => ({
                  key: s.listing,
                  cells: [s.listing, s.name, s.origin, s.units ?? "—"],
                }))}
                empty="No listings in the saved inputs."
              />
            </>
          ) : (
            !source.loading && (
              <p className="mb-3 text-sm">
                The saved prompts contain the inputs recorded for this execution.
              </p>
            )
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            <button className={button} onClick={() => onTab("prompts")}>
              View saved prompts
            </button>
            {market!=="zerodha" && tools?.onInputs && (
              <button className={button} onClick={() => tools.onInputs?.(card)}>
                Configure workflow inputs
              </button>
            )}
          </div>
        </section>
      )}
      {tab === "coverage" && <StageEvidence title="Data Coverage" rows={[
        ["Inputs", manifest?.stocks.length ?? coverage.data?.listing_count],
        ["Verified listings", manifest?.verified_listings?.length],
        ["Unresolved inputs", manifest?.unresolved.length],
        ["Holdings reconciled", manifest?.identity_coverage && `${manifest.identity_coverage.holdings_resolved}/${manifest.identity_coverage.holdings_expected}`],
        ["Evidence cutoff", manifest?.as_of ? formatApiTimestamp(manifest.as_of) : undefined],
        ["Expected", published?.expected], ["Assessed", published?.covered],
      ]}>
        <Feedback query={coverage}/>
        {manifest?.identity_coverage?.blocker && <p role="alert" className="rounded-xl bg-amber-50 p-3 text-sm text-amber-950">{manifest.identity_coverage.blocker}</p>}
        {!!manifest?.unresolved.length && <Table columns={["Listing", "Source", "Reason"]} empty="No unresolved input listings."
          rows={manifest.unresolved.map((row, index) => ({ key: index, cells: [
            String(row.listing ?? row.symbol ?? "—"), String(row.origin ?? "—"), String(row.reason ?? "—"),
          ] }))}/>}
      </StageEvidence>}
      {tab === "scoring" && <StageEvidence title="Scoring & Weights" rows={[
        ["Method", scores.data?.method],
        ["Saved scoring weights", scores.data?.weights && Object.entries(scores.data.weights).map(([key, value]) => key + " " + value).join(" · ")],
        ["Output", attemptId ? "#" + attemptId : undefined],
      ]}>
        <Feedback query={scores}/>
        <div className="flex flex-wrap gap-2">
          <Link href={scorecardHref(market, card, sequence, "prompts", execution)} className={button}>View scoring instructions</Link>
          {tools?.onManage && <button className={button} onClick={() => tools.onManage?.(card, revision ?? undefined, attemptId)}>Scorecard controls</button>}
        </div>
      </StageEvidence>}
      {tab === "models" && (
        <section className={panel}>
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-semibold">Models used</h2>
            <button className={button} onClick={() => tools?.onModels?.(card)}>
              Choose workflow models
            </button>
          </div>
          {jobsTable(jobs)}
        </section>
      )}
      {tab === "prompts" && (
        <section className="space-y-3 rounded-2xl border border-violet-200 bg-violet-50 p-5">
          <h2 className="text-lg font-semibold">Saved prompts</h2>
          <div className="flex flex-wrap gap-2">
            <button className={button} onClick={() => onTab("inputs")}>
              Review selected inputs
            </button>
            {revision && (
              <button
                className={button}
                aria-expanded={templateOpen}
                onClick={() => setTemplateOpen((open) => !open)}
              >
                Scorecard prompt preview
              </button>
            )}
            {tools?.onTemplate && card !== "pairwise" && (
              <button className={button} onClick={() => tools.onTemplate?.(card)}>
                {revision ? "Legacy prompt template" : "View workflow template"}
              </button>
            )}
          </div>
          {templateOpen && revision && (
            <>
              <Feedback query={template} />
              {template.data && (
                <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-xl bg-white p-4 text-xs">
                  {template.data.prompt}
                </pre>
              )}
            </>
          )}
          {!promptRecords.length && <p>No prompt was saved for this stage.</p>}
          {promptRecords.map((p) => (
            <details key={p.id} className="rounded-xl bg-slate-950 p-4 text-white">
              <summary className="cursor-pointer text-sm">{p.id} · Raw prompt</summary>
              <pre className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap break-words text-xs">
                {tradingViewText(p.body || "No prompt text saved.")}
              </pre>
            </details>
          ))}
        </section>
      )}
      {tab === "output" && (
        <section className="min-w-0 space-y-3">
          {!!scores.data?.rows.length && <StageCsvExport name={card + "-" + sequence}
            rows={scores.data.rows.map(row => ({ Listing: row.listing, "Score /100": row.score, Coverage: row.coverage, Reason: row.reason,
              ...row.output as Record<string,unknown> | undefined }))}/>}
          {!!scores.data?.rows.length && <ScoreBreakdown rows={scores.data.rows}/>}
          {card==="pairwise" && <><Link className={button} href={scorecardHref(market, "pairwise") + "#pairwise-validation"}>Review Pairwise validation</Link><Feedback query={scores}/>{(scores.data || manifest) &&
            <PairwiseStockScores key={attemptId ?? revision} result={scores.data} stocks={manifest?.stocks}
              unresolved={manifest?.unresolved} loading={scores.loading || watchingPairwise} />}
            {scores.data && <PairwiseCoverage result={scores.data} market={market}/>}</>}
          <Feedback query={output} />
          {output.data && !sharedThreats && !savedRebalance && card!=="technical" && renderOutput(output.data, card)}
          {/* A Threats recovery uses its own receipt below, independent of the history run. */}
          {!run && !activeThreatRetry && (
            <>
              {jobsTable(jobs)}
              {!sharedThreats && jobs.map((j) => (
                <article className={panel} key={j.id}>
                  <h3 className="font-semibold">
                    {j.provider} · Job #{j.id}
                  </h3>
                  {j.response && card === "pairwise" ? (
                    <StandardLlmOutputRenderer content={j.response} pairwisePrompt={j.prompt ?? ""} />
                  ) : <pre className="mt-3 whitespace-pre-wrap break-words text-sm">
                    {tradingViewText(j.response || j.error_message || "No output text saved.")}
                  </pre>}
                </article>
              ))}
            </>
          )}
          {attemptId && card!=="pairwise" && (
            <details className={panel} open={savedRebalance||card==="technical"||market==="zerodha"||sharedThreats?true:undefined}>
              <summary className="cursor-pointer font-semibold">
                {scores.data && isScorecardRunning(scores.data.status) ? "Stock scores in progress" : "Saved stock scores"} · Output #{attemptId}
              </summary>
              <Feedback query={scores} />
              {savedRebalance && scores.data ? <RebalanceStockScores key={scores.data.id} result={scores.data} stocks={manifest?.stocks}
                onRecover={api.recover} onShadowRead={api.rebalanceShadow} observation={{client, portfolio:brokerKey(market)}}/> : scores.data && card==="technical" ? (
                <TechnicalStockScores key={scores.data.id} result={scores.data} market={market === "zerodha" ? "india" : "us"} onRecover={id=>api.recover(id)} />
              ) : scores.data && sharedThreats ? (
                <ThreatStockScores onRefresh={async id=>showThreatRecovery(await api.repairThreats(id))} key={scores.data.id} result={scores.data}
                  stage4={published && {outputId:published.used_output_id,finalId:published.final_id}}
                  onRecover={async id=>showThreatRecovery(await api.recover(id))} onRetry={revision && threatTarget && sourceAttemptId ? async id=>{
                  const key=retryKeys.current.get(id)??crypto.randomUUID();
                  retryKeys.current.set(id,key);
                  const next = await api.start(revision,"threats",{sequence,request_key:key,retry_attempt_id:id,
                    targets:[{provider:threatTarget.provider,model:threatTarget.model}]});
                  retryKeys.current.delete(id);
                  selectThreatOutput(next.id,next.run_id);
                }:undefined} />
              ) : scores.data && (
                <Table
                  columns={["Listing", "Score /100", "Coverage"]}
                  rows={scores.data.rows.map((r) => ({
                    key: r.listing,
                    cells: [r.listing, r.score == null ? "—" : Number(r.score.toFixed(1)), r.coverage],
                  }))}
                  empty="No scores recorded."
                />
              )}
            </details>
          )}
          {savedRebalance && output.data && <details className={panel}><summary>Original model output</summary>{renderOutput(output.data,card)}</details>}
          {sharedThreats && (output.data || (!run && !activeThreatRetry && jobs.length > 0)) && <details className={panel}>
            <summary>Original model output</summary>
            {output.data ? renderOutput(output.data,card) : jobs.map(job => (
              <article className="mt-3" key={job.id}>
                <h3 className="font-semibold">{job.provider} · Job #{job.id}</h3>
                <pre className="whitespace-pre-wrap break-words text-sm">{tradingViewText(job.response || job.error_message || "No output text saved.")}</pre>
              </article>
            ))}
          </details>}
          {card==="technical"&&<TechnicalValidation key={sequence} read={api.technicalValidation} metrics={api.technicalMetrics} executions={market==="zerodha"?api.technicalExecutions:undefined} shadow={market==="zerodha"?api.technicalLegacyShadow:undefined}/>}
          {card==="technical"&&output.data&&<details className={panel}><summary>Original model output</summary>{renderOutput(output.data,card)}</details>}
        </section>
      )}
      {tab === "duration" && (
        <section className="space-y-4 rounded-2xl border border-indigo-200 bg-indigo-50 p-5">
          <h2 className="text-lg font-semibold">Run Details</h2>
          <p className="font-mono text-3xl font-semibold">{elapsed(start, end)}</p>
          <p className="text-sm">
            {formatApiTimestamp(start)} → {formatApiTimestamp(end)}
          </p>
          {jobsTable(jobs)}
          <button className={button} onClick={() => setDurationOpen(true)}>
            Open duration breakdown
          </button>
          {revision && tools?.onManage && <section id="run-stage" className="scroll-mt-24 space-y-2">
            <p className="text-sm">Stage 2 input revision #{revision}</p>
            <button className={button} type="button" onClick={() => tools.onManage?.(card, revision, attemptId, "run")}>Run This Stage</button>
            {attemptId && ["failed", "partial", "unassessed"].includes(scores.data?.status ?? run?.status ?? stage.status) &&
              <button className={button} type="button" onClick={() => tools.onManage?.(card, revision, attemptId, "retry")}>Retry Failed Items</button>}
          </section>}
          <StageDurationBreakdownDialog
            open={durationOpen}
            stageLabel={cardNames[card]}
            info={durationInfo}
            now={Date.now()}
            onClose={() => setDurationOpen(false)}
          />
        </section>
      )}
      {tab === "flow" && (
        <section className={panel}>
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-semibold">Stock Flow · Run #{sequence}</h2>
            <button className={button} onClick={tools?.onStockFlow}>
              Open portfolio Stock Flow
            </button>
          </div>
          <Feedback query={source} />
          <Feedback query={scores} />
          {manifest ? (
            <Table
              columns={[
                "Stage 2 listing",
                "Source",
                "Held units",
                cardNames[card] + " score /100",
                "Coverage",
                ...(sharedThreats ? ["Verified risk categories", "Verified severe event"] : []),
              ]}
              rows={manifest.stocks.map((s) => ({
                key: s.listing,
                cells: [
                  s.listing,
                  s.origin,
                  s.units ?? "—",
                  scoreRows.get(s.listing)?.score ?? "—",
                  scoreRows.get(s.listing)?.coverage ?? "—",
                  ...(sharedThreats ? [
                    typeof scoreRows.get(s.listing)?.assessed === "number" ? `${scoreRows.get(s.listing)?.assessed}/8` : "—",
                    scoreRows.get(s.listing)?.extreme === true ? "Yes" : "—",
                  ] : []),
                ],
              }))}
              empty="No Stage 2 listings."
            />
          ) : (
            !source.loading && (
              <p className="text-sm">
                This execution has no published Stage 2 listing table.{" "}
                <button className="text-indigo-700 underline" onClick={() => onTab("output")}>
                  View saved stock output
                </button>
              </p>
            )
          )}
        </section>
      )}
      {tab === "history" && (
        <section className={panel}>
          <h2 className="mb-4 text-lg font-semibold">Executions for Run #{sequence}</h2>
          <StageRunComparison runs={runs.map(item => ({id:item.id,facts:{
            Status:item.status, Models:item.jobs.length,
            Completed:item.jobs.filter(job => job.status === "completed").length,
            Failed:item.jobs.filter(job => job.status === "failed").length,
            Started:formatCompactStageTime(item.created_at),
          }}))}/>
          <Table
            columns={["Execution", "Started", "Status", "Jobs"]}
            rows={runs.map((r) => ({
              key: r.id,
              cells: [
                <button key="run" className="text-indigo-700 underline" onClick={() => onExecution(r.id)}>
                  #{r.id}
                </button>,
                formatCompactStageTime(r.created_at),
                <Status key="s" value={r.status} />,
                r.jobs.length,
              ],
            }))}
            empty="No linked executions."
          />
          {!!standalone.length && jobsTable(standalone)}
          <div className="mt-4 flex flex-wrap gap-2">
            <Link className={button} href={scorecardHref(market, card)}>
              All {title(card)}
            </Link>
            <Link className={button} href={workflowUrl}>
              Full workflow history
            </Link>
          </div>
        </section>
      )}
      {tab === "account" && (
        <section className={panel}>
          <h2 className="mb-4 text-lg font-semibold">{account}</h2>
          <Table
            columns={["Portfolio", "Workflow", "Scorecard", "Execution"]}
            rows={[
              {
                key: "owner",
                cells: [brokerName(market), "#" + sequence, cardNames[card], runId ? "#" + runId : "—"],
              },
            ]}
            empty=""
          />
        </section>
      )}
    </div>
  );
}

export function ScorecardScreen({
  market,
  screen,
  client,
  account,
  renderOutput,
  ...tools
}: Base & Tools & { screen: ScorecardPath; account: string }) {
  const query = useSearchParams();
  const router = useRouter();
  const { card, sequence } = screen;
  const tab = readScorecardTab(query.get("tab"), sequence ? "output" : "history");
  const execution = query.has("execution") ? Number(query.get("execution")) : null;
  const here = card ? title(card) + (sequence ? " Run #" + sequence : "") : "Scorecards";
  const href = (next: ScorecardTab, id = execution) => scorecardHref(market, card, sequence, next, id);
  return (
    <main className={scorecardPage}>
      <nav
        aria-label="Scorecard breadcrumbs"
        className={scorecardBreadcrumbs}
      >
        {card ? (
          <Link href={scorecardHref(market)} className="text-indigo-700 underline">
            Scorecards
          </Link>
        ) : (
          <span aria-current="page">Scorecards</span>
        )}
        {card && (
          <>
            <span aria-hidden="true">›</span>
            {sequence ? (
              <Link href={scorecardHref(market, card)} className="text-indigo-700 underline">
                {title(card)}
              </Link>
            ) : (
              <span aria-current="page">{title(card)}</span>
            )}
          </>
        )}
        {sequence && (
          <>
            <span aria-hidden="true">›</span>
            <span aria-current="page">{here}</span>
          </>
        )}
      </nav>
      <header
        className={
          scorecardHeader + (card ? tones[card] : "border-indigo-200 bg-indigo-50 text-indigo-950")
        }
      >
        <Link
          href={market === "zerodha" ? "/console/zerodha" : "/console/indmoney-us"}
          className="text-sm underline"
        >
          {brokerName(market)}
        </Link>
        <h1 className="mt-1 text-2xl font-semibold">{here}</h1>
      </header>
      {card && <ScorecardDetailTabs current={tab} href={next => href(next)}/>}
      {card && !sequence && tab === "duration" && <section id="run-stage" className={panel + " scroll-mt-24"}>
        <button className={button} type="button" onClick={() => tools.onManage(card, undefined, undefined, "run")}>Run This Stage</button>
      </section>}
      {market==="zerodha" && card && tab==="inputs" && <ScorecardInputs strategy="og" card={card}/>}
      {card && sequence ? (
        <>
          <Evidence
            market={market}
            card={card}
            sequence={sequence}
            tab={tab}
            execution={execution}
            client={client}
            account={account}
            tools={tools}
            renderOutput={renderOutput}
            onTab={(t) => router.push(href(t), { scroll: false })}
            onExecution={(id) => router.push(href(tab, id), { scroll: false })}
          />
        </>
      ) : card && tab === "account" ? (
        <section className={panel}><h2 className="text-lg font-semibold">{account}</h2>
          <p>{brokerName(market)}</p></section>
      ) : (
        <Catalogue market={market} card={card} client={client} tab={tab}/>
      )}
      {card && tab === "history" && <SavedScorecardHistory client={client} market={market} card={card}/>}
    </main>
  );
}

function SavedScorecardHistory({client,market,card}: {client: Client; market: ScorecardMarket; card: CardKey}) {
  const history = useScorecardHistory(client,brokerKey(market),card);
  return <ScorecardAttemptHistory history={history}
    href={id => {
      const saved = history.runs?.find(run => run.id === id);
      return scorecardHref(market,card,saved?.sequence,"output");
    }}/>;
}

export function ScorecardEvidenceDialog({
  market,
  client,
  card,
  sequence,
  tab: initialTab,
  onClose,
  onInputs,
  onTemplate,
  renderOutput,
}: Base & {
  card: CardKey;
  sequence: number;
  tab: ScorecardTab;
  onClose: () => void;
  onInputs: () => void;
  onTemplate?: () => void;
}) {
  const [tab, setTab] = useState(initialTab);
  const [execution, setExecution] = useState<number | null>(null);
  const [refresh, setRefresh] = useState(0);
  const promptDialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = promptDialog.current;
    if (!dialog) return;
    const opener = document.activeElement;
    dialog.showModal();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, [initialTab]);
  const body = (<>
    {market==="zerodha" && tab==="inputs" && <ScorecardInputs strategy="og" card={card}/>}
    <Evidence
      market={market}
      client={client}
      card={card}
      sequence={sequence}
      tab={tab}
      execution={execution}
      refresh={refresh}
      renderOutput={renderOutput}
      onTab={setTab}
      onExecution={setExecution}
      tools={{ onInputs, onTemplate }}
    /></>
  );
  if (initialTab !== "output")
    return (
      <dialog
        ref={promptDialog}
        onCancel={onClose}
        aria-label={cardNames[card] + " " + scorecardTabs[tab]}
        className="m-auto max-h-[85dvh] w-[min(95vw,90rem)] max-w-none overflow-auto rounded-3xl border border-violet-200 bg-violet-50 p-5 text-slate-900 shadow-2xl backdrop:bg-slate-950/50"
      >
        <header className="mb-4 flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-semibold text-violet-700">Run #{sequence}</p>
            <h2 className="mt-1 text-lg font-semibold">
              {brokerName(market)} · {cardNames[card]} {scorecardTabs[tab]}
            </h2>
          </div>
          <button onClick={onClose} className={button}>
            Close
          </button>
        </header>
        {body}
        <footer className="mt-4 flex flex-wrap gap-4 text-sm">
          <a
            href={scorecardHref(market, card, sequence, tab, execution)}
            target="_blank"
            rel="noopener noreferrer"
            className="text-violet-800 underline"
          >
            Open stage page in new tab
          </a>
          <button onClick={() => setRefresh((n) => n + 1)} className="text-violet-800 underline">
            Refresh
          </button>
        </footer>
      </dialog>
    );
  return (
    <SavedOutputDialog
      title={brokerName(market) + " · " + cardNames[card] + " " + scorecardTabs[tab]}
      routeUrl={scorecardHref(market, card, sequence, tab, execution)}
      sectionLabel={scorecardTabs[tab]}
      provenance={"Workflow Run #" + sequence}
      onClose={onClose}
      onRetry={() => setRefresh((n) => n + 1)}
      loading={false}
    >
      <div className="space-y-3 bg-white p-4">{body}</div>
    </SavedOutputDialog>
  );
}
