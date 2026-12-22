import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import test from 'node:test';
// The history timeline is a separate renderer; include its regression in the required timing suite.
import './stage-timeline-interval.test.mjs';

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
// Execute the production pure calculations without a browser or provider calls.
const dateSource = read('../lib/datetime.ts').split('type FormatApiTimestampOptions')[0].replace('export function', 'function');
const dialogSource = read('../app/console/dashboard/_components/StageDurationBreakdownDialog.tsx');
const helpers = dialogSource.slice(dialogSource.indexOf('function parseTimestampMs'), dialogSource.indexOf('export function StageDurationBreakdownDialog'));
const { build, parse } = new Function(stripTypeScriptTypes(dateSource + helpers) + '\nreturn {build:buildDurationBreakdown,parse:parseTimestampMs};')();
const tileSource = read('../components/shared/WorkflowStageTile.tsx');
const tileHelpers = tileSource.slice(tileSource.indexOf('export function parseTimestampMs'), tileSource.indexOf('export function formatInrCost')).replaceAll('export function', 'function');
const tileDuration = new Function(stripTypeScriptTypes(tileHelpers) + '\nreturn formatDuration;')();
const workflowSource = read('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx');
const workflowTiming = workflowSource.slice(workflowSource.indexOf('function getWorkflowRunDuration'), workflowSource.indexOf('function getRunDuration'));
const workflowDuration = new Function(stripTypeScriptTypes(tileHelpers + workflowTiming) + `
  const COST_BEARING_STAGES = ['swing', 'technical', 'rebalance'];
  const activeExecution = status => status === 'processing';
  return getWorkflowRunDuration;
`)();
const captureSource = read('../components/screeners/FreshScanActivity.tsx');
const captureHelpers = captureSource.slice(captureSource.indexOf('export function captureTileStatus'),
  captureSource.indexOf('export function UnmatchedScanRows')).replaceAll('export function','function');
const {captureTileStatus, captureTileTiming} = new Function(stripTypeScriptTypes(captureHelpers) +
  '\nreturn {captureTileStatus,captureTileTiming};')();
const info = {state:'completed',startedAt:'2026-01-01T00:00:00Z',endedAt:'2026-01-01T00:03:00Z'};
const job = (id, start, end) => ({job:{id,status:'completed',provider:'Synthetic',model:'Fixture',created_at:start,updated_at:end}});

test('rule screener timing follows effective status and current receipt across retries', () => {
  const start='2026-12-22T16:26:00Z', finish='2026-12-22T16:29:00Z';
  const running={state:'running'}, queued={state:'queued'}, completed={state:'completed'};
  const row={status:'running',started_at:start};
  assert.deepEqual(captureTileTiming(running,row,99),{live:true,startedAt:start});
  const retry={...row,status:'queued',price_recovery:{next_retry_at:finish}};
  assert.deepEqual(captureTileTiming(captureTileStatus(queued,retry),retry,99),{live:true,startedAt:start});
  assert.deepEqual(captureTileTiming(queued,{...row,status:'queued'},99),{live:false});
  assert.deepEqual(captureTileTiming(running,{status:'running'},99),{live:true,startedAt:undefined});
  assert.deepEqual(captureTileTiming(running,{...row,status:'completed',finished_at:finish},99),{live:true,startedAt:undefined});
  for (const state of [completed,{state:'failed'}]) {
    assert.deepEqual(captureTileTiming(state,{...row,status:state.state,finished_at:finish},99),
      {live:false,startedAt:start,finishedAt:finish,seconds:undefined});
  }
  for (const tile of ['PlaybookScanTile','CsvScreenerTile']) {
    assert.match(read('../components/screeners/'+tile+'.tsx'),/\.\.\.captureTileTiming\(tileStatus, workflow/);
  }
});

test('naive UTC and offset-aware instants agree in every viewer timezone', () => {
  for (const zone of ['UTC','Asia/Kolkata','America/New_York']) {
    process.env.TZ = zone;
    assert.equal(parse('2026-01-01 00:00:00'),parse('2026-01-01T05:30:00+05:30'));
    assert.equal(build({...info,startedAt:'2026-01-01 00:00:00'},null,0).totalDuration,'00:03:00');
  }
});
test('negative intervals remain explicit in both the tile and popup', () => {
  const bad = {...info,endedAt:'2025-12-31T23:59:59Z'};
  assert.match(build(bad,null,0).totalDuration,/Invalid interval/);
  assert.match(tileDuration(bad.startedAt,bad.endedAt),/Invalid interval/);
});
test('an active browser clock behind the start is pending, while recorded errors remain visible', () => {
  const running = { ...info, state: 'running', endedAt: null };
  const activeJob = { job: { ...job(1, info.startedAt, null).job, status: 'processing' } };
  const beforeStart = Date.parse(info.startedAt) - 1000;
  const afterStart = Date.parse(info.startedAt) + 1000;
  const pending = build(running, { run_jobs: [activeJob] }, beforeStart);
  assert.equal(pending.totalDuration, 'Awaiting elapsed time');
  assert.equal(pending.steps[1].duration, 'Awaiting elapsed time');
  assert.equal(pending.steps.at(-1).duration, 'n/a');
  assert.equal(tileDuration(running.startedAt, null, beforeStart), 'Awaiting elapsed time');
  assert.equal(tileDuration(running.startedAt, null, afterStart), '00:00:01');
  assert.equal(build(running, null, afterStart).totalDuration, '00:00:01');
});
test('the workflow timer uses active elapsed time and excludes skipped and other-run stages', () => {
  const state = {
    swing: { ...info, workflowSequence: 12, totalLlms: 2 },
    technical: { state: 'completed', workflowSequence: 12, startedAt: '2026-01-01T00:25:00Z', endedAt: '2026-01-01T00:25:00Z' },
    rebalance: { ...info, workflowSequence: 11, totalLlms: 1, endedAt: '2026-01-01T00:45:00Z' },
  };
  assert.equal(workflowDuration(state, 12), '00:03:00');
  state.swing.state = 'running';
  state.swing.endedAt = '2025-12-31T23:59:00Z';
  assert.equal(workflowDuration(state, 12, Date.parse('2026-01-01T00:00:30Z')), '00:00:30');
});
test('parallel job rows are individual windows and the residual is unattributed', () => {
  const run={run_jobs:[job(1,'2026-01-01T00:00:00Z','2026-01-01T00:02:00Z'),job(2,'2026-01-01T00:00:30Z','2026-01-01T00:02:30Z')]};
  const saved=JSON.stringify(run);
  const result=build(info,run,0);
  assert.equal(result.totalDuration,'00:03:00');
  assert.deepEqual(result.steps.map(x=>x.duration),['00:00:00','00:02:00','00:02:00','00:00:30']);
  assert.match(result.steps.at(-1).label,/Unattributed/);
  assert.match(result.steps.at(-1).detail,/not a measured phase/);
  assert.equal(JSON.stringify(run),saved);
});
test('missing terminal updates never fall back to the current clock', () => {
  const result=build(info,{run_jobs:[job(1,'2026-01-01T00:00:00Z',null)]},Date.now());
  assert.equal(result.steps[1].duration,'n/a');
  assert.equal(result.steps.at(-1).duration,'n/a');
});
test('empty, missing, invalid and active stage timestamps preserve uncertainty', () => {
  for (const run of [null,{run_jobs:[]}]) {
    assert.equal(build({state:'completed'},run,Date.now()).totalDuration,'n/a');
    assert.equal(build(info,run,0).steps.filter(x=>x.duration==='Not recorded').length,2);
  }
  assert.equal(parse('invalid'),null);
  assert.equal(build({...info,endedAt:null},null,Date.now()).totalDuration,'n/a');
  assert.equal(build({...info,state:'processing',endedAt:null},null,Date.parse(info.endedAt)).totalDuration,'00:03:00');
});
test('negative job windows and phase gaps are never silently clamped', () => {
  const result=build(info,{run_jobs:[job(1,'2026-01-01T00:00:30Z','2026-01-01T00:00:29Z')]},0);
  assert.match(result.steps[1].duration,/Invalid interval/);
  const before=build(info,{run_jobs:[job(1,'2025-12-31T23:59:59Z','2026-01-01T00:04:00Z')]},0);
  assert.match(before.steps[0].duration,/Invalid interval/);
  assert.match(before.steps.at(-1).duration,/Invalid interval/);
});

test('capture precision preserves even subsecond negative intervals', () => {
  const precise = {...info,startedAt:'2026-01-01T00:00:00.900Z',endedAt:'2026-01-01T00:00:00.800Z'};
  assert.match(build(precise,null,0).totalDuration,/Invalid interval/);
  assert.match(tileDuration(precise.startedAt,precise.endedAt),/Invalid interval/);
});
