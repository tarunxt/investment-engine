import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../lib/rebalanceObservation.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
});
const exports = {};
const runs = "/backend-api/runs";
new Function("exports", "require", outputText)(exports, path => {
  assert.equal(path, "@/lib/urls");
  return { URLs: { runs: { list: () => runs } } };
});
const { observationIsPending, parseObservationCap, rebalanceObservationApi } = exports;

test("the observation cap accepts whole rupees and up to two decimal places within server bounds", () => {
  for (const [input, minimum, maximum, expected] of [
    ["  00045.50  ", 0.25, 1000, 45.5],
    [".25", 0.25, 1000, 0.25],
    ["1000", 0.25, 1000, 1000],
    ["0.01", 0.01, 0.01, 0.01],
    ["80.50", 80.5, 80.5, 80.5],
  ]) {
    assert.equal(parseObservationCap(input, minimum, maximum), expected, input);
  }
});

test("the observation cap fails closed for malformed amounts and unavailable or invalid bounds", () => {
  for (const input of ["", " ", "NaN", "Infinity", "1e2", "+2", "-3", "2,00", "1.", "0.020", "0.005"]) {
    assert.equal(parseObservationCap(input, 0.01, 1000), null, input);
  }
  for (const [input, minimum, maximum] of [
    ["0", 0, 1000],
    ["1000.01", 0.01, 1500],
    ["9.99", 10, 20],
    ["20.01", 10, 20],
    ["12", null, 20],
    ["12", 10, null],
    ["12", 20, 10],
    ["12", Number.NaN, 20],
    ["12", 10, Number.POSITIVE_INFINITY],
  ]) {
    assert.equal(parseObservationCap(input, minimum, maximum), null, String([input, minimum, maximum]));
  }
});

test("observation status reads and explicit launches use the exact baseline and portfolio routes", async () => {
  for (const [portfolio, baselineId] of [["india", 287], ["indmoney_us", 139]]) {
    const path = runs + "/scorecards/" + portfolio + "/attempts/" + baselineId + "/rebalance-observation";
    const requests = [];
    const idle = { observation: null };
    const queued = { observation: { baseline_id: baselineId, status: "queued" } };
    const client = {
      async get(...args) { requests.push(["GET", ...args]); return idle; },
      async post(...args) { requests.push(["POST", ...args]); return queued; },
    };
    const signal = new AbortController().signal;
    const api = rebalanceObservationApi(client, portfolio, baselineId);

    assert.deepEqual(requests, []);
    assert.equal(await api.read(signal), idle);
    assert.deepEqual(requests, [["GET", path, { signal, timeoutMs: 22_000 }]]);

    assert.equal(await api.start(24.5, signal), queued);
    assert.deepEqual(requests, [
      ["GET", path, { signal, timeoutMs: 22_000 }],
      ["POST", path, { max_cost_inr: 24.5 }, { signal, timeoutMs: 62_000 }],
    ]);
  }
});

test("a failed observation status read cannot dispatch a paid trial", async () => {
  const failure = Error("Controlled gateway timeout");
  const client = {
    async get() { throw failure; },
    async post() { assert.fail("Status read must not start a trial"); },
  };
  await assert.rejects(rebalanceObservationApi(client, "india", 287).read(), error => error === failure);
});

test("only queued and processing observation cases keep polling", () => {
  for (const state of ["queued", "processing"]) {
    assert.equal(observationIsPending(state), true, state);
  }
  for (const state of ["completed", "partial", "failed", "cancelled", "reconciliation", undefined]) {
    assert.equal(observationIsPending(state), false, state);
  }
});
