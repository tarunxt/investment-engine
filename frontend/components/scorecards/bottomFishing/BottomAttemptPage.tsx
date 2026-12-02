"use client";

import Link from "next/link";
import { useEffect, useState, useSyncExternalStore } from "react";
import { useAuth } from "@/hooks/useAuth";
import { scorecardApi, type CardResult } from "@/lib/independentScorecards";
import type { BoardMarket } from "@/lib/scorecardBoard";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { apiService } from "@/services/api";
import { scorecardButton, scorecardPage, Status } from "../ScorecardPresentation";
import { BottomScoreResults } from "./BottomScoreResults";
import { date, titles } from "./model";
import { bottomResearchLink } from "./researchModel";
import { StageHeader } from "./StageHeader";

export function BottomAttemptPage({attempt, market}:{attempt:number; market:BoardMarket}) {
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const {user} = useAuth();
  return owner && owner.id === user?.id
    ? <Attempt key={`${owner.generation}/${market}/${attempt}`} attempt={attempt} market={market} owner={owner}/>
    : <p role="status">Loading account…</p>;
}

function Attempt({attempt, market, owner}:{attempt:number; market:BoardMarket; owner:WorkflowOwner}) {
  const [result, setResult] = useState<CardResult>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const api = scorecardApi(workflowOwnedApi(apiService, owner), market);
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
  }, [attempt, market, owner, retry]);
  const india = market === "india";
  const base = india ? "/console/zerodha" : "/console/indmoney-us";
  return <div className={scorecardPage}>
    <StageHeader heading={titles.score + " · Attempt #" + attempt}
      workflow={{label:india ? "Zerodha workflow" : "IndMoney US workflow", href:base + (india ? "#india-workflow" : "/rebalance")}}
      home={{label:india ? "Zerodha India" : "IndMoney US", href:base}}/>
    {error && <p role="alert">{error} <button type="button" className={scorecardButton} onClick={() => setRetry(n => n + 1)}>Retry</button></p>}
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <Link className={scorecardButton} href={bottomResearchLink(market, "og", attempt)}>Validation and performance</Link>
      {result && <><Status value={result.status}/>{result.revision_id && <span>Input revision #{result.revision_id}</span>}
        {result.as_of && <span>Evidence cutoff {date(result.as_of)} IST</span>}
        {result.recovered_from && <Link className="text-indigo-700 underline" href={`${base}/bottom-fishing/attempts/${result.recovered_from}`}>Recovered from attempt #{result.recovered_from}</Link>}</>}
    </div>
    {result ? <BottomScoreResults result={result} market={market}/>
      : !error && <p role="status">Loading saved scorecard attempt…</p>}
  </div>;
}
