import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import test from 'node:test';
import ts from 'typescript';
const require=createRequire(import.meta.url);
function load(relative, names=[], bindings={}) {
  const source=readFileSync(new URL(relative,import.meta.url),'utf8');
  const ast=ts.createSourceFile(relative,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
  const nodes=ast.statements.filter(n=>!ts.isImportDeclaration(n)&&(!names.length||(ts.isFunctionDeclaration(n)&&names.includes(n.name?.text))||(ts.isVariableStatement(n)&&n.declarationList.declarations.some(d=>names.includes(d.name.getText(ast))))));
  const code=ts.transpileModule(nodes.map(n=>n.getText(ast)).join('\n')+(names.length?'\nexport {'+names.join(',')+'};':''),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
  const module={exports:{}};new Function('require','exports','module',...Object.keys(bindings),code)(require,module.exports,module,...Object.values(bindings));return module.exports;
}
const date=load('../lib/datetime.ts');
const workflowPath='../components/shared/WorkflowStageTile.tsx';
const ui=load(workflowPath,['stageErrorRows','getStageOutcome','hasStagePartialOutput','stageTileBorder','formatLlmCompletion','formatRecommendedStockProgress','getLlmStageTileRows','getActionablesStageTileRows','getIdleStageRows','LLM_STAGE_TILE_KEYS','formatBriefTileError','getStageTileError','getTileErrorDetail','isSheetExportError','isInsufficientBalanceError'],{...load('../lib/stageDiagnostic.ts'),...load('../lib/pairwisePresentation.ts'),technicalReason:load('../lib/technicalReason.ts').technicalReason,formatCompactStageTime:date.formatCompactStageTime,formatDuration:()=>null,formatRebalanceCost:load('../lib/rebalanceCost.ts').formatRebalanceCost});

test('Kite board shows synced holdings and the shared Rebalance count alongside independent score coverage', () => {
  const cards = load('../lib/independentScorecards.ts', ['cards','isCard']);
  const { kiteBoardRows } = load('../components/shared/WorkflowStageLedger.tsx', ['kiteBoardRows'], {
    isCard: cards.isCard, getIdleStageRows: ui.getIdleStageRows,
  });
  const rebalance = {state:'completed', workflowSequence:244, recommendedStocks:16};
  const values = (stage, info, source = rebalance) => Object.fromEntries(
    kiteBoardRows({stage, info, now:0}, source).map(row => [row.label, row.value]),
  );
  for (const count of [29, 0, null]) {
    assert.equal(values('sync', {portfolioStockCount:count})['Stocks synced'], String(count ?? 'n/a'));
  }
  for (const stage of cards.cards) {
    const info = {state:'failed', workflowSequence:244, recommendedStocks:0, evidenceCoverage:'0/16 scored', error:'Provider timeout'};
    const rows = values(stage, info);
    if (stage === 'technical') {
      assert.deepEqual(rows, values(stage, info, {...rebalance, recommendedStocks:0}));
      assert.equal(rows['Stocks recommended'], '0');
      assert.equal(rows.Error, 'Request timed out');
      continue;
    }
    assert.equal(rows['Stocks recommended'], '16');
    assert.equal(rows['Score coverage'], '0/16 scored');
    assert.equal(rows.Error, 'Request timed out');
    assert.equal(values(stage, info, {...rebalance, recommendedStocks:0})['Stocks recommended'], '0');
    assert.equal(values(stage, info, {...rebalance, workflowSequence:243})['Stocks recommended'], 'n/a');
    assert.equal(values(stage, info, {...rebalance, recommendedStocks:null})['Stocks recommended'], 'n/a');
  }
  assert.equal(values('swing', {recommendedStocks:9})['Stocks recommended'], '9');
});

test('stage timestamp matches requested IST 24-hour examples and preserves offset/naive-UTC parsing',()=>{
  assert.equal(date.formatCompactStageTime('2026-10-30T14:07:01Z'),'30 Oct 19:37');
  assert.equal(date.formatCompactStageTime('2026-10-30T14:13:52Z'),'30 Oct 19:43');
  assert.equal(date.formatCompactStageTime('2026-10-30 14:07:01'),'30 Oct 19:37');
  assert.equal(date.formatCompactStageTime('2026-10-30T19:37:01+05:30'),'30 Oct 19:37');
  assert.equal(date.formatCompactQuoteTime('2026-10-30T14:07:01Z'),'30 Oct: 19:37:01 IST');
  assert.match(date.formatApiTimestamp('2026-10-30T14:07:01Z'),/2026/);
});
test('stage timestamp handles local midnight, date/year/leap boundaries and absent/invalid dates',()=>{
  assert.equal(date.formatCompactStageTime('2026-12-31T18:30:59Z'),'01 Jan 00:00');
  assert.equal(date.formatCompactStageTime('2024-02-28T18:30:00Z'),'29 Feb 00:00');
  assert.equal(date.formatCompactStageTime('2026-10-30T18:29:59Z'),'30 Oct 23:59');
  for(const value of [null,undefined,'','invalid'])assert.equal(date.formatCompactStageTime(value),'Not available');
});
test('requested LLM examples count passed only, omit zero categories and retain nonzero failures',()=>{
  assert.equal(ui.formatLlmCompletion({totalLlms:2,completedLlms:2,passedLlms:2,partialLlms:0,failedLlms:0}),'2/2 (Passed:2)');
  assert.equal(ui.formatLlmCompletion({totalLlms:2,completedLlms:2,passedLlms:1,partialLlms:1,failedLlms:0}),'1/2 (Passed:1, Partial:1)');
  assert.equal(ui.formatLlmCompletion({totalLlms:3,completedLlms:3,passedLlms:1,partialLlms:1,failedLlms:1}),'1/3 (Passed:1, Partial:1, Failed:1)');
  assert.equal(ui.formatLlmCompletion({totalLlms:2,completedLlms:2,partialLlms:0,failedLlms:2}),'0/2 (Passed:0, Failed:2)');
  assert.equal(ui.formatLlmCompletion({totalLlms:2,completedLlms:2,partialLlms:2,failedLlms:0}),'0/2 (Passed:0, Partial:2)');
});
test('zero, unfinished and missing counts never become fabricated passes or hide known failures',()=>{
  assert.equal(ui.formatLlmCompletion({totalLlms:0}),'0/0 (Passed:0)');
  assert.equal(ui.formatLlmCompletion({}),'Not available');
  assert.equal(ui.formatLlmCompletion({totalLlms:2}),'?/2 (Passed:?, Unresolved:2)');
  assert.equal(ui.formatLlmCompletion({totalLlms:2,completedLlms:0}),'0/2 (Passed:0, Unresolved:2)');
  assert.equal(ui.formatLlmCompletion({totalLlms:2,passedLlms:1,partialLlms:0,failedLlms:0}),'1/2 (Passed:1, Unresolved:1)');
  assert.equal(ui.formatLlmCompletion({failedLlms:1}),'?/? (Passed:?, Failed:1)');
  assert.equal(ui.formatLlmCompletion({totalLlms:NaN,passedLlms:-1,failedLlms:1}),'?/? (Passed:?, Failed:1)');
});
test('every Stage tile adapter shares compact timestamps, count-only recommendations and unchanged error/partial evidence',()=>{
  const info={state:'completed',completedAt:'2026-10-30T14:07:01Z',startedAt:'2026-10-29T14:00:00Z',totalLlms:2,completedLlms:2,passedLlms:1,partialLlms:1,failedLlms:0,recommendedStocks:7,error:'Provider timeout',partialNotice:'One output is partially used'};
  const before=structuredClone(info);
  for(const portfolio of ['Zerodha','INDmoney'])for(const stage of ['sync','threats','swing','rebalance','technical','actionables']){
    const rows=ui.getIdleStageRows(stage,info,0);
    assert.equal(rows[0].value,'30 Oct 19:37',portfolio+' '+stage);
    if(stage!=='sync'){
      assert.equal(rows.find(r=>r.label==='Stocks recommended').value,'7');
      assert.equal(rows.find(r=>r.label==='Error').value,'Request timed out');
      assert.match(rows.find(r=>r.label==='Error').detail,/Provider timeout/);
      assert.match(rows.find(r=>r.label==='Error').detail,/One output is partially used/);
      assert.equal(rows.some(r=>r.label==='Partial use'),false);
    }
  }
  assert.deepEqual(info,before);
  for(const value of [null,undefined])assert.equal(ui.formatRecommendedStockProgress({recommendedStocks:value}),'n/a');
  assert.equal(ui.formatRecommendedStockProgress({recommendedStocks:0}),'0');
});

test('every stage combines partial and error details in a single concise Error row without changing evidence', () => {
  for (const stage of ['sync','threats','swing','rebalance','technical','actionables']) {
    const info={state:'failed',runStatus:'partial',partialLlms:1,error:'  Provider timeout: original long request diagnostic\nwith second line  ',partialNotice:'Original partial notice with available rows.',errorDetails:[{provider:'test',model:'test',jobId:3,runId:7,message:'original provider exception'}]};
    const before=structuredClone(info);
    const rows=ui.getIdleStageRows(stage,info,0), errors=rows.filter(row=>row.label==='Error');
    assert.equal(errors.length,1); assert.equal(rows.some(row=>row.label==='Partial use'),false);
    assert.equal(errors[0].value,'Request timed out');
    assert.equal(errors[0].detail, info.error+'\n\n'+info.partialNotice);
    assert.deepEqual(errors[0].errorDetails,info.errorDetails); assert.deepEqual(info,before);
    const partial=ui.getStageTileError({state:'completed',partialNotice:'LLM output is partially used: long original explanation.'});
    assert.equal(partial.value,'LLM output is partially used: long original explanation.'); assert.match(partial.detail,/long original explanation/);
  }
  assert.equal(ui.getStageTileError({state:'idle'}).value,'-');
  assert.equal(ui.getStageTileError({state:'completed',error:'None'}).value,'-');
  assert.equal(ui.getStageTileError({state:'completed',runStatus:'partial'}).value,'Partial output · saved run has no diagnostic');
  assert.match(ui.getStageTileError({state:'failed',errorDetails:[{message:'only diagnostic'}]}).detail,/only diagnostic/);
  for (const message of ['quota exceeded','Insufficient balance','authentication failed','invalid output contract','cancelled','unclassified failure']) {
    const words=ui.formatBriefTileError(message).split(/\s+/);assert.ok(words.length>=2&&words.length<=3,message);
  }
});


test('stage and run costs use rupees with the reference rate when FX is unavailable and distinguish partial coverage', () => {
  const { formatRebalanceCost, sumRebalanceCosts } = load('../lib/rebalanceCost.ts');
  const costs = [0.007272, 0.009695, 0.015806, 0.001431].map(costUsd => ({costUsd}));
  const row = ui.getLlmStageTileRows({state: 'completed', ...costs[0]}, 0).find(r => r.label === 'Cost incurred');
  assert.equal(row.value, '₹0.68 (est.)');
  assert.equal(formatRebalanceCost(sumRebalanceCosts(costs, 0)), '₹3.18 (est.)');
  assert.equal(formatRebalanceCost(sumRebalanceCosts(costs, 85)), '₹2.91 (est.)');
  assert.equal(formatRebalanceCost(sumRebalanceCosts([...costs, {}], 0)), '₹3.18 (partial estimate)');
  assert.equal(formatRebalanceCost({costUsd: 0}), '₹0.00 (est.)');
  assert.deepEqual(costs.map(cost => formatRebalanceCost(cost)), ['₹0.68 (est.)', '₹0.90 (est.)', '₹1.47 (est.)', '₹0.13 (est.)']);
  assert.equal(formatRebalanceCost({costUsd: 0.00001}), '<₹0.01 (est.)');
  assert.equal(formatRebalanceCost(sumRebalanceCosts([{costUsd: 1, costInr: 80}, {costUsd: 0.1}, {}], 90)), '₹89.00 (partial estimate)');
  assert.equal(formatRebalanceCost(sumRebalanceCosts([{}], 0)), 'Usage unavailable');
});

test('complete saved evidence can coexist with a historical execution error and different Stage 4 source', () => {
  const info={state:'idle',runStatus:'failed',lastRunId:537,error:'Cancelled by user',
    published:{output_id:447,run_id:539,covered:16,expected:16,used_output_id:433,final_id:450},evidenceCoverage:'16/16 stocks scored'};
  const rows=Object.fromEntries(ui.getLlmStageTileRows(info,0).map(r=>[r.label,r.value]));
  assert.equal(rows['Available output'],'#447 · run #539');
  assert.equal(rows['Recorded execution'],'#537 · failed');
  assert.equal(rows['Stage 4 used'],'Output #433 · final #450');
});

test('zero published coverage is unassessed even when a model job completed', () => {
  const {getStageOutcome}=load(workflowPath,['getStageOutcome','hasStagePartialOutput']);
  assert.equal(getStageOutcome({state:'idle',runStatus:'completed',published:{covered:0,expected:16}}),'unassessed');
});

test('unlaunched stages show only the current workflow and a verified zero worker count', () => {
  for (const stage of ['technical', 'threats', 'pairwise', 'actionables']) {
    const info = {state:'idle', workflowSequence:245, runStatus:'not started'};
    assert.deepEqual(ui.getIdleStageRows(stage, info, 0), [{label:'Workflow', value:'#245 · Not started'}]);
    assert.deepEqual(ui.getIdleStageRows(stage, {...info, runStatus:'interrupted before launch'}, 0), [
      {label:'Workflow',value:'#245 · Interrupted before launch'}, {label:'Model jobs launched',value:'0'},
    ]);
  }
});

test('running, partial and clean tiles have distinct presentation', () => {
  const running = {state:'running', partialLlms:1};
  const rows = Object.fromEntries(ui.getIdleStageRows('rebalance',running,0).map(row => [row.label,row.value]));
  assert.equal(rows['Cost incurred'],'Awaiting token usage · still running');
  assert.ok(rows['LLMs Used']);
  assert.equal(ui.stageTileBorder(running,'normal'),'normal');
  assert.match(ui.stageTileBorder({...running,state:'completed'},'normal'),/border-l-orange-600/);
  assert.equal(ui.getStageTileError({...running,state:'completed'}).value,'1 partial model response');
  assert.equal(ui.formatRecommendedStockProgress({recommendedStocks:28,commonStocks:11}),'28 (11 common)');
  for (const stage of ['sync','swing','technical','rebalance','threats','pairwise','actionables']) {
    assert.equal(ui.getIdleStageRows(stage,{state:'completed'},0).some(row => row.label==='Error'),false);
  }
});

test('Threats distinguishes returned rows, provisional scores and full assessment', () => {
  const info = {state:'completed', runStatus:'completed',threatCounts:{expected:34,returned:34,scored:0,complete:0,status:'unassessed'}};
  assert.equal(ui.getStageOutcome(info),'unassessed');
  const rows=ui.getLlmStageTileRows(info,0);
  assert.equal(rows.find(r=>r.label==='Model listings returned').value,'34');
  assert.equal(rows.find(r=>r.label==='Consolidated scores').value,'0/34');
  assert.equal(rows.find(r=>r.label==='Assessment').value,'Insufficient verified risk categories');
  assert.ok(!rows.some(r=>r.label==='Stocks recommended'));
  assert.equal(ui.getStageOutcome({...info,threatCounts:{...info.threatCounts,scored:34,status:'partial'}}),'partial');
});

test('a repaired Pairwise packet displays its own zero model cost and pending verdicts', () => {
  const rows=ui.getLlmStageTileRows({state:'idle',lastRunId:545,runStatus:'partial',partialNotice:'Previous output was partial',
    distinctModels:1,completedLlms:1,totalLlms:1,estimatedCostUsd:1,
    published:{output_id:479,run_id:null,used_output_id:463,final_id:468,covered:0,expected:561,
      pair_counts:{mode:'full',listings:34,ready:34,judged:0,eligible:561,returned:0,expected:561,jobs:0,complete_stocks:0,one_missing:0,both_missing:0}}},0);
  const values=Object.fromEntries(rows.map(r=>[r.label,r.value]));
  assert.equal(values['Cost incurred'],'₹0.00 · evidence only');
  assert.equal(values.Assessment,'Awaiting judgments');
  assert.equal(values['Stage 4 used'],'Output #463 · final #468');
  assert.equal(values.Error,undefined);
  assert.equal(values['Model coverage'],undefined);
});

test('Technical evidence recovery uses the saved job count even when a model was configured',()=>{
  const info={state:'running',totalLlms:1,published:{output_id:711,run_id:null,covered:0,expected:40,
    technical_counts:{expected:40,complete:0,provisional:0,insufficient:40,commentary:0}}};
  const rows=Object.fromEntries(ui.getLlmStageTileRows(info,0).map(r=>[r.label,r.value]));
  assert.equal(ui.getStageOutcome(info),'unassessed');
  assert.equal(rows['LLMs Used'],undefined);
  assert.equal(rows.Commentary,'No jobs dispatched');
  assert.equal(rows['Score Quality'],'0 complete · 0 provisional · 40 pending');
});

test('Technical coverage distinguishes successful annotations, unique prices, bullish scores and retries',()=>{
  const info={state:'completed',runStatus:'completed',partialNotice:'LLM output partial',
    published:{output_id:491,run_id:551,covered:18,expected:34,technical_counts:{expected:33,source_rows:34,
      complete:18,provisional:0,insufficient:15,commentary:34,bullish:6},technical_recovery:{state:'scheduled',next_retry:'2026-11-22T15:30:00Z',pending:{}}}};
  const rows=Object.fromEntries(ui.getLlmStageTileRows(info,0).map(r=>[r.label,r.value]));
  assert.equal(rows['Model rows'],'34/34');
  assert.equal(rows['Complete scores'],'18/33 unique listings');
  assert.equal(rows['Stocks recommended (Rebalance)'],undefined);
  assert.equal(rows['Stage 4 used'],undefined);
  assert.equal(rows['Bullish Technical scores'],'6 · complete score >55');
  assert.equal(rows['Evidence status'],'Evidence retry scheduled');
  assert.equal(rows['Error'],undefined);
  info.published.technical_counts.complete=33;
  assert.equal(ui.getIdleStageRows('technical',info,0).some(row=>row.detail),false);
  assert.equal(ui.getStageOutcome(info),'completed');
});

test('Pairwise workflow 247 distinguishes blocked inputs and eligible unjudged pairs',()=>{
  const info={state:'running',runStatus:'processing',published:{output_id:494,run_id:null,covered:0,expected:561,
    used_output_id:494,final_id:498,pair_counts:{mode:'full',ready:18,listings:34,judged:0,eligible:153,
      expected:561,returned:0,jobs:0,one_missing:288,both_missing:120,complete_stocks:0}}};
  assert.equal(ui.getStageOutcome(info),'unassessed');
  const rows=Object.fromEntries(ui.getLlmStageTileRows(info,0).map(r=>[r.label,r.value]));
  assert.equal(rows['Recorded execution'],'Evidence only');
  assert.equal(rows['Ready to judge'],'153 pairs · 408 blocked');
  const final=ui.getActionablesStageTileRows({state:'completed',finalSummary:{pairwise:{
    used:494,judged:0,expected:561,completed_output:510}}});
  assert.match(final.find(r=>r.label==='Pairwise input').value,/Pending.*0\/561.*#494.*#510/);
});

test('an evidence-only Threats attempt explains its own threshold and a saved final reports numeric coverage',()=>{
  const published={output_id:533,run_id:null,covered:0,expected:34};
  const rows=ui.getLlmStageTileRows({state:'idle',published,threatCounts:{expected:34,returned:0,scored:0,complete:0,status:'unassessed'}},0);
  assert.equal(rows.find(r=>r.label==='Assessment').value,'No consolidated scores yet · see category evidence');
  const final=ui.getActionablesStageTileRows({state:'completed',finalSummary:{assessed:34,complete:0,scored:32,blocked:34}});
  assert.equal(final.find(r=>r.label==='Listings with a final score').value,'32/34');
  assert.equal(final.find(r=>r.label==='Complete scorecard coverage').value,'0/34');
});

test('an independent saved final shows its own coverage without a Rebalance input row', () => {
  const info = {
    state: 'partial',
    frozenFinal: {schema: 'independent-scorecards-v1', final_id: 2010, workflow_sequence: 316},
    finalSummary: {id: 2010, assessed: 286, complete: 284, scored: 284, rebalance_output: null},
  };
  const rows = Object.fromEntries(ui.getActionablesStageTileRows(info).map(row => [row.label, row.value]));
  assert.equal(rows['Rebalance inputs'], undefined);
  assert.equal(rows['Complete scorecard coverage'], '284/286');
  assert.equal(rows['Assessment'], 'Incomplete scorecard coverage');
  assert.equal(rows['Tight Base chart evidence'], undefined);
});

test('chart qualification is distinct from complete scorecard coverage on a saved final', () => {
  const finalSummary = {
    id: 401, assessed: 6, complete: 5, scored: 6,
    contributors: {'tight-base-scorecard': {output_id: 102, listings: 6}},
  };
  const display = (tight_base_chart) => Object.fromEntries(ui.getActionablesStageTileRows({
    state: 'partial', finalSummary: {...finalSummary, tight_base_chart},
  }).map(row => [row.label, row]));
  const verified = display({verified: 1, csv_only: 5, unknown: 0});
  assert.equal(verified['Complete scorecard coverage'].value, '5/6');
  assert.equal(verified['Tight Base chart evidence'].value, '1 chart-qualified · 5 CSV-only');
  assert.match(verified['Tight Base chart evidence'].detail, /#102/);
  assert.equal(display({verified: 0, csv_only: 2, unknown: 1})['Tight Base chart evidence'].value,
    '0 chart-qualified · 2 CSV-only · 1 unknown');
  for (const missing of [undefined, {verified: 0, csv_only: 0, unknown: 6}]) {
    assert.equal(display(missing)['Tight Base chart evidence'].value, 'Not recorded');
  }
});

test("Threats tile tracks pending table rows separately from paid assignments and verified cells", () => {
  const info = {state:"idle", published:{output_id:600,run_id:null,covered:0,expected:19,preview:true},
    threatCounts:{expected:19,rendered:19,assigned:7,returned:3,verified_cells:4,scored:0,complete:0,status:"processing"}};
  assert.equal(ui.getStageOutcome(info), "running");
  const rows = Object.fromEntries(ui.getLlmStageTileRows(info,0,"threats").map(row=>[row.label,row.value]));
  assert.equal(rows["Table rows"], "19/19");
  assert.equal(rows["Model listings returned"], "3/7 assigned");
  assert.equal(rows["Verified category cells"], "4/152");
  assert.equal(rows["Consolidated scores"], "0/19");
  assert.equal(rows.Assessment, "In progress");
  assert.notEqual(rows["Cost incurred"], "₹0.00 · evidence only");
});

test("Pairwise progress names batches separately and a running tile reports the known cost", () => {
  const info = {state:"running",totalLlms:15,distinctModels:1,passedLlms:2,costInr:2.32,costIncomplete:true};
  const rows = Object.fromEntries(ui.getLlmStageTileRows(info,0,"pairwise").map(row=>[row.label,row.value]));
  assert.match(rows["Model batches"],/2\/15/);
  assert.equal(rows["Model coverage"],"15 jobs · 1 distinct model");
  assert.match(rows["Cost incurred"],/₹2\.32.*still running/);
});


test('cause borders distinguish saved coverage, handoff, terminal failure and recovery', () => {
  const {stageDiagnostic}=load('../lib/stageDiagnostic.ts');
  const diagnose=info=>stageDiagnostic(info,ui.getStageOutcome(info));
  for(const [info, family, label] of [
    [{published:{run_id:591,expected:85,counts:{assessed:51,complete:1,unassessed:34},leading_factor:'fundamentals-short'}},'evidence','Fundamentals missing'],
    [{threatCounts:{expected:85,scored:1,complete:0,status:'partial'}},'evidence','Risk coverage low'],
    [{finalSummary:{assessed:85,complete:0,rebalance_output:null}},'dependency','Rebalance input missing'],
    [{frozenFinal:{schema:"independent-scorecards-v1"},finalSummary:{assessed:286,complete:284,rebalance_output:null}},'dependency','Incomplete scorecard coverage'],
    [{runStatus:'partial',error:'Partial output · row_width: expected 29 cells'},'validation','Rows rejected'],
    [{state:'failed',error:'No verified all-in INR ceiling; dispatch declined'},'failure','Spend limit blocked dispatch'],
    [{state:'running',runStatus:'confirming execution'},'recovery','Confirming execution'],
    [{runStatus:'cancelled'},'neutral','Cancelled'],
    [{runStatus:'partial',partialNotice:'The pasted current value does not fully reconcile with parsed holdings totals.'},'validation','Portfolio totals differ'],
    [{runStatus:'partial'},'neutral','Partial output · saved run has no diagnostic'],
  ]) {
    const cause=diagnose({state:'completed',...info});
    assert.equal(cause?.family,family);
    assert.equal(cause?.label,label);
  }
  for(const info of [
    {state:'completed',recommendedStocks:0,finalSummary:{assessed:85,complete:85}},
    {state:'completed',failedLlms:1,published:{run_id:1,covered:340,expected:340,pair_counts:{judged:340,expected:340,errors:0}}},
  ]) assert.equal(diagnose(info),null);
});

test('the tile credits the output used in the saved Final after another attempt is published', () => {
  const { StageStatusIcon } = load(workflowPath, ['StageStatusIcon'], { StageOutcomeIcon: () => null });
  const { renderToStaticMarkup } = require('react-dom/server');
  const info = { published: { output_id: 1039, used_output_id: 1028, final_id: 1036 } };
  const final = { id: 1036, contributors: { pairwise: { output_id: 1028, listings: 82 } } };
  const render = card => renderToStaticMarkup(StageStatusIcon({ info, card, final }));
  assert.match(render('pairwise'), /Output #1028 contributed scores for 82 listings to Final #1036/);
  assert.doesNotMatch(render('threats'), /contributed scores/);
});


test('shared US directory failures are not mislabelled as request or LLM timeouts', () => {
  const actual = 'US listing universe unavailable; no trusted complete snapshot. Nasdaq/NASDAQ: timeout; SEC: Incomplete SEC listing directory';
  assert.equal(ui.formatBriefTileError(actual), 'US listing directory unavailable');
  assert.equal(ui.getTileErrorDetail(actual), actual);
  assert.equal(ui.formatBriefTileError('Provider timeout'), 'Request timed out');
  assert.equal(ui.formatBriefTileError('Market-data scan failed (TimeoutError).'), 'Request timed out');
});


test('degraded merge and final are partial, while original source outcomes and other displayed runs stay independent', () => {
  const marker={analysis_only:true,status:'partial'};
  const original={state:'failed',workflowSequence:192,stage2Partial:marker,error:'timeout'};
  assert.equal(ui.getStageOutcome(original),'failed');
  assert.equal(ui.getStageOutcome({...original,state:'completed',error:undefined}),'completed');
  assert.equal(ui.getStageOutcome({...original,runStatus:'PARTIAL / ANALYSIS-ONLY'}),'partial');
  assert.equal(ui.getStageOutcome({...original,state:'completed',frozenFinal:{final_id:7},finalSummary:{assessed:24,complete:24}}),'partial');
  const {sameSequencePartial}=load('../components/shared/WorkflowStageLedger.tsx',['sameSequencePartial']);
  assert.equal(sameSequencePartial(original,192),marker);
  for(const sequence of [191,193,undefined,null]) assert.equal(sameSequencePartial(original,sequence),undefined);
});
