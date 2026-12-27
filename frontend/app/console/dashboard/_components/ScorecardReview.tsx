"use client";
import Link from "next/link";
import { tradingViewText } from "@/components/shared/TradingViewSymbolLink";
import { PairwiseStockScores } from "./PairwiseStockScores";
import { PairwiseCoverage } from "./PairwiseCoverage";
import { RebalanceSourceCheck, RebalanceStockScores } from "./RebalanceStockScores";
import { Grid } from "./ScorecardResultGrid";
import { TechnicalValidation } from "./TechnicalValidation";
import { ThreatStockScores, leadingVerifiedThreat } from "./ThreatStockScores";
import { TechnicalStockScores } from "./TechnicalStockScores";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ScoreMatrixFormulaConfig } from "@/app/console/_components/FinalActionablesConsole";
import { apiService } from "@/services/api";
import { boardApi, boardEvent, cardLabel, type Board } from "@/lib/scorecardBoard";
import { scorecardApi, scorecardMean, tightBaseScorecard, cards, isCard, type TightBaseChartCounts, type BasketFinal, type CardKey, type CardPolicy, type CardResult, type CardFinal, type SourceDetail, type SourceRevision, type VerifiedListing } from "@/lib/independentScorecards";
import { CsvScorecardInputs } from "@/components/scorecards/CsvScorecardInputs";
import { useTechnicalProtectionColumns } from "@/components/scorecards/TechnicalProtectionColumns";
import { getCompatibleTargets, usesSingleScorecardJob, resolveStageModelKeys, type StageModelPreferences } from "@/lib/workflowStageModels";
import { getAnalysisRunIdentity } from "@/lib/rebalanceRunIdentity";
import type { ProviderModelTarget, RunListItem } from "@/types/api";
import { captureWorkflowOwner, isCurrentWorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { usCompanyNameForDisplay } from "@/lib/usSecurityIdentity";
import { formatApiTimestamp } from "@/lib/datetime";
import { formatRebalanceMoney, isScorecardRunning } from "@/lib/rebalancePresentation";
import { pairwiseIsActive, parsePairwiseBudget } from "@/lib/pairwisePresentation";
import { scorecardHref } from "@/lib/scorecardNavigation";

const titles = {rebalance:"Rebalance", technical:"Technical", threats:"Threats", pairwise:"Pairwise",source:"Merge contenders",actionables:"Final Actionables"};
const button="rounded-md border border-indigo-300 bg-white px-3 py-2 text-sm font-medium text-indigo-800 disabled:opacity-50";
const input="rounded-md border border-slate-300 bg-white p-2 text-sm";
const factors:Record<CardKey,string[]>={rebalance:["cruxx","technical-short","technical-medium","technical-long","fundamentals-short","fundamentals-medium-long","action"],technical:["candles","premarket","setup"],threats:["Geopolitics/trade","Global financial conditions","Domestic economy","Domestic policy","Sector/technology","Company/governance","Physical/operational","Liquidity/positioning"],pairwise:["pairwise"]};
const fmt=(n:number|null|undefined)=>n==null?"—":Number(n.toFixed(2)).toString();

export function ScorecardReview({portfolio,stage:initial,revisionId,initialAttempt,workflowSequence,launchMode,fallbackPolicy,previousFormula,onRevision,onPolicy,onFinalRefresh,onClose}:{
  portfolio:"zerodha"|"indmoneyUs";stage:CardKey|"source"|"actionables";revisionId?:number;initialAttempt?:number;workflowSequence?:number;fallbackPolicy:CardPolicy;previousFormula:ScoreMatrixFormulaConfig;
  launchMode?: "run" | "retry";
  onRevision:(id:number)=>void;onPolicy:(p:CardPolicy)=>void;onFinalRefresh?:()=>void;onClose:()=>void;
}) {
  const [pairMode,setPairMode]=useState<"full"|"balanced">("balanced");
  const [pairTrials,setPairTrials]=useState<Record<string,unknown>[]|null>(null);
  const [pairBudget,setPairBudget]=useState("");
  const broker=portfolio==="zerodha"?"india":"indmoney_us";
  const [owner]=useState(captureWorkflowOwner);
  const client=useMemo(()=>workflowOwnedApi(apiService,owner),[owner]);
  const api=useMemo(()=>scorecardApi(client,broker),[client,broker]);
  const dialog=useRef<HTMLDialogElement>(null);
  const [stage,setStage]=useState(initial),[revs,setRevs]=useState<SourceRevision[]>([]),[id,setId]=useState(revisionId??0);
  const [detail,setDetail]=useState<SourceDetail|null>(null),[version,setVersion]=useState(0),[attempt,setAttempt]=useState(0);
  const [result,setResult]=useState<CardResult|null>(null),[final,setFinal]=useState<CardFinal|null>(null),[finalId,setFinalId]=useState(0);
  const protectionPin = useMemo(() => final ? {
    sequence: final.sequence, revisionId: final.revision_id, finalId: final.id, attempts: final.attempts,
  } : null, [final]);
  const protectionRows = useMemo(() => new Map(final?.rows.map(row => [row.listing, row])), [final]);
  const protection = useTechnicalProtectionColumns({
    enabled: stage === "actionables" && !!final, market: broker === "india" ? "india" : "us",
    pin: protectionPin, surface: "final", portal: dialog,
  });
  const [recoveredPreview,setRecoveredPreview]=useState<{from:number;basket:Extract<BasketFinal,{preview:true}>|null}|null>(null);
  const [followLatest,setFollowLatest]=useState(workflowSequence !== undefined);
  const [chartRead, setChartRead] = useState<{
    finalId: number; counts: TightBaseChartCounts | null; unavailable: boolean;
  } | null>(null);
  const pinnedFinalId = final?.id;
  const pinnedTightBase = final?.attempts[tightBaseScorecard];
  const [comparison,setComparison]=useState<Record<string,unknown>[]>([]);
  const [chosen,setChosen]=useState<Record<string,number|undefined>>({});
  const [board,setBoard]=useState<Board|null>(null);
  const shared = (key:string) => broker==="india" || board?.shared_cards?.includes(key) === true;
  const reviewCards:readonly string[] = board && (board.version || broker === "indmoney_us") ? board.enabled : cards;
  const nameOf=(key:string)=>isCard(key)?titles[key]:board?cardLabel(board,key):key;
  const [policy,setPolicy]=useState<CardPolicy>(fallbackPolicy),[models,setModels]=useState<StageModelPreferences>({});
  const [providers,setProviders]=useState<ProviderModelTarget[]>([]),[swings,setSwings]=useState<RunListItem[]>([]),[jobs,setJobs]=useState<number[]>([]);
  const [prompt,setPrompt]=useState(""),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const [scoreSupportedFactors,setScoreSupportedFactors]=useState(true);
  const card=stage==="source"||stage==="actionables"?null:stage;
  const [confirmation,setConfirmation]=useState<VerifiedListing>({symbol:"",venue:"NASDAQ",security_id:"",share_class:"",source_url:""});

  const [performance,setPerformance]=useState<Awaited<ReturnType<typeof api.performance>>|null>(null);
  const singleJob = usesSingleScorecardJob(card ?? "", portfolio);
  const requestGuard=useRef(false);
  const pendingStarts=useRef(new Map<string,string>());
  const selectedOutput=useRef<number|null>(initialAttempt ?? null);
  useEffect(()=>{
    const eventName=boardEvent(broker);
    const refresh=()=>setVersion(n=>n+1);
    const external=(event:StorageEvent)=>{if(event.key===eventName+":"+owner?.id) refresh();};
    window.addEventListener(eventName,refresh);window.addEventListener("storage",external);
    return ()=>{window.removeEventListener(eventName,refresh);window.removeEventListener("storage",external);};
  },[broker,owner]);
  useEffect(()=>{const el=dialog.current;el?.showModal();return()=>el?.close();},[]);
  useEffect(()=>{let active=true; void (async()=>{
    const values=await Promise.all([api.list(),client.getWorkflowModels().catch(()=>null),client.getProviders({}).catch(()=>null),api.savedPolicy(),boardApi(client,broker).read()]);
    if(!active)return;setBoard(values[4]);setRevs(values[0]);if(values[1])setModels(values[1]);if(values[2])setProviders(getCompatibleTargets(values[2]));if(values[3])setPolicy(values[3]);
    setId(prev=>prev||values[0]?.[0]?.id||0);
  })().catch(e=>active&&setError(String(e)));return()=>{active=false;};},[api,client,version,broker]);
  useEffect(()=>{if(!id)return;let active=true;setDetail(null);setPrompt("");setResult(null);
    void api.read(id).then(d=>{if(active){setDetail(d);setChosen(Object.fromEntries([...d.attempts].reverse().filter(a=>a.terminal!==false).map(a=>[a.card,a.id])));setAttempt(card?(d.attempts.find(a=>a.id===selectedOutput.current&&a.card===card)??d.attempts.find(a=>a.card===card))?.id??0:0);selectedOutput.current=null;setFinalId(d.finals[0]?.id??0);}}).catch(e=>active&&setError(String(e)));
    return()=>{active=false;};},[api,id,card,version]);
  useEffect(()=>{setComparison([]);},[id,policy,chosen]);
  useEffect(()=>{if(!id||!card)return;let active=true;void api.prompt(id,card).then(x=>active&&setPrompt(x.prompt)).catch(e=>active&&setError(String(e)));return()=>{active=false;};},[api,id,card]);
  useEffect(()=>{
    if(!attempt){setResult(null);return;}
    let active=true;
    let timer:ReturnType<typeof setTimeout>;
    let continuePairwise=false;
    async function poll() {
      try {
        const r=await api.result(attempt);
        if(!active)return;
        if(card==="pairwise") {
          const next = r.recovery && "phase" in r.recovery && r.recovery.output !== r.id
            ? await api.result(r.recovery.output) : r;
          if (!active) return;
          setResult(next);
          continuePairwise=pairwiseIsActive(next);
        } else {
          setResult(r);
        }
        if(continuePairwise || card!=="pairwise" && isScorecardRunning(r.status)) timer=setTimeout(poll,5000);
      } catch(e) {
        if (!active) return;
        setError(String(e));
        if (continuePairwise) timer=setTimeout(poll,10000);
      }
    }
    void poll();
    return()=>{active=false;clearTimeout(timer);};
  },[api,attempt,card]);
  useEffect(()=>{if(followLatest)return;if(!finalId){setFinal(null);return;}let active=true;void api.final(finalId).then(f=>active&&setFinal(f)).catch(e=>active&&setError(String(e)));return()=>{active=false;};},[api,finalId,followLatest]);
  useEffect(() => {
    if (!followLatest || stage !== "actionables" || !workflowSequence) return;
    let active = true;
    let loading = false;
    async function refresh() {
      if (loading) return;
      loading = true;
      try {
        const saved = await api.latestFinal(workflowSequence);
        if (!active || !saved || saved.sequence !== workflowSequence || (revisionId && saved.revision_id !== revisionId)) return;
        setFinal(current => current && current.sequence === workflowSequence && current.id >= saved.id ? current : saved);
        setFinalId(current => Math.max(current, saved.id));
      } catch (error) {
        if (active) setError(error instanceof Error ? error.message : "Could not refresh Stage 4");
      } finally { loading = false; }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    const published = () => void refresh();
    window.addEventListener("final-actionables-refresh", published);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener("final-actionables-refresh", published);
    };
  },[api,followLatest,revisionId,stage,workflowSequence]);
  useEffect(() => {
    if (stage !== "actionables" || !pinnedFinalId || !pinnedTightBase) return;
    let active = true;
    void api.finalTightBaseChart(pinnedFinalId).then(evidence => {
      if (!active) return;
      const matching = evidence != null && evidence.output_id === pinnedTightBase;
      setChartRead({
        finalId: pinnedFinalId,
        counts: matching ? evidence.counts : null,
        unavailable: evidence != null && !matching,
      });
    }).catch(() => {
      if (active) setChartRead({ finalId: pinnedFinalId, counts: null, unavailable: true });
    });
    return () => { active = false; };
  }, [api, pinnedFinalId, pinnedTightBase, stage]);
  const chart = chartRead?.finalId === pinnedFinalId ? chartRead : null;
  const chartCounts = chart?.counts;
  const chartText = !chart ? "Loading chart evidence…" : chart.unavailable ? "Chart evidence unavailable" :
    chartCounts && chartCounts.verified + chartCounts.csv_only > 0
      ? [
          `${chartCounts.verified} chart-qualified`,
          `${chartCounts.csv_only} CSV-only`,
          ...(chartCounts.unknown ? [`${chartCounts.unknown} unknown`] : []),
        ].join(" · ")
      : "Not recorded";
  useEffect(()=>{if(stage!=="source")return;let active=true;void client.getRuns({limit:100,summary:true}).then(r=>active&&setSwings(r.items.filter(run=>{const i=getAnalysisRunIdentity(run);return i.stage==="swing"&&i.market===(broker==="india"?"india":"us");}))).catch(e=>active&&setError(String(e)));return()=>{active=false;};},[stage,client,broker]);
  const [rebalanceCheck,setRebalanceCheck]=useState<{revision:number;data:Awaited<ReturnType<typeof api.rebalanceReadiness>>}|null>(null);
  async function perform(action:()=>Promise<void>){if(requestGuard.current||!isCurrentWorkflowOwner(owner))return;requestGuard.current=true;setBusy(true);setError("");try{await action();}catch(e){setError(e instanceof Error?e.message:String(e));}finally{requestGuard.current=false;setBusy(false);}}
  async function publish(){
    if(detail?.manifest.analysis_only)throw Error("Choose a verified full revision before publishing new inputs.");
    const {sequence}=await client.reserveAutoRebalanceRunLabel(broker);
    const p=await api.publish({sequence,request_key:crypto.randomUUID(),swing_job_ids:jobs});
    setId(p.id);onRevision(p.id);setVersion(n=>n+1);
  }
  function keys(c:CardKey){return resolveStageModelKeys(c,models,portfolio);}
  function configuredTargets(c:CardKey) {
    return keys(c).flatMap(key => providers.find(target => target.provider+"::"+target.model===key) ?? []);
  }
  async function launch(c:CardKey, retry?:number, evidenceOnly=false){
    if(!detail)throw Error("Select a scoring input revision first.");
    if(detail.manifest.analysis_only)throw Error("PARTIAL / ANALYSIS-ONLY: use existing saved scores; no new model dispatch.");
    const targets=evidenceOnly || (c==="technical" && broker==="indmoney_us" && !retry) ? [] : configuredTargets(c);
    if (c!=="technical" && keys(c).length!==targets.length) throw Error("Choose available models for "+titles[c]);
    if (!targets.length && (c!=="technical" || retry)) throw Error("Choose a model for "+titles[c]);
    if (targets.length && !launchMode) await client.saveWorkflowModels(c,keys(c));
    const estimatedBudget = c==="pairwise" && shared(c) ? parsePairwiseBudget(pairBudget) : undefined;
    const pairOptions=c==="pairwise" && shared(c) ? {pair_mode:retry ? result?.pair_counts?.mode ?? "full" : pairMode,
      ...(estimatedBudget !== undefined ? {estimated_budget_inr:estimatedBudget} : {evidence_only:true})} : {};
    const scoringOptions = c==="rebalance" && shared(c) && scoreSupportedFactors ? {score_supported_factors:true} : {};
    const technicalOptions = c==="technical" ? {
      technical_mode: retry ? "commentary" as const : "auto" as const,
      ...(evidenceOnly ? {evidence_only:true} : {}),
    } : {};
    const identity=JSON.stringify([detail.id,c,targets,retry,pairOptions,scoringOptions,technicalOptions]);
    const token=pendingStarts.current.get(identity)??crypto.randomUUID();
    pendingStarts.current.set(identity,token);
    const sourceId = retry || launchMode ? detail.id : broker === "india" ? (await api.refreshScreeners(detail.id)).id
      : (await api.read(detail.id, c, true)).id;
    if (sourceId !== detail.id) { setId(sourceId); onRevision(sourceId); }
    const queued=await api.start(sourceId,c,{sequence:detail.manifest.sequence,request_key:token,targets,retry_attempt_id:retry,...pairOptions,...scoringOptions,...technicalOptions});
    selectedOutput.current=queued.id;
    pendingStarts.current.delete(identity);
    return queued.id;
  }
  async function compute(preview=false){
    if(!detail)return;
    if(detail.manifest.analysis_only)throw Error("PARTIAL / ANALYSIS-ONLY: use the immutable saved final.");
    const refs:Record<string,number>={};
    for(const c of reviewCards){const ref=detail.attempts.find(a=>a.card===c && a.id===chosen[c]);if(!ref)continue;const output=await api.result(ref.id);if(output.status==="processing")throw Error(nameOf(c)+" is still running.");refs[c]=ref.id;}
    if(preview){setComparison((await api.compare(detail.id,detail.manifest.sequence,refs,policy,previousFormula)).comparison);return;}
    const f=await api.finalize(detail.id,detail.manifest.sequence,refs,policy);
    setFinal(f);setFinalId(f.id);onPolicy(policy);setVersion(n=>n+1);
  }
  const twentySessionFinal = final?.rows.some(row => row.technical_method === "v3");
  const meanForSelection = broker === "india" && detail?.manifest.strategy === "og";
  const meanForFinal = final?.policy.aggregation === scorecardMean;
  const refreshTechnical = broker === "india" && final && final.policy.weights.technical > 0 && !twentySessionFinal;
  async function refreshSavedFinal(){
    if(!detail || !final || final.revision_id!==detail.id) return;
    if(detail.manifest.analysis_only)throw Error("PARTIAL / ANALYSIS-ONLY: use the immutable saved final.");
    const next=refreshTechnical ? await api.refreshTechnicalFinal(final.id)
      : await api.finalize(detail.id,final.sequence,final.attempts,final.policy,true);
    const updated=await api.read(detail.id);
    setDetail(updated);setFinal(next);setFinalId(next.id);setChosen(next.attempts);setPolicy(next.policy);
    onFinalRefresh?.();
    window.dispatchEvent(new CustomEvent("final-actionables-refresh"));
  }
  async function previewRecoveredScores() {
    if (!final) return;
    const basket = await api.recoveredBasket(final.sequence,Object.keys(final.attempts));
    setRecoveredPreview({from:final.id,basket:basket && "preview" in basket && basket.preview_from_final_id === final.id ? basket : null});
  }
  const sourceChanged=(n:number)=>{setFollowLatest(false);setId(n);onRevision(n);};
  const resultRows=(result?.rows??[]).map((r):Record<string,unknown>=>{
    const raw=Array.isArray(r.raw_rows)?r.raw_rows as Record<string,unknown>[]:[];
    const [exchange,symbol]=r.listing.split(":");
    const identity={"Exchange Symbol":exchange,"Stock Symbol":symbol};
    const coverage={"Coverage":r.coverage,...(r.reason?{"Assessment reason":r.reason}:{})};
    if(card==="pairwise")return {...identity,"Pairwise score /100":r.score,"Wins":r.wins,"Ties":r.ties,"Losses":r.losses,
      "Valid comparisons":r.valid,"Expected comparisons":r.expected,"Coverage %":r.coverage_pct,...coverage,"Comparisons":r.comparisons};
    if(card==="threats"){
      const leading=leadingVerifiedThreat(r);
      return {...identity,...(r.categories as Record<string,unknown>),"Stock threat /100":r.stock_threat,"Safety /100":r.score,
        "Assessed categories /8":r.assessed,...coverage,"Verified severe event":r.extreme===true?"Yes":"—",
        "Leading verified threat":leading?.trigger,"Catalyst date":leading?.event_date,"Evidence":r.evidence};
    }
    if(card==="technical")return {...identity,...Object.fromEntries(["Primary Setup","Secondary Setups","Bias","Premarket trend","Last 5 candles trend",
      "Confidence Score","Trigger Level","Invalidation Level","Evidence source and as-of","Technical rationale"].map(k=>[k,raw.length===1?raw[0][k]:raw.map(v=>v[k])])),
      "Technical score /100":r.score,...coverage,"Mean signed terms":r.signed_terms};
    return {...identity,"Rebalance score /100":r.score,...r.terms,"Consensus action":r.action,"Available weight":r.available_weight,"Models":r.model_count,...coverage};
  });
  return <dialog ref={dialog} onCancel={event => { if (protection.popupOpen) event.preventDefault(); else onClose(); }} className="fixed inset-0 m-auto max-h-[94vh] w-[min(96vw,1320px)] max-w-none overflow-auto rounded-2xl border bg-white p-5 text-slate-900 shadow-xl backdrop:bg-slate-900/40" aria-label="Scorecards">
    <div inert={protection.popupOpen || undefined}>
    <div className="flex items-center justify-between"><h2 className="text-xl font-semibold">{titles[stage]}</h2><button className={button} onClick={onClose}>Close</button></div>
    {!launchMode && <nav className="my-3 flex flex-wrap gap-2">{(["source",...cards,"actionables"] as const).map(c=><button className={button} aria-pressed={c===stage} key={c} onClick={()=>{setStage(c);setError("");}}>{titles[c]}</button>)}</nav>}
    <label>Scoring input revision <select className={input} value={id} disabled={Boolean(launchMode && revisionId)} onChange={e=>launchMode?setId(Number(e.target.value)):sourceChanged(Number(e.target.value))}><option value={0}>Select a publication</option>{revs.map(r=><option key={r.id} value={r.id}>#{r.id} · Run {r.sequence} · {r.created_at}</option>)}</select></label> {!launchMode&&id>0&&revisionId!==id&&<button className={button} onClick={()=>onRevision(id)}>Use this revision for the workflow</button>}
    {error&&<p role="alert" className="my-2 text-red-700">{error}</p>}
    {detail && (stage === "source" || card) && <CsvScorecardInputs key={detail.id} manifest={detail.manifest}
      market={portfolio === "zerodha" ? "india" : "us"}/>}
    {stage==="source"&&<section className="space-y-3 py-3"><details open={!id}><summary>Publish holdings and selected screener inputs</summary>
      <div className="my-2 max-h-48 overflow-auto">{swings.flatMap(r=>r.run_jobs.filter(j=>["completed","partial"].includes(j.job?.status??"")).map(j=><label className="block" key={j.job_id}><input type="checkbox" checked={jobs.includes(j.job_id)} onChange={e=>setJobs(old=>e.target.checked?[...old,j.job_id]:old.filter(n=>n!==j.job_id))}/> Run {r.id} · Job {j.job_id} · {j.job?.model}</label>))}</div>
      <button disabled={busy||detail?.manifest.analysis_only} className={button} onClick={()=>void perform(publish)}>Publish Stage 2 revision</button></details>
      {detail&&<>{detail.manifest.analysis_only&&<p role="status" className="text-amber-800">PARTIAL / ANALYSIS-ONLY · saved input and scorecard review only; no new execution or model dispatch.</p>}<p>{detail.manifest.stocks.length} listings · Decision time {detail.manifest.as_of}</p><Grid rows={detail.manifest.stocks}/>{detail.manifest.unresolved.length>0&&<><h3>Unresolved listings</h3><Grid rows={detail.manifest.unresolved}/>{broker==="indmoney_us"&&!detail.manifest.analysis_only&&<fieldset className="flex flex-wrap items-end gap-2"><legend>Confirm a listing from a broker or exchange record</legend>
        {(["symbol","venue","security_id","share_class","source_url"] as const).map(k=><label key={k} className="grid text-xs">{k.replaceAll("_"," ")}{k==="venue"?<select className={input} value={confirmation.venue} onChange={e=>setConfirmation(f=>({...f,venue:e.target.value}))}>{["NASDAQ","NYSE","NYSEAMERICAN","NYSEARCA"].map(v=><option key={v}>{v}</option>)}</select>:<input className={input} value={confirmation[k]} onChange={e=>setConfirmation(f=>({...f,[k]:k==="symbol"?e.target.value.toUpperCase():e.target.value}))}/>}</label>)}
        <button disabled={busy||Object.values(confirmation).some(v=>!v.trim())} className={button} onClick={()=>void perform(async()=>{
          if(!detail.manifest.unresolved.some(r=>r.symbol===confirmation.symbol))throw Error("Choose a symbol listed as unresolved.");
          const f=detail.manifest;
          if(f.analysis_only || f.snapshot_id == null || !f.snapshot_at)throw Error("An exact verified holdings snapshot is required for a corrected revision.");
          const next=await api.publish({sequence:f.sequence,request_key:crypto.randomUUID(),snapshot_id:f.snapshot_id,captured_at:f.snapshot_at,swing_job_ids:f.swing_job_ids,verified_listings:[...(f.verified_listings??[]),confirmation],
            ...(f.strategy ? {strategy:f.strategy} : {})});
          setId(next.id);onRevision(next.id);setVersion(v=>v+1);
        })}>Publish corrected revision</button></fieldset>}</>}
      <button className={button} disabled={busy || detail.manifest.analysis_only || (broker==="indmoney_us" && (!board || !board.enabled.length))} onClick={()=>void perform(async()=>{const selected=broker==="indmoney_us" ? reviewCards : cards;const outcomes=await Promise.allSettled(selected.map(c=>isCard(c) ? launch(c) : boardApi(client,broker).start(detail.id,c,detail.manifest.sequence,board!.version)));setVersion(n=>n+1);const failed=outcomes.flatMap((r,i)=>r.status==="rejected"?[nameOf(selected[i])+" · "+String(r.reason)]:[]);if(failed.length)throw Error(failed.join("\n"));})}>{broker==="indmoney_us" ? "Run enabled scorecards on selected revision" : "Run all four scorecards"}</button></>}</section>}
    {card&&<section className="space-y-3 py-3"><div className="flex flex-wrap gap-2">{(singleJob ? [keys(card)[0] ?? ""] : keys(card)).map((key,i)=><label key={i}>Model {i+1} <select className={input} value={key} onChange={e=>setModels(old=>({...old,[card]:singleJob?[e.target.value]:keys(card).map((v,n)=>i===n?e.target.value:v)}))}>{[...new Set([key,...providers.map(t=>t.provider+"::"+t.model)])].map(k=><option key={k} value={k} disabled={!k}>{k || "Choose a model"}</option>)}</select></label>)}
      {!singleJob && <><button className={button} disabled={keys(card).length>=8} onClick={()=>setModels(old=>({...old,[card]:[...keys(card),keys(card)[0]??providers.map(t=>t.provider+"::"+t.model)[0]]}))}>Add model slot</button>
      <button className={button} disabled={keys(card).length<2} onClick={()=>setModels(old=>({...old,[card]:keys(card).slice(0,-1)}))}>Remove last slot</button></>}
      <button className={button} disabled={busy || (singleJob && !keys(card).length)} onClick={()=>void perform(async()=>{await client.saveWorkflowModels(card,keys(card));})}>Save models</button></div>
      {card==="rebalance"&&shared(card)&&<label className="block"><input type="checkbox" checked={scoreSupportedFactors} onChange={e=>setScoreSupportedFactors(e.target.checked)}/> Score independently supported factors when evidence is incomplete</label>}
      {card==="pairwise"&&shared(card)&&<div className="flex flex-wrap items-center gap-3"><label>Schedule <select className={input} value={pairMode} onChange={e=>setPairMode(e.target.value as "full"|"balanced")}><option value="full">Full round robin</option><option value="balanced">Balanced trial · up to 8 opponents per listing</option></select></label><label>Judgment planning budget (₹) <input className={input+" w-24"} type="number" min="0.01" step="0.01" value={pairBudget} onChange={e=>setPairBudget(e.target.value)} placeholder="₹0"/></label><span>{pairBudget ? "Ready pairs run automatically within the estimated budget." : "Evidence only · no model charges"}</span></div>}
      <div className="flex flex-wrap gap-2"><button disabled={busy||!detail||detail.manifest.analysis_only||launchMode==="retry"&&(!initialAttempt||card==="pairwise"&&shared(card)&&!pairBudget)} className={button}
        onClick={()=>void perform(async()=>{await launch(card,launchMode==="retry"?initialAttempt:undefined);setVersion(n=>n+1);})}>
        {launchMode==="retry"?"Retry Failed Items":launchMode==="run"?"Run This Stage":"Run "+titles[card]}</button>
      {card==="technical"&&broker==="india"&&<button className={button} disabled={busy||!detail||detail.manifest.analysis_only} onClick={()=>void perform(async()=>{await launch(card,undefined,true);setVersion(n=>n+1);})}>Run evidence only · ₹0</button>}
      {card==="rebalance" && shared(card) && id>0 && <>
        <button type="button" className={button} disabled={busy} onClick={()=>void perform(async()=>setRebalanceCheck({revision:id,data:await api.rebalanceReadiness(id)}))}>Check source readiness before scoring</button>
        {rebalanceCheck?.revision===id && <RebalanceSourceCheck data={rebalanceCheck.data}/>}
      </>}
      {card==="pairwise"&&broker!=="india"&&result&&!result.pair_counts&&result.rows.some(r=>Number(r.valid)<Number(r.expected))&&<button className={button} disabled={busy} onClick={()=>void perform(async()=>{const replay=await api.recover(attempt);if(replay.rows.some(r=>Number(r.valid)<Number(r.expected)))await launch(card,replay.id);setVersion(n=>n+1);})}>Retry unresolved pairs</button>}
      <select aria-label="Scorecard output revision" className={input} value={attempt} onChange={e=>{setResult(null);setAttempt(Number(e.target.value));}}><option value={0}>Select output</option>{detail?.attempts.filter(a=>a.card===card).map(a=><option key={a.id} value={a.id}>Output #{a.id} · {a.run_id ? "Run "+a.run_id : "Evidence only"}</option>)}</select></div>
      {card === "pairwise" && <Link className={button} href={scorecardHref(portfolio, "pairwise") + "#pairwise-validation"} onClick={onClose}>Review Pairwise validation</Link>}
      {card==="pairwise"&&result?.pair_counts&&<>
        <PairwiseCoverage result={result} market={portfolio}/>
        <details><summary>Compare Balanced with Full on saved finals</summary><button className={button} disabled={busy} onClick={()=>void perform(async()=>setPairTrials(await api.pairTrials()))}>Compare top five and basket actions</button>
        {pairTrials && (pairTrials.length ? <Grid rows={pairTrials}/> : <p>No saved final has a complete full round robin for this comparison.</p>)}</details>
        <button className={button} disabled={busy||pairwiseIsActive(result)} onClick={()=>void perform(async()=>{const repaired=await api.repairPairs(result.id);selectedOutput.current=repaired.id;setAttempt(repaired.id);setResult(repaired);setVersion(n=>n+1);})}>Repair missing evidence · no model charge</button>
        <button className={button} disabled={busy||pairwiseIsActive(result)||!(Number(pairBudget)>0)||!result.pair_counts||result.pair_counts.eligible<=result.pair_counts.judged} onClick={()=>void perform(async()=>{await launch("pairwise",result.id);setVersion(n=>n+1);})}>Judge eligible unresolved pairs</button>
      </>}
      {card==="pairwise"&&attempt>0&&<button className={button} disabled={busy||pairwiseIsActive(result)} onClick={()=>void perform(async()=>{const r=await api.recover(result?.id??attempt);selectedOutput.current=r.id;setVersion(n=>n+1);})}>Recheck saved responses · no model call</button>}
      {attempt>0&&<button className={button} disabled={busy} onClick={()=>void perform(async()=>{setResult(await api.result(attempt));})}>Refresh output</button>}
      {prompt&&<details><summary>LLM prompt · first batch</summary><pre className="max-h-80 overflow-auto whitespace-pre-wrap text-xs">{tradingViewText(prompt)}</pre></details>}
      {((card==="technical"&&broker==="india")||(card==="pairwise"&&shared(card)))&&<details><summary>Historical performance</summary><button className={button} disabled={busy} onClick={()=>void perform(async()=>setPerformance(await api.performance()))}>Evaluate saved decisions</button>
      {performance&&<><p>Top {performance.top_n} · {performance.benchmark}{performance.currency ? " · " + performance.currency : ""} · {performance.one_way_cost_bps} basis points per side · {performance.eligible_workflows} saved workflows evaluated. Returns require complete forward prices.</p>
      <Grid rows={performance.rows}/>{!!performance.coverage_aware_rows?.length && <details><summary>Performance with incomplete coverage</summary><Grid rows={performance.coverage_aware_rows}/></details>}</>}</details>}
      {card==="pairwise"&&detail&&<PairwiseStockScores key={attempt} result={result} stocks={detail.manifest.stocks} unresolved={detail.manifest.unresolved} loading={attempt>0&&!result}/>}
      {card==="technical"&&<TechnicalValidation key={id} read={api.technicalValidation} metrics={api.technicalMetrics} executions={broker==="india"?api.technicalExecutions:undefined} shadow={broker==="india"?api.technicalLegacyShadow:undefined}/>}
      {result&&<><p>{result.status} · {result.completed}/{result.jobs} model jobs · {result.scored??0} stocks scored</p>{card==="technical"?<TechnicalStockScores key={result.id} revision={id} result={result} market={broker==="india"?"india":"us"}
          onRecover={async outputId=>{const updated=await api.recover(outputId);selectedOutput.current=updated.id;setVersion(n=>n+1);return updated;}}
          onRetryCommentary={configuredTargets("technical").length ? async outputId=>{await launch("technical",outputId);setVersion(n=>n+1);} : undefined}/>:card==="threats"&&(broker==="india"||result.threat_version===2)?<ThreatStockScores onRefresh={id=>api.repairThreats(id)} key={result.id} result={result} onRecover={async id=>{const next=await api.recover(id);selectedOutput.current=next.id;setResult(next);return next;}} onRetry={async id=>{selectedOutput.current=await launch("threats",id);setVersion(n=>n+1);}}/>:card!=="pairwise"&&card!=="rebalance"&&<Grid rows={resultRows}/>}
        {card==="rebalance" && <>
          {result.rebalance_audit || result.rebalance_version===2 ? <RebalanceStockScores key={result.id} result={result}
            stocks={detail?.manifest.stocks} onShadowRead={api.rebalanceShadow} observation={{client, portfolio:broker}} onRecover={async id=>{
              const child=await api.recover(id);
              selectedOutput.current=child.id;setResult(child);setVersion(n=>n+1);
              return child;
            }}/> : <>
            <h3>Rebalance output</h3>
            {result.model_tables?.map(t=><section key={t.job_id}><h4>Slot {t.slot} · {t.model} · Job #{t.job_id}</h4><Grid rows={t.rows}/></section>)}
            <h3>Scores for Stage 4</h3><Grid rows={resultRows}/>
          </>}
          {result.rebalance_audit && !isScorecardRunning(result.status) &&
            (result.rebalance_audit.coverage.provisional+result.rebalance_audit.coverage.unassessed>0 ||
              result.rows.some(row=>Object.values((row.trade_gaps??{}) as Record<string,string[]>).some(fields=>fields.length))) &&
            <button type="button" className={button} disabled={busy} onClick={()=>perform(async()=>{await launch("rebalance",result.id);})}>
              Refresh evidence and repair missing fields
            </button>}
        </>}
        {!(card==="threats"&&(broker==="india"||result.threat_version===2))&&!!result.research_notices?.length&&<details><summary>Research source availability</summary><ul>{result.research_notices.map(n=><li key={n}>{n}</li>)}</ul></details>}
        {result.balanced_schedule&&<details><summary>Balanced schedule comparison</summary><Grid rows={[result.balanced_schedule]}/></details>}
        {result.cost_per_judgment_usd!=null&&<p>Estimated cost per judged pair: US${result.cost_per_judgment_usd.toFixed(5)}</p>}
        {!!result.order_checks?.length&&<details><summary>Reversed-order comparison results</summary><Grid rows={result.order_checks}/></details>}
        {!!result.recovered_pairs?.length&&<details><summary>Recovered comparisons</summary><Grid rows={result.recovered_pairs}/></details>}
        {!!result.errors?.length&&<details><summary>Job diagnostics</summary><Grid rows={result.errors}/></details>}</>}</section>}
    {stage==="actionables"&&<section className="space-y-3 py-3">
      {meanForSelection && <p>The final score averages the selected scorecards that scored each listing.</p>}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{reviewCards.map(c=><fieldset key={c} className="rounded-lg border p-2"><legend>{nameOf(c)}</legend>
        <label className="block">Output <select className={input} value={chosen[c]??0} onChange={e=>setChosen(p=>({...p,[c]:Number(e.target.value)}))}><option value={0}>Unassessed</option>{detail?.attempts.filter(a=>a.card===c).map(a=><option key={a.id} value={a.id}>#{a.id} · {a.run_id ? "Run "+a.run_id : "Evidence only"}</option>)}</select></label>
        {!meanForSelection && <>
        <label>Weight % <input className={input+" w-24"} type="number" step="any" min={0} max={100} value={policy.weights[c]} onChange={e=>setPolicy(p=>({...p,investor_profile:null,weights:{...p.weights,[c]:Number(e.target.value)}}))}/></label>
        {isCard(c)&&<label className="block text-sm"><input type="checkbox" checked={!!policy.factors[c]} onChange={e=>setPolicy(p=>{const f={...p.factors};if(e.target.checked)f[c]=Object.fromEntries(factors[c].map(k=>[k,1]));else delete f[c];return {...p,factors:f};})}/> Weight subsections</label>}
        {isCard(c)&&policy.factors[c]&&factors[c].map(k=><label className="flex justify-between gap-1 text-xs" key={k}>{k}<input className="w-14 border" type="number" min={0} step="any" value={policy.factors[c]?.[k]??0} onChange={e=>setPolicy(p=>({...p,factors:{...p.factors,[c]:{...p.factors[c],[k]:Number(e.target.value)}}}))}/></label>)}
        </>}
      </fieldset>)}</div>
      <button className={button} disabled={busy||!detail||detail.manifest.analysis_only} onClick={()=>void perform(()=>compute(true))}>Compare formulas on selected outputs</button>
      {comparison.length>0&&<details open><summary>Formula preview · same observed inputs</summary><Grid rows={comparison}/></details>}
      <button className={button} disabled={busy||!detail||detail.manifest.analysis_only} onClick={()=>void perform(()=>compute())}>Recalculate and save</button>
      {final?.attempts.technical && <button className={button} disabled={busy} onClick={()=>void perform(previewRecoveredScores)}>Preview recovered Technical scores</button>}
      {final && <button className={button} disabled={busy || !detail || detail.manifest.analysis_only || final.revision_id !== detail.id} onClick={()=>void perform(refreshSavedFinal)}>
        {refreshTechnical ? "Use saved 20-session Technical scores" : `Update final #${final.id} from saved recoveries · ₹0`}
      </button>}
      {final && recoveredPreview?.from===final.id && (recoveredPreview.basket ? <details open>
        <summary>Recovered Technical preview · Output #{recoveredPreview.basket.recovered_technical_output_id}</summary>
        <Grid rows={recoveredPreview.basket.rows.map(row=>({Listing:row.listing,"Technical /100":row.scores.technical,"Final /100":row.final,
          Coverage:row.status,Action:row.action,"Suggested units":row.suggested_units}))}/>
      </details> : <p role="status">No eligible Technical recovery for Final #{final.id}.</p>)}
      <select aria-label="Final revision" className={input} value={followLatest ? "latest" : finalId} onChange={e=>{
        setFollowLatest(e.target.value === "latest");
        if (e.target.value !== "latest") setFinalId(Number(e.target.value));
      }}>{workflowSequence && <option value="latest">Follow workflow #{workflowSequence}</option>}<option value={0}>Select saved revision</option>{detail?.finals.map(f=><option value={f.id} key={f.id}>Revision #{f.id}</option>)}</select>
      {followLatest && !final && <p role="status">Waiting for this run’s first usable scorecard.</p>}
      {final&&<>{!followLatest && cards.some(c=>chosen[c] && final.attempts[c]!==chosen[c])&&<p>Selected scorecard outputs have changed. Recalculate to save a new final.</p>}
      {!!final.pending_cards?.length && (broker === "indmoney_us"
        ? <p role="status" className="rounded-md border border-amber-200 bg-amber-50 p-2 text-amber-900">
          <strong>Provisional publication #{final.id}.</strong> Awaiting {final.pending_cards.map(nameOf).join(", ")}. Row coverage refers to the scorecards available in this revision.
        </p>
        : <p role="status">Results available. Waiting for {final.pending_cards.map(nameOf).join(", ")}.</p>)}
      <p>{final.pending_cards?.length ? "Provisional" : "Final"} #{final.id} · Scoring input revision #{final.revision_id} · {meanForFinal
        ? "Simple average of available scores for each listing"
        : Object.entries(final.available_weights ?? final.policy.weights).filter(([,w])=>w>0).map(([c,w])=>nameOf(c)+" "+fmt(w)+"%").join(" · ")}</p>
      <dl className="grid gap-2 rounded-lg border border-slate-200 p-3 text-sm sm:grid-cols-2">
        <div>
          <dt className="font-semibold">{final.pending_cards?.length
            ? "Complete coverage with available scorecards" : "Complete scorecard coverage"}</dt>
          <dd>{final.rows.filter(row => row.status === "Complete").length}/{final.rows.length}</dd>
        </div>
        {pinnedTightBase != null && <div>
          <dt className="font-semibold">Tight Base chart evidence · Output #{pinnedTightBase}</dt>
          <dd role="status">{chartText}</dd>
        </div>}
      </dl>
      {final.policy.rebalance_sizing_version && <p className="text-sm text-slate-600">Saved portfolio sizing policy v{final.policy.rebalance_sizing_version}</p>}
      {final.threats && <div className="space-y-1 rounded-lg border border-slate-200 p-3 text-sm">
        <p className="font-semibold">Threats evidence used by this final</p>
        <p>Assessment {final.threats.assessment_output_id == null ? "unavailable" : `#${final.threats.assessment_output_id}${final.threats.assessment_revision_id == null ? "" : ` · Stage 2 #${final.threats.assessment_revision_id}`}${final.threats.assessment_as_of ? ` · cutoff ${formatApiTimestamp(final.threats.assessment_as_of)}` : ""}`}</p>
        <p>Scoring {final.threats.scoring_output_id == null ? "unavailable" : `from output #${final.threats.scoring_output_id} · ${final.threats.scoring_freshness}${final.threats.scoring_as_of ? ` · cutoff ${formatApiTimestamp(final.threats.scoring_as_of)}` : ""}`}. Assigned weight {fmt(final.threats.assigned_weight)}% · available weight {fmt(final.threats.available_weight)}%.</p>
      </div>}
      <Grid added={{ after: "Listing", bodyId: protection.bodyId, columns: protection.columns, cells: row =>
        protection.cells(protectionRows.get(String(row.Listing)) ?? { listing: String(row.Listing) }) }}
        rows={final.rows.map(r=>({"Rank":r.rank,"Listing":r.listing,"Name":broker === "indmoney_us" ? usCompanyNameForDisplay(r.name) : r.name,"Origin":r.origin,"Current units":r.units,...Object.fromEntries(Object.entries(r.scores).map(([c,v])=>[c === "technical" && twentySessionFinal ? "Technical (20-session) /100" : nameOf(c),v])),...(r.threats?{"Threats assessment":r.threats.assessment_status,"Verified risk categories":r.threats.verified_categories,"Verified severe event":r.threats.severe?"Yes":"—","Threats freshness":r.threats.scoring_freshness,"Threats effective weight %":r.threats.effective_weight}:{}),
        "Weighted contributions":Object.fromEntries(Object.entries(r.contributions).map(([c,v])=>[nameOf(c),v])),
        ...(meanForFinal ? {"Scorecards used":Object.values(r.scores).filter(score => score != null).length} : {"Available weight %":r.available_weight}),
        "Final /100":r.final,"Coverage":r.status,"Action":r.action,"Suggested units":r.suggested_units,"Sizing / eligibility":r.sizing_reason,
        ...(r.sizing_plan && {"Planned amount":formatRebalanceMoney(r.sizing_plan.gross_amount,r.sizing_plan.currency),
          "Sizing price":formatRebalanceMoney(r.sizing_plan.price,r.sizing_plan.currency),
          "Sizing price as of":r.sizing_plan.price_as_of ? formatApiTimestamp(r.sizing_plan.price_as_of) : null,
          "Sizing details":r.sizing_plan})}))}/>
      {final.rebalance_sizing_shadow?.review_only && <details className="rounded-lg border border-slate-200 p-3 text-sm">
        <summary className="cursor-pointer font-semibold">Portfolio sizing comparison v{final.rebalance_sizing_shadow.version} · Review only</summary>
        <Grid rows={final.rebalance_sizing_shadow.rows.map(r=>{
          const saved=final.rows.find(row=>row.listing===r.listing);
          const plan=r.sizing_plan;
          return {"Listing":r.listing,"Rule-based action":r.action,"Coverage":r.status,
            "Saved units":saved?.suggested_units,"Rule-based units":r.suggested_units,
            "Planned amount":plan ? formatRebalanceMoney(plan.gross_amount,plan.currency) : null,
            "Sizing / eligibility":r.sizing_reason,"Sizing details":plan};
        })}/>
      </details>}
      <div className="flex gap-2">{cards.filter(c=>final.attempts[c]).map(c=><button className={button} key={c} onClick={()=>{selectedOutput.current=final.attempts[c]!;setStage(c);}}>{titles[c]} #{final.attempts[c]}</button>)}</div></>}
    </section>}
    </div>
    {protection.popup}
  </dialog>;
}

