import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const exports = {};
const source = readFileSync(new URL("../lib/pairwisePresentation.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
new Function("exports", compiled)(exports);
const { activePairRecovery, pairwiseOutputSummary, pairwiseIsActive, pairwiseTableRows, parsePairwiseBudget } = exports;

test("every manifest listing remains visible in India and US through incremental and final coverage", () => {
  for (const [a, b, unknown] of [["NSE:A", "BSE:B", "NSE:X"], ["NASDAQ:A", "NYSE:B", "NYSE:X"]]) {
    const stocks = [{listing:a}, {listing:b}];
    const pending = pairwiseTableRows(undefined, stocks, true);
    assert.deepEqual(pending.map(row => [row.Listing, row.Status]), [[a, "Awaiting judgments"], [b, "Awaiting judgments"]]);

    const partial = {
      rows: [{listing:a, score:0, coverage:"Partial", valid:1, expected:2}, {listing:unknown, score:100, coverage:"Complete"}],
      evidence_readiness: [{listing:b, ready:false, reason:"Missing completed price sessions"}],
      recovery: {phase:"waiting for market evidence", status:"queued", listings:{[b]:{reason:"Candle gap",next_retry:1770000000}}},
    };
    const rows = pairwiseTableRows(partial, stocks, pairwiseIsActive(partial));
    assert.deepEqual(rows.map(row => row.Listing), [a,b]);
    assert.equal(rows[0]["Pairwise score /100"], 0);
    assert.equal(rows[0].Status, "Provisional");
    assert.equal(rows[1]["Pairwise score /100"], null);
    assert.equal(rows[1].Status, "Evidence unavailable");
    assert.equal(rows[1].Reason, "Candle gap");
    assert.equal(rows[1]["Next retry"], "2026-02-02T02:40:00.000Z");

    assert.equal(pairwiseTableRows({rows:[{listing:a, score:null, expected:0}]}, [{listing:a}], false)[0].Status,
      "No assigned opponents");
  }
});

test("a partial attempt retains recovery and does not advertise a terminal retry as active", () => {
  const pair_counts = {judged:2, expected:7};
  const recovery = {phase:"waiting for market evidence", status:"queued", next_at:100};
  const running = {id:11,status:"processing",pair_counts,recovery};
  const partial = {...running, status:"partial"};
  assert.equal(pairwiseOutputSummary(running, 22).preview, true);
  assert.equal(pairwiseOutputSummary(partial, 22).preview, false);
  assert.equal(pairwiseOutputSummary(partial, 22).recovery.phase, recovery.phase);
  assert.equal(pairwiseIsActive(partial), true);
  assert.equal(activePairRecovery({status:"failed",next_at:100}), false);
  assert.equal(pairwiseIsActive({...partial,recovery:{status:"completed",phase:"complete"}}), false);
});

test("the optional INR planning budget rejects invalid and rounded-down values", () => {
  assert.equal(parsePairwiseBudget(""), undefined);
  assert.equal(parsePairwiseBudget("20.10"), 20.1);
  assert.equal(parsePairwiseBudget("100000"), 100000);
  for (const invalid of ["0", "0.001", "100000.01", "-1", "1e2", "Infinity"]) {
    assert.throws(() => parsePairwiseBudget(invalid), /Pairwise planning budget/);
  }
});
