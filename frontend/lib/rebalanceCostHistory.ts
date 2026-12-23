import type { RunListItem } from "@/types/api";

export const REBALANCE_COST_THREAT_LIMIT = 100;
const RUN_SUMMARY_PAGE_LIMIT = 100;
const MAX_RUN_SUMMARY_PAGES = 4;

type SummaryPage = { items: RunListItem[]; pages: number };

export async function loadRebalanceCostRunSummaries(
  readPage: (page: number, limit: number) => Promise<SummaryPage>,
): Promise<{ runs: RunListItem[]; limited: boolean }> {
  const first = await readPage(1, RUN_SUMMARY_PAGE_LIMIT);
  const pageCount = Math.min(first.pages, MAX_RUN_SUMMARY_PAGES);
  const following = await Promise.all(
    Array.from({ length: Math.max(0, pageCount - 1) }, (_, index) =>
      readPage(index + 2, RUN_SUMMARY_PAGE_LIMIT),
    ),
  );

  const runs = new Map<number, RunListItem>();
  for (const { items } of [first, ...following]) {
    for (const run of items) {
      if (!runs.has(run.id)) runs.set(run.id, run);
    }
  }
  return {
    runs: [...runs.values()],
    limited: [first, ...following].some(({ pages }) => pages > pageCount),
  };
}
