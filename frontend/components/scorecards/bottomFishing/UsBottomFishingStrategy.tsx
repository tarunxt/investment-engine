"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import { useAuth } from "@/hooks/useAuth";
import { ScreenerLane } from "@/components/screeners/ScreenerLane";
import { useScreenerLibrary } from "@/components/screeners/useScreenerLibrary";
import { WorkflowDetailTile } from "@/components/shared/WorkflowDetailTile";
import { RuleTileMetrics } from "@/components/shared/RuleTileMetrics";
import { StageEvidence, WorkflowStageTabs } from "@/components/shared/WorkflowStageNavigation";
import { StageCsvExport } from "@/components/shared/StageCsvExport";
import { StageRunComparison } from "@/components/shared/StageRunComparison";
import { readStageSection, stageSectionHref, type StageSection } from "@/lib/workflowStageNavigation";
import { boardApi } from "@/lib/scorecardBoard";
import { csvHref, type CsvSummary } from "@/components/screeners/csvScreener";
import { FrozenPortfolioCsv } from "@/components/screeners/PortfolioCsvTable";
import { useCsvScreener } from "@/components/screeners/CsvScreenerTile";
import { type CardResult, SCORECARD_READ_OPTIONS } from "@/lib/independentScorecards";
import { screenerOnBoard } from "@/lib/screenerLibrary";
import { usLibraryPath } from "@/lib/scorecardBoard";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { apiService } from "@/services/api";
import { scorecardButton, scorecardPage, scorecardPanel, Status, Table } from "../ScorecardPresentation";
import { useScorecardBoard } from "../useScorecardBoard";
import { useScorecardRemoval } from "../useScorecardRemoval";
import { BottomScoreResults } from "./BottomScoreResults";
import { ClosingProgress } from "./ClosingProgress";
import { StageHeader } from "./StageHeader";
import { date, usApiPath as apiPath, usRoute as path, type ClosingStatus } from "./model";
import { bottomResearchLink } from "./researchModel";

const broker = "/console/indmoney-us";
const title = "Bottom Fishing Strategy";
const tabs = [["portfolio", "Portfolio snapshot"], ["screen", "Screener"], ["score", "Scorecard"],
  ["paper", "Paper Basket"], ["history", "History"]];
const active = (status?: string) => status === "queued" || status === "running";
const amount = new Intl.NumberFormat("en-US", {style: "currency", currency: "USD"});
const usd = (value?: number | null) => value == null ? "—" : amount.format(value);
const isUsable = (screen: Screen) => !(screen.review_only || screen.stale)
  && (screen.status === "completed" || screen.status === "partial" && screen.matches > 0);

type Screen = {id: number; type?: "csv"; sequence?: number | null; status: string; matches: number; unknown?: number | null;
  as_of?: string; finished_at?: string; duration_seconds?: number; source?: string; stale: boolean; review_only?: boolean; error?: string};
type ScreenReport = ClosingStatus & {rows: {exchange: string; symbol: string; name: string; close?: number}[]};
type Closing = {as_of: string; status: string; report: ScreenReport};
type Portfolio = {id: number; captured_at: string; holdings_count: number};
type Assessment = {scored: number; no_setup: number; assessed: number; missing: number};
type PaperSummary = {entries: number; remaining_cash_usd: number; planned_risk_usd: number};
type ShadowPaperSummary = PaperSummary & {version: number; compared_listings: number; entries_added: number;
  entries_removed: number; uncompared_active_entries: number};
type PaperDecision = {listing: string; score: number | null; decision: string; quantity: number;
  entry_usd: number | null; estimated_cost_usd: number; stop_usd: number | null; target_usd: number | null};
type Run = {id: number; status: string; screen: Screen; portfolio?: Portfolio | null; input_count: number; assessment: Assessment;
  as_of?: string; requested_at?: string; finished_at?: string; paper_cash_usd: number; max_position_usd: number;
  paper_state?: PaperSummary; error?: string; version: number; csv_import?: CsvSummary};
type RunDetail = Run & {rows: CardResult["rows"]; candidates: {listing: string; name: string}[]; paper_rows: PaperDecision[];
  shadow_paper_state?: ShadowPaperSummary; shadow_paper_rows?: PaperDecision[]};
type Overview = {latest?: Run | null; screen?: Screen | null; portfolio?: Portfolio | null; closing?: Closing | null};
type HistoryPage<T> = {items: T[]; next_before?: number | null};
type ScreenDetail = {screen: Screen; og_attempt?: number | null; report?: ScreenReport};
type Client = typeof apiService;

function href(view: string, record?: number, screen?: number) {
  const params = new URLSearchParams({view});
  if (record != null) params.set("record", String(record));
  if (screen != null) params.set("screen", String(screen));
  return `${path}?${params}`;
}

function useOwner() {
  const {user} = useAuth();
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  return owner?.id === user?.id ? owner : null;
}

function useSaved<T>(client: Client, suffix: string, again: number | string, pollDelay?: (value: T) => number | undefined) {
  const [state, setState] = useState<{value?: T; error?: string}>({});
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const value = await client.get<T>(apiPath(suffix), SCORECARD_READ_OPTIONS);
        if (!live) return;
        setState({value});
        const delay = pollDelay?.(value);
        if (delay !== undefined) timer = setTimeout(load, delay);
      } catch (error) {
        if (live) setState(previous => ({...previous, error: String(error)}));
      }
    }
    void load();
    return () => {live = false; clearTimeout(timer);};
  }, [client, suffix, again, pollDelay]);
  return state;
}

const pollOverview = (value: Overview) => active(value.screen?.status) || active(value.latest?.status) ? 4000 : undefined;
const pollClosing = (value: Overview) => pollOverview(value) ?? (value.closing?.report.edition?.ready === false ? 30_000 : undefined);
const pollRun = (value: RunDetail) => active(value.status) ? 4000 : undefined;
const paperMode = "Paper preview";

export function UsBottomFishingBoard() {
  const owner = useOwner();
  return owner ? <Board key={owner.generation} owner={owner}/> : null;
}

function Board({owner}: {owner: WorkflowOwner}) {
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const {value} = useSaved<Overview>(client, "", 0, pollOverview);
  const screeners = useScreenerLibrary(owner, "us");
  const {board, setBoard, reload} = useScorecardBoard(client, "indmoney_us");
  const scorecards = useScorecardRemoval({client, board, market:"indmoney_us", ownerId:owner.id, setBoard, reload});
  const result = value?.latest;
  const screen = value?.screen;
  const screenAssigned = !screeners.library || screenerOnBoard(screeners.library, "us", "bfs", "bottom");
  const scorecardAssigned = board?.enabled?.includes("bottom");
  const cardClass = "rounded-xl border border-indigo-100 bg-white p-3 hover:border-indigo-300";
  const assessment = result?.assessment;
  return <section id="us-bottom-fishing" aria-label={title} className="mt-6 scroll-mt-16 rounded-2xl border border-indigo-200 bg-indigo-50/50 p-4">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="text-lg font-semibold">{title}</h2><p className="text-sm text-slate-600">INDmoney US · {paperMode}</p></div>
      <div className="flex flex-wrap gap-2">
        <Link href={bottomResearchLink("indmoney_us", "paper")} className={scorecardButton}>Validation and performance</Link>
        <Link href={href("screen")} className={scorecardButton}>Open strategy</Link>
      </div>
    </header>
    {(screeners.removeError || scorecards.removeError) && <ErrorText error={screeners.removeError || scorecards.removeError}/>}
    <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <Link href={href("portfolio", result?.id)} className={cardClass}>
        <h3 className="text-sm font-semibold">Portfolio snapshot</h3>
        <p className="mt-1 text-xs text-slate-600">{value?.portfolio ? `${value.portfolio.holdings_count} holdings` : "View saved snapshot"}</p>
      </Link>
      {screenAssigned && <WorkflowDetailTile title="Bottom Fishing Screener" className={cardClass}
        navigation={{kind:"rule-screener",href:href("screen")}}
        remove={screeners.library ? {onSelect:()=>void screeners.remove("bottom","bfs"),disabled:screeners.removing || active(screen?.status)} : undefined}
        summary={<RuleTileMetrics kind="screener" at={screen?.finished_at ?? value?.closing?.report.edition?.published_at}
          llms={screen || value?.closing?.report.edition?.ready ? "0" : null}
          stocks={screen && !screen.review_only && !screen.stale ? screen.matches
            : value?.closing?.report.edition?.ready ? value.closing.report.rows.length : undefined}
          seconds={screen?.duration_seconds}/>}
        details={<>
          {value?.closing && <ClosingProgress report={value.closing.report} compact/>}
          {screen?.error && <p className="mt-1 text-xs text-rose-800">{screen.error}</p>}
          {screen && (screen.review_only || screen.stale) && <p className="mt-1 text-xs">Review only</p>}
        </>}/>}
      {scorecardAssigned !== false ? <WorkflowDetailTile title="Bottom Fishing Scorecard" className={cardClass}
        navigation={{kind:"rule-scorecard",href:href("score",result?.id)}}
        remove={scorecardAssigned ? {onSelect:()=>void scorecards.remove("bottom"),disabled:scorecards.removing || active(result?.status)} : undefined}
        summary={<RuleTileMetrics kind="scorecard" at={result?.finished_at} llms={result ? "0" : null}
          stocks={assessment?.scored} quality={assessment ? `${assessment.scored} scored · ${assessment.no_setup} no setup · ${assessment.missing} unassessed` : null}
          startedAt={result?.requested_at} finishedAt={result?.finished_at}/>}
        details={<>
          <p className="mt-1 text-xs text-slate-600">{result ? `${result.input_count} inputs` : "Score the selected screen"}</p>
          {result?.error && <p className="mt-1 text-xs text-rose-800">{result.error}</p>}
        </>}/> : <Link href={usLibraryPath} className={cardClass}>Add Scorecard</Link>}
      <Link href={href("paper", result?.id)} className={cardClass}>
        <h3 className="text-sm font-semibold">Paper Basket</h3>
        <p className="mt-1 text-xs text-slate-600">{result?.paper_state ? `${result.paper_state.entries} paper entries` : "View paper decisions"}</p>
      </Link>
    </div>
    <ScreenerLane market="us" strategy="bfs"/>
  </section>;
}

export function UsBottomFishingPage({view, record, screenId, section}: {view?: string; record?: number; screenId?: number; section?: string}) {
  const owner = useOwner();
  const tab = tabs.some(([id]) => id === view) ? String(view) : "screen";
  return owner ? <Page key={owner.generation} owner={owner} tab={tab} record={record} screenId={screenId} section={section}/>
    : <p role="status" className={scorecardPage}>Loading account…</p>;
}

function Page({owner, tab, record, screenId, section}: {owner: WorkflowOwner; tab: string; record?: number; screenId?: number; section?: string}) {
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const [refresh, setRefresh] = useState(0);
  const reload = () => setRefresh(value => value + 1);
  const {value, error} = useSaved<Overview>(client, "", refresh, tab === "screen" && !screenId ? pollClosing : pollOverview);
  const attempt = record ?? value?.latest?.id;
  const kind = tab === "score" ? "rule-scorecard" : "rule-screener";
  const stageTab = readStageSection(kind,section);
  const navigation = {kind, href:href(tab,record,screenId)} as const;
  return <div className={scorecardPage}>
    <StageHeader heading={`${title} · US`}
      workflow={{label: "INDmoney US · Rebalance", href: broker + "#us-bottom-fishing"}}
      home={{label: "My IndMoney Portfolio", href: broker + "#broker-portfolio"}}
      tabs={tabs} currentView={tab} tabHref={id => href(id, ["portfolio", "score", "paper"].includes(id) ? record : undefined,
        id === "screen" ? screenId : undefined)}/>
    {error && <ErrorText error={error} retry={reload}/>}
    {(tab === "screen" || tab === "score") && <WorkflowStageTabs navigation={navigation} current={stageTab}/>}
    {tab === "screen" && (screenId && stageTab !== "history"
      ? <SavedScreen key={screenId} client={client} screenId={screenId} stageTab={stageTab}/>
      : <ScreenInput client={client} current={value?.screen} closing={value?.closing} reload={reload} stageTab={stageTab}/>)}
    {(tab === "history" || tab === "score" && stageTab === "history") && <RunHistory client={client}/>}
    {tab === "portfolio" && record == null && <PortfolioPanel portfolio={value?.portfolio}/>}
    {["portfolio", "score", "paper"].includes(tab) && (tab !== "portfolio" || record != null) && (tab !== "score" || stageTab !== "history") && (attempt
      ? <SavedRun key={attempt} id={attempt} client={client} tab={tab} stageTab={stageTab}/>
      : value && <section className={scorecardPanel} id={stageTab === "duration" ? "run-stage" : undefined}>
        <p>No paper scorecard is saved.</p><Link className={scorecardButton + " mt-3"} href={href("screen")}>Select a screen</Link>
      </section>)}
  </div>;
}

function ErrorText({error, retry}: {error: string; retry?: () => void}) {
  return <p role="alert" className="text-rose-800">{error} {retry && <button type="button" className="underline" onClick={retry}>Retry</button>}</p>;
}

function ScreenInput({client, current, closing, reload, stageTab}: {
  client: Client; current?: Screen | null; closing?: Closing | null; reload: () => void; stageTab: StageSection;
}) {
  const router = useRouter();
  const { value: csv, retry: reloadCsv } = useCsvScreener(client, { market: "us", strategy: "bfs" });
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState("");
  const [before, setBefore] = useState<number>();
  const [localRevision, setLocalRevision] = useState(0);
  const listRevision = `${localRevision}/${current && !active(current.status) ? current.id : ""}`;
  const {value, error} = useSaved<HistoryPage<Screen>>(client, "/screens" + (before ? `?before=${before}` : ""), listRevision);
  async function scan() {
    setBusy(true);
    setIssue("");
    try {
      const saved = await client.post<Screen>(apiPath("/screens"), {});
      reloadCsv();
      if (closing?.report.edition?.ready && saved.status === "completed" && isUsable(saved)) {
        router.push(href("screen", undefined, saved.id));
      }
      reload();
    } catch (error) {setIssue(String(error));}
    finally {setBusy(false);}
  }
  if (stageTab === "inputs" || stageTab === "rules" || stageTab === "coverage" || stageTab === "flow") return <PaperScreenEvidence
    stageTab={stageTab} screen={current} report={closing?.report} asOf={closing?.as_of}/>;
  return <section className={scorecardPanel + " space-y-4"} id={stageTab === "duration" ? "run-stage" : undefined}>
    <h2 className="text-lg font-semibold">Bottom Fishing Screener</h2>
    {stageTab === "output" && Boolean(csv?.output?.valid) && csv?.output && <details className="space-y-2">
      <summary className="cursor-pointer font-medium">Score {csv.output.valid} CSV stocks</summary>
      <p className="text-sm text-slate-600">{csv.output.filename}</p>
      <LaunchForm client={client}/>
    </details>}
    {stageTab !== "history" && <div className="flex flex-wrap items-center gap-3">
      <button type="button" className={scorecardButton} disabled={busy || active(current?.status)} onClick={() => void scan()}>
        {busy ? "Starting screen…" : stageTab === "duration" ? "Run This Stage" : closing?.report.edition?.ready ? "Save verified US close" : "Run US screener"}
      </button>
      {current && (!closing || active(current.status)) && <><Status value={current.status}/>
        <span>{current.matches} matches{current.review_only || current.stale ? " · Review only" : ""}</span></>}
    </div>}
    {issue && <ErrorText error={issue}/>}
    {current?.error && <p className="text-amber-950">{current.error}</p>}
    {stageTab === "duration" && <StageEvidence title="Run Details" rows={[
      ["Status", current?.status], ["Source", current?.source],
      ["Market data (IST)", current?.as_of ? date(current.as_of) : undefined],
      ["Finished (IST)", current?.finished_at ? date(current.finished_at) : undefined],
    ]}/>}
    {stageTab === "output" && closing && <div className="space-y-3 rounded-xl border border-slate-200 p-3">
      <h3 className="font-semibold">US close</h3>
      <p className="text-sm text-slate-600">Market data {date(closing.as_of)} IST</p>
      <ClosingProgress report={closing.report}/>
      <p className="text-sm">{closing.report.rows.length} matches
        {closing.report.edition?.ready === false && " · Review only"}</p>
      <ScreenRows rows={closing.report.rows}/>
    </div>}
    {error && <ErrorText error={error} retry={() => setLocalRevision(value => value + 1)}/>}
    {stageTab !== "duration" && value && <>
      <Table columns={["Screen receipt", "Source", "Market data (IST)", "Status", "Matches", "Unassessed"]} empty="No US Bottom Fishing screens saved yet."
        rows={value.items.map(screen => ({key: screen.id, cells: [<Link key="screen" className="underline" href={href("screen", undefined, screen.id)}>Screen #{screen.id}</Link>,
          screen.sequence ? `OG Strategy #${screen.sequence}` : "US screener", date(screen.as_of),
          screen.stale ? "Earlier market session · Review only" : screen.review_only ? "Review only" : screen.status,
          screen.matches, screen.unknown ?? "—"]}))}/>
      <HistoryNav before={before} next={value.next_before} change={setBefore}/>
      {stageTab === "history" && <StageRunComparison runs={value.items.map(screen => ({id:screen.id,facts:{
        Status:screen.status, Matches:screen.matches, Unassessed:screen.unknown, Session:screen.as_of,
      }}))}/>}
    </>}
  </section>;
}

function PaperScreenEvidence({stageTab,screen,report,asOf}: {
  stageTab: StageSection;screen?: Screen | null;report?: ScreenReport;asOf?: string;
}) {
  if (stageTab === "rules") return <StageEvidence title="Rules & Filters">
    <p>The saved US screen evaluates minimum price, drawdown, proximity to the recent low, a positive close, and a reclaimed five-session average.</p>
  </StageEvidence>;
  return <StageEvidence title={stageTab === "inputs" ? "Inputs" : stageTab === "coverage" ? "Data Coverage" : "Stock Flow"} rows={[
    ["Source",screen?.source], ["Market data (IST)", asOf || screen?.as_of ? date(asOf ?? screen?.as_of) : undefined],
    ["Matches", screen?.matches ?? report?.rows.length], ["Unassessed", screen?.unknown],
  ]}>{stageTab !== "inputs" && report && <ClosingProgress report={report}/>}</StageEvidence>;
}

function SavedScreen({client, screenId, stageTab}: {client: Client; screenId: number; stageTab: StageSection}) {
  const [refresh, setRefresh] = useState(0);
  const {value, error} = useSaved<ScreenDetail>(client, `/screens/${screenId}`, refresh);
  const screen = value?.screen;
  if (!screen) return error ? <ErrorText error={error} retry={() => setRefresh(value => value + 1)}/> : <p role="status">Loading saved screen…</p>;
  if (stageTab === "duration") return <StageEvidence title="Run Details" rows={[
    ["Status",screen.status], ["Market data",screen.as_of], ["Finished",screen.finished_at],
  ]}><Link id="run-stage" className={scorecardButton}
    href={stageSectionHref({kind:"rule-screener",href:href("screen")},"duration") + "#run-stage"}>Open current run controls</Link></StageEvidence>;
  if (stageTab !== "output") return <PaperScreenEvidence stageTab={stageTab} screen={screen} report={value.report}/>;
  return <section className={scorecardPanel + " space-y-4"}>
    <h2 className="text-lg font-semibold">Saved screen #{screen.id}</h2>
    <div className="flex flex-wrap items-center gap-3"><Status value={screen.status}/><span>Market data {date(screen.as_of)} IST</span>
      {screen.sequence && <span>OG Strategy run #{screen.sequence}</span>}</div>
    {value.report && <ClosingProgress report={value.report}/>}
    {screen.error && <p className="text-amber-950">{screen.error}</p>}
    {(screen.review_only || screen.stale) && <p className="text-sm font-semibold text-amber-800">Review only</p>}
    {isUsable(screen) ? <LaunchForm client={client} screen={screen}/> : <p>Choose an assessed screen from its stated session to start a paper run.</p>}
    <ScreenRows rows={value.report?.rows ?? []}/>
    <div className="flex flex-wrap gap-2">
      <Link href={href("screen")} className={scorecardButton}>Saved screens</Link>
      {value.og_attempt && <Link className={scorecardButton} href={`${path}/attempts/${value.og_attempt}`}>OG scorecard attempt #{value.og_attempt}</Link>}
    </div>
  </section>;
}

function ScreenRows({rows}: {rows: ScreenReport["rows"]}) {
  return <>{!!rows.length && <StageCsvExport name="bottom-fishing-us-paper-screen" rows={rows}/>}
    <Table columns={["Listing", "Company", "Close (USD)"]} empty="This screen has no confirmed matches."
    rows={rows.map(row => ({key: `${row.exchange}:${row.symbol}`,
      cells: [`${row.exchange}:${row.symbol}`, row.name, usd(row.close)]}))}/></>;
}

function LaunchForm({client, screen, stage = false}: {client: Client; screen?: Screen; stage?: boolean}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState("");
  async function launch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setIssue("");
    setBusy(true);
    try {
      const run = await client.post<Run>(apiPath("/runs"), {screen_record: screen?.id,
        paper_cash_usd: values.get("paperCash"), max_position_usd: values.get("maxPosition")});
      router.push(href("score", run.id));
    } catch (error) {setIssue(String(error));}
    finally {setBusy(false);}
  }
  return <form id={stage ? "run-stage" : undefined} className="flex scroll-mt-24 flex-wrap items-end gap-3 rounded-xl bg-indigo-50 p-3" onSubmit={event => void launch(event)}>
    <label className="grid gap-1 text-sm">Paper cash (USD)
      <input required name="paperCash" type="number" min="0.01" max="1000000" step="0.01" defaultValue="1000" className="w-36 rounded border bg-white px-2 py-1"/>
    </label>
    <label className="grid gap-1 text-sm">Position cap (USD)
      <input required name="maxPosition" type="number" min="0.01" max="100000" step="0.01" defaultValue="100" className="w-36 rounded border bg-white px-2 py-1"/>
    </label>
    <button type="submit" className={scorecardButton} disabled={busy}>{busy ? "Starting paper run…" : stage ? "Run This Stage" : "Score and preview paper basket"}</button>
    {issue && <ErrorText error={issue}/>}
  </form>;
}

function PortfolioPanel({portfolio}: {portfolio?: Portfolio | null}) {
  return <section className={scorecardPanel + " space-y-3"}>
    <h2 className="text-lg font-semibold">Portfolio snapshot</h2>
    {portfolio ? <p>Snapshot #{portfolio.id} · {portfolio.holdings_count} holdings · {date(portfolio.captured_at)} IST</p>
      : <p>No INDmoney snapshot was linked. Paper sizing uses the cash entered for this run.</p>}
    <Link href={broker + "#broker-portfolio"} className={scorecardButton}>My IndMoney Portfolio</Link>
  </section>;
}

function SavedRun({client, id, tab, stageTab}: {client: Client; id: number; tab: string; stageTab: StageSection}) {
  const [refresh, setRefresh] = useState(0);
  const {value, error} = useSaved<RunDetail>(client, "/runs/" + id, refresh, pollRun);
  const [scoring,setScoring] = useState<{ prompt?: string; error?: string }>();
  useEffect(() => {
    if (stageTab !== "scoring") return;
    let current = true;
    boardApi(client,"indmoney_us").method("bottom").then(method => { if (current) setScoring({prompt:method.prompt}); })
      .catch(error => { if (current) setScoring({error:String(error)}); });
    return () => { current = false; };
  },[client,stageTab]);
  if (!value) return error ? <ErrorText error={error} retry={() => setRefresh(value => value + 1)}/> : <p role="status">Loading saved paper run…</p>;
  const context = <div className="flex flex-wrap items-center gap-3">
    <Status value={value.status}/><span>Paper run #{id}</span>
    {value.screen.type !== "csv" && <Link className="underline" href={href("screen", undefined, value.screen.id)}>Screen #{value.screen.id}</Link>}
    {value.csv_import && <Link className="underline" href={csvHref({ market: "us", strategy: "bfs" }, "output", value.csv_import.id)}>
      CSV Screener · {value.csv_import.filename}</Link>}
    <span>Market data {date(value.as_of)} IST</span>
  </div>;
  return <div className="space-y-4">
    <section className={scorecardPanel + " space-y-3"}>
      {context}
      {error && <ErrorText error={error} retry={() => setRefresh(value => value + 1)}/>}
      {value.error && tab !== "score" && <ErrorText error={value.error}/>}
      <nav className="flex flex-wrap gap-2" aria-label="Saved paper run">
        <Link className={scorecardButton} href={href("score", value.id)}>Scorecard</Link>
        <Link className={scorecardButton} href={href("paper", value.id)}>Paper Basket</Link>
        <Link className={scorecardButton} href={href("portfolio", value.id)}>Portfolio snapshot</Link>
        {stageTab === "output" && <Link className={scorecardButton} href={bottomResearchLink("indmoney_us", "paper", id)}>Validation &amp; Performance</Link>}
      </nav>
    </section>
    {tab === "portfolio" ? <PortfolioPanel portfolio={value.portfolio}/>
      : tab === "paper" ? <PaperBasket value={value}/>
      : stageTab === "inputs" ? <StageEvidence title="Inputs" rows={[
        ["Paper run",id],["Input listings",value.input_count],["Screen",value.screen.id],["Portfolio snapshot",value.portfolio?.id],
      ]}>{value.csv_import && <FrozenPortfolioCsv source={value.csv_import} market="us"/>}</StageEvidence>
      : stageTab === "scoring" ? <StageEvidence title="Scoring & Weights">
        {scoring?.error ? <p role="alert">{scoring.error}</p> : scoring?.prompt
          ? <pre className="whitespace-pre-wrap break-words text-sm">{scoring.prompt}</pre> : <p role="status">Loading methodology…</p>}
      </StageEvidence>
      : stageTab === "coverage" || stageTab === "flow" ? <StageEvidence title={stageTab === "coverage" ? "Data Coverage" : "Stock Flow"} rows={[
        ["Inputs",value.input_count],["Assessed",value.assessment.assessed],["Scored",value.assessment.scored],["Missing",value.assessment.missing],
      ]}>{stageTab === "flow" && <BottomScoreResults market="indmoney_us" result={value} view="flow"/>}</StageEvidence>
      : stageTab === "duration" ? <>
        <StageEvidence title="Run Details" rows={[["Status",value.status],["Requested",value.requested_at],["Finished",value.finished_at],["Issue",value.error]]}/>
        {value.screen.type !== "csv" && isUsable(value.screen) ? <LaunchForm client={client} screen={value.screen} stage/>
          : <Link id="run-stage" className={scorecardButton} href={href("screen")}>Select scorecard inputs</Link>}
      </> : <section className={scorecardPanel + " space-y-3"}><h2 className="text-lg font-semibold">Bottom Fishing Scorecard</h2>
        {value.csv_import && <FrozenPortfolioCsv source={value.csv_import} market="us" />}
        <BottomScoreResults market="indmoney_us" result={value}/></section>}
  </div>;
}

function PaperBasket({value}: {value: RunDetail}) {
  const shadow = value.shadow_paper_state;
  return <section className={scorecardPanel + " space-y-4"}>
    <h2 className="text-lg font-semibold">Paper Basket</h2>
    <p>Cash {usd(value.paper_cash_usd)} · Position cap {usd(value.max_position_usd)} · Whole shares</p>
    {value.paper_state && <p>{value.paper_state.entries} paper entries · Remaining cash {usd(value.paper_state.remaining_cash_usd)} · Planned risk {usd(value.paper_state.planned_risk_usd)}</p>}
    <p className="text-sm text-slate-600">The preview uses the saved scorecard price, a net reward/risk minimum of 2 and paper risk limits of 0.5% per entry and 1.5% for the basket.</p>
    <PaperRows rows={value.paper_rows} empty={active(value.status) ? "Paper decisions will appear after scoring." : "This paper run has no listings to size."}/>
    {shadow && <details className="space-y-2">
      <summary className="cursor-pointer font-semibold">Shadow paper preview · {shadow.entries} entries</summary>
      <p className="text-sm text-slate-600">Filing rules v{shadow.version} · {shadow.compared_listings} paired listings · {shadow.entries_added} entries added · {shadow.entries_removed} entries removed
        {shadow.uncompared_active_entries > 0 && ` · ${shadow.uncompared_active_entries} active entries awaiting comparable evidence`}</p>
      <PaperRows rows={value.shadow_paper_rows ?? []} empty="No shadow paper rows were saved."/>
    </details>}
  </section>;
}

function PaperRows({rows, empty}: {rows: PaperDecision[]; empty: string}) {
  return <Table columns={["Listing", "Score /100", "Decision", "Shares", "Entry (USD)", "Est. spend (USD)", "Stop (USD)", "Target (USD)"]}
    empty={empty} rows={rows.map(row => ({key: row.listing, cells: [row.listing, row.score?.toFixed(2) ?? "—", row.decision,
      row.quantity, usd(row.entry_usd), usd(row.estimated_cost_usd), usd(row.stop_usd), usd(row.target_usd)]}))}/>;
}

function RunHistory({client}: {client: Client}) {
  const [before, setBefore] = useState<number>();
  const [refresh, setRefresh] = useState(0);
  const {value, error} = useSaved<HistoryPage<Run>>(client, "/runs" + (before ? `?before=${before}` : ""), refresh);
  return <section className={scorecardPanel + " space-y-4"}>
    <h2 className="text-lg font-semibold">Paper run history</h2>
    {error && <ErrorText error={error} retry={() => setRefresh(value => value + 1)}/>}
    {value ? <>
      <Table columns={["Paper run", "Market data (IST)", "Status", "Inputs", "Scored", "Paper entries"]} empty="No paper runs saved yet."
        rows={value.items.map(run => ({key: run.id, cells: [<Link key="run" className="underline" href={href("score", run.id)}>#{run.id}</Link>,
          date(run.as_of), run.status, run.input_count, run.assessment.scored, run.paper_state?.entries ?? "—"]}))}/>
      <HistoryNav before={before} next={value.next_before} change={setBefore}/>
    </> : !error && <p role="status">Loading run history…</p>}
  </section>;
}

function HistoryNav({before, next, change}: {before?: number; next?: number | null; change: (id?: number) => void}): ReactNode {
  if (!(before || next)) return null;
  return <div className="flex flex-wrap gap-2">
    {before != null && <button className={scorecardButton} type="button" onClick={() => change()}>Newest receipts</button>}
    {next != null && <button className={scorecardButton} type="button" onClick={() => change(next)}>Older receipts</button>}
  </div>;
}
