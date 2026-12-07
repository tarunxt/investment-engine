"use client";

import { useEffect, useState } from "react";
import type { ZerodhaBasketReconciliation } from "@/types/api";

export function useKiteBasketReconciliation(tag: string | undefined, enabled: boolean,
  read: (tag: string) => Promise<ZerodhaBasketReconciliation>) {
  const [receipt, setReceipt] = useState<{ tag: string; result: ZerodhaBasketReconciliation } | null>(null);
  useEffect(() => {
    if (!tag || !enabled) return;
    let closed = false;
    let timer: number | undefined;
    let checks = 0;
    async function check(current: string) {
      let confirmed = false;
      try {
        const result = await read(current);
        if (!closed && typeof result.resolved === "boolean" && Array.isArray(result.orders)) {
          setReceipt({ tag: current, result });
          confirmed = result.resolved;
        }
      } catch { /* Keep the existing retry lock when Kite cannot be checked. */ }
      if (!closed && !confirmed && ++checks < 16) {
        timer = window.setTimeout(() => void check(current), checks < 6 ? 5000 : 20000);
      }
    }
    void check(tag);
    return () => {
      closed = true;
      window.clearTimeout(timer);
    };
  }, [tag, enabled, read]);

  return receipt?.tag === tag ? receipt?.result : undefined;
}
