import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
import { webcrypto } from 'node:crypto';
import * as jsxRuntime from 'react/jsx-runtime';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const modules = {};
modules['react/jsx-runtime'] = jsxRuntime;
function load(source, bindings = {}) {
  bindings = { apiService: {}, runtimeOwner: {}, isCurrentWorkflowOwner: () => true, ...bindings };
  const compiled = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  new Function('exports', 'require', ...Object.keys(bindings), compiled)(
    exports, (name) => {
      assert.ok(modules[name], `Unexpected runtime import: ${name}`);
      return modules[name];
    }, ...Object.values(bindings),
  );
  return exports;
}
modules['@/lib/rebalanceRunIdentity'] = load(read('../lib/rebalanceRunIdentity.ts'));
modules['@/lib/rebalanceStageInputs'] = load(read('../lib/rebalanceStageInputs.ts'));
modules['@/lib/autoRebalanceAudit'] = load(read('../lib/autoRebalanceAudit.ts'));
modules['@/lib/outputSourceJobs'] = load(read('../lib/outputSourceJobs.ts'), { crypto: webcrypto });
modules['./urls'] = {};
modules['./independentScorecards'] = {};
const { isUsRuleOnlyPlan } = load(read('../lib/indiaWorkflowCheckpoint.ts'));
const { isCsvScorecard } = load(read('../lib/scorecardBoard.ts'));
const auditAst = ts.createSourceFile('audit.ts', read('../services/recommendationAudit.ts'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const auditHasher = load(auditAst.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === 'auditResponseHashes').getText(auditAst), { crypto: webcrypto }).auditResponseHashes;
const inputs = modules['@/lib/rebalanceStageInputs'];
const rebalance = load(read('../lib/rebalance.ts'));
modules['@/lib/rebalance'] = rebalance;
const snapshotSource = load(read('../lib/indmoneySnapshotSource.ts'));
const portfolioSnapshot = { id: 7001, captured_at: '2026-10-02T20:30:00Z', parse_status: 'parsed', reported_holdings_count: 1,
  holdings: [{ symbol: 'ABC', quantity: 0.125 }] };
const swing = load(read('../lib/swingTrade.ts'));
const scope = { market: 'us', stage: 'swing' };
const timestamp = '2026-10-02T20:30:00Z';

function run(id = 50, jobIds = [501, 502], stage = 'swing', market = 'us') {
  const prompt = stage === 'rebalance' ? `[REBALANCE_FLOW:${market}]\nRebalance portfolio.`
    : `Act as a top-tier ${market === 'us' ? 'US' : 'India'} aggressive swing-trading strategist.`;
  const metadata = {
    auto_rebalance_portfolio: market === 'us' ? 'indmoney_us' : 'india',
    auto_rebalance_sequence: id,
    auto_rebalance_label: `${market === 'us' ? 'IndMoney US' : 'India'} Run #${id} (${stage === 'swing' ? 'Swing' : 'Rebalance'} Scan)`,
  };
  return {
    id, prompt, ...metadata, status: 'completed', created_at: timestamp, updated_at: timestamp,
    synthesis_response: null, decision_response: null, export_sheet_name: 'saved scan',
    run_jobs: jobIds.map((jobId) => ({
      id: jobId + 1000, run_id: id, job_id: jobId, stage: 1,
      job: { id: jobId, prompt, ...metadata, status: 'completed', provider: 'openai', model: 'same-model',
        response: `| NASDAQ | STOCK${jobId} | +3 | Bullish rationale ${jobId} |\n| NASDAQ | STOCK${jobId} | -3 | Bearish dissent ${jobId} |`,
        created_at: timestamp, updated_at: timestamp,
      },
    })),
  };
}
function threat(jobId = 99, origin = 'selected', market = 'us') {
  return {
    identity: { kind: 'threat-job', stage: 'threats', market, jobId }, origin,
    analysis: { snapshot_id: 7001, job_id: jobId, status: 'completed', provider: 'openai', model: 'same-model',
      created_at: timestamp, updated_at: timestamp, snapshot_date: '2026-10-02', captured_at: timestamp,
      report: { raw_markdown: 'Keep the current risk and the dissenting view.' },
    },
  };
}
const keys = (runs) => runs.flatMap((item) => item.run_jobs.map((link) => `${item.id}:${link.job_id}`));
const refreshError = /Refresh Select Inputs and start a new workflow/;

test('generated/selected duplicates disappear once, while same-model jobs retain exact evidence and order', () => {
  const generated = run();
  const selected = { ...structuredClone(generated), run_jobs: [structuredClone(generated.run_jobs[1])] };
  const independent = run(51, [503, 504]);
  independent.run_jobs[0].job.response = generated.run_jobs[0].job.response;
  const before = structuredClone([generated, selected, independent]);
  const actual = inputs.deduplicateStageRunInputs([generated, selected, independent, generated], scope);
  assert.deepEqual(keys(actual), ['50:501', '50:502', '51:503', '51:504']);
  assert.deepEqual(actual.flatMap((r) => r.run_jobs.map((j) => j.job.response)),
    [generated, independent].flatMap((r) => r.run_jobs.map((j) => j.job.response)));
  assert.deepEqual([generated, selected, independent], before, 'source objects are not mutated');
  assert.deepEqual(keys(inputs.deduplicateStageRunInputs([generated], scope)), ['50:501', '50:502'], 'each workflow gets independent local identity state');
});

test('duplicate representations reject changed output/provenance and preserve compatible export updates', () => {
  const original = run();
  const mutations = [
    (copy) => { copy.run_jobs[0].job.response += '\nNew dissent'; },
    (copy) => { copy.run_jobs[0].job.provider = 'another-provider'; },
    (copy) => { copy.run_jobs[0].job.status = 'partial'; },
    (copy) => { copy.prompt += '\nDifferent context'; },
    (copy) => { copy.auto_rebalance_sequence += 1; },
  ];
  for (const mutate of mutations) {
    const copy = structuredClone(original);
    mutate(copy);
    assert.throws(() => inputs.deduplicateStageRunInputs([original, copy], scope), refreshError);
  }
  const exported = structuredClone(original);
  exported.updated_at = '2026-10-02T21:00:00Z';
  exported.run_jobs[0].job.updated_at = exported.updated_at;
  exported.export_status = 'completed';
  assert.deepEqual(keys(inputs.deduplicateStageRunInputs([original, exported], scope)), ['50:501', '50:502']);
});

test('cross-market/stage, contradictory child identity and malformed run links fail closed', () => {
  const invalid = [run(50, [501], 'swing', 'india'), run(50, [501], 'rebalance'), run(50, [])];
  for (const mutate of [
    (copy) => { copy.run_jobs[0].job.auto_rebalance_portfolio = 'india'; },
    (copy) => { copy.run_jobs[0].run_id = 900; },
    (copy) => { copy.run_jobs[0].job_id = 900; },
    (copy) => { copy.run_jobs[0].job.status = 'processing'; },
  ]) {
    const copy = run(); mutate(copy); invalid.push(copy);
  }
  for (const source of invalid) assert.throws(() => inputs.deduplicateStageRunInputs([source], scope), refreshError);
});

test('run selection keeps exact historical jobs and rejects missing, malformed or wrong-stage selections', () => {
  const historical = run(2, [21, 22]);
  historical.created_at = '2020-01-01T00:00:00Z';
  const selection = new Set(['rebalance:next', 'run:2:job:22', 'run:50:job:501']);
  assert.deepEqual(inputs.getSelectedStageRunIds(selection, 'swing'), [2, 50]);
  assert.deepEqual(keys(inputs.selectStageRunInputs([historical, run()], selection, scope)), ['2:22', '50:501']);
  for (const selected of [new Set(['run:2:job:99']), new Set(['run:0:job:21']), new Set(['technical:next'])]) {
    assert.throws(() => inputs.selectStageRunInputs([historical], selected, scope), refreshError);
  }
  assert.throws(() => inputs.selectStageRunInputs([run(2, [21], 'rebalance')], new Set(['run:2:job:21']), scope), refreshError);
});

test('threat identity removes repeated delivery but retains distinct job IDs even with identical content', () => {
  const generated = threat(99, 'generated');
  const selected = threat(99);
  const historical = threat(98);
  assert.deepEqual(inputs.deduplicateThreatStageInputs([generated, selected, historical], 'us'), [generated, historical]);
  assert.deepEqual(inputs.getSelectedThreatJobIds(new Set(['swing:next', 'threat:99', 'threat:98'])), [99, 98]);
  for (const mutate of [
    (copy) => { copy.analysis.report.raw_markdown += '\nChanged risk'; },
    (copy) => { copy.identity.market = 'india'; },
    (copy) => { copy.identity.stage = 'swing'; },
    (copy) => { copy.analysis.job_id = 98; },
    (copy) => { copy.analysis.status = 'processing'; },
  ]) {
    const copy = structuredClone(selected); mutate(copy);
    assert.throws(() => inputs.deduplicateThreatStageInputs([generated, copy], 'us'), refreshError);
  }
});

test('the final swing bundle deduplicates sources while preserving signed, repeated and dissenting rows', () => {
  const generated = run();
  generated.run_jobs[0].job.response = '| STOCK | +3 | Same rationale |\n| STOCK | -3 | Same rationale |\n| STOCK | -3 | Same rationale |';
  const result = rebalance.buildRebalanceInputBundle({ market: 'us', portfolio: {
    parse_status: 'parsed', holdings: [{ symbol: 'ABC', quantity: 0.125 }],
  }, threats: null,
    previousClose: new Date('2026-10-02T20:00:00Z'), swingRuns: [generated, structuredClone(generated)],
  });
  assert.equal(result.match(/## Swing Trade Run #50/g)?.length, 1);
  assert.equal(result.match(/\| STOCK \| \+3 \|/g)?.length, 1);
  assert.equal(result.match(/\| STOCK \| -3 \|/g)?.length, 2);
  assert.match(result, /Bearish dissent 502/);
});

test('INDmoney rejects Explore, missing, incomplete and ambiguous holdings before rebalance', () => {
  const valid = { parse_status: 'parsed', reported_holdings_count: 1,
    holdings: [{ symbol: 'ABC', quantity: 0.125 }] };
  for (const snapshot of [null, { parse_status: 'unparsed', holdings: [] },
    { ...valid, reported_holdings_count: 2 },
    { ...valid, holdings: [{ symbol: 'ABC', quantity: null }] },
    { ...valid, reported_holdings_count: 2, holdings: [...valid.holdings, ...valid.holdings] }]) {
    assert.throws(() => rebalance.buildRebalanceInputBundle({ market: 'us', portfolio: snapshot,
      threats: null, previousClose: new Date(), swingRuns: [] }), /My US Stocks/);
  }
  assert.doesNotThrow(() => rebalance.assertIndmoneyHoldingsSnapshot(valid));
  assert.doesNotThrow(() => rebalance.assertIndmoneyHoldingsSnapshot({ ...valid, parse_status: 'partial' }));
  assert.doesNotThrow(() => rebalance.buildRebalanceInputBundle({ market: 'india', portfolio: null,
    threats: null, previousClose: new Date(), swingRuns: [] }));
});


test('rebalance retains each Swing schema and exact evidence instead of a shared positional legend', () => {
  const current = run(50, [501]);
  const legacy = run(51, [502]);
  const headers = [
    'LLM Name + Model', 'Exchange Symbol', 'Stock Symbol', 'Stock Name',
    'Technical Setup', 'Entry Range', 'Stop Loss', 'Target', 'Analyst Source',
    'Units to Buy', 'Price per Unit', 'Total Buy Amount', 'Upside Horizon (%)',
    'Weeks', 'Confidence Score (0-100)', 'Rationale Cruxx', 'Score Rationale Cruxx',
    'Rationale - Technical Setup (Medium Term)', 'Score Rationale - Technical Setup (Medium Term)',
    'Rationale - Technical Setup (Long Term)', 'Score Rationale - Technical Setup (Long Term)',
    'Rationale - Fundamentals Short Term', 'Score Rationale - Fundamentals Short Term',
    'Rationale - Fundamentals Medium/Long Term', 'Score Rationale - Fundamentals Medium/Long Term',
    'Rationale Technical Setup Short Term 1–3 Months', 'Score Rationale Technical Setup Short Term 1–3 Months',
    'Run #', 'Run Date', 'Run Time', 'LLM',
  ];
  assert.equal(headers.length, 31);
  const row = '| ' + headers.map((_, index) => index === 16 ? '-3' : `supplied-${index}`).join(' | ') + ' |';
  const response = '## Original source\n\n| ' + headers.join(' | ') + ' |\n| ' +
    headers.map(() => '---').join(' | ') + ' |\n' + row + '\n' + row +
    '\n\nDissent: preserve  double spaces and supplied context.\n';
  const historical = '| Stock Symbol | Rationale Cruxx |\n| --- | --- |\n| ABC | Historical evidence |\n';
  current.run_jobs[0].job.response = response;
  legacy.run_jobs[0].job.response = historical;
  const before = structuredClone([current, legacy]);
  const result = rebalance.buildRebalanceInputBundle({ market: 'us', portfolio: portfolioSnapshot,
    threats: null, previousClose: new Date('2026-10-02T20:00:00Z'), swingRuns: [current, legacy] });
  assert.ok(result.includes(response), 'all 31 headers, scores, repeated rows and source whitespace survive');
  assert.ok(result.includes(historical), 'historical schemas retain their own headers');
  assert.ok(!result.includes('Columns for all compacted swing rows:'));
  assert.deepEqual([current, legacy], before);
});

test('rebalance prompts distinguish existing holdings from overlapping Swing candidates', () => {
  for (const market of ['india', 'us']) {
    const prompt = rebalance.buildRebalancePrompt(market);
    assert.match(prompt, /never label it Buy New or add a second row/);
    assert.match(prompt, /Consider Buy New only for candidates not already present in the Latest Portfolio Snapshot/);
    assert.match(prompt, /snapshot labeled US, a matching symbol at a known US venue is the same existing holding/);
  }
});

const workflowSource = read('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx') + '\n' + read('../components/shared/WorkflowStageTile.tsx');
const ast = ts.createSourceFile('workflow.tsx', workflowSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const declarations = new Map();
function visit(node) {
  if (node.name && ['runWorkflow', 'loadInputCandidates', 'resetDefaultInputCandidates', 'STAGE_ORDER', 'buildRunPayload', 'RecordedWorkflowStageFailure', 'markRunning', 'isUsableStageJob'].includes(node.name.getText(ast))) {
    declarations.set(node.name.getText(ast), node);
  }
  ts.forEachChild(node, visit);
}
visit(ast);
const { isUsableStageJob } = load(`${declarations.get('isUsableStageJob').getText(ast)}\nexport { isUsableStageJob };`);
const callbackSource = declarations.get('runWorkflow').initializer.arguments[0].getText(ast);
const helpers = load(`${declarations.get('buildRunPayload').getText(ast)}\n${declarations.get('RecordedWorkflowStageFailure').getText(ast)}\nexport const STAGE_ORDER = ${declarations.get('STAGE_ORDER').initializer.getText(ast)};\nexport { buildRunPayload, RecordedWorkflowStageFailure };`, { recommendationAuditEnabled: false });

async function executeWorkflow({ stages = ['sync', 'swing', 'threats', 'rebalance', 'technical', 'pairwise', 'actionables'], selected = {}, revision=0, onPublish, failCard, runOverrides = {}, threatOverrides = {}, snapshot = portfolioSnapshot, swingResult,
  sourceHasher = modules['@/lib/outputSourceJobs'].buildOutputSourceJobs, cancelRequestedRef = { current: false },
  rebalanceStatus = "completed", bottom = false, skipBottom = false, screenStatus, waitForCard, onStage4,
  waitForParameters = false, ruleCard, resumePlan, ruleScreenStatus, partialRecovery } = {}) {
  const created = [];
  const bottomStarts = [];
  const alerts = [];
  let reservations = 0;
  const completed = [];
  const errors = [];
  let preflightErrors = [];
  const threatReads = [];
  const runReads = [];
  const consensusInputs = [];
  const screenerRequests = [];
  const degradedRequests = [];
  const mergeUpdates = [];
  const ruleCheckpointEvents = [];
  const stageAuditWrites = [];
  const parameterReads = [];
  const parameterRequests = [];
  const parameterPlans = [];
  const parameterProgress = [];
  const generatedSwing = swingResult ?? run();
  const generatedRebalance = run(60, [601, 602], 'rebalance');
  generatedRebalance.status = rebalanceStatus;
  if (rebalanceStatus === 'partial') generatedRebalance.run_jobs[1].job.status = 'partial';
  const selectedInputs = { indmoneyUs: {
    swing: new Set(['swing:next', 'threat:99', 'threat:98']),
    rebalance: new Set(['rebalance:next', 'run:50:job:501', 'run:51:job:503']),
    technical: new Set(['technical:next', 'run:60:job:601', 'run:61:job:603']),
    actionables: new Set(['actionables:next']), ...selected,
  } };
  const saved = new Map([[50, generatedSwing], [51, run(51, [503])], [60, generatedRebalance], [61, run(61, [603], 'rebalance')]]);
  const targets = [{ provider: 'openai', model: 'same-model' }, { provider: 'openai', model: 'same-model' }];
  const noop = () => {};
  const apiService = {
    post: async (path, body) => {
      screenerRequests.push({path, body});
      if (resumePlan) return Object.fromEntries(body.screen_ids.map(id => [id, {status:screenStatus || "partial", error:screenStatus === "failed" ? "DBAPIError" : undefined}]));
      if (ruleScreenStatus) return {"trend-pullback": {status:ruleScreenStatus,error:ruleScreenStatus === "failed" ? "directory timeout" : undefined}};
      return {bottom: {status: screenStatus}};
    },
    indmoneyVerifiedListings: async () => ({listings:[]}),
    getProviders: async () => [],
    indmoneyUsPortfolioOverview: async () => ({ latest: snapshot }),
    indmoneyUsRunThreats: async () => { created.push({ stage: 'threats', targets: [targets[0]] }); return { job_id: 99, snapshot_id: snapshot?.id }; },
    indmoneyUsThreatJob: async (id) => { threatReads.push(id); return threatOverrides[id] ?? threat(id).analysis; },
    indmoneyUsThreatsLatest: async () => ({ analysis: threat(99).analysis }),
    getRuns: async () => ({ items: [generatedSwing] }),
    getRun: async (id) => { runReads.push(id); return structuredClone(runOverrides[id] ?? saved.get(id)); },
    createRun: async (payload) => {
      const stage = payload.auto_rebalance_label.includes('(Swing Scan)') ? 'swing'
        : payload.auto_rebalance_label.includes('(Rebalance Scan)') ? 'rebalance' : 'technical';
      created.push({ stage, ...payload });
      return stage === 'swing' ? generatedSwing : stage === 'rebalance' ? generatedRebalance : { id: 70 };
    },
    queueAutoRebalanceCompletionEmail: async () => {},
  };
  const publications=[], results=[], stage4Updates=[], cards=["rebalance","technical","threats","pairwise"];
  const api={
    publish:async data=>{publications.push(data);await onPublish?.(data);return {id:77};},
    read:async id=>({id,attempts:[],finals:[],manifest:{sequence:100,stocks:[{}],
      ...(waitForParameters ? {run_parameters:{eligible:1,...(id===78 ? {csv:{filename:"run.csv"}} : {})}} : {})}}),
    requestParameters:async (id, plan)=>{
      assert.deepEqual(created.map(item=>item.stage), ["swing"]);
      parameterRequests.push(id);
      if (plan) parameterPlans.push(plan);
      return {revision_id:id,uploaded:false,requested_at:"2026-12-07T17:00:00Z",
        ...(ruleCard ? {input_state:"recovering"} : {})};
    },
    parameterReadiness:async id=>{
      if (id === 99) return {revision_id:99,uploaded:false,requested_at:"2026-12-07T17:00:00Z"};
      assert.deepEqual(created.map(item=>item.stage), ["swing"]);
      parameterReads.push(id);
      return parameterReads.length===1 ? {revision_id:77,uploaded:false,...(ruleCard ? {input_state:"recovering"} : {})}
        : {revision_id:78,uploaded:true,requested_at:"2026-12-07T17:00:00Z",uploaded_at:"2026-12-07T17:01:46Z"};
    },
    start:async(id,card,body)=>{created.push({revision:id,stage:card,...body});if(failCard===card)throw Error("offline fixture failure");return {id:created.length,run_id:card==="technical"&&body.technical_mode==="auto" ? null : created.length};},
    result:async id=>{
      await waitForCard?.(created[id-1]?.stage);
      return {id,status:"completed",scored:1,rows:[{listing:"NASDAQ:TEST",score:70,coverage:"Complete"}]};
    },
    degradedMerge:async seq=>{assert.ok(stageAuditWrites.some(write=>write.status==='failed'), 'terminal audit before partial merge'); degradedRequests.push(seq); if (!partialRecovery) throw Error('All screeners failed or exact holdings unavailable'); return {revision_id:99,final_id:100,coverage:{reason:'PARTIAL / ANALYSIS-ONLY',admitted:10}};},
    savedPolicy:async()=>null,
    finalize:async (id,seq,outputs,_policy,_includeRecoveries,pending)=>{
      results.push(outputs);
      const update={outputs,pending};
      stage4Updates.push(update);
      onStage4?.(update);
      return {id:results.length,rows:[],schema:"independent-scorecards-v1",attempts:outputs};
    },
  };
  const bindings = {
    isUsRuleOnlyPlan,
    saveUsRuleCheckpoint:plan=>ruleCheckpointEvents.push(["saved",plan.metadata.auto_rebalance_sequence]),
    clearUsRuleCheckpoint:plan=>ruleCheckpointEvents.push(["cleared",plan.metadata.auto_rebalance_sequence]),
    recordWorkflowObservation: noop,
    indiaBoard:null,boardIssue:"",reloadBoard:noop,setCustomStatuses:noop,
    usBoard:{version:bottom ? 8 : 0,enabled:[...cards,...(bottom ? ["bottom"] : []),...(ruleCard ? [ruleCard] : [])],custom:[],catalog:[],
      weights:bottom ? {rebalance:45,technical:20,threats:20,pairwise:5,bottom:10} : {rebalance:50,technical:22.22,threats:22.22,pairwise:5.56}}, usBoardIssue:"", reloadUsBoard:noop,
    usScreenLibrary:{assigned:{og:ruleScreenStatus ? ["swing","trend-pullback"] : screenStatus ? ["swing","bottom"] : ["swing"]}},
    screenerApi:market=>"/screeners/"+market,
    boardApi:(_,broker)=>({read:async()=>bindings.usBoard,start:async(revision,card,sequence,version)=>{
      bottomStarts.push({broker,revision,card,sequence,version});return {id:81,run_id:null};
    }}),
    additionalBoardCards:()=>[...(bottom ? [{id:"bottom",name:"Bottom Fishing Scorecard"}] : []),
      ...(ruleCard ? [{id:ruleCard,name:"Tight Base Scorecard"}] : [])],
    isCsvScorecard,
    cardLabel:(_board,card)=>card,
    boardWeights:board=>board.weights, workflowControlKey:()=>"fixture", localStorage:{getItem:()=>null},customSelection:[],
    excludedExtras:{indmoneyUs:[...(stages.includes("swing")?[]:["merge"]),...(skipBottom?["card/bottom"]:[])]},
    parameterWaitSelection:{indmoneyUs:waitForParameters},
    cards,isCard:key=>cards.includes(key),scorecardApi:()=>api,migratedPolicy:()=>({}),cardPolicies:{},sourceSelections:{indmoneyUs:revision},setSourceSelections:noop,isUsableStageJob,
    parseApiTimestamp: value => value ? new Date(value) : null, captureUsValuation: async () => ({schema:"us-valuation-v1"}),
    requireWorkflowOwner: () => ({ id: 7 }), actionablesActivityKey: () => "test", announceActionablesActivity: () => () => {},
    readLatestIndmoneySnapshot: () => apiService.indmoneyUsPortfolioOverview(),
    recommendationAuditEnabled: false,
    scoreMatrixFormulaConfig: {},
    auditResponseHashes: auditHasher,
    ...inputs, ...rebalance, ...snapshotSource, ...swing, ...helpers, ...modules['@/lib/rebalanceRunIdentity'],
    ...modules['@/lib/autoRebalanceAudit'], ...modules['@/lib/outputSourceJobs'], buildOutputSourceJobs: sourceHasher, apiService,
    swingPrompts: { indmoneyUs: "INDmoney Swing fixture" },
    runSpendLimit: {}, pairPlanningBudget: {}, analysisOnlyRuns: { indmoneyUs: false }, setAnalysisOnlyRuns: noop,
    specificMode: { indmoneyUs: true }, selectedStages: { indmoneyUs: new Set(stages) }, selectedInputs,
    latestIndiaWorkflow:null,latestUsWorkflow:null,runningPortfolios:{},
    claimIndmoneyCoordinator:async()=>()=>{},
    workflowExecution:{current:{indmoneyUs:{executing:false,paused:false,jobs:[],
      get cancelled(){return cancelRequestedRef.current;},set cancelled(value){cancelRequestedRef.current=value;},
    }}},
    activeAutoRebalanceMetadataRef: { current: {} },
    auditSessionsRef: { current: {} }, setAuditStates: noop, setCompletionEmailWarnings: noop,
    // Persistence behavior is exercised by auto-rebalance-audit-persistence;
    // this harness isolates the existing source-selection/model-call contract.
    getAuditSession: () => ({ key: 'indmoney_us:100', verifyCompletion: async () => true, drain: async () => {} }),
    ...load(read('../lib/rebalancePreflight.ts')), ...load(read('../lib/pairwisePresentation.ts')),
    setPreflightPortfolio: noop,
    setPreflightErrors: update => { preflightErrors = update({}).indmoneyUs ?? []; },
    getCompatibleTargets: () => targets, targetKey: target => `${target.provider}::${target.model}`,
    loadModelPreferences: async () => ({}), resolveStageModelKeys: () => targets.map(target => `${target.provider}::${target.model}`),
    setRunningPortfolio: noop, resetPortfolio: noop, setWorkflowPaused: noop, setActiveAutoRebalanceMetadata: noop, setStates: noop,
    updateStage: (_portfolio, stage, info) => {
      if (info.error) errors.push({ stage, error: info.error });
      if (info.sourceMergeError || info.stage2Partial) mergeUpdates.push({stage,...info});
      if (stage === "swing" && info.parameterCsv) parameterProgress.push(info.parameterCsv);
    },
    markRunning: noop, markCompleted: async (_portfolio, stage) => {
      completed.push(stage);
      return { saved: true };
    },
    completeSkippedStage: noop, onDashboardRefresh: async () => {}, recordAutoRebalanceStage: async (_portfolio, stage, status, info) => { stageAuditWrites.push({stage,status,error:info?.error}); },
    reserveAutoRebalanceRunMetadata: async () => { reservations++; return { auto_rebalance_portfolio: 'indmoney_us', auto_rebalance_sequence: 100, auto_rebalance_label: 'IndMoney US Run #100' }; },
    retryWorkflowRead: async (read) => read(), sleep: async () => {},
    waitForThreatCompletion: async () => threat(99, 'generated').analysis,
    waitForRunWithStageHandling: async (_portfolio, stage) => stage === 'swing' ? generatedSwing : stage === 'rebalance' ? generatedRebalance : { id: 70, run_jobs: [] },
    summarizeThreat: () => ({}), summarizeRun: () => ({}), getRunProgress: () => ({}), swingRecommendationCounts: () => ({recommendedStocks:2,commonStocks:1}), countUniqueStocksFromRun: () => 2, listingsFromSwingRun: () => ['NASDAQ:AAPL'], workflowRanking: () => [],
    parseTimestampMs: (date) => Date.parse(date), getPreviousMarketClose: () => new Date('2026-10-02T20:00:00Z'),
    getLatestMatchingRebalanceRuns: (runs) => runs.filter((r) => modules['@/lib/rebalanceRunIdentity'].isAnalysisRunForStage(r, 'rebalance', 'us')),
    fetchAllFullRuns: async () => [generatedRebalance],
    buildConsensusRows: (runs) => { consensusInputs.push(runs); return runs.map((r) => ({ id: r.id, jobs: r.run_jobs.map((link) => link.job.response) })); },
    buildTechnicalScanMap: () => ({}),
    buildZerodhaBasketPreviewOrders: () => [],
    buildDashboardActionRows: (rows) => rows.map(row => ({ stock: { rows: [{meta:{runId:row.id}}], exchange: 'NASDAQ', symbol: 'TEST', totalSuggestions: 1 }, formulaAction: 'Hold', formulaScore: 0, formulaEstimate: {}, detail: {} })),
    buildTechnicalScanPrompt: (rows) => JSON.stringify(rows), getStageTileLabel: (stage) => stage,
    window: { alert: message => alerts.push(message), setTimeout: noop, dispatchEvent: noop }, CustomEvent: class {},
    WORKFLOW_COMPLETION_RESET_DELAY_MS: 0, normalizeError: (error) => error.message,
  };
  const { execute } = load(`export const execute = ${callbackSource};`, bindings);
  await execute('indmoneyUs', undefined, undefined, undefined, resumePlan);
  return { stageAuditWrites, ruleCheckpointEvents, publications, results,stage4Updates,created, bottomStarts, completed, errors, preflightErrors, alerts, reservations, threatReads, runReads, consensusInputs, targets, screenerRequests, degradedRequests, mergeUpdates, parameterReads, parameterRequests, parameterPlans, parameterProgress };
}

test("US rule-only resume reuses reserved capture and never starts paid or downstream stages", async () => {
  const plan = {owner:7,metadata:{auto_rebalance_portfolio:"indmoney_us",auto_rebalance_sequence:100,
    auto_rebalance_label:"IndMoney US Run #100"},boardVersion:0,stages:[],screens:["trend-pullback","tight-base","base-reclaim"],
    custom:[],merge:false,waitForParameters:false,selectedInputs:[],targets:{},modelErrors:{},analysisOnly:true,swingPrompt:""};
  const result = await executeWorkflow({resumePlan:plan});
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.preflightErrors, []);
  assert.equal(result.reservations, 0);
  assert.deepEqual(result.created, []);
  assert.deepEqual(result.publications, []);
  assert.deepEqual(result.results, []);
  assert.deepEqual(result.screenerRequests,[{path:"/screeners/us/workflow/100",body:{screen_ids:plan.screens,us_rule_capture:true}}]);
  assert.deepEqual(result.ruleCheckpointEvents,[["saved",100],["cleared",100]]);
});

test("failed OG rule batch durably stops Actionables instead of leaving the workflow processing", async () => {
  const plan = {owner:7,metadata:{auto_rebalance_portfolio:"indmoney_us",auto_rebalance_sequence:100,
    auto_rebalance_label:"IndMoney US Run #100"},boardVersion:0,stages:[],screens:["trend-pullback","tight-base","base-reclaim"],
    custom:[],merge:false,waitForParameters:false,selectedInputs:[],targets:{},modelErrors:{},analysisOnly:true,swingPrompt:""};
  const result = await executeWorkflow({resumePlan:plan, screenStatus:"failed"});
  assert.deepEqual(result.created, []);
  assert.deepEqual(result.publications, []);
  assert.deepEqual(result.results, []);
  assert.equal(result.errors.length, 1);
  assert.equal(result.errors[0].stage, "actionables");
  assert.match(result.errors[0].error, /Merge contenders blocked.*DBAPIError/s);
  const failures = result.stageAuditWrites.filter(write => write.status === "failed");
  assert.deepEqual(failures, [{stage:"actionables",status:"failed",error:result.errors[0].error}]);
});

test("selected parameters gate Stage 3 until the enriched revision for the same run is ready", async () => {
  const result = await executeWorkflow({waitForParameters:true, bottom:true});
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.parameterRequests, [77]);
  assert.deepEqual(result.parameterReads, [77, 77]);
  const [requesting, ...savedProgress] = result.parameterProgress;
  assert.deepEqual(requesting, {sequence:100,status:"requesting",startedAt:new Date(requesting.startedAt).toISOString()});
  assert.deepEqual(savedProgress, [
    {sequence:100,status:"waiting",startedAt:"2026-12-07T17:00:00Z"},
    {sequence:100,status:"accepted",revision:78,startedAt:"2026-12-07T17:00:00Z",endedAt:"2026-12-07T17:01:46Z"},
  ]);
  assert.equal(result.publications[0].include_run_parameters, true);
  assert.equal(result.publications[0].captured_at, portfolioSnapshot.captured_at);
  assert.equal(result.publications[0].snapshot_id, portfolioSnapshot.id);
  assert.ok(result.created.slice(1).every(card => card.revision === 78));
  assert.equal(result.bottomStarts[0].revision, 78);
});

test("parameter recovery persists only the selected deterministic rule scorecards", async () => {
  const ruleCard = "tight-base-scorecard";
  const result = await executeWorkflow({waitForParameters:true, bottom:true, ruleCard});
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.parameterPlans, [{cards:[ruleCard],board_version:8}]);
  assert.deepEqual(result.parameterProgress.map(item=>item.status), ["requesting","recovering","accepted"]);
  assert.equal(result.bottomStarts.find(item=>item.card===ruleCard)?.revision, 78);
});

test('invalid saved INDmoney snapshot fails sync before any paid stage is queued', async () => {
  const result = await executeWorkflow({ snapshot: { ...portfolioSnapshot, parse_status: 'unparsed', holdings: [] } });
  assert.deepEqual(result.created, []);
  assert.deepEqual(result.completed, []);
  assert.equal(result.reservations, 0);
  assert.match(result.preflightErrors.join(' '), /My US Stocks/);
});

test('one Stage 2 publication feeds four independent scorecards including model-free US Technical',async()=>{
  const r=await executeWorkflow();
  assert.deepEqual(r.errors,[]);
  assert.deepEqual(r.publications[0].swing_job_ids.sort(),[501,502]);
  assert.equal(r.publications[0].strict_workflow_merge,true);
  assert.deepEqual(r.created.map(c=>c.stage),["swing","rebalance","technical","threats","pairwise"]);
  assert.ok(r.created.slice(1).every(c=>c.revision===77));
  const technical=r.created.find(c=>c.stage==="technical");
  assert.equal(technical.technical_mode,"auto");
  assert.deepEqual(technical.targets,[]);
  assert.ok(r.created.slice(1).filter(c=>c.stage!=="technical").every(c=>c.targets.length===2));
  const pairwise = r.created.find(c => c.stage === "pairwise");
  assert.equal(pairwise.pair_mode, "balanced");
  assert.equal(pairwise.estimated_budget_inr, undefined);
  assert.deepEqual(r.runReads,[]);
});

for (const screenStatus of ["completed", "failed"]) {
  test(`US Stage 2 records the Bottom Fishing batch when discovery ${screenStatus}`, async () => {
    const result = await executeWorkflow({screenStatus, partialRecovery:true});
    assert.deepEqual(result.screenerRequests, [{path:"/screeners/us/workflow/100", body:{screen_ids:["bottom"], auto_partial_merge:true, us_rule_capture:true}}]);
    if (screenStatus === "completed") {
      assert.deepEqual(result.errors, []);
      assert.equal(result.publications[0].workflow_screen_batch, true);
      assert.deepEqual(result.publications[0].swing_job_ids.sort(), [501, 502]);
      assert.equal(Object.keys(result.results.at(-1)).length, 4);
    } else {
      assert.deepEqual(result.created.map(item=>item.stage), ["swing"]);
      assert.deepEqual(result.publications, []);
      assert.deepEqual(result.results, []);
      assert.deepEqual(result.degradedRequests,[100]);
      assert.equal(result.mergeUpdates.find(item=>item.sourceRevision===99)?.stage2Partial?.admitted,10);
    }
  });
}

test('INDmoney launches the selected Bottom Fishing scorecard against the same Stage 2 revision', async () => {
  const run = await executeWorkflow({bottom:true,screenStatus:"completed"});
  assert.deepEqual(run.errors, []);
  assert.equal(run.publications[0].workflow_screen_batch, true);
  assert.deepEqual(run.bottomStarts, [{broker:"indmoney_us",revision:77,card:"bottom",sequence:100,version:8}]);
  assert.equal(run.results.at(-1).bottom, 81);
  const unchecked = await executeWorkflow({bottom:true,skipBottom:true});
  assert.deepEqual(unchecked.bottomStarts, []);
  assert.equal(unchecked.results.at(-1).bottom, undefined);
});

test('a partial Swing run requests fenced saved-source recovery, without older selections or normal scorecard dispatch', async () => {
  const swing = run(50, [501, 502, 504]);
  swing.status = 'partial';
  swing.run_jobs[0].job.status = 'partial';
  swing.run_jobs[1].job.status = 'failed';
  swing.run_jobs[2].job.response = ' ';
  const before = structuredClone(swing);
  const r = await executeWorkflow({ swingResult: swing, partialRecovery:true, selected: { rebalance: new Set(['run:50:job:502', 'run:51:job:503']) } });
  assert.deepEqual(r.publications, []);
  assert.deepEqual(r.results, []);
  assert.deepEqual(r.degradedRequests,[100]);
  assert.equal(r.mergeUpdates.find(item=>item.sourceRevision===99)?.stage2Partial?.admitted,10);
  assert.deepEqual(swing, before);
});

test('a generated Swing run with only failed or empty output stops before publication', async () => {
  const swing = run();
  swing.status = 'partial';
  swing.run_jobs[0].job.status = 'failed';
  swing.run_jobs[1].job.response = '';
  const r = await executeWorkflow({ swingResult: swing, selected: { rebalance: new Set(['rebalance:next']) } });
  assert.deepEqual(r.publications, []);
  assert.deepEqual(r.created.map(item => item.stage), ['swing']);
  assert.match(r.errors[0].error, /no completed or partial job/);
});

test('cancellation during Stage 2 publication prevents any subsequent paid card',async()=>{
  const cancelRequestedRef={current:false};
  const r=await executeWorkflow({cancelRequestedRef,onPublish:()=>{cancelRequestedRef.current=true;}});
  assert.deepEqual(r.created.map(c=>c.stage),["swing"]);
});

test('a rejected Stage 2 publication stops all four scorecards',async()=>{
  const r=await executeWorkflow({onPublish:()=>{throw Error("snapshot identity mismatch");}});
  assert.deepEqual(r.created.map(c=>c.stage),["swing"]);
  assert.ok(r.errors.some(e=>e.error.includes("snapshot identity mismatch")));
});

test('failure of one card preserves the other three outputs for provisional calculation',async()=>{
  const r=await executeWorkflow({failCard:"threats"});
  assert.deepEqual(Object.keys(r.results.at(-1)).sort(),["pairwise","rebalance","technical"]);
  assert.equal(r.errors[0].stage,"threats");
});

test("Stage 4 publishes Technical while the remaining scorecards are still processing", async () => {
  let release;
  const otherCards = new Promise(resolve => { release = resolve; });
  let received;
  const firstPublication = new Promise(resolve => { received = resolve; });
  const workflow = executeWorkflow({
    waitForCard: card => card === "technical" ? undefined : otherCards,
    onStage4: received,
  });
  const first = await Promise.race([
    firstPublication,
    workflow.then(() => { throw Error("Workflow ended without an intermediate publication"); }),
  ]);
  try {
    assert.deepEqual(Object.keys(first.outputs), ["technical"]);
    assert.deepEqual([...first.pending].sort(), ["pairwise", "rebalance", "threats"]);
  } finally {
    release();
  }
  const result = await workflow;
  assert.deepEqual(Object.keys(result.results.at(-1)).sort(), ["pairwise","rebalance","technical","threats"]);
  assert.deepEqual(result.stage4Updates.at(-1).pending, []);
});

test('manual rebalance shows actionable validation errors and blocks submit without breaking valid controls', () => {
  const manualSource = read('../app/console/_components/PortfolioRebalanceConsole.tsx');
  const manualAst = ts.createSourceFile('manual.tsx', manualSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const extracted = manualAst.statements.filter((node) => ['normalizeError', 'buildRebalanceInputPreviews'].includes(node.name?.getText(manualAst))).map((node) => node.getText(manualAst)).join('\n');
  const { buildRebalanceInputPreviews } = load(`${extracted}\nexport { buildRebalanceInputPreviews };`, rebalance);
  const valid = { market: 'us', portfolio: portfolioSnapshot, threats: null, previousClose: new Date('2026-10-02T20:00:00Z'), swingRuns: [run()] };
  const previews = buildRebalanceInputPreviews(valid);
  assert.equal(previews.error, null);
  assert.match(previews.prompt, /Bullish rationale 501/);
  assert.match(previews.display, /same-model/);
  const invalidPreviews = buildRebalanceInputPreviews({ ...valid, swingRuns: [run(50, [501], 'swing', 'india')] });
  assert.match(invalidPreviews.error, refreshError);
  assert.equal(invalidPreviews.prompt, '');
  assert.match(manualSource, /submitBlockedReason=\{inputError\}/);
  assert.match(manualSource, /if \(inputError\) return;/);

  const cardSource = read('../app/console/dashboard/_components/CreateJobCard.tsx');
  const cardAst = ts.createSourceFile('card.tsx', cardSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const cardFunction = cardAst.statements.find((node) => node.name?.getText(cardAst) === 'CreateJobCard').getText(cardAst);
  let submissions = 0;
  const { CreateJobCard } = load(cardFunction, {
    useDashboard: () => ({ prompt: 'Valid user prompt', scheduledAt: null, submitting: false, submitError: null,
      selectedTargets: new Set(['same-model-1', 'same-model-2']), handleSubmit: () => { submissions += 1; },
    }),
    useState: () => [true, () => {}], cn: (...items) => items.filter(Boolean).join(' '),
    Card: 'section', CardHeader: 'header', CardContent: 'main', CardTitle: 'h2', Button: 'button',
    RunModeFields: 'div', TemplateField: 'div', PromptField: 'div', ScheduleField: 'div',
    Send: 'span', Loader2: 'span', CalendarClock: 'span', ChevronUp: 'span', ChevronDown: 'span',
  });
  function findElement(element, predicate) {
    if (!element || typeof element !== 'object') return null;
    if (predicate(element)) return element;
    const children = Array.isArray(element.props?.children) ? element.props.children : [element.props?.children];
    return children.map((child) => findElement(child, predicate)).find(Boolean);
  }
  for (const reason of [invalidPreviews.error, null]) {
    const tree = CreateJobCard({ submitBlockedReason: reason });
    const button = findElement(tree, (node) => node.type === 'button' && node.props.type === 'submit');
    assert.equal(button.props.disabled, Boolean(reason));
    const form = findElement(tree, (node) => node.type === 'form');
    let prevented = false;
    form.props.onSubmit({ preventDefault() { prevented = true; } });
    assert.equal(prevented, Boolean(reason), 'keyboard/programmatic submission follows the same guard');
    if (reason) assert.equal(findElement(tree, (node) => node.props?.role === 'alert').props.children, reason);
  }
  assert.equal(submissions, 1, 'only the valid form invokes the original submit handler');
});

 test('Next cannot silently substitute history when Swing was skipped', async () => {
  const result = await executeWorkflow({ stages: ['rebalance'], selected: { rebalance: new Set(['rebalance:next']) } });
  assert.deepEqual(result.created, []);
  assert.equal(result.reservations, 0);
  assert.match(result.preflightErrors.join(' '), /Stage 2 revision/);
});

test('a saved publication pins original holdings when the account snapshot changes',async()=>{
  const r=await executeWorkflow({stages:["rebalance"],revision:123,snapshot:{...portfolioSnapshot,captured_at:"2026-10-02T21:30:00Z"}});
  assert.deepEqual(r.publications,[]);assert.equal(r.created[0].revision,123);
});

test('opening the Rebalance picker exposes saved jobs even after market close without rewriting selections', async () => {
  let candidates = [], reads = 0;
  const callback = declarations.get('loadInputCandidates').initializer.arguments[0].getText(ast);
  const { openPicker } = load(`export const openPicker = ${callback};`, {
    setInputCandidatesLoading: () => {}, setInputCandidatesError: () => {}, setInputCandidates: value => { candidates = value; },
    setSelectedInputs: () => { throw new Error('Opening a picker must not alter selection'); },
    buildNextCandidate: stage => ({ id: `${stage}:next`, source: 'next' }),
    fetchAllFullRuns: () => { throw new Error('Unbounded history fetch'); },
    fetchDashboardRecentFullRuns: async () => { reads++; return [run(446, [2232,2233]), run(443, [2226,2227])]; },
    getPreviousMarketClose: () => new Date('2026-10-03'), parseTimestampMs: Date.parse,
    isAnalysisRunForStage: () => true, sortRunsByLatestTimestamp: value => value,
    buildRunJobCandidates: runs => runs.flatMap(r => r.run_jobs.map(j => ({ id: `run:${r.id}:job:${j.job_id}` }))),
  });
  await openPicker('indmoneyUs','rebalance');
  assert.equal(reads, 1);
  assert.deepEqual(candidates.map(c => c.id), ['rebalance:next','run:446:job:2232','run:446:job:2233','run:443:job:2226','run:443:job:2227']);
  await openPicker('indmoneyUs','actionables');
  assert.equal(reads, 1, 'Final uses this workflow sources without a historical picker fetch');
  assert.deepEqual(candidates.map(c => c.id), ['actionables:next']);
});

test('Reset Defaults selects only the upcoming output for every stage', () => {
  const callback = declarations.get('resetDefaultInputCandidates').initializer.arguments[0].getText(ast);
  for (const stage of ['threats','swing','rebalance','technical','actionables']) {
    let state = { zerodha: { [stage]: new Set(['run:443:job:2227']) } };
    const { reset } = load(`export const reset = ${callback};`, {
      inputDialog: { portfolio: 'zerodha', stage }, inputCandidates: [{id:'run:443:job:2227',source:'run-job'}],
      setSelectedInputs: update => { state = update(state); },
    });
    reset();
    assert.deepEqual([...state.zerodha[stage]], [`${stage}:next`]);
  }
});

test('each card runs alone with the exact saved Stage 2 revision',async()=>{
  for(const card of ["rebalance","technical","threats","pairwise"]){
    const r=await executeWorkflow({stages:[card],revision:42});
    assert.deepEqual(r.errors,[]);assert.deepEqual(r.runReads,[]);
    assert.deepEqual(r.created.map(c=>[c.stage,c.revision]),[[card,42]]);
  }
});

test('starting a stage clears previous run/listing/provider diagnostics without changing retained run data',()=>{
 const previous={state:'failed',lastRunId:448,recommendedStocks:22,error:'Old failure',errorDetails:[{message:'old'}],partialNotice:'old',costUsd:1,provider:'old',model:'old',frozenFinal:{rows:[1]}};const before=structuredClone(previous);let visible={...previous};
 const callback=declarations.get('markRunning').initializer.arguments[0].getText(ast);
 const {mark}=load(`export const mark = ${callback};`,{updateStage:(_portfolio,_stage,info)=>{visible={...visible,...info};},recordAutoRebalanceStage:()=>{}});mark('zerodha','technical',{totalLlms:1});
 assert.equal(visible.state,'running');assert.equal(visible.lastRunId,null);assert.equal(visible.activeRunId,null);assert.equal(visible.recommendedStocks,null);assert.equal(visible.error,null);assert.deepEqual(visible.errorDetails,[]);assert.equal(visible.provider,null);assert.equal(visible.frozenFinal,undefined);assert.equal(visible.totalLlms,1);assert.deepEqual(previous,before);
});


test('Zerodha unknown numeric exposure fails before input generation without inventing zero', () => {
  const holding = { quantity: 2, t1_quantity: 0, last_price: 10 };
  const base = { holdings_count: 1, holdings: [holding], available_margin: 0, positions: { net: [], day: [] } };
  assert.doesNotThrow(() => rebalance.assertZerodhaNumericExposure(base));
  for (const key of ['quantity', 't1_quantity', 'last_price']) for (const value of [null, undefined, NaN, Infinity]) {
    const snapshot = { ...base, holdings: [{ ...holding, [key]: value }] };
    assert.throws(() => rebalance.buildRebalanceInputBundle({ market: 'india', portfolio: snapshot, swingRuns: [], threats: null, previousClose: new Date() }), /unknown numeric exposure/);
  }
  assert.throws(() => rebalance.assertZerodhaNumericExposure({ ...base, available_margin: null }), /available margin/);
  assert.doesNotThrow(() => rebalance.assertZerodhaNumericExposure({ ...base, holdings: [{ quantity: 0, t1_quantity: 0, last_price: 0 }] }));
});

test('funds context preserves captured units, zero and unknown without inventing a budget', () => {
  for (const [market, field, currency] of [['india', 'available_margin', 'INR'], ['us', 'wallet_balance', 'USD']]) {
    for (const value of [0, -5, 0.125, 100, null, undefined, NaN, Infinity, '123']) {
      const snapshot = { snapshot_date: '2020-01-01', captured_at: '2020-01-01T00:00:00Z', [field]: value };
      const before = structuredClone(snapshot);
      const actual = rebalance.formatRebalanceFunds(market, snapshot);
      const expected = typeof value === 'number' && Number.isFinite(value) ? String(value) : 'Unknown (missing or invalid)';
      assert.ok(actual.includes(`snapshot.${field}; currency: ${currency}; stored value: ${expected}`));
      assert.ok(actual.includes('captured at: 2020-01-01T00:00:00Z'));
      assert.ok(actual.includes('not a live funds refresh'));
      assert.ok(actual.includes('no deployable-budget rule'));
      assert.ok(actual.includes('Funded sizing remains unverified'));
      assert.deepEqual(snapshot, before);
      assert.equal(rebalance.formatRebalanceFunds(market, snapshot), actual);
    }
    assert.ok(rebalance.formatRebalanceFunds(market, null).includes('stored value: Unknown'));
    assert.ok(rebalance.formatRebalanceFunds(market, {}).includes('captured at: Unknown'));
  }
  assert.ok(rebalance.formatRebalanceFunds('india', { available_margin: 0 }).includes('does not prove broker-confirmed zero'));
  assert.ok(rebalance.formatRebalanceFunds('us', { wallet_balance: 1 }).includes('Buying power and margin are unknown'));
});

test('full model input and summary preview retain the same versioned funds evidence', () => {
  for (const swingDisplayMode of ['full', 'summary']) {
    const portfolio = { ...portfolioSnapshot, wallet_balance: 0 };
    const bundle = rebalance.buildRebalanceInputBundle({market: 'us', portfolio, swingRuns: [], threats: null,
      previousClose: new Date(timestamp), swingDisplayMode});
    assert.ok(bundle.includes(rebalance.formatRebalanceFunds('us', portfolio)));
    assert.equal(bundle.split('rebalance-funds/v1').length, 2);
    assert.ok(bundle.indexOf('rebalance-funds/v1') < bundle.indexOf('## 2. Completed Swing'));
  }
});

test('capture ages preserve exact timestamps, zero, old, missing, malformed and future provenance', () => {
  const now = new Date('2026-11-01T12:00:00Z');
  assert.equal(rebalance.describeRebalanceSourceAge('2026-11-01T12:00:00Z', now), 'source timestamp: 2026-11-01T12:00:00Z; age: 0 ms at 2026-11-01T12:00:00.000Z');
  assert.equal(rebalance.describeRebalanceSourceAge('2026-10-30T12:00:00Z', now), 'source timestamp: 2026-10-30T12:00:00Z; age: 172800000 ms at 2026-11-01T12:00:00.000Z');
  for (const value of [null, undefined, '', 'broken']) assert.equal(rebalance.describeRebalanceSourceAge(value, now), `source timestamp: ${value || 'unknown'}; age: unknown`);
  assert.equal(rebalance.describeRebalanceSourceAge('2026-11-02T12:00:00Z', now), 'source timestamp: 2026-11-02T12:00:00Z; age: unknown (future or invalid reference time)');
});

test('full and summary bundles honestly describe historical selection and unknown source freshness without mutation', () => {
  const now = new Date('2026-11-01T12:00:00Z');
  const selected = run();
  selected.created_at = '2020-01-01T00:00:00Z';
  const before = JSON.stringify(selected);
  for (const swingDisplayMode of ['full', 'summary']) {
    const args = { market: 'us', portfolio: portfolioSnapshot, threats: null, swingRuns: [selected], previousClose: now, now, swingDisplayMode };
    const result = rebalance.buildRebalanceInputBundle(args);
    assert.equal(rebalance.buildRebalanceInputBundle(args), result);
    assert.match(result, /Swing run #50 creation: source timestamp: 2020-01-01T00:00:00Z; age: 215697600000 ms/);
    assert.match(result, /Threat report creation: source timestamp: unknown; age: unknown/);
    assert.match(result, /exchange holidays and early closes are not validated/);
    assert.match(result, /Price as-of and exchange-session age: unknown/);
    assert.match(result, /Explicit selections may be historical/);
    assert.doesNotMatch(result, /runs found after previous market close/);
  }
  assert.equal(JSON.stringify(selected), before);
});


test("failed enabled OG rule requests a separate partial analysis and stops normal scorecard dispatch", async () => {
  const result = await executeWorkflow({ruleScreenStatus:"failed",partialRecovery:true});
  assert.deepEqual(result.degradedRequests,[100]);
  assert.equal(result.publications.length,0);
  assert.equal(result.results.length,0);
  assert.deepEqual(result.created.map(item=>item.stage),["swing"]);
  assert.match(result.mergeUpdates.find(item=>item.sourceRevision===99)?.stage2Partial.reason,/PARTIAL \/ ANALYSIS-ONLY/);
  assert.match(result.errors[0].error,/directory timeout/);
});
test("all-failed or unverified holdings block analysis-only publication and downstream dispatch", async () => {
  const result = await executeWorkflow({ruleScreenStatus:"failed"});
  assert.deepEqual(result.degradedRequests,[100]);
  assert.equal(result.publications.length,0);
  assert.equal(result.results.length,0);
  assert.match(result.mergeUpdates.find(item=>item.sourceMergeError)?.sourceMergeError,/All screeners failed or exact holdings unavailable/);
});

test("partial mandatory US rule receipt permits admitted Swing and qualifies partial merge", async () => {
  const result = await executeWorkflow({ruleScreenStatus:"partial",partialRecovery:true});
  assert.deepEqual(result.created.map(item=>item.stage),["swing"]);
  assert.deepEqual(result.degradedRequests,[100]);
  assert.match(result.errors[0].error,/trend-pullback: partial/);
});

test("terminal saved Stage 2 recovery is available for interrupted and failed exact-market parents only", () => {
  for (const portfolio of ["india", "indmoney_us"]) {
    const parent = { portfolio, sequence: 194, status: "interrupted", completed_at: timestamp };
    const allowed = (p = parent, seq = 194, existing = false, busy = false) =>
      inputs.canRecoverSavedStage2(p, portfolio, seq, existing, busy);
    assert.equal(allowed(), true);
    assert.equal(allowed({ ...parent, status: "failed" }), true);
    for (const status of ["cancelled", "completed", "queued", "processing", "partial", "running", "pending", "unknown"]) {
      assert.equal(allowed({ ...parent, status }), false, status);
    }
    for (const completed_at of [null, undefined, "", "invalid"]) {
      assert.equal(allowed({ ...parent, completed_at }), false);
    }
    assert.equal(allowed({ ...parent, portfolio: portfolio === "india" ? "indmoney_us" : "india" }), false);
    assert.equal(allowed(parent, 193), false);
    assert.equal(allowed(parent, null), false);
    assert.equal(allowed(parent, 0), false);
    assert.equal(allowed(parent, 194, true), false);
    assert.equal(allowed(parent, 194, false, true), false);
    assert.equal(allowed(null), false);
  }
  const dashboard = read("../app/console/dashboard/_components/RebalanceWorkflowSections.tsx");
  assert.match(dashboard, /recoverPartial=\{displayedWorkflowSequence != null && canRecoverSavedStage2\(latestWorkflow, broker, displayedWorkflowSequence,[\s\S]*?Boolean\(isBusy \|\| hasActiveStage \|\| savedActive\)\) \? async \(\) => \{\s*const partial = await scorecardApi\(apiService, broker\)\.degradedMerge\(displayedWorkflowSequence\)/);
});


test("existing partial native resume requires exact saved revision and terminal same-run boundary", () => {
  for (const portfolio of ["india", "indmoney_us"]) {
    const parent = { portfolio, sequence: 194, status: "interrupted", completed_at: timestamp };
    const resume = (p = parent, sequence = 194, revision = 100, sourceSequence = 194, status = "partial", busy = false) =>
      inputs.canResumeSavedPartialNative(p, portfolio, sequence, revision, sourceSequence, status, busy);
    assert.equal(resume(), true);
    assert.equal(resume({...parent,status:"failed"}), true);
    for (const state of ["cancelled", "completed", "running", "queued", "partial"]) assert.equal(resume({...parent,status:state}),false);
    assert.equal(resume(parent,194,0),false);
    assert.equal(resume(parent,194,100,193),false);
    assert.equal(resume(parent,194,100,194,"completed"),false);
    assert.equal(resume(parent,194,100,194,"partial",true),false);
    assert.equal(resume({...parent,portfolio:portfolio === "india" ? "indmoney_us" : "india"}),false);
    assert.equal(resume({...parent,completed_at:null}),false);
  }
  const api = read("../lib/independentScorecards.ts");
  assert.match(api, /resumePartialNative:[\s\S]*?degraded-merge\?resume_native_revision_id=/);
  const dashboard = read("../app/console/dashboard/_components/RebalanceWorkflowSections.tsx");
  assert.match(dashboard, /resumePartialThreat=\{[\s\S]*?\.resumePartialNative\(displayedWorkflowSequence, revisionId\)/);
  const ledger = read("../components/shared/WorkflowStageLedger.tsx");
  assert.match(ledger, /partial && resumePartialThreat && \(mergeInfo\?\.sourceMergeRevision \?\? mergeInfo\?\.sourceRevision\) != null/);
});
