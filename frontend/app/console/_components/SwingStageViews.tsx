"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { useDashboard } from "@/app/console/dashboard/_context";
import { CreateJobCard } from "@/app/console/dashboard/_components/CreateJobCard";
import { RecentJobsTable } from "@/app/console/dashboard/_components/RecentJobsTable";
import { StageEvidence, StageRun, WorkflowStageTabs } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { StageRunComparison } from "@/components/shared/StageRunComparison";
import { StandardLlmOutputRenderer } from "@/components/shared/StandardLlmOutputRenderer";
import { scorecardButton, Table } from "@/components/scorecards/ScorecardPresentation";
import { formatApiTimestamp } from "@/lib/datetime";
import { isAnalysisRunForStage } from "@/lib/rebalanceRunIdentity";
import { buildSwingFlow, inspectStockJob, stockOutputMessage } from "@/lib/stockFlowEvidence";
import type { SwingTradeMarket } from "@/lib/swingTrade";
import { readStageSection, stageSectionHref } from "@/lib/workflowStageNavigation";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated } from "@/lib/workflowOwnerLifetime";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { apiService } from "@/services/api";
import type { AutoRebalanceStageResponse, JobResponse, RunResponse } from "@/types/api";
import { SwingTradeInvestmentAmountField } from "./SwingTradeInvestmentAmountField";

function paidRecovery(job?: JobResponse) {
  const meta = job?.runtime_metadata_json as Record<string, unknown> | null | undefined;
  return meta?.paid_job_recovery as {state?: string; validated_rows?: number; source_rows?: number} | undefined;
}

function persistenceIssue(job?: JobResponse) {
  const receipt = paidRecovery(job);
  if (receipt?.state === "saved_response_review_required") {
    const coverage = typeof receipt.validated_rows === "number" && typeof receipt.source_rows === "number"
      ? ` (${receipt.validated_rows}/${receipt.source_rows} rows validated)` : "";
    return "Database interruption · saved response requires review" + coverage + " · no automatic paid replay";
  }
  if (receipt?.state === "returned_receipt_review_required") return "Provider receipt saved · recovery review required · no automatic paid replay";
  if (receipt?.state === "receipt_unverified") return "Database/ownership recovery required · provider receipt unverified · no automatic paid replay";
  if (receipt?.state === "published") return "Paid response saved and published";
  return job?.error_message ?? "—";
}

export function SwingStageViews({ market, section, sequence, execution, strategy }: {
  market: SwingTradeMarket; section?: string; sequence?: number; execution?: number; strategy?: string;
}) {
  const router = useRouter();
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const { runs, loadingRuns, prompt, selectedTargets, exportInvestmentAmount, refreshRuns } = useDashboard();
  const history = runs.filter(run => isAnalysisRunForStage(run, "swing", market) && (strategy !== "bfs" || run.auto_rebalance_sequence == null));
  const id = execution ?? (sequence ? undefined : history[0]?.id);
  const [saved, setSaved] = useState<{ key: string; run?: RunResponse; stage?: AutoRebalanceStageResponse; error?: string }>();
  const key = [owner?.generation, market, sequence, id].join("/");
  useEffect(() => {
    if (!owner || (!sequence && !id)) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function load() {
      try {
        const ledger = sequence ? await client.getAutoRebalanceHistoryDetail(market === "us" ? "indmoney_us" : "india",sequence) : undefined;
        const stage = ledger?.stages.find(item => item.stage === "swing");
        const runId = id ?? stage?.run_id;
        const run = runId ? await client.getRun(runId) : undefined;
        if (run && runId !== stage?.run_id && (!isAnalysisRunForStage(run,"swing",market)
          || sequence && run.auto_rebalance_sequence !== sequence)) throw new Error("This execution does not belong to this Swing Scan.");
        if (!active) return;
        setSaved({key,run,stage});
        if (["queued","running","pending","processing"].includes(run?.status ?? stage?.status ?? "")) timer = setTimeout(load,5_000);
      } catch (reason) {
        if (active) setSaved({key,error:String(reason)});
      }
    }
    void load();
    return () => { active = false; clearTimeout(timer); };
  },[client,owner,market,sequence,id,key]);

  const record = saved?.key === key ? saved : undefined;
  const run = record?.run;
  const stage = record?.stage;
  const jobs = run?.run_jobs ?? [];
  // Only expose settings explicitly stated in the saved template; do not substitute today's standalone defaults.
  const savedObjective = run?.prompt?.match(/for deploying exactly (INR|USD) ([\d,.]+)(?: \([^\r\n]*?\))? today, targeting maximum returns over the next ([^.\r\n]+)\./i);
  const result = run ? buildSwingFlow([run]) : undefined;
  const tab = readStageSection("ai-screener", section);
  const portfolio = "/console/" + (market === "india" ? "zerodha" : "indmoney-us");
  const url = portfolio + "/swing-trade";
  const params = new URLSearchParams();
  if (sequence) params.set("sequence",String(sequence));
  if (execution) params.set("execution",String(execution));
  if (strategy === "bfs") params.set("strategy",strategy);
  const navigation = {kind:"ai-screener",href:url + (params.size ? "?" + params : "")} as const;
  const facts = [["Market", market === "india" ? "India" : "US"], ["Workflow", sequence ? "#" + sequence : undefined],
    ["Execution", run ? "#" + run.id : undefined], ["Started", run ? formatApiTimestamp(run.created_at) : undefined]] as const;
  const fail = jobs.filter(link => ["failed","partial","cancelled","canceled"].includes(link.job?.status ?? ""));
  const recoverable = jobs.filter(link => {
    const state = paidRecovery(link.job)?.state;
    return !!state && state !== "published";
  });
  const retryableFailures = fail.filter(link => !recoverable.includes(link));
  const outputRows = run && tab === "output" ? jobs.flatMap(link => inspectStockJob(run,link).rows.map(row => ({
    ...row, "Model": link.job?.model, "Job": link.job_id,
  }))) : [];
  async function repeat(links: typeof jobs) {
    if (!run || !links.length) return false;
    const targets = links.map(link => ({ provider:link.job.provider, model:link.job.model }));
    const next = await client.createRun({prompt:run.prompt,targets,auto_export_enabled:false});
    refreshRuns();
    router.push(stageSectionHref({...navigation,href:url + "?execution=" + next.id + (strategy === "bfs" ? "&strategy=bfs" : "")},"duration"));
  }
  return <>
    <WorkflowStageTabs navigation={navigation} current={tab}/>
    {record?.error && <p role="alert" className="text-rose-800">{record.error}</p>}
    {!record && ((sequence || id) || loadingRuns) && <p role="status">Loading Swing Scan evidence…</p>}
    {tab === "inputs" && <StageEvidence title="Inputs" rows={[...facts,
      ...(run ? [
        ["Research amount in saved prompt", savedObjective ? savedObjective[1] + " " + savedObjective[2] : "See saved prompt"],
        ["Research horizon in saved prompt", savedObjective?.[3] ?? "See saved prompt"],
      ] as const : []),
      ["Standalone new scan default", exportInvestmentAmount || undefined], ["Model targets", run ? jobs.length : selectedTargets.size],
    ]}>
      <p className="text-sm">The saved prompt is authoritative for this execution. The standalone new-scan amount is a separate setting, not the OG workflow allocation or saved execution budget.</p>
      <Link className={scorecardButton} href={stageSectionHref(navigation,"prompts")}>Prompt</Link>
    </StageEvidence>}
    {tab === "coverage" && <StageEvidence title="Data Coverage" rows={[
      ["Model jobs", jobs.length], ["Jobs with parsed picks", result?.outputs.filter(job => job.state === "populated").length],
      ["Unique candidates", result?.stocks.length], ["Cited web sources", new Set(jobs.flatMap(link => link.job?.web_sources ?? [])).size],
    ]}>
      {result && <Table columns={["Model", "Output", "Candidates"]} empty="No model coverage was recorded."
        rows={result.outputs.map(job => ({key:job.key,cells:[job.model,stockOutputMessage(job.state),job.symbols.length]}))}/>}
    </StageEvidence>}
    {tab === "models" && <StageEvidence title="Models">
      <Table columns={["Provider","Model","Job","Status"]} empty="No models recorded for this execution."
        rows={jobs.map(link => ({key:link.job_id,cells:[link.job?.provider,link.job?.model,"#" + link.job_id,link.job?.status]}))}/>
      <Link className={scorecardButton} href={stageSectionHref(navigation,"duration") + "#run-stage"}>Run settings</Link>
    </StageEvidence>}
    {tab === "prompts" && <StageEvidence title="Prompt">
      <p className="text-sm">{run ? "Prompt used by execution #" + run.id : "Current Swing Scan prompt"}</p>
      <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-sm">{run?.prompt ?? prompt}</pre>
    </StageEvidence>}
    {(tab === "output" || tab === "flow") && <StageEvidence title={tab === "output" ? "Results" : "Stock Flow"} rows={facts}>
      {tab === "output" && outputRows.length > 0 && <StageCsvExport name="swing-scan" rows={outputRows}/>}
      <Table columns={["Listing","Model suggestions"]} empty="No candidates recorded for this execution."
        rows={(result?.stocks ?? []).slice().sort((a,b) => b.totalSuggestions-a.totalSuggestions).map(row => ({
          key:row.key,cells:[row.exchange ? row.key : row.symbol,row.totalSuggestions],
        }))}/>
      {tab === "output" && jobs.map(link => <details key={link.job_id} className="rounded-lg border p-3">
        <summary className="cursor-pointer font-medium">{link.job?.model} · Job #{link.job_id}</summary>
        {link.job?.response ? <StandardLlmOutputRenderer content={link.job.response}/> : <p>{link.job?.error_message || "No response saved."}</p>}
      </details>)}
      {tab === "flow" && <Link className={scorecardButton} href={portfolio + (market === "india" ? "#og-screeners" : "#us-screeners")}>View Stage 2 workflow</Link>}
    </StageEvidence>}
    {tab === "duration" && <>
      <StageEvidence title="Run Details" rows={[...facts, ["Status",run?.status ?? stage?.status],
        ["Updated",run ? formatApiTimestamp(run.updated_at) : undefined], ["Issue", stage?.error_message],
      ]}>
        <Table columns={["Job","Status","Input tokens","Output tokens","Estimated cost (USD)","Issue"]} empty="No job diagnostics were saved."
          rows={jobs.map(link => ({key:link.job_id,cells:["#" + link.job_id, link.job?.status,
            link.job?.tokens_in ?? "—",link.job?.tokens_out ?? "—",link.job?.estimated_cost ?? "—",persistenceIssue(link.job)]}))}/>
        {!!recoverable.length && <p role="status" className="text-sm font-medium">Saved paid-job evidence requires reconciliation. Original results and charges are retained; recovery does not resend the provider request.</p>}
      </StageEvidence>
      {run ? <>
        <StageRun disabled={!jobs.length || !!recoverable.length || ["queued","running","pending","processing"].includes(run.status)} run={() => repeat(jobs)}>
          <p className="text-sm">Uses the saved prompt and models from execution #{run.id}. Provider charges may apply.</p>
        </StageRun>
        {!!retryableFailures.length && <StageRun label="Retry Failed Items" run={() => repeat(retryableFailures)}>
          <p className="text-sm">Creates new paid requests for these jobs; this is not database recovery.</p>
        </StageRun>}
        <CreateJobCard title="Configure a new Swing Scan" showEstimateReadiness collapsible defaultExpanded={false}
          promptAside={<SwingTradeInvestmentAmountField market={market}/>} runActionLabel="Run Swing Trade Scan"/>
      </> : <div id="run-stage" className="scroll-mt-24"><CreateJobCard title="Run This Stage" showEstimateReadiness
        promptAside={<SwingTradeInvestmentAmountField market={market}/>} runActionLabel="Run This Stage"/></div>}
    </>}
    {tab === "history" && <div id="recent-jobs" className="space-y-3">
      <StageRunComparison runs={history.map(item => ({id:item.id,facts:{
        Status:item.status, Models:item.run_jobs.length,
        Completed:item.run_jobs.filter(job => job.job?.status === "completed").length,
        Failed:item.run_jobs.filter(job => job.job?.status === "failed").length,
        Updated:formatApiTimestamp(item.updated_at),
      }}))} readListings={async runId => buildSwingFlow([await client.getRun(runId)]).stocks.map(stock => ({listing:stock.key}))}/>
      <StageEvidence title="Swing Scan history">
        <Table columns={["Execution","Workflow","Date","Status"]} empty="No Swing Scan runs found."
          rows={history.map(item => ({key:item.id,cells:[
            <Link key="run" href={url + "?tab=output&execution=" + item.id + (item.auto_rebalance_sequence ? "&sequence=" + item.auto_rebalance_sequence : "")
              + (strategy === "bfs" ? "&strategy=bfs" : "")}
              className="text-indigo-700 underline">#{item.id}</Link>,
            item.auto_rebalance_sequence ?? "Standalone", formatApiTimestamp(item.created_at), item.status,
          ]}))}/>
      </StageEvidence>
      <RecentJobsTable/>
    </div>}
  </>;
}
