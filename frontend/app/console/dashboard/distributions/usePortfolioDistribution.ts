"use client";

import { useEffect, useRef, useState } from "react";
import { URLs } from "@/lib/urls";
import { apiService, APIError } from "@/services/api";
import { evidencePollInterval, evidenceRefreshInterval, type Market, type Snapshot } from "./model";

type DistributionState = {
  data?: Snapshot;
  failed: boolean;
  orderBasis?: { at: string | null; refresh: number };
};

/** Keep dated evidence only for the exact same broker capture, never a new position revision. */
export function mergeSavedDistribution(previous: Snapshot | undefined, incoming: Snapshot): Snapshot {
  if (!previous?.snapshot || previous.market !== incoming.market ||
    previous.snapshot !== incoming.snapshot || previous.at !== incoming.at) return incoming;
  const saved = new Map(previous.rows?.map(row => [row.listing, row]));
  const retainFacts = incoming.evidence_state !== "ready";
  const retainActions = incoming.action_state !== "ready";
  const retainBfs = incoming.bfs_state !== "ready";
  const retainHistory = incoming.history_state !== "ready" && !incoming.history?.length;
  return {
    ...incoming,
    enriched_at: retainFacts ? incoming.enriched_at ?? previous.enriched_at : incoming.enriched_at,
    rows: incoming.rows?.map(row => {
      const prior = saved.get(row.listing);
      return prior ? {
        ...row,
        facts: retainFacts ? { ...prior.facts, ...row.facts } : row.facts,
        signal: retainActions ? row.signal ?? prior.signal : row.signal,
        bfs_signal: retainBfs ? row.bfs_signal ?? prior.bfs_signal : row.bfs_signal,
      } : row;
    }),
    history: retainHistory ? previous.history : incoming.history,
    fx_history: retainHistory ? previous.fx_history : incoming.fx_history,
  };
}

/** Independent cached reads for both portfolio screens. Heavy work is deduplicated on the server. */
export function usePortfolioDistribution(market: Market, enabled: boolean, refresh: number, revision: string | number | null) {
  const [state, setState] = useState<DistributionState>({ failed: false });
  const lastRead = useRef<{ market: Market; refresh: number } | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const minimumCapture = typeof revision === "string" ? Date.parse(revision) : -Infinity;
    let timer: ReturnType<typeof setTimeout> | undefined;
    function schedule(delay: number, savedOnly: boolean, attempt = 0) {
      timer = setTimeout(() => void read(savedOnly, attempt), delay);
    }
    async function read(savedOnly: boolean, attempt = 0) {
      try {
        const data = await apiService.get<Snapshot>(URLs.dashboard.distributions(market, savedOnly), {
          cache: "no-store", signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (Number.isFinite(minimumCapture) && !(Date.parse(data.at ?? "") >= minimumCapture)) {
          setState(previous => ({ ...previous, failed: true }));
          schedule(evidencePollInterval, false);
          return;
        }
        setState(previous => {
          // A successful empty response is authoritative; keep last-known
          // data only on a transport failure, never on a confirmed deletion.
          return {
            data: mergeSavedDistribution(previous.data, data), failed: false,
            orderBasis: savedOnly && previous.orderBasis?.refresh === refresh
              ? previous.orderBasis : { at: data.at ?? null, refresh },
          };
        });
        if (data.snapshot) {
          const pending = data.evidence_state === "pending" || data.details_state === "pending";
          const unavailable = data.evidence_state === "unavailable" || data.details_state === "unavailable";
          schedule(pending ? evidencePollInterval : unavailable ? 30_000 : evidenceRefreshInterval, pending);
        } else schedule(evidenceRefreshInterval, false);
      } catch (error) {
        if (controller.signal.aborted) return;
        const transient = !(error instanceof APIError) || error.status >= 500 || error.status === 429;
        setState(previous => transient ? { ...previous, failed: true } : { failed: true });
        if (transient) schedule(attempt < 2 ? 3_000 * 2 ** attempt : 30_000, false, attempt + 1);
      }
    }
    // Only a first visible read or explicit refresh immediately admits provider
    // work. Automatic capture notifications read the saved revision first;
    // post-commit warming and later bounded retries handle cache misses.
    const savedFirst = lastRead.current?.market === market && lastRead.current.refresh === refresh;
    lastRead.current = { market, refresh };
    void read(savedFirst);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [enabled, market, refresh, revision]);
  return state.data && state.data.market !== market ? { failed: false } : state;
}
