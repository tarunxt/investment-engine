"use client";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import Link from "next/link";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { Check, Plus, CircleMinus } from "lucide-react";
import { APIError, apiService } from "@/services/api";
import { useAuth } from "@/hooks/useAuth";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { boardApi, boardEvent, notifyWeightRefresh, boardPath, libraryPath, usLibraryPath, sourceLabels, csvScorecardId, type Board, type BoardMarket, type Definition, type Intro, type Method } from "@/lib/scorecardBoard";
import { ScorecardInputs } from "@/components/screeners/ScorecardInputs";
import {CredxPopup} from "@/components/BasketMetricPopup";
import {InvestorProfile} from "./InvestorProfile";
import { WeightDialog } from "./WeightDialog";
import { CreateScorecard } from "./CreateScorecard";
import { CsvFactorWeightsEditor } from "./CsvFactorWeightsEditor";

const secondary="inline-flex min-h-9 items-center gap-1 rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-sm font-medium text-indigo-800 hover:bg-indigo-50";
export function ScorecardLibrary({screen, market="india"}:{screen:string; market?:BoardMarket}) {
  const {user}=useAuth();
  const owner=useSyncExternalStore(onWorkflowOwnerInvalidated,captureWorkflowOwner,()=>null);
  if (!owner||owner.id!==user?.id) return <p role="status">Loading your scorecards…</p>;
  return <Library key={owner.generation} screen={screen} owner={owner} market={market}/>;
}
function Library({screen,owner,market}:{screen:string;owner:WorkflowOwner;market:BoardMarket}) {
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
  const [removing,setRemoving]=useState("");
  const [profileBusy,setProfileBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [retry,setRetry]=useState(0);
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
    if(!board || removing)return;
    setRemoving(card.id);setNotice("");setError("");
    try {
      const result=await api.refresh({version:board.version,add:card.id,definition,weights:{}}, undefined, us && card.id==="bottom");
      setBoard(result.board);notifyWeightRefresh(owner.id,result.board.version,result.final?.sequence,market);
      setNotice(card.name+" added to Stage 3.");setManual(false);setPending(true);
    } catch(reason){setError(String(reason));}
    finally{setRemoving("");}
  }
  const added=(id:string)=>board?.enabled.includes(id);
  const action=(card:Intro)=>added(card.id)
    ? <span className="inline-flex items-center gap-1 text-sm font-medium text-emerald-800"><Check size={16}/>Scorecard added</span>
    : <button type="button" className={secondary+" relative z-10"} disabled={Boolean(removing)} onClick={()=>add(card)}><Plus size={15}/>Add Scorecard</button>;
  async function remove(card:Intro){
    if(!board || removing)return;
    setRemoving(card.id);setError("");
    try{
      const result=await api.refresh({version:board.version,remove:card.id,weights:{}}, undefined, us && card.id==="bottom");
      setBoard(result.board);notifyWeightRefresh(owner.id,result.board.version,result.final?.sequence,market);
      setNotice(card.name+" removed from Stage 3.");
    }catch(reason){setError(String(reason));}
    finally{setRemoving("");}
  }
  return <main className="mx-auto max-w-5xl space-y-5 p-4 text-slate-900 sm:p-7">
    <Link href={back} className="text-sm font-medium text-indigo-700 hover:underline">Back to Stage 3</Link>
    <h1 className="text-3xl font-semibold tracking-tight">{detail?method?.name??"Scorecard methodology":"Add Scorecard"}</h1>
    <nav className="flex flex-wrap gap-2 border-b pb-3" aria-label="Scorecard library">
      {([["explore","Explore Scorecards",path],["create","Create New Scorecard",path+"/create"]] as const).filter(([id])=>!us || id==="explore").map(([id,label,href])=><Link key={id} href={href}
        aria-current={screen===id?"page":undefined} className={screen===id?"rounded-lg bg-indigo-700 px-3 py-2 text-sm font-semibold text-white":secondary}>{label}</Link>)}
    </nav>
    {error&&<p role="alert" className="text-red-700">{error} <button className="underline" onClick={()=>setRetry(r=>r+1)}>Reload</button></p>}
    {notice&&<p role="status" className="rounded-lg bg-emerald-50 p-3 text-emerald-900">{notice} <Link className="underline" href={back}>View Stage 3 board</Link></p>}
    {!board&&!error&&<p role="status">Loading your board…</p>}
    {board&&screen==="explore"&&<>
      <div className="flex items-center justify-between gap-3"><h2 className="text-xl font-semibold">Explore Scorecards</h2>
        {!!board.enabled.length&&<button className={secondary} onClick={()=>{setManual(false);setPending(true);}}>Edit weights</button>}</div>
      <div className="grid gap-4 sm:grid-cols-2">{[...board.catalog,...board.custom].map(card=><article key={card.id} className="relative flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-5 hover:border-indigo-300">
        {added(card.id) && <button type="button" disabled={Boolean(removing)} aria-label={"Remove "+card.name+" from strategy"}
          title={"Remove "+card.name+" from strategy"} onClick={()=>remove(card)}
          className="absolute right-2 top-2 z-10 rounded-full p-1 text-red-600 hover:bg-red-50"><CircleMinus size={18}/></button>}
        <h3 className="pr-6 text-lg font-semibold"><Link href={path+"/"+card.id} className="after:absolute after:inset-0 after:rounded-xl focus-visible:after:ring-2">{card.name}</Link></h3>
        <p className="flex-1 text-sm leading-6 text-slate-600">{card.summary}</p><div className="flex items-center justify-between gap-2">{action(card)}{added(card.id)&&<span className="text-sm text-slate-600">{Number(board.weights[card.id]?.toFixed(2))}% weight</span>}</div>
      </article>)}</div>
    </>}
    {board&&screen==="create"&&<><h2 className="text-xl font-semibold">Create New Scorecard</h2><CreateScorecard client={client} onAssign={definition=>add(definition,definition)}/></>}
    {detail&&method&&board&&<><div className="flex flex-wrap items-center justify-between gap-3"><p className="text-slate-600">{method.summary}</p>{action(method)}</div>
      {!us && (board.custom.some(c=>c.id===method.id) || method.id==="bottom" && added("bottom")) && <div id="inputs"><ScorecardInputs strategy="og" card={method.id}/></div>}
      {!us && method.id===csvScorecardId && added(csvScorecardId) && <CsvFactorWeightsEditor client={client}/>}
      <section className="space-y-6 rounded-xl border bg-white p-5">
        <div id={us ? "inputs" : undefined}><h2 className="mb-2 font-semibold">Inputs</h2>{board.custom.find(c=>c.id===method.id)?.sources.map(s=><p key={s} className="text-sm">{sourceLabels[s]}</p>)}<p className="whitespace-pre-wrap">{method.inputs}</p></div>
        <div><h2 className="mb-2 font-semibold">{method.id==="bottom" || method.id===csvScorecardId ? "Scoring rules" : "Prompt"}</h2><pre className="whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-4 text-sm leading-6">{method.prompt}</pre></div>
        <div><h2 className="mb-2 font-semibold">Output table format</h2><div className="overflow-x-auto" tabIndex={0} aria-label="Output columns in display order"><SortableDataTable className="border-collapse text-left text-sm"><thead><tr>{method.columns.map(c=><th key={c} scope="col" className="whitespace-nowrap border bg-slate-50 px-3 py-2">{c}</th>)}</tr></thead></SortableDataTable></div></div>
        {board.custom.find(c=>c.id===method.id)&&<p className="text-sm">Model · {board.custom.find(c=>c.id===method.id)?.target.model}</p>}
      </section></>}
    {pending && !manual && board && <CredxPopup wide title="Edit weights" eyebrow={us ? "IndMoney US / Scorecards" : "OG Strategy / Scorecards"}
      onClose={()=>setPending(false)} footerNote="Strategy Risk & Horizon settings are shared with the order basket."
      footer={<button type="button" disabled={profileBusy} onClick={()=>setPending(false)}>Done</button>}>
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
