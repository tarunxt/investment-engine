"use client";

import { useState } from "react";
import { priorKiteOrderDay } from "@/lib/basketSubmissionSafety";

export function LegacyKiteBasketReview({ startedAt, onReview }: {
  startedAt: string;
  onReview: (startedAt: string) => Promise<void>;
}) {
  const [reviewed, setReviewed] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const started = new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium", timeStyle: "medium", timeZone: "Asia/Kolkata",
  }).format(new Date(startedAt));

  async function verifyReview() {
    if (!reviewed || checking) return;
    setChecking(true);
    setError(null);
    try {
      await onReview(startedAt);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Kite review could not be verified. Try again after checking the connection.");
    } finally {
      setChecking(false);
    }
  }

  return <div className="mt-2 space-y-2">
    <p>Attempt recorded on {started} IST.</p>
    <div className="flex flex-wrap gap-x-4">
      <a className="underline" href="https://kite.zerodha.com/orders" target="_blank" rel="noreferrer">Kite Orders</a>
      <a className="underline" href="https://console.zerodha.com/reports/tradebook" target="_blank" rel="noreferrer">Zerodha Tradebook</a>
    </div>
    {priorKiteOrderDay(startedAt) ? <div className="flex flex-wrap items-center gap-3">
      <label className="flex items-center gap-2"><input type="checkbox" checked={reviewed} disabled={checking}
        onChange={event => setReviewed(event.target.checked)} />I checked the attempt date in Zerodha and accounted for any fills.</label>
      <button type="button" className="rounded border border-amber-800 px-2 py-1 font-semibold disabled:opacity-50"
        disabled={!reviewed || checking} onClick={() => void verifyReview()}>{checking ? "Checking Kite…" : "Verify Kite and sync portfolio"}</button>
    </div> : <p>Review today’s order book. Recovery for an unreferenced attempt opens on the next calendar day.</p>}
    {error && <p role="status">{error}</p>}
  </div>;
}
