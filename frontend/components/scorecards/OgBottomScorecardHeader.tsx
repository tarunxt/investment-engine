"use client";

import { useEffect, useState, type ReactNode } from "react";
import { CredxPopup } from "@/components/BasketMetricPopup";
import { ScorecardInputs } from "@/components/screeners/ScorecardInputs";
import { WorkflowTileHeader } from "@/components/shared/WorkflowTileMenu";
import type { ComponentProps } from "react";
import { boardApi, libraryPath, usLibraryPath, type Board, type BoardMarket } from "@/lib/scorecardBoard";
import { scorecardApi, type CardResult } from "@/lib/independentScorecards";
import { URLs } from "@/lib/urls";
import type { apiService } from "@/services/api";
import { BottomScoreResults } from "./bottomFishing/BottomScoreResults";
import { date, route, scoreAttemptPath, titles } from "./bottomFishing/model";

type Attempt = NonNullable<Board["latest"]>[string];
type Client = typeof apiService;
const scorePage = route + "/score";
const panels = ["Inputs", "Models", "Scoring rules", "Saved output", "Duration", "Calculation", "Stock Flow"] as const;
type Panel = typeof panels[number];

function Evidence({panel, client, last, market}: {panel: Panel; client: Client; last?: Attempt; market: BoardMarket}) {
  const [result, setResult] = useState<CardResult>();
  const [prompt, setPrompt] = useState<string>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const attemptId = last?.id;

  useEffect(() => {
    let current = true;
    async function load() {
      if (panel === "Scoring rules" || (panel === "Inputs" && market === "indmoney_us")) {
        const method = await boardApi(client, market).method("bottom");
        if (current) setPrompt(panel === "Inputs" ? method.inputs : method.prompt);
      } else if (attemptId && (panel === "Saved output" || panel === "Calculation" || panel === "Stock Flow")) {
        const saved = await scorecardApi(client, market).result(attemptId);
        if (current) setResult(saved);
      }
    }
    void load().catch(reason => { if (current) setError(String(reason)); });
    return () => { current = false; };
  }, [panel, client, attemptId, last?.status, market, retry]);

  if (error) return <p role="alert">{error} <button className="underline" onClick={() => {setError(""); setRetry(n => n + 1);}}>Retry</button></p>;
  if (panel === "Inputs" && market === "india") return <ScorecardInputs strategy="og" card="bottom"/>;
  if (panel === "Models") return <p>Bottom Fishing uses {market === "india" ? "eight " : ""}rules-based factors. LLM calls and model cost are both zero.</p>;
  if (panel === "Scoring rules" || panel === "Inputs") return prompt ? <p>{prompt}</p> : <p role="status">Loading scoring instructions…</p>;
  if (!last) return <p>No Bottom Fishing attempt is saved for the selected workflow.</p>;
  if (panel === "Duration") return <dl className="space-y-2">
    <div><dt>Started (IST)</dt><dd>{date(last.started_at)}</dd></div>
    <div><dt>Elapsed time</dt><dd>{last.duration_seconds == null ? "Awaiting recorded duration" : last.duration_seconds + " seconds"}</dd></div>
  </dl>;
  if (!result) return <p role="status">Loading saved scores…</p>;
  return <BottomScoreResults result={result} market={market}
    view={panel === "Calculation" ? "calculations" : panel === "Stock Flow" ? "flow" : "scores"}/>;
}

export function OgBottomScorecardHeader({client, status, last, onStockFlow, market = "india", disclosure, remove}: {
  client: Client; status: ReactNode; last?: Attempt; onStockFlow: () => void; market?: BoardMarket;
} & Pick<ComponentProps<typeof WorkflowTileHeader>, "disclosure" | "remove">) {
  const [panel, setPanel] = useState<Panel | null>(null);
  const india = market === "india";
  const methodology = (india ? libraryPath : usLibraryPath) + "/bottom";
  const history = URLs.routes.console.autoRebalanceRuns(india ? "zerodha" : "indmoneyUs");
  const attempt = last ? scoreAttemptPath(market, last.id) : undefined;
  return <>
    <WorkflowTileHeader tileId="card/bottom" title={titles.score} status={status} disclosure={disclosure} remove={remove}
      openStage={{href:attempt ?? (india ? scorePage : methodology)}} actions={[
      ...panels.map(label => ({label, onSelect: () => setPanel(label)})),
      {label:"Workflow stock flow", onSelect:onStockFlow},
      {label:"History", href:history},
      {label:"Scorecard controls", href:methodology + "#inputs"},
      ...(india ? [{label:"Weights", href:scorePage + "?view=weights"}] : []),
    ]}/>
    {panel && <CredxPopup title={titles.score + " · " + panel} eyebrow={india ? "OG Strategy / Scorecards" : "IndMoney US / OG Strategy"} wide
      footerNote={last && ["Saved output", "Duration", "Calculation", "Stock Flow"].includes(panel) ? "Workflow #" + last.sequence + " · Scorecard attempt #" + last.id : null}
      footer={<button type="button" onClick={() => setPanel(null)}>Done</button>} onClose={() => setPanel(null)}>
      <Evidence key={panel + "/" + (last?.id ?? "")} panel={panel} client={client} last={last} market={market}/>
    </CredxPopup>}
  </>;
}
