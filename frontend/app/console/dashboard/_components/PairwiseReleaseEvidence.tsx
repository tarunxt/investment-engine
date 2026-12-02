"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Table, scorecardButton, scorecardPanel } from "@/components/scorecards/ScorecardPresentation";
import { formatApiTimestamp } from "@/lib/datetime";
import { scorecardApi } from "@/lib/independentScorecards";
import type { PairwiseCandidatePreview, PairwiseDesign, PairwiseMethod, PairwiseMetrics, PairwiseRankingValidation, PairwiseRollout } from "@/lib/pairwiseValidation";
import { scorecardHref, type ScorecardMarket } from "@/lib/scorecardNavigation";
import type { apiService } from "@/services/api";
import type { AutoRebalancePortfolioKey } from "@/types/api";

const unavailable = "—";
const names: Record<string, string> = {
  incumbent: "Current win-rate ranking",
  bradley_terry: "Bradley–Terry",
  deterministic: "Rules-only ranking",
  selective: "Selective judging",
  without_pairwise: "Stage 4 without Pairwise",
  full: "Full round robin",
  balanced: "Balanced",
  insufficient_evidence: "Insufficient evidence",
  review_required: "Review required",
  qualification_passed: "Qualification passed",
  shadow: "Shadow only",
  passed: "Passed",
  failed: "Failed",
  pass: "Passed",
  pending: "Pending",
  fail: "Failed",
};
const name = (value: string | null | undefined) => value ? Object.hasOwn(names, value) ? names[value] : value.replaceAll("_", " ") : unavailable;
const number = (value: number | null | undefined, suffix = "", maximumFractionDigits = 2) =>
  value == null || !Number.isFinite(value) ? unavailable : `${value.toLocaleString("en-IN", { maximumFractionDigits })}${suffix}`;
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 6 });
const usd = (value: number | null | undefined) => value == null || !Number.isFinite(value) ? unavailable : money.format(value);
const target = (provider: string | null, model: string | null) => [provider, model].filter(Boolean).join(" / ") || unavailable;
const replayPageSize = 12;

function EvidenceSection<T extends { portfolio: AutoRebalancePortfolioKey }>({ title, portfolio, read, children }: {
  title: string;
  portfolio: AutoRebalancePortfolioKey;
  read: () => Promise<T>;
  children: (data: T) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [version, setVersion] = useState(0);
  const [result, setResult] = useState<{ version: number; data?: T; error?: boolean }>();
  const current = result?.version === version ? result : undefined;
  useEffect(() => {
    if (!open || current) return;
    let active = true;
    async function load() {
      try {
        const data = await read();
        if (!active) return;
        setResult(data?.portfolio === portfolio ? { version, data } : { version, error: true });
      } catch {
        if (active) setResult({ version, error: true });
      }
    }
    void load();
    return () => { active = false; };
  }, [current, open, portfolio, read, version]);
  return (
    <details className="rounded-xl border border-slate-200 p-3" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-medium">{title}</summary>
      {open && <div className="mt-3 space-y-3 text-sm">
        {!current && <p role="status">Loading saved evidence…</p>}
        {current?.error && <div className="space-y-2">
          <p role="alert">Evidence for this market is unavailable.</p>
          <button type="button" className={scorecardButton} onClick={() => setVersion(n => n + 1)}>Retry</button>
        </div>}
        {current?.data && children(current.data)}
      </div>}
    </details>
  );
}

function Rollout({ data }: { data: PairwiseRollout }) {
  return <>
    <dl className="grid gap-2 rounded-lg bg-slate-50 p-3 sm:grid-cols-3">
      <div><dt className="text-slate-600">Active method</dt><dd className="font-semibold">{name(data.active_method)}</dd></div>
      <div><dt className="text-slate-600">Candidate</dt><dd className="font-semibold">{name(data.candidate.method)} · {name(data.candidate.status)}</dd></div>
      <div><dt className="text-slate-600">Qualification</dt><dd className="font-semibold">{name(data.status)}</dd></div>
    </dl>
    <p className="text-slate-600">Policy {data.policy_version}. This review reads saved data and does not run paid judgments or change Stage 4.</p>
    <Table columns={["Gate", "Status", "Evidence"]} empty="No qualification evidence is available."
      rows={data.gates.map(gate => ({ key: gate.id, cells: [gate.label, name(gate.status), gate.detail] }))} />
  </>;
}

function CandidatePreview({ portfolio, trial, read }: {
  portfolio: AutoRebalancePortfolioKey;
  trial: PairwiseRankingValidation["trials"][number];
  read: (final: number, method: PairwiseMethod) => Promise<PairwiseCandidatePreview>;
}) {
  const [method, setMethod] = useState(() => trial.variants.find(variant => variant.method === "selective")?.method ?? trial.variants[0]?.method);
  const load = useCallback(async () => {
    const data = await read(trial.final, method);
    if (data?.mode !== "shadow" || data.final !== trial.final || data.pairwise_output !== trial.pairwise_output || data.method !== method) {
      throw new Error("Saved preview did not match the requested comparison.");
    }
    return data;
  }, [method, read, trial.final, trial.pairwise_output]);
  if (!method) return null;
  return <div className="space-y-2">
    <label>Ranking method <select className="ml-1 rounded border border-slate-300 bg-white px-2 py-1" value={method} onChange={event => setMethod(event.target.value as PairwiseMethod)}>
      {trial.variants.map(variant => <option key={variant.method} value={variant.method}>{name(variant.method)}</option>)}
    </select></label>
    <EvidenceSection key={method} title="Compare candidate scores and basket changes" portfolio={portfolio} read={load}>
      {data => <>
        <p className="text-slate-600">Saved Stage 4 → {name(data.method)} shadow. {data.methodology}</p>
        <Table columns={["Listing", "Score", "Action", "Quantity"]} empty="No candidate rows were saved."
          rows={data.rows.map(row => ({ key: row.listing, cells: [row.listing,
            `${number(row.saved_score)} → ${number(row.candidate_score)}`,
            `${row.saved_action ?? unavailable} → ${row.candidate_action ?? unavailable}`,
            `${number(row.saved_quantity, "", 8)} → ${number(row.candidate_quantity, "", 8)}`] }))} />
      </>}
    </EvidenceSection>
  </div>;
}

function RankingValidation({ data, preview }: {
  data: PairwiseRankingValidation;
  preview: (final: number, method: PairwiseMethod) => Promise<PairwiseCandidatePreview>;
}) {
  const [trialLimit, setTrialLimit] = useState(replayPageSize);
  return <>
    <p>Reviewed {number(data.reviewed_workflows)} saved workflows. {data.earliest_as_of && data.latest_as_of &&
      <>Saved evidence spans {formatApiTimestamp(data.earliest_as_of)} to {formatApiTimestamp(data.latest_as_of)}.</>}</p>
    <p className="text-slate-600">Archived replays compare ranking and basket decisions against saved Stage 4 output. Qualification review requires at least {number(data.evidence.minimum_sessions)} distinct sessions and {number(data.evidence.minimum_top5_agreement_pct, "%")} top-five agreement.</p>
    <p className="text-slate-600">{data.evidence.methodology}</p>
    <Table columns={["Method", "Workflows", "Sessions", "Listings scored / total", "Top-five agreement", "Action changes", "Quantity changes", "Simulated paid pairs", "Quality gate"]}
      empty="No archived comparisons are available for this market."
      rows={data.methods.map(method => ({ key: method.method, cells: [name(method.method), number(method.sample_workflows), number(method.session_count), `${number(method.scored)} / ${number(method.listing_count)}`,
        number(method.top5_agreement_pct, "%"), number(method.action_changes), number(method.quantity_changes), number(method.simulated_paid_pairs),
        <div key="gate"><p>{name(method.quality_gate.status)}</p>{method.quality_gate.reasons.length > 0 && <ul className="list-disc pl-4 text-slate-600">{method.quality_gate.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>}</div>] }))} />
    <details>
      <summary className="cursor-pointer font-medium">Forward performance evidence</summary>
      <div className="mt-2 space-y-2">
        <p className="text-slate-600">Archived basket returns relative to the saved basket. Primary horizon {number(data.evidence.primary_weeks)} weeks · {number(data.evidence.one_way_cost_bps)} basis points per side · {data.evidence.benchmark} benchmark.</p>
        <Table columns={["Method", "Horizon", "Mature sessions", "Paired workflows", "Mean net return difference", "95% confidence interval", "Worst drawdown difference", "Average shortlist changes"]}
          empty="No matched forward measurements are available."
          rows={data.methods.flatMap(method => method.forward.map(period => ({ key: `${method.method}-${period.weeks}`, cells: [name(method.method),
            number(period.weeks, " weeks"), number(period.matured_sessions), number(period.paired_workflows), number(period.mean_net_difference_pct, " pp"),
            period.net_difference_ci95_pct?.map(bound => number(bound, " pp")).join(" to ") ?? unavailable,
            number(period.worst_drawdown_difference_pct, " pp"), number(period.mean_changed_names_pct, "%")] })))} />
      </div>
    </details>
    {data.trials.length > 0 && <details>
      <summary className="cursor-pointer font-medium">Saved replay details</summary>
      <div className="mt-2 space-y-3">
        {data.trials.slice(0, trialLimit).map(trial => <article key={trial.final} className="space-y-2 rounded-lg border border-slate-200 p-3">
          <h3 className="font-semibold">Final #{trial.final} · Pairwise output #{trial.pairwise_output}</h3>
          <p>Saved {formatApiTimestamp(trial.as_of)} · {name(trial.plan_mode)} · {number(trial.judged_pairs)} / {number(trial.expected_pairs)} pairs judged · {number(trial.components)} graph components · {number(trial.unranked)} unranked</p>
          <Table columns={["Method", "Listings scored", "Top-five agreement", "Action changes", "Quantity changes", "Simulated paid pairs"]}
            empty="No comparison variant is available for this final."
            rows={trial.variants.map(variant => ({ key: variant.method, cells: [name(variant.method), number(variant.scored), number(variant.top5_agreement_pct, "%"), number(variant.action_changes.length), number(variant.quantity_changes.length), number(variant.simulated_paid_pairs)] }))} />
          <CandidatePreview portfolio={data.portfolio} trial={trial} read={preview} />
        </article>)}
        {data.trials.length > trialLimit && <button type="button" className={scorecardButton} onClick={() => setTrialLimit(limit => limit + replayPageSize)}>
          Show more saved replays ({trialLimit} of {data.trials.length} shown)
        </button>}
      </div>
    </details>}
  </>;
}

function Metrics({ data, market }: { data: PairwiseMetrics; market: ScorecardMarket }) {
  return <>
    <p className="text-slate-600">Cohorts group saved attempts by protocol, schedule and model. Amounts labelled estimated come from saved jobs or provider estimates. A dash means the measurement was unavailable.</p>
    {data.history_limited && <p className="text-slate-600">Showing the latest {number(data.limit)} saved attempts.</p>}
    {data.observation_truncated && <p role="status">Some provider observations exceeded the reporting limit for this sample.</p>}
    <Table columns={["Protocol", "Schedule", "Provider / model", "Attempts", "Workflow days", "Complete job sets", "Median job estimate (USD)", "Median first preview", "P95 terminal time", "Complete billing attempts"]}
      empty="No instrumented cohorts have been saved for this market."
      rows={data.cohorts.map((cohort, index) => ({ key: index, cells: [name(cohort.protocol), name(cohort.schedule), target(cohort.provider, cohort.model), number(cohort.attempts), number(cohort.workflow_days), number(cohort.sampled), usd(cohort.median_job_estimated_usd), number(cohort.median_first_preview_seconds, " s"), number(cohort.p95_terminal_seconds, " s"), number(cohort.billing_complete_attempts)] }))} />
    <h3 className="font-semibold">Matched baseline and current attempts</h3>
    <Table columns={["Baseline → current", "Market session", "Schedule", "Requested provider / model", "Actual model match", "Judged pairs", "Provider billed (USD)", "Job estimate (USD)", "First scored table", "Terminal time"]}
      empty="No baseline and current attempts meet the matching criteria for this market."
      rows={data.matched.map(match => ({ key: `${match.baseline_attempt_id}-${match.current_attempt_id}`, cells: [
        `#${match.baseline_attempt_id} → #${match.current_attempt_id}`, match.evidence_session ?? unavailable, name(match.schedule), target(match.provider, match.model),
        match.actual_model_match == null ? unavailable : match.actual_model_match ? "Same" : "Different",
        `${number(match.judged_baseline)} → ${number(match.judged_current)}`, `${usd(match.baseline_provider_billed_usd)} → ${usd(match.current_provider_billed_usd)}`,
        `${usd(match.baseline_job_estimated_usd)} → ${usd(match.current_job_estimated_usd)}`,
        `${number(match.baseline_first_scored_seconds, " s")} → ${number(match.current_first_scored_seconds, " s")}`,
        `${number(match.baseline_terminal_seconds, " s")} → ${number(match.current_terminal_seconds, " s")}`] }))} />
    {data.attempts.length > 0 && <details>
      <summary className="cursor-pointer font-medium">{number(data.attempts.length)} saved {data.attempts.length === 1 ? "attempt" : "attempts"}</summary>
      <div className="mt-2">
        <Table columns={["Workflow", "Attempt", "Local run date", "Schedule", "Provider / model", "Status", "Listings", "Judged / eligible / planned", "Abstained", "Rescued on retry", "Jobs / provider calls", "Cache read share / observed calls", "Provider billed (USD)", "Provider estimate (USD)", "Job estimate (USD)", "Job estimate per judgment (USD)", "First preview / first scored / terminal"]}
          empty="No saved attempts available."
          rows={data.attempts.map(attempt => ({ key: attempt.attempt_id, cells: [
            <Link className="font-medium text-indigo-700 underline" key="workflow" href={scorecardHref(market, "pairwise", attempt.sequence, "output")}>Run #{attempt.sequence}</Link>,
            `#${attempt.attempt_id}`, attempt.market_date ?? unavailable, name(attempt.schedule), target(attempt.provider, attempt.model), name(attempt.status), number(attempt.listings),
            `${number(attempt.judged)} / ${number(attempt.eligible)} / ${number(attempt.planned)}`, number(attempt.abstained), number(attempt.retry_rescued),
            `${number(attempt.linked_jobs)} / ${number(attempt.provider_calls)}`, `${number(attempt.cache_read_share == null ? null : 100 * attempt.cache_read_share, "%")} / ${number(attempt.cache_observed_calls)}`,
            usd(attempt.provider_billed_usd), usd(attempt.provider_estimated_usd), usd(attempt.job_estimated_usd), usd(attempt.estimated_usd_per_judgment),
            `${number(attempt.first_preview_seconds, " s")} / ${number(attempt.first_scored_seconds, " s")} / ${number(attempt.terminal_seconds, " s")}`] }))} />
      </div>
    </details>}
    {data.source_notes.length > 0 && <ul className="list-disc pl-5 text-slate-600">{data.source_notes.map(note => <li key={note}>{note}</li>)}</ul>}
  </>;
}

const horizon = (value: string | [number, number] | undefined) => Array.isArray(value) ? `${value[0]}–${value[1]} weeks` : value ?? unavailable;

function Design({ data }: { data: PairwiseDesign }) {
  return <>
    <p className="text-slate-600">{number(data.sample_size)} saved {data.sample_size === 1 ? "attempt" : "attempts"} · {number(data.paid_jobs)} model jobs. Batch and graph experiments replay frozen inputs. Prompt size is measured in UTF-8 bytes.</p>
    {data.samples.length === 0 && <p>No compact Pairwise archives are available for this market.</p>}
    {data.samples.map(sample => {
      const { graph, batching, order_checks: order, policy } = sample;
      const graphRows = [
        { label: "Saved schedule", values: graph.saved_schedule },
        { label: "Balanced replay", values: graph.balanced_replay },
        { label: `Bridge replay · ${number(graph.bridge_replay?.added_pairs.length)} added`, values: graph.bridge_replay?.after },
      ];
      return <details className="rounded-lg border border-slate-200 p-3" key={sample.attempt_id}>
        <summary className="cursor-pointer font-medium">Attempt #{sample.attempt_id} · {name(sample.schedule)}</summary>
        <div className="mt-2 space-y-2">
          <p>Policy {name(sample.policy_status)} · Horizon {horizon(policy?.horizon)} ({name(policy?.horizon_basis)}) · Benchmark {policy?.benchmark ?? unavailable} · Protocol {name(policy?.protocol)}</p>
          <p>Packet {name(sample.packet_status)} · {number(sample.compact_ready_listings)} / {number(sample.ready_listings)} ready listings eligible for the compact prompt</p>
          <h3 className="font-semibold">Comparison graph</h3>
          <Table columns={["Schedule", "Judged / eligible / planned", "Components", "Isolated listings", "Minimum judged opponents", "Listings below target"]}
            empty={name(graph.status)} rows={graphRows.flatMap(({ label, values }) => values ? [{ key: label, cells: [label,
              `${number(values.judged_pairs)} / ${number(values.eligible_pairs)} / ${number(values.expected_pairs)}`, number(values.components),
              number(values.isolated_listings), number(values.minimum_judged_degree), number(values.listings_below_target_degree)] }] : [])} />
          <h3 className="font-semibold">Batch size and prompt footprint</h3>
          <Table columns={["Schedule", "Max pairs", "Grouping", "Batches", "Pairs", "Listing packet copies", "Total prompt bytes", "Largest prompt bytes"]}
            empty={name(batching.status)} rows={[batching, batching.balanced_candidate].flatMap(plan => (plan?.variants ?? []).map(variant => ({
              key: `${plan?.schedule}-${variant.max_pairs}-${variant.grouping}`, cells: [name(plan?.schedule), number(variant.max_pairs), name(variant.grouping), number(variant.batches),
                number(variant.pairs), number(variant.listing_packet_instances), number(variant.total_prompt_bytes), number(variant.max_prompt_bytes)] })))} />
          {batching.planned_orientation && <p>Planned orientation places {number(batching.planned_orientation.listings_in_only_one_position)} listings only on one side. The largest left/right count gap is {number(batching.planned_orientation.max_position_count_gap)}.</p>}
          <h3 className="font-semibold">Saved order reversals</h3>
          <p>{number(order.comparable)} comparable / {number(order.pairs)} recorded · {number(order.agreement_pct, "%")} agreed · {number(order.changed)} changed · {number(order.ambiguous)} ambiguous</p>
        </div>
      </details>;
    })}
    {Object.keys(data.exclusions).length > 0 && <p className="text-slate-600">Excluded samples · {Object.entries(data.exclusions).map(([reason, count]) => `${number(count)} ${name(reason)}`).join(" · ")}</p>}
  </>;
}

export function PairwiseReleaseEvidence({ market, portfolio, client }: {
  market: ScorecardMarket;
  portfolio: AutoRebalancePortfolioKey;
  client: Pick<typeof apiService, "get" | "post">;
}) {
  const api = useMemo(() => scorecardApi(client, portfolio), [client, portfolio]);
  return <section id="pairwise-validation" aria-labelledby="pairwise-validation-heading" className={scorecardPanel + " scroll-mt-24 space-y-3"}>
    <h2 id="pairwise-validation-heading" className="text-lg font-semibold">Pairwise validation</h2>
    <p className="text-sm text-slate-600">{market === "zerodha" ? "India" : "US"} equities · Saved evidence only · No model charges</p>
    <EvidenceSection key={portfolio + "-rollout"} title="Rollout qualification" portfolio={portfolio} read={api.pairwiseRollout}>
      {data => <Rollout data={data} />}
    </EvidenceSection>
    <EvidenceSection key={portfolio + "-metrics"} title="Cost and runtime evidence" portfolio={portfolio} read={api.pairwiseMetrics}>
      {data => <Metrics data={data} market={market} />}
    </EvidenceSection>
    <EvidenceSection key={portfolio + "-ranking"} title="Archived ranking replay" portfolio={portfolio} read={api.pairwiseRankingValidation}>
      {data => <RankingValidation data={data} preview={api.pairwiseCandidatePreview} />}
    </EvidenceSection>
    <EvidenceSection key={portfolio + "-design"} title="Schedule and batching experiments" portfolio={portfolio} read={api.pairwiseDesign}>
      {data => <Design data={data} />}
    </EvidenceSection>
  </section>;
}
