"use client";

import { useSearchParams } from "next/navigation";
import { useContext, useEffect, useId, useState } from "react";
import { AuthContext } from "@/hooks/useAuth";
import { formatApiTimestamp, formatCompactStageTime, parseApiTimestamp } from "@/lib/datetime";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { RuleTileDuration, TileMetrics } from "./RuleTileMetrics";
import { getStageLedgerTone, stageTileBorder, type StageInfo } from "./WorkflowStageTile";
import { WorkflowTileHeader } from "./WorkflowTileMenu";
import type { CoverageIndex, QualificationDiagnostics } from "@/lib/nativeThreatCoverageChecklist";
import { ThreatCoverageChecklist } from "./ThreatCoverageChecklist";
import { NEWS_ASSESSMENT, NEWS_LIMITATION, NewsCoverageSummary, NewsResearchDetails, ThreatRecommendation, ThreatRecommendationSummary, type NewsCoverage, type NewsReview, type RecommendationCounts } from "./ThreatRecommendation";

const labels = {
  waiting: "Awaiting Stage 2",
  blocked: "Blocked",
  queued: "Queued",
  running: "Running",
  awaiting_publication: "Awaiting Publication",
  completed: "Completed",
  partial: "Partial",
  failed: "Failed",
  unverified: "Unassessed",
  superseded: "Superseded",
};
type Status = keyof typeof labels;
type Market = "india" | "us";
type HoldingsQuality = { complete: number; provisional: number; unassessed: number };
export type ThreatContextRecord = {
  channel: string; source_url?: string; index_url?: string; received_at?: string;
  published_at?: string | null; publication_date?: string; discovery_timestamp?: string;
  reason?: string; exclusion?: string; excerpt?: string; document_error?: string;
};
export type ThreatContextCheck = {source_url?: string; checked_at?: string; reason: string};

export function ThreatEvidenceContext({records, checks}: {records?: ThreatContextRecord[]; checks?: ThreatContextCheck[]}) {
  if (!records?.length && !checks?.length) return null;
  return <details className="text-xs"><summary className="cursor-pointer underline">Context only — not scoring evidence ({records?.length ?? 0})</summary>
    {records?.map((record, i) => <div className="my-2 border-l border-slate-200 pl-2" key={i}>
      <p>{record.channel} · {record.reason}</p>
      <p>{record.publication_date ? `Issuer date ${record.publication_date}; precise time unavailable` : record.published_at ? `Published ${formatApiTimestamp(record.published_at)}` : "Publication time unverified"}</p>
      {record.discovery_timestamp && <p>Discovered timestamp {formatApiTimestamp(record.discovery_timestamp)} (not verified dissemination)</p>}
      {record.received_at && <p>Retrieved {formatApiTimestamp(record.received_at)}</p>}
      {record.excerpt && <p>{record.excerpt}</p>}
      <p>{record.exclusion}{record.document_error && ` · Document: ${record.document_error}`}</p>
      {record.source_url?.startsWith("https://") && <a className="underline" href={record.source_url} target="_blank" rel="noreferrer">Source</a>}
      {record.index_url?.startsWith("https://") && <a className="ml-2 underline" href={record.index_url} target="_blank" rel="noreferrer">Discovery index</a>}
    </div>)}
    {checks?.map((check, i) => <p key={i}>{check.reason} · {formatApiTimestamp(check.checked_at)} {check.source_url?.startsWith("https://") && <a className="underline" href={check.source_url} target="_blank" rel="noreferrer">Checked source</a>}</p>)}
  </details>;
}

export type NativeThreatAssessment = {
  row_id: string;
  assessment_type?: string; news_status?: string; news_limitation?: string; news_score?: number | null; news_severity?: string | null;
  event?: string | null; event_status?: string; likelihood?: number | null; impact?: number | null; news_reviews?: NewsReview[];
  listing: string;
  identity: string | null;
  held: boolean;
  score: number | null;
  severity: string | null;
  confidence: string | null;
  recommendation: string;
  analysis: string;
  quality?: "complete" | "provisional" | "unassessed";
  coverage_note?: string;
  coverage_digest?: string;
  coverage_gap?: string;
  gap?: string;
  identity_resolution_gap?: string;
  identity_proof?: {directory_url?: string; directory_checked_at?: string; issuer_url?: string; issuer_checked_at?: string};
  coverage_context?: ThreatContextRecord[];
  coverage_context_checks?: ThreatContextCheck[];
  coverage_indices?: CoverageIndex[];
  qualification_diagnostics?: QualificationDiagnostics;
  horizon?: string;
  changes?: string | null;
  sources: {
    url: string | null; published_at: string | null; publication_date_text?: string | null; source_quality?: string | null; checked_at: string; fact: string; archive_match: boolean; rejection?: string; excerpt?: string | null; document_sha256?: string; document_checked_at?: string | null;
  }[];
};

export type NativeThreatReceipt = {
  status: Status;
  trigger?: "stage2" | "periodic";
  market?: Market;
  captured_at?: string | null;
  research_rows?: number;
  detail?: string | null;
  request_id?: string;
  sequence: number | null;
  revision_id?: number | null;
  scheduled_for?: string | null;
  assessed?: number;
  expected?: number;
  holdings_expected?: number | null;
  holdings_quality?: HoldingsQuality | null;
  scheduler_identity?: string | null;
  requested_at?: string | null;
  claimed_at?: string | null;
  published_at?: string | null;
  finished_at?: string | null;
  result_digest?: string | null;
  universe_quality?: HoldingsQuality | null;
  evidence_rows?: number;
  research_rows?: number;
  assessment_type?: string | null;
  news_coverage?: NewsCoverage | null;
  holdings_news_coverage?: NewsCoverage | null;
  recommendation_counts?: RecommendationCounts | null;
  holdings_recommendation_counts?: RecommendationCounts | null;
  evidence_digest?: string | null;
  is_evidence_correction?: boolean;
  rows?: NativeThreatAssessment[];
};

function useReceipt(market: Market, sequence?: number | null, details = false, requestId?: string | null) {
  const owner = useContext(AuthContext)?.user?.id;
  const scope = `${owner}:${market}:${sequence}:${details}:${requestId}`;
  const [state, setState] = useState<{scope: string; receipt: NativeThreatReceipt} | null>(null);

  useEffect(() => {
    if (!owner || !sequence) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      let receipt: NativeThreatReceipt;
      try {
        const query = new URLSearchParams({threat_run: String(sequence)});
        if (details) query.set("threat_details", "true");
        if (requestId) query.set("threat_request", requestId);
        receipt = await apiService.get<NativeThreatReceipt>(`${URLs.dashboard.exitCoverage(market)}?${query}`,
          {signal: controller.signal});
        if (receipt.sequence !== sequence || !Object.hasOwn(labels, receipt.status)) throw new Error("Unexpected receipt");
      } catch {
        receipt = {status: "unverified", detail: "Unable to read the private publication receipt.", sequence: sequence ?? null};
      }
      if (controller.signal.aborted) return;
      setState({scope, receipt});
      timer = setTimeout(read, ["waiting", "queued", "running", "awaiting_publication"].includes(receipt.status) ? 15_000 : 60_000);
    }
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [details, market, owner, requestId, scope, sequence]);

  return state?.scope === scope ? state.receipt : undefined;
}

function verifiedStatus(receipt: NativeThreatReceipt): Status {
  if (receipt.status !== "completed") return receipt.status;
  if (receipt.assessment_type === NEWS_ASSESSMENT) {
    const coverage = receipt.news_coverage;
    const held = receipt.holdings_news_coverage;
    const full = (items: NewsCoverage | null | undefined, total: number | null | undefined) => Boolean(items && total != null && total > 0 &&
      (items["News reviewed — material adverse news found"] ?? 0) + (items["News reviewed — no material adverse news found"] ?? 0) === total &&
      Object.values(items).reduce((a, b) => a + b, 0) === total);
    return parseApiTimestamp(receipt.published_at) && receipt.result_digest && full(coverage, receipt.expected) &&
      full(held, receipt.holdings_expected) ? "completed" : "unverified";
  }
  const expected = receipt.holdings_expected;
  const quality = receipt.holdings_quality;
  return parseApiTimestamp(receipt.published_at) && receipt.result_digest && expected && quality?.complete === expected &&
    quality.provisional === 0 && quality.unassessed === 0 ? "completed" : "unverified";
}

function stageInfo(status: Status): StageInfo {
  if (status === "awaiting_publication") return {state: "running", runStatus: labels[status]};
  if (["blocked", "unverified", "superseded", "partial"].includes(status)) {
    return {state: "completed", runStatus: "partial"};
  }
  if (status === "waiting") return {state: "idle"};
  return {state: status as "queued" | "running" | "completed" | "failed"};
}

export function NativeThreatStage({market, sequence}: {market: Market; sequence?: number | null}) {
  const receipt = useReceipt(market, sequence);
  const controls = useId();
  const [expanded, setExpanded] = useState(false);
  const status = receipt ? verifiedStatus(receipt) : "waiting";
  const info = stageInfo(status);
  const publicationTime = parseApiTimestamp(receipt?.published_at);
  const queued = status === "queued";
  const start = queued ? receipt?.requested_at : receipt?.claimed_at;
  const startTime = parseApiTimestamp(start);
  const live = queued || status === "running" || status === "awaiting_publication";
  const newsOnly = receipt?.assessment_type === NEWS_ASSESSMENT;
  const quality = receipt?.holdings_quality;
  const total = receipt?.holdings_expected;
  const qualityMatches = quality && total != null && quality.complete + quality.provisional + quality.unassessed === total;
  const analyzed = newsOnly ? (publicationTime && receipt?.result_digest && receipt.holdings_news_coverage && total != null
    ? total - (receipt.holdings_news_coverage["News unavailable / unassessed"] ?? total) : null)
    : publicationTime && receipt?.result_digest && qualityMatches ? quality.complete + quality.provisional : null;
  const portfolio = market === "india" ? "zerodha" : "indmoney-us";
  const query = new URLSearchParams();
  if (sequence) query.set("threat_run", String(sequence));
  if (receipt?.request_id) query.set("threat_request", receipt.request_id);
  const href = `/console/${portfolio}${query.size ? `?${query}` : ""}#exit-scans`;
  const display = !receipt && sequence ? "Checking status" : labels[status];

  return <article aria-label="Threat Analysis" className={`mb-3 space-y-2 rounded-lg p-3 text-sm ${stageTileBorder(info, "border border-slate-200")} ${getStageLedgerTone(info)}`}>
    <WorkflowTileHeader title="Threat Analysis / Exit Analysis" openStage={{href, documentNavigation: true}}
      disclosure={{expanded, controls, onToggle: () => setExpanded(value => !value)}} />
    <p role="status" className="text-xs font-medium">{display}</p>
    {receipt?.detail && <p className="break-words text-xs">{receipt.detail}</p>}
    <TileMetrics rows={[
      ["Last Run", publicationTime ? formatCompactStageTime(receipt?.published_at) + " IST" : startTime && live
        ? `${queued ? "Queued" : "Started"} ${formatCompactStageTime(start)} IST` : null],
      ["LLM Used", receipt?.scheduler_identity],
      ["Holdings Analyzed", total ? `${analyzed ?? "—"}/${total}` : null],
      ["Frozen Universe", receipt?.expected != null && publicationTime ? `${receipt.assessed ?? 0}/${receipt.expected} assessed (holdings + contenders)` : null],
      ["Universe Quality", !newsOnly && receipt?.universe_quality ? `${receipt.universe_quality.complete} complete · ${receipt.universe_quality.provisional} provisional · ${receipt.universe_quality.unassessed} unassessed` : null],
      [newsOnly ? "News checkpoints" : "Evidence Checkpoints", newsOnly ? `${receipt?.research_rows ?? 0}/${receipt?.expected ?? "—"}` : receipt?.evidence_rows == null ? null : `${receipt.evidence_rows}/${receipt.expected ?? "—"}`],
      ["Score Quality", !newsOnly && qualityMatches ? `${quality.complete} complete · ${quality.provisional} provisional · ${quality.unassessed} unassessed` : null],
      ["Duration", startTime ? <RuleTileDuration startedAt={start} finishedAt={receipt?.published_at ?? receipt?.finished_at} live={live}/> : null],
    ]}/>
    <NewsCoverageSummary receipt={receipt}/>
    <ThreatRecommendationSummary receipt={receipt}/>
    <div id={controls} hidden={!expanded}>
      {expanded && <><ThreatRecommendationSummary receipt={receipt} universe/><NewsCoverageSummary receipt={receipt} universe/><TileMetrics rows={[
        ["Workflow run", sequence ? `#${sequence}` : null],
        ["Stage 2 revision", receipt?.revision_id ? `#${receipt.revision_id}` : null],
        ["Request", receipt?.request_id],
        ["Evidence Digest", receipt?.evidence_digest],
        ["Correction", receipt?.is_evidence_correction ? "Original receipt preserved" : null],
      ]}/></>}
    </div>
  </article>;
}

export function NativeThreatRun({market}: {market: Market}) {
  const params = useSearchParams();
  const requested = params.get("threat_run");
  const requestId = params.get("threat_request");
  const sequence = requested && /^[1-9]\d*$/.test(requested) && Number.isSafeInteger(Number(requested)) ? Number(requested) : null;
  const receipt = useReceipt(market, sequence, true, requestId);
  if (sequence == null) return null;
  const rows = receipt?.rows;

  return <section aria-label={`Threat Analysis run ${sequence}`} className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
    <h3 className="text-lg font-semibold">Threat Analysis · Run #{sequence}</h3>
    <p className="text-sm" role="status">{receipt ? labels[verifiedStatus(receipt)] : "Reading saved receipt…"}
      {receipt?.revision_id && ` · Stage 2 revision #${receipt.revision_id}`}
      {receipt?.published_at && ` · Published ${formatApiTimestamp(receipt.published_at)}`}</p>
    {receipt?.detail && <p className="text-sm">{receipt.detail}</p>}
    {receipt?.published_at && <p className="text-sm">{receipt.assessed ?? 0}/{receipt.expected ?? "—"} frozen rows assessed · {receipt.assessment_type === NEWS_ASSESSMENT && receipt.holdings_news_coverage && receipt.holdings_expected != null ? `${receipt.holdings_expected - (receipt.holdings_news_coverage["News unavailable / unassessed"] ?? receipt.holdings_expected)}/${receipt.holdings_expected} holdings` : receipt.holdings_quality ? `${receipt.holdings_quality.complete + receipt.holdings_quality.provisional}/${receipt.holdings_expected} holdings` : "Holding coverage unavailable"} · {receipt.assessment_type === NEWS_ASSESSMENT ? `${receipt.research_rows ?? 0} news checkpoints` : `${receipt.evidence_rows ?? 0} evidence checkpoints`}</p>}
    <NewsCoverageSummary receipt={receipt} universe/><ThreatRecommendationSummary receipt={receipt} universe/>
    {!!rows?.length && <NativeThreatRows rows={rows} market={market}/>}
  </section>;
}


export function NativeThreatRows({rows, market}: {rows: NativeThreatAssessment[]; market?: Market}) {
  return <div className="overflow-x-auto"><table className="w-full min-w-[44rem] text-left text-sm">
      <thead className="bg-slate-50"><tr>{["Listing", "Threat score", "Exit review", "Evidence"].map(label =>
        <th className="p-2" scope="col" key={label}>{label}</th>)}</tr></thead>
      <tbody>{rows.map(row => <tr className="border-t border-slate-200 align-top" key={row.row_id}>
        <th scope="row" className="p-2 text-left">{row.listing}
          <span className="block text-xs font-normal">{row.held ? "Holding" : "Contender"} · {row.identity ?? "Identity unverified"}</span>
          {row.identity_proof && <details className="text-xs font-normal"><summary>SEC identity proof</summary>{row.identity_proof.directory_url?.startsWith("https://") && <p><a className="underline" href={row.identity_proof.directory_url} target="_blank" rel="noreferrer">Exchange directory</a> · {formatApiTimestamp(row.identity_proof.directory_checked_at)}</p>}
            {row.identity_proof.issuer_url?.startsWith("https://") && <p><a className="underline" href={row.identity_proof.issuer_url} target="_blank" rel="noreferrer">Issuer submissions</a> · {formatApiTimestamp(row.identity_proof.issuer_checked_at)}</p>}</details>}
        </th>
        <td className="whitespace-nowrap p-2">{row.assessment_type === NEWS_ASSESSMENT ? (row.news_score == null ? "Unavailable" : `${row.news_score}/100 (news)`) : row.score == null ? "Unavailable" : `${row.score}/100`}
          {row.confidence && <p className="text-xs">{row.confidence} confidence</p>}
        </td>
        <td className="p-2"><ThreatRecommendation value={row.recommendation}/>{row.assessment_type === NEWS_ASSESSMENT && <p className="text-xs">{row.news_status}</p>}{row.assessment_type !== NEWS_ASSESSMENT && row.quality && <p className="text-xs capitalize">{row.quality}</p>}{row.horizon && <p className="text-xs">{row.horizon}</p>}</td>
        <td className="p-2">{row.assessment_type === NEWS_ASSESSMENT && <><p className="text-xs font-semibold">{NEWS_ASSESSMENT}</p><p className="text-xs">{NEWS_LIMITATION}</p>{row.event && <p>{row.event} · {row.event_status}</p>}<p className="text-xs">{row.news_severity && `Severity: ${row.news_severity} · `}{row.likelihood != null && `Likelihood: ${row.likelihood}/5 · `}{row.impact != null && `Impact: ${row.impact}/5`}</p></>}<p>{row.analysis}</p>{row.coverage_note && <p className="text-xs">{row.coverage_note}</p>}{row.coverage_gap && <p className="text-xs">{row.coverage_gap}</p>}
          {!!row.coverage_indices?.length && <details><summary>Official index coverage</summary>{row.coverage_indices.map((index, i) => <p className="text-xs" key={i}>{index.channel} · {index.complete && index.documents_complete ? "Covered" : "Limited"} · {index.reason} · Checked {formatApiTimestamp(index.checked_at)} {index.source_url?.startsWith("https://") && <a className="underline" href={index.source_url} target="_blank" rel="noreferrer">Index</a>}</p>)}</details>}{row.changes && <p className="text-xs">{row.changes}</p>}
          <ThreatEvidenceContext records={row.coverage_context} checks={row.coverage_context_checks}/>
          {row.assessment_type === NEWS_ASSESSMENT && <NewsResearchDetails reviews={row.news_reviews}/>}
          {row.assessment_type !== NEWS_ASSESSMENT && <ThreatCoverageChecklist market={market} row={row}/>}
          {!!row.sources.length && <details>
            <summary className="cursor-pointer underline">{row.sources.length} {row.sources.length === 1 ? "source" : "sources"}</summary>
            <ul className="space-y-2 py-2 text-xs">{row.sources.map((source, index) =>
              <li key={`${source.url}:${index}`}>{source.fact}
                {source.excerpt && <p>{source.excerpt}</p>}
                <p>Published {source.published_at ? formatApiTimestamp(source.published_at) : source.publication_date_text ?? "Unverified date"} · Checked {formatApiTimestamp(source.checked_at)}</p>
                {source.url?.startsWith("https://") && <a href={source.url} target="_blank" rel="noreferrer" className="underline">{source.archive_match ? "Archived source match" : source.source_quality ?? "Unqualified research source"}</a>}{source.rejection && <p>{source.rejection}</p>}
              </li>)}</ul>
          </details>}
        </td>
      </tr>)}</tbody>
    </table></div>;
}
