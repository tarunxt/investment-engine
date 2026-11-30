import type { AutoRebalanceRunMetadata, ProviderModelTarget, WorkflowSpendLimit } from "@/types/api";
import type { CardKey, CardPolicy } from "./independentScorecards";
import type { WorkflowStageKey } from "@/components/shared/WorkflowStageTile";

export interface IndiaWorkflowCheckpoint {
  owner: number;
  metadata: AutoRebalanceRunMetadata;
  boardVersion: number;
  stages: WorkflowStageKey[];
  screens: string[];
  custom: string[];
  merge: boolean;
  selectedInputs: string[];
  revision?: number;
  publishedRevision?: number;
  policy?: CardPolicy;
  targets: Partial<Record<WorkflowStageKey, ProviderModelTarget[]>>;
  modelErrors: Partial<Record<CardKey, string>>;
  swingPrompt: string;
  analysisOnly: boolean;
  budget?: WorkflowSpendLimit;
  syncBaseline?: string | null;
  snapshot?: { captured_at: string; holdings_count: number; id?: number };
  swingRunId?: number;
}

const key = (owner: number) => "credx:india:coordinator:v1:" + owner;

export function readIndiaCheckpoint(owner: number): IndiaWorkflowCheckpoint | null {
  const value = sessionStorage.getItem(key(owner));
  if (!value) return null;
  const plan = JSON.parse(value) as IndiaWorkflowCheckpoint;
  if (plan.owner !== owner || plan.metadata?.auto_rebalance_portfolio !== "india" ||
      !Number.isSafeInteger(plan.metadata.auto_rebalance_sequence) || plan.metadata.auto_rebalance_sequence < 1)
    throw new Error("The saved Zerodha workflow identity could not be verified.");
  return plan;
}

export function saveIndiaCheckpoint(plan: IndiaWorkflowCheckpoint) {
  sessionStorage.setItem(key(plan.owner), JSON.stringify(plan));
}

export function clearIndiaCheckpoint(plan: IndiaWorkflowCheckpoint) {
  if (readIndiaCheckpoint(plan.owner)?.metadata.auto_rebalance_sequence === plan.metadata.auto_rebalance_sequence)
    sessionStorage.removeItem(key(plan.owner));
}

// The browser releases the lock when its document exits, including on refresh.
export async function claimIndiaCoordinator(owner: number): Promise<(() => void) | null> {
  if (!navigator.locks) return null;
  return new Promise(resolve => {
    void navigator.locks.request(key(owner), {ifAvailable: true}, lock => {
      if (!lock) { resolve(null); return; }
      return new Promise<void>(release => resolve(release));
    }).catch(() => resolve(null));
  });
}
