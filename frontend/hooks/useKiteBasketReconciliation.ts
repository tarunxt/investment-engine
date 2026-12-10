"use client";

import { useEffect, useState } from "react";
import { kiteOrderReadNeedsConnection } from "@/lib/basketSubmissionSafety";
import type { ZerodhaBasketReconciliation } from "@/types/api";

export function useKiteBasketReconciliation(tag: string | undefined, enabled: boolean,
  read: (tag: string) => Promise<ZerodhaBasketReconciliation>) {
  const [refresh, setRefresh] = useState(0);
  const [state, setState] = useState<{
    tag: string;
    refresh: number;
    result?: ZerodhaBasketReconciliation;
    error?: string;
  } | null>(null);
  useEffect(() => {
    if (!tag || !enabled) return;
    let closed = false;
    let timer: number | undefined;
    let checks = 0;
    async function check(current: string) {
      let confirmed = false;
      try {
        const result = await read(current);
        if (typeof result.resolved !== "boolean" || !Array.isArray(result.orders)) throw new Error("Incomplete Kite verification response.");
        if (!closed) {
          setState({ tag: current, refresh, result });
          confirmed = result.resolved;
        }
      } catch (error) {
        if (!closed) setState(previous => ({
          tag: current, refresh, result: previous?.tag === current ? previous.result : undefined,
          error: kiteOrderReadNeedsConnection(error)
            ? "Reconnect Zerodha to check the previous basket."
            : "The latest Kite check could not complete.",
        }));
      }
      if (!closed && !confirmed && ++checks < 16) {
        timer = window.setTimeout(() => void check(current), checks < 6 ? 5000 : 20000);
      }
    }
    void check(tag);
    return () => {
      closed = true;
      window.clearTimeout(timer);
    };
  }, [tag, enabled, read, refresh]);

  const active = state?.tag === tag ? state : null;
  return {
    receipt: active?.result,
    error: active?.error,
    checking: Boolean(enabled && tag && active?.refresh !== refresh),
    recheck: () => setRefresh(value => value + 1),
  };
}
