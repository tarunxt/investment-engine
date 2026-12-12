import { useEffect, useRef, useState } from "react";

import { initialReadyBuys, parkedPilotBuy, restrictPilotDefaults, type BasketPilotRow } from "@/lib/basketSelectionPilot";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";

type PilotRequest = {
  owner: number | null | undefined;
  market: "india" | "indmoney_us";
  open: boolean;
  sequence?: number;
  finalId?: number;
  readyToInitialize: boolean;
  rows: readonly BasketPilotRow[];
};

type Scope = { owner: number; market: PilotRequest["market"]; sequence: number; finalId: number };

function positiveInteger(value: number | null | undefined): value is number {
  return value != null && Number.isSafeInteger(value) && value > 0;
}

function path({ market, sequence, finalId }: Scope) {
  return `${URLs.runs.list()}/scorecards/${market}/basket-selection-pilot/${sequence}/${finalId}`;
}

export function useBasketSelectionPilot({ owner, market, open, sequence, finalId, readyToInitialize, rows }: PilotRequest) {
  const scope = open && positiveInteger(owner) && positiveInteger(sequence) && positiveInteger(finalId)
    ? { owner, market, sequence, finalId } satisfies Scope : null;
  const key = scope ? `${scope.owner}:${scope.market}:${scope.sequence}:${scope.finalId}` : null;
  const url = scope ? path(scope) : null;
  const [policy, setPolicy] = useState<{ key: string; enabled: boolean } | null>(null);
  const [frozen, setFrozen] = useState<{ key: string; ready: ReadonlySet<string> } | null>(null);
  const [failure, setFailure] = useState<{ key: string; message: string } | null>(null);
  const lifecycle = useRef<AbortController | null>(null);
  const pendingOverrides = useRef(new Set<string>());

  useEffect(() => {
    if (key === null || url === null) return;
    const controller = new AbortController();
    lifecycle.current = controller;
    pendingOverrides.current.clear();
    apiService.get<{ enabled: boolean; version: string | null }>(url, { signal: controller.signal, timeoutMs: 6_000 })
      .then(value => {
        if (!controller.signal.aborted) setPolicy({ key, enabled: value.enabled === true && value.version === "og-reviewed-buy-v1" });
      })
      .catch(() => {
        if (!controller.signal.aborted) setPolicy({ key, enabled: false });
      });
    return () => {
      controller.abort();
      if (lifecycle.current === controller) lifecycle.current = null;
    };
  }, [key, url]);

  const policyForPreview = key !== null && policy?.key === key ? policy : null;
  const active = policyForPreview?.enabled === true;
  if (key !== null && active && readyToInitialize && frozen?.key !== key) {
    setFrozen({ key, ready: initialReadyBuys(rows) });
  }

  const initiallyReady = key !== null && active && frozen?.key === key ? frozen.ready : null;
  const byId = new Map(rows.map(row => [row.id, row]));
  const isParked = (id: string) => parkedPilotBuy(byId.get(id), initiallyReady);
  const restrictDefaults = (ids: readonly string[]) => restrictPilotDefaults(ids, byId, initiallyReady);
  const confirmOverride = async (id: string, reviewLabel: string) => {
    const row = byId.get(id);
    const controller = lifecycle.current;
    if (!key || !url || !row || !isParked(id) || !controller || controller.signal.aborted) return false;
    const pendingKey = `${key}:${id}`;
    if (pendingOverrides.current.has(pendingKey)) return false;
    if (!window.confirm(`${row.listing}: ${reviewLabel}\n\nSelect this buy for basket review? Broker checks still apply.`)) return false;
    pendingOverrides.current.add(pendingKey);
    setFailure(null);
    try {
      const audit = await apiService.post<{ recorded: boolean }>(`${url}/override`, {
        observation_id: crypto.randomUUID(), listing: row.listing,
      }, { signal: controller.signal, timeoutMs: 9_000 });
      if (controller.signal.aborted) return false;
      if (audit.recorded !== true) throw new Error("Buy review audit is unavailable");
      return true;
    } catch {
      if (!controller.signal.aborted) setFailure({ key, message: "Could not record this buy review. Reopen the basket or try the row again." });
      return false;
    } finally {
      pendingOverrides.current.delete(pendingKey);
    }
  };

  return {
    active,
    pending: key !== null && (policyForPreview === null || (active && initiallyReady === null)),
    error: failure?.key === key ? failure.message : null,
    isParked,
    restrictDefaults,
    confirmOverride,
  };
}
