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
const module = { exports: {} };
new Function("require", "module", "exports", bundle.outputFiles[0].text)(createRequire(import.meta.url), module, module.exports);
const { ThreatStockScores, leadingVerifiedThreat } = module.exports;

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
