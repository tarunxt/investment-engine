import type { CardResult, FinalRow, ProtectiveShadowProposal, SourceDetail, scorecardApi } from "./independentScorecards";

export const protectionCards = [
  ["csv-scorecard", "CSV Scorecard"],
  ["trend-pullback-scorecard", "Trend & Pullback"],
  ["tight-base-scorecard", "Tight Base"],
  ["base-reclaim-scorecard", "Base & Reclaim"],
] as const;
export const protectionMetrics = [
  ["support", "Avg. Support", "Average Support"],
  ["resistance", "Avg. Resistance", "Average Resistance"],
  ["atr14", "Avg. ATR (14)", "Average ATR (14)"],
] as const;

type Card = typeof protectionCards[number][0];
export type ProtectionMetric = typeof protectionMetrics[number][0];
export type ProtectionMarket = "india" | "us";
export type ProtectionPin = {
  sequence: number;
  revisionId: number;
  finalId?: number;
  attempts: Partial<Record<Card, number>>;
};
type Listing = Pick<FinalRow, "listing" | "identity" | "isin">;
type Source = {
  card: Card;
  attemptId: number | null;
  rows?: Map<string, ProtectiveShadowProposal | null>;
  issue?: string;
};
export type ProtectionEvidence = {
  cutoff: string | null;
  sources: Source[];
  recovery?: { receiptId: number; observedAt: string };
  recoveryIssue?: string;
};
type RecoveredOutput = {
  receipt_id: number;
  policy: string;
  review_only: boolean;
  input_revision: number;
  input_cutoff: string;
  observed_at: string;
  rows: ProtectiveShadowProposal[];
};
type SavedOutput = { original: Source; recovered?: RecoveredOutput };
type MetricValues = Record<ProtectionMetric, string | null>;
type MetricExclusions = Record<ProtectionMetric, string | null>;
type Contributor = {
  card: Card;
  attemptId: number | null;
  proposal?: ProtectiveShadowProposal;
  values: MetricValues;
  exclusions: MetricExclusions;
  status: "Applicable" | "Not applicable" | "Unverified";
  reason: string;
};
type Average = { count: number; display: string | null; sortValue: number | null; terms: string[] };
export type ProtectionProjection = {
  sources: Contributor[];
  averages: Record<ProtectionMetric, Average>;
  status: "Verified" | "Partial" | "Unverified" | "No applicable setup";
};

const policy = "protective-setup-shadow-v1";
const recoveryPolicy = "protective-history-recovery-v1";
const atrMethod = "Wilder ATR14, at least 60 contiguous bars";
const terminal = new Set(["completed", "partial", "unassessed"]);
const expectedBasis = { india: "venue-raw", us: "provider-split-adjusted" };
const ten = BigInt(10);

export function protectionIdentity(market: ProtectionMarket, row: Listing) {
  return (market === "india" ? row.isin : row.identity) || null;
}

export function protectionCurrency(market: ProtectionMarket) {
  return market === "india" ? "INR" : "USD";
}

function timestamp(value?: string | null) {
  if (typeof value !== "string" || !/T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function validSupportDate(value: string | null, decision: string) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const at = Date.parse(value);
  return Number.isFinite(at) && new Date(at).toISOString().slice(0, 10) === value && value < decision.slice(0, 10);
}

function decimal(value: string | number | null | undefined) {
  if (typeof value !== "string" && typeof value !== "number") return null;
  const text = String(value);
  const match = /^(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/i.exec(text);
  if (!match || text.length > 80 || !Number.isFinite(Number(text)) || Number(text) <= 0) return null;
  const [, whole, fraction = "", exponent = "0"] = match;
  const places = fraction.length - Number(exponent);
  const coefficient = BigInt(whole + fraction);
  return { text, coefficient, places };
}

function average(values: string[]): Average {
  const terms = values.flatMap(value => {
    const parsed = decimal(value);
    return parsed ? [parsed] : [];
  });
  const count = terms.length;
  if (!count) return { count, display: null, sortValue: null, terms: [] };
  const places = Math.max(0, ...terms.map(term => term.places));
  const sum = terms.reduce((total, term) => total + term.coefficient * ten ** BigInt(places - term.places), BigInt(0));
  const divisor = BigInt(count) * ten ** BigInt(places);
  const scaled = sum * BigInt(10000);
  const rounded = (scaled * BigInt(2) + divisor) / (divisor * BigInt(2));
  const digits = rounded.toString().padStart(5, "0");
  const display = rounded === BigInt(0) ? "<0.0001" : digits.slice(0, -4) + "." + digits.slice(-4).replace(/0+$/, "").padEnd(2, "0");
  const sortValue = terms.reduce((total, term) => total + Number(term.text) / count, 0);
  return { count, display, sortValue, terms: terms.map(term => term.text) };
}

export function protectionEvidenceUnavailable(pin: ProtectionPin | null, issue: string): ProtectionEvidence {
  return { cutoff: null, sources: protectionCards.map(([card]) => ({ card, attemptId: pin?.attempts[card] ?? null, issue })) };
}

function indexProposals(proposals: ProtectiveShadowProposal[]) {
  const rows = new Map<string, ProtectiveShadowProposal | null>();
  for (const row of proposals) {
    if (row && typeof row.listing === "string") rows.set(row.listing, rows.has(row.listing) ? null : row);
  }
  return rows;
}

function savedSource(card: Card, attemptId: number, pin: ProtectionPin, cutoff: string, output: CardResult): SavedOutput {
  if (output.id !== attemptId || output.card !== card || output.revision_id !== pin.revisionId || !terminal.has(output.status)) {
    return { original: { card, attemptId, issue: "Scorecard attempt, input revision or saved status conflicts with this run." } };
  }
  if (timestamp(output.as_of) !== timestamp(cutoff)) {
    return { original: { card, attemptId, issue: "The scorecard cutoff conflicts with this saved revision." } };
  }
  const receipt = output.technical_protection;
  const original: Source = !receipt
    ? { card, attemptId, issue: "This saved scorecard has no technical protection receipt." }
    : receipt.policy !== policy || receipt.review_only !== true || !Array.isArray(receipt.rows)
      ? { card, attemptId, issue: "The scorecard protection verification policy conflicts with this revision." }
      : { card, attemptId, rows: indexProposals(receipt.rows) };
  const recovered = (output as CardResult & { protective_history_research?: RecoveredOutput }).protective_history_research;
  return { original, recovered };
}

function commonRecovery(outputs: SavedOutput[], pin: ProtectionPin, cutoff: string): ProtectionEvidence {
  const original = { cutoff, sources: outputs.map(output => output.original) };
  const first = outputs.find(output => output.recovered)?.recovered;
  if (!first) return original;
  const observed = timestamp(first.observed_at);
  const input = timestamp(cutoff);
  const attempts = outputs.filter(output => output.original.attemptId !== null);
  const consistent = observed !== null && input !== null && observed >= input &&
    Number.isSafeInteger(first.receipt_id) && first.receipt_id > 0 && attempts.every(({ recovered }) =>
      recovered?.receipt_id === first.receipt_id && recovered.review_only === true &&
      recovered.policy === recoveryPolicy && recovered.input_revision === pin.revisionId &&
      timestamp(recovered.input_cutoff) === input && timestamp(recovered.observed_at) === observed &&
      Array.isArray(recovered.rows));
  if (!consistent) return { ...original, recoveryIssue: "Recovered chart receipts are incomplete or conflict across the saved attempts. Showing the original scorecard receipts." };
  return {
    cutoff, recovery: { receiptId: first.receipt_id, observedAt: first.observed_at },
    sources: outputs.map(({ original: source, recovered }) => recovered
      ? { card: source.card, attemptId: source.attemptId, rows: indexProposals(recovered.rows) }
      : source),
  };
}

export function protectionAttempt(detail: SourceDetail, pin: ProtectionPin, card: Card): { id: number | null; issue?: string } {
  const pinned = pin.attempts[card];
  const eligible = detail.attempts.filter(ref => ref.card === card && ref.terminal !== false);
  if (pinned != null) return eligible.some(ref => ref.id === pinned)
    ? { id: pinned }
    : { id: pinned, issue: "The referenced scorecard attempt does not match this saved input revision." };
  // Some finals omit an unassessed scorecard from the numeric score. Its
  // unique prior terminal attempt on the same input revision can still supply evidence.
  const finalId = pin.finalId;
  const prior = finalId == null ? [] : eligible.filter(ref => ref.id < finalId);
  if (prior.length === 1) return { id: prior[0].id };
  return { id: null, issue: prior.length > 1 ? "Multiple prior attempts; the final does not identify one."
    : "No qualifying scorecard attempt was saved for this revision." };
}

export async function readTechnicalProtection(
  api: Pick<ReturnType<typeof scorecardApi>, "read" | "result">,
  market: ProtectionMarket,
  pin: ProtectionPin,
  signal: AbortSignal,
): Promise<ProtectionEvidence> {
  const detail = await api.read(pin.revisionId, undefined, false, signal);
  const { manifest } = detail;
  if (detail.id !== pin.revisionId || manifest.sequence !== pin.sequence || manifest.market !== market ||
      timestamp(manifest.as_of) == null || (pin.finalId != null && !detail.finals.some(final => final.id === pin.finalId))) {
    return protectionEvidenceUnavailable(pin, "Saved run, market, final or immutable input cutoff could not be verified.");
  }
  const cutoff = manifest.as_of;
  const outputs = await Promise.all(protectionCards.map(async ([card]): Promise<SavedOutput> => {
    const { id, issue } = protectionAttempt(detail, pin, card);
    if (id == null || issue) return { original: { card, attemptId: id, issue } };
    try {
      const output = await api.result(id, false, signal);
      return savedSource(card, id, pin, cutoff, output);
    } catch {
      return { original: { card, attemptId: id, issue: "The saved scorecard protection output could not be read." } };
    }
  }));
  return commonRecovery(outputs, pin, cutoff);
}

function excluded(source: Source, reason: string, proposal?: ProtectiveShadowProposal, status: Contributor["status"] = "Unverified"): Contributor {
  return {
    card: source.card, attemptId: source.attemptId, proposal, status, reason,
    values: { support: null, resistance: null, atr14: null },
    exclusions: { support: reason, resistance: reason, atr14: reason },
  };
}

function checkSource(source: Source, market: ProtectionMarket, row: Listing, evidence: ProtectionEvidence): Contributor {
  if (source.issue) return excluded(source, source.issue);
  const proposal = source.rows?.get(row.listing);
  if (proposal === null) return excluded(source, "Duplicate protection receipts for this exact listing.");
  if (!proposal) return excluded(source, "No saved protection receipt matches this exact exchange and listing.");
  const identity = protectionIdentity(market, row);
  if (!identity || proposal.identity !== identity || proposal.card !== source.card ||
      proposal.market !== market || proposal.currency !== protectionCurrency(market)) {
    return excluded(source, "Market, currency, card or exact listing identity is unverified or conflicts.", proposal);
  }
  if (proposal.status === "N/A" && proposal.applicability === "Not applicable") {
    return excluded(source, proposal.reason, proposal, "Not applicable");
  }
  if (proposal.status !== "Shadow support" || proposal.applicability !== "Applicable") {
    return excluded(source, proposal.reason || "The saved setup is unverified.", proposal);
  }
  const decision = timestamp(proposal.decision_at);
  const received = timestamp(proposal.received_at);
  const input = timestamp(evidence.cutoff);
  const observed = evidence.recovery ? timestamp(evidence.recovery.observedAt) : input;
  if (input == null || observed == null || timestamp(proposal.input_cutoff) !== input || decision == null || received == null ||
      decision > input || decision > received || received > observed ||
      (evidence.recovery && timestamp((proposal as ProtectiveShadowProposal & { observation_cutoff?: string }).observation_cutoff) !== observed)) {
    return excluded(source, "Completed bar or receipt time conflicts with the saved input cutoff.", proposal);
  }
  if (proposal.policy !== policy || proposal.review_only !== true || proposal.basis !== expectedBasis[market] ||
      proposal.timeframe !== "completed daily" || !(typeof proposal.bar_count === "number" && proposal.bar_count >= 60) ||
      typeof proposal.bar_revision !== "string" || !proposal.bar_revision.trim() ||
      typeof proposal.source_url !== "string" || !proposal.source_url.startsWith("https://")) {
    return excluded(source, "Verified completed-bar revision, source or adjustment basis is missing or incompatible.", proposal);
  }
  const support = validSupportDate(proposal.support_date, proposal.decision_at!) ? decimal(proposal.support)?.text ?? null : null;
  const resistance = decimal(proposal.resistance)?.text ?? null;
  const atr14 = proposal.atr_method === atrMethod ? decimal(proposal.atr14)?.text ?? null : null;
  return {
    card: source.card, attemptId: source.attemptId, proposal, status: "Applicable", reason: proposal.reason,
    values: { support, resistance, atr14 },
    exclusions: {
      support: support ? null : "Verified support price or prior support bar date is unavailable.",
      resistance: resistance ? null : "Verified resistance price is unavailable.",
      atr14: atr14 ? null : "Verified Wilder daily ATR(14) is unavailable.",
    },
  };
}

export function projectTechnicalProtection(evidence: ProtectionEvidence, market: ProtectionMarket, row: Listing): ProtectionProjection {
  let sources = evidence.sources.map(source => checkSource(source, market, row, evidence));
  const applicable = sources.filter(source => source.status === "Applicable");
  const revisions = new Set(applicable.map(({ proposal }) => JSON.stringify([
    proposal?.bar_revision, proposal?.basis, timestamp(proposal?.decision_at),
  ])));
  // Each card normally uses one archive window from the immutable input. A
  // disagreement does not establish which verified-looking receipt to trust.
  if (revisions.size > 1) sources = sources.map(source => source.status === "Applicable"
    ? excluded(source, "Conflicting completed-bar revisions across scorecards.", source.proposal)
    : source);
  const values = (metric: ProtectionMetric) => sources.flatMap(source => source.values[metric] ?? []);
  const averages = { support: average(values("support")), resistance: average(values("resistance")), atr14: average(values("atr14")) };
  const counts = Object.values(averages).map(metric => metric.count);
  const status = counts.every(count => count === protectionCards.length) ? "Verified"
    : counts.some(count => count > 0) ? "Partial"
    : sources.every(source => source.status === "Not applicable") ? "No applicable setup" : "Unverified";
  return { sources, averages, status };
}
