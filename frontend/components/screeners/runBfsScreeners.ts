import type {apiService} from "@/services/api";
import {screenerApi} from "@/lib/screenerLibrary";
import {buildSwingTradePrompt, readZerodhaSwingSettings} from "@/lib/swingTrade";
import {getCompatibleTargets, resolveStageModelKeys} from "@/lib/workflowStageModels";

export async function runBfsScreener(client:typeof apiService, owner:number, id:string) {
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
    return run.status;
  }
  const url=screenerApi()+"/"+id;
  let result=await client.post<{status:string;error?:string}>(screenerApi()+"/bfs/"+id+"/run",{});
  while (["queued","running"].includes(result.status)) {
    await wait();
    result=await client.get<typeof result>(url+"/result");
  }
  if (!["completed","partial"].includes(result.status)) throw new Error(result.error || "Screener ended with "+result.status);
  return result.status;
}
