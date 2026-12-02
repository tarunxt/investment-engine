import { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore, type FormEvent } from "react";
import { scorecardButton, Table } from "@/components/scorecards/ScorecardPresentation";
import {
  observationIsPending, parseObservationCap, rebalanceObservationApi,
  type ObservationClient, type ObservationStatus, type RebalanceObservationState,
} from "@/lib/rebalanceObservation";
import { formatRebalanceMoney } from "@/lib/rebalancePresentation";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import {
  captureWorkflowOwner, isCurrentWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner,
} from "@/lib/workflowOwnerLifetime";
import type { AutoRebalancePortfolioKey } from "@/types/api";

const statusLabels: Record<ObservationStatus, string> = {
  queued: "Queued",
  processing: "Running",
  completed: "Completed",
  partial: "Partial result",
  failed: "Failed",
  cancelled: "Cancelled",
  reconciliation: "Needs spend reconciliation",
};
const inr = (value: number | null) => formatRebalanceMoney(value, "INR");

type TrialProps = { client: ObservationClient; portfolio: AutoRebalancePortfolioKey; baselineId: number };

export function RebalanceObservationPanel(props: TrialProps) {
  const [owner] = useState(captureWorkflowOwner);
  const activeOwner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const [open, setOpen] = useState(false);
  if (!owner || owner !== activeOwner) return null;

  return <details className="rounded-lg border border-slate-200 p-3 text-sm"
    onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold">Low-cost model validation</summary>
    {open && <TrialStatus {...props} owner={owner} />}
  </details>;
}

function TrialStatus({ client, portfolio, baselineId, owner }: TrialProps & { owner: WorkflowOwner }) {
  const api = useMemo(() => rebalanceObservationApi(workflowOwnedApi(client, owner), portfolio, baselineId),
    [client, owner, portfolio, baselineId]);
  const fieldId = useId();
  const [version, setVersion] = useState(0);
  const [snapshot, setSnapshot] = useState<{ version: number; data?: RebalanceObservationState; error?: string }>();
  const [capInput, setCapInput] = useState("");
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState("");
  const launch = useRef<AbortController | null>(null);
  const lastKnown = useRef<RebalanceObservationState | undefined>(undefined);

  useEffect(() => () => launch.current?.abort(), []);
  useEffect(() => {
    const request = new AbortController();
    const { signal } = request;
    let failures = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function read() {
      try {
        const next = await api.read(signal);
        if (signal.aborted || !isCurrentWorkflowOwner(owner)) return;
        lastKnown.current = next;
        failures = 0;
        setSnapshot({ version, data: next });
        if (observationIsPending(next.observation?.status)) timer = setTimeout(read, 5_000);
      } catch {
        if (signal.aborted || !isCurrentWorkflowOwner(owner)) return;
        // A status timeout cannot erase a successful launch receipt or table.
        const last = lastKnown.current;
        setSnapshot({ version, data: last, error: "Trial status is temporarily unavailable." });
        if (observationIsPending(last?.observation?.status) && ++failures <= 2) timer = setTimeout(read, 15_000);
      }
    }
    void read();
    return () => { request.abort(); clearTimeout(timer); };
  }, [api, owner, version]);

  const current = snapshot?.version === version ? snapshot : undefined;
  const data = current?.data;
  const trial = data?.observation;
  const cap = parseObservationCap(capInput, data?.minimum_cap_inr ?? null, data?.maximum_cap_inr ?? null);

  async function startTrial(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!data?.can_start || cap == null || launch.current || !isCurrentWorkflowOwner(owner)) return;
    const request = new AbortController();
    launch.current = request;
    setStarting(true);
    setStartError("");
    try {
      const next = await api.start(cap, request.signal);
      if (request.signal.aborted || !isCurrentWorkflowOwner(owner)) return;
      lastKnown.current = next;
      setSnapshot({ version: version + 1, data: next });
      setVersion(version + 1);
    } catch (error) {
      if (request.signal.aborted || !isCurrentWorkflowOwner(owner)) return;
      setStartError(error instanceof Error ? error.message : "Could not confirm the trial request.");
      setVersion(version + 1);
    } finally {
      launch.current = null;
      if (!request.signal.aborted && isCurrentWorkflowOwner(owner)) setStarting(false);
    }
  }

  return <div className="mt-3 space-y-3">
    <p>Compare the lower-cost model with saved output #{baselineId} using the same frozen evidence. Each Stage 2 revision supports one paid trial for research review only.</p>
    {!current && <p role="status">Checking trial availability…</p>}
    {current?.error && <div className="space-y-2">
      <p role="alert">{current.error}</p>
      <button type="button" className={scorecardButton} disabled={starting} onClick={() => setVersion(n => n + 1)}>Refresh trial status</button>
    </div>}
    {startError && !trial && <p role="alert">{startError}</p>}
    {data?.reason && !trial && <p>{data.reason}</p>}
    {trial && <div className="space-y-2">
      <p role="status">{statusLabels[trial.status]} · Trial #{trial.id} · Saved output #{trial.baseline_id}</p>
      <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
        <div><dt>Model</dt><dd>{trial.model}</dd></div>
        <div><dt>Listings scored</dt><dd>{trial.scored ?? "—"} of {trial.expected}</dd></div>
        <div><dt>Authorized cap</dt><dd>{inr(trial.max_cost_inr)}</dd></div>
        <div><dt>Reserved budget</dt><dd>{inr(trial.reserved_inr)}</dd></div>
      </dl>
      <section aria-label="Research trial results" className="space-y-2">
        <h3 className="font-semibold">Trial scores by listing</h3>
        <div className="max-h-96 overflow-auto">
          <Table columns={["Listing", "Score /100", "Coverage", "Research action"]} rows={trial.rows.map(row => ({
            key: row.listing,
            cells: [row.listing, row.score?.toFixed(1) ?? "Unavailable",
              row.coverage === "Partial" ? "Provisional" : row.coverage, row.action ?? "—"],
          }))} empty="No listings were recorded for this trial." />
        </div>
      </section>
      {!current?.error && trial.status === "reconciliation" && <button type="button" className={scorecardButton}
        onClick={() => setVersion(n => n + 1)}>Refresh trial status</button>}
    </div>}
    {data?.enabled && data.can_start && !trial && !current?.error && <form className="space-y-2" onSubmit={startTrial}>
      <p>Trial model {data.model}</p>
      <label htmlFor={fieldId} className="block font-medium">Maximum trial spend (INR)</label>
      <input id={fieldId} type="text" inputMode="decimal" value={capInput} disabled={starting} maxLength={14}
        aria-describedby={fieldId + "-limits"} aria-invalid={capInput.trim() !== "" && cap == null}
        onChange={event => setCapInput(event.currentTarget.value)}
        className="block w-full max-w-xs rounded border border-slate-300 bg-white px-3 py-2" />
      <p id={fieldId + "-limits"}>Enter {inr(data.minimum_cap_inr)} to {inr(data.maximum_cap_inr)} with up to two decimal places.
        {data.recommended_cap_inr != null && ` Suggested cap ${inr(data.recommended_cap_inr)}.`}</p>
      <button type="submit" className={scorecardButton} disabled={starting || cap == null}>
        {starting ? "Starting trial…" : "Start paid trial"}
      </button>
    </form>}
  </div>;
}
