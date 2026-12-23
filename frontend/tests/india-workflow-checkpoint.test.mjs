import assert from "node:assert/strict";
import {createServer} from "node:http";
import test from "node:test";
import {build} from "esbuild";
import {chromium} from "playwright";

test("a reload keeps the original stage plan, releases the coordinator lock and isolates owners", async () => {
  const bundle = await build({
    entryPoints:["lib/indiaWorkflowCheckpoint.ts"], bundle:true, write:false,
    format:"iife", globalName:"checkpoint", footer:{js:"window.checkpoint = checkpoint;"},
  });
  const server = createServer((_request, response) => response.end("<main>Workflow test</main>"));
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH, args:["--no-sandbox"]});
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const other = await context.newPage();
    const origin = "http://127.0.0.1:" + server.address().port;
    for (const tab of [page, other]) {
      await tab.addInitScript({content:bundle.outputFiles[0].text});
      await tab.goto(origin);
    }
    await page.evaluate(async () => {
      window.release = await checkpoint.claimIndiaCoordinator(9);
      if (!window.release) throw new Error("Original tab did not claim the workflow");
      checkpoint.saveIndiaCheckpoint({owner:9,metadata:{auto_rebalance_portfolio:"india",auto_rebalance_sequence:37},
        stages:["sync","swing","actionables"], swingRunId:72, publishedRevision:81});
    });
    assert.equal(await other.evaluate(async () => await checkpoint.claimIndiaCoordinator(9) === null), true);
    assert.equal(await other.evaluate(async () => {
      window.releaseUs = await checkpoint.claimIndmoneyCoordinator(9);
      return typeof window.releaseUs;
    }), "function");
    assert.equal(await page.evaluate(async () => await checkpoint.claimIndmoneyCoordinator(9) === null), true);
    await page.evaluate(() => {
      const plan={owner:9,metadata:{auto_rebalance_portfolio:"indmoney_us",auto_rebalance_sequence:38},
        stages:[],screens:["trend-pullback","tight-base","base-reclaim"],custom:[],merge:false,waitForParameters:false};
      checkpoint.saveUsRuleCheckpoint(plan);
      if (checkpoint.isUsRuleOnlyPlan(["sync"],plan.screens,[],false)) throw new Error("Broker sync was allowed");
      if (checkpoint.isUsRuleOnlyPlan(["swing"],plan.screens,[],false)) throw new Error("AI stage was allowed");
      if (checkpoint.isUsRuleOnlyPlan([],plan.screens,[],true)) throw new Error("Merge was allowed");
      if (checkpoint.isUsRuleOnlyPlan([],["bottom"],[],false)) throw new Error("Non-native screener was allowed");
    });
    await page.reload();
    const result = await page.evaluate(async () => {
      const us = checkpoint.readUsRuleCheckpoint(9);
      if (us?.metadata.auto_rebalance_sequence !== 38 || checkpoint.readUsRuleCheckpoint(10) !== null)
        throw new Error("US rule-only plan lost identity or owner isolation after reload");
      checkpoint.clearUsRuleCheckpoint(us);
      if (checkpoint.readUsRuleCheckpoint(9)) throw new Error("US plan was not cleared");
      const plan = checkpoint.readIndiaCheckpoint(9);
      const release = await checkpoint.claimIndiaCoordinator(9);
      if (!release) throw new Error("Refreshed tab did not reclaim the workflow");
      release();
      checkpoint.clearIndiaCheckpoint(plan);
      return [plan.metadata.auto_rebalance_sequence, plan.swingRunId, plan.publishedRevision, plan.stages,
        checkpoint.readIndiaCheckpoint(10), checkpoint.readIndiaCheckpoint(9)];
    });
    assert.deepEqual(result,[37,72,81,["sync","swing","actionables"],null,null]);
  } finally { await browser.close(); server.close(); }
});
