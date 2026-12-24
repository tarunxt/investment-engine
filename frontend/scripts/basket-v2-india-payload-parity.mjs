/** Run the actual mounted submission / reconciliation fixture twice with all
 * existing mocked safety scenarios. Compare complete payloads after validating
 * each attempt reference separately in the fixture; never contact a broker. */
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const fixture=path.join(path.dirname(fileURLToPath(import.meta.url)),'basket-submission-safety-playwright.mjs');
function run(view) {
  const result=spawnSync(process.execPath,[fixture],{env:{...process.env,BASKET_PARITY_VIEW:view,BASKET_US_ONLY:"false"},encoding:'utf8',timeout:240000,maxBuffer:16*1024*1024});
  if(result.status!==0)throw new Error(view+' native fixture did not pass: '+result.stderr+'\n'+result.stdout);
  const evidence=JSON.parse(result.stdout);
  assert.equal(evidence.presentation,view);
  assert.equal(evidence.realOrderRequests,0);
  assert.deepEqual(evidence.externalRequests,[]);
  return evidence;
}
const v1=run('v1'), v2=run('v2');
assert.deepEqual(v2.payloads,v1.payloads);
assert.ok(Object.keys(v1.payloads).length>=10);
function deterministic(results){
  return results.map(row=>row.mode==='two-page simultaneous admission'
    ? {mode:row.mode,totalMockCalls:row.totalMockCalls}
    : row);
}
assert.deepEqual(deterministic(v2.results),deterministic(v1.results));
assert.ok(v1.results.some(row=>row.mode==='us-native-final-preview' && row.realOrderRequests===0));
assert.ok(v1.results.some(row=>row.mode==='india-native-freeze' && row.retainedFreezeOnSwitch && row.realOrderRequests===0));
console.log(JSON.stringify({markets:['india','us'],modes:v1.results.map(row=>row.mode),exactPayloads:Object.keys(v1.payloads),generatedAttemptReferenceValidated:true,duplicateSafety:true,realOrderRequests:0},null,2));
