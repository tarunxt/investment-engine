import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";

const { outputFiles: [bundle] } = buildSync({
  entryPoints: [fileURLToPath(new URL("../components/scorecards/swingPlaybooks/stageProgress.ts", import.meta.url))],
  bundle: true,
  platform: "node",
  format: "esm",
  write: false,
});
const { swingStageProgress } = await import(`data:text/javascript;base64,${Buffer.from(bundle.contents).toString("base64")}`);

const scan = "Trend & Pullback Scan";
const summary = { cashReady: true, needsData: 0, shortlist: 0, scored: 0, reviewed: 0 };
const completed = {
  status: "completed",
  stage: "actionables_ready",
  settings: {},
  result: { summary, screeners: {}, actionables: [], universe: [], sourceLineage: { freshRows: 37 } },
};
const states = progress => [progress.portfolio, progress.screen(scan), progress.rank, progress.evidence, progress.final]
  .map(info => info.state);

test("Swing tile states follow the persisted worker phase and a submission hides the old run", () => {
  const running = { status: "running", settings: {}, summary: { ...summary, shortlist: 2 } };
  assert.deepEqual(states(swingStageProgress(null)), Array(5).fill("idle"));
  assert.deepEqual(states(swingStageProgress(completed, true)), Array(5).fill("queued"));
  assert.equal(swingStageProgress(completed, true).summary, undefined);
  assert.deepEqual(states(swingStageProgress({ ...running, stage: "collecting_inputs" })),
    ["running", "running", "running", "queued", "queued"]);
  assert.deepEqual(states(swingStageProgress({ ...running, stage: "reviewing_evidence" })),
    ["completed", "completed", "completed", "running", "queued"]);
  const preparing = swingStageProgress({ ...running, stage: "preparing_actionables" });
  assert.deepEqual(states(preparing), ["completed", "completed", "completed", "completed", "running"]);
  assert.equal(preparing.evidence.partialNotice, "Evidence outcome pending");
  assert.deepEqual(states(swingStageProgress({ ...running, status: "failed", stage: "reviewing_evidence" })),
    ["completed", "completed", "completed", "failed", "idle"]);
  assert.deepEqual(states(swingStageProgress({ ...running, status: "failed", stage: "queued" })),
    ["failed", "idle", "idle", "idle", "idle"]);
});

test("the audited benchmark outage leaves coverage amber even when every screener matched zero", () => {
  const progress = swingStageProgress({ ...completed, result: {
    ...completed.result,
    sourceIssues: ["Benchmark NSE:NIFTYBEES lacks 61 aligned, published exchange sessions."],
    summary: { ...summary, cashReady: false, needsData: 57 },
  } });
  assert.equal(progress.fresh, 37);
  assert.equal(progress.summary.needsData, 57);
  assert.equal(progress.portfolio.partialNotice, "Portfolio risk inputs incomplete");
  assert.equal(progress.screen(scan).partialNotice, "Benchmark data incomplete");
  assert.equal(progress.rank.runStatus, "partial");
  assert.equal(progress.final.runStatus, "partial");
  assert.equal(progress.evidence.runStatus, "skipped");
  assert.equal(progress.evidenceNote, "No shortlist");
});

test("a healthy scan can finish green with no matches, while missing quotes only affect final actionables", () => {
  const empty = swingStageProgress(completed);
  assert.deepEqual(states(empty), ["completed", "completed", "completed", "idle", "completed"]);
  assert.equal(empty.final.partialNotice, undefined);
  const quotes = swingStageProgress({ ...completed, result: {
    ...completed.result,
    summary: { ...summary, shortlist: 1, scored: 1, reviewed: 1 },
    actionables: [{ action: "Wait", reason: "Executable price unavailable, stale or unverified" }],
  } });
  assert.equal(quotes.screen(scan).partialNotice, undefined);
  assert.equal(quotes.rank.partialNotice, undefined);
  assert.equal(quotes.evidence.partialNotice, undefined);
  assert.equal(quotes.final.partialNotice, "Executable quotes unavailable");
});
