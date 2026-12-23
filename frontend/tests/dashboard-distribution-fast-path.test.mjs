import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createRequire } from "node:module";

const source = readFileSync(new URL("../app/console/dashboard/distributions/usePortfolioDistribution.ts", import.meta.url), "utf8");
const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText;
const flush = () => new Promise(resolve => setImmediate(resolve));

function harness(responses) {
  let state, cleanup, ref;
  const calls = [], scheduled = [];
  class APIError extends Error { constructor(status) { super(String(status)); this.status = status; } }
  const require = name => {
    if (name === "react") return {
      useRef(initial) { ref ??= { current: initial }; return ref; },
      useState(initial) { state ??= initial; return [state, update => { state = update(state); }]; },
      useEffect(effect) { cleanup?.(); cleanup = effect(); },
    };
    if (name === "@/lib/urls") return { URLs: { dashboard: { distributions: (market, saved) => ({ market, saved }) } } };
    if (name === "@/services/api") return { APIError, apiService: { get: async (request) => {
      calls.push(request);
      const response = responses.shift();
      if (typeof response === "number") throw new APIError(response);
      return response;
    } } };
    if (name === "./model") return { evidencePollInterval: 12_000, evidenceRefreshInterval: 600_000 };
    throw new Error(name);
  };
  const local = { exports: {} };
  new Function("exports", "module", "require", "setTimeout", "clearTimeout", output)(
    local.exports, local, require,
    (callback, delay) => { scheduled.push({ callback, delay }); return scheduled.length; },
    () => {},
  );
  return { hook: local.exports.usePortfolioDistribution, calls, scheduled, state: () => state,
    stop: () => cleanup?.() };
}

for (const market of ["india", "us"]) {
  test(`${market}: fast initial response, saved-only polling, stale data after timeout, explicit access failure`, async () => {
    const data = { market, snapshot: 7, at: "2026-12-23T12:00:00Z", evidence_state: "ready",
      details_state: "pending", complete: true, rows: [] };
    const h = harness([data, 504, 403]);
    h.hook(market, true, 0, null);
    await flush();
    assert.deepEqual(h.calls, [{ market, saved: false }]);
    assert.equal(h.state().data.snapshot, 7);
    assert.equal(h.scheduled[0].delay, 12_000);
    h.scheduled.shift().callback();
    await flush();
    assert.deepEqual(h.calls[1], { market, saved: true });
    assert.equal(h.state().data.snapshot, 7);
    assert.equal(h.state().failed, true);
    h.scheduled.shift().callback();
    await flush();
    assert.equal(h.state().data, undefined);
    assert.equal(h.state().failed, true);
    h.stop();
  });
}

test("temporarily absent classifications preserve dated same-capture facts but never cross a revision", async () => {
  const base = { market: "india", snapshot: 17, at: "2026-12-23T12:00:00Z", enriched_at: "2026-12-23T12:05:00Z",
    evidence_state: "ready", details_state: "ready", action_state: "ready", bfs_state: "ready",
    history_state: "ready", history: [{day:"2026-12-23", value:100}],
    rows: [{listing:"NSE:ABC", facts:{cap:"Large cap"}, signal:{action:"Hold"}}] };
  const partial = { ...base, evidence_state:"unavailable", details_state:"pending", action_state:"pending",
    history_state:"pending", enriched_at:null, history:[], rows:[{listing:"NSE:ABC",facts:{},signal:null}] };
  const newer = {...partial, at:"2026-12-23T12:15:00Z"};
  const h = harness([base, partial, newer]);
  h.hook("india", true, 0, null);
  await flush();
  h.scheduled.shift().callback();
  await flush();
  assert.equal(h.state().data.rows[0].facts.cap, "Large cap");
  assert.equal(h.state().data.rows[0].signal.action, "Hold");
  assert.equal(h.state().data.enriched_at, base.enriched_at);
  assert.equal(h.state().data.history.length, 1);
  h.scheduled.shift().callback();
  await flush();
  assert.deepEqual(h.state().data.rows[0].facts, {});
  assert.equal(h.state().data.rows[0].signal, null);
  assert.equal(h.state().data.history.length, 0);
  h.stop();
});

test("automatic capture revision reads saved data first; explicit refresh admits new work", async () => {
  const first = { market:"india", snapshot:17, at:"2026-12-23T12:00:00Z", evidence_state:"ready" };
  const next = {...first, at:"2026-12-23T12:10:00Z"};
  const h = harness([first, next, next]);
  h.hook("india", true, 0, first.at);
  await flush();
  h.hook("india", true, 0, next.at);
  await flush();
  h.hook("india", true, 1, next.at);
  await flush();
  assert.deepEqual(h.calls.map(x=>x.saved), [false,true,false]);
  h.stop();
});


// Render the real components and real calculation helpers (no browser network).
function distributionModule(filename, overrides = {}) {
  const actualRequire = createRequire(import.meta.url);
  const source = readFileSync(new URL(`../app/console/dashboard/distributions/${filename}`, import.meta.url), "utf8");
  const output = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true, target: ts.ScriptTarget.ES2022,
  }}).outputText;
  const loaded = { exports: {} };
  new Function("exports", "module", "require", output)(loaded.exports, loaded, name => {
    if (Object.hasOwn(overrides, name)) return overrides[name];
    if (name.endsWith(".css")) return {};
    return actualRequire(name);
  });
  return loaded.exports;
}
const model = distributionModule("model.ts");
const { AllocationChart } = distributionModule("AllocationChart.tsx", {
  "./model": model, "next/dynamic": () => () => null,
  "@/components/shared/TradingViewSymbolLink": { TradingViewSymbolLink: () => null },
});
const { DistributionHistory } = distributionModule("DistributionHistory.tsx", {
  "./model": model, "../preferences": { useDashboardPreference: () => [true, () => {}] },
});

for (const style of ["Doughnuts", "100% bars", "Tables"]) {
  test(`${style}: broker USD and INR, dashboard INR, USD action basket, and masking`, () => {
    const common = {title:"Portfolio concentration", scope:"us", family:"positions", style,
      visible:true, basis:"value", cash:false, dates:"Saved capture",
      slices:[{label:"ABC", amount:6658.85, color:"#000", items:[]}]};
    const render = props => renderToStaticMarkup(React.createElement(AllocationChart, {...common, ...props}));
    const usd = render({currency:"us"});
    assert.match(usd, /\$6,658\.85/);
    assert.match(usd, />USD</);
    assert.doesNotMatch(usd, /₹/);
    for (const props of [{scope:"india", currency:"india"}, {scope:"us"}, {scope:"combined"}]) {
      assert.match(render(props), /₹0\.07L/);
      assert.match(render(props), /₹ Lacs/);
      assert.doesNotMatch(render(props), /\$6,658/);
    }
    assert.match(render({basket:true}), /\$6,658\.85/);
    const masked = render({currency:"us", visible:false});
    assert.doesNotMatch(masked, /6,658|₹0\.07/);
  });
}

test("allocation history never presents partial combined values or invents FX or cash", () => {
  const day = "2026-12-22", at = `${day}T12:00:00Z`;
  const india = {market:"india", history:[{day, at, cost:30000, value:40000, cash:1000}]};
  const us = {market:"us", history:[{day, at, cost:300, value:600, cash:10}], fx_history:{[day]:90}};
  const render = (data, cash = true) => renderToStaticMarkup(React.createElement(DistributionHistory, {data, basis:"value", cash, visible:true}));
  assert.match(render({india, us}), /₹0\.96L/); // (40000+1000)+(600+10)*90
  assert.match(render({india, us:{...us, fx_history:{}}}), /Verified USD\/INR rate missing/);
  assert.match(render({india}), /US saved holdings missing/);
  assert.doesNotMatch(render({india}), /India 100\.00%/);
  assert.match(render({india, us:{...us, history:[{...us.history[0], cash:null}]} }), /US saved cash missing/);
  assert.match(render({india, us:{...us, history:[{...us.history[0], cash:null}]} }, false), /₹0\.94L/);
});
