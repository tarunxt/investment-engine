import { useCallback, useEffect, useState } from "react";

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
  severity?: "info" | "warning" | "error";
  details: Record<string, unknown>;
};

type EventPage = { workflow_id?: number; items: WorkflowEvent[]; next_before: string | null };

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
  "chart.recovery_checked": "India chart recovery checked",
  "chart.us_recovery_checked": "US chart recovery checked",
  "chart.archive_file_checked": "Exchange archive file checked",
  "chart.listing_coverage": "Listing-level coverage batch",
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
  "threat.requested": "Native Threat request saved",
  "threat.claimed": "Native Threat attempt claimed",
  "threat.research_checkpoint": "Native research checkpoint saved",
  "threat.evidence_checkpoint": "Primary evidence checkpoint saved",
  "threat.publication_ready": "Threat publication ready",
  "threat.published": "Threat assessment receipt saved",
  "notification.queued": "Notification outbox queued",
  "notification.delivery": "Notification delivery receipt",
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
  const [search, setSearch] = useState("");
  const [stage, setStage] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [severityFilter, setSeverityFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [errorCode, setErrorCode] = useState("");
  const [retryOnly, setRetryOnly] = useState(false);
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [request, setRequest] = useState<{ before: string | null; search?: string; stage?: string; source?: string;
    severity?: string; provider?: string; errorCode?: string; retry?: boolean; since?: string; until?: string }>({ before: null });
  const filterParams = useCallback((params: URLSearchParams) => {
    if (request.search) params.set("search", request.search);
    if (request.stage) params.set("stage", request.stage);
    if (request.source) params.set("source_filter", request.source);
    if (request.severity) params.set("severity_filter", request.severity);
    if (request.provider) params.set("provider_filter", request.provider);
    if (request.errorCode) params.set("error_code", request.errorCode);
    if (request.retry) params.set("retry_only", "true");
    if (request.since) params.set("since", request.since);
    if (request.until) params.set("until", request.until);
  }, [request]);
  const [workflowId, setWorkflowId] = useState<number | null>(null);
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
        const params = new URLSearchParams();
        if (cursor) params.set("before", cursor);
        filterParams(params);
        const page = await apiService.get<EventPage>(endpoint + "?" + params);
        if (disposed) return;
        setItems(previous => {
          if (!cursor) return page.items;
          const known = new Set(previous.map(item => item.source + ":" + item.id));
          return previous.concat(page.items.filter(item => !known.has(item.source + ":" + item.id)));
        });
        setBefore(page.next_before);
        setWorkflowId(page.workflow_id ?? null);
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
  }, [active, endpoint, open, request, filterParams]);

  async function exportPage() {
    try {
      const params = new URLSearchParams({ sanitized: "true", limit: "100" });
      filterParams(params);
      const page = await apiService.get<EventPage & { sanitized?: boolean }>(endpoint + "?" + params);
      if (!page.sanitized) throw new Error("Sanitized export unavailable");
      const href = URL.createObjectURL(new Blob([JSON.stringify(page, null, 2)], { type: "application/json" }));
      const anchor = document.createElement("a");
      anchor.href = href; anchor.download = `credx-${portfolio}-run-${sequence}-sanitized.json`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(href), 1000);
    } catch {
      setError("Sanitized export could not be generated.");
    }
  }

  return (
    <details className="rounded-xl border bg-white p-4" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-semibold">Run Logs</summary>
      <p className="my-3 text-sm text-slate-600">Saved workflow actions and provider calls, newest first. Run #{sequence}{workflowId !== null && ` · Workflow ID ${workflowId}`}. Earlier runs may have incomplete logs.</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
        event.preventDefault();
        setRequest({ before: null, search: search.trim(), stage: stage.trim(), source: sourceFilter,
          severity: severityFilter, provider: providerFilter.trim(), errorCode: errorCode.trim(), retry: retryOnly,
          since: since ? since + ":00+05:30" : "", until: until ? until + ":00+05:30" : "" });
      }}>
        <label className="flex flex-col gap-1 text-xs">Search events
          <input className="rounded border p-2 text-sm" value={search} maxLength={100} onChange={e => setSearch(e.target.value)}
            placeholder="Listing, provider, error or attempt" />
        </label>
        <label className="flex flex-col gap-1 text-xs">Stage / task
          <input className="rounded border p-2 text-sm" value={stage} maxLength={48} onChange={e => setStage(e.target.value)}
            placeholder="e.g. trend-pullback" />
        </label>
        <label className="flex flex-col gap-1 text-xs">Source
          <select className="rounded border p-2 text-sm" value={sourceFilter} onChange={e => setSourceFilter(e.target.value)}>
            <option value="">All</option><option value="workflow">Workflow</option><option value="provider">Provider</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs">Severity
          <select className="rounded border p-2 text-sm" value={severityFilter} onChange={e => setSeverityFilter(e.target.value)}>
            <option value="">All</option><option value="error">Error</option><option value="warning">Warning</option><option value="info">Info</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs">Provider
          <input className="rounded border p-2 text-sm" value={providerFilter} maxLength={64} onChange={e => setProviderFilter(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-xs">Error code / HTTP status
          <input className="rounded border p-2 text-sm" value={errorCode} maxLength={64} onChange={e => setErrorCode(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-xs">From (IST)
          <input type="datetime-local" className="rounded border p-2 text-sm" value={since} onChange={e => setSince(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-xs">To (IST)
          <input type="datetime-local" className="rounded border p-2 text-sm" value={until} onChange={e => setUntil(e.target.value)} />
        </label>
        <label className="flex items-center gap-1 p-2 text-xs">
          <input type="checkbox" checked={retryOnly} onChange={e => setRetryOnly(e.target.checked)} /> Retries only
        </label>
        <Button variant="outline" type="submit" disabled={loading}>Search</Button>
        <Button variant="outline" type="button" disabled={loading} onClick={() => setRequest(previous => ({ ...previous, before: null }))}>Refresh events</Button>
      </form>
      <Button variant="outline" className="mt-2" disabled={loading} onClick={() => void exportPage()}>Export up to 100 matching events (sanitized)</Button>
      {loading && <p className="my-2 text-sm" role="status">Loading events…</p>}
      {error && <p className="my-2 text-sm text-rose-700" role="alert">{error}</p>}
      {!loading && !error && items.length === 0 && <p className="my-3 text-sm">No matching events in this page. Use the older-events control if more results are available.</p>}
      {items.length > 0 && <p className="mt-2 text-xs text-slate-600" role="status">
        Loaded {items.length} events · {items.filter(item => item.severity === "error").length} errors · {items.filter(item => item.severity === "warning").length} warnings
      </p>}
      {items.length > 0 && <ol className="mt-3 divide-y divide-slate-100">
        {items.map(item => {
          const date = parseApiTimestamp(item.occurred_at);
          const title = item.type === "actionables.saved" && item.details.provisional
            ? "Provisional Actionables saved" : LABELS[item.type] ?? item.type;
          return <li className="py-3 text-sm" key={item.source + ":" + item.id}>
            <div className="flex flex-wrap gap-x-3 gap-y-1">
              <time className="tabular-nums text-slate-600" dateTime={item.occurred_at}>
                {date ? displayTime.format(date) + " IST" : "Time unavailable"}
              </time>
              {date && <span className="text-xs text-slate-500">{date.toISOString()} UTC</span>}
              <strong>{title}</strong>
              {item.stage && <span>{item.stage}</span>}
              {item.severity && <span className={item.severity === "error" ? "text-rose-700" : item.severity === "warning" ? "text-amber-700" : "text-slate-600"}>{item.severity}</span>}
              {typeof item.details.status === "string" && <span>{item.details.status}</span>}
            </div>
            {item.details.details_limited === true && <p className="text-xs text-slate-500">Bounded diagnostic projection; original saved revision remains authoritative.</p>}
            <details className="mt-1">
              <summary className="cursor-pointer text-slate-600">Event details</summary>
              <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words text-xs">{JSON.stringify(item.details, null, 2)}</pre>
            </details>
          </li>;
        })}
      </ol>}
      {before && <Button variant="outline" className="mt-3" disabled={loading} onClick={() => setRequest(previous => ({ ...previous, before }))}>Load older events</Button>}
    </details>
  );
}
