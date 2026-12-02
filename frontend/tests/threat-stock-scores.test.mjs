import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const bundle = await build({
  entryPoints: ["app/console/dashboard/_components/ThreatStockScores.tsx"],
  absWorkingDir: new URL("..", import.meta.url).pathname,
  bundle: true,
  packages: "external",
  write: false,
  format: "cjs",
  jsx: "automatic",
  platform: "node",
});
const bundled = { exports: {} };
new Function("require", "module", "exports", bundle.outputFiles[0].text)(createRequire(import.meta.url), bundled, bundled.exports);
const { ThreatStockScores, ThreatMeasuredFacts, leadingVerifiedThreat } = bundled.exports;

test("Threats shows complete pending rows and an accepted severe event without a consolidated score", () => {
  const result = {
    id: 42,
    revision_id: 23,
    status: "processing",
    threat_counts: { expected: 2, assigned: 1, returned: 1, assigned_cells: 2, returned_cells: 1, scored: 0, complete: 0, verified_cells: 1 },
    rows: [
      { listing:"NSE:VALID", score:null, coverage:"Unassessed", assessed:1, extreme:true,
        leading_threat:{trigger:"Confirmed covenant breach", event_date:"2026-12-03"} },
      { listing:"NASDAQ:PENDING", score:null, coverage:"Pending", reason:"Waiting for verified sources", assessed:0 },
    ],
  };
  const html = renderToStaticMarkup(createElement(ThreatStockScores, {
    result,
    stage4: { outputId: 39, finalId: 41 },
    onRecover: async () => result,
    onRefresh: async () => result,
  }));
  assert.match(html, /Table rows<\/dt><dd[^>]*>2\/2/);
  assert.match(html, /Model listings returned<\/dt><dd[^>]*>1\/1 assigned/);
  assert.match(html, /Verified category cells<\/dt><dd[^>]*>1\/16/);
  assert.match(html, /Consolidated scores<\/dt><dd[^>]*>0\/2/);
  assert.match(html, /Stage 4 used Threats output #39 in Final #41 · viewing output #42/);
  assert.match(html, /Confirmed covenant breach.*2026-12-03/);
  assert.match(html, /Verified severe event/);
  assert.match(html, /Waiting for verified sources/);
  assert.match(html, /disabled=""[^>]*>Recheck saved evidence/);
});

test("legacy results show a leading threat only from an accepted adverse event", () => {
  const row = {
    evidence: [
      { Disposition:"Excluded", Trigger:"Unverified event", Likelihood:"5", Impact:"5" },
      { Disposition:"Accepted", Trigger:"Clear category", Likelihood:"5", Impact:"0" },
      { Disposition:"Accepted", Trigger:"Accepted event", Likelihood:"3", Impact:"4", event_date:"2026-12-02" },
    ],
    raw_rows: [{ "Leading threat":"Model guessed this" }],
  };
  assert.deepEqual(leadingVerifiedThreat(row), { trigger:"Accepted event", event_date:"2026-12-02" });
  assert.equal(leadingVerifiedThreat({ raw_rows:row.raw_rows }), undefined);
});

test("Threats distinguishes candidate evidence, verification gaps, catalyst timing and archived replay spend", () => {
  const result = {
    id: 65, status:"partial",
    threat_counts: {expected:1, assigned:1, returned:1, assigned_cells:2, returned_cells:2, measured_fact_cells:1, verified_cells:1, scored:0, complete:0},
    threat_diagnostics:{scoreable:1, without_sources:0, confidence_rejected:1, confidence_recovered:0},
    threat_replay:{version:1, source_attempt_id:65, archived_jobs:2, provider_calls:0, model_cost_usd:0, reprojected:true},
    unresolved_inputs:[{exchange:"NYSE", symbol:"MISSING", origin:"candidate", reason:"Ambiguous share class"}],
    threat_metrics:{jobs_planned:2, jobs_terminal:2, requests_reserved:3, requests_observed:2, requests_finished:2,
      reserved_paise:250, budget_paise:500, input_tokens:240, cache_hit_input_tokens:200, output_tokens:15,
      reasoning_tokens:4, estimated_usd:0.0042, cost_receipts:2, provider_latency_ms:1750},
    rows:[{listing:"NASDAQ:VALID", score:null, coverage:"Unassessed", assessed:1, extreme:true,
      leading_threat:{trigger:"Financing deadline", event_date:"2026-12-04"},
      catalysts:[{trigger:"Financing deadline", event_date:"2026-12-04", category:"C6", source_id:"S1", days_until:2}],
      category_assessments:{C1:{status:"source_unavailable"}, C2:{status:"response_invalid"}, C3:{status:"reviewed_no_material_event"}, C6:{status:"verified"}},
    }],
  };
  const html = renderToStaticMarkup(createElement(ThreatStockScores, {result}));
  assert.match(html, /1 listing had candidate or verified evidence/);
  assert.match(html, /Table rows<\/dt><dd[^>]*>1\/1/);
  assert.match(html, /Stage 2 inputs awaiting identity review · 1/);
  assert.match(html, /NYSE:MISSING · candidate · Ambiguous share class/);
  assert.match(html, /Usable source unavailable · <\/dt><dd[^>]*>1 cell/);
  assert.match(html, /Model response failed validation · <\/dt><dd[^>]*>1 cell/);
  assert.match(html, /Reviewed · no material event found · <\/dt><dd[^>]*>1 cell/);
  assert.match(html, /Measured evidence in 1 listing-category cell/);
  assert.match(html, /Financing deadline.*2026-12-04 · 2 days after cutoff/);
  assert.match(html, /Saved responses revalidated from Output #65/);
  assert.match(html, /2 archived jobs · 0 new provider requests · US\$0 new model cost/);
  assert.match(html, /Recorded execution usage/);
  assert.match(html, /Estimated model cost · <\/dt><dd[^>]*>US\$0\.0042/);
  assert.match(html, /Model budget · <\/dt><dd[^>]*>₹5/);
  assert.match(html, /Total provider request latency · <\/dt><dd[^>]*>1\.75 s/);
});

test("Historical and model-free Threats receipts avoid inferring missing usage", () => {
  const legacy = {id:20, status:"unassessed", rows:[], jobs:0};
  const html = renderToStaticMarkup(createElement(ThreatStockScores, {result:legacy}));
  assert.match(html, /Model assignment details are unavailable in this saved output/);
  assert.match(html, /Execution usage was not archived with this output/);
  assert.doesNotMatch(html, /attempt completed without model requests/);

  const metrics = {jobs_planned:0, jobs_terminal:0, requests_observed:0, input_tokens:0, output_tokens:0, estimated_usd:0, cost_receipts:0};
  const zero = renderToStaticMarkup(createElement(ThreatStockScores, {result:{...legacy, threat_metrics:metrics}}));
  assert.match(zero, /This attempt completed without model requests/);
  const reused = renderToStaticMarkup(createElement(ThreatStockScores, {result:{...legacy, threat_metrics:{...metrics, requests_reused:1}}}));
  assert.match(reused, /reused saved model responses without a new provider request/);
  const pending = renderToStaticMarkup(createElement(ThreatStockScores, {result:{...legacy, status:"processing", threat_metrics:metrics}}));
  assert.doesNotMatch(pending, /attempt completed without model requests/);
});

test("Measured evidence preserves values, filing and venue provenance, and limits source links to HTTP(S)", () => {
  const html = renderToStaticMarkup(createElement(ThreatMeasuredFacts, {facts:[
    {code:"close", label:"Closing price", value:0, unit:"USD", method:"venue_window", source_url:"https://example.com/bar",
      source_as_of:"2026-12-02T04:00:00Z", period_start:"2026-11-25", period_end:"2026-12-02"},
    {code:"filing", label:"Disclosure", value:"<confirmed>", unit:"", method:"filed_fact", source_url:"javascript:alert(1)",
      source_as_of:"2026-12-01T04:00:00Z", period_end:"2026-09-30", quote:"<paragraph>"},
    {code:"event", label:"Disclosure event", value:true, unit:"boolean", method:"reported_event",
      source_as_of:"2026-12-02T04:00:00Z", source_url:"https://example.com/event"},
  ]}));
  assert.match(html, /Closing price · <strong>0 USD/);
  assert.match(html, /Verified trading sessions.*2026-11-25 to 2026-12-02/);
  assert.match(html, /Filing data/);
  assert.match(html, /Period ending 2026-09-30/);
  assert.match(html, /Disclosure event · <strong>Yes<\/strong>/);
  assert.match(html, /href="https:\/\/example\.com\/bar"/);
  assert.match(html, /&lt;confirmed&gt;.*&lt;paragraph&gt;/);
  assert.doesNotMatch(html, /javascript:/);
});
