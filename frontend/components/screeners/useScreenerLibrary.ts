"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiService } from "@/services/api";
import { SCORECARD_READ_OPTIONS } from "@/lib/independentScorecards";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { screenerApi, type Library, type Strategy } from "@/lib/screenerLibrary";
import type { WorkflowOwner } from "@/lib/workflowOwnerLifetime";

export function useScreenerLibrary(owner: WorkflowOwner|null, market: "india" | "us" = "india", enabled = true) {
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const [library, setLibrary] = useState<Library | null>(null);
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState("");
  const pending = useRef(false);
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision(value => value + 1), []);
  useEffect(() => {
    if (!owner || !enabled) return;
    let active = true;
    setError("");
    client.get<Library>(screenerApi(market), SCORECARD_READ_OPTIONS).then(value => {
      if (active) setLibrary(current => current && current.version > value.version ? current : value);
    }).catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [client, owner, revision, market, enabled]);
  useEffect(() => {
    window.addEventListener("pageshow", reload);
    window.addEventListener("screener-library-changed", reload);
    return () => {
      window.removeEventListener("pageshow", reload);
      window.removeEventListener("screener-library-changed", reload);
    };
  }, [reload]);
  async function remove(id: string, strategy: Strategy) {
    if (!library || pending.current) return false;
    pending.current = true;
    setRemoving(true);
    setRemoveError("");
    try {
      const updated = await client.post<Library>(screenerApi(market) + "/assignment/remove", { id, strategy, version: library.version });
      setLibrary(updated);
      window.dispatchEvent(new Event("screener-library-changed"));
      return true;
    } catch (reason) {
      setRemoveError(String(reason));
      if ((reason as {status?: number})?.status === 409) reload();
      return false;
    } finally {
      pending.current = false;
      setRemoving(false);
    }
  }
  return { client, library, setLibrary, error, reload, remove, removing, removeError };
}
