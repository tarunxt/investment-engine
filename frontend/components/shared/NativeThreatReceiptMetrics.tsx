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
