import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import ts from "typescript";

// Execute the actual dashboard coordinator with a restored tab and durable worker receipts.
const source = readFileSync(new URL("../app/console/dashboard/_components/RebalanceWorkflowSections.tsx", import.meta.url), "utf8");
const start = source.indexOf("  const runWorkflow = useCallback(");
const end = source.indexOf("  const restoredIndia", start);
const body = source.slice(start,end).split("\n    [runtimeOwner,")[0] + "\n  );\nreturn runWorkflow;";
const code = ts.transpileModule(body,{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;

test("refresh resumes the reserved sequence through Final after Pause is released", async () => {
  const events = [];
  const ref = value => ({current:value});
  const noop = () => {};
  const metadata = {auto_rebalance_portfolio:"india",auto_rebalance_sequence:37, auto_rebalance_label:"India Run #37"};
  const stageOrder = ["sync","swing","technical","actionables"];
  const plan = {owner:9, metadata, boardVersion:5, stages:stageOrder, screens:["bottom"], custom:[], merge:true,
    selectedInputs:[], targets:{}, modelErrors:{}, analysisOnly:true, snapshot:{captured_at:"2026-11-30T06:00:00Z",holdings_count:8},
    swingRunId:72, publishedRevision:81, policy:{weights:{technical:100}}};
  const board = {version:5, enabled:["technical"]};
  let signal = "pause";
  const scorecard = {
    read:async id => { assert.equal(id,81); return {id, manifest:{stocks:["NSE:TEST"]}, attempts:[], finals:[]}; },
    start:async (id,card,args) => {
      events.push("scorecard"); assert.equal(id,81); assert.equal(card,"technical");
      assert.deepEqual([args.sequence,args.request_key],[37,"workflow-37"]); return {id:90,run_id:null};
    },
    result:async () => ({id:90,status:"completed",scored:1,rows:[{listing:"NSE:TEST",score:65}]}),
    finalize:async (id,sequence,attempts) => {
      assert.deepEqual([id,sequence,attempts],[81,37,{technical:90}]); events.push("final");
      return {id:100,attempts,rows:[{status:"Complete",action:"Hold"}]};
    },
  };
  const context = {
    recordWorkflowObservation: noop,
    WORKFLOW_COMPLETION_RESET_DELAY_MS:0, useCallback:fn=>fn, runtimeOwner:{id:9}, isCurrentWorkflowOwner:()=>true, latestIndiaWorkflow:null,latestUsWorkflow:null,runningPortfolios:{},workflowExecution:ref({zerodha:{executing:false,paused:false,cancelled:false,jobs:[]}}),
    runSpendLimit:"",parseWorkflowSpendLimit:()=>undefined, specificMode:{zerodha:true}, cards:["technical"],
    indiaBoard:board, excludedExtras:{zerodha:[]}, parameterWaitSelection:{zerodha:false}, additionalBoardCards:()=>[], isCard:key=>key==="technical",
    screenLibrary:{assigned:{og:["swing","bottom"]}},
    STAGE_ORDER:stageOrder, window:{dispatchEvent:noop,setTimeout:noop}, claimIndiaCoordinator:async()=>()=>events.push("released"),
    setPreflightPortfolio:noop,setPreflightErrors:noop,boardApi:()=>({read:async()=>board}),apiService:{
      post:async (_url,body) => {assert.deepEqual(body.screen_ids,["bottom"]);return {bottom:{status:"completed"}};},
    }, pairPlanningBudget:"", collectPreflightErrors:async checks=>{for(const check of checks) await check.run();return [];},
    requireWorkflowOwner:noop, setRunningPortfolio:noop,resetPortfolio:noop,
    setWorkflowPaused:noop,updateStage:noop,
    assertAutoRebalanceRunMetadata:noop,saveIndiaCheckpoint:noop,getAuditSession:()=>({verifyCompletion:async()=>true,drain:async()=>{}}),
    setAuditStates:noop,setCompletionEmailWarnings:noop,activeAutoRebalanceMetadataRef:ref({}),setActiveAutoRebalanceMetadata:noop,setCustomStatuses:noop,
    workflowControlKey:()=>"",localStorage:{getItem:()=>signal},sleep:async()=>{assert.deepEqual(events,[]);events.push("paused");signal="resume";},
    markRunning:noop,markCompleted:async (_market,stage)=>events.push("saved "+stage),onDashboardRefresh:async()=>{},
    screenerApi:()=>"/screens",retryWorkflowRead:fn=>fn(),waitForRunWithStageHandling:async (_market,stage,id)=>{
      assert.equal(stage,"swing");assert.equal(id,72);return {id,run_jobs:[]};
    },summarizeRun:()=>({}),getRunProgress:()=>({}),swingRecommendationCounts:()=>({}),scorecardApi:()=>scorecard,
    sourceSelections:{},scoreSupportedFactors:false,clearIndiaCheckpoint:()=>events.push("cleared"),
    boardWeights:()=>({technical:100}),setAnalysisOnlyRuns:noop,normalizeError:e=>e.message,recordAutoRebalanceStage:(_portfolio,_stage,status,info)=>{if(status==="failed") events.push(info.error);},
    CustomEvent:class {}, completeSkippedStage:noop,RecordedWorkflowStageFailure:class extends Error {},
  };
  const run = new Function(...Object.keys(context),code)(...Object.values(context));
  await run("zerodha",undefined,undefined,undefined,plan);
  assert.deepEqual(events,["paused","saved sync","saved swing","scorecard","saved technical","final","final","saved actionables","cleared","released"]);
});
