"use client";

import { useMemo, useSyncExternalStore } from "react";
import { portfolioStrategyNames } from "@/lib/portfolioStrategies";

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

function parse(raw: string | null): Preferences {
  if (!raw) return defaults;
  try {
    const saved = JSON.parse(raw) as Partial<Preferences> | null;
    return {
      hidden: Array.isArray(saved?.hidden) ? saved.hidden.filter(id => typeof id === "string") : [],
      templates: Array.isArray(saved?.templates) ? saved.templates.filter(template =>
        typeof template?.id === "string" && Array.isArray(template.screeners) && template.screeners.every(isChoice) &&
        Array.isArray(template.scorecards) && template.scorecards.every(isChoice)) : [],
    };
  } catch { return defaults; }
}

export function usePortfolioStrategyPreferences(userId: number | undefined, market: "zerodha" | "indmoneyUs") {
  const key = userId ? `credx:${market === "zerodha" ? "zerodha" : "indmoney-us"}-strategies:v1:${userId}` : null;
  const raw = useSyncExternalStore(subscribe, () => read(key), () => null);
  const preferences = useMemo(() => parse(raw), [raw]);

  function update(transform: (current: Preferences) => Preferences) {
    if (!key) return;
    const next = JSON.stringify(transform(parse(read(key))));
    try {
      window.localStorage.setItem(key, next);
      temporaryPreferences.delete(key);
    } catch { temporaryPreferences.set(key, next); }
    window.dispatchEvent(new Event(changed));
  }

  function setVisible(id: string, visible: boolean) {
    update(current => ({ ...current, hidden: visible ? current.hidden.filter(hidden => hidden !== id) : [...new Set([...current.hidden, id])] }));
  }

  function addTemplate() {
    const template: StrategyTemplate = { id: `strategy-template-${crypto.randomUUID()}`, screeners: [], scorecards: [] };
    update(current => ({ ...current, templates: [...current.templates, template] }));
    return template.id;
  }

  function select(id: string, stage: TemplateStage, choice: TemplateChoice, checked: boolean) {
    update(current => ({ ...current, templates: current.templates.map(template => {
      if (template.id !== id) return template;
      const previous = template[stage];
      if (checked && previous.some(item => item.id === choice.id)) return template;
      const next = checked ? [...previous, { id: choice.id, name: choice.name }] : previous.filter(item => item.id !== choice.id);
      return { ...template, [stage]: next };
    }) }));
  }

  return { ...preferences, setVisible, addTemplate, select };
}
