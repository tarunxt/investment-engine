import type { NativeThreatReceipt } from "./NativeThreatStage";
import { formatApiTimestamp } from "@/lib/datetime";

export const THREAT_RECOMMENDATIONS = ["No Exit Signal", "Monitor", "Urgent Exit Review", "Unverified"] as const;
export type ThreatRecommendationState = typeof THREAT_RECOMMENDATIONS[number];
export type RecommendationCounts = Record<ThreatRecommendationState, number>;
export type NewsCoverage = Record<string, number>;
export const NEWS_ASSESSMENT = "News-based LLM assessment";
export const NEWS_LIMITATION = "Manual review only · not exchange-verified · not a guarantee of complete disclosure coverage.";
const palette: Record<ThreatRecommendationState, string> = {
  "No Exit Signal": "bg-green-100 text-green-950 dark:bg-green-900 dark:text-green-100",
  "Monitor": "bg-red-100 text-red-950 dark:bg-rose-200 dark:text-red-950",
  "Urgent Exit Review": "bg-red-800 text-white dark:bg-red-800 dark:text-white",
  "Unverified": "bg-slate-200 text-slate-900 dark:bg-slate-700 dark:text-slate-100",
};

export function normalizeRecommendation(value?: string | null): ThreatRecommendationState {
  return THREAT_RECOMMENDATIONS.includes(value as ThreatRecommendationState) ? value as ThreatRecommendationState : "Unverified";
}
export function ThreatRecommendation({value, count}: {value?: string | null; count?: number}) {
  const state = normalizeRecommendation(value);
  return <span className={`inline-block rounded-md px-2 py-1 text-xs font-semibold ${palette[state]}`}>{state}{count != null && `: ${count}`}</span>;
}
export function ThreatRecommendationSummary({receipt, universe = false}: {receipt?: NativeThreatReceipt | null; universe?: boolean}) {
  const counts = universe ? receipt?.recommendation_counts : receipt?.holdings_recommendation_counts;
  const expected = universe ? receipt?.expected : receipt?.holdings_expected;
  if (!receipt?.published_at || !counts || expected == null || THREAT_RECOMMENDATIONS.some(state => !Number.isSafeInteger(counts[state]) || counts[state] < 0)
      || THREAT_RECOMMENDATIONS.reduce((total, state) => total + counts[state], 0) !== expected) return null;
  return <div className="flex flex-wrap gap-1" aria-label={universe ? "Frozen universe recommendation counts" : "Holding recommendation counts"}>
    {THREAT_RECOMMENDATIONS.map(state => <ThreatRecommendation key={state} value={state} count={counts[state]}/>)}
  </div>;
}
export function NewsCoverageSummary({receipt, universe = false}: {receipt?: NativeThreatReceipt | null; universe?: boolean}) {
  if (receipt?.assessment_type !== NEWS_ASSESSMENT) return null;
  const counts = universe ? receipt.news_coverage : receipt.holdings_news_coverage;
  return <div className="space-y-1 text-xs">
    <p className="font-semibold">{NEWS_ASSESSMENT}</p><p>{NEWS_LIMITATION}</p>
    {receipt.published_at && counts ? <ul>{Object.entries(counts).map(([label, count]) => <li key={label}>{label}: {count}</li>)}</ul>
      : <p>News research checkpoints: {receipt.research_rows ?? 0}/{receipt.expected ?? "—"}</p>}
  </div>;
}

export type NewsReview = {channel: string; outcome: string; checked_at: string; window_start: string; window_end: string;
  notes: string; urls: string[]; coverage_recorded?: boolean};
export function NewsResearchDetails({reviews}: {reviews?: NewsReview[]}) {
  if (!reviews?.length) return null;
  return <details className="text-xs space-y-1">
    <summary className="cursor-pointer underline">News search review ({reviews.length})</summary>
    {reviews.map((review, index) => <div key={index} className="border-l pl-2 my-2">
      <p className="font-medium">{review.channel === "independent_news" ? "Independent news" : review.channel === "issuer_ir" ? "Issuer press releases" : "Government press releases"} · {review.coverage_recorded ? "Full-window review recorded" : review.outcome}</p>
      <p>Window {formatApiTimestamp(review.window_start)} – {formatApiTimestamp(review.window_end)}</p>
      <p>Checked {formatApiTimestamp(review.checked_at)} · Native review only</p>
      <p>{review.notes}</p>
      <ul>{review.urls.filter(url => url.startsWith("https://")).map((url, i) => <li key={url}><a href={url} className="underline break-all" target="_blank" rel="noreferrer">Reviewed source {i+1}: {url}</a></li>)}</ul>
    </div>)}
  </details>;
}
