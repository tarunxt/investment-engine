"use client";
import Link from "next/link";
import {useEffect,useState,useSyncExternalStore} from "react";
import {ScorecardDetailTabs} from "../ScorecardDetailTabs";
import {readScorecardTab, type ScorecardTab} from "@/lib/scorecardNavigation";
import {useAuth} from "@/hooks/useAuth";
import {upstoxScreenerName, upstoxScreenerRoute} from "@/lib/screenerLibrary";
import {captureWorkflowOwner,onWorkflowOwnerInvalidated,type WorkflowOwner} from "@/lib/workflowOwnerLifetime";
import {apiPath,date,stageOutput,latestOutput,route,stages,titles,type Output,type Stage} from "./model";
import {useBottomFishing} from "./useBottomFishing";
import {History} from "./History";
import {Status, scorecardPanel, scorecardPage, scorecardTab} from "../ScorecardPresentation";
import {StageHeader} from "./StageHeader";
import {ManageColumns} from "./ManageColumns";
import {Inputs} from "./Inputs";
import {CloudResults,StageOutput,StockFlow} from "./StageOutput";
import {bottomResearchLink} from "./researchModel";

type Props={stage?:Stage;view?:string;record?:number};
export function StagePage(props:Props) {
  const {user}=useAuth();
  const owner=useSyncExternalStore(onWorkflowOwnerInvalidated,captureWorkflowOwner,()=>null);
  return owner&&owner.id===user?.id?<PageContent key={owner.generation} owner={owner} account={user.full_name || user.username} {...props}/>:<p>Loading account…</p>;
}
function PageContent({owner,stage,view,record,account}:{owner:WorkflowOwner;account:string}&Props) {
  const model=useBottomFishing(owner);
  const {data,client}=model;
  const [saved,setSaved]=useState<Output|null>(null);
  const [issue,setIssue]=useState("");
  useEffect(()=>{let current=true;setSaved(null);setIssue("");
    if(record) client.get<Output>(apiPath()+"/history/"+record).then(v=>{if(current)setSaved(v);}).catch(e=>{if(current)setIssue(String(e));});
    return ()=>{current=false;};
  },[client,record]);
  const output=record?saved:data?(stage?stageOutput(data,stage):latestOutput(data)):null;
  const captured = output?.state.screen_query;
  const recordedSettings = output?.settings ?? (stage==="screen" && captured && data
    ? {...data.settings,screen_query:captured.text,latest_results:captured.latest_results} : undefined);
  const tabs = [["inputs","Inputs"], ["",stage==="screen"&&!record?"Live results":"Saved output"],
    ["stock-flow","Stock Flow"], ["history","History"]];
  const scoreView = view === "weights" ? "inputs" : view === "stock-flow" ? "flow" :
    view === "scorecard-history" ? "history" : readScorecardTab(view);
  const currentView = stage === "score"
    ? view === "weights" || view === "scorecard-history" ? view : scoreView === "flow" ? "stock-flow" : scoreView === "output" ? "" : scoreView
    : stage==="screen" && !record && view==="columns" ? "columns" : tabs.some(([id])=>id===view) ? view ?? "" : "";
  const heading = stage ? titles[stage] + (record ? " · Saved run #"+record : "") : "Bottom Fishing";
  function tabHref(id:string) {
    const query = new URLSearchParams();
    if (id) query.set("view", id);
    if (record && !id.includes("history")) query.set("record", String(record));
    return route+"/"+stage+(query.size?"?"+query:"");
  }
  const scoreHref = (id: ScorecardTab) => tabHref(id === "output" ? "" : id === "flow" ? "stock-flow" : id);
  const detailOnly = stage === "score" && ["models", "prompts", "duration", "account"].includes(currentView);
  return <div className={scorecardPage}>
    <StageHeader heading={heading} workflow={{label:"Zerodha workflow",href:"/console/zerodha#india-workflow"}}
      home={{label:"Zerodha India",href:"/console/zerodha"}} parent={stage?{label:"Bottom Fishing",href:route}:undefined}
      tabs={stage && stage!=="score"?tabs:undefined} currentView={currentView} tabHref={tabHref}/>
    {stage === "score" && <ScorecardDetailTabs current={scoreView} account={account} href={scoreHref}/>}
    {stage === "score" && scoreView === "inputs" && <div className="flex gap-2">
      <Link className={scorecardTab(currentView === "inputs")} href={tabHref("inputs")}>Input sources</Link>
      <Link className={scorecardTab(currentView === "weights")} href={tabHref("weights")}>Factor weights</Link>
    </div>}
    {stage === "score" && scoreView === "history" && <div className="flex gap-2">
      <Link className={scorecardTab(currentView === "history")} href={tabHref("history")}>Paper runs</Link>
      <Link className={scorecardTab(currentView === "scorecard-history")} href={tabHref("scorecard-history")}>Scorecard attempts</Link>
    </div>}
    {!stage && <nav aria-label="Bottom Fishing stages" className="flex flex-wrap gap-2">{stages.map((id,i)=><Link className={scorecardTab(false)} key={id} href={route+"/"+id}>{i+1} · {titles[id]}</Link>)}</nav>}
    {(!stage || (stage==="screen" && !record)) && <Link className={scorecardTab(false)} href={upstoxScreenerRoute}>{upstoxScreenerName}</Link>}
    {(!stage || stage === "score") && <Link className={scorecardTab(false)} href={bottomResearchLink("india", "paper", record)}>Validation and performance</Link>}
    {(model.error||issue)&&<p className="rounded-xl bg-rose-50 p-4 text-rose-900" role="alert">{issue||model.error}</p>}
    {detailOnly ? <section className={scorecardPanel + " space-y-3"}>
      {currentView === "models" && <><h2 className="font-semibold">Models</h2><p>Rules-based scorecard · 0 model calls</p></>}
      {currentView === "prompts" && <><h2 className="font-semibold">Scoring rules</h2>
        <Link className="text-indigo-700 underline" href="/console/zerodha/scorecards/library/bottom?tab=prompts">View Bottom Fishing scoring rules</Link></>}
      {currentView === "duration" && <><h2 className="font-semibold">Duration</h2>
        {output?.finished_at ? <p>Finished {date(output.finished_at)} IST</p> : <p>No saved finish time for this run.</p>}</>}
      {currentView === "account" && <><h2 className="font-semibold">{account}</h2>
        <Link href="/console/zerodha" className="text-indigo-700 underline">View your portfolio</Link></>}
      </section> : currentView==="columns"?<ManageColumns model={model}/> : stage&&(currentView==="history"||currentView==="scorecard-history") ? <History stage={stage} client={client} scorecards={currentView==="scorecard-history"}/> :
      !data||!output ? (!issue&&<p role="status" className="text-sm text-indigo-700">Loading saved output…</p>) :
      (stage?[stage]:stages).map(id=>{
        const shown = record ? output : stageOutput(data,id);
        const status = id==="actionables" ? shown.state.actionables?.status ?? shown.state.status : id==="score" ? shown.state.score_status ?? (shown.mode==="Cloud screen" ? undefined : shown.state.status) : id==="screen" ? shown.state.screen_status ?? shown.state.status : shown.state.status;
        return <section id={id} key={id} className="min-w-0 space-y-4">
        {!stage && <h2 className="text-lg font-semibold">{titles[id]}</h2>}
        {currentView==="inputs"||currentView==="weights" ? (record ? <div className={scorecardPanel}>
          <h2 className="mb-3 text-lg font-semibold">Saved {currentView}</h2>
          {recordedSettings ? <Inputs key={record+currentView} stage={id} weights={currentView==="weights"} data={{...data,state:shown.state,settings:recordedSettings}} readOnly save={model.save}/> : <p>These inputs were not recorded for this run.</p>}
        </div> : <div className={scorecardPanel}><Inputs key={id+currentView} stage={id} weights={currentView==="weights"} data={data} save={model.save} run={model.run} active={model.active||model.sending}/></div>) :
          id==="screen" && !record && !currentView ? <CloudResults output={shown} model={model}/> : <><div className="flex flex-wrap items-center gap-3 text-sm">
            {id==="sync" && shown.state.kite_sync ? <Status value="completed"/> : status && <Status value={status}/>}
            {shown.finished_at||shown.state.at ? <span>{date(id==="sync" && shown.state.kite_sync ? shown.state.kite_sync.captured_at : shown.finished_at??shown.state.at)} IST</span> : null}
            <span>{shown.mode==="Paper cycle"?"Archived simulation":shown.mode}</span></div>
            {id!=="actionables" && !(id==="sync" && shown.state.kite_sync) && shown.state.error && <p role="alert">{shown.state.error}</p>}
            {currentView==="stock-flow"?<StockFlow output={shown} stage={id}/>:<StageOutput stage={id} output={shown}/>}</>}
      </section>})}
  </div>;
}
