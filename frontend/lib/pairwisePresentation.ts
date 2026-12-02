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
