import assert from "node:assert/strict";
import test from "node:test";
import { mergeExecutionStatus } from "../lib/mergeExecutionStatus.ts";

for (const market of ["India", "US"]) {
  const standard = { sequence: 194, displayedSequence: 194, revision: 3503, listingCount: 34, active: false, sourceFailed: false };
  test(market + " complete roster is green", () => assert.equal(mergeExecutionStatus(standard), "completed"));
  test(market + " partial roster remains green despite failed sources", () => assert.equal(mergeExecutionStatus({...standard, partialAdmitted:34, sourceFailed:true}), "completed"));
  test(market + " holdings-only saved roster remains green", () => assert.equal(mergeExecutionStatus({...standard, listingCount:25, partialAdmitted:25, sourceFailed:true}), "completed"));
  test(market + " stale receipt cannot turn a newer run green", () => assert.equal(mergeExecutionStatus({...standard, displayedSequence:195, partialAdmitted:34}), "idle"));
  test(market + " no valid roster is blocked", () => assert.equal(mergeExecutionStatus({...standard, listingCount:0, sourceFailed:true}), "failed"));
  test(market + " inconsistent partial admission count is blocked", () => assert.equal(mergeExecutionStatus({...standard, partialAdmitted:33}), "failed"));
  test(market + " absent receipt and failed source is blocked", () => assert.equal(mergeExecutionStatus({...standard, revision:null, listingCount:null, sourceFailed:true}), "failed"));
  test(market + " still running without receipt stays idle", () => assert.equal(mergeExecutionStatus({...standard, revision:null, listingCount:null, active:true, sourceFailed:true}), "idle"));
}
