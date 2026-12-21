import { apiService, APIError, InvalidAPIResponseError, RequestTimeoutError, NetworkError } from "@/services/api";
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
  const observationId = crypto.randomUUID();
  void apiService.post<unknown>(URLs.runs.autoRebalanceHistoryDetail(portfolio, sequence) + "/events?receipt=true", {
    observation_id: observationId, ...details,
  }, {
    validate: (value) => {
      if (!value || typeof value !== "object") return false;
      const receipt = value as Record<string, unknown>;
      return receipt.saved === true && receipt.observation_id === observationId &&
        receipt.portfolio === portfolio && receipt.sequence === sequence;
    },
  }).catch((error: unknown) => {
    // A failure can occur after commit. Keep it observable without logging
    // payloads, credentials, raw server errors, or replaying the mutation.
    const reason = error instanceof APIError ? `http_${error.status}` :
      error instanceof InvalidAPIResponseError ? "invalid_receipt" :
      error instanceof RequestTimeoutError ? "timeout" :
      error instanceof NetworkError ? "network" : "unexpected";
    console.warn("Workflow observation was not confirmed", portfolio, sequence, details.kind, reason);
  });
}

export type WorkflowRetryObservation = Extract<Observation, { kind: "retry" }>;
