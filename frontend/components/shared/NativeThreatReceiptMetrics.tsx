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
  if (!receipt?.published_at || total == null || !quality) return null;
  const assessed = quality.complete + quality.provisional;
  return assessed + quality.unassessed === total ? {assessed, total} : null;
}
