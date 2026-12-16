export const strategySetups = [
  { id: "swing", label: "Swing Scan", scorecard: "csv-scorecard" },
  { id: "trend-pullback", label: "Trend & Pullback Scan", scorecard: "trend-pullback-scorecard" },
  { id: "tight-base", label: "Tight Base Scan", scorecard: "tight-base-scorecard" },
  { id: "base-reclaim", label: "Base & Reclaim Scan", scorecard: "base-reclaim-scorecard" },
] as const;

export type StrategySetup = typeof strategySetups[number]["id"];
export type StrategyAllocation = Record<StrategySetup, number>;
export type StrategyAllocationDraft = Record<StrategySetup, string>;
export type StrategyMatches = Partial<Record<StrategySetup, number | null>>;
export const defaultStrategyAllocation: StrategyAllocation = {
  swing: 10, "trend-pullback": 30, "tight-base": 30, "base-reclaim": 30,
};

export function readStrategyAllocation(draft: StrategyAllocationDraft) {
  const percentages = { ...defaultStrategyAllocation };
  let basisPoints = 0;
  for (const { id } of strategySetups) {
    const value = draft[id].trim();
    if (!/^\d+(?:\.\d{0,2})?$/.test(value) || Number(value) > 100) return { basisPoints: null, allocation: null };
    percentages[id] = Number(value);
    basisPoints += Math.round(percentages[id] * 100);
  }
  return { basisPoints, allocation: basisPoints === 10000 ? percentages : null };
}

export function screenerStrategy(label: string): StrategySetup | undefined {
  const name = label.trim().toLowerCase().replace(/\s+\(\d+\/\d+\)$/, "");
  // Older previews can expose a screener ID in place of its display name.
  return strategySetups.find(({ id, label }) => name === id || name === label.toLowerCase())?.id;
}

export function stockStrategyMatches(labels: readonly string[], scores?: Record<string, number | null>): StrategyMatches {
  const matched = new Set(labels.map(screenerStrategy));
  const result: StrategyMatches = {};
  for (const { id, scorecard } of strategySetups) {
    if (!matched.has(id)) continue;
    const score = scores?.[scorecard];
    result[id] = score != null && Number.isFinite(score) && score >= 0 && score <= 100 ? score : null;
  }
  return result;
}

function availableSlots(allocation: StrategyAllocation, maximumStocks: number): StrategyAllocation {
  // Largest remainder gives whole-stock quotas that add up to Maximum Stocks.
  // The displayed setup order resolves equal remainders.
  const maximum = BigInt(maximumStocks);
  const totalBasisPoints = BigInt(10000);
  const quotas = { ...allocation };
  const remainders = strategySetups.map(({ id }) => {
    const numerator = maximum * BigInt(Math.round(allocation[id] * 100));
    quotas[id] = Number(numerator / totalBasisPoints);
    return { id, remainder: Number(numerator % totalBasisPoints) };
  }).sort((a, b) => b.remainder - a.remainder);
  const leftover = maximumStocks - Object.values(quotas).reduce((sum, quota) => sum + quota, 0);
  for (const { id } of remainders.slice(0, leftover)) quotas[id] += 1;
  return quotas;
}

export function allocateStrategySlots(
  rankedIssuers: readonly { key: string }[],
  sources: readonly { key: string; issuer: string; matches?: StrategyMatches }[],
  allocation: StrategyAllocation,
  maximumStocks: number,
) {
  const quotas = availableSlots(allocation, maximumStocks);
  const filled: StrategyAllocation = { swing: 0, "trend-pullback": 0, "tight-base": 0, "base-reclaim": 0 };
  const issuerScores = new Map<string, StrategyMatches>();
  for (const { issuer, matches } of sources) {
    if (!matches) continue;
    const scores = issuerScores.get(issuer) ?? {};
    for (const { id } of strategySetups) {
      const score = matches[id];
      if (score === undefined) continue;
      if (!Object.hasOwn(scores, id) || (score ?? -1) > (scores[id] ?? -1)) scores[id] = score;
    }
    issuerScores.set(issuer, scores);
  }
  const choices = new Map(Array.from(issuerScores, ([issuer, scores]) => [
    issuer, strategySetups.filter(({ id }) => Object.hasOwn(scores, id))
      .sort((a, b) => (scores[b.id] ?? -1) - (scores[a.id] ?? -1)).map(({ id }) => id),
  ]));
  const issuerTags = new Map(Array.from(choices, ([issuer, matches]) => [issuer, matches[0]] as const));
  const selected = new Set<string>();
  for (const { key } of rankedIssuers) {
    const matches = choices.get(key);
    if (!matches?.length || selected.has(key)) continue;
    const open = matches.find(id => filled[id] < quotas[id]);
    if (!open) continue;
    issuerTags.set(key, open);
    filled[open] += 1;
    selected.add(key);
  }
  // Preserve initial setup quotas, then redistribute EVERY unused slot to the
  // highest-ranked remaining eligible issuer, mapped or unmapped. The caller's
  // positive-score ordering (including its canonical tie-break) is unchanged.
  const vacantSlots = Math.max(0, maximumStocks - selected.size);
  const remaining = [...new Set(rankedIssuers.map(({ key }) => key))].filter(key => !selected.has(key));
  const remainingRanks = new Map(remaining.map((key, i) => [key, i + 1]));
  const redistributed = new Set(remaining.slice(0, vacantSlots));
  const redistributedFilled: StrategyAllocation = { swing: 0, "trend-pullback": 0, "tight-base": 0, "base-reclaim": 0 };
  let unmappedCount = 0;
  for (const key of redistributed) {
    selected.add(key);
    const tag = issuerTags.get(key);
    if (tag) redistributedFilled[tag] += 1;
    else unmappedCount += 1;
  }
  const listingTags = new Map(sources.map(({ key, issuer }) => [key, issuerTags.get(issuer)]));
  return { quotas, filled, selected, redistributed, redistributedFilled, remainingRanks, vacantSlots, unmappedCount, listingTags, issuerTags };
}

/** Describe the actual two-pass selection, not a misleading global top-N cutoff. */
export function strategySelectionReason(plan: ReturnType<typeof allocateStrategySlots>, key: string) {
  const rank = plan.remainingRanks.get(key);
  const label = strategySetups.find(({ id }) => id === plan.issuerTags.get(key))?.label;
  if (plan.redistributed.has(key)) return `Selected via redistributed slot (remaining-candidate rank #${rank} of ${plan.remainingRanks.size}; ${plan.vacantSlots} vacant slots after reserved quotas). Screener: ${label ?? "N/A"}.`;
  if (plan.selected.has(key)) return `Selected in a reserved ${label ?? "strategy"} slot.`;
  if (rank == null) return "Not selected: no eligible positive score.";
  return plan.vacantSlots === 0
    ? "Not selected: no matching reserved slot or unused slot remains."
    : `Not selected: remaining-candidate rank #${rank} is outside the ${plan.vacantSlots} redistributed slots.`;
}

export type StrategyExposure = { setup: StrategySetup | undefined; amount: number };

export function strategyExposure(
  current: readonly StrategyExposure[] | null,
  changes: readonly StrategyExposure[] | null = [],
) {
  if (!current || !changes) return null;
  const inPaise = new Map<StrategySetup | undefined, number>();
  for (const { setup, amount } of [...current, ...changes]) {
    inPaise.set(setup, (inPaise.get(setup) ?? 0) + Math.round(amount * 100));
  }
  return new Map(Array.from(inPaise, ([setup, paise]) => [setup, paise / 100]));
}
