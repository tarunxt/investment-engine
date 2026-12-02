"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import { useAuth } from "@/hooks/useAuth";
import { SCORECARD_READ_OPTIONS } from "@/lib/independentScorecards";
import type { BoardMarket } from "@/lib/scorecardBoard";
import { URLs } from "@/lib/urls";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { apiService } from "@/services/api";
import { scorecardButton, scorecardPage, scorecardPanel, scorecardTab, Table } from "../ScorecardPresentation";
import { date } from "./model";
import { bottomMarketPath, bottomResearchLink, type PerformanceReport, type ResearchQuery, type RunScope, type ValidationReport } from "./researchModel";
import { StageHeader } from "./StageHeader";

const fieldClass = "rounded border border-slate-300 bg-white px-2 py-1.5";
const defaultQuery: ResearchQuery = {start: "", as_of: "", top: 5, cost_bps: 10};
const marketLabel = (market: BoardMarket) => market === "india" ? "Zerodha India" : "INDmoney US";
const titleCase = (label: string) => label.replaceAll("_", " ").replace(/^./, first => first.toUpperCase());
const decimal = (value: number | null | undefined, precision = 2) => value == null ? "—" : value.toFixed(precision);
const percent = (value: number | null | undefined) => value == null ? "—" : decimal(value) + "%";
const dollars = (value: number | null | undefined) => value == null ? "—" : "$" + decimal(value);
const seconds = (value: number | null | undefined) => value == null ? "—" : decimal(value / 1000) + " s";
const scopeLabel = (scope: RunScope) => scope === "og" ? "OG Strategy" : "Standalone Bottom Fishing";
const cutoffDisplay = (value: string) => value.length > 10 ? date(value) + " IST" : value;

type Client = Pick<typeof apiService, "get">;
type Report<T> = {path: string; revision: number; data?: T; error?: string};

function useReport<T>(client: Client, path: string) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<Report<T>>();
  useEffect(() => {
    let current = true;
    void client.get<T>(path, SCORECARD_READ_OPTIONS).then(
      data => {if (current) setResult({path, revision, data});},
      error => {if (current) setResult({path, revision, error: error instanceof Error ? error.message : String(error)});},
    );
    return () => {current = false;};
  }, [client, path, revision]);
  const latest = result?.path === path && result.revision === revision ? result : undefined;
  return {...latest, loading: !latest, reload: () => setRevision(value => value + 1)};
}

export function BottomResearchPage({market, scope, receiptId}: {market: BoardMarket; scope: RunScope; receiptId?: number}) {
  const {user} = useAuth();
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  return owner && owner.id === user?.id
    ? <Research key={`${owner.generation}/${market}/${scope}/${receiptId ?? ""}`} owner={owner} market={market} scope={scope} receiptId={receiptId}/>
    : <p role="status" className={scorecardPage}>Loading account…</p>;
}

function Research({owner, market, scope, receiptId}: {
  owner: WorkflowOwner; market: BoardMarket; scope: RunScope; receiptId?: number;
}) {
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const base = bottomMarketPath(market);
  const api = URLs.runs.list() + "/scorecards/" + market;
  const source = scope === "paper"
    ? market === "india" ? base + "/score" + (receiptId ? "?record=" + receiptId : "") :
      base + "?view=score" + (receiptId ? "&record=" + receiptId : "")
    : receiptId ? base + "/attempts/" + receiptId : base;
  return <div className={scorecardPage}>
    <StageHeader heading={`Bottom Fishing validation and performance · ${marketLabel(market)}`}
      home={{label: marketLabel(market), href: base}}
      workflow={{label:"Bottom Fishing", href:base}}
      parent={receiptId ? {label: `${scope === "og" ? "OG attempt" : "Saved run"} #${receiptId}`, href:source} : undefined}/>
    <nav aria-label="Stock market" className="flex flex-wrap gap-2">
      {(["india", "indmoney_us"] as const).map(value => <Link key={value} href={bottomResearchLink(value, scope)}
        aria-current={market === value ? "page" : undefined} className={scorecardTab(market === value)}>
        {marketLabel(value)}
      </Link>)}
    </nav>
    <nav aria-label="Workflow scope" className="flex flex-wrap gap-2">
      {(["og", "paper"] as const).map(value => <Link key={value} href={bottomResearchLink(market, value, value === scope ? receiptId : undefined)}
        aria-current={scope === value ? "page" : undefined} className={scorecardTab(scope === value)}>
        {scopeLabel(value)}
      </Link>)}
    </nav>
    <ValidationPanel api={api} client={client} market={market} scope={scope}/>
    <PerformancePanel api={api} client={client} scope={scope}/>
  </div>;
}

function ReportError({text, retry}: {text: string; retry: () => void}) {
  return <div className="flex flex-wrap items-center gap-2" role="alert">
    <p className="text-rose-800">{text}</p>
    <button type="button" className={scorecardButton} onClick={retry}>Retry</button>
  </div>;
}

function ReportFact({term, children}: {term: string; children: ReactNode}) {
  return <div className="min-w-0 rounded-lg bg-slate-50 p-3">
    <dt className="text-sm text-slate-600">{term}</dt><dd className="mt-1 break-words font-semibold tabular-nums">{children}</dd>
  </div>;
}

function ValidationPanel({client, api, market, scope}: {client: Client; api: string; market: BoardMarket; scope: RunScope}) {
  const [query, setQuery] = useState(defaultQuery);
  const [issue, setIssue] = useState("");
  const params = new URLSearchParams({scope, top: String(query.top), cost_bps: String(query.cost_bps)});
  if (query.start) params.set("start", query.start);
  if (query.as_of) params.set("as_of", query.as_of);
  const report = useReport<ValidationReport>(client, api + "/bottom-validation?" + params);
  function evaluate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const start = String(data.get("start") ?? "");
    const as_of = String(data.get("as_of") ?? "");
    if (start && as_of && start > as_of) {
      setIssue("The first decision date must be on or before the report cutoff.");
      return;
    }
    setIssue("");
    setQuery({start, as_of, top: Number(data.get("top")), cost_bps: Number(data.get("cost_bps"))});
    report.reload();
  }
  return <section className={scorecardPanel + " space-y-4"} aria-labelledby="bottom-validation-heading">
    <div>
      <h2 className="text-lg font-semibold" id="bottom-validation-heading">Historical score validation</h2>
      <p className="mt-1 text-sm text-slate-600">Evaluates your {scopeLabel(scope)} history using saved scores and dated Technical price packets. Synthetic test fixtures are excluded.</p>
    </div>
    <form className="flex flex-wrap items-end gap-3 text-sm" onSubmit={evaluate}>
      <label className="grid gap-1">First decision date<input type="date" name="start" className={fieldClass}/></label>
      <label className="grid gap-1">Report cutoff<input type="date" name="as_of" className={fieldClass}/></label>
      <label className="grid gap-1">Top listings<input required type="number" name="top" min={1} max={30} step={1}
        defaultValue={defaultQuery.top} className={fieldClass + " w-24"}/></label>
      <label className="grid gap-1">One-way cost (bps)<input required type="number" name="cost_bps" min={0} max={100} step="any"
        defaultValue={defaultQuery.cost_bps} className={fieldClass + " w-28"}/></label>
      <button type="submit" className={scorecardButton} disabled={report.loading}>Evaluate saved evidence</button>
    </form>
    <p className="text-sm text-slate-600">Date filters use the exchange’s calendar ({market === "india" ? "Asia/Kolkata" : "America/New_York"}).</p>
    {issue && <p role="alert" className="text-rose-800">{issue}</p>}
    {report.error && <ReportError text={report.error} retry={report.reload}/>}
    {report.loading && <p role="status">Loading historical validation…</p>}
    {report.data && <ValidationSummary report={report.data}/>}
  </section>;
}

function ValidationSummary({report}: {report: ValidationReport}) {
  const {evidence, gate} = report;
  return <>
    <p className="text-sm text-slate-600">
      Decision window {report.start || "earliest available"} to {cutoffDisplay(report.as_of)} · Benchmark {report.benchmark} · Top {report.top_n} · {report.one_way_cost_bps} bps one-way
    </p>
    <dl className="grid grid-cols-2 gap-2 lg:grid-cols-4">
      <ReportFact term="Saved attempts">{evidence.attempts}</ReportFact>
      <ReportFact term="Decision sessions">{evidence.decision_sessions}</ReportFact>
      <ReportFact term="Observed shadow rows">{evidence.shadow_rows}</ReportFact>
      <ReportFact term="Paired listing scores">{evidence.paired_scores}</ReportFact>
      <ReportFact term="Retained price packets">{evidence.technical_packets}</ReportFact>
      <ReportFact term="Verified listing identities">{evidence.verified_identities}</ReportFact>
    </dl>
    {(evidence.invalid_cutoffs > 0 || evidence.query_limited) && <p className="text-sm text-amber-900">
      {evidence.invalid_cutoffs > 0 && `${evidence.invalid_cutoffs} invalid decision cutoffs excluded. `}
      {evidence.query_limited && "The report reached the archive query limit."}
    </p>}
    <div className={"space-y-2 rounded-lg border p-4 " + (gate.eligible_for_review ? "border-emerald-200 bg-emerald-50" : "border-amber-200 bg-amber-50")}>
      <h3 className="font-semibold">Promotion review · {titleCase(gate.status)}</h3>
      <p>{gate.reason}</p>
      <p className="text-sm">{gate.promoted ? "Candidate method is active." : "The candidate remains in shadow for this review."}
        {" "}{gate.primary_horizon}-session test · {gate.paired_cohorts} paired dates
        {gate.holdout_start && gate.holdout_end ? ` · Holdout window ${gate.holdout_start} to ${gate.holdout_end} (exclusive)` : ""}</p>
      <dl className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        <ReportFact term="Current score coverage">{percent(gate.baseline_coverage_pct)}</ReportFact>
        <ReportFact term="Shadow score coverage">{percent(gate.candidate_coverage_pct)}</ReportFact>
        <ReportFact term="Shadow excess return lift">{gate.paired_excess_lift_pct == null ? "—" : decimal(gate.paired_excess_lift_pct) + " pp"}</ReportFact>
        <ReportFact term="95% confidence interval">{gate.paired_lift_ci95?.map(value => decimal(value) + " pp").join(" to ") ?? "—"}</ReportFact>
      </dl>
    </div>
    {!!evidence.label_coverage?.length && <details className="space-y-2">
      <summary className="cursor-pointer font-semibold">Forward return evidence by horizon</summary>
      <Table columns={["Sessions", "Dates with paired scores", "Maturity unconfirmed", "Missing price labels", "Dates with comparable returns"]}
        rows={evidence.label_coverage.map(row => ({key: String(row.horizon_sessions), cells:[row.horizon_sessions,
          row.paired_score_dates, row.maturity_unconfirmed_dates, row.missing_labels_dates, row.labeled_dates]}))}
        empty="No return label diagnostics were recorded."/>
    </details>}
    <Table columns={["Window", "Sessions", "Score method", "Paired dates", "Mean net return", "Mean excess return",
      "Hit rate", "Worst drawdown", "Mean adverse excursion", "Mean turnover", "Selection coverage"]}
      empty="There are no comparable forward returns in the retained data for this window."
      rows={report.metrics.map(row => ({key:`${row.window}/${row.horizon_sessions}/${row.variant}`, cells:[
        titleCase(row.window), row.horizon_sessions, titleCase(row.variant), row.cohorts,
        percent(row.mean_net_pct), percent(row.mean_excess_pct), percent(row.hit_rate_pct), percent(row.worst_drawdown_pct),
        percent(row.mean_adverse_excursion_pct), percent(row.mean_turnover_pct), percent(row.mean_selection_coverage_pct),
      ]}))}/>
  </>;
}

const cohortLabels = {
  original: "Before coverage release", unmetered: "Before instrumentation", current: "Measured attempts",
  warm: "Warm cache", cold: "Cold cache", mixed: "Mixed cache", unknown_cache: "Unknown cache",
} as const;

function PerformancePanel({client, api, scope}: {client: Client; api: string; scope: RunScope}) {
  const [days, setDays] = useState("90");
  const params = new URLSearchParams({scope, days});
  const report = useReport<PerformanceReport>(client, api + "/bottom-performance?" + params);
  return <section className={scorecardPanel + " space-y-4"} aria-labelledby="bottom-performance-heading">
    <div>
      <h2 className="text-lg font-semibold" id="bottom-performance-heading">Runtime and provider usage</h2>
      <p className="mt-1 text-sm text-slate-600">Elapsed time and HTTP request counts recorded for your saved attempts.</p>
    </div>
    <div className="flex flex-wrap items-end gap-3 text-sm">
      <label className="grid gap-1">Lookback
        <select className={fieldClass} value={days} onChange={event => setDays(event.target.value)}>
          <option value="30">30 days</option><option value="90">90 days</option>
        </select>
      </label>
      <button type="button" className={scorecardButton} onClick={report.reload} disabled={report.loading}>Refresh measurements</button>
    </div>
    {report.error && <ReportError text={report.error} retry={report.reload}/>}
    {report.loading && <p role="status">Loading runtime measurements…</p>}
    {report.data && <PerformanceSummary report={report.data}/>}
  </section>;
}

function PerformanceSummary({report}: {report: PerformanceReport}) {
  const {comparison, cohorts, targets} = report;
  const current = cohorts.current;
  const sample = (distribution: PerformanceReport["cohorts"]["current"]["lifecycle_ms"]) =>
    distribution.n > 0 ? `${seconds(distribution.p50)} / ${seconds(distribution.p95)} (n=${distribution.n})` : "—";
  const providers = Object.entries(current.provider_requests.by_provider);
  const historical = Object.entries(comparison.matched_input_ranges);
  const cold = Object.entries(comparison.warm_vs_measured_cold);
  const compare = (value: number | null) => value == null ? "—" : change(value);
  const missingProviderBaseline = comparison.provider_baseline_status === "unavailable_no_historical_request_records";
  return <>
    {!current.attempts && <p className="text-sm text-slate-600">Measured runtime will appear after an instrumented attempt finishes.</p>}
    <dl className="grid grid-cols-2 gap-2 lg:grid-cols-4">
      <ReportFact term="Measured attempts">{current.attempts}</ReportFact>
      <ReportFact term="End-to-end p95 change">{comparison.latency_p95_reduction_pct == null
        ? historical.length > 1 || cold.length > 0 ? "See input ranges below" : "Awaiting comparable latency" : change(comparison.latency_p95_reduction_pct)}</ReportFact>
      <ReportFact term="Provider calls per input change">{comparison.provider_requests_per_input_reduction_pct == null
        ? missingProviderBaseline ? "Historical counts unavailable" : "Awaiting comparable counts" : change(comparison.provider_requests_per_input_reduction_pct)}</ReportFact>
      <ReportFact term="Market data cost">{current.market_data_cost_usd == null
        ? "Unmeasured" : dollars(current.market_data_cost_usd)}</ReportFact>
    </dl>
    {missingProviderBaseline && <p className="text-sm text-slate-600">Older attempts retained elapsed time without recording their provider requests.</p>}
    {report.truncated && <p role="status" className="text-sm text-amber-900">Showing up to {report.sample_limit} attempts in the last {report.window_days} days.</p>}
    {current.coverage.row_parity_failures > 0 && <p role="alert" className="text-sm text-amber-900">
      {current.coverage.row_parity_failures} measured attempts returned a different number of rows than expected.
    </p>}
    {!!current.model_requests && <p role="alert" className="text-sm text-amber-900">{current.model_requests} unexpected native model calls were recorded.</p>}
    <Table columns={["Cohort", "Attempts", "End-to-end p50 / p95", "Worker p50 / p95", "Queue p50 / p95",
      "Rows ready p50 / p95", "HTTP requests", "Requests per input", "Rate-limited requests", "Rows returned / inputs", "Rows assessed / inputs"]}
      empty="No saved measurements for this workflow."
      rows={(Object.entries(cohortLabels) as [keyof typeof cohortLabels, string][]).map(([key, label]) => {
        const value = cohorts[key];
        return {key, cells:[label, value.attempts, sample(value.lifecycle_ms), sample(value.worker_ms),
          sample(value.queue_ms), sample(value.first_table_ready_ms),
          value.provider_requests.total ?? "—", decimal(value.provider_requests.per_input), value.provider_requests.rate_limited ?? "—",
          value.coverage.returned != null && value.coverage.inputs != null ? `${value.coverage.returned} / ${value.coverage.inputs}` : "—",
          value.coverage.assessed != null && value.coverage.inputs != null ? `${value.coverage.assessed} / ${value.coverage.inputs}` : "—"]};
      })}/>
    {historical.length + cold.length > 0 && <><h3 className="font-semibold">Completed warm runs by input range</h3>
      <Table columns={["Inputs", "Compared with", "Reference attempts", "Warm attempts", "End-to-end p95 change", "Requests per input change"]}
        rows={[
          ...historical.map(([range, value]) => ({key: `original/${range}`, cells:[range, "Before coverage release", value.original_n, value.warm_n,
            compare(value.latency_p95_reduction_pct), compare(value.provider_requests_per_input_reduction_pct)]})),
          ...cold.map(([range, value]) => ({key: `cold/${range}`, cells:[range, "Measured cold cache", value.cold_n, value.warm_n,
            compare(value.latency_p95_reduction_pct), compare(value.provider_requests_per_input_reduction_pct)]})),
        ]} empty="Comparable reference and warm attempts are unavailable."/></>}
    <p className="text-sm text-slate-600">Performance targets for up to {targets.maximum_inputs} inputs · Rows ready p95 {seconds(targets.first_table_ready_p95_ms)} · Warm end-to-end p95 {seconds(targets.warm_lifecycle_p95_ms)} · Provider requests per input {percent(targets.provider_requests_reduction_pct)} lower.</p>
    <p className="text-sm text-slate-600">Measured native model calls {current.model_requests ?? "—"} · Model cost {dollars(current.model_cost_usd)}.
      {providers.length > 0 && " Provider HTTP requests by source · " + providers.map(([name, count]) => name + " " + count).join(", ") + "."}</p>
  </>;
}

function change(value: number) {
  return percent(Math.abs(value)) + (value < 0 ? " higher" : value > 0 ? " lower" : " change");
}
