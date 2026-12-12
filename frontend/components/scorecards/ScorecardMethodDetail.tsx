"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { Grid } from "@/app/console/dashboard/_components/ScorecardResultGrid";
import { isCard, scorecardApi, type CardResult, type SourceDetail } from "@/lib/independentScorecards";
import { csvScorecardId, isCsvScorecard, playbookScorecardScans, sourceLabels, type BoardMarket, type Definition, type Method } from "@/lib/scorecardBoard";
import { readScorecardTab, scorecardDetailHref, scorecardHref } from "@/lib/scorecardNavigation";
import { StageEvidence } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import type { apiService } from "@/services/api";
import { ScorecardAttemptHistory, formatScorecardTime, useScorecardHistory } from "./ScorecardAttemptHistory";
import { CsvSavedCalculationPopup, csvCalculationTrigger, type CsvCalculationSelection } from "./CsvCalculationPopup";
import { CsvScorecardInputs } from "./CsvScorecardInputs";
import { ScorecardDetailTabs } from "./ScorecardDetailTabs";
import { scorecardPanel, Status } from "./ScorecardPresentation";
import { BottomScoreResults } from "./bottomFishing/BottomScoreResults";
import { ScorecardStageLaunch } from "./ScorecardStageLaunch";

export function ScorecardMethodDetail({ method, definition, market, account, client, path, section, attempt, sequence, inputs, weights }: {
  method: Method;
  definition?: Definition;
  market: BoardMarket;
  account: string;
  client: typeof apiService;
  path: string;
  section?: string;
  attempt?: number;
  sequence?: number;
  inputs?: ReactNode;
  weights?: ReactNode;
}) {
  const tab = readScorecardTab(section, "inputs");
  const history = useScorecardHistory(client, market, method.id);
  const runs = sequence ? history.runs?.filter(row => row.sequence === sequence) : history.runs;
  const run = attempt ? runs?.find(row => row.id === attempt) : runs?.[0];
  const workflow = sequence ?? run?.sequence;
  const runId = run?.id;
  const [calculation, setCalculation] = useState<CsvCalculationSelection>();
  const [result, setResult] = useState<CardResult>();
  const [error, setError] = useState("");
  useEffect(() => { setCalculation(undefined); }, [runId, tab]);
  const showResult = ["output", "flow", "duration", "models", "coverage", "scoring"].includes(tab);
  useEffect(() => {
    let active = true;
    setResult(undefined);
    setError("");
    if (showResult && runId) {
      scorecardApi(client, market).result(runId).then(data => { if (active) setResult(data); })
        .catch(reason => { if (active) setError(String(reason)); });
    }
    return () => { active = false; };
  }, [client, market, runId, showResult]);

  const saved = result?.id === runId ? result : undefined;
  const [csvInput, setCsvInput] = useState<SourceDetail>();
  const csv = isCsvScorecard(method.id);
  const scan = playbookScorecardScans[method.id];
  const revisionId = csv && tab === "inputs" ? run?.revision_id : null;
  const frozenInputs = csvInput && csvInput.id === revisionId ? csvInput.manifest : undefined;
  const runParameters = frozenInputs?.run_parameters;
  useEffect(() => {
    if (!revisionId) return;
    let active = true;
    scorecardApi(client, market).read(revisionId, method.id)
      .then(data => { if (active) setCsvInput(data); })
      .catch(() => { if (active) setCsvInput(undefined); });
    return () => { active = false; };
  }, [client, market, method.id, revisionId]);
  const rules = method.id === "bottom" || csv;
  const back = market === "india" ? "/console/zerodha" : "/console/indmoney-us";
  const attemptsHref = (id: number) => method.id === "bottom"
    ? back + "/bottom-fishing/attempts/" + id
    : scorecardDetailHref(path, "output", id, sequence);
  const empty = history.error ? <p role="alert">{history.error} <button className="underline" onClick={history.reload}>Retry</button></p>
    : !history.runs ? <p role="status">Loading scorecard history…</p>
    : attempt && !run ? <p>That attempt is unavailable for this scorecard.</p>
    : !run ? <p>{sequence ? `No saved attempt for workflow #${sequence} yet.` : "No saved attempts yet."}{" "}
      {sequence && <button type="button" className="underline" onClick={history.reload}>Refresh attempts</button>}</p>
    : error ? <p role="alert">{error}</p> : <p role="status">Loading attempt #{run.id}…</p>;

  return <>
    <ScorecardDetailTabs current={tab} ruleBased={rules} href={next => scorecardDetailHref(path, next, attempt, sequence)}/>
    {workflow != null && <p className="text-sm text-slate-600">Workflow #{workflow}</p>}
    {tab === "duration" && (!sequence || run) && (isCard(method.id) ? <div id="run-stage" className="scroll-mt-24">
      <Link className="text-indigo-700 underline" href={scorecardHref(market === "india" ? "zerodha" : "indmoneyUs", method.id, run?.sequence, "duration") + "#run-stage"}>Run This Stage</Link>
    </div> : <ScorecardStageLaunch client={client} market={market} card={method.id} revisionId={run?.revision_id} href={attemptsHref}/>)}
    {tab === "history" ? <ScorecardAttemptHistory history={{ ...history, runs }} href={attemptsHref}/>
      : <section id={tab} className={scorecardPanel + " space-y-4"}>
        {tab === "inputs" && <>
          <h2 className="text-lg font-semibold">Inputs</h2>
          {runParameters?.csv ? <div className="space-y-1 text-sm text-slate-700">
            <p className="break-all font-medium">{runParameters.csv.filename}</p>
            <p>Stage 3 input revision #{revisionId} · {runParameters.csv.records ?? runParameters.eligible} listings in the shared run file</p>
            {runParameters.csv.data_as_of && <p>Captured {formatScorecardTime(runParameters.csv.data_as_of)}</p>}
            {runParameters.csv.uploaded_at && <p>Saved {formatScorecardTime(runParameters.csv.uploaded_at)}</p>}
            <p>Open a score in Results to inspect the saved inputs for that listing.</p>
          </div> : <>
            {definition?.sources.map(source => <p key={source} className="text-sm">{sourceLabels[source]}</p>)}
            <p className="whitespace-pre-wrap">{method.inputs}</p>
            {inputs}
            {frozenInputs && <CsvScorecardInputs manifest={frozenInputs} market={market === "india" ? "india" : "us"} scan={scan}/>}
          </>}
        </>}
        {tab === "coverage" && (saved ? <StageEvidence title="Data Coverage" rows={[
          ["Input listings", saved.input_count], ["Listings returned", saved.rows.length],
          ["Scored", saved.rows.filter(row => row.score != null).length], ["Evidence cutoff", saved.as_of],
        ]}>
          <Grid rows={saved.rows.map(row => ({ Listing: row.listing, Coverage: row.coverage, Reason: row.reason }))}/>
        </StageEvidence> : empty)}
        {tab === "models" && <>
          <h2 className="text-lg font-semibold">Models</h2>
          {rules ? <p>Rules-based scorecard · 0 model calls</p>
            : run?.targets.length ? <ul className="list-disc pl-5">{run.targets.map((target, index) =>
              <li key={index}>{target.provider} · {target.model}</li>)}</ul>
            : definition ? <p>Configured model · {definition.target.provider} · {definition.target.model}</p>
            : saved?.model_tables?.length ? <ul className="list-disc pl-5">{saved.model_tables.map(table =>
              <li key={table.job_id}>{table.model}</li>)}</ul>
            : <p>Model details are available on the workflow’s scorecard run when recorded.</p>}
        </>}
        {(tab === "prompts" || tab === "scoring") && <>
          <h2 className="text-lg font-semibold">{rules || tab === "scoring" ? "Scoring & Weights" : "Prompt template"}</h2>
          <pre className="whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-4 text-sm leading-6">{method.prompt}</pre>
          {saved?.weights && <p className="text-sm">Saved weights · {Object.entries(saved.weights).map(([name,value]) => name + " " + value).join(" · ")}</p>}
          {rules && !attempt && !sequence && weights}
        </>}
        {tab === "output" && <>
          <h2 className="text-lg font-semibold">Results</h2>
          {saved ? <>
            <p className="flex flex-wrap items-center gap-3">Attempt #{saved.id} <Status value={saved.status}/></p>
            {saved.error && <p role="alert">{saved.error}</p>}
            {method.id !== "bottom" && <StageCsvExport name={method.id + "-" + saved.id}
              rows={saved.rows.map(row => ({ Listing: row.listing, "Score /100": row.score, Coverage: row.coverage,
                ...row.output as Record<string, unknown> | undefined }))}/>}
            {csv && saved.rows.length > 0 && <p className="text-sm text-slate-600">Select a factor or total score to open its Score Breakdown.</p>}
            {method.id === "bottom" ? <BottomScoreResults result={saved} market={market}/>
              : saved.rows.length ? <Grid rows={saved.rows.map(row => Object.keys(row.output ?? {}).length
                ? row.output as Record<string, unknown> : { Listing: row.listing, "Score /100": row.score, Coverage: row.coverage })}
                renderCell={(column, row) => {
                  const factor = method.calculated_columns?.[column];
                  const listing = row.Listing;
                  const value = row[column];
                  if (!factor || typeof listing !== "string" || typeof value !== "number") return undefined;
                  return <button type="button" className={csvCalculationTrigger} aria-haspopup="dialog"
                    aria-label={"Calculate " + column + " for " + listing}
                    onClick={() => setCalculation({ listing, column, factor: factor === "total" ? undefined : factor })}>
                    {value.toFixed(2)}
                  </button>;
                }}/>
              : <p>{saved.no_matches ? "Chart coverage complete. Zero qualifying listings." : "No listings were recorded for this attempt."}</p>}
          </> : <>{empty}<p className="text-sm text-slate-600">Output columns include {method.columns.join(", ")}.</p></>}
        </>}
        {tab === "duration" && <>
          <h2 className="text-lg font-semibold">Run Details</h2>
          {run ? <>
            <p>Attempt #{run.id}</p>
            <p>Status · {run.status}</p>
            {saved?.error && <p role="alert">{saved.error}</p>}
            {run.started_at && <p>Started {formatScorecardTime(run.started_at)}</p>}
            {run.completed_at && <p>Finished {formatScorecardTime(run.completed_at)}</p>}
            {saved?.attempt_elapsed_seconds != null
              ? <p>Elapsed {saved.attempt_elapsed_seconds.toLocaleString("en-IN", { maximumFractionDigits: 2 })} seconds</p>
              : !run.started_at && !run.completed_at && <p>Timing was unavailable for this attempt.</p>}
          </> : empty}
        </>}
        {tab === "flow" && <>
          <h2 className="text-lg font-semibold">Stock Flow</h2>
          {method.id === "bottom" && saved ? <BottomScoreResults result={saved} market={market} view="flow"/>
            : saved ? <>
              {saved.revision_id && <p>Stage 2 input revision #{saved.revision_id}</p>}
              {method.id === csvScorecardId && <p>Sources · CSV Screener and Stage 1 holdings</p>}
              {scan && <p>{method.inputs}</p>}
              <p>{saved.rows.length} listings returned · {saved.scored ?? saved.rows.filter(row => row.score != null).length} scored</p>
              {saved.rows.length > 0 && <Grid rows={saved.rows.map(row => ({ Listing: row.listing,
                "Score /100": row.score, Coverage: row.coverage, ...(row.reason ? { Reason: row.reason } : {}) }))}/>}
            </> : empty}
        </>}
        {tab === "account" && <>
          <h2 className="text-lg font-semibold">{account}</h2>
          <p>{market === "india" ? "Zerodha India" : "IndMoney US"}</p>
          <Link href={back} className="text-indigo-700 underline">View your portfolio</Link>
        </>}
      </section>}
    {calculation && saved && tab === "output" && <CsvSavedCalculationPopup selection={calculation}
      key={saved.id + "/" + calculation.listing + "/" + calculation.column}
      attempt={saved.id} market={market} client={client} onClose={() => setCalculation(undefined)}/>}
  </>;
}
