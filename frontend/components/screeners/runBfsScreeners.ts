import type {apiService} from "@/services/api";
import {screenerApi} from "@/lib/screenerLibrary";
import {buildSwingTradePrompt, readZerodhaSwingSettings} from "@/lib/swingTrade";
import {getCompatibleTargets, resolveStageModelKeys} from "@/lib/workflowStageModels";
import type {StageInfo} from "@/components/shared/WorkflowStageTile";

export type BfsScreenerResult = { status: string; info?: StageInfo; at?: string; count?: number; error?: string };

export async function runBfsScreener(client:typeof apiService, owner:number, id:string): Promise<BfsScreenerResult> {
  const wait = () => new Promise(resolve=>setTimeout(resolve,3000));
  if (id==="swing") {
    const settings = readZerodhaSwingSettings(owner);
    const prompt = buildSwingTradePrompt("india",settings.investmentAmount,settings);
    const [providers,saved] = await Promise.all([client.getProviders({prompt}), client.getWorkflowModels()]);
    const available = getCompatibleTargets(providers);
    const keys = resolveStageModelKeys("swing",saved,"zerodha");
    const targets = keys.map(key=>{
      const target = available.find(item=>item.provider+"::"+item.model===key);
      if (!target) throw new Error("A selected Swing model is unavailable.");
      return target;
    });
    if (!targets.length) throw new Error("Select a Swing model before running.");
    let run = await client.createRun({prompt,targets,allow_parallel:true,auto_export_enabled:false});
    while (["pending","queued","running","processing"].includes(run.status)) {
      await wait();
      run = await client.getRun(run.id);
    }
    if (!["completed","partial"].includes(run.status)) throw new Error("Swing Scan ended with "+run.status);
    const jobs = run.run_jobs.map(link => link.job);
    return { status: run.status, info: {
      state: "completed", runStatus: run.status, lastRunId: run.id, startedAt: run.created_at, completedAt: run.updated_at,
      totalLlms: jobs.length,
      passedLlms: jobs.filter(job => job.status === "completed").length,
      partialLlms: jobs.filter(job => job.status === "partial").length,
      failedLlms: jobs.filter(job => job.status === "failed").length,
      distinctModels: new Set(jobs.map(job => job.provider + "/" + job.model)).size,
      costUsd: run.observed_cost_usd,
    } };
  }
  const url=screenerApi()+"/"+id;
  let result=await client.post<{status:string;error?:string;finished_at?:string;report?:{total?:number}}>(screenerApi()+"/bfs/"+id+"/run",{});
  while (["queued","running"].includes(result.status)) {
    await wait();
    result=await client.get<typeof result>(url+"/result");
  }
  if (!["completed","partial"].includes(result.status)) throw new Error(result.error || "Screener ended with "+result.status);
  return { status: result.status, at: result.finished_at, count: result.report?.total, error: result.error };
}
