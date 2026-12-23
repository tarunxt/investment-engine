import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { loadRebalanceCostRunSummaries } from "../lib/rebalanceCostHistory.ts";

test("reads only bounded compact pages and keeps the newest copy of a receipt", async () => {
  const requests = [];
  const result = await loadRebalanceCostRunSummaries(async (page, limit) => {
    requests.push({ page, limit });
    return { items: [{ id: 7, updated_at: String(page) }, { id: 10 + page }], pages: 9 };
  });

  assert.deepEqual(requests, [1, 2, 3, 4].map(page => ({ page, limit: 100 })));
  assert.deepEqual(result.runs.map(run => run.id), [7, 11, 12, 13, 14]);
  assert.equal(result.runs[0].updated_at, "1");
  assert.equal(result.limited, true);
});

test("an empty saved archive stays empty and allows no extra read", async () => {
  const pages = [];
  const result = await loadRebalanceCostRunSummaries(async page => {
    pages.push(page);
    return { items: [], pages: 0 };
  });
  assert.deepEqual(pages, [1]);
  assert.deepEqual(result, { runs: [], limited: false });
});

test("a failed page surfaces the failure instead of presenting a partial archive as complete", async () => {
  await assert.rejects(loadRebalanceCostRunSummaries(async page => {
    if (page === 2) throw new Error("archive timed out");
    return { items: [{ id: 7 }], pages: 2 };
  }), /archive timed out/);
});

test("the shared cost history keeps passive reads, a terminal recovery path and Pairwise groups", () => {
  const source = readFileSync(new URL("../app/console/dashboard/_components/RebalanceWorkflowSections.tsx", import.meta.url), "utf8");
  const open = source.slice(source.indexOf("const openAutoRebalanceCostHistory"), source.indexOf("const zerodhaBasketHistoricalRows"));
  assert.match(open, /getRuns\(\{ page, limit, summary: true \}, \{ signal \}\)/);
  assert.doesNotMatch(open, /fetchAllFullRuns|\.post\(/);
  assert.match(open, /AbortSignal\.timeout\(20_000\)/);
  assert.match(open, /costHistoryRequest\.current === request/);
  assert.match(source, /aria-label="Retry cost history"/);
  assert.match(source, /function groupAutoRebalanceItemsByStage[\s\S]*?"technical",\s*"pairwise",/);
});
