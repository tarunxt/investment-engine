import { useEffect, useState } from "react";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import type { Market, PnlHistory, PnlPeriod, PnlState } from "./model";

const REFRESH_MS = 300_000;

export function usePnlHistory(
  market: Market, enabled: boolean, period: PnlPeriod, indices: string[] | undefined,
  revision: string | number | null, refresh: number,
  automatic = true,
): PnlState {
  const url = URLs.dashboard.pnlHistory(market, period, indices);
  const [state, setState] = useState<PnlState & { period?: PnlPeriod }>({});
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let loading = false;
    const requested = new Set<string>();

    async function read(attempts = 0) {
      if (controller.signal.aborted || loading) return;
      clearTimeout(timer);
      if (document.hidden) return;
      loading = true;
      try {
        const data = await apiService.get<PnlHistory>(url, { cache: "no-store", signal: controller.signal });
        if (controller.signal.aborted) return;
        let working = data.backfill_status === "queued" || data.backfill_status === "running";
        const rangeKey = data.start + ":" + data.end;
        const missing = (data.return_sessions ?? 0) < data.days.length ||
          (data.value_sessions ?? 0) < data.days.length;
        // Wait for an overlapping running job before requesting the selected range.
        if (automatic && missing && !working && !requested.has(rangeKey)) {
          try {
            const result = await apiService.post<{ status: NonNullable<PnlHistory["backfill_status"]> }>(
              URLs.dashboard.pnlBackfill(market), { start: data.start, end: data.end, automatic: true },
            );
            if (controller.signal.aborted) return;
            working = result.status === "queued" || result.status === "running";
            if (!working) requested.add(rangeKey);
            data.backfill_status = result.status;
          } catch {
            data.backfill_message = "Automatic history reconstruction could not be queued; will retry.";
          }
        }
        if (controller.signal.aborted) return;
        setState({ data, period });
        const waiting = working || data.benchmarks.some(benchmark => benchmark.status === "pending");
        const retry = waiting && attempts < (working ? 60 : 15);
        timer = setTimeout(() => void read(retry ? attempts + 1 : 0), retry ? 5_000 : REFRESH_MS);
      } catch {
        if (controller.signal.aborted) return;
        setState(previous => ({ data: previous.period === period ? previous.data : undefined, failed: true, period }));
        timer = setTimeout(() => void read(), REFRESH_MS);
      } finally {
        loading = false;
      }
    }
    const resume = () => void read();
    void read();
    document.addEventListener("visibilitychange", resume);
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [enabled, period, url, revision, refresh, automatic]);
  return state.period === period ? state : {};
}
