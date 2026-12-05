export const stageSectionLabels = {
  inputs: "Inputs",
  coverage: "Data Coverage",
  models: "Models",
  prompts: "Prompt",
  rules: "Rules & Filters",
  scoring: "Scoring & Weights",
  output: "Results",
  flow: "Stock Flow",
  duration: "Run Details",
  history: "History",
} as const;

export type StageSection = keyof typeof stageSectionLabels;
export type StageKind = "ai-screener" | "ai-scorecard" | "rule-screener" | "rule-scorecard";

const opening = ["inputs", "coverage"] as const;
const ending = ["output", "flow", "duration", "history"] as const;

export const stageSections: Record<StageKind, readonly StageSection[]> = {
  "ai-screener": [...opening, "models", "prompts", ...ending],
  "ai-scorecard": [...opening, "models", "prompts", "scoring", ...ending],
  "rule-screener": [...opening, "rules", ...ending],
  "rule-scorecard": [...opening, "scoring", ...ending],
};

export type StageNavigation = {
  kind: StageKind;
  href: string;
  parameter?: "tab" | "view";
  runHref?: string;
};

const origin = "https://cred-x.in";

export function readStageSection(kind: StageKind, value?: string | null, fallback: StageSection = "output"): StageSection {
  return stageSections[kind].find(section => section === value) ?? fallback;
}

export function stageSectionHref(navigation: StageNavigation, section: StageSection) {
  const url = new URL(navigation.href, origin);
  url.searchParams.set(navigation.parameter ?? "tab", section);
  url.hash = "";
  return url.pathname + url.search;
}

export function stageRunHref(navigation: StageNavigation) {
  return navigation.runHref ?? stageSectionHref(navigation, "duration") + "#run-stage";
}

export function stagePreferenceKey(navigation: StageNavigation) {
  const url = new URL(navigation.href, origin);
  const path = url.pathname.replace(/\/$/, "").replace(/\/\d+$/, "");
  return "cred-x:stage-tab:" + navigation.kind + ":" + path + ":" + (url.searchParams.get("strategy") ?? "");
}
