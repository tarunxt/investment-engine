/** Read-only reconciliation: buys and independent sells never clear a raw exit. */
type ReviewRow = {
  decision: string;
  reason: string;
  exit_path?: string | null;
  exit_blockers?: readonly { code: string; reason: string }[];
};

const labels: Record<string, string> = {
  stage4_exit: "No eligible Stage 4 exit signal",
  threat: "Threat verification incomplete or adverse",
  thesis: "Original thesis invalidation not verified",
  comparable: "Purchase/current scores not comparable",
  decline: "Material deterioration not established",
  persistence: "Deterioration not confirmed across sessions",
  fifo: "FIFO protection",
  turnover: "Weekly sell budget",
};

export function reconcileRawExits(
  raw: ReadonlySet<string>,
  trades: readonly { listing: string; side: string | null }[],
  reviews: Readonly<Record<string, ReviewRow>>,
) {
  const sells = new Set(trades.filter(row => row.side === "SELL").map(row => row.listing));
  const result = { raw: raw.size, matchingSells: 0, outsideRawSells: 0, hold: 0,
    manualReview: 0, urgentReview: 0, otherNotSelectable: 0, unavailable: 0 };
  const blockers = new Map<string, number>();
  for (const listing of raw) {
    if (sells.has(listing)) {
      result.matchingSells++;
      continue;
    }
    const row = Object.hasOwn(reviews, listing) ? reviews[listing] : undefined;
    if (!row || !Array.isArray(row.exit_blockers)) {
      result.unavailable++;
      continue;
    }
    if (row.decision === "Manual Review") {
      result.manualReview++;
      if (row.exit_path === "urgent_review" || /urgent (?:exit )?review/i.test(row.reason)) result.urgentReview++;
    } else if (row.decision === "Hold") result.hold++;
    else result.otherNotSelectable++;
    for (const code of new Set<string>(row.exit_blockers.map(blocker => blocker.code))) {
      blockers.set(code, (blockers.get(code) ?? 0) + 1);
    }
  }
  result.outsideRawSells = [...sells].filter(listing => !raw.has(listing)).length;
  return { ...result, blockers: [...blockers].map(([code, count]) =>
    ({ code, count, label: Object.hasOwn(labels, code) ? labels[code] : code.replaceAll("_", " ") }))
    .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code)) };
}
