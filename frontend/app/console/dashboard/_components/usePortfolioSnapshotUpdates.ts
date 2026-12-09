import { useCallback, useEffect, useState } from "react";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { WSClient } from "@/services/websocket";

const CONNECTED_CHECK_MS = 60_000;
const FALLBACK_CHECK_MS = 10_000;

type PortfolioRevisions = {
  kite_captured_at: string | null;
  indmoney_snapshot_id: number | null;
};

export function usePortfolioSnapshotUpdates(india: boolean, us: boolean) {
  const [kiteSnapshotAt, setKiteSnapshotAt] = useState<string | null>(null);
  const [indmoneyRevision, setIndmoneyRevision] = useState<number | null>(null);
  const observeKiteSnapshot = useCallback((value: unknown) => {
    if (typeof value !== "string") return;
    const timestamp = Date.parse(value);
    if (!Number.isFinite(timestamp)) return;
    setKiteSnapshotAt(previous =>
      previous && Date.parse(previous) >= timestamp ? previous : value,
    );
  }, []);
  const observeIndmoneySnapshot = useCallback((value: unknown) => {
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value <= 0) return;
    setIndmoneyRevision(previous => Math.max(previous ?? 0, value));
  }, []);

  useEffect(() => {
    if (!india && !us) return;

    const controller = new AbortController();
    let connected = false;
    let checking = false;
    let timer: number | undefined;

    async function checkLatest() {
      window.clearTimeout(timer);
      if (checking || controller.signal.aborted || document.hidden) return;
      checking = true;
      try {
        const revisions = await apiService.get<PortfolioRevisions>(URLs.dashboard.portfolioRevisions(), {
          cache: "no-store", signal: controller.signal,
        });
        if (controller.signal.aborted || document.hidden) return;
        if (india) observeKiteSnapshot(revisions.kite_captured_at);
        if (us) observeIndmoneySnapshot(revisions.indmoney_snapshot_id);
      } catch {
        // Recheck after a transient API or network failure.
      } finally {
        checking = false;
        if (!controller.signal.aborted && !document.hidden) {
          timer = window.setTimeout(checkLatest, connected ? CONNECTED_CHECK_MS : FALLBACK_CHECK_MS);
        }
      }
    }

    const client = new WSClient({
      url: URLs.zerodha.portfolioUpdates(),
      onMessage: data => {
        if (controller.signal.aborted || document.hidden) return;
        if (india && data.type === "zerodha.portfolio_snapshot_saved") observeKiteSnapshot(data.captured_at);
        if (us && data.type === "indmoney.portfolio_snapshot_saved") observeIndmoneySnapshot(data.snapshot_id);
      },
      onStatusChange: isConnected => {
        connected = isConnected;
        void checkLatest();
      },
    });

    client.connect();
    void checkLatest();
    document.addEventListener("visibilitychange", checkLatest);
    window.addEventListener("focus", checkLatest);
    window.addEventListener("online", checkLatest);
    return () => {
      controller.abort();
      client.close();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", checkLatest);
      window.removeEventListener("focus", checkLatest);
      window.removeEventListener("online", checkLatest);
    };
  }, [india, us, observeKiteSnapshot, observeIndmoneySnapshot]);

  return { kiteSnapshotAt, observeKiteSnapshot, indmoneyRevision };
}
