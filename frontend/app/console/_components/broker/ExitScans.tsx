"use client";

import { useContext, useEffect, useState } from "react";
import { AuthContext } from "@/hooks/useAuth";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { ProtectiveShadow } from "@/components/scorecards/ProtectiveShadow";
import type { ProtectiveShadowProposal } from "@/lib/independentScorecards";

export type ExitMarket = "india" | "us";
type Evidence = {
  status: string; reason: string; evidence_revision: string; check_cutoff: string;
  source_url?: string; as_of?: string; published_at?: string; received_at?: string;
  close?: number; support?: number;
};
export type ExitCoverageRow = {
  listing: string; identity: string | null; units: number | null; holding_status: string;
  technical_status: string; threat_status: string; risk_exit_status: string;
  active_level: number | null; verified_ltp: number | null; distance_percent: number | null;
  threat_score: number | null; technical_evidence: Evidence | null; filings: Evidence[];
  identity_reason: string | null;
  shadow_proposals?: {input_revision: number; projection_only?: boolean; reason?: string; proposals: Record<string, ProtectiveShadowProposal>};
};
type Track = {status: string; blocker: string; assessed: number; legacy_checked_at: string | null; next_scheduled_run?: string | null};
type ExitCoverage = {
  market: ExitMarket; mode: string; capture_key: string | null; captured_at: string | null;
  capture_valid: boolean; shadow_input_revision?: number; expected_holdings: number; reconciled_holdings: number; unaccounted_holdings: number;
  shadow_coverage?: {exact_matches: number; evidence_gaps: number; total_rows: number};
  technical: Track; threat: Track; urgent_count: number | null; notifications_status: string; rows: ExitCoverageRow[];
};

export function useExitCoverage(market: ExitMarket, enabled = true, refresh = 0) {
  const userId = useContext(AuthContext)?.user?.id;
  const [state, setState] = useState<{scope: string; data: ExitCoverage | null; error: boolean; failure?: string} | null>(null);
  const scope = `${userId}:${market}`;
  useEffect(() => {
    if (!enabled || !userId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const data = await apiService.get<ExitCoverage>(URLs.dashboard.exitCoverage(market), {signal: controller.signal});
        if (!controller.signal.aborted) setState({scope, data, error: false});
      } catch (error) {
        const status = error && typeof error === "object" && "status" in error && typeof error.status === "number" ? error.status : null;
        const failure = status === 504 ? "Stored evidence read reached its bounded deadline." : status === 503 ? "Stored evidence service is unavailable." : status === 401 ? "Authentication is required." : status ? `HTTP ${status}.` : "Stored evidence request failed.";
        if (!controller.signal.aborted) setState({scope, data: null, error: true, failure});
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(read, 60_000);
      }
    }
    void read();
    return () => {controller.abort(); clearTimeout(timer);};
  }, [scope, market, enabled, userId, refresh]);
  return enabled && state?.scope === scope ? state : null;
}

function time(value?: string | null) {
  if (!value || !Number.isFinite(Date.parse(value))) return "Unavailable";
  return new Intl.DateTimeFormat("en-IN", {dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata"}).format(new Date(value)) + " IST";
}
function price(value: number | null | undefined, market: ExitMarket) {
  return value == null || !Number.isFinite(value) ? "Unavailable" : new Intl.NumberFormat("en-IN", {
    style: "currency", currency: market === "india" ? "INR" : "USD", maximumFractionDigits: 4,
  }).format(value);
}
export function exitScansHref(market: ExitMarket) {
  return `/console/${market === "india" ? "zerodha" : "indmoney-us"}#exit-scans`;
}

function EvidenceDetails({evidence}: {evidence: Evidence}) {
  return <div className="space-y-1 border-t border-slate-200 py-2 text-xs">
    <p><strong>{evidence.status}</strong> · {evidence.reason}</p>
    <p>Publication/bar {time(evidence.published_at ?? evidence.as_of)} · Received {time(evidence.received_at)}</p>
    <p>Saved check {time(evidence.check_cutoff)} · Revision {evidence.evidence_revision}</p>
    {evidence.source_url?.startsWith("https://") && <a className="underline text-blue-800" href={evidence.source_url} target="_blank" rel="noreferrer">Primary source</a>}
  </div>;
}

export function ExitRiskCell({state, listing, identity, market}: {state: ReturnType<typeof useExitCoverage>; listing: string; identity?: string | null; market: ExitMarket}) {
  const row = identity ? state?.data?.rows.find(row => row.listing === listing && row.identity === identity) : undefined;
  const status = state?.error ? "Evidence unavailable" : !state ? "Checking evidence" : "Evidence Pending";
  return <div className="max-w-[15rem] text-xs">
    <a href={exitScansHref(market)} className="inline-block rounded-md bg-amber-100 px-2 py-1 font-semibold text-amber-900 underline">{status}</a>
    <p>Technical: {row?.technical_status ?? "Unverified"} · Threat: {row?.threat_status ?? "Unverified"}</p>
    {row?.technical_evidence && row.technical_evidence.status !== "No alert" && row.technical_evidence.status !== "Unverified" &&
      <details><summary>Historical support review</summary><EvidenceDetails evidence={row.technical_evidence}/></details>}
    {!!row?.filings.length && <details><summary>{row.filings.length} historical filings</summary>{row.filings.map((item, i) => <EvidenceDetails key={i} evidence={item}/>)}</details>}
  </div>;
}

function StateHeader({track, total}: {track: Track; total: number}) {
  return <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
    <strong>{track.status} · {track.assessed}/{total} holdings independently assessed</strong>
    <p>{track.blocker}</p>
    <p className="text-xs">Last legacy check: {time(track.legacy_checked_at)}</p>
  </div>;
}

export function ExitScans({market}: {market: ExitMarket}) {
  const [refresh, setRefresh] = useState(0);
  const [building, setBuilding] = useState(false);
  const [receiptMessage, setReceiptMessage] = useState<string | null>(null);
  const state = useExitCoverage(market, true, refresh);
  const data = state?.data;
  async function build() {
    setBuilding(true);
    setReceiptMessage(null);
    try {
      const receipt = await apiService.post<{receipt_id: number; revision_id: number; reused: boolean}>(URLs.dashboard.exitCoverage(market) + "/shadow", {});
      setReceiptMessage(`Shadow receipt #${receipt.receipt_id} · input revision #${receipt.revision_id}${receipt.reused ? " · reused saved output" : " · saved"}.`);
      setRefresh(value => value + 1);
    } catch (error) {
      setReceiptMessage(error instanceof Error ? error.message : "Shadow archive read failed.");
    } finally {setBuilding(false);}
  }
  return <div id="exit-scans" className="space-y-4 scroll-mt-16">
    <header><h2 className="text-xl font-bold">Exit Scans</h2>
      <p className="text-sm text-slate-700">Independent risk coverage · manual review only. No broker order is authorized here.</p></header>
    {!state && <p role="status">Loading latest saved holdings and risk evidence…</p>}
    {state?.error && <p role="alert" className="rounded-lg border border-red-300 p-3 text-red-800">Risk coverage could not be loaded. {state.failure} Do not treat this as no risk. <button type="button" className="ml-2 underline font-medium" onClick={()=>setRefresh(value=>value+1)}>Retry coverage</button></p>}
    {data && <>
      <p className="text-sm">Saved holdings capture {time(data.captured_at)} · {data.reconciled_holdings}/{data.expected_holdings} reconciled listings · {data.unaccounted_holdings} unaccounted rows.
        {!data.capture_valid && " Holdings capture missing or invalid; membership is unavailable."} This is not a live broker synchronization.</p>
      <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
        <h3 className="text-lg font-semibold">Live Technical Stop-Loss Monitor</h3>
        <StateHeader track={data.technical} total={data.expected_holdings}/>
        {data.shadow_input_revision && <div className="flex flex-wrap items-center gap-2 text-sm"><button type="button" disabled={building} onClick={build} className="rounded border border-slate-400 px-3 py-2 font-medium">{building ? "Reading archive…" : "Build / read shadow from saved input"}</button><span>Input revision #{data.shadow_input_revision} · no provider calls or active stop</span></div>}
        {receiptMessage && <p role="status" className="text-xs">{receiptMessage}</p>}
        {data.shadow_coverage && <p className="text-xs">Exact shadow linkage: {data.shadow_coverage.exact_matches}/{data.shadow_coverage.total_rows} holdings · {data.shadow_coverage.evidence_gaps} explicit evidence gaps. A linked record is not an active stop.</p>}
        <div className="overflow-x-auto"><table className="w-full min-w-[56rem] text-left text-sm">
          <thead className="bg-slate-50"><tr>{["Holding / listing identity","Active exit level","Verified LTP","Distance to exit","Status","Historical support evidence"].map(label=><th className="p-2" key={label}>{label}</th>)}</tr></thead>
          <tbody>{data.rows.map((row, i) => <tr className="border-t border-slate-200 align-top" key={`${row.listing}:${row.identity ?? i}`}>
            <td className="p-2"><strong>{row.listing}</strong><small className="block">{row.identity ?? row.identity_reason}</small></td>
            <td className="p-2">{price(row.active_level, market)}</td><td className="p-2">{price(row.verified_ltp, market)}</td><td className="p-2">Unavailable</td>
            <td className="p-2 text-amber-800">{row.technical_status}</td>
            <td className="p-2">{row.technical_evidence ? <details><summary>{row.technical_evidence.status} · historical only</summary>
              <p>Previous support {price(row.technical_evidence.support, market)} · completed close {price(row.technical_evidence.close, market)}</p><EvidenceDetails evidence={row.technical_evidence}/></details> : "No matching saved check"}
              {row.shadow_proposals && <><p className="text-xs">Stage 3 input revision #{row.shadow_proposals.input_revision}</p>{row.shadow_proposals.projection_only && <p className="text-xs text-amber-800">Unverified projection, not a saved proposal: {row.shadow_proposals.reason}</p>}<ProtectiveShadow compact rows={Object.values(row.shadow_proposals.proposals)}/></>}</td>
          </tr>)}</tbody>
        </table></div>
      </section>
      <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
        <h3 className="text-lg font-semibold">Threat-Based Exit Scan</h3>
        <StateHeader track={data.threat} total={data.expected_holdings}/>
        <p className="text-xs">Next three-hour run: not activated. Historical issuer notices are not a material-threat assessment.</p>
        <div className="overflow-x-auto"><table className="w-full min-w-[42rem] text-left text-sm">
          <thead className="bg-slate-50"><tr>{["Holding / listing identity","Threat Score","Recommendation","Verified historical issuer notices"].map(label=><th key={label} className="p-2">{label}</th>)}</tr></thead>
          <tbody>{data.rows.map((row, i) => <tr key={`${row.listing}:${row.identity ?? i}`} className="border-t border-slate-200 align-top">
            <td className="p-2"><strong>{row.listing}</strong><small className="block">{row.identity ?? row.identity_reason}</small></td>
            <td className="p-2">Unavailable</td><td className="p-2 text-amber-800">{row.threat_status}</td>
            <td className="p-2">{row.filings.length ? <details><summary>{row.filings.length} historical notices</summary>{row.filings.map((evidence, j) => <EvidenceDetails key={j} evidence={evidence}/>)}</details> : "No matching saved notice; coverage is not verified"}</td>
          </tr>)}</tbody>
        </table></div>
      </section>
    </>}
  </div>;
}

export function ExitNotifications() {
  const india = useExitCoverage("india");
  const us = useExitCoverage("us");
  const [filter, setFilter] = useState<"all" | ExitMarket>("all");
  const states = ([["india", india], ["us", us]] as const).filter(([market]) => filter === "all" || filter === market);
  return <section className="space-y-4">
    <h2 className="text-xl font-bold">Notifications</h2>
    <p role="status" className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-amber-950">
      Urgent risk inbox unavailable — independent event generation and email delivery are not activated. No unread count can be verified.
    </p>
    <label className="text-sm">Market <select className="ml-2 rounded border p-2" value={filter} onChange={event => setFilter(event.target.value as typeof filter)}>
      <option value="all">Both markets</option><option value="india">India</option><option value="us">US</option>
    </select></label>
    {states.map(([market, state]) => <section key={market} className="rounded-lg border border-slate-200 p-3">
      <h3 className="font-semibold">{market === "india" ? "Zerodha India" : "INDmoney US"}</h3>
      <p className="text-sm">{state?.error ? "Coverage read failed. " + (state.failure ?? "") : !state ? "Loading coverage…" : state.data?.captured_at ?
        `${state.data.reconciled_holdings}/${state.data.expected_holdings} reconciled holdings · saved ${time(state.data.captured_at)}` : "Saved holdings unavailable."}</p>
      <a className="text-sm underline text-blue-800" href={exitScansHref(market)}>Open Exit Scans and historical evidence</a>
    </section>)}
  </section>;
}
