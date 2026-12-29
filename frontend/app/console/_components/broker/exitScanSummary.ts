import type { ExitCoverage, ExitCoverageRow, ExitMarket, Track } from "./ExitScans";
import type { NativeThreatReceipt } from "../../../../components/shared/NativeThreatStage";
import type { ProtectiveShadowProposal } from "../../../../lib/independentScorecards";

export type ExitCoverageRead = {
  scope: string;
  data: ExitCoverage | null;
  error: boolean;
  failure?: string;
  referenceSnapshot?: ExitCoverage;
};

export function retainExitReferences(previous: ExitCoverageRead | null, scope: string, retryable: boolean) {
  if (!retryable || previous?.scope !== scope) return undefined;
  const data = previous.data ?? previous.referenceSnapshot;
  return data?.capture_valid && timestamp(data.captured_at) != null && data.rows.some(row => row.identity)
    ? data : undefined;
}

export const timestamp = (value?: string | null) => value && Number.isFinite(Date.parse(value)) ? Date.parse(value) : null;
export const count = (value?: number | null) => typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null;
export const positive = (value: unknown): number | null => {
  if ((typeof value !== "number" && typeof value !== "string") || String(value).trim() === "") return null;
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : null;
};
export function displayTime(value?: string | null) {
  const stamp = timestamp(value);
  return stamp == null ? "Not yet verified" : new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata",
  }).format(stamp) + " IST";
}
export function duration(receipt: NativeThreatReceipt | null | undefined, observedAt?: string) {
  const start = timestamp(receipt?.claimed_at);
  const end = timestamp(receipt?.published_at ?? receipt?.finished_at ?? observedAt);
  if (start == null || end == null || end < start) return "Not yet verified";
  const seconds = Math.floor((end - start) / 1000);
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map((v, i) => (i === 0 ? v : String(v).padStart(2, "0"))).join(":");
}
export function publicationQuality(receipt?: NativeThreatReceipt | null) {
  if (receipt?.assessment_type === "News-based LLM assessment") return null;
  const total = count(receipt?.holdings_expected);
  const quality = receipt?.holdings_quality;
  if (receipt?.trigger !== "periodic" || timestamp(receipt.published_at) == null || !receipt.result_digest ||
      total == null || !quality || [quality.complete, quality.provisional, quality.unassessed].some(v => count(v) == null) ||
      quality.complete + quality.provisional + quality.unassessed !== total) return null;
  return {total, assessed: quality.complete + quality.provisional, ...quality};
}
export function newsPublicationCoverage(receipt?: NativeThreatReceipt | null) {
  const total = count(receipt?.holdings_expected), coverage = receipt?.holdings_news_coverage;
  if (receipt?.assessment_type !== "News-based LLM assessment" || receipt.trigger !== "periodic" ||
      timestamp(receipt.published_at) == null || !receipt.result_digest || total == null || !coverage) return null;
  const adverse = count(coverage["News reviewed — material adverse news found"]),
    clear = count(coverage["News reviewed — no material adverse news found"]),
    partial = count(coverage["Partial news coverage"]), unavailable = count(coverage["News unavailable / unassessed"]);
  if (adverse == null || clear == null || partial == null || unavailable == null ||
      adverse + clear + partial + unavailable !== total) return null;
  return {total, reviewed:adverse+clear, partial, unavailable};
}
export function periodicReceipts(periodic?: Track["periodic"]) {
  return {
    receipt: periodic?.receipt?.trigger === "periodic" ? periodic.receipt : null,
    publication: periodic?.last_publication?.trigger === "periodic" ? periodic.last_publication : null,
  };
}

export function periodicStatus(receipt?: NativeThreatReceipt | null, fallback?: string) {
  if (!receipt || receipt.trigger !== "periodic") return fallback === "Blocked" ? "Blocked" : "Unavailable";
  switch (receipt.status) {
    case "queued": return "Queued";
    case "running": return "Running";
    case "awaiting_publication": return "Publishing";
    case "completed": {
      const news = newsPublicationCoverage(receipt);
      if (receipt.assessment_type === "News-based LLM assessment") return news && news.total > 0 && news.reviewed === news.total ? "Published" : "Partial";
      const quality = publicationQuality(receipt);
      return quality && quality.total > 0 && quality.complete === quality.total ? "Published" : "Partial";
    }
    case "partial": return "Partial";
    case "unverified": return receipt.assessment_type === "News-based LLM assessment" && receipt.published_at ? "Unverified" : "Unavailable";
    case "blocked": return "Blocked";
    case "failed": return "Failed";
    default: return "Unavailable";
  }
}
export function monitorStatus(track?: Track, captureValid?: boolean) {
  if (!track) return "Evidence Pending";
  if (track.recovery_contained || track.status === "Blocked" && track.worker_enabled !== false && track.session_reference?.state !== "Market Closed") return "Monitoring Blocked";
  if (track.worker_enabled === false || track.status === "Inactive") return "Monitoring Inactive";
  if (track.session_reference?.state === "Market Closed" || track.status === "Market Closed") return "Market Closed";
  if (captureValid && track.status === "Active" && (track.fresh_observations ?? 0) > 0) return "Live";
  return "Evidence Pending";
}
type Candidate = {proposal: ProtectiveShadowProposal; source: string; receipt?: number | null; input?: number; archive: boolean};
type Reference = Candidate & {value: number};
const cardNames: Record<string, string> = {"csv-scorecard":"Structural swing","trend-pullback-scorecard":"Trend / pullback","tight-base-scorecard":"Tight base","base-reclaim-scorecard":"Base / reclaim"};
export const setupName = (card: string) => cardNames[card] ?? card;
export function references(row: ExitCoverageRow, market: ExitMarket, observedAt?: string) {
  const at = timestamp(observedAt);
  const candidates: Candidate[] = [];
  const add = (group: NonNullable<ExitCoverageRow["shadow_proposals"]> | undefined, archive: boolean) => {
    if (!group || !row.identity || at == null) return;
    for (const p of Object.values(group.proposals ?? {})) {
      const decision = timestamp(p.decision_at), received = timestamp(p.received_at);
      // Do not match by symbol alone or borrow across venues/bases. An
      // independently validated completed session must have its own provenance.
      if (p.listing !== row.listing || p.identity !== row.identity || p.market !== market ||
        p.review_only !== true || !p.basis || !p.bar_revision || !p.source_url?.startsWith("https://") ||
        decision == null || received == null || decision > received || received > at) continue;
      candidates.push({proposal:p, source:archive ? "Verified archive" : "Saved shadow reference",
        receipt:group.research_receipt_id ?? group.receipt_id, input: group.input_revision, archive});
    }
  };
  for (const group of row.saved_reference_candidates ?? []) add(group, false);
  add(row.shadow_proposals, false);
  add(row.archive_references, true);
  candidates.sort((a,b) => (timestamp(b.proposal.decision_at)! - timestamp(a.proposal.decision_at)!) ||
    (timestamp(b.proposal.received_at)! - timestamp(a.proposal.received_at)!));
  const pick = (field: "support" | "resistance" | "atr14" | "last_completed_close", card?: string): Reference | null => {
    const matching = candidates.find(c => (!card || c.proposal.card === card) &&
      (field !== "support" || c.proposal.status === "Shadow support") && positive(c.proposal[field]) != null);
    return matching ? {...matching, value:positive(matching.proposal[field])!} : null;
  };
  const setups = Object.keys(cardNames).map(card => ({card, support:pick("support", card), resistance:pick("resistance", card)}));
  const atr = pick("atr14"), close = pick("last_completed_close");
  const scenario = candidates.find(c => c.proposal.research?.scenarios.some(s => positive(s.rounded_shadow) != null));
  const legacy = row.identity && row.technical_evidence && row.technical_evidence.status !== "Unverified" &&
    row.technical_evidence.source_url?.startsWith("https://") && timestamp(row.technical_evidence.as_of ?? row.technical_evidence.published_at) != null
    ? row.technical_evidence : null;
  return {
    setups, atr, close, scenario, legacy,
    support: setups.some(s => s.support) || positive(legacy?.support) != null,
    resistance: setups.some(s => s.resistance),
    reason: row.identity_reason ?? row.reference_gap ?? row.shadow_proposals?.reason ?? "No independently verified matching completed-session evidence.",
  };
}
export function technicalMetrics(data?: ExitCoverage | null) {
  const valid = data?.capture_valid === true;
  const total = valid ? count(data.expected_holdings) : null;
  const verified = valid ? count(data.reconciled_holdings) : null;
  const list = valid ? data.rows.map(row => references(row, data.market, data.technical.observed_at)) : null;
  const rows = valid ? data.rows : null;
  const qualified = rows?.filter(row => positive(row.verified_ltp) != null);
  const newest = (values: (string | null | undefined)[]) => values.filter(v => timestamp(v) != null)
    .sort((a,b) => timestamp(b)! - timestamp(a)!)[0];
  const fresh = valid ? count(data.technical.fresh_observations) : null;
  const events = data?.events;
  return {total, verified, reference: list ? list.filter(r => r.support || r.resistance || r.atr || r.close || positive(r.legacy?.close)!=null).length : null,
    support: list ? list.filter(r => r.support).length : null,
    resistance: list ? list.filter(r => r.resistance).length : null,
    atr: list ? list.filter(r => r.atr).length : null,
    close: list ? list.filter(r => r.close || positive(r.legacy?.close)!=null).length : null,
    stops: valid ? count(data.technical.current_reviewed_levels) : null, fresh,
    near: qualified && qualified.length > 0 ? qualified.filter(row => row.technical_status === "Near level").length : null,
    unassessed: total != null && fresh != null && fresh <= total ? total - fresh : null,
    urgent: events ? new Set(events.filter(e => !e.resolved_at && e.track === "technical").map(e => e.id)).size : null,
    lastQualifiedQuote: newest((qualified ?? []).map(row => row.quote_at)),
    lastQualifiedCheck: newest((qualified ?? []).map(row => row.last_checked_at)),
    lastSavedQuote: newest((rows ?? []).map(row => row.quote_at)),
    referenceAt: newest((list ?? []).flatMap(r => [r.atr?.proposal.decision_at,r.close?.proposal.decision_at,
      ...r.setups.flatMap(s => [s.support?.proposal.decision_at,s.resistance?.proposal.decision_at]), r.legacy?.as_of ?? r.legacy?.published_at])),
  };
}
