import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import ts from 'typescript';
const read=path=>readFileSync(new URL(path,import.meta.url),'utf8');
function load(source,bindings={},require=()=>{throw Error('Unexpected import')}){const exports={};new Function('exports','require',...Object.keys(bindings),ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText)(exports,require,...Object.values(bindings));return exports;}
const ownerSource=read('../lib/workflowOwnerLifetime.ts');
const compatibility=load(read('../lib/workflowCompatibility.ts'));
const stages=['sync','threats','swing','rebalance','technical','actionables'];
const saved=(market='indmoneyUs',state='queued')=>JSON.stringify({runningPortfolio:market,states:Object.fromEntries(['zerodha','indmoneyUs'].map(key=>[key,Object.fromEntries(stages.map(stage=>[stage,{state:key===market&&stage==='swing'?state:'idle'}]))]))});
for(const [name,raw,cacheOwner,expected] of [
 ['queued US',saved(),'42','/console/indmoney-us#us-workflow'],['running US',saved('indmoneyUs','running'),'42','/console/indmoney-us#us-workflow'],['terminal US',saved('indmoneyUs','completed'),'42','/console/zerodha#india-workflow'],['queued India',saved('zerodha'),'42','/console/zerodha#india-workflow'],['old account',saved(),'41','/console/zerodha#india-workflow'],['unreconciled',saved(),null,'/console/zerodha#india-workflow'],['malformed','{','42','/console/zerodha#india-workflow'],['arbitrary URL',saved('https://example.test'),'42','/console/zerodha#india-workflow'],['incomplete stage tree','{"runningPortfolio":"indmoneyUs","states":{"indmoneyUs":{"swing":{"state":"running"}}}}','42','/console/zerodha#india-workflow']
])test('read-only compatibility: '+name,()=>assert.equal(compatibility.workflowCompatibilityDestination(raw,cacheOwner,42),expected));

test('a broker snapshot prefers its own saved state and can still read legacy data', () => {
  const snapshots = new Map([
    [compatibility.WORKFLOW_STATE_KEY, "legacy"],
    [compatibility.workflowSnapshotKey("indmoneyUs"), "US"],
  ]);
  const storage = {getItem: key => snapshots.get(key) ?? null};
  assert.equal(compatibility.readWorkflowSnapshot(storage, "zerodha"), "legacy");
  assert.equal(compatibility.readWorkflowSnapshot(storage, "indmoneyUs"), "US");
  snapshots.set(compatibility.workflowSnapshotKey("zerodha"), "India");
  assert.equal(compatibility.readWorkflowSnapshot(storage, "zerodha"), "India");
  assert.equal(compatibility.readWorkflowSnapshot(storage, "indmoneyUs"), "US");
});

test('owner generations reject logout, account switches and return to the same account',()=>{const owner=load(ownerSource);let invalidations=0;owner.onWorkflowOwnerInvalidated(()=>invalidations++);owner.setWorkflowOwner(42);const first=owner.captureWorkflowOwner();owner.setWorkflowOwner(42);assert.equal(invalidations,1);owner.setWorkflowOwner(null);owner.setWorkflowOwner(42);assert.equal(owner.isCurrentWorkflowOwner(first),false);assert.throws(()=>owner.requireWorkflowOwner(first),/owner changed/);assert.equal(invalidations,3);});

test('captured API ownership rejects late responses and prevents subsequent requests without mutating backend work',async()=>{const owner=load(ownerSource);owner.setWorkflowOwner(42);let resolve,calls=0;const api={value:7,read(){calls++;assert.equal(this.value,7);return new Promise(r=>resolve=r)}};const {workflowOwnedApi}=load(read('../lib/workflowOwnedApi.ts'),{},()=>owner);const owned=workflowOwnedApi(api,owner.captureWorkflowOwner());const pending=owned.read();owner.setWorkflowOwner(43);resolve('private 42');await assert.rejects(pending,/owner changed/);assert.throws(()=>owned.read(),/owner changed/);assert.equal(calls,1);});

function stockFlowCache(owner,readRuns,readOverview){const source=read('../app/console/dashboard/_components/StockFlowTabs.tsx');const ast=ts.createSourceFile('stock.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);const names=['stockFlowSourcePromises','stockFlowLastSuccessfulSources','STOCK_FLOW_TRANSIENT_FALLBACK_MAX_AGE_MS','fetchRebalanceStockFlowSource'];const nodes=ast.statements.filter(node=>names.includes(node.name?.text)||node.declarationList?.declarations.some(d=>names.includes(d.name?.text))||node.getText(ast).startsWith('onWorkflowOwnerInvalidated('));return load(nodes.map(n=>n.getText(ast)).join('\n'),{...owner,fetchDashboardRecentFullRuns:readRuns,apiService:{zerodhaPortfolioOverview:readOverview,indmoneyUsPortfolioOverview:readOverview}});}

test('Stock Flow coalesces concurrent reads, retains same-owner fallback and clears it on account change',async()=>{const owner=load(ownerSource);owner.setWorkflowOwner(42);let calls=0,fail=false;const cache=stockFlowCache(owner,async()=>{calls++;if(fail)throw Error('controlled read failure');return [{id:42}]},async()=>({latest:{id:42}}));const first=cache.fetchRebalanceStockFlowSource('zerodha');assert.equal(cache.fetchRebalanceStockFlowSource('zerodha'),first);assert.equal((await first).portfolioSnapshot.id,42);assert.equal(calls,1);fail=true;assert.equal((await cache.fetchRebalanceStockFlowSource('zerodha')).runs[0].id,42);owner.setWorkflowOwner(43);await assert.rejects(cache.fetchRebalanceStockFlowSource('zerodha'),/controlled read failure/);});

test('late old-owner Stock Flow cannot fill caches or delete a new-owner in-flight request',async()=>{const owner=load(ownerSource);owner.setWorkflowOwner(42);const pending=[];const cache=stockFlowCache(owner,()=>new Promise(resolve=>pending.push(resolve)),async()=>({latest:null}));const old=cache.fetchRebalanceStockFlowSource('zerodha');owner.setWorkflowOwner(43);const current=cache.fetchRebalanceStockFlowSource('zerodha');pending[0]([{id:42}]);await assert.rejects(old,/owner changed/);assert.equal(cache.fetchRebalanceStockFlowSource('zerodha'),current);pending[1]([{id:43}]);assert.equal((await current).runs[0].id,43);});

// Execute the actual restored-polling effect with deterministic timers and deferred API results.
const workflow=read('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx');
const ast=ts.createSourceFile('workflow.tsx',workflow,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
let effect;
function visit(node){if(ts.isCallExpression(node)&&node.expression.getText(ast)==='useEffect'&&node.arguments[0]?.getText(ast).includes('const runningEntries = STAGE_ORDER.flatMap'))effect=node.arguments[0].getText(ast);ts.forEachChild(node,visit);}visit(ast);assert.ok(effect,'actual restored polling effect');
function pollHarness({queued=false}={}){let timer,resolve,reads=0,updates=0,writes=0;const state=Object.fromEntries(stages.map(stage=>[stage,{state:stage==='swing'?(queued?'queued':'running'):'idle',activeRunId:stage==='swing'&&!queued?77:null}]));const context={states:{indmoneyUs:state},specificMode:{indmoneyUs:false},selectedStages:{indmoneyUs:new Set()},recordAutoRebalanceStage:async()=>{writes++},updateStage:()=>updates++,markCompleted:()=>{writes++},usdInrRate:1};const bindings={restoredPollingContext:{current:context},runningPortfolio:'indmoneyUs',runtimeOwner:{},isCurrentWorkflowOwner:()=>true,usHistoryReady:true,restoredUsCoordinatorReady:true,restoredUsCanPoll:true,workflowExecution:{current:{indmoneyUs:{executing:false,jobs:[]}}},STAGE_ORDER:stages,apiService:{getRun:async()=>{reads++;return new Promise(r=>resolve=r)}},swingRecommendationCounts: () => ({recommendedStocks:2,commonStocks:1}), countUniqueStocksFromRun:()=>0,summarizeRun:()=>({}),getRunProgress:()=>({}),withInrCost:x=>x,POLL_INTERVAL_MS:3000,window:{setInterval:(callback,ms)=>{assert.equal(ms,3000);timer=callback;return 1},clearInterval:()=>{timer=null}}};const setup=load('export const effect='+effect,bindings).effect;const cleanup=setup();return{tick:()=>timer?.(),settle:(status='processing')=>resolve({id:77,status}),cleanup,context,writes:()=>writes,counts:()=>({reads,updates}),timer:()=>timer};}
const flush=()=>new Promise(resolve=>setImmediate(resolve));
test('actual restored polling has three-second cadence, no overlap, display independence and cleanup rejection',async()=>{const h=pollHarness();assert.equal(h.counts().reads,1);h.tick();h.tick();assert.equal(h.counts().reads,1);h.settle();await flush();assert.equal(h.counts().updates,1);h.context.states.indmoneyUs.swing.costUsd=1;h.tick();assert.equal(h.counts().reads,2);h.cleanup();h.settle();await flush();assert.equal(h.counts().updates,1);assert.equal(h.timer(),null);});

test('a queued restored workflow is observed, never interrupted or cleared by the observer',()=>{const h=pollHarness({queued:true});assert.equal(h.writes(),0);assert.deepEqual(h.counts(),{reads:0,updates:1});assert.equal(h.context.states.indmoneyUs.swing.state,'queued');});
test('a terminal worker observed in a restored tab updates display without writing parent state',async()=>{const h=pollHarness();h.settle('completed');await flush();assert.equal(h.writes(),0);assert.equal(h.counts().updates,2);h.cleanup();});

test('restored poll effect restarts only on execution identity and keeps normal handoff guard',()=>{assert.match(workflow,/\}, \[restoredPollingIdentity\]\)/);const expression=workflow.match(/const restoredPollingIdentity = ([^\n]+);/)[1];assert.doesNotMatch(expression,/cost|now|ledgerView|completedLlms/);assert.match(effect,/if \(execution.executing \|\| !usHistoryReady \|\| !restoredUsCoordinatorReady\) return;/);});

test('concurrent portfolio and workflow logins arbitrate one completion owner, release safely, and clear on owner teardown',()=>{const owner=load(ownerSource);owner.setWorkflowOwner(42);const {acquireZerodhaLogin}=load(read('../lib/zerodhaLoginArbitration.ts'),{},()=>owner);const portfolio=acquireZerodhaLogin();assert.equal(typeof portfolio,'function');assert.equal(acquireZerodhaLogin(),null);portfolio();const workflow=acquireZerodhaLogin();assert.equal(typeof workflow,'function');portfolio();assert.equal(acquireZerodhaLogin(),null);owner.setWorkflowOwner(43);const next=acquireZerodhaLogin();assert.equal(typeof next,'function');workflow();assert.equal(acquireZerodhaLogin(),null);next();assert.equal(typeof acquireZerodhaLogin(),'function');});

test('bounded reliability adapter rejects old-owner summary and detail results before retry or fallback',async()=>{
 const owner=load(ownerSource);owner.setWorkflowOwner(42);
 const source=read('../app/console/automated-rebalance/_components/AutomatedRebalanceReliabilityBridge.tsx');
 const ast=ts.createSourceFile('bridge.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
 const functions=ast.statements.filter(node=>['loadSummaryPageWithRetry','loadRunDetailWithRetry'].includes(node.name?.text)).map(node=>'export '+node.getText(ast)).join('\n');
 let resolveSummary,resolveDetail,summaryCalls=0,detailCalls=0;
 const bridge=load(functions,{...owner,BACKEND_RUN_PAGE_LIMIT:100,RUN_DETAIL_TIMEOUT_MS:15000,wait:async()=>{},abortError:()=>Error('aborted'),apiService:{getRuns:()=>{summaryCalls++;return new Promise(resolve=>resolveSummary=resolve)},getRun:()=>{detailCalls++;return new Promise(resolve=>resolveDetail=resolve)}}});
 const summary=bridge.loadSummaryPageWithRetry();const detail=bridge.loadRunDetailWithRetry(77);
 owner.setWorkflowOwner(43);resolveSummary({items:[{id:77}]});resolveDetail({id:77});
 await assert.rejects(summary,/owner changed/);await assert.rejects(detail,/owner changed/);
 assert.equal(summaryCalls,1);assert.equal(detailCalls,1);
});
