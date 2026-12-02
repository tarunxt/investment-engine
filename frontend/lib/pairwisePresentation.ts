import type { AvailableOutput, CardResult, PairRecovery, StockInput } from "@/lib/independentScorecards";

const activeStates = new Set(["pending", "queued", "running", "processing", "scheduled", "recovering"]);

export function pairwiseIsActive(result: CardResult | undefined | null) {
  return Boolean(result && (activeStates.has(result.status) ||
    (result.recovery && "phase" in result.recovery && activePairRecovery(result.recovery))));
}

export function activePairRecovery(recovery: PairRecovery | undefined) {
  return Boolean(recovery && (recovery.status ? activeStates.has(recovery.status) : recovery.next_at > 0));
}

export function pairwiseOutputSummary(result: CardResult, runId: number | null): AvailableOutput | undefined {
  if (!result.pair_counts) return;
  const { judged, expected } = result.pair_counts;
  return {
    output_id: result.id, run_id: runId, covered: judged, expected, pair_counts: result.pair_counts,
    recovery: result.recovery && "phase" in result.recovery ? result.recovery : undefined,
    preview: activeStates.has(result.status),
    used_output_id: null, final_id: null,
  };
}

export function parsePairwiseBudget(value: string) {
  const clean = value.trim();
  if (!clean) return undefined;
  const budget = Number(clean);
  if (!/^\d+(?:\.\d{1,2})?$/.test(clean) || !Number.isFinite(budget) || budget < 0.01 || budget > 100000) {
    throw new Error("Enter a Pairwise planning budget from ₹0.01 to ₹100,000 with up to two decimal places.");
  }
  return budget;
}

export function pairwiseTableRows(result: CardResult | undefined | null, stocks: StockInput[], active: boolean) {
  const byListing = new Map(result?.rows.map(row => [row.listing, row]));
  const readiness = new Map(result?.evidence_readiness?.map(row => [row.listing, row]));
  const recovery = result?.recovery && "phase" in result.recovery ? result.recovery.listings : {};
  // An absent manifest is possible on archived executions. Once it is available,
  // the manifest is the authority for what counts as an input.
  const listings = new Set(stocks.length ? stocks.map(stock => stock.listing) : byListing.keys());
  return [...listings].map(listing => {
    const row = byListing.get(listing);
    const evidence = readiness.get(listing);
    const gap = recovery[listing];
    const unavailable = evidence?.ready === false;
    const scored = typeof row?.score === "number" && Number.isFinite(row.score);
    let status = row?.coverage || (active ? "Awaiting judgments" : "Unassessed");
    if (!scored) {
      if (row?.expected === 0) status = "No assigned opponents";
      else if (unavailable) status = "Evidence unavailable";
      else if (active) status = "Awaiting judgments";
    } else if (status === "Partial") {
      status = "Provisional";
    }
    return {
      Listing: listing,
      "Pairwise score /100": scored ? row.score : null,
      Status: status,
      Wins: row?.wins,
      Ties: row?.ties,
      Losses: row?.losses,
      Judged: row?.valid,
      Assigned: row?.expected,
      Reason: gap?.reason || evidence?.reason || row?.reason || null,
      "Next retry": gap?.next_retry != null ? new Date(gap.next_retry * 1000).toISOString() : null,
    };
  });
}

const comparisonReasons = new Map([
  ["assignment_missing", "Saved model batch receipt missing"],
  ["assignment_duplicate", "Duplicate model batch receipts"],
  ["assignment_context_missing", "Model batch assignment context missing"],
  ["assignment_context_mismatch", "Model batch did not match its assignment"],
  ["missing_record", "No record for this comparison in the model response"],
  ["malformed_record", "Model comparison record was malformed"],
  ["invalid_citation", "Model comparison did not cite verified evidence"],
  ["unsupported_reason", "Evidence did not support the model verdict"],
  ["conflicting_duplicate", "Conflicting records for this assignment"],
  ["explicit_abstention", "Model abstained"],
]);

const pairKey = (a: string, b: string) => a < b ? `${a}\n${b}` : `${b}\n${a}`;
const evidenceReason = (value: unknown) => typeof value === "string" && value.trim() ? value : undefined;

export function unjudgedPairwiseRows(result: CardResult) {
  const pairs = new Map<string, { a: string; b: string; resolved: boolean; votes: Set<string>; hasUnknown: boolean }>();
  for (const row of result.rows) {
    if (!Array.isArray(row.comparisons)) continue;
    for (const comparison of row.comparisons) {
      const opponent = comparison?.opponent;
      const verdict = comparison?.verdict;
      if (typeof opponent !== "string" || !opponent || opponent === row.listing ||
          !["UNKNOWN", "TIE", row.listing, opponent].includes(verdict)) continue;
      const key = pairKey(row.listing, opponent);
      const item = pairs.get(key) ?? { a: row.listing < opponent ? row.listing : opponent,
        b: row.listing < opponent ? opponent : row.listing, resolved: false, votes: new Set<string>(), hasUnknown: false };
      item.resolved ||= verdict !== "UNKNOWN";
      if (Array.isArray(comparison.evidence)) {
        for (const vote of comparison.evidence) {
          if (vote?.result === "UNKNOWN") item.hasUnknown = true;
          if (["TIE", row.listing, opponent].includes(vote?.result)) item.votes.add(vote.result);
        }
      }
      pairs.set(key, item);
    }
  }

  const diagnostics = new Map<string, Set<string>>();
  function note(pair: unknown, reason: unknown) {
    if (!Array.isArray(pair) || pair.length !== 2 || pair.some(value => typeof value !== "string") || typeof reason !== "string") return;
    const key = pairKey(pair[0], pair[1]);
    if (pairs.get(key)?.resolved !== false) return;
    const reasons = diagnostics.get(key) ?? new Set<string>();
    reasons.add(comparisonReasons.get(reason) ?? reason.replaceAll("_", " "));
    diagnostics.set(key, reasons);
  }
  for (const diagnostic of result.pair_diagnostics ?? []) {
    if (Array.isArray(diagnostic.pairs)) {
      for (const entry of diagnostic.pairs) note(entry?.pair, entry?.reason);
    }
  }
  for (const diagnostic of result.batch_diagnostics ?? []) {
    if (Array.isArray(diagnostic.pairs)) {
      for (const pair of diagnostic.pairs) note(pair, diagnostic.code);
    }
  }

  const readiness = new Map(result.evidence_readiness?.map(row => [row.listing, row]));
  const recovery = result.recovery && "phase" in result.recovery ? result.recovery.listings : undefined;
  const active = pairwiseIsActive(result);
  const unavailable = result.batch_diagnostics?.some(row => row.code === "provider_unavailable");
  const dispatchBlock = result.errors?.find(error => "code" in error && error.code === "dispatch_blocked")?.reason;
  return [...pairs.keys()].sort().flatMap(key => {
    const { a, b, resolved, votes, hasUnknown } = pairs.get(key)!;
    if (resolved) return [];
    const reasons: string[] = [];
    for (const listing of [a, b]) {
      const evidence = readiness.get(listing);
      const gap = recovery?.[listing];
      if (evidence?.ready === false || (!evidence && gap)) {
        reasons.push(`${listing} · ${evidenceReason(gap?.reason) ?? evidenceReason(evidence?.reason) ?? "Verified evidence unavailable"}`);
      }
    }
    reasons.push(...(diagnostics.get(key) ?? []));
    if (votes.size > 1) reasons.push("Model votes had no majority");
    if (hasUnknown && !votes.size && !reasons.includes("Model abstained")) reasons.push("Model abstained");
    if (!reasons.length) {
      if (readiness.get(a)?.ready === true && readiness.get(b)?.ready === true) {
        if (unavailable) reasons.push("Selected model was unavailable");
        else if (dispatchBlock) reasons.push(dispatchBlock);
        else if (!active && result.pair_counts?.jobs === 0) reasons.push("No model batch was recorded for this comparison");
      }
      if (!reasons.length) reasons.push(active ? "Awaiting a saved judgment" : "Legacy gap · no pair-specific reason was saved");
    }
    return [{ "First listing": a, "Second listing": b, Reason: reasons.join(" · ") }];
  });
}
