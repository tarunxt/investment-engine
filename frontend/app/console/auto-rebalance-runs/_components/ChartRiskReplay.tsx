"use client";

import { useEffect, useState } from "react";

import { formatApiTimestamp } from "@/lib/datetime";
import { URLs } from "@/lib/urls";
import {
  captureWorkflowOwner, isCurrentWorkflowOwner, onWorkflowOwnerInvalidated,
} from "@/lib/workflowOwnerLifetime";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { apiService } from "@/services/api";

const horizons = ["1", "5", "20"] as const;
type Horizon = typeof horizons[number];
type Segment = "held_risk" | "overnight" | "entry_timing";
type Evidence = Record<Horizon, number>;
type ReplayMark = { session: string; open_return: number };
type ReplayRow = {
  listing: string;
  category: Segment;
  decision_evidence: string | null;
  attribution_signal: { label: string | null; known_at: string } | null;
  entry_observation: { status: string; reason_code: string; quote_price: number | null; sourced: boolean } | null;
  gap_fraction: number | null;
  marks: Partial<Record<Horizon, ReplayMark>>;
  gross_loss_after_open: number | null;
  gross_upside_after_open: number | null;
  reference_turnover: number | null;
};
type ReplayGroup = {
  category: Segment;
  tier: string;
  listings: number;
  sourced: number;
  marked: Evidence;
  signals_with_outcomes: number;
  positive_after_open: number;
};
type ReplayReport = {status: "disabled" | "unavailable"; reason: string} | {
  status: "shadow";
  revision_id: number;
  final_id: number;
  cutoff: string;
  snapshot_at: string;
  version: string;
  input_hash: string;
  outcome_hash: string;
  currency: string | null;
  coverage: Record<"listings" | "sourced" | Segment, number> & {outcomes: Evidence};
  groups: ReplayGroup[];
  rows: ReplayRow[];
  execution: string;
  reconstruction_note: string;
  pilot_required: number;
};

const names: Record<Segment, string> = {
  overnight: "Overnight exposure",
  held_risk: "Held-position risk",
  entry_timing: "Entry timing",
};
const percent = new Intl.NumberFormat("en-IN", {style: "percent", maximumFractionDigits: 2});
const ratio = (value: number | null | undefined) => value == null ? "Unverified" : percent.format(value);

function currency(value: number | null, code: string | null) {
  if (value == null || (code !== "USD" && code !== "INR")) return "Unverified";
  return new Intl.NumberFormat("en-IN", {style: "currency", currency: code}).format(value);
}

function ReplayEvidence({ report }: {report: Extract<ReplayReport, {status: "shadow"}>}) {
  const coverage = report.coverage;
  return (
    <div className="mt-4 space-y-5 text-sm text-slate-700">
      <p>Saved final #{report.final_id} from revision #{report.revision_id}. Decision cutoff {formatApiTimestamp(report.cutoff)}.
        Holdings captured {formatApiTimestamp(report.snapshot_at)}.</p>
      <dl className="grid gap-3 rounded-lg bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-4">
        <div><dt>Verified decision inputs</dt><dd className="font-semibold">{coverage.sourced} of {coverage.listings}</dd></div>
        <div><dt>Verified outcomes in 1 / 5 / 20 sessions</dt><dd className="font-semibold">{horizons.map(key => coverage.outcomes[key]).join(" / ")}</dd></div>
        <div><dt>Saved overnight / held risk</dt><dd className="font-semibold">{coverage.overnight} / {coverage.held_risk}</dd></div>
        <div><dt>Saved entry observations</dt><dd className="font-semibold">{coverage.entry_timing || "Unavailable"}</dd></div>
      </dl>
      <p>{report.execution} Gross estimates assume the full saved position at the opening reference.
        Fees, slippage and feasible turnover require separate execution evidence.</p>
      {report.groups.length > 0 && (
        <div className="overflow-auto">
          <table className="w-full text-left">
            <caption className="pb-2 text-left font-semibold">Coverage by category and discovery tier</caption>
            <thead><tr className="border-b text-xs text-slate-600">
              {["Category", "Tier", "Verified inputs", "1 / 5 / 20 outcomes", "Positive after open"].map(header =>
                <th key={header} scope="col" className="p-2">{header}</th>)}
            </tr></thead>
            <tbody>{report.groups.map(group => (
              <tr key={group.category + group.tier} className="border-b border-slate-100">
                <td className="p-2">{names[group.category]}</td>
                <td className="p-2 capitalize">{group.tier}</td>
                <td className="p-2">{group.sourced} / {group.listings}</td>
                <td className="p-2">{horizons.map(key => group.marked[key]).join(" / ")}</td>
                <td className="p-2">{group.signals_with_outcomes
                  ? `${group.positive_after_open} / ${group.signals_with_outcomes} flagged with outcomes`
                  : "Unverified"}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      <details>
        <summary className="cursor-pointer font-semibold">Listing-level replay</summary>
        <div className="mt-2 max-h-96 overflow-auto">
          <table className="w-full text-left">
            <thead><tr className="border-b text-xs text-slate-600">
              {["Listing", "Observed alert", "Entry review quote", "Opening gap", "Forward from opening 1 / 5 / 20", "Gross loss after open", "Upside foregone", "Reference turnover"].map(header =>
                <th scope="col" className="p-2" key={header}>{header}</th>)}
            </tr></thead>
            <tbody>{report.rows.map(row => (
              <tr key={row.listing} className="border-b border-slate-100">
                <th scope="row" className="p-2 font-semibold">{row.listing}</th>
                <td className="p-2">{row.attribution_signal?.label ?? "Unavailable"}</td>
                <td className="p-2">{row.entry_observation?.sourced
                  ? currency(row.entry_observation.quote_price, report.currency)
                  : "Unverified"}</td>
                <td className="p-2">{ratio(row.gap_fraction)}</td>
                <td className="p-2">{horizons.map(key => ratio(row.marks[key]?.open_return)).join(" / ")}</td>
                <td className="p-2">{currency(row.gross_loss_after_open, report.currency)}</td>
                <td className="p-2">{currency(row.gross_upside_after_open, report.currency)}</td>
                <td className="p-2">{currency(row.reference_turnover, report.currency)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      </details>
      <p>{report.reconstruction_note}</p>
      <p>Buy selection requires a reviewed holdout with at least {report.pilot_required} complete runs for this account and market.</p>
      <details>
        <summary className="cursor-pointer font-semibold">Replay identifiers</summary>
        <p className="mt-2 break-all font-mono text-xs">Policy {report.version}<br/>Decision {report.input_hash}<br/>Forward outcomes {report.outcome_hash}</p>
      </details>
    </div>
  );
}

export function ChartRiskReplay({portfolio, sequence}: {portfolio: "india" | "indmoney_us"; sequence: number}) {
  const [open, setOpen] = useState(false);
  const [report, setReport] = useState<ReplayReport | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => onWorkflowOwnerInvalidated(() => {
    setOpen(false);
    setReport(null);
    setFailed(false);
  }), []);

  useEffect(() => {
    if (!open) return;
    const owner = captureWorkflowOwner();
    if (!owner) return;
    const controller = new AbortController();
    const endpoint = `${URLs.runs.list()}/scorecards/${portfolio}/workflows/${sequence}/chart-risk-replay`;
    void workflowOwnedApi(apiService, owner).get<ReplayReport>(endpoint, {signal: controller.signal}).then(
      result => { if (!controller.signal.aborted && isCurrentWorkflowOwner(owner)) setReport(result); },
      () => { if (!controller.signal.aborted && isCurrentWorkflowOwner(owner)) setFailed(true); },
    );
    return () => controller.abort();
  }, [open, portfolio, sequence]);

  return (
    <details className="rounded-xl border bg-white p-4" open={open} onToggle={event => {
      if (event.currentTarget.open) setFailed(false);
      setOpen(event.currentTarget.open);
    }}>
      <summary className="cursor-pointer font-semibold">Chart &amp; Risk Replay</summary>
      {open && (failed
        ? <p className="mt-3 text-sm text-slate-600" role="status">Replay could not be loaded. Collapse and reopen to retry.</p>
        : report
          ? report.status === "shadow"
            ? <ReplayEvidence report={report} />
            : <p className="mt-3 text-sm text-slate-600">{report.reason}</p>
          : <p className="mt-3 text-sm text-slate-600" role="status">Loading saved replay evidence…</p>)}
    </details>
  );
}
