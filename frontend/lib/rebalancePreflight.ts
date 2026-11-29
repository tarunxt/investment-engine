import type { ProviderInfo, ProviderModelTarget } from "@/types/api";

export type PreflightCheck = { label: string; run: () => Promise<unknown> };

export function parseWorkflowSpendLimit(input: string): number | undefined {
  const value = input.trim();
  if (value === "") return undefined;
  if (!/^\d+(?:\.\d{1,2})?$/.test(value) || Number(value) > 100000) {
    throw new Error("Enter a run spending limit from ₹0 to ₹100,000 with up to two decimal places.");
  }
  return Number(value);
}

/** Read-only checks collect every independent failure before any stage is launched. */
export async function collectPreflightErrors(checks: PreflightCheck[]): Promise<string[]> {
  const results = await Promise.allSettled(checks.map(check => Promise.resolve().then(check.run)));
  return results.flatMap((result, index) => result.status === "rejected"
    ? [`${checks[index].label} — ${result.reason instanceof Error ? result.reason.message : String(result.reason)}`]
    : []);
}

export function checkSwingRequestBudget(providers: ProviderInfo[], targets: ProviderModelTarget[], limitInr: number) {
  const cap = Math.round(limitInr * 100);
  const ceilings = new Map<string, number>(providers.filter(p => p.configured).flatMap(p =>
    Object.entries(p.model_request_ceiling_paise ?? {}).filter(([, n]) => Number.isSafeInteger(n) && n >= 0)
      .map(([model, n]) => [`${p.name}/${model}`, n] as const)));
  const selected = targets.map(t => `${t.provider}/${t.model}`);
  const missing = [...new Set(selected.filter(key => !ceilings.has(key)))];
  const required = selected.reduce((sum, key) => sum + (ceilings.get(key) ?? 0), 0);
  if (!missing.length && required <= cap) return;
  const reason = missing.length
    ? `No verified first-request price ceiling for ${missing.join(", ")}.`
    : `The ${selected.length} selected first requests need ₹${(required / 100).toFixed(2)} in reservations.`;
  const options = [...ceilings].filter(([, n]) => n <= cap).map(([key]) => key);
  const action = options.length
    ? `Review the Swing Scan LLM selection. Models within the cap for one request: ${options.join(", ")}.`
    : `No configured model has a verified first request within this cap. Configure a verified account price or run selected stages using a saved Stage 2 revision.`;
  throw new Error(`Swing Scan (₹${limitInr} cap): ${reason} ${action}`);
}
