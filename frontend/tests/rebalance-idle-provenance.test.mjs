import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
// All run/job/workflow IDs, timestamps and counts below are arbitrary synthetic fixtures.
// Execute the real read-only hydration callback against synthetic API results.
const source = readFileSync(process.env.A7_L05_SOURCE ?? new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx', import.meta.url), 'utf8');
const functions = ['summarizeAutoRebalanceHistoryStage', 'getAutoRebalanceSummaryNumber', 'getLatestAutoRebalanceHistoryItem'].map(name => {
  const start = source.indexOf(`function ${name}(`);
  return source.slice(start, source.indexOf('\nfunction ', start + 1));
});
const start = source.indexOf('  const loadLatestIdleStageInfo = useCallback(async () => {');
const code = ts.transpileModule([...functions, source.slice(start, source.indexOf('\n  useEffect(() => {', start)), 'return loadLatestIdleStageInfo;'].join('\n'), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
const mergeCode = readFileSync(new URL('../lib/stockFlowEvidence.ts', import.meta.url), 'utf8').split('export function mergeStageEvidence')[1];
const mergeStageEvidence = new Function(ts.transpileModule('function mergeStageEvidence' + mergeCode + '\nreturn mergeStageEvidence;', { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText)();
const stages = ['sync', 'threats', 'swing', 'rebalance', 'technical', 'actionables'];
const oldTime = '2026-10-30T12:00:00Z', newTime = '2026-11-01T12:00:00Z';
const record = (status, count) => ({ portfolio: 'india', sequence: 7, created_at: newTime, updated_at: newTime, completed_at: newTime, stages: [{ stage: 'actionables', status, started_at: newTime, completed_at: newTime, run_id: 10, job_id: 20, provider_count: 2, completed_provider_count: 1, failed_provider_count: 1, partial_provider_count: 0, estimated_cost: 0, summary: { recommended_stocks: count } }] });
async function hydrate({ runs = [], histories = [], usHistories = [], initial, historyFailure, snapshot, snapshotHistory = snapshot ? [snapshot] : [], runningPortfolio = null, executing = false, readBarrier, generation = {current:0}, onError = () => {} } = {}) {
  let states = initial ?? Object.fromEntries(['zerodha', 'indmoneyUs'].map(market => [market, Object.fromEntries(stages.map(stage => [stage, { state: 'idle' }]))]));
  const apiService = Object.fromEntries(['zerodhaPortfolioOverview', 'indmoneyUsPortfolioOverview', 'zerodhaThreatsLatest', 'indmoneyUsThreatsLatest'].map(key => [key, async () => ({})]));
  apiService.zerodhaPortfolioOverview = apiService.indmoneyUsPortfolioOverview = async () => ({latest: snapshot, history: snapshotHistory});
  apiService.getAutoRebalanceHistory = async market => { await readBarrier; if (historyFailure) throw historyFailure; return { items: market === 'india' ? histories : usHistories }; };
  const context = {
    scorecardApi: () => ({ coverage: async () => ({ cards: {} }) }),
    setIndiaHistoryReady: () => {}, setLatestIndiaWorkflow: () => {}, setUsHistoryReady: () => {}, setLatestUsWorkflow: () => {}, setSavedRunCosts: () => {}, setWorkflowHistoryError: onError, normalizeError: error => error.message,
    runningPortfolios:{[runningPortfolio]:true}, workflowExecution:{current:{zerodha:{executing},indmoneyUs:{executing:false}}},
    runtimeOwner: {}, isCurrentWorkflowOwner: () => true, savedStageReadGeneration: generation,
    apiService, fetchDashboardRecentFullRuns: async () => runs, useCallback: fn => fn, usdInrRate: 1,
    getLatestStageRun: (rows, stage, market) => rows.find(row => row.stage === stage && row.market === market),
    getLatestMatchingRebalanceRuns: (rows, market) => rows.filter(row => row.stage === 'rebalance' && row.market === market),
    getLatestRunTimestamp: run => run.updated_at, parseTimestampMs: time => Date.parse(time ?? '') || 0,
    buildConsensusRows: rows => rows.flatMap(row => Array.from({length: row.stocks ?? 0}, () => ({}))),
    swingRecommendationCounts: () => ({recommendedStocks:2,commonStocks:1}), countUniqueStocksFromRun: run => run.stocks,
    summarizeRunForIdleTile: run => run ? { completedAt: run.updated_at, runStatus: run.status, lastRunId: run.id, evidence:{kind:'saved',references:[`Run #${run.id}`]} } : {},
    withInrCost: value => value,
    mergeStageEvidence,
    STAGE_ORDER: stages, setStates: updater => { states = updater(states); },
  };
  await new Function(...Object.keys(context), code)(...Object.values(context))();
  return states;
}
test('failed technical timestamp and historical count sources remain explicit after repeated hydration', async () => {
  const runs = [{id: 101, market: 'us', stage: 'rebalance', status: 'completed', updated_at: oldTime, stocks: 11}, {id: 102, market: 'us', stage: 'technical', status: 'failed', updated_at: newTime, stocks: null}];
  const before = structuredClone(runs), result = await hydrate({runs}), summary = result.indmoneyUs.actionables;
  assert.equal(summary.state, 'idle');
  assert.equal(summary.evidence.kind, 'derived');
  assert.equal(summary.recommendedStocks, 11);
  assert.ok(summary.evidence.references.some(value => value.includes('Timestamp source: run #102 · failed')));
  assert.ok(summary.evidence.references.some(value => value.includes('Stock-count source: run #101 · completed')));
  assert.deepEqual(runs, before);
  assert.deepEqual(await hydrate({runs}), result);
});
test('Zerodha tiles require saved workflow history before showing standalone model runs', async () => {
  const run = {id: 105, market: 'india', stage: 'technical', status: 'completed', updated_at: newTime, stocks: 4};
  const { zerodha } = await hydrate({runs: [run]});
  assert.equal(zerodha.technical.lastRunId, undefined);
  assert.equal(zerodha.actionables.evidence, undefined);
});
test('saved final record preserves its own workflow, job, zero, partial and terminal status', async () => {
  for (const [status, count] of [['completed', 0], ['partial', 3], ['failed', null], ['interrupted', null]]) {
    const histories = [record(status, count)], before = structuredClone(histories);
    const result = (await hydrate({histories})).zerodha.actionables;
    assert.equal(result.evidence.kind, 'saved');
    assert.equal(result.runStatus, status);
    assert.equal(result.recommendedStocks ?? null, count);
    assert.ok(result.evidence.references.some(value => value.includes('india workflow #7')));
    assert.ok(result.evidence.references.includes('Job #20'));
    assert.deepEqual(histories, before);
  }
});
test('missing evidence stays unknown and hydration cannot overwrite an active failed stage', async () => {
  const result = await hydrate();
  assert.equal(result.zerodha.actionables.completedAt ?? null, null);
  assert.equal(result.zerodha.actionables.recommendedStocks ?? null, null);
  assert.equal(result.zerodha.actionables.evidence, undefined);
  result.zerodha.technical = { state: 'failed', lastRunId: 301, error: 'Synthetic timeout' };
  const reloaded = await hydrate({initial: result});
  assert.deepEqual(reloaded.zerodha.technical, result.zerodha.technical);
});

test('default reconciliation remains unchanged and newer derivation can supersede older saved final', () => {
  const observed = {completedAt: newTime, evidence: {kind: 'derived'}};
  const saved = {completedAt: newTime, evidence: {kind: 'saved'}};
  assert.equal(mergeStageEvidence(observed, saved).evidence.kind, 'derived');
  assert.equal(mergeStageEvidence(observed, saved, true).evidence.kind, 'saved');
  assert.equal(mergeStageEvidence(observed, {...saved, completedAt: oldTime}, true).evidence.kind, 'derived');
});

test('history read failure is unavailable and cannot replace saved evidence with empty history', async () => {
  const initial = await hydrate({histories: [record('completed', 3)]});
  let error;
  for (const [message, expected] of [
    ['Workflow schema is not ready', 'Saved workflow history unavailable: Workflow schema is not ready'],
    ['The backend did not respond in time (18 seconds). Please retry.', 'Saved workflow history unavailable: The backend did not respond in time (18 seconds).'],
    ['Please retry.', 'Saved workflow history unavailable.'],
  ]) {
    const result = await hydrate({initial, historyFailure: Error(message), onError: value => {error=value;}});
    assert.equal(error, expected);
    assert.deepEqual(result, initial);
  }
  await hydrate({initial, onError: value => {error=value;}});
  assert.equal(error, null);
});

test('a newer successful stage replaces old errors, but stale evidence does not', async () => {
  const initial = await hydrate();
  initial.indmoneyUs.technical = {state:'failed', completedAt:oldTime, runStatus:'failed', partialNotice:'old partial', error:'old failure', errorDetails:[{ message:'old failure' }], lastRunId:15};
  const run = {id:16, market:'us', stage:'technical', status:'completed', updated_at:newTime};
  const result = await hydrate({initial, runs:[run], snapshot:{holdings_count:0, captured_at:newTime}});
  assert.equal(result.indmoneyUs.technical.lastRunId, 16);
  assert.equal(result.indmoneyUs.technical.error, undefined);
  assert.equal(result.indmoneyUs.technical.errorDetails, undefined);
  assert.equal(result.indmoneyUs.technical.partialNotice, undefined);
  assert.equal(result.indmoneyUs.sync.portfolioStockCount, 0);
  const stale = await hydrate({initial: result, runs:[{...run, id:15, status:'failed', updated_at:oldTime}]});
  assert.deepEqual(stale.indmoneyUs.technical, result.indmoneyUs.technical);
});


test('history cannot refill upcoming or failed stages while local or restored execution is active', async () => {
  for (const active of [{executing:true}, {runningPortfolio:'zerodha'}]) {
    const initial = await hydrate();
    initial.zerodha.technical = {state:'failed', error:'Current failure', lastRunId:300};
    const before = structuredClone(initial);
    const result = await hydrate({...active, initial, histories:[record('completed', 3)], snapshot:{holdings_count:5, captured_at:newTime}});
    assert.deepEqual(result.zerodha, before.zerodha);
    const idle = await hydrate({initial:result, histories:[record('completed',3)]});
    assert.equal(idle.zerodha.actionables.evidence.kind, 'saved');
  }
});

test('INDmoney sync reload uses the count recorded by the saved stage', async () => {
  const history = record('completed', null);
  history.portfolio = 'indmoney_us';
  history.stages[0].stage = 'sync';
  history.stages[0].summary = { portfolio_stock_count: 18 };
  const result = await hydrate({ usHistories: [history] });
  assert.equal(result.indmoneyUs.sync.portfolioStockCount, 18);
});

test('INDmoney stages with missing audit records do not inherit older workflow results', async () => {
  const first = { ...record('completed', 9), portfolio: 'indmoney_us' };
  const previous = await hydrate({ usHistories: [first] });
  assert.equal(previous.indmoneyUs.actionables.recommendedStocks, 9);

  const latest = { ...first, sequence: 8, stages: [{ ...first.stages[0], stage: 'technical', status: 'partial' }] };
  const { indmoneyUs } = await hydrate({ initial: previous, usHistories: [latest, first] });
  assert.equal(indmoneyUs.technical.workflowSequence, 8);
  assert.equal(indmoneyUs.technical.runStatus, 'partial');
  assert.deepEqual(indmoneyUs.actionables, {
    workflowSequence: 8,
    runStatus: 'no saved stage record',
    state: 'idle',
  });
});

test('an older active INDmoney sync recovers its count from one matching snapshot', async () => {
  const initial = await hydrate();
  initial.indmoneyUs.sync = { state: 'completed', completedAt: oldTime };
  const snapshot = { holdings_count: 24, captured_at: newTime };
  const captured = { holdings_count: 18, captured_at: oldTime };
  const opts = { initial, snapshot, runningPortfolio: 'indmoneyUs' };
  const restored = await hydrate({ ...opts, snapshotHistory: [snapshot, captured] });
  assert.deepEqual(restored.indmoneyUs.sync, { ...initial.indmoneyUs.sync, portfolioStockCount: 18 });
  for (const snapshotHistory of [[snapshot], [snapshot, captured, { ...captured, holdings_count: 21 }]]) {
    const unavailable = await hydrate({ ...opts, snapshotHistory });
    assert.deepEqual(unavailable.indmoneyUs.sync, initial.indmoneyUs.sync);
  }
});

test('starting each run clears every old evidence field before acknowledgement', () => {
  const start = source.indexOf('  const resetPortfolio = useCallback(');
  const resetSource = source.slice(start, source.indexOf('\n  const completeSkippedStage', start));
  let states = Object.fromEntries(['zerodha','indmoneyUs'].map(portfolio => [portfolio,Object.fromEntries(stages.map(stage => [stage,{state:'failed',error:'Old failure',errorDetails:[{}],lastRunId:22,completedAt:oldTime,recommendedStocks:4,evidence:{kind:'saved'}}]))]));
  const generation = {current:4};
  const reset = new Function('useCallback','setStates','STAGE_ORDER','savedStageReadGeneration','setWorkflowHistoryError',ts.transpileModule(resetSource+'\nreturn resetPortfolio;', {compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText)(fn=>fn,fn=>{states=fn(states)},stages,generation,()=>{});
  for (let run=0;run<2;run++) {
    reset('zerodha');
    for (const stage of stages) assert.deepEqual(states.zerodha[stage],{state:'idle'});
    states.zerodha.swing={state:'failed',error:'Current failure',lastRunId:run+100};
  }
  assert.equal(generation.current,6);
  assert.equal(states.indmoneyUs.swing.error,'Old failure');
});


test('a pre-start history request cannot apply after reset invalidates its generation', async () => {
  let release;
  const readBarrier=new Promise(resolve=>{release=resolve;});
  const generation={current:0};
  const initial=await hydrate();
  const pending=hydrate({initial,histories:[record('completed',3)],readBarrier,generation});
  generation.current+=1; // The same synchronous invalidation performed by resetPortfolio.
  release();
  assert.deepEqual(await pending,initial);
});


test('restoring an older active cache keeps exact polling identity and real terminal failures', () => {
  const start=source.indexOf('function restoreCurrentWorkflowStages(');
  const body=source.slice(start,source.indexOf('\nfunction ',start+1));
  const restore=new Function('STAGE_ORDER',ts.transpileModule(body+'\nreturn restoreCurrentWorkflowStages;', {compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText)(stages);
  const old=Object.fromEntries(stages.map(stage=>[stage,{state:'idle',error:'Old failure',lastRunId:33,recommendedStocks:99}]));
  old.swing={...old.swing,state:'running',activeRunId:400,startedAt:newTime,runStatus:'processing'};
  old.threats={state:'failed',error:'Current failure',errorDetails:[{message:'Current failure',jobId:501}],lastRunId:401};
  old.technical.state='queued';
  const restored=restore(old);
  assert.deepEqual(restored.swing,{state:'running',activeRunId:400,startedAt:newTime,runStatus:'processing'});
  assert.deepEqual(restored.threats,old.threats);
  assert.deepEqual(restored.technical,{state:'queued'});
  assert.deepEqual(restored.rebalance,{state:'idle'});
});

test('older stage summaries recover coverage only from the exact saved source', () => {
  const observed = {completedAt: oldTime, jobId: 31, lastRunId: 20, evidenceCoverage: '0/120 rows accepted', distinctModels: 1};
  const same = mergeStageEvidence(observed, {completedAt: newTime, jobId: 31, lastRunId: 20}, true);
  assert.equal(same.evidenceCoverage, observed.evidenceCoverage);
  assert.equal(same.distinctModels, 1);
  const other = mergeStageEvidence(observed, {completedAt: newTime, jobId: 32, lastRunId: 21}, true);
  assert.equal(other.evidenceCoverage, undefined);
  assert.equal(other.distinctModels, undefined);
});

test('Stage 4 uses the matching final publication and shows the analysis-only order gate', () => {
  const tile = readFileSync(new URL('../components/shared/WorkflowStageTile.tsx', import.meta.url), 'utf8');
  const start = tile.indexOf('export function getActionablesStageTileRows(');
  const end = tile.indexOf('export function getIdleStageRows(', start);
  assert.ok(start >= 0 && end > start);
  const code = tile.slice(start, end).replace('export function', 'function');
  const compiled = ts.transpileModule(code + '\nreturn getActionablesStageTileRows;', {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const rows = new Function('formatCompactStageTime', 'stageErrorRows', compiled)(timestamp => timestamp, () => []);
  const summary = { id: 2, assessed: 1, complete: 1, holds: 0, eligible: 0, blocked: 1 };
  const published = rows({ completedAt: oldTime, finalSummary: { ...summary, published_at: newTime, analysis_only: true } });
  assert.deepEqual(published[0], { label: 'Final published', value: newTime });
  assert.equal(published.find(row => row.label === 'Order readiness').value, 'Analysis only · orders blocked');
  const historical = rows({ completedAt: oldTime, finalSummary: summary });
  assert.deepEqual(historical[0], { label: 'Workflow stage time', value: oldTime });
  assert.equal(historical.find(row => row.label === 'Order readiness').value, 'Check Final Basket');
  const ledger = readFileSync(new URL('../components/shared/WorkflowStageLedger.tsx', import.meta.url), 'utf8');
  const compact = ledger.match(/const compactFields = new Set\(\[([\s\S]*?)\]\);/);
  assert.ok(compact);
  for (const {label} of [published[0], historical[0]]) {
    assert.ok(compact[1].includes(JSON.stringify(label)), `${label} must remain visible on the collapsed tile`);
  }
});
