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
const { activePairRecovery, pairwiseOutputSummary, pairwiseIsActive, pairwiseTableRows, parsePairwiseBudget, unjudgedPairwiseRows } = exports;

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

test("both markets attribute eight missing-evidence comparisons once each", () => {
  for (const [venue, otherVenue] of [["NSE", "BSE"], ["NASDAQ", "NYSE"]]) {
    const missing = `${venue}:MISSING`;
    const opponents = Array.from({length: 8}, (_, i) => `${otherVenue}:OPP${i}`);
    const rows = [
      {listing: missing, comparisons: opponents.map(opponent => ({opponent, verdict: "UNKNOWN", evidence: []}))},
      ...opponents.map(listing => ({listing, comparisons: [{opponent: missing, verdict: "UNKNOWN", evidence: []}]})),
    ];
    const gaps = unjudgedPairwiseRows({rows, status: "partial", evidence_readiness: [
      {listing: missing, ready: false, reason: "Listing identity unresolved"},
    ]});
    assert.equal(gaps.length, 8);
    assert.deepEqual(new Set(gaps.map(gap => [gap["First listing"], gap["Second listing"]].find(listing => listing !== missing))), new Set(opponents));
    assert.ok(gaps.every(gap => gap.Reason === `${missing} · Listing identity unresolved`));
  }
});

test("pair diagnostics preserve specific failures, skip judged pairs and explain older gaps", () => {
  const a = "NSE:A", b = "NSE:B", c = "NSE:C", d = "NSE:D", e = "NSE:E", f = "NSE:F";
  const rows = [{listing: a, comparisons: [
    {opponent: b, verdict: "UNKNOWN"},
    {opponent: c, verdict: "UNKNOWN"},
    {opponent: d, verdict: "UNKNOWN", evidence: [{result: a}, {result: d}]},
    {opponent: e, verdict: "UNKNOWN", evidence: [{result: "UNKNOWN"}]},
    {opponent: f, verdict: "TIE"},
  ]}];
  const result = {rows, status: "partial",
    pair_diagnostics: [{pairs: [
      {pair: [b,a], reason: "invalid_citation"}, {pair: [a,b], reason: "invalid_citation"},
      {pair: [a,e], reason: "explicit_abstention"}, {pair: [a,f], reason: "missing_record"},
      {pair: [a,"NOT-SCHEDULED"], reason: "missing_record"},
    ]}],
    batch_diagnostics: [{pairs: [[b,a]], code: "assignment_missing"}],
  };
  const gaps = unjudgedPairwiseRows(result);
  assert.deepEqual(gaps.map(row => [row["Second listing"], row.Reason]), [
    [b, "Model comparison did not cite verified evidence · Saved model batch receipt missing"],
    [c, "Legacy gap · no pair-specific reason was saved"],
    [d, "Model votes had no majority"],
    [e, "Model abstained"],
  ]);
  assert.equal(unjudgedPairwiseRows({...result, status: "processing"})[1].Reason, "Awaiting a saved judgment");
  assert.deepEqual(unjudgedPairwiseRows({...result, rows: [{listing: a}]}), []);
});

test("available packets with no recorded batch give an evidence-only or dispatch reason", () => {
  const a = "NASDAQ:A", b = "NYSE:B";
  const result = {
    status: "unassessed", rows: [{listing: a, comparisons: [{opponent: b, verdict: "UNKNOWN"}]}],
    pair_counts: {jobs: 0}, evidence_readiness: [a, b].map(listing => ({listing, ready: true})),
  };
  assert.equal(unjudgedPairwiseRows(result)[0].Reason, "No model batch was recorded for this comparison");
  assert.equal(unjudgedPairwiseRows({...result, batch_diagnostics: [{code: "provider_unavailable"}]})[0].Reason,
    "Selected model was unavailable");
  assert.equal(unjudgedPairwiseRows({...result, errors: [{code: "dispatch_blocked", reason: "Estimate exceeds budget"}]})[0].Reason,
    "Estimate exceeds budget");
});
