import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { parseApiTimestamp } from "@/lib/datetime";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";

type WorkflowEvent = {
  id: string;
  source: "workflow" | "provider";
  occurred_at: string;
  type: string;
  stage: string | null;
  details: Record<string, unknown>;
};

type EventPage = { items: WorkflowEvent[]; next_before: string | null };

const LABELS: Record<string, string> = {
  "workflow.created": "Run reserved",
  "workflow.updated": "Run status updated",
  "workflow.cancelled": "Run cancelled",
  "stage.updated": "Stage updated",
  "portfolio.snapshot_saved": "Portfolio snapshot saved",
  "portfolio.snapshot_unavailable": "Portfolio snapshot unavailable",
  "fresh_scan.requested": "Fresh Scan requested",
  "fresh_scan.wakeup_queued": "Fresh Scan email queued",
  "fresh_scan.accepted": "Fresh Scan accepted",
  "screeners.dispatched": "Screeners selected",
  "screeners.price_retry": "US daily-price retry queued",
  "screener.started": "Screener attempt started",
  "screener.finished": "Screener attempt finished",
  "merge.saved": "Merged contenders saved",
  "parameters.requested": "Parameter CSV requested",
  "parameters.wakeup_queued": "Parameter CSV email queued",
  "parameters.capture_saved": "CSV received for input recovery",
  "parameters.recovery_started": "Stage 3 input recovery started",
  "parameters.recovery_retry": "Stage 3 input recovery retry queued",
  "parameters.recovery_finished": "Stage 3 input recovery finished",
  "parameters.saved_recheck_requested": "Saved rule score recheck requested",
  "parameters.saved_recheck_finished": "Saved rule score recheck finished",
  "parameters.accepted": "Parameter CSV accepted",
  "scorecard.attempt_created": "Scorecard attempt created",
  "scorecard.finished": "Scorecard finished",
  "evidence.saved": "Research evidence saved",
  "recovery.created": "Recovery created",
  "actionables.saved": "Actionables revision saved",
  "provider.started": "Provider call started",
  "provider.finished": "Provider call finished",
  "browser.retry": "Browser retry scheduled",
  "browser.basket": "Basket preview observed",
  "browser.actionables": "Actionables displayed",
};

const displayTime = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium", timeStyle: "medium", timeZone: "Asia/Kolkata",
});

export function WorkflowEventLog({ portfolio, sequence, active }: {
  portfolio: "india" | "indmoney_us"; sequence: number; active: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<WorkflowEvent[]>([]);
  const [before, setBefore] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [request, setRequest] = useState<{ before: string | null }>({ before: null });
  const endpoint = URLs.runs.autoRebalanceHistoryDetail(portfolio, sequence) + "/events";

  useEffect(() => {
    if (!open) return;
    let disposed = false;
    let loading = false;
    async function load(cursor: string | null) {
      if (disposed || loading) return;
      loading = true;
      setLoading(true);
      try {
        const query = cursor ? "?" + new URLSearchParams({ before: cursor }) : "";
        const page = await apiService.get<EventPage>(endpoint + query);
        if (disposed) return;
        setItems(previous => {
          if (!cursor) return page.items;
          const known = new Set(previous.map(item => item.source + ":" + item.id));
          return previous.concat(page.items.filter(item => !known.has(item.source + ":" + item.id)));
        });
        setBefore(page.next_before);
        setError(null);
      } catch {
        if (!disposed) setError("The event log could not be loaded. The saved stage timeline is available below.");
      } finally {
        loading = false;
        if (!disposed) setLoading(false);
      }
    }
    const first = window.setTimeout(() => void load(request.before), 0);
    const refresh = active && !request.before ? window.setInterval(() => {
      if (document.visibilityState === "visible") void load(null);
    }, 15_000) : null;
    return () => {
      disposed = true;
      window.clearTimeout(first);
      if (refresh !== null) window.clearInterval(refresh);
    };
  }, [active, endpoint, open, request]);

  return (
    <details className="rounded-xl border bg-white p-4" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-semibold">Workflow event log</summary>
      <p className="my-3 text-sm text-slate-600">Saved workflow actions and provider calls, newest first. Times are in IST. Earlier runs may have only the stage timeline and provider diagnostics.</p>
      <Button variant="outline" disabled={loading} onClick={() => setRequest({ before: null })}>Refresh events</Button>
      {loading && <p className="my-2 text-sm" role="status">Loading events…</p>}
      {error && <p className="my-2 text-sm text-rose-700" role="alert">{error}</p>}
      {!loading && !error && items.length === 0 && <p className="my-3 text-sm">No events are recorded for this workflow yet.</p>}
      {items.length > 0 && <ol className="mt-3 divide-y divide-slate-100">
        {items.map(item => {
          const date = parseApiTimestamp(item.occurred_at);
          const title = item.type === "actionables.saved" && item.details.provisional
            ? "Provisional Actionables saved" : LABELS[item.type] ?? item.type;
          return <li className="py-3 text-sm" key={item.source + ":" + item.id}>
            <div className="flex flex-wrap gap-x-3 gap-y-1">
              <time className="tabular-nums text-slate-600" dateTime={item.occurred_at}>
                {date ? displayTime.format(date) : "Time unavailable"}
              </time>
              <strong>{title}</strong>
              {item.stage && <span>{item.stage}</span>}
              {typeof item.details.status === "string" && <span>{item.details.status}</span>}
            </div>
            <details className="mt-1">
              <summary className="cursor-pointer text-slate-600">Event details</summary>
              <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words text-xs">{JSON.stringify(item.details, null, 2)}</pre>
            </details>
          </li>;
        })}
      </ol>}
      {before && <Button variant="outline" className="mt-3" disabled={loading} onClick={() => setRequest({ before })}>Load older events</Button>}
    </details>
  );
}
