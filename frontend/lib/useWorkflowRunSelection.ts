"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { apiService } from "@/services/api";
import { SCORECARD_READ_OPTIONS } from "./independentScorecards";
import type { BoardMarket } from "./scorecardBoard";
import { URLs } from "./urls";

type Saved = { excluded: string[]; wait_for_parameters?: boolean };

const empty: string[] = [];

export function useWorkflowRunSelection(client: Pick<typeof apiService, "get" | "post">, market: BoardMarket, enabled: boolean) {
  const path = URLs.runs.list() + "/scorecards/" + market + "/workflow-selection";
  const [saved, setSaved] = useState<Saved>();
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [readError, setReadError] = useState(false);
  const [saveError, setSaveError] = useState(false);
  const [retry, setRetry] = useState(0);
  const saving = useRef(false);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    client.get<Saved>(path, { ...SCORECARD_READ_OPTIONS, signal: controller.signal }).then(data => {
      if (controller.signal.aborted) return;
      if (!Array.isArray(data.excluded)) throw new Error("Invalid saved selection");
      setSaved(data);
      setReadError(false);
    }).catch(() => { if (!controller.signal.aborted) setReadError(true); });
    return () => controller.abort();
  }, [client, enabled, path, retry]);

  useEffect(() => {
    const edits = Object.entries(pending);
    if (!enabled || !saved || saveError || saving.current || !edits.length) return;
    const selected = edits[0][1];
    const tiles = edits.filter(([,checked]) => checked === selected).slice(0, 100).map(([id]) => id);
    saving.current = true;
    client.post<Saved>(path, { tiles, selected }).then(data => {
      saving.current = false;
      if (!Array.isArray(data.excluded)) throw new Error("Invalid saved selection");
      setSaved(data);
      setPending(current => {
        const next = { ...current };
        // An edit made while saving stays queued if it differs from this receipt.
        for (const id of tiles) if (next[id] === selected) delete next[id];
        return next;
      });
    }).catch(() => {
      saving.current = false;
      setSaveError(true);
    });
  }, [client, enabled, path, pending, saved, saveError]);

  const excluded = useMemo(() => {
    if (!saved) return empty;
    const values = new Set(saved.excluded);
    for (const [id, checked] of Object.entries(pending)) {
      if (id === "parameters") continue;
      if (checked) values.delete(id);
      else values.add(id);
    }
    return [...values];
  }, [saved, pending]);

  return {
    excluded,
    waitForParameters: pending.parameters ?? saved?.wait_for_parameters ?? false,
    ready: Boolean(saved),
    saving: enabled && Object.keys(pending).length > 0 && !saveError,
    error: readError ? "Couldn’t load the saved run selections." : saveError ? "Couldn’t save the run selections." : "",
    retry: () => {
      if (readError) {
        setReadError(false);
        setRetry(n => n + 1);
      } else setSaveError(false);
    },
    select: (ids: string[], checked: boolean) => {
      if (!saved) return;
      setPending(current => ({ ...current, ...Object.fromEntries(ids.map(id => [id, checked])) }));
      setSaveError(false);
    },
  };
}
