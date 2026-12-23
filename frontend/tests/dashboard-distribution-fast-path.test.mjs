import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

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
