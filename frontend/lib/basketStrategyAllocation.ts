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
  const unmapped = [];
  for (const { key } of rankedIssuers) {
    const matches = choices.get(key);
    if (!matches?.length) {
      unmapped.push(key);
      continue;
    }
    const open = matches.find(id => filled[id] < quotas[id]);
    if (!open) continue;
    issuerTags.set(key, open);
    filled[open] += 1;
    selected.add(key);
  }
  // Genuinely unmapped candidates can use vacant slots after the four quotas.
  const unmappedSelected = unmapped.slice(0, maximumStocks - selected.size);
  unmappedSelected.forEach(key => selected.add(key));
  const listingTags = new Map(sources.map(({ key, issuer }) => [key, issuerTags.get(issuer)]));
  return { quotas, filled, selected, unmappedCount: unmappedSelected.length, listingTags, issuerTags };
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
