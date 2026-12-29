"use client";

import { Suspense, useContext, useEffect, useState } from "react";
import { AuthContext } from "@/hooks/useAuth";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { ProtectiveShadow } from "@/components/scorecards/ProtectiveShadow";
import { NativeThreatRun, NativeThreatRows, ThreatEvidenceContext, type NativeThreatAssessment, type ThreatContextRecord, type ThreatContextCheck, type NativeThreatReceipt } from "@/components/shared/NativeThreatStage";
import { formatDuration } from "@/components/shared/WorkflowStageTile";
import { NativeThreatReceiptMetrics, nativeHoldingCoverage } from "@/components/shared/NativeThreatReceiptMetrics";
import type { ProtectiveShadowProposal } from "@/lib/independentScorecards";
import type { CoverageIndex, QualificationDiagnostics } from "@/lib/nativeThreatCoverageChecklist";
import { NEWS_ASSESSMENT, NEWS_LIMITATION, NewsCoverageSummary, NewsResearchDetails, ThreatRecommendation, ThreatRecommendationSummary, type NewsReview } from "@/components/shared/ThreatRecommendation";
import { ExitScanSummaryTiles, HoldingTechnicalReferences } from "./ExitScanSummaryTiles";
import { periodicReceipts, periodicStatus, publicationQuality, retainExitReferences, type ExitCoverageRead } from "./exitScanSummary";
import { ThreatCoverageChecklist } from "@/components/shared/ThreatCoverageChecklist";

export type ExitMarket = "india" | "us";
type Evidence = {
  status: string; reason: string; evidence_revision: string; check_cutoff: string;
  source_url?: string; as_of?: string; published_at?: string; received_at?: string;
  close?: number; support?: number;
};
type RiskEvent = {
  id: string; market: ExitMarket; listing: string; track: string; state: string; severity: string;
  created_at: string; trigger_at: string; acknowledged_at: string | null; resolved_at: string | null;
  resolution_reason?: string | null; updated_at: string; email_status: string; email_code?: string | null;
  email_attempts: number; email_accepted_at?: string | null;
  history?: {kind: string; at: string; evidence: Record<string, unknown>}[];
  trigger: {price: string; level: string; currency: string; distance_percent: string; feed: string; level_revision: number; source_receipt: string; received_at: string};
};
type NativeThreatAlert = {
  id: string; market: ExitMarket; listing: string; title: string; source_url: string;
  published_at: string; recorded_at: string; request_id: string;
};
type NativeAssessment = {
  assessment_type?: string; news_status?: string; news_score?: number | null; news_severity?: string | null; event?: string | null; event_status?: string; likelihood?: number | null; impact?: number | null; news_reviews?: NewsReview[];
  recommendation: string; score: number | null; severity: string | null; confidence: string | null;
  analysis: string; recorded_at: string; request_id: string;
  quality?: "complete" | "provisional" | "unassessed";
  coverage_gap?: string;
  gap?: string;
  identity_resolution_gap?: string;
  coverage_context?: ThreatContextRecord[];
  coverage_context_checks?: ThreatContextCheck[];
  coverage_indices?: CoverageIndex[];
  qualification_diagnostics?: QualificationDiagnostics;
  sources: {url: string | null; published_at: string | null; publication_date_text?: string | null; source_quality?: string | null; checked_at: string; fact: string; archive_match: boolean; rejection?: string; excerpt?: string | null}[];
};
export type ReferenceGroup = {input_revision?: number; receipt_id?: number | null; research_receipt_id?: number; projection_only?: boolean; reason?: string; proposals: Record<string, ProtectiveShadowProposal>};
export type ExitCoverageRow = {
  listing: string; identity: string | null; units: number | null; holding_status: string;
  technical_status: string; threat_status: string; risk_exit_status: string;
  active_level: number | null; verified_ltp: number | null; distance_percent: number | null;
  threat_score: number | null; technical_evidence: Evidence | null; filings: Evidence[];
  threat_assessment?: NativeAssessment; native_threat_alert?: NativeThreatAlert;
  identity_reason: string | null;
  events?: RiskEvent[]; active_level_revision?: number; level_effective_at?: string; initial_level?: number | null; previous_level?: number | null;
  level_evidence?: {support: string; support_date: string; atr14: string; tick: string; baseline_kind: string; selection_reason: string; input_revision: string; shadow_receipt: string};
  last_verified_ltp?: number; previous_level_revision?: number | null; previous_level_effective_at?: string | null; quote_at?: string | null; last_checked_at?: string | null; technical_reason?: string | null;
  shadow_proposals?: ReferenceGroup;
  saved_reference_candidates?: ReferenceGroup[]; archive_references?: ReferenceGroup; reference_gap?: string | null;
};
export type PeriodicSummary = {observed_at: string; next_scheduled_run?: string | null; receipt?: NativeThreatReceipt | null; last_publication?: NativeThreatReceipt | null; publication_matches_capture: boolean; publication_urgent_holdings?: number | null; detail?: string | null};
export type Track = {status: string; blocker: string | null; assessed: number; legacy_checked_at: string | null; next_scheduled_run?: string | null; ledger?: string; fresh_observations?: number; current_reviewed_levels?: number; receipt?: NativeThreatReceipt | null; frozen_receipt?: NativeThreatReceipt; frozen_rows?: NativeThreatAssessment[]; worker_enabled?: boolean; recovery_contained?: boolean; observed_at?: string; periodic?: PeriodicSummary; reference_archive?: {status: string; observed_at: string; detail?: string}; session_reference?: {state: string; source: string; next_open_at?: string | null}};
export type ExitCoverage = {
  market: ExitMarket; mode: string; capture_key: string | null; captured_at: string | null;
  capture_valid: boolean; shadow_input_revision?: number; expected_holdings: number; reconciled_holdings: number; unaccounted_holdings: number;
  shadow_research?: {receipt_id: number; total_rows: number; expected_holdings: number; reconciled_holdings: number; rounded_holdings: number; arithmetic_holdings: number};
  shadow_coverage?: {exact_matches: number; evidence_gaps: number; total_rows: number};
  technical: Track; threat: Track; urgent_count: number | null; notifications_status: string; rows: ExitCoverageRow[]; events?: RiskEvent[]; active_events?: number; unread_events?: number;
  native_threat_alerts?: NativeThreatAlert[];
};

export function useExitCoverage(market: ExitMarket, enabled = true, refresh = 0, technicalReferences = false) {
  const userId = useContext(AuthContext)?.user?.id;
  const [state, setState] = useState<ExitCoverageRead | null>(null);
  const scope = `${userId}:${market}:${technicalReferences}`;
  useEffect(() => {
    if (!enabled || !userId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const data = await apiService.get<ExitCoverage>(URLs.dashboard.exitCoverage(market) + (technicalReferences ? "?technical_references=true" : ""), {signal: controller.signal});
        if (!controller.signal.aborted) setState({scope, data, error: false});
      } catch (error) {
        const status = error && typeof error === "object" && "status" in error && typeof error.status === "number" ? error.status : null;
        const failure = status === 504 ? "Stored evidence read reached its bounded deadline." : status === 503 ? "Stored evidence service is unavailable." : status === 401 ? "Authentication is required." : status ? `HTTP ${status}.` : "Stored evidence request failed.";
        if (!controller.signal.aborted) {
          const transportFailed = error instanceof Error && (error.name === "NetworkError" || error.name === "RequestTimeoutError");
          const retryable = transportFailed || status === 408 || status === 429 ||
            (status !== null && status >= 500 && status < 600);
          setState(previous => ({
            scope, data: null, error: true, failure,
            referenceSnapshot: technicalReferences ? retainExitReferences(previous, scope, retryable) : undefined,
          }));
        }
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(read, 60_000);
      }
    }
    void read();
    return () => {controller.abort(); clearTimeout(timer);};
  }, [scope, market, enabled, userId, refresh, technicalReferences]);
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

export function ExitRiskBanner({state, market}: {state: ReturnType<typeof useExitCoverage>; market: ExitMarket}) {
  const active = state?.data?.events?.filter(event => !event.resolved_at) ?? [];
  const notices = state?.data?.rows.flatMap(row => row.native_threat_alert ? [row.native_threat_alert] : []) ?? [];
  const urgent = active.length > 0 || notices.length > 0;
  const threat = state?.data?.threat;
  const periodic = threat?.periodic;
  const {receipt, publication} = periodicReceipts(periodic);
  const status = state ? periodicStatus(receipt, threat?.status) : "Checking saved evidence";
  const quality = publicationQuality(publication);
  return <div className={`mb-3 rounded-lg border p-3 text-sm ${urgent ? "border-red-300 bg-red-50 text-red-950" : "border-amber-300 bg-amber-50 text-amber-950"}`}>
    <strong>Independent Risk Exit</strong> · {urgent ? "Urgent manual review" : `Threat Analysis ${status}`} <a className="underline" href={exitScansHref(market)}>Exit Scans</a>
    {urgent && <p>Latest periodic request · {status}</p>}
    {receipt && !receipt.published_at && <NewsCoverageSummary receipt={receipt}/>}
    {publication && <div className="mt-2 border-t border-current/20 pt-2">
      <p className="font-semibold">Last verified periodic publication · {periodicStatus(publication)}</p>
      <p>{time(publication.published_at)} · {periodic?.publication_matches_capture ? "Exact saved capture" : "Historical capture"}</p>
      {quality && <p>Native holdings coverage: {quality.complete} complete · {quality.provisional} provisional · {quality.unassessed} unassessed / {quality.total}</p>}
      <NewsCoverageSummary receipt={publication}/>
      <ThreatRecommendationSummary receipt={publication}/>
      <NativeThreatReceiptMetrics receipt={publication} duration={formatDuration(publication.claimed_at, publication.published_at)}/>
    </div>}
    {active.length > 0 && <ul>{active.map(event => <li key={event.id}><strong>{event.listing}</strong> · {event.state} · observed {event.trigger.currency} {event.trigger.price} / level {event.trigger.level} · {event.id}</li>)}</ul>}
    {notices.length > 0 && <ul>{notices.map(event => <li key={event.id}><strong>{event.listing}</strong> · {event.title} · {time(event.published_at)}</li>)}</ul>}
  </div>;
}

export function ExitRiskCell({state, listing, identity, market}: {state: ReturnType<typeof useExitCoverage>; listing: string; identity?: string | null; market: ExitMarket}) {
  const row = identity ? state?.data?.rows.find(row => row.listing === listing && row.identity === identity) : undefined;
  const status = state?.error ? "Evidence unavailable" : !state ? "Checking evidence" : row?.risk_exit_status ?? "Evidence Pending";
  const urgent = status === "Urgent Exit Review";
  return <div className="max-w-[15rem] text-xs">
    <a href={exitScansHref(market)} className={`inline-block rounded-md px-2 py-1 font-semibold underline ${urgent ? "bg-red-100 text-red-900" : "bg-amber-100 text-amber-900"}`}>{status}</a>
    <p>Technical: {row?.technical_status ?? "Unverified"}</p><p>Threat: <ThreatRecommendation value={row?.threat_assessment?.recommendation ?? row?.threat_status}/></p>
    {row?.threat_assessment?.assessment_type === NEWS_ASSESSMENT && <><p>{NEWS_ASSESSMENT} · {row.threat_assessment.news_status}</p><p>{row.threat_assessment.confidence ?? "Unverified"} confidence · manual review only</p></>}
    {row?.threat_assessment?.assessment_type !== NEWS_ASSESSMENT && row?.threat_assessment?.quality && <p className="capitalize">{row.threat_assessment.quality} evidence</p>}
    {row?.threat_assessment && <p>Threat receipt {time(row.threat_assessment.recorded_at)}</p>}
    {row?.native_threat_alert && <p>{row.native_threat_alert.title} · {time(row.native_threat_alert.published_at)}</p>}
    {row?.active_level != null && <p>Level: {price(row.active_level, market)} · LTP: {price(row.verified_ltp, market)} · {row.distance_percent == null ? "Distance unavailable" : row.distance_percent.toFixed(2) + "%"}</p>}
    {row?.events?.map(event => <p key={event.id}>Risk event {event.id} · {event.state} · {event.email_status}</p>)}
    {row?.technical_evidence && row.technical_evidence.status !== "No alert" && row.technical_evidence.status !== "Unverified" &&
      <details><summary>Historical support review</summary><EvidenceDetails evidence={row.technical_evidence}/></details>}
    {!!row?.filings.length && <details><summary>{row.filings.length} historical filings</summary>{row.filings.map((item, i) => <EvidenceDetails key={i} evidence={item}/>)}</details>}
  </div>;
}

function StateHeader({track, total}: {track: Track; total: number}) {
  const nativeCoverage = nativeHoldingCoverage(track.receipt);
  return <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
    <strong>{track.status} · {nativeCoverage
      ? `${nativeCoverage.assessed}/${nativeCoverage.total} holdings assessed in the native report`
      : track.fresh_observations != null ? `${track.fresh_observations}/${total} holdings with fresh qualified trade observations` : `${track.assessed}/${total} holdings independently assessed`}</strong>
    {nativeCoverage && (nativeCoverage.assessed !== track.assessed || nativeCoverage.total !== total) &&
      <p className="text-xs">{track.assessed}/{total} current broker holdings linked to a native assessment</p>}
    <p>{track.blocker}</p>{track.ledger && <p className="text-xs">{track.ledger}</p>}
    {track.receipt?.published_at && <p className="text-xs">Native publication {time(track.receipt.published_at)}
      {track.receipt.scheduled_for && <> · Scheduled slot {time(track.receipt.scheduled_for)}</>}
      {" · Receipt "}{track.receipt.request_id}</p>}
    {track.receipt?.assessment_type !== NEWS_ASSESSMENT && track.receipt?.holdings_quality && <p className="text-xs">Native report: {track.receipt.holdings_quality.complete} complete · {track.receipt.holdings_quality.provisional} provisional · {track.receipt.holdings_quality.unassessed} unassessed · {track.receipt.evidence_rows ?? 0}/{track.receipt.expected ?? "—"} evidence checkpoints</p>}
    <NewsCoverageSummary receipt={track.receipt}/><ThreatRecommendationSummary receipt={track.receipt}/>
    {!track.receipt?.published_at && track.frozen_receipt?.published_at && <><p className="text-xs">Last saved publication: {time(track.frozen_receipt.published_at)}</p><NewsCoverageSummary receipt={track.frozen_receipt}/><ThreatRecommendationSummary receipt={track.frozen_receipt}/></>}
    <NativeThreatReceiptMetrics receipt={track.receipt} duration={track.receipt?.published_at ? formatDuration(track.receipt.claimed_at, track.receipt.published_at) : null}/>
    <p className="text-xs">Last legacy check: {time(track.legacy_checked_at)}</p>
  </div>;
}

type MailTest = {status: string; can_attempt: boolean; blocker?: string | null; test_id?: string | null;
  attempts: number; code?: string | null; enqueued_at?: string | null; accepted_at?: string | null;
  next_attempt_at?: string | null; mailbox_delivery?: string};

function ProtectiveMailTestPanel() {
  const userId = useContext(AuthContext)?.user?.id;
  const [record, setRecord] = useState<{owner: number | string; data: MailTest} | null>(null);
  const [read, setRead] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const data = record?.owner === userId ? record?.data : null;
  useEffect(() => {
    if (!userId) return;
    const controller = new AbortController();
    void apiService.get<MailTest>(URLs.dashboard.protectiveMailTest(), {signal: controller.signal})
      .then(data => {if (!controller.signal.aborted) setRecord({owner: userId, data});})
      .catch(() => {if (!controller.signal.aborted) setError("Test receipt could not be read.");});
    return () => controller.abort();
  }, [userId, read]);
  useEffect(() => {
    if (data?.status !== "Sending" && data?.status !== "Pending") return;
    const timer = setTimeout(()=>setRead(n=>n+1), 5000);
    return () => clearTimeout(timer);
  }, [read, data?.status]);
  async function send() {
    if (!data?.can_attempt || !userId) return;
    setBusy(true); setError(null);
    try {
      const result = await apiService.post<MailTest>(URLs.dashboard.protectiveMailTest(),
        {confirmation: "Send one non-trading test email"});
      setRecord({owner: userId, data: result});
    } catch {
      setError("Test response unavailable. Read the saved receipt before considering a retry; do not assume failure.");
    } finally {setBusy(false); setRead(n=>n+1);}
  }
  return <details className="rounded border border-slate-300 p-3 text-sm">
    <summary className="cursor-pointer font-medium">Private email delivery test (non-trading)</summary>
    <p className="text-xs">One shared India/US receipt. Uses only the configured verified private mailbox. No risk event, trade or live alert activation.</p>
    {data && <><p role="status">{data.status} · attempts {data.attempts} {data.code ? `· ${data.code}` : ""}</p>
      {data.blocker && <p className="text-amber-800">{data.blocker}</p>}
      {data.test_id && <p className="break-all text-xs">Test receipt {data.test_id} · queued {time(data.enqueued_at)} · SMTP accepted {time(data.accepted_at)} · {data.mailbox_delivery}</p>}
      {data.can_attempt && <button type="button" disabled={busy} onClick={send} className="rounded border px-3 py-2">{busy ? "Testing delivery…" : data.attempts ? "Retry eligible test" : "Send one non-trading test email"}</button>}
    </>}
    {error && <p role="alert" className="text-amber-800">{error}</p>}
    <button type="button" disabled={busy} onClick={()=>{setError(null);setRead(n=>n+1);}} className="ml-2 text-xs underline">Read saved test receipt</button>
  </details>;
}

export function ExitScans({market}: {market: ExitMarket}) {
  const [refresh, setRefresh] = useState(0);
  const [building, setBuilding] = useState(false);
  const [receiptMessage, setReceiptMessage] = useState<string | null>(null);
  const state = useExitCoverage(market, true, refresh, true);
  const data = state?.data;
  const referenceSnapshot = state?.referenceSnapshot;
  async function build() {
    setBuilding(true);
    setReceiptMessage(null);
    try {
      const receipt = await apiService.post<{receipt_id: number; research_receipt_id?: number; revision_id: number; reused: boolean}>(URLs.dashboard.exitCoverage(market) + "/shadow", {});
      setReceiptMessage(`Shadow receipt #${receipt.receipt_id}${receipt.research_receipt_id ? ` · research #${receipt.research_receipt_id}` : ""} · input revision #${receipt.revision_id}${receipt.reused ? " · reused saved output" : " · saved"}.`);
      setRefresh(value => value + 1);
    } catch (error) {
      setReceiptMessage(error instanceof Error ? error.message : "Shadow archive read failed.");
    } finally {setBuilding(false);}
  }
  return <div id="exit-scans" className="space-y-4 scroll-mt-16">
    <header><h2 className="text-xl font-bold">Exit Scans</h2>
      <p className="text-sm text-slate-700">Independent risk coverage · manual review only. No broker order is authorized here.</p></header>
    <ExitScanSummaryTiles data={data} referenceSnapshot={referenceSnapshot} market={market} failure={state?.failure} loading={!state}/>
    <Suspense fallback={null}><NativeThreatRun market={market} /></Suspense>
    {!state && <p role="status">Loading latest saved holdings and risk evidence…</p>}
    {state?.error && <p role="alert" className="rounded-lg border border-red-300 p-3 text-red-800">Risk coverage could not be loaded. {state.failure} Do not treat this as no risk. <button type="button" className="ml-2 underline font-medium" onClick={()=>setRefresh(value=>value+1)}>Retry coverage</button></p>}
    {referenceSnapshot && !data && <section id="exit-technical-detail" className="scroll-mt-20 space-y-3 rounded-xl border border-border bg-card p-4">
      <h3 className="text-lg font-semibold">Last verified technical references</h3>
      <p className="text-sm text-muted-foreground">Saved holdings capture {time(referenceSnapshot.captured_at)}. Current holdings, monitoring and active stops could not be checked.</p>
      <div className="overflow-x-auto"><table className="w-full text-left text-sm">
        <thead><tr><th className="p-2">Holding / listing identity</th><th className="p-2">Historical references</th></tr></thead>
        <tbody>{referenceSnapshot.rows.filter(row => row.identity).map(row => <tr className="border-t border-border align-top" key={JSON.stringify([row.listing,row.identity])}>
          <td className="p-2"><strong>{row.listing}</strong><small className="block">{row.identity}</small></td>
          <td className="p-2"><HoldingTechnicalReferences row={row} market={market} observedAt={referenceSnapshot.technical.observed_at} historical/></td>
        </tr>)}</tbody>
      </table></div>
    </section>}
    {data && <>
      <p className="text-sm">Saved holdings capture {time(data.captured_at)} · {data.reconciled_holdings}/{data.expected_holdings} reconciled listings · {data.unaccounted_holdings} unaccounted rows.
        {!data.capture_valid && " Holdings capture missing or invalid; membership is unavailable."} This is not a live broker synchronization.</p>
      <section id="exit-technical-detail" className="scroll-mt-20 space-y-3 rounded-xl border border-slate-200 bg-white p-4">
        <h3 className="text-lg font-semibold">Technical references and protective stops</h3>
        <details className="text-xs"><summary className="cursor-pointer underline">Monitoring diagnostics and limitations</summary><p>{data.technical.blocker}</p><p>{data.technical.ledger}</p><p>Last legacy check: {time(data.technical.legacy_checked_at)}</p></details>
        <ProtectiveMailTestPanel/>
        {data.shadow_input_revision && <div className="flex flex-wrap items-center gap-2 text-sm"><button type="button" disabled={building} onClick={build} className="rounded border border-slate-400 px-3 py-2 font-medium">{building ? "Reading archive…" : "Build / read shadow from saved input"}</button><span>Input revision #{data.shadow_input_revision} · no provider calls or active stop</span></div>}
        {receiptMessage && <p role="status" className="text-xs">{receiptMessage}</p>}
        {data.shadow_research && <p className="text-xs">Research receipt #{data.shadow_research.receipt_id} · {data.shadow_research.total_rows}/{data.shadow_research.expected_holdings} saved holding rows · {data.shadow_research.arithmetic_holdings} with sensitivity arithmetic · {data.shadow_research.rounded_holdings} with archived tick-rounded scenarios. None is active.</p>}
        {data.shadow_coverage && <p className="text-xs">Exact shadow linkage: {data.shadow_coverage.exact_matches}/{data.shadow_coverage.total_rows} holdings · {data.shadow_coverage.evidence_gaps} explicit evidence gaps. A linked record is not an active stop.</p>}
        <div className="overflow-x-auto"><table className="w-full min-w-[56rem] text-left text-sm">
          <thead className="bg-slate-50"><tr>{["Holding / listing identity","Reviewed active stop","Fresh qualified LTP","Distance to exit","Monitoring status","Latest verified technical references","Evidence and historical receipts"].map(label=><th className="p-2" key={label}>{label}</th>)}</tr></thead>
          <tbody>{data.rows.map((row, i) => <tr className="border-t border-slate-200 align-top" key={`${row.listing}:${row.identity ?? i}`}>
            <td className="p-2"><strong>{row.listing}</strong><small className="block">{row.identity ?? row.identity_reason}</small></td>
            <td className="p-2">{row.active_level == null ? <><span>Not yet verified</span><p className="text-xs">{row.technical_reason ?? "No exact current reviewed stop."}</p></> : <>{price(row.active_level, market)}<p className="text-xs">Reviewed revision {row.active_level_revision ?? "not recorded"} · {time(row.level_effective_at)}</p></>}</td><td className="p-2">{row.verified_ltp == null ? <><span>Not yet verified</span><p className="text-xs">{row.technical_reason ?? "No fresh qualified trade."}</p></> : price(row.verified_ltp, market)}</td><td className="p-2">{row.distance_percent == null ? "Unavailable" : row.distance_percent.toFixed(2) + "%"}</td>
            <td className={`p-2 ${row.risk_exit_status === "Urgent Exit Review" ? "text-red-800" : "text-amber-800"}`}>{row.risk_exit_status === "Urgent Exit Review" ? row.risk_exit_status : row.technical_status}
              {row.technical_reason && <p className="text-xs">{row.technical_reason}</p>}
              {row.last_checked_at && <p className="text-xs">Checked {time(row.last_checked_at)} · Trade {time(row.quote_at)}</p>}
              {row.events?.map(event => <p key={event.id} className="text-xs">{event.id} · {event.state} · email {event.email_status}</p>)}
            </td>
            <td className="p-2 min-w-[19rem]"><HoldingTechnicalReferences row={row} market={market} observedAt={data.technical.observed_at}/></td>
            <td className="p-2">{row.technical_evidence ? <details><summary>{row.technical_evidence.status} · historical only</summary>
              <p>Previous support {price(row.technical_evidence.support, market)} · completed close {price(row.technical_evidence.close, market)}</p><EvidenceDetails evidence={row.technical_evidence}/></details> : "No matching saved check"}
              {row.level_evidence && <details className="text-xs"><summary>Active level revision {row.active_level_revision}</summary>
                <p>{row.level_evidence.baseline_kind} · support {row.level_evidence.support} on {row.level_evidence.support_date} · ATR {row.level_evidence.atr14} · tick {row.level_evidence.tick}</p>
                <p>Initial {price(row.initial_level, market)} · previous {price(row.previous_level, market)} · effective {time(row.level_effective_at)} · input #{row.level_evidence.input_revision} · receipt #{row.level_evidence.shadow_receipt}</p><p>{row.level_evidence.selection_reason}</p></details>}
              {row.shadow_proposals && <><p className="text-xs">Stage 3 input revision #{row.shadow_proposals.input_revision}{row.shadow_proposals.research_receipt_id && <> · research receipt #{row.shadow_proposals.research_receipt_id}</>}</p>{row.shadow_proposals.projection_only && <p className="text-xs text-amber-800">Original input linkage gap: {row.shadow_proposals.reason}</p>}<ProtectiveShadow compact rows={Object.values(row.shadow_proposals.proposals)}/></>}</td>
          </tr>)}</tbody>
        </table></div>
      </section>
      <section id="exit-threat-detail" className="scroll-mt-20 space-y-3 rounded-xl border border-slate-200 bg-white p-4">
        <h3 className="text-lg font-semibold">Threat-Based Exit Scan</h3>
        <StateHeader track={data.threat} total={data.expected_holdings}/>
        {data.threat.next_scheduled_run && <p className="text-xs">Next three-hour scan · {time(data.threat.next_scheduled_run)}</p>}
        {!!data.threat.frozen_rows?.length && <details className="space-y-2">
          <summary className="cursor-pointer font-medium">Saved native assessment report ({data.threat.frozen_rows.length} frozen rows)</summary>
          <p className="text-xs">Published {time(data.threat.frozen_receipt?.published_at ?? null)} · Receipt {data.threat.frozen_receipt?.request_id}. Native research identity does not change broker reconciliation or order eligibility.</p>
          <NativeThreatRows rows={data.threat.frozen_rows} market={market}/>
        </details>}
        <div className="overflow-x-auto"><table className="w-full min-w-[42rem] text-left text-sm">
          <thead className="bg-slate-50"><tr>{["Holding / listing identity","Threat Score","Recommendation","Assessment and evidence"].map(label=><th key={label} className="p-2">{label}</th>)}</tr></thead>
          <tbody>{data.rows.map((row, i) => <tr key={`${row.listing}:${row.identity ?? i}`} className="border-t border-slate-200 align-top">
            <td className="p-2"><strong>{row.listing}</strong><small className="block">{row.identity ?? row.identity_reason}</small></td>
            <td className="p-2">{row.threat_assessment?.assessment_type === NEWS_ASSESSMENT ? (row.threat_assessment.news_score == null ? "Unavailable" : `${row.threat_assessment.news_score}/100 (news)`) : row.threat_score ?? "Unavailable"}</td><td className="p-2"><ThreatRecommendation value={row.threat_assessment?.recommendation ?? row.threat_status}/>{row.native_threat_alert && <p className="mt-1 text-xs">Existing independently authorized alert: <ThreatRecommendation value="Urgent Exit Review"/></p>}</td>
            <td className="p-2 space-y-2">
              {row.threat_assessment && <div><p className="text-xs">{row.threat_assessment.analysis}</p><details><summary>{row.threat_assessment.assessment_type ?? "Native ChatGPT assessment"} · {time(row.threat_assessment.recorded_at)}</summary>
                {row.threat_assessment.assessment_type === NEWS_ASSESSMENT && <><p>{row.threat_assessment.news_status} · {NEWS_LIMITATION}</p><p>{row.threat_assessment.event} · {row.threat_assessment.event_status}</p><p>Severity: {row.threat_assessment.news_severity ?? "Unverified"} · Confidence: {row.threat_assessment.confidence ?? "Unverified"} · Likelihood: {row.threat_assessment.likelihood ?? "—"}/5 · Impact: {row.threat_assessment.impact ?? "—"}/5</p></>}
                {row.threat_assessment.coverage_gap && <p>{row.threat_assessment.coverage_gap}</p>}
                {row.threat_assessment.coverage_indices?.map((index, i) => <p key={i}>{index.channel} · {index.complete && index.documents_complete ? "Covered" : "Limited"} · {index.reason} · Checked {time(index.checked_at)} {index.source_url?.startsWith("https://") && <a className="underline" href={index.source_url} target="_blank" rel="noreferrer">Index</a>}</p>)}
                {row.threat_assessment.severity && <p>{row.threat_assessment.severity} severity · {row.threat_assessment.confidence} confidence</p>}
                {row.threat_assessment.sources.map((source, index) => <p key={`${source.url}:${index}`}>
                  {source.fact}{source.excerpt && <span className="block">{source.excerpt}</span>} · {source.published_at ? time(source.published_at) : source.publication_date_text ?? "Unverified date"} · Checked {time(source.checked_at)} · {source.url?.startsWith("https://") && <a href={source.url} target="_blank" rel="noreferrer" className="underline">{source.archive_match ? "Archived primary evidence" : source.source_quality ?? "Unqualified research source"}</a>}{source.rejection && <span> · {source.rejection}</span>}
                </p>)}
              </details><ThreatEvidenceContext records={row.threat_assessment.coverage_context} checks={row.threat_assessment.coverage_context_checks}/>{row.threat_assessment.assessment_type === NEWS_ASSESSMENT && <NewsResearchDetails reviews={row.threat_assessment.news_reviews}/>} {row.threat_assessment.assessment_type !== NEWS_ASSESSMENT && <ThreatCoverageChecklist market={market} row={{...row.threat_assessment, identity: row.identity}}/>}</div>}
              {row.filings.length > 0 && <details><summary>{row.filings.length} historical notices</summary>{row.filings.map((evidence, j) => <EvidenceDetails key={j} evidence={evidence}/>)}</details>}
              {!row.threat_assessment && !row.filings.length && "No matching saved evidence"}
            </td>
          </tr>)}</tbody>
        </table></div>
      </section>
    </>}
  </div>;
}

function RiskEventCard({event, onChange}: {event: RiskEvent; onChange: () => void}) {
  const [reason, setReason] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function update(action: "acknowledge" | "resolve") {
    setError(null); setWorking(true);
    try {
      await apiService.post(URLs.dashboard.exitCoverage(event.market) + "/events/" + event.id + "/" + action, action === "resolve" ? {reason} : {});
      onChange();
    } catch (err) {setError(err instanceof Error ? err.message : "Risk event update failed.");}
    finally {setWorking(false);}
  }
  return <article className={`rounded-lg border p-3 text-sm ${event.resolved_at ? "border-slate-300" : "border-red-300 bg-red-50 text-red-950"}`}>
    <h4 className="font-semibold">{event.listing} · {event.severity} · {event.track}</h4>
    <p>{event.state} · {event.acknowledged_at ? "Acknowledged" : "Unread"} · Trigger {time(event.trigger_at)} · {event.trigger.feed}</p>
    <p>Observed {event.trigger.currency} {event.trigger.price} · Level {event.trigger.currency} {event.trigger.level} · Distance {Number(event.trigger.distance_percent).toFixed(2)}%</p>
    <p className="text-xs">Event {event.id} · Level revision {event.trigger.level_revision} · Email {event.email_status} ({event.email_attempts} attempts) {event.email_code ?? ""}</p>
    {event.trigger.feed === "alpaca-iex-trade" && <p>IEX-only observation; consolidated market coverage is unavailable.</p>}
    <details className="text-xs"><summary>Trigger evidence and review history</summary>
      <p>Observed {time(event.trigger_at)} · Received {time(event.trigger.received_at)} · Source qualification {event.trigger.source_receipt}</p>
      {event.email_accepted_at && <p>SMTP accepted {time(event.email_accepted_at)} (mailbox delivery not verified)</p>}
      {event.history?.map((item,i)=><p key={i}>{time(item.at)} · {item.kind}</p>)}
    </details>
    <a className="underline" href={exitScansHref(event.market)}>Inspect Exit Scans</a>
    {event.resolved_at ? <p>Resolved {time(event.resolved_at)} · {event.resolution_reason}</p> :
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {!event.acknowledged_at && <button type="button" className="rounded border px-2 py-1" disabled={working} onClick={()=>void update("acknowledge")}>Acknowledge (seen only)</button>}
        <label>Document decision <input className="rounded border p-1" maxLength={300} value={reason} onChange={e=>setReason(e.target.value)}/></label>
        <button type="button" className="rounded border px-2 py-1" disabled={working || !reason.trim()} onClick={()=>void update("resolve")}>Resolve review</button>
      </div>}
    {error && <p role="alert">{error}</p>}
  </article>;
}

export function ExitNotifications() {
  const [refresh, setRefresh] = useState(0);
  const india = useExitCoverage("india", true, refresh);
  const us = useExitCoverage("us", true, refresh);
  const [filter, setFilter] = useState<"all" | ExitMarket>("all");
  const [status, setStatus] = useState<"all" | "active" | "acknowledged" | "resolved">("all");
  const states = ([["india", india], ["us", us]] as const).filter(([market]) => filter === "all" || filter === market);
  const events = states.flatMap(([, state]) => state?.data?.events ?? []).sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at))
    .filter(event=>status === "all" || (status === "active" && !event.resolved_at) || (status === "acknowledged" && Boolean(event.acknowledged_at) && !event.resolved_at) || (status === "resolved" && Boolean(event.resolved_at)));
  return <section className="space-y-4">
    <h2 className="text-xl font-bold">Notifications</h2>
    <p role="status" className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-amber-950">
      Persistent risk review ledger. Independent live monitoring and email dispatch are not yet qualified. Stored counts are not proof of complete risk coverage.
      {(india?.data?.unread_events == null || us?.data?.unread_events == null) && <span className="block">No unread count can be verified for one or both markets.</span>}
    </p>
    <label className="text-sm">Market <select className="ml-2 rounded border p-2" value={filter} onChange={event => setFilter(event.target.value as typeof filter)}>
      <option value="all">Both markets</option><option value="india">India</option><option value="us">US</option>
    </select></label>
    <label className="text-sm ml-2">Status <select className="ml-2 rounded border p-2" value={status} onChange={event=>setStatus(event.target.value as typeof status)}>
      <option value="all">All</option><option value="active">Unresolved</option><option value="acknowledged">Acknowledged</option><option value="resolved">Resolved</option>
    </select></label>
    {events.map(event=><RiskEventCard key={event.id} event={event} onChange={()=>setRefresh(value=>value+1)}/>)}
    {(status === "all" || status === "active") && states.flatMap(([, state]) => state?.data?.native_threat_alerts ?? []).map(event =>
      <article className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-950" key={event.id}>
        <h4 className="font-semibold">{event.listing} · Urgent Exit Review · Native Threat Analysis</h4>
        <p>{event.title} · Published {time(event.published_at)} · Recorded {time(event.recorded_at)}</p>
        <p className="text-xs">Event {event.id} · Receipt {event.request_id}</p>
        <a className="underline" href={event.source_url} target="_blank" rel="noreferrer">Primary source</a> · <a className="underline" href={exitScansHref(event.market)}>Exit Scans</a>
      </article>)}
    {states.map(([market, state]) => <section key={market} className="rounded-lg border border-slate-200 p-3">
      <h3 className="font-semibold">{market === "india" ? "Zerodha India" : "INDmoney US"}</h3>
      <p className="text-sm">{state?.error ? "Coverage read failed. " + (state.failure ?? "") : !state ? "Loading coverage…" : state.data?.captured_at ?
        `${state.data.reconciled_holdings}/${state.data.expected_holdings} reconciled holdings · saved ${time(state.data.captured_at)}` : "Saved holdings unavailable."}</p>
      {state?.data?.active_events != null && <p className="text-sm font-medium text-red-800">{state.data.active_events} stored unresolved · {state.data.unread_events == null ? "unread count unavailable" : `${state.data.unread_events} unread`} (ledger only)</p>}
      <a className="text-sm underline text-blue-800" href={exitScansHref(market)}>Open Exit Scans and historical evidence</a>
    </section>)}
  </section>;
}
