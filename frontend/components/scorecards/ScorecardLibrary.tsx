"use client";
import { Button } from "@/components/ui/button";
import Link from "next/link";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { Check, Plus } from "lucide-react";
import { WorkflowDetailTile } from "@/components/shared/WorkflowDetailTile";
import { APIError, apiService } from "@/services/api";
import { useAuth } from "@/hooks/useAuth";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { boardApi, boardEvent, notifyWeightRefresh, boardPath, libraryPath, usLibraryPath, isCsvScorecard, playbookScorecardScans, type Board, type BoardMarket, type Definition, type Intro, type Method } from "@/lib/scorecardBoard";
import { ScorecardInputs } from "@/components/screeners/ScorecardInputs";
import {CredxPopup} from "@/components/BasketMetricPopup";
import {InvestorProfile} from "./InvestorProfile";
import { WeightDialog } from "./WeightDialog";
import { CreateScorecard } from "./CreateScorecard";
import { CsvFactorWeightsEditor } from "./CsvFactorWeightsEditor";
import { ScorecardMethodDetail } from "./ScorecardMethodDetail";
import { useScorecardRemoval } from "./useScorecardRemoval";

const secondary="inline-flex min-h-9 items-center gap-1 rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50";
export function ScorecardLibrary({screen, market="india", section, attempt, sequence}:{screen:string; market?:BoardMarket; section?:string; attempt?:number; sequence?:number}) {
  const {user}=useAuth();
  const owner=useSyncExternalStore(onWorkflowOwnerInvalidated,captureWorkflowOwner,()=>null);
  if (!owner||owner.id!==user?.id) return <p role="status">Loading your scorecards…</p>;
  return <Library key={owner.generation} screen={screen} owner={owner} market={market} section={section} attempt={attempt} sequence={sequence} account={user.full_name || user.username}/>;
}
function Library({screen,owner,market,section,attempt,sequence,account}:{
  screen:string; owner:WorkflowOwner; market:BoardMarket; section?:string; attempt?:number; sequence?:number; account:string;
}) {
  const client=useMemo(()=>workflowOwnedApi(apiService,owner),[owner]);
  const api=useMemo(()=>boardApi(client,market),[client,market]);
  const us = market === "indmoney_us";
  const path = us ? usLibraryPath : libraryPath;
  const back = us ? "/console/indmoney-us#us-workflow" : boardPath;
  const [board,setBoard]=useState<Board|null>(null);
  const [method,setMethod]=useState<Method|null>(null);
  const [pending,setPending]=useState(false);
  const [error,setError]=useState("");
  const [manual,setManual]=useState(false);
  const [adding,setAdding]=useState(false);
  const [profileBusy,setProfileBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [retry,setRetry]=useState(0);
  const { remove, removing, removeError } = useScorecardRemoval({ client, board, market, ownerId: owner.id, setBoard, reload: () => setRetry(n => n + 1) });
  const busy = adding || removing || profileBusy;
  const detail=screen!=="explore"&&screen!=="create";
  useEffect(()=>{let active=true;setMethod(null);setError("");setPending(false);
    Promise.all([api.read(), detail&&!screen.startsWith("custom-")?api.method(screen):Promise.resolve(null)])
      .then(([b,m])=>{if(!active)return;setBoard(b);
        const found=m??b.custom.find(c=>c.id===screen)??null; setMethod(found);
        if(detail&&!found)setError("This scorecard is unavailable on your board.");
      }).catch(e=>active&&setError(String(e)));
    return ()=>{active=false;};
  },[api,screen,detail,retry]);
  useEffect(()=>{
    let active=true;
    const update=(event:StorageEvent)=>{
      if(event.key===boardEvent(market)+":"+owner.id)void api.read().then(next=>{
        if(active)setBoard(prior=>prior && prior.version>next.version?prior:next);
      }).catch(reason=>{if(active)setError(String(reason));});
    };
    window.addEventListener("storage",update);
    return ()=>{active=false;window.removeEventListener("storage",update);};
  },[owner,api,market]);
  async function add(card:Intro, definition?:Definition){
    if(!board || busy)return;
    setAdding(true);setNotice("");setError("");
    try {
      const playbook = Object.hasOwn(playbookScorecardScans, card.id);
      const result=await api.refresh({version:board.version,add:card.id,definition,weights:{}}, undefined, playbook || us && card.id==="bottom");
      setBoard(result.board);notifyWeightRefresh(owner.id,result.board.version,result.final?.sequence,market);
      setNotice(card.name+" added to Stage 3.");setManual(false);setPending(!playbook);
    } catch(reason){setError(String(reason));}
    finally{setAdding(false);}
  }
  const added=(id:string)=>board?.enabled.includes(id);
  const action=(card:Intro)=>added(card.id)
    ? <span className="inline-flex items-center gap-1 text-sm font-medium text-emerald-800"><Check size={16}/>Scorecard added</span>
    : <button type="button" className={secondary} disabled={busy} onClick={()=>add(card)}><Plus size={15}/>Add Scorecard</button>;
  async function removeCard(card:Intro){
    if (busy) return;
    setError("");setNotice("");
    if (await remove(card.id)) setNotice(card.name+" removed from Stage 3.");
  }
  return <main className="mx-auto max-w-5xl space-y-5 p-4 text-slate-900 sm:p-7">
    <Link href={back} className="text-sm font-medium text-indigo-700 hover:underline">Back to Stage 3</Link>
    <h1 className="text-3xl font-semibold tracking-tight">{detail?method?.name??"Scorecard methodology":"Add Scorecard"}</h1>
    <nav className="flex flex-wrap gap-2 border-b pb-3" aria-label="Scorecard library">
      {([["explore","Explore Scorecards",path],["create","Create New Scorecard",path+"/create"]] as const).filter(([id])=>!us || id==="explore").map(([id,label,href])=><Link key={id} href={href}
        aria-current={screen===id?"page":undefined} className={screen===id?"rounded-lg bg-indigo-700 px-3 py-2 text-sm font-semibold text-white":secondary}>{label}</Link>)}
    </nav>
    {(error || removeError)&&<p role="alert" className="text-red-700">{error || removeError} <button className="underline" onClick={()=>setRetry(r=>r+1)}>Reload</button></p>}
    {notice&&<p role="status" className="rounded-lg bg-emerald-50 p-3 text-emerald-900">{notice} <Link className="underline" href={back}>View Stage 3 board</Link></p>}
    {!board&&!error&&<p role="status">Loading your board…</p>}
    {board&&screen==="explore"&&<>
      <div className="flex items-center justify-between gap-3"><h2 className="text-xl font-semibold">Explore Scorecards</h2>
        {!!board.enabled.length&&<button className={secondary} onClick={()=>{setManual(false);setPending(true);}}>Edit weights</button>}</div>
      <div className="grid gap-4 sm:grid-cols-2">{[...board.catalog,...board.custom].filter(card => !us || isCsvScorecard(card.id)).map(card=><WorkflowDetailTile key={card.id}
        className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-5 hover:border-indigo-300"
        title={card.name} initiallyExpanded openStage={{ href: path + "/" + card.id }} actions={[]}
        remove={added(card.id) ? { onSelect: () => void removeCard(card), disabled: busy } : undefined}
        details={<p className="text-sm leading-6 text-slate-600">{card.summary}</p>}>
        <div className="mt-auto flex items-center justify-between gap-2">{action(card)}{added(card.id)&&<span className="text-sm text-slate-600">{us ? Number(board.weights[card.id]?.toFixed(2)) + "% weight" : "Equal share when scored"}</span>}</div>
      </WorkflowDetailTile>)}</div>
    </>}
    {board&&screen==="create"&&<><h2 className="text-xl font-semibold">Create New Scorecard</h2><CreateScorecard client={client} onAssign={definition=>add(definition,definition)}/></>}
    {detail&&method&&board&&<><div className="flex flex-wrap items-center justify-between gap-3"><p className="text-slate-600">{method.summary}</p>{action(method)}</div>
      <ScorecardMethodDetail key={method.id + "/" + (attempt ?? sequence ?? "latest")} method={method} definition={board.custom.find(c=>c.id===method.id)}
        market={market} account={account} client={client} path={path+"/"+method.id} section={section} attempt={attempt} sequence={sequence}
        inputs={!us && (board.custom.some(c=>c.id===method.id) || method.id==="bottom" && added("bottom"))
          ? <ScorecardInputs strategy="og" card={method.id}/> : undefined}
        weights={isCsvScorecard(method.id) && added(method.id)
          ? <CsvFactorWeightsEditor client={client} market={market} card={method.id} inputs={playbookScorecardScans[method.id] ? method.inputs : undefined}/> : undefined}/>
    </>}
    {pending && !manual && board && <CredxPopup wide title="Edit weights" eyebrow={us ? "IndMoney US / Scorecards" : "OG Strategy / Scorecards"}
      onClose={()=>setPending(false)} footerNote="Strategy Risk & Horizon settings are shared with the order basket."
      footer={<Button size="sm" className="rounded-md normal-case tracking-normal" disabled={profileBusy} onClick={()=>setPending(false)}>Done</Button>}>
      <InvestorProfile board={board} finalId={0} saved={board.investor_profile} onPending={setProfileBusy}
        onApply={async(weights,version,profile,edit)=>{
          const result=await api.refresh({version,weights,investor_profile:profile,package_edit:edit});
          setBoard(result.board);notifyWeightRefresh(owner.id,result.board.version,result.final?.sequence,market);
        }}/>
      <button type="button" className={secondary} disabled={profileBusy} onClick={()=>setManual(true)}>Edit individual strategy weights</button>
    </CredxPopup>}
    {pending&&board&&manual&&<WeightDialog board={board} onCancel={()=>setPending(false)} onSave={async (weights,version)=>{
      try {
        const {board:updated,final} = await api.refresh({version,weights});
        setBoard(updated);
        notifyWeightRefresh(owner.id,updated.version,final?.sequence,market);
        const message = final ? "Final scores and place-order basket updated for workflow #"+final.sequence+"." : "Weights saved. The first workflow final will use these weights.";
        return {message,finalId:final?.id,version:updated.version};
      } catch(e) {
        if(e instanceof APIError && e.status===409) {
          setBoard(await api.read());setPending(false);setError(e.message);
        }
        throw e;
      }
    }}/>}
  </main>;
}
