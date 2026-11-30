"use client";

import { useEffect, useState, type ReactNode } from "react";
import { CredxPopup } from "@/components/BasketMetricPopup";
import { ScorecardInputs } from "@/components/screeners/ScorecardInputs";
import { WorkflowTileHeader } from "@/components/shared/WorkflowTileMenu";
import { boardApi, libraryPath, type Board } from "@/lib/scorecardBoard";
import { scorecardApi, type CardResult } from "@/lib/independentScorecards";
import { URLs } from "@/lib/urls";
import type { apiService } from "@/services/api";
import { Grid } from "@/app/console/dashboard/_components/ScorecardResultGrid";
import { StageOutput } from "./bottomFishing/StageOutput";
import { ScoreCalculation } from "./bottomFishing/ScoreCalculation";
import { date, route, titles } from "./bottomFishing/model";

type Attempt = NonNullable<Board["latest"]>[string];
type Client = typeof apiService;
const scorePage = route + "/score";
const panels = ["Inputs", "Models", "Prompt", "Saved output", "Duration", "Calculation"] as const;
type Panel = typeof panels[number];

function Evidence({panel, client, last}: {panel: Panel; client: Client; last?: Attempt}) {
  const [result, setResult] = useState<CardResult>();
  const [prompt, setPrompt] = useState<string>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const attemptId = last?.id;

  useEffect(() => {
    let current = true;
    async function load() {
      if (panel === "Prompt") {
        const method = await boardApi(client).method("bottom");
        if (current) setPrompt(method.prompt);
      } else if (attemptId && (panel === "Saved output" || panel === "Calculation")) {
        const saved = await scorecardApi(client, "india").result(attemptId);
        if (current) setResult(saved);
      }
    }
    void load().catch(reason => { if (current) setError(String(reason)); });
    return () => { current = false; };
  }, [panel, client, attemptId, retry]);

  if (error) return <p role="alert">{error} <button className="underline" onClick={() => {setError(""); setRetry(n => n + 1);}}>Retry</button></p>;
  if (panel === "Inputs") return <ScorecardInputs strategy="og" card="bottom"/>;
  if (panel === "Models") return <p>Bottom Fishing uses eight rules-based factors. LLM calls and model cost are both zero.</p>;
  if (panel === "Prompt") return prompt ? <p>{prompt}</p> : <p role="status">Loading scoring instructions…</p>;
  if (!last) return <p>No OGS Bottom Fishing run has been saved yet.</p>;
  if (panel === "Duration") return <dl className="space-y-2">
    <div><dt>Started (IST)</dt><dd>{date(last.started_at)}</dd></div>
    <div><dt>Elapsed time</dt><dd>{last.duration_seconds == null ? "Awaiting recorded duration" : last.duration_seconds + " seconds"}</dd></div>
  </dl>;
  if (!result) return <p role="status">Loading saved scores…</p>;
  if (result.error && !result.rows.length) return <p role="alert">{result.error}</p>;
  const output = result.native_output;
  if (panel === "Calculation") {
    if (!output?.state.rows?.length) return <p>No factor breakdown was recorded for this run.</p>;
    return <ul className="space-y-2">{output.state.rows.map(row => <li key={row.symbol}>
      {row.symbol} · <ScoreCalculation row={row} output={output}/>
    </li>)}</ul>;
  }
  if (output) return <StageOutput stage="score" output={output}/>;
  if (!result.rows.length) return <p>No saved scores are available for this run.</p>;
  return <Grid rows={result.rows.map(row => (row.output as Record<string, unknown> | undefined) ?? {
    Listing: row.listing, "Score /100": row.score, Coverage: row.coverage,
  })}/>;
}

export function OgBottomScorecardHeader({client, status, last, onStockFlow}: {
  client: Client; status: ReactNode; last?: Attempt; onStockFlow: () => void;
}) {
  const [panel, setPanel] = useState<Panel | null>(null);
  return <>
    <WorkflowTileHeader tileId="card/bottom" title={titles.score} status={status} openStage={{href:scorePage}} actions={[
      ...panels.map(label => ({label, onSelect: () => setPanel(label)})),
      {label:"Stock Flow", onSelect:onStockFlow},
      {label:"History", href:URLs.routes.console.autoRebalanceRuns("zerodha")},
      {label:"Scorecard history", href:scorePage + "?view=scorecard-history"},
      {label:"Scorecard controls", href:libraryPath + "/bottom#inputs"},
      {label:"Weights", href:scorePage + "?view=weights"},
    ]}/>
    {panel && <CredxPopup title={titles.score + " · " + panel} eyebrow="OG Strategy / Scorecards" wide
      footerNote={last && ["Saved output", "Duration", "Calculation"].includes(panel) ? "Workflow #" + last.sequence : null}
      footer={<button type="button" onClick={() => setPanel(null)}>Done</button>} onClose={() => setPanel(null)}>
      <Evidence key={panel + "/" + (last?.id ?? "")} panel={panel} client={client} last={last}/>
    </CredxPopup>}
  </>;
}
