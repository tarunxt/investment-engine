"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiService } from "@/services/api";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { screenerApi, usScreeners, type Library } from "@/lib/screenerLibrary";
import type { WorkflowOwner } from "@/lib/workflowOwnerLifetime";

export function useScreenerLibrary(owner: WorkflowOwner|null, market: "india" | "us" = "india") {
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const [library, setLibrary] = useState<Library | null>(market === "us" ? usScreeners : null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision(value => value + 1), []);
  useEffect(() => {
    if (!owner || market === "us") return;
    let active = true;
    setError("");
    client.get<Library>(screenerApi()).then(value => {
      if (active) setLibrary(value);
    }).catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [client, owner, revision, market]);
  useEffect(() => {
    window.addEventListener("pageshow", reload);
    window.addEventListener("screener-library-changed", reload);
    return () => {
      window.removeEventListener("pageshow", reload);
      window.removeEventListener("screener-library-changed", reload);
    };
  }, [reload]);
  return { client, library, setLibrary, error, reload };
}
