/** Exercise both live disclosures without invoking a provider or application server. */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
import { chromium } from "playwright";

const frontend = fileURLToPath(new URL("..", import.meta.url));
const source = `
  import { useState } from "react";
  import { createRoot } from "react-dom/client";
  import { RebalanceStockScores } from "./app/console/dashboard/_components/RebalanceStockScores";
  import { setWorkflowOwner } from "./lib/workflowOwnerLifetime";

  const market = window.fixtureMarket;
  const ids = { india: 1361, indmoney_us: 1385 };
  const id = ids[market];
  const listing = market === "india" ? "NSE:ABC" : "NASDAQ:ABC";
  setWorkflowOwner(42);
  window.statusReads = [];
  const client = {
    async get(path) {
      window.statusReads.push(path);
      return { enabled: false, can_start: false, reason: "Trial disabled in this fixture." };
    },
    async post() { throw new Error("An offline status check cannot start a trial."); },
  };
  const baseline = {
    id, status: "partial", rebalance_version: 2, jobs: 0, completed: 0,
    rows: [{ listing, score: 30, coverage: "Partial", action: "Hold" }],
    rebalance_audit: { weights: { cruxx: 1 }, actions: {}, jobs: [],
      coverage: { assessed: 1, complete: 0, provisional: 1, unassessed: 0 } },
  };
  async function readShadow() {
    return { ...baseline, rows: baseline.rows.map(row => ({
      ...row, rubric_shadow: { score: 70, action: "Hold", coverage: "Partial" },
    })) };
  }
  function Fixture() {
    const [refresh, setRefresh] = useState(0);
    return <>
      <button onClick={() => setRefresh(value => value + 1)}>Update saved output</button>
      <output data-testid="refresh">{refresh}</output>
      <RebalanceStockScores result={{ ...baseline, refresh }} onShadowRead={readShadow}
        observation={{ client, portfolio: market }} />
    </>;
  }
  createRoot(document.getElementById("fixture")).render(<Fixture/>);
`;
const { outputFiles } = await build({
  stdin: { contents: source, loader: "tsx", resolveDir: frontend },
  bundle: true, write: false, outdir: "fixture", platform: "browser", jsx: "automatic",
  alias: { "@": frontend }, define: { "process.env.NODE_ENV": '"development"' },
  banner: { js: "var process = { env: {} };" },
});
const compiled = outputFiles.find(file => file.path.endsWith(".js")).text;
const browser = await chromium.launch({
  headless: true,
  ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE && { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE }),
});
try {
  for (const [market, id] of [["india", 1361], ["indmoney_us", 1385]]) {
    const page = await browser.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => { if (message.type() === "error") errors.push(message.text()); });
    await page.route("**/*", route => route.abort());
    await page.setContent('<meta charset="utf-8"><div id="fixture"></div>');
    await page.evaluate(value => { window.fixtureMarket = value; }, market);
    await page.addScriptTag({ content: compiled });

    const comparison = page.getByText("Rule-based score comparison", { exact: true });
    const trial = page.getByText("Low-cost model validation", { exact: true });
    const refresh = page.getByRole("button", { name: "Update saved output" });
    await comparison.waitFor().catch(error => {
      if (errors.length) throw Error(errors.join("\n"), { cause: error });
      throw error;
    });
    await trial.waitFor();
    for (let update = 1; update <= 4; update++) {
      await refresh.click();
      await page.waitForFunction(value =>
        document.querySelector('[data-testid="refresh"]').textContent === String(value), update);
      assert.equal(await comparison.count(), 1, market);
      assert.equal(await trial.count(), 1, market);
    }
    assert.deepEqual(await page.evaluate(() => window.statusReads), []);

    await comparison.click();
    await page.getByRole("button", { name: "Load comparison" }).click();
    await page.getByRole("button", { name: /Rule-based calculation for/ }).waitFor();
    await trial.click();
    await page.getByText("Trial disabled in this fixture.", { exact: true }).waitFor();
    await page.getByText(new RegExp("Compare the lower-cost model with saved output #" + id)).waitFor();
    assert.equal(await trial.count(), 1, market);
    assert.equal(await comparison.count(), 1, market);
    assert.deepEqual(await page.evaluate(() => window.statusReads), [
      `/backend-api/runs/scorecards/${market}/attempts/${id}/rebalance-observation`,
    ]);
    assert.deepEqual(errors, [], market);
    await page.close();
  }
  console.log("India and US saved outputs keep one comparison and one independently usable trial disclosure after rerenders.");
} finally {
  await browser.close();
}
