import { WorkflowStageTabs } from "@/components/shared/WorkflowStageNavigation";
import type { ScorecardTab } from "@/lib/scorecardNavigation";

export function ScorecardDetailTabs({ current, href, ruleBased, parameter }: {
  current: ScorecardTab;
  href: (tab: ScorecardTab) => string;
  ruleBased?: boolean;
  parameter?: "view";
}) {
  return <WorkflowStageTabs navigation={{ href: href("output"), kind: ruleBased ? "rule-scorecard" : "ai-scorecard", parameter }}
    current={current === "account" ? "inputs" : ruleBased && current === "prompts" ? "scoring" : current}/>;
}
