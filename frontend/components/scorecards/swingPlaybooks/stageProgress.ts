import type { StageInfo } from "@/components/shared/WorkflowStageTile";
import { screens, type Run, type Screen } from "./model";

const idle: StageInfo = { state: "idle" };
const queued: StageInfo = { state: "queued" };
const running: StageInfo = { state: "running" };
const skipped: StageInfo = { state: "idle", runStatus: "skipped" };
const scanNames: readonly string[] = screens;

function finished(issue?: string): StageInfo {
  return issue ? { state: "completed", runStatus: "partial", partialNotice: issue } : { state: "completed" };
}

export function swingStageProgress(run: Run | null, submitting = false) {
  const result = submitting ? undefined : run?.result;
  const summary = result?.summary ?? (!submitting && run?.stage !== "queued" ? run?.summary : undefined);
  const fresh = result?.sourceLineage?.freshRows;
  const inputIssue = result?.sourceIssues?.some(issue => issue.startsWith("Benchmark "))
    ? "Benchmark data incomplete"
    : fresh === 0 ? "Candidate feed unavailable" : undefined;
  const rankIssue = inputIssue ?? (summary?.needsData ? "Screen coverage incomplete" : undefined);
  const unclassified = result?.universe.some(row => row.status === "Needs data" && !row.sourceTags.some(tag => scanNames.includes(tag)))
    ?? Boolean(summary?.needsData);
  const portfolioIssue = summary?.cashReady === false ? "Portfolio risk inputs incomplete" : undefined;
  const noShortlist = summary?.shortlist === 0;
  const evidenceOff = run?.settings.evidenceReview === false;
  const evidenceIssue = result && summary && summary.reviewed < summary.shortlist
    ? "Issuer evidence incomplete" : undefined;
  const evidencePending = !result && run?.stage === "preparing_actionables" ? "Evidence outcome pending" : undefined;
  const quoteIssue = result?.actionables.some(row => row.action === "Wait" &&
    /^(Executable price unavailable|Cash-equity market is closed|Last exchange trade unavailable|Executable quote liquidity unavailable)/.test(row.reason))
    ? "Executable quotes unavailable" : undefined;

  const active = run?.status === "running" || run?.status === "failed";
  const failed: StageInfo = { state: "failed", error: run?.error };
  const phase = run?.stage === "collecting_inputs" ? 0 : run?.stage === "reviewing_evidence" ? 1
    : run?.stage === "preparing_actionables" ? 2 : undefined;
  function progress(index: number, issue?: string, skip = false): StageInfo {
    if (submitting || run?.status === "queued") return queued;
    if (run?.status === "completed") return skip ? skipped : finished(result ? issue : "Saved output unavailable");
    if (!active || phase === undefined) return idle;
    if (index < phase) return skip ? skipped : finished(issue);
    if (index > phase) return run?.status === "failed" ? idle : queued;
    if (run?.status === "failed") return failed;
    return skip ? skipped : running;
  }

  return {
    summary,
    fresh: typeof fresh === "number" ? fresh : undefined,
    portfolio: !submitting && run?.status === "failed" && run.stage === "queued"
      ? failed : progress(0, portfolioIssue),
    screen: (name: Screen) => progress(0, inputIssue ??
      (unclassified || result?.screeners[name]?.needsData ? "Screen coverage incomplete" : undefined)),
    rank: progress(0, rankIssue),
    evidence: progress(1, evidenceIssue ?? evidencePending, noShortlist || evidenceOff),
    evidenceNote: noShortlist ? "No shortlist" : evidenceOff ? "Off" : undefined,
    final: progress(2, rankIssue ?? portfolioIssue ?? evidenceIssue ?? quoteIssue),
  };
}
