"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiService } from "@/services/api";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import type { WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { endpoint, pending, type Board, type Run, type Settings } from "./model";

export function useSwingPlaybooks(owner: WorkflowOwner) {
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const revision = useRef(0);
  const starting = useRef(false);
  const refresh = useCallback(async () => {
    const request = ++revision.current;
    try {
      const data = await client.get<Board>(endpoint());
      if (request === revision.current) {
        setBoard(data);
        setError("");
      }
    } catch (reason) {
      if (request === revision.current) setError(String(reason));
    }
  }, [client]);
  useEffect(() => {
    void refresh();
    return () => { revision.current++; };
  }, [refresh]);
  const active = pending(board?.latestRun ?? null);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => void refresh(), 3000);
    return () => clearInterval(timer);
  }, [active, refresh]);

  async function run() {
    if (starting.current || active || !board) return;
    starting.current = true;
    setSending(true);
    setError("");
    try {
      const latestRun = await client.post<Run>(endpoint() + "/runs", { settingsRevision: board.settings.revision });
      revision.current++;
      setBoard(previous => previous && { ...previous, latestRun });
    } catch (reason) {
      setError(String(reason));
    } finally {
      starting.current = false;
      setSending(false);
    }
  }

  async function save(settings: Settings) {
    try {
      const saved = await client.put<Settings>(endpoint() + "/settings", settings);
      revision.current++;
      setBoard(previous => previous && { ...previous, settings: saved });
      setError("");
    } catch (reason) {
      await refresh();
      throw reason;
    }
  }

  const history = useCallback(() => client.get<{ runs: Run[] }>(endpoint() + "/runs").then(value => value.runs), [client]);
  const getRun = useCallback((id: string) => client.get<Run>(endpoint() + "/runs/" + id), [client]);
  return {
    board, error, active, sending, refresh, run, save,
    history, getRun, syncPortfolio: () => client.zerodhaSyncPortfolio(),
  };
}
