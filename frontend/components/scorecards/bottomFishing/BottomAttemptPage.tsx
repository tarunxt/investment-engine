"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { useAuth } from "@/hooks/useAuth";
import { scorecardApi, type CardResult } from "@/lib/independentScorecards";
import { boardApi, type BoardMarket, type Method } from "@/lib/scorecardBoard";
import { readScorecardTab, scorecardDetailHref } from "@/lib/scorecardNavigation";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { apiService } from "@/services/api";
import { scorecardButton, scorecardPage, scorecardPanel, Status } from "../ScorecardPresentation";
import { BottomScoreResults } from "./BottomScoreResults";
import { date, titles } from "./model";
import { bottomResearchLink } from "./researchModel";
import { StageHeader } from "./StageHeader";
import { StageEvidence } from "@/components/shared/WorkflowStageNavigation";
import { ScorecardStageLaunch } from "../ScorecardStageLaunch";
import { ScorecardDetailTabs } from "../ScorecardDetailTabs";
import { formatScorecardTime, ScorecardAttemptHistory, useScorecardHistory } from "../ScorecardAttemptHistory";

export function BottomAttemptPage({attempt, market, section}:{attempt:number; market:BoardMarket; section?:string}) {
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const {user} = useAuth();
  return owner && owner.id === user?.id
    ? <Attempt key={`${owner.generation}/${market}/${attempt}`} attempt={attempt} market={market} owner={owner} section={section} account={user.full_name || user.username}/>
    : <p role="status">Loading account…</p>;
}

function Attempt({attempt, market, owner, section, account}:{
  attempt:number; market:BoardMarket; owner:WorkflowOwner; section?:string; account:string;
}) {
  const tab = readScorecardTab(section);
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const history = useScorecardHistory(client, market, "bottom");
  const [method, setMethod] = useState<Method>();
  const [methodError, setMethodError] = useState("");
  const needMethod = tab === "inputs" || tab === "prompts" || tab === "scoring";
  useEffect(() => {
    if (!needMethod) return;
    let active = true;
    boardApi(client, market).method("bottom").then(data => { if (active) { setMethod(data); setMethodError(""); } })
      .catch(reason => { if (active) setMethodError(String(reason)); });
    return () => { active = false; };
  }, [client, market, needMethod]);
  const [result, setResult] = useState<CardResult>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const api = scorecardApi(client, market);
    let active = true;
    let refresh: ReturnType<typeof setTimeout> | undefined;
    async function load() {
      try {
        const saved = await api.result(attempt) as CardResult & {card?:string};
        if (!active) return;
        if (saved.card !== "bottom") throw new Error("This attempt does not belong to the Bottom Fishing Scorecard.");
        setResult(saved);
        setError("");
        if (["queued", "pending", "scheduled", "processing", "running"].includes(saved.status)) refresh = setTimeout(load, 5_000);
      } catch (reason) {
        if (active) setError(String(reason));
      }
    }
    void load();
    return () => { active = false; clearTimeout(refresh); };
  }, [attempt, market, client, retry]);
  const india = market === "india";
  const base = india ? "/console/zerodha" : "/console/indmoney-us";
  const attemptPath = base + "/bottom-fishing/attempts/";
  const entry = history.runs?.find(run => run.id === attempt);
  const source = result?.native_output;
  return <div className={scorecardPage}>
    <StageHeader heading={titles.score + " · Attempt #" + attempt}
      workflow={{label:india ? "Zerodha workflow" : "IndMoney US workflow", href:base + (india ? "#india-workflow" : "/rebalance")}}
      home={{label:india ? "Zerodha India" : "IndMoney US", href:base}}/>
    <ScorecardDetailTabs current={tab} ruleBased href={next => scorecardDetailHref(attemptPath + attempt, next)}/>
    {error && <p role="alert">{error} <button type="button" className={scorecardButton} onClick={() => setRetry(n => n + 1)}>Retry</button></p>}
    <div className="flex flex-wrap items-center gap-3 text-sm">
      {tab === "output" && <Link className={scorecardButton} href={bottomResearchLink(market, "og", attempt)}>Validation &amp; Performance</Link>}
      {result && <><Status value={result.status}/>{result.revision_id && <span>Input revision #{result.revision_id}</span>}
        {result.as_of && <span>Evidence cutoff {date(result.as_of)} IST</span>}
        {result.recovered_from && <Link className="text-indigo-700 underline" href={`${base}/bottom-fishing/attempts/${result.recovered_from}`}>Recovered from attempt #{result.recovered_from}</Link>}</>}
    </div>
    {tab === "history" && <ScorecardAttemptHistory history={history} href={id => attemptPath + id}/>}
    {(tab === "output" || tab === "flow") && (result
      ? <BottomScoreResults result={result} market={market} view={tab === "flow" ? "flow" : "scores"}/>
      : !error && <p role="status">Loading saved scorecard attempt…</p>)}
    {tab !== "history" && tab !== "output" && tab !== "flow" && <section className={scorecardPanel + " space-y-3"}>
      {tab === "inputs" && <>
        <h2 className="text-lg font-semibold">Inputs</h2>
        {result?.input_count != null && <p>{result.input_count} listings in the saved input</p>}
        {source?.settings?.weights && <dl className="grid grid-cols-2 gap-2 text-sm">{Object.entries(source.settings.weights).map(([factor, weight]) =>
          <div key={factor}><dt>{factor.replaceAll("_", " ")}</dt><dd>{weight}%</dd></div>)}</dl>}
        {method && <p className="whitespace-pre-wrap">{method.inputs}</p>}
      </>}
      {tab === "models" && <><h2 className="text-lg font-semibold">Models</h2><p>Rules-based scorecard · 0 model calls</p></>}
      {(tab === "prompts" || tab === "scoring") && <>
        <h2 className="text-lg font-semibold">Scoring &amp; Weights</h2>
        {method && <pre className="whitespace-pre-wrap rounded-lg bg-slate-50 p-4 text-sm leading-6">{method.prompt}</pre>}
        {source?.settings?.weights && <dl className="grid grid-cols-2 gap-2 text-sm">{Object.entries(source.settings.weights).map(([factor, weight]) =>
          <div key={factor}><dt>{factor.replaceAll("_", " ")}</dt><dd>{weight}%</dd></div>)}</dl>}
      </>}
      {tab === "coverage" && <StageEvidence title="Data Coverage" rows={[
        ["Inputs", result?.input_count], ["Returned", result?.rows.length],
        ["Scored", result?.rows.filter(row => row.score != null).length], ["Evidence cutoff", result?.as_of],
      ]}>{result && <BottomScoreResults result={result} market={market} view="flow"/>}</StageEvidence>}
      {needMethod && !method && (methodError ? <p role="alert">{methodError}</p> : <p role="status">Loading scorecard methodology…</p>)}
      {tab === "duration" && <>
        <h2 className="text-lg font-semibold">Run Details</h2>
        {result?.error && <p role="alert">{result.error}</p>}
        {entry?.started_at && <p>Started {formatScorecardTime(entry.started_at)}</p>}
        {entry?.completed_at && <p>Finished {formatScorecardTime(entry.completed_at)}</p>}
        {result?.attempt_elapsed_seconds != null
          ? <p>Elapsed {result.attempt_elapsed_seconds.toLocaleString("en-IN", { maximumFractionDigits: 2 })} seconds</p>
          : result && !entry?.started_at && !entry?.completed_at && <p>Timing was unavailable for this attempt.</p>}
      </>}
      {tab === "account" && <><h2 className="text-lg font-semibold">{account}</h2>
        <Link href={base} className="text-indigo-700 underline">View your portfolio</Link></>}
    </section>}
    {tab === "duration" && result && <ScorecardStageLaunch client={client} market={market} card="bottom"
      revisionId={result.revision_id} href={id => attemptPath + id}/>}
  </div>;
}
