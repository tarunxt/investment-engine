import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
import * as React from 'react';
import * as jsxRuntime from 'react/jsx-runtime';
import * as icons from 'lucide-react';
import { renderToStaticMarkup } from 'react-dom/server';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const modules = { react: React, 'react/jsx-runtime': jsxRuntime, 'lucide-react': icons, '@/lib/utils': { cn: (...args) => args.filter(x => typeof x === 'string').join(' ') } };
function load(source, bindings = {}) {
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const exports = {};
  new Function('exports', 'require', ...Object.keys(bindings), compiled)(exports, name => {
    assert.ok(modules[name], `Unexpected runtime import: ${name}`);
    return modules[name];
  }, ...Object.values(bindings));
  return exports;
}
const readiness = modules['@/lib/rebalanceReadiness'] = load(read('../lib/rebalanceReadiness.ts'));
modules['@/lib/llmInternetAccess'] = load(read('../lib/llmInternetAccess.ts'));
const { RebalanceReadiness } = load(read('../app/console/_components/RebalanceReadiness.tsx'));
const { LlmModelSelectionPanel } = load(read('../components/shared/LlmModelSelectionPanel.tsx'));
const base = { market: 'india', loading: false, error: null, portfolio: { holdings: [{ symbol: 'FIXTURE' }] }, threats: { status: 'completed', report: { raw_markdown: 'Saved fixture report' } }, selectedSwingCount: 1, blockedReason: null };
const render = (props) => renderToStaticMarkup(RebalanceReadiness({ ...base, ...props }));
const count = (html, value) => (html.match(new RegExp(`>${value}<`, 'g')) || []).length;

test('checklist renders loading, loaded, confirmed empty and failed states', () => {
  assert.equal(count(render({ loading: true, blockedReason: 'Loading rebalance inputs…' }), 'Loading'), 3);
  assert.equal(count(render({}), 'Ready'), 3);
  assert.equal(count(render({ portfolio: null, threats: null, selectedSwingCount: 0 }), 'Missing'), 3);
  const failed = render({ error: 'Read failed', blockedReason: 'Read failed' });
  assert.equal(count(failed, 'Failed'), 3);
  assert.match(failed, /Execution blocked: Read failed/);
  assert.equal(count(render({ threats: { status: 'failed' } }), 'Failed'), 1);
  assert.equal(count(render({ threats: { status: 'processing' } }), 'Loading'), 1);
  assert.equal(count(render({ threats: { status: 'completed', report: null } }), 'Missing'), 1);
});

test('missing optional context remains eligible, while actual input, model and prompt guards are reported', () => {
  assert.match(render({ threats: null, selectedSwingCount: 0 }), /Execution may proceed/);
  for (const blockedReason of ['Enter a prompt.', 'Select at least one model.', 'Submission in progress.', 'The INDmoney holdings snapshot is incomplete.']) {
    const html = render({ blockedReason });
    assert.ok(html.includes(`Execution blocked: ${blockedReason}`));
    assert.doesNotMatch(html, /Execution may proceed/);
  }
});

function modelPanel(estimates, props = {}) {
  return renderToStaticMarkup(React.createElement(LlmModelSelectionPanel, { providers: [{ name: 'openai', configured: true, models: ['a', 'b'], model_estimated_cost_inr: estimates }], selectedKeys: new Set(['openai::a', 'openai::b']), onToggle() {}, showEstimateReadiness: true, ...props }));
}
test('unknown, partial, stale selection, loading and explicit zero estimates stay distinct', () => {
  for (const value of [undefined, null, NaN, Infinity, -1]) assert.equal(readiness.isKnownEstimate(value), false);
  assert.equal(readiness.isKnownEstimate(0), false);
  assert.match(modelPanel({}), /Unknown \(2 model estimates unavailable\)/);
  assert.match(modelPanel({ a: 2 }), /Unknown \(1 model estimate unavailable\)/);
  assert.match(modelPanel({ a: 0, b: 0 }), /Estimated selected total: Unknown \(2 model estimates unavailable\)/);
  assert.match(modelPanel({ a: 1.25, b: 2.5 }), /Estimated selected total: ₹3.75/);
  assert.match(modelPanel({ a: 0, b: 0 }, { loading: true }), /Loading pricing/);
  assert.match(modelPanel({ a: 0, b: 0 }, { selectedKeys: new Set(['retired::model']) }), /Unknown/);
  assert.match(modelPanel({}, { showEstimateReadiness: false }), /Estimated selected total: ₹0.00/);
});

test('Swing enables readiness for India and US through the shared console', () => {
  assert.match(read('../app/console/_components/PortfolioSwingTradeConsole.tsx'), /<SwingStageViews\s+market=\{market\}/);
  const forms = read('../app/console/_components/SwingStageViews.tsx').match(/<CreateJobCard[^>]+>/g);
  assert.equal(forms?.length, 2);
  assert.ok(forms.every(form => /\bshowEstimateReadiness\b/.test(form)));
});

test('missing FX, token-derived estimates and partial model pricing never imply a free run', () => {
  const unknownFx = modelPanel({}, { providers: [{ name: 'openai', configured: true, models: ['a', 'b'], model_estimated_cost_usd: { a: 1, b: 2 }, fx: { status: 'unavailable', value: null } }] });
  assert.match(unknownFx, /Estimated selected total: Unknown/);
  for (const html of [unknownFx, modelPanel({}), modelPanel({ a: 2, b: 0 }), modelPanel({ a: -1, b: 2 })]) {
    assert.match(html, /Cost estimate incomplete/);
    assert.match(html, /Missing pricing, token estimates or USD\/INR conversion/);
    assert.doesNotMatch(html, /Estimated selected total: ₹/);
  }
  const successful = modelPanel({ a: 2, b: 3 });
  assert.match(successful, /Estimated selected total: ₹5.00/);
  assert.doesNotMatch(successful, /Cost estimate incomplete/);
  assert.match(modelPanel({}, { loading: true }), /Loading pricing/);
  assert.doesNotMatch(modelPanel({}, { selectedKeys: new Set() }), /Cost estimate incomplete/);
  assert.match(modelPanel({ a: 2, b: 3 }, { selectedMultipliers: { 'openai::a': 2 } }), /Estimated selected total: ₹7.00/);
});

const consoleSource = read('../app/console/_components/PortfolioRebalanceConsole.tsx');
const ast = ts.createSourceFile('console.tsx', consoleSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
let declaration;
function walk(node) { if (ts.isVariableStatement(node) && node.declarationList.declarations.some(d => d.name.getText(ast) === 'loadInputs')) declaration = node.getText(ast); ts.forEachChild(node, walk); }
walk(ast);
function deferred() { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }
function harness() {
  const requests = [], writes = [], inputRequestRef = { current: 0 };
  const setters = Object.fromEntries(['setLoading', 'setError', 'setPortfolioSnapshot', 'setThreatAnalysis', 'setSwingRuns', 'setSelectedSwingJobIds'].map(name => [name, value => writes.push([name, value])]));
  const callback = load(`${declaration}\nexports.loadInputs = loadInputs;`, { ...setters, inputRequestRef, useCallback: fn => fn, portfolio: 'zerodha', market: 'india', previousClose: new Date('2026-10-30'), normalizeError: err => err.message, parseApiTimestampMs: Date.parse, getSwingJobSelectionId: (id, link) => `${id}:${link.job_id}`, isRunInSwingTradeMarket: () => true, apiService: { zerodhaPortfolioOverview: () => { const request = deferred(); requests.push(request); return request.promise; }, zerodhaThreatsLatest: async () => ({ analysis: base.threats }), getRuns: async () => ({ items: [] }) } }).loadInputs;
  return { callback, requests, writes, inputRequestRef };
}
test('older successful and failed input responses cannot overwrite a newer refresh', async () => {
  for (const rejectOld of [false, true]) {
    const h = harness(); const old = h.callback(); const fresh = h.callback();
    const snapshot = { holdings: [{ symbol: 'NEW' }], captured_at: '2026-10-31' };
    h.requests[1].resolve({ latest: snapshot }); await fresh;
    const before = h.writes.slice();
    if (rejectOld) h.requests[0].reject(new Error('Stale failure')); else h.requests[0].resolve({ latest: { holdings: [{ symbol: 'OLD' }] } });
    await old;
    assert.deepEqual(h.writes, before);
    assert.ok(h.writes.some(([key, value]) => key === 'setPortfolioSnapshot' && value === snapshot));
  }
});
test('unmounted requests cannot update inputs and current failures retain the existing all-or-nothing guard', async () => {
  const h = harness(); const pending = h.callback(); h.inputRequestRef.current++;
  const before = h.writes.slice(); h.requests[0].resolve({ latest: base.portfolio }); await pending;
  assert.deepEqual(h.writes, before);
  const current = harness(); const failed = current.callback(); current.requests[0].reject(new Error('Offline fixture')); await failed;
  assert.ok(current.writes.some(([key, value]) => key === 'setError' && value === 'Offline fixture'));
  assert.ok(current.writes.some(([key, value]) => key === 'setPortfolioSnapshot' && value === null));
  assert.match(consoleSource, /submitBlockedReason=\{inputError\}/);
  assert.match(consoleSource, /return \(\) => \{ inputRequestRef.current \+= 1; \}/);
});

if (process.env.READINESS_FIXTURE_DIR) {
  const dir = process.env.READINESS_FIXTURE_DIR; mkdirSync(dir, { recursive: true });
  for (const [name, props, estimates] of [
    ['loading', { loading: true, blockedReason: 'Loading rebalance inputs…' }, {}],
    ['ready-zero', {}, { a: 0, b: 0 }],
    ['missing-unknown', { threats: null, selectedSwingCount: 0 }, {}],
    ['failed', { error: 'Offline fixture', blockedReason: 'Offline fixture' }, {}],
  ]) writeFileSync(`${dir}/${name}.html`, `<!doctype html><html><meta charset="utf-8"><title>Offline rebalance fixture: ${name}</title><style>body{font:16px system-ui;max-width:1100px;margin:30px;color:#172130}section{border:1px solid #ccd4dd;border-radius:12px;padding:16px;margin-bottom:24px}ul{display:flex;gap:16px;padding:0;list-style:none}li{flex:1;padding:12px;border:1px solid #ddd;border-radius:8px}li div{display:flex;justify-content:space-between;gap:20px}p{line-height:1.6}h1{font-size:22px}svg{width:16px;height:16px}button{padding:8px}span{margin-right:8px}</style><body><h1>Offline rebalance readiness fixture: ${name}</h1>${render(props)}${modelPanel(estimates, { loading: props.loading || false })}</body></html>`);
}

// DATA-ERROR-20261102-01: copy must match the market without changing input guards.
test('paired India and US readiness copy preserves each existing execution decision', () => {
  for (const props of [{}, {portfolio:null}, {loading:true}, {error:'Synthetic read failure',blockedReason:'Synthetic read failure'}]) {
    const india = render({...props,market:'india'});
    const us = render({...props,market:'us'});
    assert.match(india,/India holdings, when supplied/);
    assert.match(india,/missing India snapshot is allowed/);
    assert.doesNotMatch(india,/US holdings must pass/);
    assert.match(us,/US holdings must pass the existing snapshot validation/);
    assert.doesNotMatch(us,/India holdings/);
    for (const html of [india,us]) assert.match(html,props.blockedReason ? /Execution blocked: Synthetic read failure/ : /Execution may proceed/);
  }
});

test('OG research prompt uses saved risk and horizon in both markets without overwriting the standalone settings', () => {
  const { buildOgSwingTradePrompt, buildSwingTradePrompt } = load(read('../lib/swingTrade.ts'));
  const settings = { stockCount: '20', investmentAmount: '5,00,000', horizon: '1–3 months' };
  const profile = 'Very aggressive / 1 week–1 month';
  const india = buildOgSwingTradePrompt('india', settings, profile);
  const us = buildOgSwingTradePrompt('us', settings, profile, {rate: 100, label: 'test rate'});
  for (const prompt of [india, us]) {
    assert.match(prompt, /targeting maximum returns over the next 1 week–1 month/);
    assert.match(prompt, /Respect the selected risk appetite: Very aggressive/);
    assert.match(prompt, /Probability of reaching target in 1 week–1 month/);
  }
  assert.match(india, /INR 5,00,000/);
  assert.match(us, /USD 5,000/);
  assert.match(buildOgSwingTradePrompt('india', settings, 'Custom / Example'), /next 1–3 months/);
  assert.match(buildSwingTradePrompt('india', settings.investmentAmount, settings), /next 1–3 months/);
  assert.equal(settings.horizon, '1–3 months');
});


test('zero guarded rows use non-trade display status without weakening any execution validator', () => {
  const { nonTradePreviewStatus, editableDraftIssues } = load(read('../lib/basketEditableDraft.ts'));
  for (const group of ['Hold', 'No Action']) {
    for (const action of ['Hold', null, undefined]) {
      assert.equal(nonTradePreviewStatus(group, 0, action), '0 shares to trade');
      assert.equal(nonTradePreviewStatus(group, null, action), null);
      assert.equal(nonTradePreviewStatus(group, 1, action), null);
    }
    for (const action of ['Trim', 'Sell All', 'Buy New', 'Add more'])
      assert.equal(nonTradePreviewStatus(group, 0, action), null);
  }
  assert.equal(nonTradePreviewStatus('Review scores', 0, 'Hold'), null);
  assert.ok(editableDraftIssues({ units: 0, price: null, currentUnits: 1, exchange: 'NSE', side: 'BUY', draftContext: { action: 'Hold', suggestedUnits: 0 } }).length > 0);
  assert.match(read('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx'), /nonTradePreviewStatus\(group\.action, order\.units, order\.draftContext\?\.action\)/);
});

test('skipped no-job stage reports a skip timestamp instead of a scan in the shared tile', () => {
  const tile = read('../components/shared/WorkflowStageTile.tsx');
  const block = tile.slice(tile.indexOf('export function getLlmStageTileRows'), tile.indexOf('const cost = formatRebalanceCost(info);', tile.indexOf('export function getLlmStageTileRows')));
  assert.match(block, /outcome === "skipped" && !info\.published && \(info\.totalLlms \?\? 0\) === 0 && !info\.activeRunId/);
  assert.match(block, /Stage skipped at/);
  assert.match(block, /0 · not dispatched/);
  assert.match(block, /No model dispatch/);
  assert.doesNotMatch(block, /Last Scan/);
});


test('persisted rule-only Swing skip is recognized by actual outcome and row functions', () => {
  const tileSource = read('../components/shared/WorkflowStageTile.tsx');
  // Unrelated rendering imports are not exercised by these pure status/row functions.
  const unused = ['@/lib/stageDiagnostic', '@/lib/technicalReason', '@/lib/pairwisePresentation', '@/components/shared/StageErrorDetails', '@/lib/rebalanceCost', '@/app/console/dashboard/_components/StageDurationBreakdownDialog'];
  const added = unused.filter(name => !modules[name]);
  for (const name of added) modules[name] = {};
  const hadDatetime = Object.hasOwn(modules, '@/lib/datetime');
  if (!hadDatetime) modules['@/lib/datetime'] = { formatCompactStageTime: stamp => stamp || '—' };
  try {
    const { getStageOutcome, getLlmStageTileRows } = load(tileSource);
    const savedSkip = { state: 'idle', runStatus: 'Swing not selected', completedAt: '2026-12-21T19:11:00Z', totalLlms: 0 };
    assert.equal(getStageOutcome(savedSkip), 'skipped');
    const rows = getLlmStageTileRows(savedSkip, 0, 'swing');
    assert.equal(rows[0].label, 'Stage skipped at');
    assert.equal(rows.find(row => row.label === 'LLMs Used').value, '0 · not dispatched');
    assert.equal(rows.find(row => row.label === 'Cost incurred').value, 'No model dispatch');
    assert.equal(rows.some(row => row.label === 'Last Scan'), false);
    assert.equal(getStageOutcome({ state: 'idle' }), 'idle');
    assert.equal(getStageOutcome({ ...savedSkip, state: 'failed' }), 'failed');
    assert.equal(getStageOutcome({ ...savedSkip, state: 'running' }), 'running');
    assert.equal(getStageOutcome({ state: 'completed', runStatus: 'completed' }), 'completed');
  } finally {
    for (const name of added) delete modules[name];
    if (!hadDatetime) delete modules['@/lib/datetime'];
  }
});
