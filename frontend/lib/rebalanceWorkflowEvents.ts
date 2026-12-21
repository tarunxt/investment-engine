import { apiService } from "@/services/api";
import { URLs } from "@/lib/urls";
import { isCurrentWorkflowOwner, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";

type Counts = {
  revision_id?: number;
  final_id?: number;
  listings?: number;
  drafts?: number;
  pending?: number;
};

type Observation =
  | ({ kind: "basket"; stage: "basket"; status: "waiting" | "provisional" | "ready" | "failed" | "identity_mismatch" } & Counts)
  | ({ kind: "actionables"; stage: "actionables"; status: "provisional" | "ready" } & Counts)
  | { kind: "retry"; stage: "screeners" | "swing" | "parameters" | "scorecards";
      operation: "screener_dispatch" | "screener_results" | "swing_dispatch" | "parameters_request" |
        "parameters_readiness" | "scorecard_dispatch" | "scorecard_result"; attempt: number; delay_ms: number };

export function recordWorkflowObservation(
  owner: WorkflowOwner | null, portfolio: "india" | "indmoney_us", sequence: number,
  details: Observation,
) {
  if (!isCurrentWorkflowOwner(owner)) return;
  void apiService.post<void>(URLs.runs.autoRebalanceHistoryDetail(portfolio, sequence) + "/events", {
    observation_id: crypto.randomUUID(), ...details,
  }, { expectNoContent: true }).catch(() => {
    console.warn("Workflow observation was not confirmed", portfolio, sequence, details.kind);
  });
}

export type WorkflowRetryObservation = Extract<Observation, { kind: "retry" }>;
