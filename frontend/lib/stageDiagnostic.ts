import type { StageInfo, getStageOutcome } from "@/components/shared/WorkflowStageTile";

type Outcome = ReturnType<typeof getStageOutcome>;
type Family = "evidence" | "validation" | "dependency" | "recovery" | "failure" | "neutral";
type Cause = { family: Family; icon: string; label: string; spinning?: boolean };

export const diagnosticColors = {
  evidence: {border:"border-l-amber-600", text:"text-amber-900", fill:"bg-amber-50"},
  validation: {border:"border-l-orange-600", text:"text-orange-900", fill:"bg-orange-50"},
  dependency: {border:"border-l-indigo-500", text:"text-indigo-900", fill:"bg-indigo-50"},
  recovery: {border:"border-l-blue-600 border-l-dashed", text:"text-blue-900", fill:"bg-blue-50"},
  failure: {border:"border-l-red-600", text:"text-red-900", fill:"bg-red-100"},
  neutral: {border:"border-l-slate-400", text:"text-slate-700", fill:"bg-slate-50"},
} satisfies Record<Family, {border:string; text:string; fill:string}>;

const rules: [RegExp, Family, string, string][] = [
  [/no verified all-in|dispatch declined|spending limit|budget (?:exceeded|exhausted)/i, "failure", "⊘", "Spend limit blocked dispatch"],
  [/insufficient[_ ](?:balance|quota)|credits? (?:insufficient|remaining)|no credits|low credit|balance too low/i, "failure", "⊘", "Provider credit insufficient"],
  [/quota|resource_exhausted/i, "failure", "⊘", "Provider quota reached"],
  [/rate.?limit|too many requests|\b429\b/i, "failure", "◷", "Provider rate limit"],
  [/connect kite|permissionexception|denied market-data|forbidden|unauthori[sz]ed|auth(?:entication failed| expired)|invalid.*key|\b40[13]\b/i, "failure", "⊘", "Access denied"],
  [/no compatible target|choose .*exact .*instruments/i, "failure", "⊘", "Selection required"],
  [/different .*snapshot|snapshot changed|snapshot mismatch|no longer available|different .*revision/i, "dependency", "⛓", "Source snapshot changed"],
  [/next (?:swing|rebalance) output is unavailable|requires .*outputs?|requires .*snapshot|source action is unavailable|no .*output selected/i, "dependency", "⛓", "Required input missing"],
  [/holding_not_in_snapshot|buy_new_existing_holding|action_units|trigger level|settled units|stop.{0,24}target/i, "validation", "±", "Trade values inconsistent"],
  [/citation|unassigned source|confidence.{0,12}(?:invalid|reject)|zero.exposure|conflicting scenarios/i, "validation", "⌕", "Assessment rejected"],
  [/pasted .*does not fully reconcile|snapshot.*reconcil/i, "validation", "±", "Portfolio totals differ"],
  [/row_width|separator_width|well-formed table|output contract|insufficient recommendations|empty (?:response|output)|malformed|failed to parse|does not cover every/i, "validation", "▤", "Rows rejected"],
  [/stale .*quote|invalid or stale|histor(?:y|ical) (?:available|missing|insufficient)|missing .*sessions|current candles|market evidence|missing .*candle/i, "evidence", "◷", "Price history incomplete"],
  [/missing .*?(?:roce|sales growth|fundamental)|fundamentals? missing/i, "evidence", "◫", "Fundamentals missing"],
  [/query (?:evidence|data) missing|query result set is incomplete|discovery eligibility|incomplete screen data/i, "evidence", "◌", "Screen coverage incomplete"],
  [/missing (?:sizing decision|entry decision|proposed quantity)|incomplete sizing|sizing input|missing (?:price|stop|breakout|target)|unavailable sizing/i, "evidence", "◒", "Sizing input missing"],
  [/timeout|time.?out|timed out|\b504\b/i, "failure", "◷", "Request timed out"],
];

export function actionablesCoverageLabel(info: StageInfo) {
  if (info.frozenFinal?.schema === "independent-scorecards-v1") return "Incomplete scorecard coverage";
  return info.finalSummary?.rebalance_output == null ? "Rebalance input missing" : "Incomplete scorecard inputs";
}

export function stageDiagnostic(info: StageInfo, outcome: Outcome): Cause | null {
  const published = info.published;
  const status = info.runStatus?.toLowerCase() ?? "";
  const message = [info.error, ...(info.errorDetails ?? []).map(item => item.message), info.partialNotice, published?.recovery?.error].filter(Boolean).join("\n");
  const cause = (family: Family, icon: string, label: string): Cause => ({family, icon, label});
  const confirming = /completion unconfirmed|confirming execution/.test(status) || /gateway time.?out|\b504\b|acknowledg|confirmation pending/i.test(message);
  if (outcome === "unconfirmed" || (outcome === "running" && confirming)) return cause("recovery", "◷", "Confirming execution");
  if (outcome === "running" || outcome === "queued") return null;
  if (outcome === "completed") return null;
  if (outcome === "paused" || outcome === "skipped" || /cancelled|canceled|killed|interrupted/.test(status) || (outcome === "failed" && /killed by user|cancelled by user|session ended/i.test(message))) {
    return cause("neutral", outcome === "skipped" ? "⏭" : "Ⅱ", outcome === "skipped" ? "Skipped" : /cancel|kill/.test(status) ? "Cancelled" : /interrupt/.test(status) ? "Interrupted" : "Paused");
  }
  if (outcome === "derived") return cause("neutral", "ⓘ", "Derived summary");
  if (outcome === "stale") return cause("dependency", "⛓", "Stale input");
  if (outcome === "idle") return null;
  const failed = outcome === "failed";
  const tech = published?.technical_recovery;
  const recovery = published?.recovery;
  if (!failed && (tech?.state === "recovering" || tech?.state === "scheduled" || (recovery?.phase === "waiting for market evidence" && recovery.next_at > 0))) {
    return {family:"recovery", icon:"◷", label:tech?.state === "recovering" ? "Recovering evidence" : "Evidence retry scheduled", spinning:tech?.state === "recovering"};
  }
  if (!failed && info.finalSummary && info.finalSummary.complete < info.finalSummary.assessed) {
    return cause("dependency", "⛓", actionablesCoverageLabel(info));
  }
  const factor = published?.leading_factor;
  if (!failed && factor && published?.counts) {
    if (/fundamental/i.test(factor)) return cause("evidence", "◫", "Fundamentals missing");
    return cause("evidence", /technical/i.test(factor) ? "◷" : "◫", /technical/i.test(factor) ? "Price history incomplete" : "Factor evidence missing");
  }
  if (recovery?.phase === "judging blocked") {
    const block = rules.find(([pattern]) => pattern.test(recovery.error ?? ""));
    return cause("failure", "⊘", block?.[3] ?? "Judging blocked");
  }
  const rule = rules.find(([pattern]) => pattern.test(message));
  if (rule) {
    const [, family, icon, label] = rule;
    // A surviving output may coexist with an individual provider failure.
    return cause(failed ? "failure" : family === "failure" ? "validation" : family, icon, label);
  }
  if (failed) return cause("failure", "×", message.trim().split("\n")[0] || "Execution failed · diagnostic unavailable");
  if (info.threatCounts) {
    const t = info.threatCounts;
    if (t.diagnostics?.confidence_rejected && t.diagnostics.scoreable >= t.expected) return cause("validation", "⌕", "Assessment rejected");
    return cause("evidence", "◇", "Risk coverage low");
  }
  if (published?.technical_counts) return cause("evidence", "◷", "Price history incomplete");
  if (published?.pair_counts) {
    const p = published.pair_counts;
    if (!p.expected) return cause("neutral", "ⓘ", "No assigned opponents");
    if (p.one_missing || p.both_missing) return cause("evidence", "◷", "Pair evidence missing");
    if (p.judged >= p.expected) return null;
    const active = published.preview || Boolean(recovery && recovery.next_at > 0);
    return cause("validation", "◐", active ? "Awaiting judgments" : p.errors ? "Verdicts rejected" : "Unresolved judgments");
  }
  if ((info.failedLlms ?? 0) > 0) return cause("validation", "◐", `${info.failedLlms} model ${info.failedLlms === 1 ? "job" : "jobs"} failed`);
  if ((info.partialLlms ?? 0) > 0) return cause("validation", "◐", `${info.partialLlms} partial model ${info.partialLlms === 1 ? "response" : "responses"}`);
  if (message.trim()) return cause(failed ? "failure" : "evidence", "ⓘ", message.trim().split("\n")[0]);
  return cause("neutral", "ⓘ", outcome === "unassessed" ? "Unassessed · saved run has no diagnostic" : "Partial output · saved run has no diagnostic");
}
