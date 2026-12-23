"use client";

import { Fragment, useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { apiService } from "@/services/api";
import { URLs } from "@/lib/urls";

const checks = [
  ["data", "Data Validation"], ["threat", "Threat Assessment"],
  ["holding", "Holding Period & Protection"], ["decline", "Score Deterioration"],
  ["persistence", "Signal Persistence"], ["sessionMean", "5 Completed Session Mean"], ["thesis", "Thesis Validation"],
  ["entryBlockers", "Entry Blockers"], ["exitBlockers", "Exit Blockers"], ["fifoQuantity", "Mature / Protected FIFO"], ["expiry", "Protection Expiry / Recheck"],
  ["replacement", "Replacement Advantage"], ["restrictions", "Trade Restrictions"],
] as const;
const toggle = "Anti-Churning";
const decisionLabels = ["Stage 4 Signal", "Anti-Churning Decision", "Anti-Churning Reason", "Guarded Target Weight"];

type Blocker = {code: string; reason: string};
type FifoLot = {purchase_date: string; quantity: string; completed_sessions: number | null; remaining_sessions: number | null; projected_expiry?: string | null};
type CloseObservation = {session: string; status: string; purchase_score: number | null; score: number | null; final_id: number | null};
type ExitDecision = {decision: string; reason: string; max_sell_quantity: string; current_sell_quantity?: string; exit_path?: string | null; exit_caution?: string | null};
export type ExitRefinement = {version: string; enabled: boolean; qualified: boolean; preview: Record<string, ExitDecision>};
export type ChurnRow = {
  decision: string; reason: string; checks: Record<string, string>;
  max_sell_quantity: string; holding_quantity: string; stage4_signal: string | null;
  entry_blockers?: Blocker[]; exit_blockers?: Blocker[];
  mature_fifo_quantity?: string | null; protected_fifo_quantity?: string | null;
  fifo_lots?: FifoLot[]; reentry_remaining_sessions?: number | null; reentry_projected_expiry?: string | null; calendar_session?: string | null;
  rank: number | null; max_buy_amount: string; reference_price: string | null;
  five_session_mean: number | null; five_session_count: number; chart_source: string | null; chart_session: string | null; threat_output_id: number | null;
  thesis_evidence?: {status: string; reason: string; support: number | null; closes?: Array<{session: string; close: number}>} | null;
  persistence_evidence?: CloseObservation[];
  exit_path?: string | null; exit_caution?: string | null;
};
type ReplayThreshold = {protected_window_sell_fills?: number; early_sell_notional?: string; early_sale_gross_pnl?: string; illustrative_early_sale_fees?: Record<string,string>};
type Replay = ReplayThreshold & {start?: string; end?: string; sell_fills?: number; verified_sell_fills?: number; unknown_sell_fills?: number; protection_sessions?: number; threshold_sensitivity?: Record<string, ReplayThreshold>; calibration_status?: string; basis?: string; error?: string};
export type ChurnPolicyValues = {
  protection_sessions: number; reentry_sessions: number; decline_points: number; confirmation_sessions: number;
  retention_buffer: number; replacement_points: number; weight_tolerance: number; weekly_sell_fraction: number; cash_reserve_fraction: number;
};
export type ChurnPolicyDraft = {revision: number; values: ChurnPolicyValues | null; requestId: string};
export const sameChurnPolicy = (a?: ChurnPolicyValues, b?: ChurnPolicyValues | null) =>
  Boolean(a && b && Object.keys(b).length === 9 &&
    (Object.keys(b) as (keyof ChurnPolicyValues)[]).every(key => a[key] === b[key]));
export type Review = {
  preview?: boolean; base_policy_revision?: number;
  policy_revision?: number; policy_settings?: ChurnPolicyValues;
  replay?: Replay;
  refinement?: ExitRefinement;
  policy: string; final_id: number; snapshot_id: number | null; snapshot_at?: string | null; checked_at: string;
  rows: Record<string, ChurnRow>; available_cash: string | null; assets: string | null;
  holding_count: number; max_stocks: number; weekly_sold: string; weekly_sell_budget: string;
};

export function useAntiChurningReview(open: boolean, portfolio: "india" | "indmoney_us",
  owner: string | number | null | undefined, finalId: number | undefined, snapshotAt: string | undefined,
  maxStocks: number, draft: ChurnPolicyDraft | null = null) {
  const key = JSON.stringify([portfolio, owner, finalId, snapshotAt, maxStocks]);
  const [state, setState] = useState<{key: string; data?: Review; error?: string}>();
  const draftKey = draft ? JSON.stringify([key, draft]) : null;
  const [previewState, setPreviewState] = useState<{key: string; data?: Review; error?: string}>();
  const [expanded, setExpanded] = useState(false);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!open || !finalId || !owner || !Number.isInteger(maxStocks) || maxStocks < 1 || maxStocks > 100) return;
    const controller = new AbortController();
    const params = new URLSearchParams({final_id: String(finalId), max_stocks: String(maxStocks)});
    apiService.get<Review>(`${URLs.runs.create()}/scorecards/${portfolio}/anti-churning/review?${params}`, {
      signal: controller.signal, timeoutMs: 60_000, cache: "no-store",
    }).then(data => {
      if (controller.signal.aborted) return;
      if (data.preview || data.final_id !== finalId || data.max_stocks !== maxStocks ||
          !["anti-churning-v1", "anti-churning-v2", "anti-churning-exits-v3"].includes(data.policy) || !data.rows) {
        throw new Error("Anti-churning review response did not match the saved final.");
      }
      setState({key, data});
    }).catch(error => {
      if (!controller.signal.aborted) setState({key, error: error instanceof Error ? error.message : "Review unavailable"});
    });
    return () => controller.abort();
  }, [open, portfolio, owner, finalId, key, maxStocks, version]);
  useEffect(() => {
    if (!open || !finalId || !owner || !draftKey || !Number.isInteger(maxStocks) || maxStocks < 1 || maxStocks > 100) return;
    // The serialized key includes the full market/account/final/portfolio/draft.
    // Every change invalidates the old result immediately; rapid edits coalesce.
    const [, requested] = JSON.parse(draftKey) as [string, ChurnPolicyDraft];
    if (!requested.values) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      apiService.post<Review>(`${URLs.runs.create()}/scorecards/${portfolio}/anti-churning/preview`, {
        final_id: finalId, max_stocks: maxStocks, revision: requested.revision, values: requested.values,
      }, {signal: controller.signal, timeoutMs: 60_000, cache: "no-store"}).then(data => {
        if (controller.signal.aborted) return;
        if (!data.preview || data.base_policy_revision !== requested.revision || data.final_id !== finalId ||
            data.max_stocks !== maxStocks || !data.rows || !sameChurnPolicy(data.policy_settings, requested.values)) {
          throw new Error("Preview did not match the current draft.");
        }
        setPreviewState({key: draftKey, data});
      }).catch(error => {
        if (!controller.signal.aborted) setPreviewState({key: draftKey, error: error instanceof Error ? error.message : "Preview unavailable"});
      });
    }, 300);
    return () => {window.clearTimeout(timer); controller.abort();};
  }, [open, portfolio, owner, finalId, maxStocks, draftKey, version]);
  useEffect(() => {
    try { setExpanded(window.localStorage.getItem("credx:anti-churning-columns:" + owner + ":" + portfolio) === "true"); }
    catch { setExpanded(false); }
  }, [owner, portfolio]);
  const toggleExpanded = () => {
    setExpanded(!expanded);
    try { window.localStorage.setItem("credx:anti-churning-columns:" + owner + ":" + portfolio, String(!expanded)); }
    catch { /* Preference only; review is always fetched. */ }
  };
  const matching = state?.key === key ? state : undefined;
  const preview = draftKey && previewState?.key === draftKey ? previewState : undefined;
  const previewActive = draft !== null;
  return { data: previewActive ? preview?.data : matching?.data,
    savedData: matching?.data, previewActive,
    error: previewActive ? (draft.values ? preview?.error : "Enter valid thresholds to preview.") : matching?.error,
    loading: Boolean(open && finalId && (previewActive ? draft.values && !preview : !matching)),
    expanded, toggleExpanded, retry: () => {setState(undefined); setPreviewState(undefined); setVersion(v => v + 1);} };
}
export function churnColumns(expanded: boolean) {
  return { after: "Action New", independent: true, labels: [toggle, ...(expanded ? checks.map(([, label]) => label) : []), ...decisionLabels] };
}
export function churnHeaders(expanded: boolean, bodyId: string, onToggle: () => void) {
  return <Fragment>
    <th data-column-label={toggle} className="px-2 py-2">
      <button type="button" aria-label="Anti-Churning" aria-expanded={expanded} aria-controls={bodyId}
        title={expanded ? "Hide anti-churning checks" : "Show anti-churning checks"} onClick={onToggle}
        className={`inline-flex size-8 items-center justify-center rounded-md border ${expanded ? "border-violet-300 bg-violet-100" : "border-transparent hover:bg-slate-100"}`}>
        <ShieldCheck size={20} className="text-violet-700" />
      </button>
    </th>
    {expanded && checks.map(([, label]) => <th key={label} data-column-label={label} className="min-w-44 px-3 py-2 bg-violet-50 text-violet-900">{label}</th>)}
    {decisionLabels.map(label => <th key={label} data-column-label={label} className="px-3 py-2 font-semibold text-violet-900">{label}</th>)}
  </Fragment>;
}
// The engine evaluates both directions, independently of the raw allocation.
// For a non-executable raw entry, a sell-only FIFO reason must never be
// promoted to the primary reason. Keep urgent manual-review findings intact.
export function directionalBlockerReason(row: ChurnRow, rawAction: string | null | undefined) {
  if (row.decision === "Manual Review" || !["buy new", "add more"].includes(rawAction?.toLowerCase() ?? "")) return undefined;
  const blockers = row.entry_blockers;
  if (!blockers?.length) return undefined;
  return (blockers.find(item => item.reason === row.reason) ?? blockers[0]).reason;
}
function checkValue(key: string, row: ChurnRow | undefined, loading: boolean) {
  if (!row) return loading ? "Checking…" : "Unavailable";
  if (key === "sessionMean") return row.five_session_mean == null ? "Unavailable" : `${row.five_session_mean.toFixed(2)} / 100 · ${row.five_session_count}/5 sessions`;
  if (key === "entryBlockers" || key === "exitBlockers") {
    if (key === "exitBlockers" && Number(row.holding_quantity) === 0) return "N/A — not held";
    const blockers = key === "entryBlockers" ? row.entry_blockers : row.exit_blockers;
    return blockers == null ? "Unavailable" : blockers.length ? blockers.map(item => item.reason).join(" · ") : "No blocker in this stage; sizing still applies";
  }
  if (key === "fifoQuantity") return Number(row.holding_quantity) === 0 ? "N/A — not held" :
    `${row.mature_fifo_quantity ?? "Unavailable"} mature / ${row.protected_fifo_quantity ?? "Unavailable"} protected shares`;
  if (key === "expiry") {
    const expiry = (remaining: number | null | undefined, projected: string | null | undefined) =>
      remaining == null ? "Unavailable" : remaining === 0 ? "Protection elapsed" :
        `${remaining} sessions left${projected ? " · projected after close " + projected : " · date unverified"}`;
    const lots = row.fifo_lots;
    const lotText = lots?.map(lot => `${lot.purchase_date} (${lot.quantity}): ${expiry(lot.remaining_sessions, lot.projected_expiry)}`).join(" · ");
    const reentry = row.reentry_remaining_sessions == null ? "" : " · Re-entry: " + expiry(row.reentry_remaining_sessions, row.reentry_projected_expiry);
    return (lotText || (lots == null ? "Unavailable" : "No open lots")) + reentry + (row.calendar_session ? " · calendar through " + row.calendar_session : "");
  }
  return row.checks[key] ?? "Unavailable";
}
export function churnCells(expanded: boolean, row: ChurnRow | undefined, loading: boolean, weight?: number | null, draftReason?: string) {
  const decision = row?.decision ?? (loading ? "Checking…" : "Manual Review");
  const reason = draftReason ?? row?.reason ?? "Review evidence pending";
  return <Fragment>
    <td data-column-label={toggle} className="px-2" />
    {expanded && checks.map(([key, label]) => <td key={key} data-column-label={label} className="min-w-44 max-w-64 px-3 py-2 text-xs text-slate-700">
      {checkValue(key, row, loading)}
      {key === "thesis" && row?.chart_source && /^https?:\/\//i.test(row.chart_source) && <a href={row.chart_source} target="_blank" rel="noopener noreferrer" className="block underline">Chart source · {row.chart_session}</a>}
      {key === "threat" && row?.threat_output_id && <small className="block">Assessment #{row.threat_output_id}</small>}
    </td>)}
    <td data-column-label={decisionLabels[0]} className="whitespace-nowrap px-3 py-2">{row?.stage4_signal ?? "Unavailable"}</td>
    <td data-column-label={decisionLabels[1]} className="whitespace-nowrap px-3 py-2">
      <span className={`rounded-full px-2 py-1 text-xs font-semibold ${decision === "Hold" ? "bg-blue-100 text-blue-800" :
        decision === "Manual Review" || decision === "Watchlist" ? "bg-amber-100 text-amber-900" : "bg-emerald-100 text-emerald-800"}`}>{decision}</span>
    </td>
    <td data-column-label={decisionLabels[2]} className="min-w-48 max-w-72 px-3 py-2 text-xs text-slate-700">
      {row?.exit_caution ? <>{reason}<p className="mt-1 text-amber-800">{row.exit_caution}</p></> : reason}
    </td>
    <td data-column-label={decisionLabels[3]} className="whitespace-nowrap px-3 py-2">{weight == null || !Number.isFinite(weight) ? "Unavailable" : (Math.max(0,weight)*100).toFixed(2)+"%"}</td>
  </Fragment>;
}

type RiskStatus = {enabled: boolean; budget_inr: number; attempt_id: number | null; status: string; notice?: string};
export function AntiChurningRiskControls({portfolio, finalId, owner, onReview}: {
  portfolio: "india" | "indmoney_us"; finalId: number; owner: string | number | null | undefined; onReview: () => void;
}) {
  const key = JSON.stringify([owner, portfolio, finalId]);
  const [state, setState] = useState<{key: string; value?: RiskStatus; error?: string}>();
  const [pending, setPending] = useState(false);
  const path = `${URLs.runs.create()}/scorecards/${portfolio}/anti-churning/risk?final_id=${finalId}`;
  useEffect(() => {
    if (!owner) return;
    const controller = new AbortController();
    apiService.get<RiskStatus>(path, {signal: controller.signal})
      .then(value => {if (!controller.signal.aborted) setState({key,value});})
      .catch(error => {if (!controller.signal.aborted) setState({key,error: String(error.message ?? error)});});
    return () => controller.abort();
  }, [key, path, owner]);
  const value = state?.key === key ? state.value : undefined;
  const error = state?.key === key ? state.error : undefined;
  async function configure(enabled: boolean) {
    setPending(true);
    try {
      const result = await apiService.put<RiskStatus>(path + "&enabled=" + enabled);
      setState({key,value: result});
      onReview();
    } catch (e) {
      setState({key, value, error: e instanceof Error ? e.message : String(e)});
    } finally { setPending(false); }
  }
  return <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
    {value ? <>
      <span>Independent threat review: {value.enabled ? "Enabled" : "Off"} · {value.status.replaceAll("_", " ")}{value.attempt_id ? ` #${value.attempt_id}` : ""} · ≤ ₹{value.budget_inr}/workflow, within existing run limits.</span>
      <button type="button" disabled={pending} className="rounded border border-violet-300 px-2 py-1 disabled:opacity-50"
        onClick={() => void configure(!value.enabled)}>{value.enabled ? "Disable future reviews" : "Enable capped risk reviews"}</button>
      {value.enabled && ["not_requested", "admission_blocked"].includes(value.status) && <button disabled={pending} type="button" className="underline" onClick={() => void configure(true)}>Check this scan</button>}
      {value.notice && <span role="status">{value.notice}</span>}
    </> : <span>{error ? "Risk settings unavailable" : "Checking risk settings…"}</span>}
    {error && <span role="alert">{error}</span>}
  </div>;
}

export function AntiChurningReplay({ replay, portfolio }: { replay: Replay; portfolio: "india" | "indmoney_us" }) {
  const currency = portfolio === "india" ? "INR" : "USD";
  const money = (value?: string) => value != null && value.trim() !== "" && Number.isFinite(Number(value))
    ? new Intl.NumberFormat("en-US", { style: "currency", currency }).format(Number(value)) : "Unavailable";
  if (replay.error) return <p className="text-xs" role="status">{replay.error}</p>;
  return <div className="space-y-1 text-xs">
    <p>Historical FIFO check ({replay.start ?? "Unavailable"}–{replay.end ?? "Unavailable"}): {replay.protected_window_sell_fills ?? "Unavailable"} early-sale fills / {replay.sell_fills ?? "Unavailable"} total{replay.verified_sell_fills != null && ` · ${replay.verified_sell_fills} verified`} · {replay.unknown_sell_fills ?? "Unavailable"} uncertain. Early sale notional {money(replay.early_sell_notional)}; illustrative 10/25 bps fees {money(replay.illustrative_early_sale_fees?.["10"])} / {money(replay.illustrative_early_sale_fees?.["25"])}. Not a return forecast.</p>
    {replay.threshold_sensitivity && <details>
      <summary className="cursor-pointer font-medium">Historical holding-period sensitivity (common verified cohort)</summary>
      <div className="overflow-x-auto">
        <table className="mt-1 text-xs">
          <thead><tr><th className="p-1">Protection sessions</th><th className="p-1">Early sale fills</th><th className="p-1">Early notional</th><th className="p-1">Actual gross FIFO P&amp;L</th><th className="p-1">Illustrative 10/25 bps fees</th></tr></thead>
          <tbody>{Object.entries(replay.threshold_sensitivity).sort(([a], [b]) => Number(a) - Number(b)).map(([n, stats]) => <tr key={n} className={Number(n) === replay.protection_sessions ? "bg-violet-100 font-semibold" : "even:bg-slate-50"}>
            <td className="p-1">{n}{Number(n) === replay.protection_sessions ? " (current)" : ""}</td>
            <td className="p-1 text-right">{stats.protected_window_sell_fills ?? "Unavailable"}</td>
            <td className="p-1 text-right">{money(stats.early_sell_notional)}</td>
            <td className="p-1 text-right">{money(stats.early_sale_gross_pnl)}</td>
            <td className="p-1 text-right">{money(stats.illustrative_early_sale_fees?.["10"])} / {money(stats.illustrative_early_sale_fees?.["25"])}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p>{replay.basis}</p>
      {replay.calibration_status === "insufficient_counterfactual_evidence" && <p className="font-medium text-amber-800">Calibration not established: verified counterfactual price paths, actual trading costs and out-of-sample validation are required. The live policy is unchanged.</p>}
    </details>}
  </div>;
}
