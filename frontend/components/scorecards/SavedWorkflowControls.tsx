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

export function SavedWorkflowControls({ owner, workflow, client, refresh }: {
  owner: number;
  workflow: AutoRebalanceHistoryItemResponse;
  client: Pick<typeof apiService, "getAutoRebalanceHistoryDetail" | "cancelRun" | "cancelJob" | "updateAutoRebalanceStage">;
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
      const run = await client.getAutoRebalanceHistoryDetail(workflow.portfolio, workflow.sequence);
      if (activeExecution(run.status)) {
        window.localStorage.setItem(key, "kill");
        const workers = await Promise.allSettled([
          ...run.runs.filter(item => activeExecution(item.status)).map(item => client.cancelRun(item.id)),
          ...run.standalone_jobs.filter(item => activeExecution(item.status)).map(item => client.cancelJob(item.id)),
        ]);
        const failed = workers.find(result => result.status === "rejected");
        if (failed?.status === "rejected") throw failed.reason;
        for (const row of run.stages.filter(item => activeExecution(item.status))) {
          await client.updateAutoRebalanceStage(workflow.portfolio, run.sequence, row.stage, {
            status: "cancelled", completed_at: new Date().toISOString(),
            error_message: "Auto-rebalance flow was killed by user.",
          });
        }
      }
      await refresh();
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Could not confirm cancellation.");
    } finally { setBusy(false); }
  }

  return <div className="flex flex-wrap items-center gap-2">
    <Button type="button" disabled={busy} className="rounded-full bg-orange-600 text-white"
      onClick={() => { window.localStorage.setItem(key, paused ? "resume" : "pause"); setPaused(!paused); }}>
      {paused ? <Play/> : <Pause/>}{paused ? "Resume" : "Pause"}
    </Button>
    <Button type="button" disabled={busy} className="rounded-full bg-red-600 text-white" onClick={() => void kill()}>
      <X/>{busy ? "Stopping…" : "Kill"}
    </Button>
    {paused && <p role="status" className="w-full text-xs">Pause requested at the next stage boundary.</p>}
    {error && <p role="alert" className="w-full text-xs text-red-700">{error}</p>}
  </div>;
}
