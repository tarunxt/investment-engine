import { getStageOutcome, type StageInfo, type StageTileRow } from "@/components/shared/WorkflowStageTile";
import { filterKeys } from "./DiscoveryEditor";
import type { Manual, Output, Stage, State } from "./model";

function screenIssues(state: State): string[] {
  const issues: string[] = [];
  const report = state.original_results;
  if (report?.error) issues.push(report.error);
  if (report?.unknown) {
    issues.push(`Query evidence missing for ${report.unknown} listings.`);
  } else if (report?.complete === false) {
    issues.push("The saved query result set is incomplete.");
  }
  if (state.screen_status === "partial" && report) {
    const minimum = report.minimum ?? 5;
    const undecided = report.discovery_undecided ?? report.rows.filter(row => {
      const passed = filterKeys.filter(key => row[key] === true).length;
      return passed < minimum && passed + filterKeys.filter(key => row[key] == null).length >= minimum;
    }).length;
    if (undecided) issues.push(`Discovery eligibility needs more evidence for ${undecided} matches.`);
    for (const [field, count] of Object.entries(report.missing_counts ?? {})) {
      issues.push(`${field} missing for ${count} listings.`);
    }
  }
  const coverage = state.sync;
  if (!state.screen_status && coverage) {
    if (coverage.covered < coverage.universe) issues.push(`History available for ${coverage.covered} of ${coverage.universe} listings.`);
    if (coverage.query_missing) issues.push(`Query data missing for ${coverage.query_missing} listings.`);
    if (coverage.current_candles != null && coverage.patterns != null && coverage.current_candles < coverage.patterns) {
      issues.push(`Current candles available for ${coverage.current_candles} of ${coverage.patterns} support patterns.`);
    }
  }
  return issues;
}

export function tileError(stage: Stage, info: StageInfo, output: Output, failedJob?: Manual): StageTileRow | null {
  const outcome = getStageOutcome(info);
  if (outcome !== "partial" && outcome !== "failed") return null;
  const state = output.state;
  if (outcome === "failed") {
    const sameRun = !failedJob || failedJob.id === output.request_id;
    const savedError = state.error || (stage === "screen" ? state.original_results?.error : undefined);
    const reason = failedJob?.error || (sameRun ? savedError : undefined);
    return { label: "Error", value: reason || "Stage failed", detail: reason || "This stage failed without a saved error message." };
  }

  if (stage === "actionables" && state.actionables?.status === "partial") {
    const blockers = state.actionables.blocked.map(row => `${row.symbol} · ${row.reason}`);
    return {label:"Error", value:blockers[0] ?? "Incomplete sizing decisions", detail:blockers.join("\n")};
  }

  const issues: string[] = [];
  if (state.error) issues.push(state.error);
  if (stage !== "score" && state.screen_status !== "completed") issues.push(...screenIssues(state));
  if (stage !== "screen" && state.score_status !== "completed") {
    for (const row of state.rows ?? []) {
      if (["missing","unresolved","unsupported","failed"].includes(row.setup_state ?? "") || row.reason?.startsWith("Missing ")) {
        issues.push(`${row.symbol} · ${row.reason}`);
      }
    }
  }
  const reviewWarning = stage === "actionables";
  const value = reviewWarning ? "Manual run partially completed" : issues[0] || (stage === "screen" ? "Incomplete screen data" : "Incomplete scores");
  const context = reviewWarning ? "The final basket used the available results from a partial manual run." : "";
  if (!issues.length) issues.push("The saved output records partial coverage without a more specific reason.");
  return { label: "Error", value, detail: [context, ...issues].filter(Boolean).join("\n") };
}
