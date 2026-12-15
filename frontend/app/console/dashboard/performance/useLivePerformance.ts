import { useEffect, useState } from "react";
import { URLs } from "@/lib/urls";
import { apiService, APIError } from "@/services/api";
import type { LivePerformance, Market } from "./model";

export function useLivePerformance(market: Market, enabled: boolean, refresh: number | string, indices?: string[]) {
  const [data, setData] = useState<LivePerformance>();

  const url = URLs.dashboard.livePerformance(market, indices);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let loading = false;

    async function read() {
      clearTimeout(timer);
      if (controller.signal.aborted || document.hidden || loading) return;
      loading = true;
      let delay = 15_000;
      try {
        const next = await apiService.get<LivePerformance>(url, {
          cache: "no-store", signal: controller.signal,
        });
        if (!controller.signal.aborted) setData(next);
        delay = next.market_open ? 5_000 : 45_000;
      } catch (error) {
        if (error instanceof APIError && [401, 403, 404].includes(error.status)) delay = 60_000;
      } finally {
        loading = false;
        if (!controller.signal.aborted && !document.hidden) timer = setTimeout(read, delay);
      }
    }

    void read();
    document.addEventListener("visibilitychange", read);
    window.addEventListener("focus", read);
    window.addEventListener("online", read);
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", read);
      window.removeEventListener("focus", read);
      window.removeEventListener("online", read);
    };
  }, [market, enabled, refresh, url]);

  return enabled ? data : undefined;
}
