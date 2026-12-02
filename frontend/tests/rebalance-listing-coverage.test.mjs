import assert from "node:assert/strict";
import test from "node:test";
import { build } from "esbuild";

const bundle = await build({
  entryPoints: ["lib/rebalancePresentation.ts"],
  bundle: true,
  write: false,
  format: "esm",
  absWorkingDir: new URL("..", import.meta.url).pathname,
});
const { rebalancePresentation, rebalanceShadowComparison } = await import(
  "data:text/javascript;base64," + Buffer.from(bundle.outputFiles[0].contents).toString("base64")
);
const action = "Action (Buy/Add/Sell All/Trim/Hold/Buy New)";
const stock = (listing, units) => ({ listing, units });
const input = (rows, extra) => ({ status:"partial", rows, ...extra });
const record = (label, delta) => ({ [action]:label, "Units Change":delta, "Entry Range":50 });

test("India #287-shaped data keeps all 74 frozen listings when slots cover only 27", () => {
  const manifest = Array.from({length:74}, (_, i) => stock("NSE:SEC"+i, i < 40 ? 2 : 0));
  const rows = manifest.slice(0,27).map(({listing}) => ({
    listing, coverage:"Partial", score:42, raw_rows:[record("Hold",0)], action:"Hold",
  }));
  rows.push({ listing:"BSE:UNASSIGNED", coverage:"Complete", score:70 });
  const result = rebalancePresentation(input(rows, {
    model_tables:[{ rows:rows.slice(0,27) }],
    unassessed_trace:{ "NSE:SEC27":["Outside model assignment"] },
    rebalance_readiness:{ rows:[{
      listing:"NSE:SEC27", state:"awaiting", missing:{ "technical-short":"Verified latest close unavailable" },
    }] },
  }), manifest);
  assert.equal(result.length, 74);
  assert.deepEqual(result.map(row=>row.listing), manifest.map(row=>row.listing));
  assert.equal(result.filter(row=>row.status==="Provisional").length, 27);
  assert.equal(result[27].status, "Awaiting evidence");
  assert.match(result[27].reason, /Verified latest close unavailable/);
  assert.equal(result[27].display["Current Units"], 2);
  assert.equal(result[66].display["Current Units"], 0);
});

test("US #139-shaped data keeps one row per listing and displays only a matching trade plan", () => {
  const manifest = Array.from({length:18}, (_, i) => stock("NASDAQ:SEC"+i, 0.375));
  const rows = manifest.map(({listing}, i) => ({
    listing, coverage:i<14?"Complete":"Partial", score:58, action:i===1?null:"Trim",
    raw_rows:[record("Buy New",1), {...record("Trim",-0.125), "Final Units":0.25}],
  }));
  const result = rebalancePresentation(input(rows), manifest);
  assert.equal(result.length, 18);
  assert.equal(result.filter(row=>row.status==="Complete").length, 14);
  assert.equal(result.filter(row=>row.status==="Provisional").length, 4);
  assert.equal(result[0].display["Current Units"], 0.375);
  assert.equal(result[0].display["Units Change"], -0.125);
  assert.equal(result[0].display["Final Units"], 0.25);
  assert.equal(result[1].display[action], null);
  assert.equal(result[1].display["Units Change"], undefined);
  assert.equal(result[1].display["Entry Range"], undefined);
});

test("waiting and outage rows preserve unknown holdings without fabricating scores or actions", () => {
  const manifest = [stock("NYSE:AAA", null), stock("NYSE:BBB",0), stock("NYSE:AAA",null)];
  const processing = rebalancePresentation(input([], { status:"processing" }), manifest);
  assert.deepEqual(processing.map(row=>row.status), ["Waiting for score","Waiting for score"]);
  assert.equal(processing[0].display["Current Units"], null);
  assert.equal(processing[0].display[action], null);
  const finished = rebalancePresentation(input([], { status:"unassessed", unassessed_trace:{
    "NYSE:AAA":["No unique readable response row"],
  } }), manifest);
  assert.deepEqual(finished.map(row=>row.status), ["Unassessed","Unassessed"]);
  assert.match(finished[0].reason, /No unique readable response row/);
});

test("candidate display uses the rule plan without filling gaps from model rows in either market", () => {
  for (const [market, exchange, units] of [["india", "NSE", 2], ["us", "NASDAQ", 0.375]]) {
    const listing = exchange + ":ABC";
    const missing = exchange + ":DEF";
    const common = { score:52, coverage:"Partial", action:"Add", raw_rows:[record("Add",5)] };
    const rows = rebalancePresentation(input([
      {...common, listing, rule_display:{[action]:"Add", "Entry Range":"48 – 51", "Stop Loss":46}},
      {...common, listing:missing, rubric_gaps:{"technical-short":"Price evidence is stale"}},
    ], {rebalance_policy:{mode:"candidate", market}}), [stock(listing,units),stock(missing,units)]);
    assert.equal(rows[0].display["Entry Range"], "48 – 51");
    assert.equal(rows[0].display["Stop Loss"], 46);
    assert.equal(rows[0].display["Units Change"], undefined);
    assert.equal(rows[0].display["Current Units"], units);
    assert.equal(rows[1].display["Entry Range"], undefined);
    assert.match(rows[1].reason, /Price evidence is stale/);
  }
});

test("saved shadow details preserve the active score, action and trade plan and distinguish zero from missing", () => {
  const row = {listing:"NASDAQ:ABC", score:0, coverage:"Complete", action:"Hold", raw_rows:[record("Hold",0)],
    rubric_shadow:{score:50, action:"Trim", coverage:"Partial", rule_display:record("Trim",-1.25),
      rubric_gaps:{first:"Missing chart",second:"Missing chart"}}};
  const result = input([row, {listing:"NSE:ABC", score:null, coverage:"Unassessed",
    rubric_shadow:{score:0, action:null, coverage:"Partial"}}], {rebalance_policy:{mode:"shadow"}});
  const [active] = rebalancePresentation(result);
  assert.equal(active.status, "Complete");
  assert.equal(active.display[action], "Hold");
  assert.equal(active.display["Units Change"], 0);
  const [scored, unscored] = rebalanceShadowComparison(result);
  assert.deepEqual([scored.savedScore, scored.ruleScore, scored.difference, scored.savedAction, scored.ruleAction], [0,50,50,"Hold","Trim"]);
  assert.deepEqual(scored.reasons, ["Missing chart"]);
  assert.equal(unscored.ruleScore, 0);
  assert.equal(unscored.difference, null);
});
