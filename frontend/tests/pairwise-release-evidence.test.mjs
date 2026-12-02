import assert from "node:assert/strict";
import { createServer } from "node:http";
import test from "node:test";
import { build } from "esbuild";
import { chromium } from "playwright";

const frontend = new URL("../", import.meta.url).pathname;
const bundle = await build({
  absWorkingDir: frontend, bundle: true, write: false, jsx: "automatic",
  stdin: { loader: "tsx", resolveDir: frontend, contents: `
    import { useState } from "react";
    import { createRoot } from "react-dom/client";
    import { PairwiseReleaseEvidence } from "@/app/console/dashboard/_components/PairwiseReleaseEvidence";

    window.requests = [];
    window.finishIndia = undefined;
    let wrongMarket = true;
    const ranked = {method: "selective", scored: 19, top5_agreement_pct: 100, simulated_paid_pairs: 0};
    const client = {
      post() { throw new Error("Validation must be read-only"); },
      async get(path) {
        window.requests.push(path);
        const india = path.includes("/scorecards/india/");
        const portfolio = india ? "india" : "indmoney_us";
        if (path.endsWith("/pairwise-rollout")) {
          const data = {portfolio, policy_version: "v1", active_method: "incumbent", candidate: {method: "selective", status: "shadow"}, status: "insufficient_evidence",
            gates: [{id: "sessions", label: "Independent replay sessions", status: "pending", detail: india ? "4/20 sessions" : "1/20 sessions"}]};
          if (india) return new Promise(resolve => { window.finishIndia = () => resolve(data); });
          return data;
        }
        if (path.includes("/pairwise-metrics?")) {
          if (wrongMarket) { wrongMarket = false; return {portfolio: "india"}; }
          return {portfolio, limit: 60, history_limited: true, observation_truncated: false, source_notes: [], cohorts: [],
            matched: [{baseline_attempt_id: 56, current_attempt_id: 62, evidence_session: "2026-11-30", market_date: "2026-12-01", schedule: "balanced", provider: "fixture", model: "model", judged_baseline: 15, judged_current: 15,
              baseline_provider_billed_usd: null, current_provider_billed_usd: 0, baseline_job_estimated_usd: 0.01, current_job_estimated_usd: 0.000015,
              baseline_first_scored_seconds: 8, current_first_scored_seconds: 0}],
            attempts: [{attempt_id: 62, sequence: 18, market_date: "2026-12-01", schedule: null, provider: null, model: null, status: "completed", judged: 0}]};
        }
        if (path.endsWith("/pairwise-ranking-validation")) return {portfolio, reviewed_workflows: 1, earliest_as_of: null, latest_as_of: null,
          evidence: {minimum_sessions: 20, minimum_top5_agreement_pct: 90, methodology: "Saved Stage 4 replay", primary_weeks: 4, one_way_cost_bps: 10, benchmark: "SPY"},
          methods: [{...ranked, sample_workflows: 1, session_count: 1, listing_count: 19, action_changes: 0, quantity_changes: 1, forward: [{weeks: 4, matured_sessions: 0, paired_workflows: 0}],
            quality_gate: {status: "insufficient_evidence", reasons: ["Mature forward outcomes unavailable"]}}],
          trials: Array.from({length: 13}, (_, index) => ({final: 12 + index, pairwise_output: 17 + index, as_of: "2026-12-01T12:00:00Z", plan_mode: "balanced", judged_pairs: 31, expected_pairs: 31, components: 1, unranked: 0,
            variants: [{...ranked, action_changes: [], quantity_changes: ["NASDAQ:TEST"]}]}))};
        if (path.endsWith("/pairwise-design")) return {portfolio, sample_size: 1, paid_jobs: 0, exclusions: {}, samples: [{attempt_id: 62, schedule: "balanced", policy_status: "verified", packet_status: "frozen",
          policy: {horizon: [2, 12], horizon_basis: "strategy", benchmark: "NYSEARCA:SPY", protocol: "records-v3"}, graph: {status: "no_eligible_pairs"},
          batching: {status: "simulated", schedule: "balanced", variants: [{max_pairs: 8, grouping: "listing_reuse", batches: 2, pairs: 9, listing_packet_instances: 6, total_prompt_bytes: 3600, max_prompt_bytes: 2100}]},
          order_checks: {pairs: 0, comparable: 0, changed: 0, ambiguous: 0, agreement_pct: null}}]};
        if (path.endsWith("/finals/12/pairwise-preview?method=selective")) return {portfolio, mode: "shadow", method: "selective", final: 12, pairwise_output: 17, methodology: "Saved pair votes",
          rows: [{listing: "NASDAQ:TEST", saved_score: null, candidate_score: 0, saved_action: null, candidate_action: "Hold", saved_quantity: 0, candidate_quantity: 0.005}]};
        throw new Error("Unexpected path " + path);
      },
    };
    function Fixture() {
      const [market, setMarket] = useState("zerodha");
      return <><button onClick={() => setMarket("indmoneyUs")}>Switch to US</button>
        <PairwiseReleaseEvidence market={market} portfolio={market === "zerodha" ? "india" : "indmoney_us"} client={client} /></>;
    }
    createRoot(document.getElementById("root")).render(<Fixture />);
  ` },
  define: { "process.env": "{}" },
  plugins: [{ name: "fixture-next-link", setup(plugin) {
    plugin.onResolve({ filter: /^next\/link$/ }, args => ({ path: args.path, namespace: "fixture" }));
    plugin.onLoad({ filter: /.*/, namespace: "fixture" }, () => ({ contents: "export default function Link(props) { return <a {...props} />; }", loader: "tsx", resolveDir: frontend }));
  } }],
});

test("Pairwise validation reads only the requested market and preserves missing measurements", async () => {
  const server = createServer((req, res) => {
    if (req.url === "/app.js") {
      res.writeHead(200, { "content-type": "text/javascript" });
      res.end(bundle.outputFiles[0].contents);
    } else res.end('<!doctype html><div id="root"></div><script src="/app.js"></script>');
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  let browser;
  try {
    browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH, args: ["--no-sandbox"] });
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto("http://127.0.0.1:" + server.address().port);
    const evidence = page.getByRole("region", { name: "Pairwise validation" });
    await evidence.getByText("India equities · Saved evidence only · No model charges").waitFor();
    assert.deepEqual(await page.evaluate(() => window.requests), []);

    await evidence.getByText("Rollout qualification", { exact: true }).click();
    await page.waitForFunction(() => window.finishIndia);
    await page.getByRole("button", { name: "Switch to US" }).click();
    await evidence.getByText("US equities · Saved evidence only · No model charges").waitFor();
    await page.evaluate(() => window.finishIndia());
    await evidence.getByText("Rollout qualification", { exact: true }).click();
    await evidence.getByText("1/20 sessions", { exact: true }).waitFor();
    assert.equal(await evidence.getByText("4/20 sessions", { exact: true }).count(), 0);
    await evidence.getByText("Insufficient evidence", { exact: true }).waitFor();
    await evidence.getByText("Current win-rate ranking").waitFor();
    await evidence.getByText("Selective judging · Shadow only").waitFor();

    await evidence.getByText("Cost and runtime evidence", { exact: true }).click();
    await evidence.getByRole("alert").waitFor();
    await evidence.getByRole("button", { name: "Retry" }).click();
    await evidence.getByText("— → $0.00", { exact: true }).waitFor();
    await evidence.getByText("$0.01 → $0.000015", { exact: true }).waitFor();
    await evidence.getByText("8 s → 0 s", { exact: true }).waitFor();
    await evidence.getByText("2026-11-30", { exact: true }).waitFor();
    await evidence.getByText("1 saved attempt", { exact: true }).click();
    assert.equal(await evidence.getByRole("link", { name: "Run #18" }).getAttribute("href"), "/console/indmoney-us/scorecards/pairwise/18?tab=output");

    await evidence.getByText("Archived ranking replay", { exact: true }).click();
    await evidence.getByText("Mature forward outcomes unavailable").waitFor();
    await evidence.getByText("Forward performance evidence", { exact: true }).click();
    await evidence.getByText("4 weeks", { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => window.requests.filter(path => path.includes("pairwise-preview")).length), 0);
    await evidence.getByText("Saved replay details", { exact: true }).click();
    assert.equal(await evidence.getByRole("heading", { name: "Final #24 · Pairwise output #29" }).count(), 0);
    const trial = evidence.getByRole("article").filter({ has: page.getByRole("heading", { name: "Final #12 · Pairwise output #17" }) });
    await trial.getByText("Compare candidate scores and basket changes", { exact: true }).click();
    await evidence.getByText("0 → 0.005", { exact: true }).waitFor();
    await evidence.getByText("— → 0", { exact: true }).waitFor();
    await evidence.getByRole("button", { name: "Show more saved replays (12 of 13 shown)" }).click();
    await evidence.getByRole("heading", { name: "Final #24 · Pairwise output #29" }).waitFor();
    await evidence.getByText("Schedule and batching experiments", { exact: true }).click();
    await evidence.getByText("Attempt #62 · Balanced", { exact: true }).click();
    await evidence.getByText("listing reuse", { exact: true }).waitFor();
    await evidence.getByText("3,600", { exact: true }).waitFor();
    assert.deepEqual(await page.evaluate(() => window.requests.map(path => path.split("/scorecards/")[1])), [
      "india/pairwise-rollout", "indmoney_us/pairwise-rollout", "indmoney_us/pairwise-metrics?limit=60",
      "indmoney_us/pairwise-metrics?limit=60", "indmoney_us/pairwise-ranking-validation", "indmoney_us/finals/12/pairwise-preview?method=selective", "indmoney_us/pairwise-design",
    ]);
    assert.deepEqual(errors, []);
  } finally {
    await browser?.close();
    await new Promise(resolve => server.close(resolve));
  }
});
