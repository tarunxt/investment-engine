import { useCallback, useEffect, useState } from "react";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { WSClient } from "@/services/websocket";

const CONNECTED_CHECK_MS = 60_000;
const FALLBACK_CHECK_MS = 10_000;

export function useKiteSnapshotUpdates(enabled: boolean) {
  const [snapshotAt, setSnapshotAt] = useState<string | null>(null);
  const observeSnapshot = useCallback((value: unknown) => {
    if (typeof value !== "string") return;
    const timestamp = Date.parse(value);
    if (!Number.isFinite(timestamp)) return;
    setSnapshotAt(previous =>
      previous && Date.parse(previous) >= timestamp ? previous : value,
    );
  }, []);

  useEffect(() => {
    if (!enabled) return;

    const controller = new AbortController();
    let connected = false;
    let checking = false;
    let timer: number | undefined;

    async function checkLatest() {
      window.clearTimeout(timer);
      if (checking || controller.signal.aborted || document.hidden) return;
      checking = true;
      try {
        const status = await apiService.zerodhaStatus(controller.signal);
        if (!controller.signal.aborted) observeSnapshot(status.last_portfolio_sync_at);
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
        if (!controller.signal.aborted && data.type === "zerodha.portfolio_snapshot_saved") {
          observeSnapshot(data.captured_at);
        }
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
  }, [enabled, observeSnapshot]);

  return { snapshotAt, observeSnapshot };
}
