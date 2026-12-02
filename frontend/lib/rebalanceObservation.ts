import { URLs } from "@/lib/urls";
import type { apiService } from "@/services/api";
import type { AutoRebalancePortfolioKey } from "@/types/api";

export type ObservationStatus = "queued" | "processing" | "completed" | "partial" | "failed" | "cancelled" | "reconciliation";
export type ObservationClient = Pick<typeof apiService, "get" | "post">;

export type RebalanceObservation = {
  id: number;
  baseline_id: number;
  status: ObservationStatus;
  job_id: number;
  max_cost_inr: number;
  reserved_inr: number;
  scored: number | null;
  expected: number;
  model: string;
  rows: { listing: string; score: number | null; coverage: string; action: string | null }[];
};

export type RebalanceObservationState = {
  enabled: boolean;
  can_start: boolean;
  reason: string | null;
  model: string;
  minimum_cap_inr: number | null;
  maximum_cap_inr: number | null;
  recommended_cap_inr: number | null;
  observation: RebalanceObservation | null;
};

export function observationIsPending(status: ObservationStatus | undefined) {
  return status === "queued" || status === "processing";
}

export function parseObservationCap(value: string, minimum: number | null, maximum: number | null) {
  const text = value.trim();
  if (minimum == null || maximum == null || !Number.isFinite(minimum) || !Number.isFinite(maximum) ||
      !/^(?:\d+(?:\.\d{1,2})?|\.\d{1,2})$/.test(text)) return null;
  const cap = Number(text);
  return cap >= Math.max(0.01, minimum) && cap <= Math.min(1_000, maximum) ? cap : null;
}

export function rebalanceObservationApi(client: ObservationClient, portfolio: AutoRebalancePortfolioKey, baselineId: number) {
  const path = `${URLs.runs.list()}/scorecards/${portfolio}/attempts/${baselineId}/rebalance-observation`;
  return {
    read: (signal?: AbortSignal) => client.get<RebalanceObservationState>(path, { signal, timeoutMs: 22_000 }),
    start: (maxCostInr: number, signal?: AbortSignal) => client.post<RebalanceObservationState>(
      path, { max_cost_inr: maxCostInr }, { signal, timeoutMs: 62_000 },
    ),
  };
}
