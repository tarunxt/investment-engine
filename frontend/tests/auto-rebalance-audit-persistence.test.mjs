import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import "../scripts/compare-saved-scorecards.test.mjs";
import ts from "typescript";
import { createElement } from "react";
import * as jsxRuntime from "react/jsx-runtime";
import { renderToStaticMarkup } from "react-dom/server";

function compile(source) {
  const result = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
    reportDiagnostics: true,
  });
  assert.deepEqual(result.diagnostics, []);
  return result.outputText;
}
const timestampModule = { exports: {} };
new Function("exports", "module", compile(readFileSync(new URL("../lib/workflowStartTimestamp.ts", import.meta.url), "utf8")))(timestampModule.exports, timestampModule);
const { workflowStartTimestamp } = timestampModule.exports;
const helperModule = { exports: {} };
new Function("exports", "module", compile(readFileSync(new URL("../lib/autoRebalanceAudit.ts", import.meta.url), "utf8")))(helperModule.exports, helperModule);
const { AutoRebalanceAuditSession, assertAutoRebalanceRunMetadata, autoRebalanceAuditKey, restoreAutoRebalanceAuditState } = helperModule.exports;
const planSource = readFileSync(new URL("../lib/rebalanceStageInputs.ts", import.meta.url), "utf8");
const planAst = ts.createSourceFile("inputs.ts", planSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const planExports = {};
const extractedPlanHelpers = ["validId", "technicalInputPlanIssue", "canRecoverSavedStage2", "canResumeSavedPartialNative"].map(name => {
  const node = planAst.statements.find(node => node.name?.getText(planAst) === name);
  assert.ok(node, `use the real ${name} helper in the extracted workflow`);
  return node.getText(planAst);
}).join("\n");
new Function("exports", compile(extractedPlanHelpers))(planExports);
const { technicalInputPlanIssue, canRecoverSavedStage2, canResumeSavedPartialNative } = planExports;
const boardExports = {};
new Function("exports","require",compile(readFileSync(new URL("../lib/scorecardBoard.ts", import.meta.url),"utf8")))(boardExports,()=>({}));
const preflightExports = {};
new Function("exports", compile(readFileSync(new URL("../lib/rebalancePreflight.ts", import.meta.url), "utf8")))(preflightExports);
const pairwiseExports = {};
new Function("exports", compile(readFileSync(new URL("../lib/pairwisePresentation.ts", import.meta.url), "utf8")))(pairwiseExports);
const priceExports = {};
new Function("exports", compile(readFileSync(new URL("../lib/technicalPriceEvidence.ts", import.meta.url), "utf8")))(priceExports);
const rebalanceSource = readFileSync(new URL("../lib/rebalance.ts", import.meta.url), "utf8");
const rebalanceAst = ts.createSourceFile("rebalance.ts", rebalanceSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const holdingsGuard = rebalanceAst.statements.find((node) => node.name?.getText(rebalanceAst) === "assertIndmoneyHoldingsSnapshot");
assert.ok(holdingsGuard, "use the real holdings guard in the extracted workflow");
const holdingsExports = {};
new Function("exports", compile(holdingsGuard.getText(rebalanceAst)))(holdingsExports);
const { assertIndmoneyHoldingsSnapshot } = holdingsExports;
const snapshotExports = {};
new Function("exports", "require", compile(readFileSync(new URL("../lib/indmoneySnapshotSource.ts", import.meta.url), "utf8")))(snapshotExports, () => holdingsExports);
const { readIndmoneySnapshotSource } = snapshotExports;
const holdingsSnapshot = {
  id: 7001, parse_status: "parsed", holdings_count: 1, reported_holdings_count: 1, captured_at: "2025-01-15T12:00:00Z",
  holdings: [{ symbol: "ABC", quantity: 0.125 }],
};
const swingExports = {};
new Function("exports", compile(readFileSync(new URL("../lib/swingTrade.ts", import.meta.url), "utf8")))(swingExports);
const fixtureSwingSettings = { stockCount: "8", investmentAmount: "1,25,000", horizon: "2–6 weeks" };
const fixtureUsSwingSettings = { stockCount: "12", investmentAmount: "2,50,000", horizon: "4–8 weeks" };
const swingPrompts = {
  zerodha: swingExports.buildSwingTradePrompt("india", fixtureSwingSettings.investmentAmount, fixtureSwingSettings),
  indmoneyUs: swingExports.buildSwingTradePrompt("us", fixtureUsSwingSettings.investmentAmount, fixtureUsSwingSettings, { rate: 100, label: "Fixture rate" }),
};
const workflowSource = readFileSync(new URL("../app/console/dashboard/_components/RebalanceWorkflowSections.tsx", import.meta.url), "utf8");
function extract(start, end) {
  const index = workflowSource.indexOf(start);
  const finish = workflowSource.indexOf(end, index);
  assert.ok(index >= 0 && finish > index);
  return workflowSource.slice(index, finish);
}
const callbacks = extract("  const getAuditSession = useCallback(", "  // Poll ownership changes");
const workflow = extract("  const runWorkflow = useCallback(", "  const restoredIndia =");
const executable = compile(`${callbacks}\n${workflow}\nreturn { getAuditSession, recordAutoRebalanceStage, markCompleted, runWorkflow };`);
const stages = ["sync", "swing", "threats", "pairwise", "rebalance", "technical", "actionables"];
const metadata = (portfolio = "india", sequence = 42) => ({ auto_rebalance_portfolio: portfolio, auto_rebalance_sequence: sequence, auto_rebalance_label: `${portfolio} ${sequence}` });
const deferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
};
async function until(check) {
  for (let i = 0; i < 100 && !check(); i += 1) await new Promise((resolve) => setImmediate(resolve));
  assert.ok(check(), "expected asynchronous checkpoint was reached");
}

function harness({ sleep, extraScreens=[], excluded, boardOverride, createSwing, startScreens, analysisOnly = false, formulaScore = 0, intercept, read, email, reserve, quoteRead, providerDirectory, startTechnical, scoreResult, waitForStageRun, snapshot = holdingsSnapshot, selection = ["swing", "rebalance", "technical", "actionables"] } = {}) {
  const durable = new Map();
  const auditWrites = [];
  const emails = [];
  const modelCalls = [];
  const consensusCalls = [];
  const delays = [];
  const timers = [];
  const updates = [];
  const alerts = [];
  const view = { preflightErrors: {}, audits: {}, warnings: {}, running: {zerodha:false,indmoneyUs:false}, states: Object.fromEntries(["zerodha", "indmoneyUs"].map((p) => [p, Object.fromEntries(stages.map((stage) => [stage, { state: "idle" }]))])) };
  const set = (key) => (value) => { view[key] = typeof value === "function" ? value(view[key]) : value; };
  const active = { current: {} };
  const sessions = { current: {} };
  const executions = Object.fromEntries(["zerodha", "indmoneyUs"].map(portfolio => [
    portfolio, {executing:false, cancelled:false, paused:false, jobs:[]},
  ]));
  const execution = executions.zerodha;
  const apiService = {
    post: startScreens ?? (async () => ({})),
    updateAutoRebalanceStage: async (portfolio, sequence, stage, payload) => {
      const args = { portfolio, sequence, stage, payload: structuredClone(payload) };
      auditWrites.push(args);
      const override = await intercept?.(args, auditWrites);
      if (override) return override;
      const existing = durable.get(`${portfolio}:${sequence}:${stage}`);
      const saved = existing && ["completed", "partial", "failed", "skipped", "paused", "cancelled", "interrupted"].includes(existing.status)
        ? existing
        : { stage, ...payload };
      durable.set(`${portfolio}:${sequence}:${stage}`, saved);
      return saved;
    },
    getAutoRebalanceHistoryDetail: async (portfolio, sequence) => {
      if (read) return read({ portfolio, sequence, durable });
      const savedStages = stages.map((stage) => durable.get(`${portfolio}:${sequence}:${stage}`)).filter(Boolean);
      return { portfolio, sequence, status: savedStages.length === stages.length && savedStages.every((stage) => ["completed", "partial", "skipped"].includes(stage.status)) ? "completed" : "processing", stages: savedStages };
    },
    queueAutoRebalanceCompletionEmail: async (payload) => {
      emails.push(payload);
      return email?.(payload);
    },
    getProviders: providerDirectory ?? (async () => [{ provider: "existing", model: "chosen" }]),
    indmoneyUsPortfolioOverview: async () => ({ latest: snapshot }),
    indmoneyUsThreatsLatest: async () => ({ analysis: { snapshot_id: snapshot?.id, captured_at: snapshot?.captured_at } }),
    zerodhaPortfolioOverview: async () => ({ latest: { captured_at: "2026-10-29T09:17:00Z" } }),
    zerodhaThreatsLatest: async () => ({ analysis: { captured_at: "2026-10-29T09:17:00Z" } }),
    zerodhaDisplayQuotes: quoteRead ?? (async () => ({ quotes: [], missing: [] })),
    indmoneyUsCreatePortfolioSnapshot: async () => snapshot,
    createRun: async (payload) => { modelCalls.push(payload); return createSwing ? createSwing(payload) : { id: modelCalls.length }; },
  };
  const publications = [], finals = [];
  const cards = ["rebalance","technical","threats","pairwise"];
  const indiaBoard = {catalog:[], ...(boardOverride ?? {version:0,enabled:cards,custom:[]})};
  const scorecards = {
    publish: async body=>{publications.push(body);return {id:17};},
    read: async id=>({id,attempts:[],finals:[],manifest:{stocks:[{listing:"NSE:TEST"}]}}),
    start: async (revision,card,body)=>{
      modelCalls.push({revision,card,...body});
      return card === "technical" && startTechnical ? startTechnical(body) : {id:modelCalls.length,run_id:modelCalls.length};
    },
    result: scoreResult ?? (async id=>({id,status:"completed",scored:1,rows:[{listing:"NSE:TEST",score:50}]})),
    savedPolicy: async ()=>null,
    finalize: async (id, sequence, attempts, policy, _recoveries, pending) => {
      finals.push({id, sequence, attempts, policy, pending});
      return {id:pending?.length ? 69 : 70, schema:"independent-scorecards-v1", attempts,
        rows:[{final:50, status:"Complete", action:"Hold", suggested_units:0}]};
    },
  };
  const bindings = {
    recordWorkflowObservation: () => {},
    pairPlanningBudget: {}, runSpendLimit: {}, ...pairwiseExports, scoreSupportedFactors: false,
    indiaBoard, usBoard:{version:0,enabled:cards,custom:[],catalog:[],weights:{rebalance:50,technical:22.22,threats:22.22,pairwise:5.56}},
    usBoardIssue:"", reloadUsBoard:()=>{}, boardIssue:"", reloadBoard:()=>{}, screenLibrary:{assigned:{og:["swing",...extraScreens]}},screenLibraryIssue:"",
    usScreenLibrary:{assigned:{og:["swing"]}}, usScreenLibraryIssue:"", reloadUsScreeners:()=>{},
    excludedExtras:{zerodha:excluded ?? (selection.includes("swing")?[]:["merge"]),indmoneyUs:selection.includes("swing")?[]:["merge"]}, setCustomStatuses:()=>{},
    parameterWaitSelection:{zerodha:false,indmoneyUs:false},
    boardApi:(_,market)=>({read:async()=>market==="indmoney_us"?bindings.usBoard:indiaBoard,start:async(revision,card,sequence)=>scorecards.start(revision,card,{sequence})}),
    additionalBoardCards:boardExports.additionalBoardCards,
    isCsvScorecard:boardExports.isCsvScorecard,
    boardWeights:b=>({rebalance:0,technical:0,threats:0,pairwise:0,...b.weights}),
    cards, isCard:key=>cards.includes(key), sourceSelections:{zerodha:17,indmoneyUs:17},setSourceSelections:()=>{},cardPolicies:{},scorecardApi:()=>scorecards,migratedPolicy:()=>({weights:{rebalance:45,technical:45,threats:5,pairwise:5}}), isUsableStageJob:()=>true,
    isUsRuleOnlyPlan: () => false, claimIndiaCoordinator: async () => () => {}, claimIndmoneyCoordinator: async () => () => {}, saveIndiaCheckpoint: () => {}, clearIndiaCheckpoint: () => {},
    workflowControlKey: (_owner,_sequence,market) => market, localStorage: {getItem: (market) => executions[market==="india"?"zerodha":"indmoneyUs"].paused ? "pause" : null},
    runtimeOwner: { id: 7 }, isCurrentWorkflowOwner: () => true, requireWorkflowOwner: owner => owner,
    actionablesActivityKey: helperModule.exports.actionablesActivityKey, announceActionablesActivity: helperModule.exports.announceActionablesActivity,
    savedStageReadGeneration: {current:0}, setWorkflowHistoryError: set("historyError"),
    readLatestIndmoneySnapshot: () => apiService.indmoneyUsPortfolioOverview(),
    readIndmoneySnapshotSource, useCallback: (fn) => fn, technicalInputPlanIssue, AutoRebalanceAuditSession, assertAutoRebalanceRunMetadata, autoRebalanceAuditKey, assertIndmoneyHoldingsSnapshot,
    activeAutoRebalanceMetadataRef: active, auditSessionsRef: sessions,
    apiService, sleep: sleep ?? (async (ms) => { delays.push(ms); }),
    setAuditStates: set("audits"), setCompletionEmailWarnings: set("warnings"), setStates: set("states"),
    updateStage: (portfolio, stage, info) => { updates.push({ portfolio, stage, info }); view.states[portfolio][stage] = { ...view.states[portfolio][stage], ...info }; },
    withInrCost: (info) => info, usdInrRate: 1, verifiedRate: 1, STAGE_ORDER: stages,
    specificMode: { zerodha: true, indmoneyUs: true },
    selectedStages: { zerodha: new Set(selection), indmoneyUs: new Set(selection) },
    selectedInputs: Object.fromEntries(["zerodha", "indmoneyUs"].map((p) => [p, Object.fromEntries(stages.map((stage) => [stage, new Set([`${stage}:next`])]))])),
    workflowExecution:{current:executions}, runningPortfolios:view.running,
    latestIndiaWorkflow:null,latestUsWorkflow:null,
    ...preflightExports, validateTechnicalInstruments: priceExports.validateTechnicalInstruments,
    setPreflightPortfolio: set("checking"), setPreflightErrors: set("preflightErrors"),
    getCompatibleTargets: () => [{ provider: "existing", model: "chosen", sample_count: 3 }], targetKey: target => `${target.provider}::${target.model}`,
    loadModelPreferences: async () => ({}), resolveStageModelKeys: () => [{ provider: "existing", model: "chosen", sample_count: 3 }].map(target => `${target.provider}::${target.model}`),
    setRunningPortfolio: (portfolio,running) => {view.running[portfolio]=running;}, setWorkflowPaused: () => {},
    reserveAutoRebalanceRunMetadata: reserve ?? (async (p) => metadata(p === "zerodha" ? "india" : "indmoney_us")),
    analysisOnlyRuns: { zerodha: analysisOnly, indmoneyUs: analysisOnly }, setAnalysisOnlyRuns: () => {}, setActiveAutoRebalanceMetadata: () => {}, setSpecificMode: () => {}, setSelectedStages: () => {}, setSelectedInputs: () => {}, setLastAutoRebalanceCosts: () => {},
    buildZerodhaPopupFeatures: () => "", ensureZerodhaConnectedForSync: async () => {},
    onDashboardRefresh: async () => {},
    waitForRunWithStageHandling: waitForStageRun ?? (async (_, stage, id) => ({
      id, status: "completed",
      run_jobs: stage === "swing" ? [{ job_id: id, job: { id, status: "completed", response: "Saved Swing output" } }] : [],
    })),
    screenerApi: () => "/screeners", retryWorkflowRead: (read) => read(),
    swingPrompts, getSwingTradeDefaultExportSheetName: () => "existing sheet",
    getLatestMatchingRebalanceRuns: runs => runs,
    getSelectedStageRunIds: () => [], selectStageRunInputs: () => [], deduplicateStageRunInputs: runs => runs,
    buildOutputSourceJobs: async () => [], getPreviousMarketClose: () => new Date(),
    buildRebalanceInputBundle: () => "snapshot", ensureRebalanceFlowMarker: p => p,
    buildRebalancePrompt: () => "rebalance", getRebalanceDefaultExportSheetName: () => "sheet",
    captureUsValuation: async () => ({schema:"us-valuation-v1"}),
    captureIndiaValuation: async () => { throw new Error("Valuation inputs unavailable in audit persistence fixture"); },
    parseApiTimestamp: value => value ? new Date(value) : null,
    scoreMatrixFormulaConfig: {}, auditResponseHashes: async () => ({}),
    buildConsensusRows: (...args) => { consensusCalls.push(args); return [{ key: "NSE:TEST", exchange: "NSE", symbol: "TEST", rows: [] }]; },
    buildTechnicalScanMap: () => ({}), resolveTechnicalPriceEvidence: quoteRead ? priceExports.resolveTechnicalPriceEvidence : async () => "", buildTechnicalScanPrompt: () => "technical",
    buildZerodhaBasketPreviewOrders: () => [],
    buildDashboardActionRows: rows => rows.map(stock => ({ stock, formulaAction: "Hold", formulaScore, formulaEstimate: {}, detail: {} })),
    getSelectedThreatJobIds: () => [], deduplicateThreatStageInputs: (input) => input,
    buildRunPayload: (payload) => payload, summarizeRun: () => ({ runStatus: "completed" }), getRunProgress: () => ({ completedLlms: 1, totalLlms: 1 }), swingRecommendationCounts: () => ({recommendedStocks:2,commonStocks:1}), countUniqueStocksFromRun: () => 1, listingsFromSwingRun: () => ["NSE:TEST"], workflowRanking: () => [],
    getStageTileLabel: (stage) => stage, normalizeError: (error) => error.message,
    RecordedWorkflowStageFailure: class extends Error {}, WORKFLOW_COMPLETION_RESET_DELAY_MS: 1,
    getWorkflowRunCost: () => 0,
    window: { setTimeout: (fn) => { timers.push(fn); }, dispatchEvent: () => {}, alert: (message) => { alerts.push(message); } },
    CustomEvent: class {}, console: { error: () => {} },
  };
  return { publications,finals,...new Function(...Object.keys(bindings), executable)(...Object.values(bindings)), view, active, sessions, execution, executions, auditWrites, emails, modelCalls, consensusCalls, delays, timers, durable, updates, alerts };
}

for (const rejectedStage of ["sync", "actionables"]) {
  test(`actual workflow retains model output when ${rejectedStage} audit never persists`, async () => {
    const h = harness({ intercept: async ({ stage, payload }) => {
      if (stage === rejectedStage && ["skipped", "completed"].includes(payload.status)) throw new Error("audit storage unavailable");
    } });
    await h.runWorkflow("zerodha");
    assert.equal(h.view.audits.zerodha.status, "failed");
    assert.equal(h.modelCalls.length, 3, JSON.stringify(h.updates.filter(x => x.info.error)));
    assert.deepEqual(h.modelCalls[0].targets, [{ provider: "existing", model: "chosen", sample_count: 3 }]);
    assert.equal(h.modelCalls[0].prompt, swingPrompts.zerodha);
    assert.match(h.modelCalls[0].prompt, /Choose exactly 8 stocks/);
    assert.equal(h.modelCalls[0].prompt.match(/INR 1,25,000/g)?.length, 5);
    assert.match(h.modelCalls[0].prompt, /reaching target in 2–6 weeks/);
    assert.doesNotMatch(h.modelCalls[0].prompt, /50,000|1–3 months|2–12 weeks/i);
    assert.equal(h.view.states.zerodha.swing.state, "completed");
    assert.equal(h.view.states.zerodha.actionables.state, "completed");
    assert.equal(h.updates.filter(({ info }) => info.state === "failed").length, 0, "audit failure is not an LLM failure");
    assert.equal(h.emails.length, 0);
    assert.equal(h.timers.length, 0, "unsaved workflow does not reset to a successful idle state");
    const failures = h.auditWrites.filter(({ stage, payload }) => stage === rejectedStage && ["skipped", "completed"].includes(payload.status));
    assert.equal(failures.length, 3);
    assert.deepEqual(failures[0], failures[2], "retry preserves identity and metadata");
    assert.equal(h.execution.executing, false);
  });
}

test("actual markCompleted returns persistence and keeps output available while audit is pending", async () => {
  const block = deferred();
  const h = harness({ intercept: () => block.promise });
  h.active.current.zerodha = metadata();
  const completion = h.markCompleted("zerodha", "actionables", { runStatus: "fresh data loaded" });
  assert.equal(typeof completion.then, "function");
  await until(() => h.auditWrites.length === 1);
  assert.equal(h.view.states.zerodha.actionables.state, "completed");
  assert.equal(h.view.audits.zerodha.status, "pending");
  block.resolve();
  assert.deepEqual(await completion, { saved: true });
});

test("INDmoney retries the same sync receipt before starting Swing", async () => {
  let attempts = 0;
  const retry = deferred();
  const h = harness({ selection: ["sync", "swing"], intercept: async ({ stage, payload }) => {
    if (stage !== "sync" || payload.status !== "completed") return;
    if (++attempts === 1) throw new Error("capture is later than the sync completion");
    await retry.promise;
  } });
  const run = h.runWorkflow("indmoneyUs");
  await until(() => attempts === 2);
  assert.equal(h.modelCalls.length, 0);
  retry.resolve();
  await run;
  const syncWrites = h.auditWrites.filter(({ stage, payload }) => stage === "sync" && payload.status === "completed");
  assert.equal(syncWrites.length, 2);
  assert.deepEqual(syncWrites[0], syncWrites[1]);
  assert.equal(h.modelCalls.length, 1);
});

test("INDmoney cannot start Swing with a different saved holdings capture", async () => {
  const h = harness({ selection: ["sync", "swing"], intercept: ({ stage, payload }) => {
    if (stage === "sync" && payload.status === "completed") {
      return { stage, status: payload.status, summary: {
        ...payload.summary, portfolio_snapshot_at: "2025-01-15T12:01:00Z",
      } };
    }
  } });
  await h.runWorkflow("indmoneyUs");
  assert.equal(h.modelCalls.length, 0);
  assert.equal(h.publications.length, 0);
  assert.ok(h.updates.some(({ stage, info }) => stage === "sync" &&
    info.state === "failed" && /different holdings capture/.test(info.error)));
});

test("actual workflow waits for last stage and durable history before email", async () => {
  const lastWrite = deferred();
  const read = deferred();
  const h = harness({ intercept: ({ stage, payload }) => stage === "actionables" && payload.status === "completed" ? lastWrite.promise : undefined, read: () => read.promise });
  const running = h.runWorkflow("zerodha");
  await until(() => h.auditWrites.some(({ stage, payload }) => stage === "actionables" && payload.status === "completed"));
  assert.equal(h.emails.length, 0);
  assert.equal(h.view.audits.zerodha.status, "pending");
  lastWrite.resolve();
  await until(() => h.durable.get("india:42:actionables")?.status === "completed");
  assert.equal(h.emails.length, 0);
  read.resolve({ portfolio: "india", sequence: 42, status: "completed", stages: [...h.durable.values()] });
  await running;
  assert.equal(h.emails.length, 1);
  assert.equal(h.view.audits.zerodha.status, "saved");
  assert.equal(h.timers.length, 1);
  assert.equal(h.modelCalls.length, 3);
});

test("actual workflow retries only identical metadata and queues email once after recovery", async () => {
  let attempts = 0;
  const h = harness({ intercept: async ({ stage, payload }) => {
    if (stage === "actionables" && payload.status === "completed" && ++attempts < 3) throw new Error("temporary failure");
  } });
  await h.runWorkflow("zerodha");
  assert.equal(attempts, 3);
  assert.equal(h.modelCalls.length, 3);
  assert.equal(h.emails.length, 1);
  assert.deepEqual(h.delays, [500, 1000]);
});

test("a lost final response reconciles committed audit without repeating model work", async () => {
  let h;
  h = harness({ intercept: async ({ portfolio, sequence, stage, payload }) => {
    if (stage === "actionables" && payload.status === "completed") {
      h.durable.set(`${portfolio}:${sequence}:${stage}`, { stage, ...payload });
      throw new Error("response lost after commit");
    }
  } });
  await h.runWorkflow("zerodha");
  assert.equal(h.view.audits.zerodha.status, "saved");
  assert.equal(h.emails.length, 1);
  assert.equal(h.modelCalls.length, 3);
});

for (const mismatch of ["sequence", "portfolio", "parent", "stage", "run", "summary"]) {
  test(`durable ${mismatch} mismatch blocks actual workflow email`, async () => {
    const h = harness({ read: ({ durable }) => ({
      portfolio: mismatch === "portfolio" ? "indmoney_us" : "india",
      sequence: mismatch === "sequence" ? 41 : 42,
      status: mismatch === "parent" ? "queued" : "completed",
      stages: [...durable.values()].map((saved) => saved.stage === "swing" ? { ...saved, ...(mismatch === "stage" ? { status: "processing" } : {}), ...(mismatch === "run" ? { run_id: 999 } : {}), ...(mismatch === "summary" ? { summary: {} } : {}) } : saved),
    }) });
    await h.runWorkflow("zerodha");
    assert.equal(h.emails.length, 0);
    assert.equal(h.view.audits.zerodha.status, "failed");
    assert.equal(h.modelCalls.length, 3);
  });
}

test("exhausted history reads preserve outputs and withhold completion email", async () => {
  let reads = 0;
  const h = harness({ read: () => { reads += 1; throw new Error("history unavailable"); } });
  await h.runWorkflow("zerodha");
  assert.equal(reads, 3);
  assert.equal(h.emails.length, 0);
  assert.equal(h.view.audits.zerodha.status, "failed");
  assert.match(h.view.audits.zerodha.message, /history unavailable/);
  assert.equal(h.view.states.zerodha.actionables.state, "completed");
  assert.equal(h.modelCalls.length, 3);
});

test("late old-run persistence cannot update a newer run or another portfolio", async () => {
  const oldWrite = deferred();
  const h = harness({ intercept: ({ sequence }) => sequence === 42 ? oldWrite.promise : undefined });
  h.active.current.zerodha = metadata();
  const old = h.markCompleted("zerodha", "swing", { lastRunId: 11 });
  await until(() => h.auditWrites.length === 1);
  h.active.current.zerodha = metadata("india", 43);
  await h.markCompleted("zerodha", "swing", { lastRunId: 22 });
  h.active.current.indmoneyUs = metadata("indmoney_us", 43);
  await h.markCompleted("indmoneyUs", "actionables", {});
  oldWrite.reject(new Error("old run unavailable"));
  await old;
  assert.equal(h.view.audits.zerodha.key, "india:43");
  assert.equal(h.view.audits.zerodha.status, "saved");
  assert.equal(h.view.audits.indmoneyUs.key, "indmoney_us:43");
  assert.equal(h.view.audits.indmoneyUs.status, "saved");
  assert.deepEqual(h.auditWrites.filter(({ sequence }) => sequence === 42).map(({ portfolio, payload }) => [portfolio, payload.run_id]), [["india", 11], ["india", 11], ["india", 11]]);
});

test("serialized stage writes prevent a late processing write from overtaking completion", async () => {
  const processing = deferred();
  const h = harness({ intercept: ({ payload }) => payload.status === "processing" ? processing.promise : undefined });
  h.active.current.zerodha = metadata();
  const first = h.recordAutoRebalanceStage("zerodha", "swing", "processing");
  const last = h.markCompleted("zerodha", "swing", { lastRunId: 1 });
  await until(() => h.auditWrites.length === 1);
  assert.equal(h.auditWrites[0].payload.status, "processing");
  processing.resolve();
  await Promise.all([first, last]);
  assert.deepEqual(h.auditWrites.map(({ payload }) => payload.status), ["processing", "completed"]);
  assert.equal(h.durable.get("india:42:swing").status, "completed");
});

test("terminal metadata preserves the job link even when its earlier processing write failed", async () => {
  const h = harness({ intercept: ({ payload }) => {
    if (payload.status === "processing") throw new Error("processing audit unavailable");
  } });
  h.active.current.zerodha = metadata();
  const processing = await h.recordAutoRebalanceStage("zerodha", "threats", "processing", {}, { jobId: 42 });
  assert.equal(processing.saved, false);
  const completed = await h.markCompleted("zerodha", "threats", { runStatus: "completed", totalLlms: 1 });
  assert.equal(completed.saved, true);
  assert.equal(h.durable.get("india:42:threats").job_id, 42);
  assert.equal(h.auditWrites.length, 4);
  assert.equal(h.modelCalls.length, 0);
});

test("cancel during durable reconciliation cannot queue completion email", async () => {
  const blocked = deferred();
  const h = harness({ read: () => blocked.promise });
  const running = h.runWorkflow("zerodha");
  await until(() => h.durable.get("india:42:actionables")?.status === "completed");
  h.execution.cancelled = true;
  blocked.resolve({ portfolio: "india", sequence: 42, status: "completed", stages: [...h.durable.values()] });
  await running;
  assert.equal(h.emails.length, 0);
});

test("a second start and a previous run's reset timer cannot mutate an active run", async () => {
  const h = harness();
  await h.runWorkflow("zerodha");
  const before = structuredClone(h.view.states);
  h.execution.executing = true;
  await h.runWorkflow("zerodha");
  assert.equal(h.modelCalls.length, 3);
  h.timers[0]();
  assert.deepEqual(h.view.states, before);
});

test("both broker coordinators can dispatch at once and cancellation stays with its broker", async () => {
  const swingIndia = deferred(), swingUs = deferred();
  const h = harness({
    selection: ["swing"],
    createSwing: payload => payload.runMetadata.auto_rebalance_portfolio === "india" ? swingIndia.promise : swingUs.promise,
  });
  const india = h.runWorkflow("zerodha");
  const us = h.runWorkflow("indmoneyUs");
  await until(() => h.modelCalls.length === 2);
  assert.deepEqual(new Set(h.modelCalls.map(call => call.runMetadata.auto_rebalance_portfolio)), new Set(["india", "indmoney_us"]));
  assert.deepEqual(h.view.running, {zerodha:true,indmoneyUs:true});

  await h.runWorkflow("zerodha");
  await h.runWorkflow("indmoneyUs");
  assert.equal(h.modelCalls.length, 2, "each broker still rejects a duplicate start");

  h.executions.indmoneyUs.cancelled = true;
  swingUs.resolve({id:82});
  await us;
  assert.deepEqual(h.view.running, {zerodha:true,indmoneyUs:false});
  assert.equal(h.execution.cancelled, false);
  swingIndia.resolve({id:81});
  await india;
  assert.deepEqual(h.view.running, {zerodha:false,indmoneyUs:false});
  assert.equal(h.durable.get("india:42:swing")?.status, "completed");
  assert.equal(h.auditWrites.some(({portfolio,payload}) => portfolio === "india" && payload.status === "cancelled"), false);
});

test("email failure is visible and does not turn completed model work into a failed stage", async () => {
  const h = harness({ email: async () => { throw new Error("email acknowledgement unavailable"); } });
  await h.runWorkflow("zerodha");
  assert.match(h.view.warnings.zerodha, /Completion email was not confirmed/);
  assert.equal(h.view.audits.zerodha.status, "saved");
  assert.equal(h.view.states.zerodha.actionables.state, "completed");
  assert.equal(h.modelCalls.length, 3);
});

test("workflow card retains pending status and omits the failed-history banner", () => {
  const source = compile(`${extract("  const renderSectionCard =", "  useEffect(() => {")}\nreturn renderSectionCard;`);
  const workflowStates = Object.fromEntries(stages.map((stage) => [stage, stage === "actionables"
    ? { state: "idle", runStatus: "not started" }
    : { state: "completed" }]));
  for (const status of ["pending", "failed"]) {
    const bindings = {
      indiaBoard:null, boardIssue:"", reloadBoard:()=>{}, apiService:{}, customStatuses:{},excludedExtras:{zerodha:[]},basketV2Enabled:true,
      runtimeOwner: { id:7 },
      indiaScreeners:{library:{assigned:{og:["swing"]}},remove:()=>{}},indiaScorecardRemoval:{remove:()=>{}},
      TileRunSelection:{Provider:({children})=>children},CustomBoardTiles:()=>null,
      cards:["rebalance","technical","threats","pairwise"],
      isCard:stage=>["rebalance","technical","threats","pairwise"].includes(stage),exports: {}, technicalInputPlanIssue, canRecoverSavedStage2, canResumeSavedPartialNative, selectedInputs: { zerodha: { technical: new Set(["technical:next"]) } },
      require: (name) => { assert.equal(name, "react/jsx-runtime"); return jsxRuntime; },
      scoreRevision: null, zerodhaBasketOrders: [], latestIndiaWorkflow: null, indiaHistoryReady:true, preparedSwing: null, actionablesRecovery: null, RunSideEffectPolicyNotice: () => null,
      auditStates: { zerodha: { key: "india:42", label: "India 42", status, message: "History not acknowledged" } },
      workflowStartTimestamp, activeAutoRebalanceMetadata: {}, preflightPortfolios: {}, preflightErrors: {}, completionEmailWarnings: {}, runningPortfolios: {}, workflowExecution:{current:{zerodha:{}}}, states: { zerodha: workflowStates },
      hasActiveWorkflowStage: () => false, getQueuedStages: () => new Set(), activeExecution: value => ["queued", "running", "processing"].includes(value),
      technicalRecoveryActive: false, pairRecoveryActive: false, pairRecovery: undefined,
      pairPlanningBudget: {}, runSpendLimit: {}, RunSpendLimitNotice: () => null, scoreSupportedFactors: true,
      analysisOnlyRuns: { zerodha: false, indmoneyUs: true },
      AnalysisOnlyRunControl: ({ checked, disabled }) => createElement("input", {
        "aria-label": "Analysis only", type: "checkbox", checked, disabled, readOnly: true,
      }),
      specificMode: { zerodha: false }, selectedStages: { zerodha: new Set() },
      shouldShowQuotaLlmSwitchWarning: () => false, Link: "a", History: "span", Loader2: "span", Play: "span", Button: "button",
      URLs: { routes: { console: { autoRebalanceRuns: () => "/console/auto-rebalance-runs?portfolio=zerodha" } } },
      formatTimestamp: () => "03 Oct", formatCompactStageTime: value => value ?? "Not available", isBusy: false, STAGE_ORDER: stages, now: 0,
      ZerodhaRunGate: ({ children }) => children, getBrokerStatus: () => {}, connectBroker: () => {},
      WorkflowStageTile: ({ stage, onPlaceOrderClick, onPlaceOrderV2Click, placeOrderLabel, placeOrderUnavailable }) => createElement("div", null,
        createElement("button", null, `View output ${stage}`),
        onPlaceOrderClick && createElement("button", {onClick:onPlaceOrderClick, disabled:Boolean(placeOrderUnavailable)}, placeOrderLabel),
        onPlaceOrderV2Click && createElement("button", {onClick:onPlaceOrderV2Click, disabled:Boolean(placeOrderUnavailable)}, "View Final Basket 2")),
      stageLedger: false, ledgerView: "ledger", surface: undefined,
      WorkflowStageLedger: ({ children }) => createElement("div", null, children),
      indiaSelection:{ready:true,waitForParameters:false,select:()=>{}},usSelection:{ready:true,waitForParameters:false,select:()=>{}},
      RebalanceStockFlowTrigger: () => null, getWorkflowRunDuration: () => null,
      getWorkflowRunCost: () => ({}), formatRebalanceCost: () => "Usage unavailable", usdInrRate: 1, costRateLabel: "Test rate", savedRunCosts: {},
    };
    const card = new Function(...Object.keys(bindings), source)(...Object.values(bindings));
    const html = renderToStaticMarkup(card({ portfolio: "zerodha", title: "Run Zerodha Auto-Rebalance", buttonLabel: "Run" }));
    if (status === "pending") assert.match(html, /Completed outputs remain available/);
    assert.match(html, /<button disabled="">View Final Basket<\/button>/);
    assert.match(html, /<button disabled="">View Final Basket 2<\/button>/);
    const brokerBindings = { ...bindings, surface: { market: "india" } };
    const brokerCard = new Function(...Object.keys(brokerBindings), source)(...Object.values(brokerBindings));
    const brokerHtml = renderToStaticMarkup(brokerCard({ portfolio: "zerodha", title: "Run Zerodha Auto-Rebalance", buttonLabel: "Run" }));
    assert.match(brokerHtml, /<input[^>]*aria-label="Analysis only"/);
    assert.doesNotMatch(brokerHtml, /aria-label="Analysis only"[^>]*checked=""/);
    const usBindings = {
      ...brokerBindings, surface: { market: "indmoneyUs" },
      states: { ...bindings.states, indmoneyUs: workflowStates },
      workflowExecution: { current: { zerodha: {}, indmoneyUs: {} } },
      latestUsWorkflow: null, usHistoryReady: true, usBoard: null,
      usScorecardRemoval: bindings.indiaScorecardRemoval, usScreeners: bindings.indiaScreeners,
      usRevision: null, indmoneyAllocationUniverse: [],
      excludedExtras: { ...bindings.excludedExtras, indmoneyUs: [] },
      selectedStages: { ...bindings.selectedStages, indmoneyUs: new Set() },
    };
    const usCard = new Function(...Object.keys(usBindings), source)(...Object.values(usBindings));
    const usHtml = renderToStaticMarkup(usCard({ portfolio: "indmoneyUs", title: "OG Strategy", buttonLabel: "Run" }));
    assert.match(usHtml, /aria-label="Analysis only"[^>]*checked=""/);
    const restored = { ...brokerBindings, latestIndiaWorkflow:{sequence:42,portfolio:"india",status:"processing",stages:[]},
      activeExecution:value=>value==="processing", runtimeOwner:{id:7}, loadLatestIdleStageInfo:async()=>{},
      SavedWorkflowControls:({workflow})=>createElement("button",null,"Pause and Kill "+workflow.sequence) };
    const restoredCard = new Function(...Object.keys(restored), source)(...Object.values(restored));
    const restoredHtml = renderToStaticMarkup(restoredCard({ portfolio:"zerodha",title:"OG Strategy",buttonLabel:"Run" }));
    assert.match(restoredHtml,/Pause and Kill 42/);
    assert.match(restoredHtml, /aria-label="Analysis only"[^>]*disabled=""/);
    assert.doesNotMatch(restoredHtml,/>RUN</);

    const savedSwing = {
      ...workflowStates.swing, workflowSequence: 42, sourceRevision: 93,
      parameterCsv: { sequence: 42, status: "accepted", revision: 93 },
    };
    const renderStage4 = (receipts) => {
      const deps = {
        ...restored,
        states: { zerodha: { ...workflowStates, swing: savedSwing } },
        latestIndiaWorkflow: { ...restored.latestIndiaWorkflow, stages: receipts },
      };
      const render = new Function(...Object.keys(deps), source)(...Object.values(deps));
      return renderToStaticMarkup(render({ portfolio: "zerodha", title: "OG Strategy", buttonLabel: "Run" }));
    };
    const finishedReceipts = ["sync", "swing", ...bindings.cards].map(stage => ({ stage, status: "completed" }));
    const waiting = renderStage4(finishedReceipts.slice(0, 2));
    assert.match(waiting, /Stage 3 inputs accepted. Waiting for saved scorecard receipts/);
    assert.doesNotMatch(waiting, /Publish Stage 4 from saved scorecards/);
    assert.match(renderStage4(finishedReceipts), /Publish Stage 4 from saved scorecards/);

    const backoffStates = {
      ...workflowStates,
      technical: { state: "idle", workflowSequence: 42, published: { technical_recovery: { state: "scheduled", next_retry: "2026-11-30T13:00:00Z" } } },
      pairwise: { state: "idle", workflowSequence: 42 },
    };
    const recovered = { ...restored, latestIndiaWorkflow: { sequence: 42, portfolio: "india", status: "partial", stages: [], created_at: "2026-12-11T03:16:49Z" },
      states: { zerodha: backoffStates }, technicalRecoveryActive: true, pairRecoveryActive: true,
      pairRecovery: { phase: "waiting for market evidence", next_at: 1796043600 }, stageLedger: true,
      StrategyRiskHorizon: ({market})=>createElement("button",null,"Strategy Risk & Horizon for "+market) };
    const recoveredCard = new Function(...Object.keys(recovered), source)(...Object.values(recovered));
    const recoveredHtml = renderToStaticMarkup(recoveredCard({ portfolio:"zerodha",title:"OG Strategy",buttonLabel:"Run" }));
    assert.doesNotMatch(recoveredHtml,/Background work|Technical Scan evidence retry|Pairwise next check/);
    assert.doesNotMatch(recoveredHtml,/Pause and Kill/);
    assert.match(recoveredHtml,/Last\/Current run #42:.*Strategy Risk &amp; Horizon for india.*aria-label="Run controls"/);
    assert.match(recoveredHtml, /Last\/Current run #42: Start time \(IST\) 2026-12-11T03:16:49Z/);
    const staleHistoryBindings = { ...recovered, latestIndiaWorkflow: { ...recovered.latestIndiaWorkflow, sequence: 41 } };
    const staleHistoryCard = new Function(...Object.keys(staleHistoryBindings), source)(...Object.values(staleHistoryBindings));
    const staleHistoryHtml = renderToStaticMarkup(staleHistoryCard({ portfolio: "zerodha", title: "OG Strategy", buttonLabel: "Run" }));
    assert.match(staleHistoryHtml, /Last\/Current run #42: Start time \(IST\) Not available/);
    const specificBindings = { ...bindings, specificMode: { zerodha: true }, selectedStages: { zerodha: new Set(["technical"]) } };
    const specificCard = new Function(...Object.keys(specificBindings), source)(...Object.values(specificBindings));
    const specificHtml = renderToStaticMarkup(specificCard({ portfolio: "zerodha", title: "Run Zerodha Auto-Rebalance", buttonLabel: "Run" }));
    assert.match(specificHtml, /View output technical/);
    assert.match(specificHtml, /View output pairwise/);
    if (status === "failed") {
      assert.doesNotMatch(html, /completion email has not been queued/);
      assert.doesNotMatch(html, /Check saved run history/);
    }
    assert.match(html, /View output actionables/);
    assert.match(html, /View Final Basket/);
    assert.match(html, /View output swing/);
  }
});

test("reload makes unacknowledged history visible without replaying past workflows", () => {
  const pending = { key: "india:42", label: "India 42", status: "pending", pending: 2, message: null };
  const restored = restoreAutoRebalanceAuditState(pending);
  assert.equal(restored.status, "failed");
  assert.equal(restored.pending, 0);
  assert.equal(restored.key, pending.key);
  assert.match(restored.message, /previous browser session/);
  assert.equal(pending.status, "pending", "restoration does not rewrite the saved source");
  const saved = { ...pending, status: "saved", pending: 0 };
  assert.equal(restoreAutoRebalanceAuditState(saved), saved);
  for (const invalid of [null, undefined, "pending", {}, { ...pending, label: null }, { ...pending, pending: -1 }]) {
    assert.equal(restoreAutoRebalanceAuditState(invalid), null, "malformed cached audit cannot break output rendering");
  }
});

test("malformed successful reservations cannot reach audit or model APIs and release startup state", async () => {
  const invalidReservations = [
    undefined, null, {},
    { ...metadata(), auto_rebalance_sequence: undefined },
    { ...metadata(), auto_rebalance_sequence: "42" },
    { ...metadata(), auto_rebalance_sequence: 0 },
    { ...metadata(), auto_rebalance_sequence: -1 },
    { ...metadata(), auto_rebalance_sequence: 1.5 },
    { ...metadata(), auto_rebalance_sequence: Number.MAX_SAFE_INTEGER + 1 },
    { ...metadata(), auto_rebalance_portfolio: "indmoney_us" },
    { ...metadata(), auto_rebalance_label: " " },
  ];
  for (const invalid of invalidReservations) {
    const h = harness({ reserve: async () => invalid });
    await h.runWorkflow("zerodha");
    assert.equal(h.modelCalls.length, 0);
    assert.equal(h.auditWrites.length, 0);
    assert.equal(h.emails.length, 0);
    assert.equal(h.execution.executing, false);
    assert.equal(h.view.running.zerodha, false);
    assert.equal(h.view.states.zerodha.swing.runStatus, "start failed");
    assert.match(h.alerts[0], /invalid auto-rebalance reservation/);
    assert.deepEqual(h.active.current, {});
  }
});

test("Zerodha pauses at a completed Swing boundary and resumes the same workflow", async () => {
  const waiting = deferred(), resume = deferred();
  const h = harness({ sleep: async () => { waiting.resolve(); await resume.promise; },
    intercept: ({ stage, payload }) => {
      if (stage === "swing" && payload.status === "completed") h.execution.paused = true;
    } });
  const workflow = h.runWorkflow("zerodha");
  await waiting.promise;
  assert.equal(h.durable.get("india:42:swing").status, "completed");
  assert.equal(h.modelCalls.length, 1);
  assert.equal(h.emails.length, 0);
  h.execution.paused = false;
  resume.resolve();
  await workflow;
  assert.ok(h.finals.length > 0);
  assert.ok(h.finals.every(final => final.sequence === 42));
});

test("IndMoney pauses after sync and resumes the same workflow before launching a model", async () => {
  const waiting = deferred(), resume = deferred();
  const h = harness({ selection: ["sync", "swing"],
    sleep: async () => { waiting.resolve(); await resume.promise; },
    intercept: ({ stage, payload }) => {
      if (stage === "sync" && payload.status === "completed") h.executions.indmoneyUs.paused = true;
    },
  });
  const workflow = h.runWorkflow("indmoneyUs");
  await waiting.promise;
  assert.equal(h.durable.get("indmoney_us:42:sync").status, "completed");
  assert.equal(h.modelCalls.length, 0);
  assert.equal(h.emails.length, 0);
  h.executions.indmoneyUs.paused = false;
  resume.resolve();
  await workflow;
  assert.equal(h.durable.get("indmoney_us:42:swing")?.status, "completed");
  assert.equal(h.modelCalls.length, 1);
  const { prompt } = h.modelCalls[0];
  assert.equal(prompt, swingPrompts.indmoneyUs);
  assert.match(prompt, /Choose exactly 12 stocks/);
  assert.match(prompt, /USD 2,500 \(the estimated equivalent of INR 2,50,000\)/);
  assert.match(prompt, /reaching target in 4–8 weeks/);
});

test("INDmoney workflow displays and records all synced holdings from pasted and saved snapshots", async () => {
  const snapshot = {
    ...holdingsSnapshot,
    holdings_count: 18,
    reported_holdings_count: 18,
    holdings: Array.from({ length: 18 }, (_, index) => ({ symbol: `TEST${index}`, quantity: 0.125 })),
  };
  for (const [payload, saved] of [[{ raw_text: "synthetic holdings" }, undefined], [undefined, snapshot], [undefined, undefined]]) {
    const h = harness({ snapshot, selection: ["sync"] });
    await h.runWorkflow("indmoneyUs", payload, saved);
    assert.equal(h.view.states.indmoneyUs.sync.portfolioStockCount, 18);
    assert.equal(h.view.states.indmoneyUs.sync.completedAt, snapshot.captured_at);
    assert.equal(h.durable.get("indmoney_us:42:sync").summary.portfolio_stock_count, 18);
    assert.equal(h.modelCalls.length, 0);
  }
});

test("INDmoney's real holdings guard blocks invalid pasted and saved snapshots before models or a completed sync audit", async () => {
  for (const snapshot of [null, { parse_status: "unparsed", holdings: [] },
    { ...holdingsSnapshot, reported_holdings_count: 2 },
    { ...holdingsSnapshot, holdings: [{ symbol: "ABC", quantity: null }] }]) {
    for (const pastedPayload of [undefined, { raw_text: "synthetic invalid holdings" }]) {
      const h = harness({ snapshot, selection: ["sync", "swing"] });
      await h.runWorkflow("indmoneyUs", pastedPayload);
      assert.equal(h.modelCalls.length, 0);
      assert.equal(h.emails.length, 0);
      assert.equal(h.auditWrites.some(({ stage, payload }) => stage === "sync" && payload.status === "completed"), false);
      if (pastedPayload) {
        assert.equal(h.durable.get("indmoney_us:42:sync").status, "failed");
        assert.match(h.view.states.indmoneyUs.sync.error, /My US Stocks|Saved snapshot identity or capture time is unavailable/);
      } else {
        assert.equal(h.auditWrites.length, 0);
        assert.match(h.view.preflightErrors.indmoneyUs.join(' '), /My US Stocks|Saved snapshot identity or capture time is unavailable/);
      }
    }
  }
});

test("pause after the last selected stage finishes metadata without a false terminal-stage pause", async () => {
  let h;
  h = harness({ selection: ["swing"], sleep: async () => {h.execution.paused = false;}, intercept: ({ stage, payload }) => {
    if (stage === "swing" && payload.status === "completed") h.execution.paused = true;
  } });
  await h.runWorkflow("zerodha");
  assert.equal(h.auditWrites.filter(({ payload }) => payload.status === "paused").length, 0);
  assert.equal(h.durable.get("india:42:actionables").status, "skipped");
  assert.equal(h.view.audits.zerodha.status, "saved");
  assert.equal(h.modelCalls.length, 1);
  assert.equal(h.emails.length, 0);
});

test("kill while reservation is pending cannot start model work after reservation resolves", async () => {
  const reservation = deferred();
  const h = harness({ reserve: () => reservation.promise });
  const running = h.runWorkflow("zerodha");
  await until(() => h.view.running.zerodha);
  h.execution.cancelled = true;
  reservation.resolve(metadata());
  await running;
  assert.equal(h.modelCalls.length, 0);
  assert.equal(h.emails.length, 0);
  assert.equal(h.auditWrites.filter(({ payload }) => payload.status === "cancelled").length, 1);
  assert.equal(h.view.audits.zerodha.status, "saved");
  assert.equal(h.execution.executing, false);
});

test("kill during stage audit records cancellation on an unstarted stage and preserves completed output", async () => {
  let h;
  h = harness({ intercept: ({ stage, payload }) => {
    if (stage === "swing" && payload.status === "completed") h.execution.cancelled = true;
  } });
  await h.runWorkflow("zerodha");
  assert.equal(h.durable.get("india:42:swing").status, "completed");
  const cancelled = h.auditWrites.filter(({ payload }) => payload.status === "cancelled");
  assert.equal(cancelled.length, 1);
  assert.equal(cancelled[0].stage, "threats");
  assert.equal(h.view.states.zerodha.swing.state, "completed");
  assert.equal(h.view.audits.zerodha.status, "saved");
  assert.equal(h.emails.length, 0);
  assert.equal(h.modelCalls.length, 1);
});


test("Technical uses the published revision after broker quote access is denied", async () => {
  const h = harness({quoteRead:async()=>{throw Error("quote access denied");}});
  await h.runWorkflow("zerodha");
  assert.equal(h.modelCalls.find(call=>call.card==="technical").revision,17);
  assert.equal(h.view.states.zerodha.actionables.state,"completed");
});

test("a selective Zerodha run uses the reviewed Stage 2 revision without replacing its Swing jobs", async () => {
  const h = harness({ selection: ["technical"] });
  await h.runWorkflow("zerodha");
  assert.deepEqual(h.publications, []);
  assert.equal(h.modelCalls.find(call => call.card === "technical").revision, 17);
});

test("Technical evidence remains available before an India legacy model finishes", async () => {
  const pendingModel = deferred();
  const h = harness({selection:["technical","actionables"],
    startTechnical: () => ({id:73,run_id:27,scoring_version:3,evidence_id:72}),
    waitForStageRun: () => pendingModel.promise,
    scoreResult: async id => ({id,status:"completed",scored:1,stage4_method:"legacy",
      rows:[{listing:"NSE:TEST",score:65,technical_v3:{},legacy_score:id===72 ? null : 0}],
      technical_counts:{expected:1,complete:1,provisional:0,insufficient:0,stage4_scored:id===72 ? 0 : 1}}),
  });
  const running=h.runWorkflow("zerodha");
  await until(()=>h.view.states.zerodha.technical.published?.output_id === 72);
  assert.equal(h.modelCalls[0].technical_mode,"auto");
  assert.equal(h.finals.length,0,"A displayed v3 score does not stand in for the legacy score");
  pendingModel.resolve({id:27,status:"completed",run_jobs:[]});
  await running;
  assert.equal(h.finals.at(-1)?.attempts.technical,73,"A genuine zero legacy score is usable");
});

for (const portfolio of ["zerodha", "indmoneyUs"]) {
  test(`${portfolio} Technical runs evidence-only when model configuration is unavailable`, async () => {
    const h=harness({selection:["technical"],
      providerDirectory:async()=>{throw Error("Model directory unavailable");},
      startTechnical:()=>({id:72,run_id:null,scoring_version:3}),
      scoreResult:async id=>({id,status:"completed",scored:1,stage4_method:"v3",
        rows:[{listing:"TEST:LISTING",score:0}],
        technical_counts:{expected:1,complete:1,provisional:0,insufficient:0,stage4_scored:1}}),
    });
    await h.runWorkflow(portfolio);
    assert.equal(h.modelCalls.length,1);
    assert.deepEqual(h.modelCalls[0].targets,[]);
    assert.equal(h.modelCalls[0].technical_mode,"auto");
    assert.equal(h.view.states[portfolio].technical.published?.output_id,72);
  });
}

test("a terminal US Technical recovery still polls for the newly saved evidence", async () => {
  const watcher=compile(extract("  const technicalRecoveryActive =", "  useEffect(() => {\n    if (!runningPortfolios.zerodha"));
  let tick;
  let loaded=0;
  let cleanup;
  const bindings={
    states:{zerodha:{technical:{},pairwise:{}},indmoneyUs:{technical:{published:{technical_recovery:{state:"scheduled"}}},pairwise:{}}},
    activePairRecovery:pairwiseExports.activePairRecovery,
    latestIndiaWorkflow:{status:"completed"},latestUsWorkflow:{status:"completed"},surface:{market:"indmoneyUs"},
    activeExecution:status=>status==="running",
    useEffect:fn=>{cleanup=fn();},
    loadLatestIdleStageInfo:async()=>{loaded+=1;},
    document:{visibilityState:"visible"},
    window:{setInterval:fn=>{tick=fn;return 1;},clearInterval:()=>{tick=undefined;}},
  };
  new Function(...Object.keys(bindings),watcher)(...Object.values(bindings));
  assert.equal(typeof tick,"function");
  tick();
  assert.equal(loaded,1);
  cleanup();
  assert.equal(tick,undefined);
});


test("authoritative workflow status is ready per market before slow evidence and rejects stale or unavailable reads", async () => {
  const callbacks=extract("  const savedStageReadGeneration =", "  useEffect(() => {\n    const refreshSavedEvidence");
  for (const firstMarket of ["india", "indmoney_us"]) {
    const otherMarket=firstMarket==="india"?"indmoney_us":"india";
    let resolveFirst, rejectOther, resolveOverview;
    const first=new Promise(resolve=>{resolveFirst=resolve;});
    const other=new Promise((_resolve,reject)=>{rejectOther=reject;});
    const overview=new Promise(resolve=>{resolveOverview=resolve;});
    const ready={india:false,indmoney_us:true};
    ready[firstMarket]=false;
    ready[otherMarket]=true;
    const previous={sequence:3,status:"running",stages:[]};
    const latest={india:previous,indmoney_us:previous};
    let error=null;
    const refs=[];
    const bindings={
      useCallback:fn=>fn,useRef:current=>{const ref={current};refs.push(ref);return ref;},
      runtimeOwner:{id:7},isCurrentWorkflowOwner:owner=>owner.id===7,
      apiService:{
        getAutoRebalanceHistory:market=>market===firstMarket?first:other,
        zerodhaPortfolioOverview:()=>overview,indmoneyUsPortfolioOverview:()=>overview,
        zerodhaThreatsLatest:async()=>null,indmoneyUsThreatsLatest:async()=>null,
      },
      fetchDashboardRecentFullRuns:async()=>[],
      setWorkflowHistoryError:value=>{error=value;},
      normalizeError:err=>err.message,
      setLatestIndiaWorkflow:value=>{latest.india=value;},
      setLatestUsWorkflow:value=>{latest.indmoney_us=value;},
      setIndiaHistoryReady:value=>{ready.india=value;},
      setUsHistoryReady:value=>{ready.indmoney_us=value;},
      scorecardApi:()=>({technicalCoverage:async()=>({cards:{},revision_id:null})}),
      usdInrRate:1,runningPortfolios:{},
    };
    const load=new Function(...Object.keys(bindings),compile(callbacks+"\nreturn loadLatestIdleStageInfo;"))(...Object.values(bindings));
    const loading=load();
    const verified={sequence:9,status:"running",stages:[]};
    resolveFirst({items:[verified]});
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(ready[firstMarket],true,"ready before opposite market or overview");
    assert.equal(latest[firstMarket],verified,"active status is installed before readiness");
    assert.equal(latest[otherMarket],previous);
    rejectOther(new Error("Status read failed"));
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(ready[otherMarket],false);
    assert.equal(latest[otherMarket],previous,"retain active controls on failure");
    assert.match(error,/Status read failed/);
    // Invalidate the aggregate hydration as a Run click would.
    refs[0].current++;
    resolveOverview(null);
    await loading;
    // A new request invalidated before its already-resolved history callbacks
    // run must not re-enable the failed market or overwrite the saved status.
    ready[firstMarket]=false;
    latest[firstMarket]=previous;
    const stale=load();
    refs[0].current++;
    await stale;
    assert.equal(ready[firstMarket],false);
    assert.equal(latest[firstMarket],previous);
    assert.equal(ready[otherMarket],false);
  }
});

test("the dashboard reads both markets' exact saved Technical coverage independently of other cards", async () => {
  const callbacks=extract("  const savedStageReadGeneration =", "  useEffect(() => {\n    const refreshSavedEvidence");
  const historyReads=[], coverageReads=[], technicalReads=[];
  const latest={india:{sequence:287,stages:[{stage:"technical",status:"partial"}]},
    indmoney_us:{sequence:139,stages:[{stage:"technical",status:"completed"}]}};
  const states=Object.fromEntries(["zerodha","indmoneyUs"].map(portfolio=>[portfolio,
    Object.fromEntries(stages.map(stage=>[stage,{state:"idle"}]))]));
  states.zerodha.technical={state:"completed",workflowSequence:287,evidenceCoverage:"0/74 stocks scored",
    error:"Missing evidence",partialNotice:"Recorded partial output"};
  states.zerodha.actionables={state:"running",workflowSequence:287};
  const empty=async()=>null;
  let releaseOverview, releaseAggregate;
  const pendingOverview=new Promise(resolve=>{releaseOverview=resolve;});
  const pendingAggregate=new Promise(resolve=>{releaseAggregate=resolve;});
  let aggregateAvailable=true;
  let technicalOverride;
  let saved=states;
  const bindings={
    useCallback:fn=>fn,useRef:current=>({current}),runtimeOwner:{id:7},isCurrentWorkflowOwner:owner=>owner.id===7,
    apiService:{zerodhaPortfolioOverview:empty,indmoneyUsPortfolioOverview:()=>pendingOverview,zerodhaThreatsLatest:empty,indmoneyUsThreatsLatest:empty,
      getAutoRebalanceHistory:async (market,options)=>{historyReads.push([market,options.limit]);return {items:[latest[market]],total:200};}},
    fetchDashboardRecentFullRuns:async()=>[],
    setWorkflowHistoryError:()=>{},setLatestIndiaWorkflow:()=>{},setIndiaHistoryReady:()=>{},setLatestUsWorkflow:()=>{},setUsHistoryReady:()=>{},
    setSavedRunCosts:()=>{},STAGE_ORDER:stages,
    summarizeAutoRebalanceHistoryStage:(item,stage)=>({workflowSequence:item.sequence,runStatus:item.stages.find(row=>row.stage===stage)?.status}),
    usdInrRate:1,workflowExecution:{current:{zerodha:{executing:true},indmoneyUs:{executing:false}}},runningPortfolios:{},
    scorecardApi:(_client,market)=>({
      coverage:async sequence=>{
        coverageReads.push([market,sequence]);
        if (!aggregateAvailable || market==="indmoney_us") throw new Error("Combined coverage unavailable");
        return pendingAggregate;
      },
      technicalCoverage:async sequence=>{
        technicalReads.push([market,sequence]);
        if (technicalOverride) return technicalOverride(market);
        const india=market==="india";
        const listings=india?74:18;
        return {revision_id:india?1342:1375,listing_count:listings,cards:{technical:{
          output_id:india?1389:1386,run_id:null,covered:listings,expected:listings,
          technical_counts:{complete:listings,provisional:0,insufficient:0,stage4_scored:india?0:18,jobs_dispatched:0},
        }}};
      },
    }),
    setStates:update=>{saved=update(saved);},
  };
  const load=new Function(...Object.keys(bindings),compile(callbacks+"\nreturn loadLatestIdleStageInfo;"))(...Object.values(bindings));
  const loaded=load();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(saved.zerodha.technical.published.output_id,1389);
  assert.equal(saved.zerodha.technical.evidenceCoverage,"74/74 stocks scored");
  assert.equal(saved.zerodha.technical.published.technical_counts.stage4_scored,0);
  assert.equal(saved.zerodha.technical.published.technical_counts.jobs_dispatched,0);
  assert.equal(saved.zerodha.technical.error,null);
  assert.equal(saved.zerodha.technical.partialNotice,null);
  assert.equal(saved.zerodha.actionables.state,"running");
  assert.equal(saved.indmoneyUs.technical.evidenceCoverage,"18/18 stocks scored");
  assert.deepEqual(coverageReads,[]);
  releaseOverview(null);
  await new Promise(resolve=>setImmediate(resolve));
  releaseAggregate({revision_id:1342,cards:{technical:{output_id:1344,covered:0,expected:74}}});
  await loaded;
  assert.deepEqual(historyReads,[["india",1],["indmoney_us",1]]);
  assert.deepEqual(coverageReads,[["india",287],["indmoney_us",139]]);
  assert.deepEqual(technicalReads,coverageReads);
  assert.equal(saved.zerodha.technical.published.output_id,1389);
  assert.equal(saved.indmoneyUs.technical.published.output_id,1386);

  const laterIndia = {revision_id:1342,cards:{technical:{...saved.zerodha.technical.published,output_id:1400}}};
  const unavailable = async () => {throw new Error("Read unavailable");};
  aggregateAvailable=false;
  let releaseFirstPoll;
  const slowPoll=new Promise(resolve=>{releaseFirstPoll=resolve;});
  technicalOverride=market=>market==="india"?slowPoll:unavailable();
  const first=load();
  await new Promise(resolve=>setImmediate(resolve));
  technicalOverride=unavailable;
  await load();
  releaseFirstPoll(laterIndia);
  await first;
  assert.equal(saved.zerodha.technical.published.output_id,1400);
  assert.equal(saved.indmoneyUs.technical.published.output_id,1386);

  let releaseStalePoll;
  const stalePoll=new Promise(resolve=>{releaseStalePoll=resolve;});
  technicalOverride=market=>market==="india"?stalePoll:unavailable();
  const stale=load();
  await new Promise(resolve=>setImmediate(resolve));
  technicalOverride=market=>market==="india"
    ? {revision_id:1342,cards:{technical:{...laterIndia.cards.technical,output_id:1401}}}
    : unavailable();
  await load();
  releaseStalePoll(laterIndia);
  await stale;
  assert.equal(saved.zerodha.technical.published.output_id,1401);
  assert.equal(saved.indmoneyUs.technical.published.output_id,1386);
});

test("each live US merge uses its Stage 1 snapshot and records the sync",async()=>{
  const h=harness({snapshot:holdingsSnapshot,selection:["sync","swing","rebalance","technical","actionables"]});
  await h.runWorkflow("indmoneyUs");
  await h.runWorkflow("indmoneyUs", { raw_text: "synthetic holdings" });
  assert.equal(h.publications.length,2);
  for (const publication of h.publications) {
    assert.equal(publication.workflow_screen_batch,true);
    assert.equal(publication.snapshot_id,holdingsSnapshot.id);
    assert.equal(publication.captured_at,holdingsSnapshot.captured_at);
  }
  assert.equal(h.durable.get("indmoney_us:42:sync").summary.portfolio_stock_count,holdingsSnapshot.holdings_count);
});
test("explicitly reviewed INDmoney holdings remain the source for that merge",async()=>{
  const h=harness({snapshot:holdingsSnapshot,selection:["sync","swing","rebalance","technical","actionables"]});
  await h.runWorkflow("indmoneyUs",undefined,holdingsSnapshot);
  assert.equal(h.publications.length,1);
  assert.equal(h.publications[0].snapshot_id,holdingsSnapshot.id);
  assert.equal(h.publications[0].captured_at,holdingsSnapshot.captured_at);
});
for (const [portfolio, market] of [["zerodha", "india"], ["indmoneyUs", "indmoney_us"]]) {
  for (const analysisOnly of [false, true]) {
    test(`${market} workflow freezes analysis-only selection=${analysisOnly} in reservation`, async () => {
      const reservations = [];
      const h = harness({ analysisOnly, reserve: async (broker, flag) => {
        reservations.push({ broker, flag });
        return metadata(market);
      } });
      await h.runWorkflow(portfolio);
      assert.deepEqual(reservations, [{ broker: portfolio, flag: analysisOnly }]);
      assert.equal(h.emails.length, analysisOnly ? 0 : 1);
    });
  }
}
test("India recovery keeps the original side-effect policy when the new-run checkbox differs", async () => {
  const reservations = [];
  const h = harness({ analysisOnly: true, reserve: async (broker, flag) => {
    reservations.push({ broker, flag });
    return metadata();
  } });
  await h.runWorkflow("zerodha", undefined, undefined, { sequence: 42, revision: 33, analysisOnly: false });
  assert.deepEqual(reservations, [{ broker: "zerodha", flag: false }]);
});
test("a final audit references the exact server calculation and sequence",async()=>{
  const h=harness();
  await h.runWorkflow("zerodha");
  assert.deepEqual(h.durable.get("india:42:actionables").summary.frozen_final,
    {schema:"independent-scorecards-v1",workflow_sequence:42,final_id:70});
  assert.deepEqual(h.finals.at(-1).attempts,{rebalance:2,technical:3});
});

test('actual selective workflow clears cached evidence before each reservation acknowledgement', async () => {
  let gate=deferred();
  const h=harness({selection:['swing'],reserve:()=>gate.promise});
  for(let iteration=0;iteration<2;iteration++) {
    const stale={state:'failed',error:'Previous run failure',errorDetails:[{message:'Previous detail'}],lastRunId:900,completedAt:'2026-10-01T00:00:00Z',recommendedStocks:99,evidence:{kind:'saved',references:['Old run']}};
    for(const stage of stages)h.view.states.zerodha[stage]=structuredClone(stale);
    const running=h.runWorkflow('zerodha');
    await until(() => h.view.running.zerodha);
    assert.equal(h.view.running.zerodha,true);
    assert.equal(h.modelCalls.length,iteration,'reservation is still pending');
    for(const stage of stages) {
      const info=h.view.states.zerodha[stage];
      for(const field of ['errorDetails','lastRunId','completedAt','recommendedStocks','evidence'])assert.equal(info[field],undefined,`${stage}.${field}`);
      assert.notEqual(info.error,'Previous run failure');
    }
    gate.resolve(metadata('india',42+iteration));
    await running;
    assert.equal(h.view.running.zerodha,false);
    assert.equal(h.view.states.zerodha.swing.state,'completed');
    assert.equal(h.modelCalls.length,iteration+1);
    gate=deferred();
  }
});

test("a rejected final is durably failed, while model work and email are not repeated", async () => {
  const reason = "Final calculation could not be verified: invalid evidence";
  const h = harness({ intercept: async ({ stage, payload }) => {
    if (stage === "actionables" && payload.status === "completed") throw new Error(reason);
  } });
  await h.runWorkflow("zerodha");
  const event = [...h.durable.values()].find(row => row.stage === "actionables");
  assert.equal(event.status, "failed");
  assert.equal(event.error_message, reason);
  assert.equal(h.view.states.zerodha.actionables.state, "failed");
  assert.equal(h.emails.length, 0);
  assert.equal(h.modelCalls.length, 3);
});

test("an installed custom scorecard and only enabled built-ins reach the final", async () => {
  const id = "custom-" + "a".repeat(32);
  const boardOverride = {version:10, enabled:["technical",id], custom:[{id,name:"Liquidity"}],
    weights:{technical:60,[id]:40}};
  const h = harness({boardOverride,selection:["swing","rebalance","technical","actionables"]});
  await h.runWorkflow("zerodha");
  assert.deepEqual(h.modelCalls.filter(c=>c.card).map(c=>c.card).sort(), [id,"technical"].sort());
  assert.deepEqual(Object.keys(h.finals.at(-1).attempts).sort(),[id,"technical"].sort());
  assert.equal(h.finals.at(-1).policy.weights[id],40);
});

test("OG dispatches Swing and selected screens concurrently and merges after both finish", async () => {
  const swing = deferred();
  const screens = deferred();
  const launches = [];
  const h = harness({
    selection: ["swing"],
    createSwing: () => swing.promise,
    startScreens: url => { launches.push(url); return screens.promise; },
  });
  const workflow = h.runWorkflow("zerodha");
  await until(() => launches.length === 1 && h.modelCalls.length === 1);
  assert.match(launches[0], /\/workflow\/42$/);
  assert.equal(h.publications.length, 0);
  swing.resolve({ id: 29 });
  await until(() => h.view.states.zerodha.swing.state === "completed");
  assert.equal(h.publications.length, 0);
  screens.resolve({ bottom: { status: "completed" } });
  await workflow;
  assert.equal(h.publications.length, 1);
  assert.equal(h.publications[0].workflow_swing_id, 29);
});


test("Swing admission rejection is visible while an already-started rule source settles", async () => {
  const screens = deferred();
  const h = harness({
    selection: ["swing"],
    extraScreens: ["bottom"],
    createSwing: async () => { throw Error("Workflow spend ceiling exceeded"); },
    startScreens: () => screens.promise,
  });
  const workflow = h.runWorkflow("zerodha");
  await until(() => h.view.states.zerodha.swing.state === "failed");
  assert.match(h.view.states.zerodha.swing.error, /spend ceiling exceeded/);
  assert.equal(h.modelCalls.length, 1);
  assert.equal(h.publications.length, 0);
  assert.equal(h.auditWrites.filter(x=>x.payload.status==="failed").length, 0);
  screens.resolve({bottom:{status:"completed"}});
  await workflow;
  assert.equal(h.modelCalls.length, 1);
  assert.equal(h.publications.length, 0);
  assert.match(h.durable.get("india:42:swing").error_message, /spend ceiling exceeded/);
});


test("a checked OGS screener runs alone without Swing, Merge or scorecards",async()=>{
  const batches=[];
  const h=harness({selection:[], extraScreens:["bottom","custom-x"], excluded:["merge","screen/custom-x"],
    startScreens:async (_,body)=>{batches.push(body);return {bottom:{status:"completed",count:0}};}});
  await h.runWorkflow("zerodha");
  assert.deepEqual(batches,[{screen_ids:["bottom"]}]);
  assert.deepEqual(h.modelCalls,[]);
  assert.deepEqual(h.publications,[]);
  assert.deepEqual(h.finals,[]);
});
