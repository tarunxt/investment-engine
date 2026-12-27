import type { NativeThreatReceipt } from "./NativeThreatStage";

export function NativeThreatReceiptMetrics({
  receipt, duration,
}: {
  receipt?: NativeThreatReceipt | null;
  duration: string | null;
}) {
  if (!receipt?.published_at) return null;
  return <p className="text-xs">
    {receipt.scheduler_identity && <>LLM Used: {receipt.scheduler_identity} · </>}
    Duration: {duration ?? "Unavailable"}
  </p>;
}

export function nativeHoldingCoverage(receipt?: NativeThreatReceipt | null) {
  const total = receipt?.holdings_expected;
  const quality = receipt?.holdings_quality;
  if (!receipt?.published_at || total == null) return null;
  if (receipt.assessment_type === "News-based LLM assessment") {
    const news = receipt.holdings_news_coverage;
    if (!news || Object.values(news).reduce((a, b) => a + b, 0) !== total) return null;
    return {assessed: total - (news["News unavailable / unassessed"] ?? total), total};
  }
  if (!quality) return null;
  const assessed = quality.complete + quality.provisional;
  return assessed + quality.unassessed === total ? {assessed, total} : null;
}
