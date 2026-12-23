"use client";

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { portfolioStrategyNames } from "@/lib/portfolioStrategies";
import { URLs } from "@/lib/urls";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { captureWorkflowOwner, isCurrentWorkflowOwner, onWorkflowOwnerInvalidated } from "@/lib/workflowOwnerLifetime";
import { APIError, apiService } from "@/services/api";

export const zerodhaStrategies = [
  { id: "ogs", label: portfolioStrategyNames.ogs },
  { id: "swing", label: "Swing Playbooks Strategy" },
  { id: "bfs", label: portfolioStrategyNames.bfs },
];
export const indmoneyStrategies = zerodhaStrategies.filter(({ id }) => id !== "swing");
export const newStrategyName = "New Strategy";
export type TemplateStage = "screeners" | "scorecards";
export type TemplateChoice = { id: string; name: string };
export type StrategyTemplate = { id: string } & Record<TemplateStage, TemplateChoice[]>;
type Preferences = { hidden: string[]; templates: StrategyTemplate[] };
type SavedPreferences = Preferences & { revision: number };
type UpdatePreferences = (current: Preferences) => Preferences;

const defaults: Preferences = { hidden: [], templates: [] };
const changed = "credx:zerodha-strategies-changed";
const temporaryPreferences = new Map<string, string>();

function subscribe(notify: () => void) {
  window.addEventListener(changed, notify);
  window.addEventListener("storage", notify);
  return () => {
    window.removeEventListener(changed, notify);
    window.removeEventListener("storage", notify);
  };
}

function read(key: string | null) {
  if (!key) return null;
  try { return temporaryPreferences.get(key) ?? window.localStorage.getItem(key); }
  catch { return temporaryPreferences.get(key) ?? null; }
}

function isChoice(value: unknown): value is TemplateChoice {
  return typeof value === "object" && value !== null && "id" in value && typeof value.id === "string" &&
    "name" in value && typeof value.name === "string";
}

function parse(raw: string | null): SavedPreferences | null {
  if (!raw) return null;
  try {
    const saved = JSON.parse(raw) as Partial<SavedPreferences> | null;
    if (!Array.isArray(saved?.hidden) || !Array.isArray(saved.templates)) return null;
    return {
      revision: typeof saved.revision === "number" ? saved.revision : 0,
      hidden: saved.hidden.filter(id => typeof id === "string"),
      templates: saved.templates.filter(template =>
        typeof template?.id === "string" && Array.isArray(template.screeners) && template.screeners.every(isChoice) &&
        Array.isArray(template.scorecards) && template.scorecards.every(isChoice)),
    };
  } catch { return null; }
}

function cacheSaved(key: string, saved: SavedPreferences) {
  const previous = parse(read(key));
  if (previous && previous.revision > saved.revision) return;
  const next = JSON.stringify(saved);
  if (read(key) === next) return;
  try {
    window.localStorage.setItem(key, next);
    temporaryPreferences.delete(key);
  } catch { temporaryPreferences.set(key, next); }
  window.dispatchEvent(new Event(changed));
}

async function syncPreferences(client: typeof apiService, url: string, legacyKey: string, key: string,
  transform?: UpdatePreferences) {
  for (let attempt = 0; ; attempt += 1) {
    const current = await client.get<SavedPreferences>(url, { cache: "no-store" });
    // An existing account revision wins over older browser-only settings.
    const legacy = current.revision === 0 ? parse(read(legacyKey)) : null;
    if (!legacy && !transform) {
      cacheSaved(key, current);
      return;
    }
    const previous = legacy ?? current;
    const next = transform ? transform(previous) : previous;
    try {
      cacheSaved(key, await client.put<SavedPreferences>(url, {
        revision: current.revision, hidden: next.hidden, templates: next.templates,
      }));
      return;
    } catch (error) {
      // Reapply the requested change to the current account revision.
      if (!(error instanceof APIError) || error.status !== 409 || attempt >= 2) throw error;
    }
  }
}

export function usePortfolioStrategyPreferences(userId: number | undefined, market: "zerodha" | "indmoneyUs", active: boolean) {
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const legacyKey = userId ? `credx:${market === "zerodha" ? "zerodha" : "indmoney-us"}-strategies:v1:${userId}` : null;
  const key = legacyKey ? `${legacyKey}:account` : null;
  const raw = useSyncExternalStore(subscribe, () => read(key) ?? read(legacyKey), () => null);
  const preferences = useMemo(() => parse(raw) ?? defaults, [raw]);
  const queue = useRef(Promise.resolve(false));
  const [status, setStatus] = useState<{ key: string; saving?: boolean; error?: "read" | "write" } | null>(null);
  const update = useCallback((transform?: UpdatePreferences) => {
    if (!key || !legacyKey || owner?.id !== userId) return Promise.resolve(false);
    const operation = queue.current.then(async () => {
      if (!isCurrentWorkflowOwner(owner)) return false;
      const client = workflowOwnedApi(apiService, owner);
      if (transform) setStatus({ key, saving: true });
      try {
        await syncPreferences(client, URLs.auth.strategyPreferences(market === "zerodha" ? "india" : "us"), legacyKey, key, transform);
        setStatus(previous => !transform && previous?.key === key && previous.error === "write" ? previous : { key });
        return true;
      } catch {
        if (isCurrentWorkflowOwner(owner)) setStatus({ key, error: transform ? "write" : "read" });
        return false;
      }
    });
    queue.current = operation;
    return operation;
  }, [key, legacyKey, market, owner, userId]);
  const refresh = useCallback(() => { void update(); }, [update]);

  useEffect(() => {
    if (!active || !owner || owner.id !== userId) return;
    refresh();
    window.addEventListener("focus", refresh);
    window.addEventListener("online", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
      window.removeEventListener("online", refresh);
    };
  }, [active, owner, refresh, userId]);

  function setVisible(id: string, visible: boolean) {
    void update(current => ({ ...current, hidden: visible ? current.hidden.filter(hidden => hidden !== id) : [...new Set([...current.hidden, id])] }));
  }

  async function addTemplate() {
    const template: StrategyTemplate = { id: `strategy-template-${crypto.randomUUID()}`, screeners: [], scorecards: [] };
    const saved = await update(current => ({ ...current, templates: [...current.templates, template] }));
    return saved ? template.id : null;
  }

  function select(id: string, stage: TemplateStage, choice: TemplateChoice, checked: boolean) {
    void update(current => ({ ...current, templates: current.templates.map(template => {
      if (template.id !== id) return template;
      const previous = template[stage];
      if (checked && previous.some(item => item.id === choice.id)) return template;
      const next = checked ? [...previous, { id: choice.id, name: choice.name }] : previous.filter(item => item.id !== choice.id);
      return { ...template, [stage]: next };
    }) }));
  }

  const currentStatus = status?.key === key ? status : null;
  const error = currentStatus?.error === "write" ? "Couldn’t save the strategy change. Try that change again."
    : currentStatus?.error === "read" ? "Couldn’t sync strategy selections. Reopen Strategies to retry." : null;
  return { ...preferences, setVisible, addTemplate, select, refresh, error, saving: currentStatus?.saving ?? false };
}
