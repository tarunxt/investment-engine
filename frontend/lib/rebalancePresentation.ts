import type { CardResult, RebalanceSizingPlan, StockInput } from "./independentScorecards";

const actionColumn = "Action (Buy/Add/Sell All/Trim/Hold/Buy New)";
const planColumns = ["Units Change", "Final Units", "Entry Range", "Stop Loss", "Target",
  "Units to Buy", "Total Buy Amount", "Upside Horizon (% return)", "Weeks", "Confidence Score (0-100)"];

export function isScorecardRunning(status: string) {
  return ["pending", "queued", "processing", "running"].includes(status);
}

export function formatRebalanceMoney(value: number | null | undefined, currency: RebalanceSizingPlan["currency"]) {
  return value == null || !Number.isFinite(value) ? null : new Intl.NumberFormat(
    currency === "INR" ? "en-IN" : "en-US", { style: "currency", currency },
  ).format(value);
}

export function rebalanceShadowComparison(result: CardResult) {
  return result.rows.flatMap(row => {
    if (!row.rubric_shadow) return [];
    const shadow = row.rubric_shadow;
    return [{
      listing: row.listing,
      savedScore: row.score,
      ruleScore: shadow.score,
      difference: row.score != null && shadow.score != null ? shadow.score - row.score : null,
      savedAction: typeof row.action === "string" ? row.action : null,
      ruleAction: shadow.action ?? null,
      coverage: shadow.coverage,
      reasons: [...new Set(Object.values(shadow.rubric_gaps ?? {}))],
    }];
  });
}

export function rebalancePresentation(result: CardResult, stocks?: StockInput[]) {
  const observed = new Map(result.rows.map(row => [row.listing, row]));
  const readiness = new Map(result.rebalance_readiness?.rows.map(row => [row.listing, row]));
  const frozen = stocks
    ? new Map(stocks.map(stock => [stock.listing, stock.units]))
    : new Map(result.rows.map(row => [row.listing, undefined]));
  const running = isScorecardRunning(result.status);

  return [...frozen].map(([listing, units]) => {
    const row = observed.get(listing);
    const evidence = readiness.get(listing);
    const assessed = typeof row?.score === "number" && Number.isFinite(row.score);
    const status = assessed ? row?.coverage === "Complete" ? "Complete" : "Provisional"
      : evidence?.state === "awaiting" ? "Awaiting evidence" : running ? "Waiting for score" : "Unassessed";
    const action = assessed && typeof row?.action === "string" ? row.action : null;
    const raw = assessed && Array.isArray(row?.raw_rows) ? row.raw_rows as Record<string, unknown>[] : [];
    const matchesAction = raw.filter(details => details[actionColumn] === action);
    const representative = result.rebalance_policy?.mode === "candidate" ? row?.rule_display ?? {}
      : matchesAction.find(details => details["Units Change"] != null && details["Units Change"] !== "-")
        ?? matchesAction[0] ?? raw[0] ?? {};
    const display: Record<string, unknown> = { ...representative };
    if (!action || representative[actionColumn] !== action) {
      for (const column of planColumns) delete display[column];
    }
    const colon = listing.indexOf(":");
    display["Exchange Symbol"] = colon < 0 ? "—" : listing.slice(0, colon);
    display["Stock Symbol"] = colon < 0 ? listing : listing.slice(colon + 1);
    display["Current Units"] = units === undefined ? representative["Current Units"] : units;
    display[actionColumn] = action;
    const missing = [...new Set([...Object.values(evidence?.missing ?? {}), ...Object.values(row?.rubric_gaps ?? {})])];
    const trace = result.unassessed_trace?.[listing] ?? [];
    const planGaps = new Set(Object.values(row?.trade_gaps ?? {}).flat());
    if (assessed && planGaps.size) missing.push("Trade plan pending: " + [...planGaps].join(", "));
    const reason = [...missing, ...(!assessed && !running ? trace : [])].join(" · ");
    return { listing, display, status, reason };
  });
}
