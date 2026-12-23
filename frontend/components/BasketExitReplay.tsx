"use client";

import { useEffect, useState } from "react";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import type { ExitRefinement } from "./BasketAntiChurning";

type Outcomes = {
  cases: number; current_net_bps: number; refined_net_bps: number; lift_bps: number;
  current_turnover_bps: number; refined_turnover_bps: number; high_charge_lift_bps: number;
};
type Replay = {
  status: string; captured_pairs: number; mature_pairs: number; forward_sessions: number; minimum_per_period: number;
  development?: Outcomes | null; holdout?: Outcomes | null; incomplete?: Record<string, number>;
  exclusions?: Record<string, number>; training_sell_charge_orders?: number;
};
type Study = {captured_pairs: number; enabled: boolean; policy_revision: number; result?: Replay | null};
const replayLabel: Record<string, string> = {
  collecting_pairs: "Waiting for completed return windows",
  collecting_holdout: "Collecting the independent holdout",
  waiting_for_comparable_evidence: "Verified prices or comparable broker charges are missing",
  holdout_passed: "Refined exits passed the holdout",
  holdout_no_supported_change: "The holdout did not support changing the policy",
  policy_revision_changed: "Saved settings changed. Refresh the review.",
  evidence_query_bound: "Archived evidence exceeds the replay limit",
};

export function BasketExitReplay({portfolio, refinement, revision, onActivated}: {
  portfolio: "india" | "indmoney_us"; refinement: ExitRefinement; revision: number; onActivated: () => void;
}) {
  const path = `${URLs.runs.create()}/scorecards/${portfolio}/anti-churning/calibration?study=refined_exits`;
  const [study, setStudy] = useState<Study>();
  const [evaluation, setEvaluation] = useState<Replay>();
  const [error, setError] = useState<string>();
  const [pending, setPending] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    apiService.get<Study>(path, {cache:"no-store", signal:controller.signal}).then(data => {
      if (!controller.signal.aborted) setStudy(data);
    }).catch(failure => {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Replay status unavailable");
    });
    return () => controller.abort();
  }, [path, revision]);
  async function evaluate() {
    setPending(true);
    setError(undefined);
    try {
      const result = await apiService.post<Replay>(path, undefined, {timeoutMs:90_000, cache:"no-store"});
      setEvaluation(result);
      if (result.status === "holdout_passed" && !refinement.enabled) onActivated();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "After-cost replay unavailable");
    } finally {
      setPending(false);
    }
  }
  const candidate = Object.entries(refinement.preview).filter(([, row]) =>
    ["Trim", "Sell All"].includes(row.decision) && Number(row.max_sell_quantity) > 0);
  const urgent = Object.values(refinement.preview).filter(row => row.exit_path === "urgent_review").length;
  const report = evaluation ?? study?.result;
  return <section className="space-y-2 rounded-lg border border-slate-200 p-3 text-xs">
    <h3 className="font-bold text-slate-900">Refined exits and after-cost replay</h3>
    <p>{refinement.enabled ? "Refined exits active for this portfolio." : "Refined exits are preview only until the after-cost holdout passes."}</p>
    <p>{candidate.length} refined sell candidates · {urgent} urgent reviews · {report?.captured_pairs ?? study?.captured_pairs ?? "—"} frozen comparisons.</p>
    {candidate.length > 0 && <details><summary className="cursor-pointer font-semibold">Review refined exit candidates</summary>
      <ul className="mt-1 space-y-1">{candidate.map(([key, row]) => <li key={key}>
        {key} · {row.decision} · {row.max_sell_quantity} units · {row.reason}
        {row.exit_caution && <span className="block text-amber-800">{row.exit_caution}</span>}
      </li>)}</ul>
    </details>}
    {report && <div role="status" className="space-y-1">
      <p>{replayLabel[report.status] ?? report.status} · {report.mature_pairs} mature comparisons · {report.forward_sessions} sessions per return window.</p>
      <p>{report.minimum_per_period} complete comparisons are required in each of the development and holdout periods.</p>
      {report.training_sell_charge_orders != null && <p>{report.training_sell_charge_orders} prior broker sell charges available for estimation.</p>}
      {([["Development", report.development], ["Holdout", report.holdout]] as const).map(([label, result]) => result && <p key={label}>
        {label} ({result.cases}) · current {result.current_net_bps.toFixed(2)} bps · refined {result.refined_net_bps.toFixed(2)} bps · after-cost difference {result.lift_bps.toFixed(2)} bps.
        {" "}Turnover {result.current_turnover_bps.toFixed(2)} / {result.refined_turnover_bps.toFixed(2)} bps · high-charge difference {result.high_charge_lift_bps.toFixed(2)} bps.
      </p>)}
      {Object.entries({...report.exclusions, ...report.incomplete}).filter(([, count]) => count > 0).map(([reason, count]) =>
        <p key={reason}>{reason.replaceAll("_", " ")} · {count}</p>)}
    </div>}
    <button type="button" disabled={pending} className="rounded border px-2 py-1 font-semibold disabled:opacity-50"
      onClick={() => void evaluate()}>{pending ? "Running after-cost replay…" : "Run after-cost replay"}</button>
    {error && <p role="alert" className="text-red-800">{error}</p>}
  </section>;
}
