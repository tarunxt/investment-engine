/** A saved merge receipt describes execution; source coverage is independent. */
export type MergeExecution = "completed" | "failed" | "idle";

export function mergeExecutionStatus(input: {
  sequence?: number | null;
  displayedSequence?: number | null;
  revision?: number | null;
  listingCount?: number | null;
  partialAdmitted?: number | null;
  active: boolean;
  sourceFailed: boolean;
}): MergeExecution {
  const sameRun = input.sequence != null && input.sequence === input.displayedSequence;
  if (!sameRun) return "idle";
  const saved = Number.isSafeInteger(input.revision) && (input.revision ?? 0) > 0;
  const count = input.partialAdmitted ?? input.listingCount;
  if (saved && Number.isSafeInteger(count) && (count ?? 0) > 0 &&
      (input.partialAdmitted == null || input.listingCount == null || input.partialAdmitted === input.listingCount)) {
    return "completed";
  }
  if (saved && count != null) return "failed";
  return !input.active && input.sourceFailed ? "failed" : "idle";
}
