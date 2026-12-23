import type { AutoRebalanceRunMetadata, ProviderModelTarget, WorkflowSpendLimit } from "@/types/api";
import type { CardKey, CardPolicy } from "./independentScorecards";
import type { WorkflowStageKey } from "@/components/shared/WorkflowStageTile";

export interface IndiaWorkflowCheckpoint {
  owner: number;
  metadata: AutoRebalanceRunMetadata;
  reservationStartedAt?: string;
  boardVersion: number;
  stages: WorkflowStageKey[];
  screens: string[];
  custom: string[];
  merge: boolean;
  waitForParameters?: boolean;
  selectedInputs: string[];
  revision?: number;
  publishedRevision?: number;
  scoringRevision?: number;
  policy?: CardPolicy;
  targets: Partial<Record<WorkflowStageKey, ProviderModelTarget[]>>;
  modelErrors: Partial<Record<CardKey, string>>;
  swingPrompt: string;
  analysisOnly: boolean;
  budget?: WorkflowSpendLimit;
  pairPlanningBudget?: number;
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

// US only persists native rule-only workflows. Resuming a plan that could
// invoke brokerage sync, paid LLMs, merge, scorecards or actionables is forbidden.
const usKey = (owner: number) => "credx:indmoney-us:rule-coordinator:v1:" + owner;
const nativeUsRuleScans = new Set(["trend-pullback", "tight-base", "base-reclaim"]);

export function isUsRuleOnlyPlan(stages: readonly WorkflowStageKey[], screens: readonly string[],
                               custom: readonly string[], merge: boolean, waitForParameters?: boolean) {
  return stages.length === 0 && custom.length === 0 && !merge && !waitForParameters &&
    screens.length > 0 && screens.every(id => nativeUsRuleScans.has(id));
}

export function readUsRuleCheckpoint(owner: number): IndiaWorkflowCheckpoint | null {
  if (typeof sessionStorage === "undefined") return null;
  const value = sessionStorage.getItem(usKey(owner));
  if (!value) return null;
  try {
    const plan = JSON.parse(value) as IndiaWorkflowCheckpoint;
    return plan.owner === owner && plan.metadata?.auto_rebalance_portfolio === "indmoney_us" &&
      Number.isSafeInteger(plan.metadata.auto_rebalance_sequence) && plan.metadata.auto_rebalance_sequence > 0 &&
      isUsRuleOnlyPlan(plan.stages, plan.screens, plan.custom, plan.merge, plan.waitForParameters) ? plan : null;
  } catch {
    return null;
  }
}
export function saveUsRuleCheckpoint(plan: IndiaWorkflowCheckpoint) {
  if (plan.metadata.auto_rebalance_portfolio !== "indmoney_us" ||
      !isUsRuleOnlyPlan(plan.stages, plan.screens, plan.custom, plan.merge, plan.waitForParameters))
    throw new Error("Only rule-only INDmoney workflows are resumable.");
  sessionStorage.setItem(usKey(plan.owner), JSON.stringify(plan));
}
export function clearUsRuleCheckpoint(plan: IndiaWorkflowCheckpoint) {
  if (readUsRuleCheckpoint(plan.owner)?.metadata.auto_rebalance_sequence === plan.metadata.auto_rebalance_sequence)
    sessionStorage.removeItem(usKey(plan.owner));
}

// The browser releases the lock when its document exits, including on refresh.
function claimCoordinator(name: string): Promise<(() => void) | null> {
  return new Promise<(() => void) | null>(resolve => {
    void navigator.locks.request(name, {ifAvailable: true}, lock => {
      if (!lock) { resolve(null); return; }
      return new Promise<void>(release => resolve(release));
    }).catch(() => resolve(null));
  }).catch(() => null);
}

export function claimIndiaCoordinator(owner: number): Promise<(() => void) | null> {
  return navigator.locks ? claimCoordinator(key(owner)) : Promise.resolve(null);
}

export function claimIndmoneyCoordinator(owner: number): Promise<(() => void) | null> {
  // Older browsers retain the in-tab guard and saved-workflow check.
  return navigator.locks ? claimCoordinator("credx:indmoney-us:coordinator:v1:" + owner) : Promise.resolve(() => {});
}
