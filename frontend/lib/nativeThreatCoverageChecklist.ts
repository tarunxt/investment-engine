// Read-only presentation of saved native diagnostics. Never derive a score,
// a complete verdict or an alert from these individual observations.
export type ReviewChannel = "issuer_ir" | "regulators" | "independent_news";
export type QualificationDiagnostics = {
  submitted_recommendation?: string;
  declared_reviewed_channels?: ReviewChannel[];
  missing_review_channels?: ReviewChannel[];
  submitted_likelihood?: number | null;
  submitted_impact?: number | null;
  submitted_confidence?: string | null;
  coverage_digest_matches?: boolean;
  research_digest_matches?: boolean;
  official_documents?: number;
  official_documents_cited_and_matched?: number;
  recorded_review_channels?: ReviewChannel[];
  genuine_gaps?: string[];
};
export type CoverageIndex = {
  channel: string; source_url: string; checked_at: string; complete: boolean;
  documents_complete?: boolean; reason: string; response_sha256?: string | null;
};
export type ChecklistEvidence = {
  identity?: string | null;
  gap?: string;
  identity_resolution_gap?: string;
  coverage_gap?: string;
  coverage_indices?: CoverageIndex[];
  qualification_diagnostics?: QualificationDiagnostics;
  quality?: "complete" | "provisional" | "unassessed";
};
type EvidenceState = "Recorded" | "Incomplete" | "Not recorded";
export type ChecklistItem = { label: string; state: EvidenceState; detail: string };

export function nativeThreatCoverageChecklist(market: "india" | "us" | undefined, row: ChecklistEvidence): ChecklistItem[] {
  const items: ChecklistItem[] = [];
  const add = (label: string, state: EvidenceState, detail: string) => items.push({label, state, detail});
  add("Saved listing identity", row.identity ? "Recorded" : "Incomplete",
    row.identity ? "Identity in the saved assessment; separate from current broker reconciliation." : (row.identity_resolution_gap || row.gap || "Exact identity unavailable."));
  const channels = market === "india" ? ["NSE", "BSE"] : market === "us" ? ["SEC EDGAR"] : [];
  for (const channel of channels) {
    const entries = row.coverage_indices?.filter(index => index.channel === channel) ?? [];
    if (!entries.length) {
      add(channel + " official index", "Not recorded", row.coverage_gap || "No saved index receipt for this channel.");
      add(channel + " indexed documents", "Not recorded", "Document coverage cannot be determined without an index receipt.");
      continue;
    }
    const indexOK = entries.every(index => index.complete === true && Boolean(index.response_sha256));
    const documentsOK = indexOK && entries.every(index => index.documents_complete === true);
    add(channel + " official index", indexOK ? "Recorded" : "Incomplete",
      entries.map(index => index.reason).join(" · "));
    add(channel + " indexed documents", documentsOK ? "Recorded" : "Incomplete",
      documentsOK ? "Saved index and document coverage recorded." : "Index or document retrieval is incomplete or not independently verified.");
  }
  const indexCoverageRecorded = channels.length > 0 && channels.every(channel => {
    const entries = row.coverage_indices?.filter(index => index.channel === channel) ?? [];
    return entries.length > 0 && entries.every(index => index.complete === true && index.documents_complete === true && Boolean(index.response_sha256));
  });
  const diag = row.qualification_diagnostics;
  if (diag && Number.isInteger(diag.official_documents) && Number.isInteger(diag.official_documents_cited_and_matched)) {
    const total = diag.official_documents as number;
    const matched = diag.official_documents_cited_and_matched as number;
    const valid = total >= 0 && matched >= 0 && matched <= total;
    add("Official document citations", valid && matched === total && (total > 0 || indexCoverageRecorded) ? "Recorded" : valid ? "Incomplete" : "Not recorded",
      !valid ? "Saved document counts inconsistent." : total === 0 ? "0 indexed documents; this alone does not establish coverage." : `${matched}/${total} exact archived document citations matched.`);
  } else {
    add("Official document citations", "Not recorded", "No saved citation reconciliation counts.");
  }
  const reviewChannels: [ReviewChannel, string][] = [["issuer_ir", "Issuer investor relations"], ["regulators", "Relevant regulators"], ["independent_news", "Independent news"]];
  for (const [channel, label] of reviewChannels) {
    const reviewed = diag?.declared_reviewed_channels;
    const declared = Array.isArray(reviewed) && reviewed.includes(channel);
    const receipts = diag?.recorded_review_channels;
    if (Array.isArray(receipts)) {
      const recorded = receipts.includes(channel);
      add(label, declared && recorded ? "Recorded" : "Incomplete",
        declared && recorded ? "Dated native full-window review receipt recorded; source review is not independently verified by the server." : "Missing complete native declaration or matching full-window review receipt.");
    } else {
      add(label, !Array.isArray(reviewed) ? "Not recorded" : declared ? "Recorded" : "Incomplete",
        declared ? "Native review declared; not independently verified by the server." : "No saved declaration of complete native review.");
    }
  }
  const numeric = [
    ["Likelihood", diag?.submitted_likelihood],
    ["Impact", diag?.submitted_impact],
    ["Confidence", diag?.submitted_confidence],
  ] as const;
  for (const [label, value] of numeric) {
    add(label, !diag ? "Not recorded" : value == null ? "Incomplete" : "Recorded",
      value == null ? "Assessment input unavailable." : `Submitted: ${value}; not a qualified score.`);
  }
  for (const [label, matched] of [["Official coverage digest", diag?.coverage_digest_matches], ["Native research digest", diag?.research_digest_matches]] as const) {
    add(label, matched === true ? "Recorded" : matched === false ? "Incomplete" : "Not recorded",
      matched === true ? "Submitted digest matches stored checkpoint." : "No recorded match to the saved checkpoint.");
  }
  if (Array.isArray(diag?.genuine_gaps)) {
    add("Genuine evidence coverage", diag.genuine_gaps.length ? "Incomplete" : "Recorded",
      diag.genuine_gaps.length ? diag.genuine_gaps.map(gap => gap.replace(/_/g, " ").replace(":", ": ")).join(" · ") : "The server recorded no outstanding evidence qualification gaps for this assessment.");
  }
  return items;
}
