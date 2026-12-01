"use client";

import { useEffect, useState } from "react";
import { Pause, Play, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { AutoRebalanceHistoryItemResponse, AutoRebalancePortfolioKey } from "@/types/api";
import type { apiService } from "@/services/api";

const activeStates = new Set(["pending", "scheduled", "queued", "running", "processing"]);
export const activeExecution = (status: string) => activeStates.has(status.toLowerCase());
export const workflowControlKey = (owner: number, sequence: number, portfolio: AutoRebalancePortfolioKey = "india") =>
  `credx:${portfolio === "india" ? "zerodha" : "indmoney-us"}:workflow-control:${owner}:${sequence}`;

export function SavedWorkflowControls({ owner, workflow, client, refresh, onKill, onPause, onStopped }: {
  owner: number;
  workflow: Pick<AutoRebalanceHistoryItemResponse, "sequence" | "portfolio">;
  onKill?: () => void;
  onPause?: (paused: boolean) => void;
  onStopped?: () => void;
  client: Pick<typeof apiService, "cancelAutoRebalanceWorkflow">;
  refresh: () => Promise<void>;
}) {
  const key = workflowControlKey(owner, workflow.sequence, workflow.portfolio);
  const [paused, setPaused] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const sync = () => setPaused(window.localStorage.getItem(key) === "pause");
    sync();
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [key]);

  async function kill() {
    setBusy(true);
    setError("");
    try {
      onKill?.();
      // Signal other coordinators even if a stage handoff has no visible workers.
      try { window.localStorage.setItem(key, "kill"); } catch { /* Server cancellation remains available. */ }
      const result = await client.cancelAutoRebalanceWorkflow(workflow.portfolio, workflow.sequence);
      if (result.status === "cancelled") onStopped?.();
      await refresh();
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Could not confirm cancellation.");
    } finally { setBusy(false); }
  }

  return <div className="flex flex-wrap items-center gap-2">
    <Button type="button" disabled={busy} className="rounded-full bg-orange-600 text-white"
      onClick={() => { window.localStorage.setItem(key, paused ? "resume" : "pause"); setPaused(!paused); onPause?.(!paused); }}>
      {paused ? <Play/> : <Pause/>}{paused ? "Resume" : "Pause"}
    </Button>
    <Button type="button" disabled={busy} className="rounded-full bg-red-600 text-white" onClick={() => void kill()}>
      <X/>{busy ? "Stopping…" : "Kill"}
    </Button>
    {paused && <p role="status" className="w-full text-xs">Pause requested at the next stage boundary.</p>}
    {error && <p role="alert" className="w-full text-xs text-red-700">{error}</p>}
  </div>;
}
