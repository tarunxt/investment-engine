Warning: truncated output (original token count: 55729)
Total output lines: 2490

import { chartBindings } from "./fixtures/tradingview-bindings.mjs";
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';
import * as React from 'react';
const require = createRequire(import.meta.url);
let sharedColumnBindings = {};
function load(path, bindings={}) { bindings = { SortableDataTable: "table", ...chartBindings, ...sharedColumnBindings, BasketMetricPopup: () => null, BasketActionSizingPopup: () => null, ...bindings }; const source=readFileSync(new URL(path,import.meta.url),'utf8'), ast=ts.createSourceFile(path,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX); const text=ast.statements.filter(n=>!ts.isImportDeclaration(n)).map(n=>n.getText(ast)).join('\n'); const output=ts.transpileModule(text,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText; const result={exports:{}}; new Function('exports','module','require',...Object.keys(bindings),output)(result.exports,result,require,...Object.values(bindings));return result.exports; }
sharedColumnBindings = load('../lib/basketColumnPreferences.ts');
sharedColumnBindings.scorecardMean = load('../lib/independentScorecards.ts').scorecardMean;
const submissionSafety=load('../lib/basketSubmissionSafety.ts');
const reviewDialogHooks=load('../hooks/useReviewDialog.ts',{useRef:initial=>({current:initial}),useEffect:()=>{},useCallback:fn=>fn});
const draftMath=load('../lib/basketEditableDraft.ts');
const cashMath = load('../lib/zerodhaCashAllocation.ts');
const strategyMath = load('../lib/basketStrategyAllocation.ts');
const parameterMath=load('../lib/portfolioParameters.ts');
Object.assign(sharedColumnBindings, cashMath, strategyMath, parameterMath);
const math=load('../lib/basketDisplayCalculations.ts');

test('model valuation bridge discloses the snapshot-basis difference without altering targets', () => {
  assert.deepEqual(math.allocationValuationBridge(1000.42, 840.77), { snapshotBasis: 1000.42, markedTargets: 840.77, difference: 159.65 });
  assert.deepEqual(math.allocationValuationBridge(840.77, 1000.42), { snapshotBasis: 840.77, markedTargets: 1000.42, difference: -159.65 });
  assert.deepEqual(math.allocationValuationBridge(100, 100), { snapshotBasis: 100, markedTargets: 100, difference: 0 });
  assert.equal(math.allocationValuationBridge(null, 100), null);
  assert.equal(math.allocationValuationBridge(100, NaN), null);
  assert.equal(math.allocationValuationBridge(100, -1), null);
});
const buyHistoryMath = load('../lib/basketBuyHistory.ts', math);
const buyHistoryDetails = load('../components/BuyHistoryDetails.tsx', math);
Object.assign(sharedColumnBindings, load('../components/BasketAllocationTable.tsx', math), load('../components/AllocationScoreContext.tsx', math), load('../components/BasketAllocationBreakdown.tsx'), load('../components/WorkflowScoreHistory.tsx', {useEffect:React.useEffect,useMemo:React.useMemo,useState:React.useState}));
const dateMath=load('../lib/datetime.ts');
const { usCompanyNameForDisplay } = load('../lib/usSecurityIdentity.ts');
const scorecardBasket = load('../lib/scorecardBasket.ts', load('../lib/actionColorScheme.ts'));
Object.assign(sharedColumnBindings,scorecardBasket);
Object.assign(math,load('../lib/basketActionSizing.ts',math));
const end='2026-10-28T12:00:00Z', start='2026-10-23T12:00:00Z';
const observation=(run,score,overrides={})=>({id:run,run_id:run,symbol:'HAL',exchange:'NSE',covered_at:end,score,completed:true,coverage_status:'suggested',...overrides});
const history=(rows)=>({market:'india',symbols:['HAL'],as_of:end,window_start:start,timezone:'Asia/Kolkata',days:5,truncated:false,observations:rows,notes:[]});
test('saved US names keep the source review flag for imported navigation labels',()=>{
 assert.equal(usCompanyNameForDisplay(' Reports '),'Display name needs review');
 assert.equal(usCompanyNameForDisplay(undefined),'Display name needs review');
 assert.equal(usCompanyNameForDisplay(' Micron Technology '),'Micron Technology');
});
test('history mean uses all valid completed-run observations, exact venue and half-open rolling window',()=>{
 const rows=[observation(1,3),observation(2,1),observation(3,-1,{covered_at:'2026-10-27T12:00:00Z'}),observation(4,99,{completed:false}),observation(5,null),observation(6,9,{exchange:'BSE'}),observation(7,5,{covered_at:start}),observation(8,5,{covered_at:'2026-10-28T12:00:01Z'}),observation(1,3)];
 const mean=math.historicalMean(history(rows),'HAL','NSE');assert.equal(mean.rows.length,3);assert.equal(mean.sum,3);assert.equal(mean.score,1);assert.equal(math.historicalMean(history(rows),'OTHER','NSE').score,null);assert.equal(math.historicalMean({...history(rows),truncated:true},'HAL','NSE').score,null);
});
test('top editable N positives include Hold names, deterministic ties, cap without redistribution and filter-independent denominator',()=>{
 const stocks=[{key:'NSE:C',score:2},{key:'NSE:B',score:2},{key:'NSE:A',score:3},{key:'NSE:D',score:-1},{key:'NSE:E',score:0},{key:'NSE:F',score:null}];
 const p={...math.defaultDisplayParameters(),maximumStocks:2};const result=math.allocateDisplayScores(stocks,p);assert.deepEqual(result.selected.map(s=>s.key),['NSE:A','NSE:B']);assert.equal(result.denominator,5);assert.equal(result.weights.get('NSE:A'),.095);assert.equal(result.weights.has('NSE:C'),false);assert.equal([...result.weights.values()].reduce((a,b)=>a+b,0),.19);
 assert.equal(math.allocateDisplayScores(stocks.map(s=>({...s,score:0})),p).weights.size,0);assert.equal(math.allocateDisplayScores(stocks,{...p,valid:false}).weights.size,0);
});
test('Excel reference examples, nearest whole rounding, fractional USD shares and unavailable assets/LTP',()=>{
 const weight=Math.min(2.39*.95/19.78,.095);const z=math.brokerDisplayAllocation(weight,67545,243,'india');assert.equal(z.stocks,26);assert.equal(z.amount,6318);const us=math.brokerDisplayAllocation(weight,67545,243,'us');assert.equal(us.amount,weight*67545);assert.equal(us.stocks,weight*67545/243);
 const sofi=math.brokerDisplayAllocation(1.87*.95/19.78,67545,625,'us');assert.equal(sofi.amount,(1.87*.95/19.78)*67545);assert.equal(math.brokerDisplayAllocation(1.87*.95/19.78,67545,625,'india').amount,6250);
 assert.equal(math.excelRound(2.5),3);assert.equal(math.excelRound(-2.5),-3);assert.equal(math.brokerDisplayAllocation(undefined,67545,243,'india'),null);assert.equal(math.brokerDisplayAllocation(.1,null,243,'us'),null);assert.equal(math.brokerDisplayAllocation(.1,100,0,'india').stocks,null);assert.equal(math.brokerDisplayAllocation(.1,100,null,'us').amount,10);assert.equal(math.brokerDisplayAllocation(.1,0,100,'india').stocks,0);
});
test('inclusive outer-range visibility, Show all and unknown scores do not change financial calculations',()=>{
 for(const score of [-3,-2.5,1.5,3])assert.equal(math.displayScoreAccepted(score,-2.5,1.5,false),true);
 for(const score of [-2.49,0,1.49,null,NaN])assert.equal(math.displayScoreAccepted(score,-2.5,1.5,false),false);assert.equal(math.displayScoreAccepted(null,-2.5,1.5,true),true);
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');assert.match(source,/lg:grid-cols-3/);assert.match(source,/useBasketDisplayCalculations/);
});

function hooks() {
 // Effects are executed manually in Node. Model browser dependencies locally
 // rather than creating real polling timers or changing the production hook.
 const listeners=new Set(),timers=new Map();let nextTimer=0;
 const document={visibilityState:'visible',addEventListener(type,listener){assert.equal(type,'visibilitychange');listeners.add(listener);},removeEventListener(type,listener){assert.equal(type,'visibilitychange');listeners.delete(listener);}};
 const slots=[],effects=[];let cursor=0;return { document, timers, listeners, visibility(value){document.visibilityState=value;for(const listener of [...listeners])listener();},fireTimer(){assert.equal(timers.size,1);const [id,timer]=[...timers][0];timers.delete(id);timer.callback();return timer.delay;}, start(){cursor=0;}, unmount(){for(const slot of slots)slot?.cleanup?.();}, flush(){for(const effect of effects.splice(0))effect();}, bindings:{
 document,setTimeout(callback,delay){const id=++nextTimer;timers.set(id,{callback,delay});return id;},clearTimeout(id){timers.delete(id);},
 useState(initial){const i=cursor++;if(!(i in slots))slots[i]=typeof initial==='function'?initial():initial;return[slots[i],next=>{slots[i]=typeof next==='function'?next(slots[i]):next;}];},
 useRef(initial){const i=cursor++;if(!(i in slots))slots[i]={current:initial};return slots[i];},useMemo(fn,deps){const i=cursor++;if(!slots[i]||deps.some((value,index)=>value!==slots[i].deps[index]))slots[i]={deps,value:fn()};return slots[i].value;},
 useEffect(fn,deps){const i=cursor++,prior=slots[i];if(!prior||deps.some((d,n)=>d!==prior.deps[n])){effects.push(()=>{prior?.cleanup?.();slots[i]={deps,cleanup:fn()};});}}
 }};
}
function find(node,predicate){if(!node||typeof node!=='object')return null;if(predicate(node))return node;return React.Children.toArray(node.props?.children).map(n=>find(n,predicate)).find(Boolean)??null;}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
test('delayed history, day/scope changes, stale responses and nested calculation dismissal preserve parent state',async()=>{
 const h=hooks(),pending=[];let restored=0;const document={body:{},activeElement:{focus(){restored++;}}};
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:params=>new Promise((resolve,reject)=>pending.push({params,resolve,reject}))},createPortal:n=>n,document});
 const stocks=[{symbol:'HAL',exchange:'NSE',score:2.5,ltp:243,ltpAsOf:end,ltpSource:'Zerodha holdings last_price · exact venue'}], render=(open=true,market='india',scope=stocks)=>{h.start();return component.useBasketDisplayCalculations(open,market,scope,67545,end,'Zerodha');};
 let state=render();assert.equal(state.loading,true);h.flush();assert.equal(pending.length,1);pending.shift().resolve(history([observation(1,2)]));await tick();state=render();assert.equal(state.loading,false);
 const historyButton=find(state.cells(stocks[0]),n=>n.props?.['aria-label']==='HAL Historical Weighted Score calculation');historyButton.props.onClick();state=render();assert.equal(state.popupOpen,true);
 assert.match(JSON.stringify(state.renderPopup().props.children), /Zerodha holdings last_price · exact venue/); assert.match(JSON.stringify(state.renderPopup().props.children), /LTP as of/);
 assert.equal(state.renderPopup().props.summary.value, '2'); assert.equal(state.renderPopup().props.summary.metrics[1].value, '1'); state.renderPopup().props.onClose();state=render();assert.equal(state.popupOpen,false);
 state.setParameters({...state.parameters,days:10});state=render();h.flush();const old=pending.shift();assert.equal(old.params.days,10);
 render(true,'us',[{symbol:'HAL',exchange:'NYSE',score:2,ltp:243}]);h.flush();old.resolve({...history([observation(2,99)]),days:10,window_start:'2026-10-18T12:00:00Z'});await tick();state=render(true,'us',[{symbol:'HAL',exchange:'NYSE',score:2,ltp:243}]);assert.equal(state.loading,true);
 const current=pending.shift();current.resolve({...history([]),market:'us',days:10,window_start:'2026-10-18T12:00:00Z'});await tick();state=render(true,'us',[{symbol:'HAL',exchange:'NYSE',score:2,ltp:243}]);assert.equal(state.loading,false);
 render(false,'us',[{symbol:'HAL',exchange:'NYSE',score:2,ltp:243}]);h.flush();assert.equal(pending.length,0);
 assert.equal(restored,0);
});


test('calculation popup traps focus, closes only its own layer and restores its opener',()=>{
 const h=hooks();let closed=0,restored=0,focused=0,firstFocused=0,lastFocused=0;
 const opener={focus(){restored++;}},first={focus(){firstFocused++;}},last={focus(){lastFocused++;}},document={body:{},activeElement:opener};
 const {CalculationPopup}=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,apiService:{},createPortal:n=>n,document});
 h.start();const popup=CalculationPopup({title:'HAL Target Zerodha Stocks',children:'actual inputs',onClose(){closed++;}});const panel={focus(){focused++;},querySelectorAll(){return[first,last];}};popup.props.ref.current=panel;h.flush();assert.equal(focused,1);
 let stopped=0,prevented=0;popup.props.children.props.onClick({stopPropagation(){stopped++;}});assert.equal(closed,0);
 document.activeElement=last;popup.props.onKeyDown({key:'Tab',shiftKey:false,preventDefault(){prevented++;},stopPropagation(){stopped++;}});assert.equal(firstFocused,1);
 document.activeElement=first;popup.props.onKeyDown({key:'Tab',shiftKey:true,preventDefault(){prevented++;},stopPropagation(){stopped++;}});assert.equal(lastFocused,1);
 popup.props.onKeyDown({key:'Escape',preventDefault(){prevented++;},stopPropagation(){stopped++;}});assert.equal(closed,1);
 popup.props.onClick({stopPropagation(){stopped++;}});assert.equal(closed,2);h.unmount();assert.equal(restored,1);assert.equal(prevented,3);assert.equal(stopped,5);
});

test('committed stock caps feed display calculations and survive reopening independently of other settings',()=>{
 const h=hooks(),updates=[],saved=new Map();
 const useMaximumStocksPreference=market=>[saved.get(market)??25,next=>saved.set(market,next)];
 const {PortfolioParametersTile}=load('../components/PortfolioParametersTile.tsx',{...h.bindings,useMaximumStocksPreference,createPortal:n=>n,document:{body:{},activeElement:null}});
 const props={currency:'INR',portfolioValue:100,availableMargin:50,totalAssets:150,capturedAt:end,onDisplayParametersChange:value=>updates.push(value)};
 const render=()=>{h.start();return PortfolioParametersTile(props);};
 render();h.flush();assert.equal(updates.at(-1).maximumStocks,25);assert.equal(updates.at(-1).days,5);
 find(render(),n=>n.props?.['aria-haspopup']==='dialog').props.onClick();render();h.flush();
 find(render(),n=>n.props?.id==='portfolio-parameter-cash').props.onChange({target:{value:'10'}});render();h.flush();assert.equal(updates.at(-1).cash,10);assert.equal(updates.at(-1).normalised,9);
 find(render(),n=>n.props?.id==='portfolio-history-days').props.onChange({target:{value:'10'}});render();h.flush();assert.equal(updates.at(-1).days,10);
 const maximum=()=>find(render(),n=>n.props?.id==='portfolio-maximum-stocks');
 maximum().props.onChange({target:{value:'30'}});h.flush();assert.equal(updates.at(-1).maximumStocks,25);
 maximum().props.onBlur();render();h.flush();assert.equal(updates.at(-1).maximumStocks,30);
 maximum().props.onChange({target:{value:''}});maximum().props.onBlur();render();h.flush();
 assert.equal(updates.at(-1).maximumStocks,30);assert.equal(updates.at(-1).valid,true);
 find(render(),n=>n.props?.id==='portfolio-history-days').props.onChange({target:{value:''}});render();h.flush();assert.equal(updates.at(-1).valid,false);
 const other=hooks(),otherUpdates=[];const reopened=load('../components/PortfolioParametersTile.tsx',{...other.bindings,useMaximumStocksPreference,createPortal:n=>n,document:{body:{},activeElement:null}}).PortfolioParametersTile;
 other.start();reopened({...props,onDisplayParametersChange:value=>otherUpdates.push(value)});other.flush();assert.equal(otherUpdates.at(-1).maximumStocks,30);assert.equal(otherUpdates.at(-1).days,5);
});


test('invalid windows, untrusted completion flags and fractional cutoffs never create allocations',()=>{
 assert.equal(math.historicalMean({...history([observation(1,2)]),window_start:'invalid'},'HAL','NSE').score,null);
 assert.equal(math.historicalMean(history([observation(1,2,{completed:'false'})]),'HAL','NSE').score,null);
 assert.equal(math.historicalMean(history([observation(1,4)]),'HAL','NSE').score,null);
 assert.equal(math.allocateDisplayScores([{key:'HAL',score:2}],{...math.defaultDisplayParameters(),maximumStocks:1.5}).weights.size,0);
});

test('display quotes require positive last/market price, exact venue, unique identity and timestamp',()=>{
 const snapshot={captured_at:end,holdings_market_value:100,holdings:[{tradingsymbol:'HAL',exchange:'NSE',last_price:243,average_price:100,close_price:240},{tradingsymbol:'HAL',exchange:'BSE',last_price:245}]};
 assert.deepEqual(math.verifiedDisplayQuote(snapshot,'india','HAL','NSE'),{price:243,asOf:end,source:'Zerodha holdings last_price · exact venue'});
 assert.equal(math.verifiedDisplayQuote(snapshot,'india','HAL','BSE').price,245);
 assert.equal(math.verifiedDisplayQuote({...snapshot,holdings:[{tradingsymbol:'NSE:HAL',exchange:'BSE',last_price:245}]},'india','HAL','BSE'),null);
 assert.equal(math.verifiedDisplayQuote(snapshot,'india','HAL.NS','BSE'),null);
 for(const holding of [{tradingsymbol:'HAL',exchange:'NSE',average_price:100},{tradingsymbol:'HAL',exchange:'NSE',close_price:240},{tradingsymbol:'HAL',exchange:'NSE',last_price:0}]) assert.equal(math.verifiedDisplayQuote({...snapshot,holdings:[holding]},'india','HAL','NSE'),null);
 assert.equal(math.verifiedDisplayQuote({...snapshot,holdings:[snapshot.holdings[0]]},'india','HAL','BSE'),null);
 assert.equal(math.verifiedDisplayQuote({...snapshot,captured_at:null},'india','HAL','NSE'),null);
 assert.equal(math.verifiedDisplayQuote({...snapshot,holdings:[snapshot.holdings[0],snapshot.holdings[0]]},'india','HAL','NSE'),null);
 const usd={captured_at:end,parse_status:'parsed',holdings:[{symbol:'ABC',exchange:'NYSE',market_price:40,average_price:20}]};
 assert.equal(math.verifiedDisplayQuote(usd,'us','ABC','NYSE').price,40);
 assert.equal(math.verifiedDisplayQuote(usd,'us','ABC','NASDAQ'),null);
 assert.equal(math.verifiedDisplayQuote({...usd,holdings:[{symbol:'ABC',market_price:40}]},'us','ABC','NYSE'),null);
 assert.equal(math.verifiedDisplayQuote({...usd,holdings:[{symbol:'ABC',exchange:'NYSE',market_price:0,average_price:20}]},'us','ABC','NYSE'),null);
 const workflow=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');
 const dialog=workflow.slice(workflow.indexOf('function ScopedZerodhaBasketPreviewDialog'),workflow.indexOf('function IndMoneySnapshotDialog'));
 assert.doesNotMatch(dialog,/snapshotPrices|order\.lastPrice \?\?/);assert.match(dialog,/verifiedDisplayQuote/);
});

function callback(name,bindings){bindings={apiService:{},runtimeOwner:{},isCurrentWorkflowOwner:()=>true,...bindings};const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8'),ast=ts.createSourceFile('workflow.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);let initializer;function visit(n){if(ts.isVariableDeclaration(n)&&n.name.getText(ast)===name)initializer=n.initializer.getText(ast);ts.forEachChild(n,visit);}visit(ast);assert.ok(initializer,name);const output=ts.transpileModule(`export const value=${initializer}`,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;const result={exports:{}};new Function('exports','module',...Object.keys(bindings),output)(result.exports,result,...Object.values(bindings));return result.exports.value;}
test('actual filtered-group handlers toggle only visible selectable IDs and preserve hidden selections for both brokers',()=>{
 for(const [broker,cap]of[['zerodha','Zerodha'],['indmoney','Indmoney']]){
  const orders=[{id:'A',action:'Buy New',selectable:true},{id:'B',action:'Buy New',selectable:true},{id:'locked',action:'Buy New',selectable:false},{id:'other',action:'Trim',selectable:true}];let selected=new Set(['A']);
  const fn=callback(`toggle${cap}BasketSection`,{useCallback:fn=>fn,[`${broker}BasketOrders`]:orders,[`setSelected${cap}BasketIds`]:fn=>{selected=fn(selected);},getZerodhaBasketActionForPercent:row=>row.action,isWholeShareOrderSelectable:row=>row.selectable,...math});
  fn('Buy New',['A']);assert.deepEqual([...selected],[]);assert.equal(selected.has('B'),false);
  selected=new Set(['B']);fn('Buy New',['A','locked','display-only','other']);assert.deepEqual([...selected].sort(),['A','B','display-only','locked','other']);
  fn('Buy New',[]);assert.deepEqual([...selected].sort(),['A','B','display-only','locked','other']);
  const all=callback(`toggleAll${cap}BasketOrders`,{useCallback:fn=>fn,[`${broker}BasketOrders`]:orders.filter(o=>o.selectable),[`setSelected${cap}BasketIds`]:fn=>{selected=fn(selected);},isWholeShareOrderSelectable:row=>row.selectable,...math});
  selected=new Set(['B']);all(['A','B','other']);assert.deepEqual([...selected].sort(),['A','B','other']);all(['A','B','other']);assert.equal(selected.size,0);
 }
});

test("IndMoney loads a pinned US final and ignores a response from a superseded basket", async () => {
  const pending = new Map(), state = {}, listingRequests = [];
  const listing = {instrument:"NASDAQ:ONE", symbol:"ONE", listing_mic:"XNAS", share_class:"ONE",
    security_id:"SEC:123:ONE", vendor_symbol:"ONE", currency:"USD", verified:true};
  const final = {
    id: 51, sequence: 42, snapshot_id: 16, snapshot_at: end, updated_at: end, schema: "independent-scorecards-v1",
    rows: [{listing:"NASDAQ:ONE", exchange:"NASDAQ", symbol:"ONE", settled:.75, final:70, status:"Provisional"}],
    source_runs: {pairwise: null},
  };
  const setters = ["UsRevision","UsScanAt","IndmoneyAllocationUniverse","IndmoneyBasketHistoryRuns",
    "SelectedIndmoneyBasketIds","IndmoneyBasketDetailsData","IndmoneyBasketOpen","IndmoneyBasketLoading","IndmoneyBasketError"];
  const prepare = callback("openIndmoneyBasketPreview", {
    recordWorkflowObservation: () => {}, runtimeOwner: null, setBasketEvidenceMarket: () => {},
    useCallback: fn=>fn, indmoneyPreparation:{current:0}, activeUsBasketSequence:{current:0}, scoreMatrixFormulaConfig:{},
    usBoard:null, latestUsWorkflow:{sequence:43,status:"failed"}, activeExecution:status=>status === "processing",
    scorecardApi:()=>({usBasket:seq=>new Promise(resolve=>pending.set(seq,resolve))}),
    fetchRebalanceStockFlowSource:async()=>({portfolioSnapshot:{id:99},verifiedUsListings:[]}),
    apiService:{
      getRun:()=>{throw new Error("The final contains only evidence sources");},
      indmoneyUsPortfolioSnapshot:async id=>({id,captured_at:end}),
      indmoneyVerifiedListings:async keys=>{listingRequests.push(keys);return {listings:[listing]};},
      indmoneyUsEventsLatest:async()=>null, indmoneyUsThreatsLatest:async()=>null,
    },
    ...scorecardBasket,
    resolveUsIdentity:load('../lib/usSecurityIdentity.ts').resolveUsIdentity,
    getLatestMatchingRebalanceRuns: rows=>rows, buildConsensusRows:()=>[], buildTechnicalScanMap:()=>({}),
    buildDashboardActionRows: stocks=>stocks.map(stock=>({stock,detail:{}})),
    normalizeError:error=>error.message,
    ...Object.fromEntries(setters.map(name=>["set"+name, value=>{state[name]=value;}])),
  });
  const older = prepare(41), current = prepare(42);
  pending.get(42)(final);
  await current;
  pending.get(41)(null);
  await older;
  assert.equal(state.UsRevision.sequence,42);
  assert.equal(state.IndmoneyBasketDetailsData.portfolioSnapshot.id,16);
  assert.equal(state.IndmoneyAllocationUniverse[0].stock.key,"NASDAQ:ONE");
  assert.equal(state.IndmoneyAllocationUniverse[0].stock.usIdentity.holdingSafe,true);
  assert.deepEqual(listingRequests, [["NASDAQ:ONE"]]);
  assert.equal(state.IndmoneyBasketLoading,false);
  const failed = prepare(43);
  pending.get(43)(null);
  await failed;
  assert.match(state.IndmoneyBasketError, /Workflow #43 ended \(failed\) without an eligible saved basket/);
  assert.deepEqual(state.IndmoneyAllocationUniverse, []);
  state.IndmoneyBasketOpen = false;
  const background = prepare(44, false, true);
  pending.get(44)({...final, id: 52, sequence: 44});
  await background;
  assert.equal(state.UsRevision.sequence, 44);
  assert.equal(state.IndmoneyBasketOpen, false);

});

test("US workflow history and fractional sizing use saved scores and shares held", () => {
  const observation = {sequence:42,exchange:"NASDAQ",symbol:"ONE",covered_at:end,score:70};
  const receipt = {...history([]), market:"us", basis:"workflow_final", workflow_finals:[observation]};
  assert.equal(math.workflowFinalMean(receipt,"ONE","NASDAQ").score,70);
  assert.equal(math.workflowFinalMean(receipt,"ONE","NYSE").score,null);
  const preview = {...observation, score:50};
  const prior = {...observation, sequence:41, covered_at:"2026-10-27T12:00:00Z", score:90};
  const merged = math.workflowFinalMean({...receipt,workflow_finals:[observation,prior]}, "ONE","NASDAQ",preview);
  assert.equal(merged.score,70);
  assert.deepEqual(merged.rows.map(row=>[row.sequence,row.score]),[[41,90],[42,50]]);
  assert.equal(merged.rows[1].currentBasket,true);
  assert.equal(math.workflowFinalMean({...receipt,workflow_finals:[]},"ONE","NASDAQ",preview).score,50);
  assert.equal(math.workflowFinalMean({...receipt,workflow_finals:[]},"ONE","NASDAQ",{...preview,covered_at:start}).score,null);
  assert.equal(math.workflowFinalMean({...receipt,truncated:true},"ONE","NASDAQ",preview).score,null);
  const trade = math.indmoneyPositionSizing(.1,1000,1.75,100,-.075);
  assert.deepEqual(trade,{targetAmount:100,targetStocks:1,stocks:-.75,amount:-75,price:100,directionConflict:false});
  assert.equal(math.indmoneyPositionSizing(0,1000,.25,100,-.025).stocks,-.25);
  assert.equal(math.indmoneyPositionSizing(.1,1000,2,100,.01).directionConflict,true);
  const calendar = load("../lib/usEquitySession.ts");
  assert.equal(calendar.usEquitySession(new Date("2026-11-27T18:00:00Z")),"closed");
  assert.equal(calendar.usEquitySession(new Date("2026-07-06T14:00:00Z")),"open");
});

test('US basket displays the current score in the mean and reserves unscored holdings in its recommended allocation', async () => {
  const h = hooks();
  const rows = new Map([
    ["NASDAQ:SCORED", {final:60,status:"Provisional",sizing_reason:"Incomplete core scorecard evidence"}],
    ["NASDAQ:UNCOVERED", {final:null,status:"Unassessed"}],
  ]);
  const stocks = [
    {symbol:"SCORED",exchange:"NASDAQ",currentValue:50,holdingQuantity:0.5,score:0.6,ltp:null},
    {symbol:"UNCOVERED",exchange:"NASDAQ",currentValue:400,holdingQuantity:4,score:null,ltp:null},
  ];
  let request;
  const component = load('../components/BasketDisplayCalculations.tsx', {
    ...h.bindings, ...math, apiService:{getBasketScoreHistory:async value => {
      request = value;
      return {...history([]),market:"us",symbols:["SCORED","UNCOVERED"],basis:"workflow_final",workflow_finals:[]};
    }},
  });
  const render = () => {
    h.start();
    return component.useBasketDisplayCalculations(true,"us",stocks,1000,end,"IndMoney",
      {portfolioValue:450,availableMargin:550},"listing-final",undefined,rows,{sequence:135,at:end});
  };
  render();
  h.flush();
  await tick();
  let state = render();
  state.setParameters({...state.parameters,normalised:95});
  state = render();
  assert.equal(request.as_of,end);
  assert.equal(state.metrics(stocks[0]).mean.score,60);
  assert.ok(Math.abs(state.metrics(stocks[0]).target - 0.55) < 1e-12);
  assert.equal(state.metrics(stocks[0]).actionSizing.stocks,null);
  assert.equal(state.metrics(stocks[1]).target,null);
  assert.match(JSON.stringify(state.cells(stocks[1])),/No eligible score/);
  const {renderToStaticMarkup} = require("react-dom/server");
  const html=renderToStaticMarkup(state.renderDisclosure());
  assert.match(html,/\$950\.00 \(95\.00%\)/);
  assert.match(html,/\$50\.00 \(5\.00%\)/);
  assert.match(html,/\$400\.00 in holdings carried/);
});

test('an unpublished India scorecard basket can size a new listing without a historical final', async () => {
  const h = hooks();
  const stock = {symbol:"HAL",exchange:"NSE",isin:"INE123A01012",holdingQuantity:0,currentValue:0,
    ltp:100,upstoxLtp:100,upstoxSource:"Upstox last trade",upstoxAsOf:end};
  const row = {final:65,status:"Provisional",sizing_reason:"Incomplete positive-weight scores"};
  const finalRows = new Map([["NSE:HAL",row]]);
  let request;
  const {useBasketDisplayCalculations} = load('../components/BasketDisplayCalculations.tsx', {
    ...h.bindings, ...math, apiService:{getBasketScoreHistory:async value => {
      request = value;
      return {...history([]),basis:"workflow_final",workflow_finals:[]};
    }},
  });
  const render = () => {
    h.start();
    return useBasketDisplayCalculations(true,"india",[stock],100_000,end,"Zerodha",
      {portfolioValue:0,availableMargin:100_000},"issuer-v2",undefined,finalRows,{sequence:280,at:end});
  };
  render();
  h.flush();
  await tick();
  const metrics = render().metrics(stock);
  assert.equal(request.as_of,end);
  assert.equal(metrics.mean.score,65);
  assert.equal(metrics.mean.rows[0].currentBasket,true);
  assert.equal(metrics.comparison.action,"Buy New");
  assert.ok(metrics.actionSizing.stocks > 0);
});

test('a profile refresh keeps verified basket averages visible until current history is ready', async () => {
  const h = hooks(), pending = [];
  const stock = {symbol:"HAL", exchange:"NSE", isin:"INE123A01012", holdingQuantity:0,
    currentValue:0, ltp:100, upstoxLtp:100, upstoxSource:"Upstox last trade", upstoxAsOf:end};
  const {useBasketDisplayCalculations} = load('../components/BasketDisplayCalculations.tsx', {
    ...h.bindings, ...math, apiService:{getBasketScoreHistory:(params, signal) => new Promise((resolve, reject) => {
      pending.push({params, signal, resolve, reject});
    })},
  });
  const publication = (profile, final) => ({profile, rows:new Map([["NSE:HAL", {
    final, status:"Provisional", sizing_reason:"Incomplete positive-weight scores",
  }]])});
  let selected = publication('Very aggressive / 1 week–1 month', 60);
  const render = (sequence = 280) => {
    h.start();
    return useBasketDisplayCalculations(true,"india",[stock],100_000,end,"Zerodha",
      {portfolioValue:0,availableMargin:100_000},"issuer-v2",undefined,selected.rows,
      {sequence,at:end,policyKey:selected.profile});
  };
  const response = score => ({...history([]),basis:"workflow_final",workflow_finals:[
    {symbol:"HAL",exchange:"NSE",sequence:279,score,covered_at:end},
  ]});
  const markup = view => require('react-dom/server').renderToStaticMarkup(React.createElement('table', {},
    React.createElement('tbody', {}, React.createElement('tr', {}, view.cells(stock)))));

  render(); h.flush();
  pending.shift().resolve(response(30)); await tick();
  let view = render();
  assert.equal(view.metrics(stock).mean.score,45);
  assert.ok(view.metrics(stock).target > 0);

  selected = publication('Very aggressive / 1–3 months', 75);
  view = render(); h.flush();
  const obsolete = pending.shift();
  assert.equal(view.loading,true);
  assert.match(markup(view),/45\.00000.*Previous calculation/);
  assert.equal(view.metrics(stock).target,null);

  selected = publication('Moderately aggressive / 1–3 months', 80);
  view = render(); h.flush();
  const current = pending.shift();
  assert.deepEqual(current.params,obsolete.params);
  assert.equal(obsolete.signal.aborted,true);
  obsolete.resolve(response(99)); await tick();
  assert.equal(render().historyReady,false);
  current.reject(new Error('History request timed out.')); await tick();
  view = render();
  assert.equal(view.historyReady,false);
  assert.equal(view.historyIssue,'History request timed out.');
  assert.match(markup(view),/45\.00000.*Previous calculation/);
  assert.equal(view.metrics(stock).actionSizing.stocks,null);

  view.retry(); render(); h.flush();
  pending.shift().resolve(response(70)); await tick();
  view = render();
  assert.equal(view.historyReady,true);
  assert.equal(view.metrics(stock).mean.score,75);
  assert.ok(view.metrics(stock).target > 0);
  assert.doesNotMatch(markup(view),/Previous calculation/);
  assert.doesNotMatch(markup(render(281)),/Previous calculation/);
});

test('Zerodha saved scorecard previews can clear verification and retain their provenance',async()=>{
 for(const [broker,cap,market]of[['zerodha','Zerodha','india']]){
  const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');
  const begin=source.indexOf(`  const open${cap}BasketPreview =`),endIndex=source.indexOf('\n  }, [',begin),body=source.slice(begin,endIndex);
  let final = null;
  const requestedRuns = [], requestedCards = [], requestedSequences = [], observations = [];
  let latestSnapshot = {captured_at:end,holdings:[]};
  const state={},pending=[],generation={current:0},bindings={...scorecardBasket,canonicalBasketInputs:JSON.stringify,verifyBasketRevision:async()=>{throw new Error("Unexpected saved revision");},useCallback:fn=>fn,[`${broker}Preparation`]:generation,zerodhaBasketRequest:{current:undefined},scoreMatrixFormulaConfig:{},indiaBoard:null,zerodhaBasketBuyThreshold:2.5,indmoneyBasketBuyThreshold:2.5,
   recordWorkflowObservation: (_owner, _market, sequence, event) => observations.push({sequence, ...event}), runtimeOwner: null,
   fetchRebalanceStockFlowSource:()=>new Promise((resolve,reject)=>pending.push({resolve,reject})),scorecardApi:()=>({
     latestFinal:async()=>final,latestBasket:async (cards, sequence)=>{requestedCards.push(cards);requestedSequences.push(sequence);return final;}
   }),apiService:{
    zerodhaPortfolioOverview:async()=>({latest:latestSnapshot}),
    getRun:async id=>{
      requestedRuns.push(id);
      if (id === 99) throw new Error('Source run unavailable');
      return {id,stock:{symbol:'ONE',exchange:'NSE',representative:{}}};
    },zerodhaStatus:async()=>({}),zerodhaLoginUrl:async()=>({}),zerodhaEventsLatest:async()=>({analysis:null}),zerodhaThreatsLatest:async()=>({analysis:null}),indmoneyUsEventsLatest:async()=>({analysis:null}),indmoneyUsThreatsLatest:async()=>({analysis:null})},
   getIndiaMarketStatus:()=>({open:false}),getLatestMatchingRebalanceRuns:runs=>runs,buildConsensusRows:runs=>runs,buildTechnicalScanMap:()=>({}),parseTimestampMs:Date.parse,buildDashboardActionRows:stocks=>stocks,buildZerodhaBasketPreviewOrders:rows=>rows.map(row=>({...row,id:`zerodha:${row.id}`})),getZerodhaBasketSelectableOrders:rows=>rows,buildDefaultZerodhaBasketSelection:rows=>new Set(rows.map(row=>row.id)),normalizeError:error=>error.message};
  for(const setter of new Set(body.match(/set[A-Z]\w+/g)))bindings[setter]=value=>{state[setter]=typeof value==='function'?value(state[setter]):value;};
  const prepare=callback(`open${cap}BasketPreview`,bindings);
  const success=prepare();pending.shift().resolve({runs:[{id:'first'}],portfolioSnapshot:{captured_at:end,market}});await success;
  assert.equal(state[`set${cap}AllocationUniverse`][0].id,'first');
  const failed=prepare();assert.deepEqual(state[`set${cap}AllocationUniverse`],[]);assert.equal(state[`set${cap}BasketDetailsData`].portfolioSnapshot,null);pending.shift().reject(new Error('new source failed'));await failed;
  assert.deepEqual(state[`set${cap}AllocationUniverse`],[]);assert.deepEqual(state[`set${cap}BasketOrders`],[]);assert.equal(state[`set${cap}BasketDetailsData`].portfolioSnapshot,null);assert.match(state[`set${cap}BasketError`],/new source failed/);
  const stale=prepare(),old=pending.shift(),fresh=prepare(),latest=pending.shift();latest.resolve({runs:[{id:'new-scope'}],portfolioSnapshot:{captured_at:'2026-10-29T12:00:00Z',market}});await fresh;old.resolve({runs:[{id:'stale'}],portfolioSnapshot:{captured_at:end,market}});await stale;assert.equal(state[`set${cap}AllocationUniverse`][0].id,'new-scope');
  const cached=prepare();pending.shift().resolve({runs:[{id:'cached'}],portfolioSnapshot:{captured_at:end,market},warning:'fresh source unavailable'});await cached;assert.deepEqual(state[`set${cap}AllocationUniverse`],[]);assert.match(state[`set${cap}BasketError`],/cached source/);
  const closing=prepare(),last=pending.shift();generation.current++;last.resolve({runs:[{id:'dismissed'}],portfolioSnapshot:{captured_at:end,market}});await closing;assert.deepEqual(state[`set${cap}AllocationUniverse`],[]);

  const savedRow = {listing:'NSE:ONE',symbol:'ONE',exchange:'NSE',status:'Provisional',signed:1,price:10};
  final = {sequence:42,schema:'independent-scorecards-v1',rows:[savedRow],source_runs:{rebalance:51,technical:51,pairwise:null}};
  const openSaved = async () => {
    const preview = prepare();
    pending.shift().resolve({runs:[{id:'unrelated'}],portfolioSnapshot:null});
    await preview;
  };
  const revisionKey = broker === 'zerodha' ? 'setScoreRevision' : 'setUsRevision';
  await openSaved();
  assert.deepEqual(requestedRuns,[51]);
  assert.equal(state[`set${cap}BasketError`],null);
  assert.equal(state[revisionKey].finalRows.get(savedRow.listing),savedRow);
  assert.equal(state[`set${cap}AllocationUniverse`][0].independentEligible,false);

  final.source_runs = {pairwise:null,technical:null};
  await openSaved();
  assert.deepEqual(requestedRuns,[51]);
  assert.deepEqual(state[`set${cap}BasketHistoryRuns`],[]);
  assert.equal(state[revisionKey].finalRows.get(savedRow.listing),savedRow);
  assert.equal(state[`set${cap}BasketError`],null);

  final.source_runs = {technical:'null'};
  await openSaved();
  assert.deepEqual(requestedRuns,[51]);
  assert.match(state[`set${cap}BasketError`],/invalid source run ID/);

  final.source_runs = {technical:99,pairwise:null};
  await openSaved();
  assert.deepEqual(requestedRuns,[51,99]);
  assert.match(state[`set${cap}BasketError`],/Source run unavailable/);
  if (broker === 'zerodha') {
    final = {...final,id:null,preview:true,source_sequences:{bottom:43}};
    await prepare({selectedCards:['bottom']});
    assert.deepEqual(requestedCards,[['bottom']]);
    assert.deepEqual(requestedRuns,[51,99]);
    assert.equal(state.setScoreRevision.finalRows.get(savedRow.listing),savedRow);
    assert.equal(state.setVerifiedBasketFormula,'{}');
    assert.equal(state.setVerificationIssue,null);
    assert.deepEqual(state.setZerodhaBasketOrders,[]);
    assert.match(state.setScoreRevision.sourceNotice,/bottom #43/);
    latestSnapshot = null;
    await prepare({selectedCards:['bottom']});
    assert.equal(state.setVerifiedBasketFormula,null);
    assert.match(state.setVerificationIssue,/saved Kite portfolio snapshot/);
    final = null;
    await prepare({selectedCards:['bottom']});
    assert.match(state.setZerodhaBasketError,/No usable saved output/);

    const options = {selectedCards:["bottom"], liveSequence:43, workflowActive:true};
    final = {id:8,sequence:42,rows:[savedRow],source_runs:{}};
    await prepare(options);
    assert.equal(requestedSequences.at(-1), 43);
    assert.match(state.setZerodhaBasketError, /Workflow #43 is waiting/);
    assert.deepEqual(state.setZerodhaBasketOrders, []);
    assert.equal(state.setScoreRevision, null);
    assert.equal(observations.at(-1).status, "identity_mismatch");

    final = {...final, sequence:43, revision_id:52, schema:"independent-scorecards-v1", pending_cards:["technical"]};
    await prepare(options);
    assert.equal(state.setScoreRevision.sequence, 43);
    assert.deepEqual(state.setZerodhaBasketOrders, []);
    assert.equal(observations.at(-1).status, "provisional");
  }
 }
});


test('same-scope reopen hides prior-generation scores and allocations until deferred success or failure',async()=>{
 for(const outcome of ['success','failure']){
  const h=hooks(),pending=[];
  const {useBasketDisplayCalculations: calculate}=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:params=>new Promise((resolve,reject)=>pending.push({params,resolve,reject}))},createPortal:n=>n,document:{body:{},activeElement:null}});
  const stock={symbol:'HAL',exchange:'NSE',score:2,ltp:243},stocks=[stock];
  const render=(open=true,scope=stocks)=>{h.start();return calculate(open,'india',scope,67545,end,'Zerodha');};
  let state=render();h.flush();pending.shift().resolve(history([observation(1,2)]));await tick();state=render();assert.equal(state.loading,false);assert.match(JSON.stringify(state.cells(stock)),/6318|6,318/);
  render(false);h.flush();render(true,[]);h.flush();state=render();
  assert.equal(state.loading,true,'returning identical scope must not match prior request');
  assert.doesNotMatch(JSON.stringify(state.cells(stock)),/6318|6,318|9\.5%/);assert.match(JSON.stringify(state.cells(stock)),/Loading/);
  h.flush();state=render();assert.equal(pending.length,1);assert.equal(state.loading,true);assert.equal(state.error,undefined);
  if(outcome==='success'){pending.shift().resolve(history([observation(2,1)]));await tick();state=render();assert.equal(state.loading,false);const score=find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Historical Weighted Score calculation');assert.equal(score.props.children,'1.0');}
  else {pending.shift().reject(new Error('reopen source failed'));await tick();state=render();assert.equal(state.loading,false);assert.equal(state.error,'reopen source failed');assert.doesNotMatch(JSON.stringify(state.cells(stock)),/6318|6,318|9\.5%/);assert.match(JSON.stringify(state.cells(stock)),/Unavailable/);}
 }
});

test('actual broker preview renders US copy and labels without India routing controls and preserves handlers',()=>{
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8'),ast=ts.createSourceFile('workflow.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
 const node=ast.statements.find(n=>ts.isFunctionDeclaration(n)&&n.name?.text==='ScopedZerodhaBasketPreviewDialog');assert.ok(node);
 const output=ts.transpileModule(`${node.getText(ast)}\nexport {ScopedZerodhaBasketPreviewDialog};`,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText;
 const Button=props=>React.createElement('button',props,props.children),stub=()=>null;
 const { TradingViewSymbolLink } = load('../components/shared/TradingViewSymbolLink.tsx', {
   ...load('../lib/tradingview.ts'),
   cn: (...classes) => classes.filter(Boolean).join(' '),
 });
 const reviewDeltas = new Map();
 const usAllocations = new Map();
 let sizingAssets;let providerQuotes=[];let historyState={};const tileComponent=()=>null;
 const bindings={useAntiChurningReview:()=>({loading:false,expanded:false}),churnColumns:()=>({after:"Action New",labels:[]}),churnHeaders:()=>null,churnCells:()=>null,directionalBlockerReason:load('../components/BasketAntiChurning.tsx',{}).directionalBlockerReason,usEquitySession:()=>"open",...scorecardBasket,...cashMath,SortableDataTable:"table",...load("../components/scorecards/SavedBasketScore.tsx",{useState:React.useState}),...math,...load("../lib/actionColorScheme.ts"),...submissionSafety,...reviewDialogHooks,FreezeBasketButton:stub,BasketResizeHandles:stub,BasketMarketClosedNotice:({closed})=>closed?React.createElement("button",{"aria-haspopup":"dialog"},"Markets closed"):null,basketActionGroup:math.basketActionGroup,...draftMath,BasketDraftUnits:load('../components/BasketDraftUnits.tsx',draftMath).BasketDraftUnits,BasketColumnTable:props=>props.children,kiteWeightContext:math.kiteWeightContext,kiteHoldingQuantity:math.kiteHoldingQuantity,stockIdentity:math.stockIdentity,validDisplayPrice:math.validDisplayPrice,useRef:initial=>({current:initial}),useId:()=>"fixture-order-blockers",useBasketDisplayQuotes:(_open,market,instruments)=>({quotes:market==="us"?providerQuotes.filter(row=>instruments.includes(row.instrument)):[],vendorQuotes:market==="us"?providerQuotes:[],upstoxQuotes:providerQuotes,loading:false,retry:()=>{}}),verifiedFetchedDisplayQuote:math.verifiedFetchedDisplayQuote,useState:initial=>[typeof initial==='function'?initial():initial,()=>{}],useEffect:()=>{},useBasketDisplayCalculations:(_open,_market,_stocks,assets)=>{sizingAssets=assets;return({parameters:math.defaultDisplayParameters(),metrics:reviewDeltas.size ? stock=>{
   const us = usAllocations.get(stock.symbol);
   if (us) {
     const comparison = math.weightComparison(us.value, assets, us.target);
     const quote = providerQuotes.find(row => row.instrument === 'NASDAQ:' + stock.symbol);
     return { comparison, sourceStock: { holdingQuantity: us.held },
       actionSizing: math.indmoneyPositionSizing(us.target, assets, us.held, quote?.price ?? null, comparison.difference, us.value) };
   }
   const delta=reviewDeltas.get(stock.symbol);
   return {comparison:{action:delta>0?'Buy New':delta<0?'Trim':null},actionSizing:{stocks:delta??null,price:432},sourceStock:{holdingQuantity:stock.exchange==='NASDAQ'?1:null}};
 } : undefined,units:(stock,label,qty)=>React.createElement('button',{'aria-label':stock.symbol+' '+label+' calculation'},qty??'Unavailable'),popupOpen:false,showAll:true,lower:-2,upper:1.5,cells:(_stock,entryCell)=>Array.from({length:9},(_,i)=>React.createElement("td",{key:i},"derived")).toSpliced(1,0,entryCell),headers:null,renderDisclosure:()=>null,renderPopup:()=>null,setParameters:()=>{},...historyState});},portfolioParameterMargin:snapshot=>snapshot?.available_margin ?? null,portfolioParameterAssets:()=>({portfolioValue:100,availableMargin:0,totalAssets:100}),verifiedDisplayQuote:()=>null,displayScoreAccepted:()=>true,isWholeShareOrderSelectable:()=>true,getZerodhaAvailableMarginToneClass:()=>'',getIndiaMarketStatus:()=>({open:false,label:'NSE/BSE closed → Zerodha AMO'}),ZERODHA_BASKET_SECTION_ORDER:['Buy New'],ZERODHA_BASKET_SECTION_LABELS:{'Buy New':'Buy New'},getZerodhaBasketActionForPercent:order=>order.action,compareZerodhaBasketOrdersByScore:()=>0,parseTimestampMs:Date.parse,formatTimestamp:v=>v,formatCompactQuoteTime:dateMath.formatCompactQuoteTime,formatCompactStageTime:dateMath.formatCompactStageTime,formatBasketCurrency:(value,currency)=>`${currency} ${value}`,formatZerodhaLtpRefreshTime:()=>'',formatBasketQuantity:String,formatBasketPercent:String,getZerodhaBasketUnitLimit:()=>null,ZERODHA_ORDER_KINDS:['Market'],Fragment:React.Fragment,Button,cn:(...v)=>v.filter(Boolean).join(' '),Info:stub,X:stub,Loader2:stub,TradingViewUrlListButton:stub,TradingViewSymbolLink,PortfolioParametersTile:tileComponent,ScoreMatrixModal:stub,StockDetailsButton:stub,ScoreMatrixButton:stub,ConsensusBreakupButton:stub,WholeShareTrimChoice:stub};
 Object.assign(bindings, buyHistoryMath, load('../components/BasketBuyHistory.tsx', {
   ...buyHistoryDetails, Fragment: React.Fragment, Image: () => null,
 }), {
   useBasketBuyHistory: () => ({shown:false, bodyId:'fixture-trades', rows:{}}),
 });
 Object.assign(bindings, load('../components/scorecards/BasketScorecardColumns.tsx', {
   ...scorecardBasket, csvScorecardId:'csv-scorecard', ChevronDown:stub, ChevronRight:stub,
 }), {InvestorProfile:() => React.createElement('section', {}, 'Strategy Risk & Horizon'),
   BasketThreats:() => React.createElement('details', {}, 'Threats evidence'),
   BasketModalLayer:({title,children,footer}) => React.createElement('section', {'aria-label':title}, children,footer),
   getZerodhaBasketScore: order => order.detail.calculatedScore,
   SortableDataTable:({headerLeadingControls, ...tableProps}) => React.createElement('table', tableProps),
   useCallback: callback => callback,
   ...strategyMath,
   ...load('../lib/ogBasketEntry.ts', math),
   ...load('../components/BasketEntryReview.tsx', {...math, ...load('../lib/ogBasketEntry.ts', math)}),
   useBasketChartReview: () => ({ loading: false, rows: {} }),
   usePairedBasketCapture: () => ({}),
   captureWorkflowOwner: () => null,
   useBasketSelectionPilot: () => ({ active: false, pending: false, isParked: () => false, restrictDefaults: ids => ids }),
   ScreenerProvenanceDetails: stub,
   ...load('../components/BasketStrategySetups.tsx', { useId: React.useId }),
 });
 const result={exports:{}};new Function('exports','module','require',...Object.keys(bindings),output)(result.exports,result,require,...Object.values(bindings));
 const props={open:true,loading:false,error:null,orders:[{id:'row',symbol:'ABC',exchange:'NASDAQ',action:'Buy New',side:'BUY',units:1,last…31729 tokens truncated…   right.props.onKeyDown({ key: 'ArrowRight', currentTarget: { dataset: { side: 'right' } }, preventDefault() {} });
    assert.equal(saved.get('basket-width:user:' + owner), String(expected + 32));
    h.unmount();
  }
});

test('Zerodha setup quotas reallocate live from 25 to 30 using saved mean ranks and the highest available setup score', async () => {
 const h = hooks();
 const { strategySetups, defaultStrategyAllocation } = strategyMath;
 const [swing, trend, tight] = strategySetups;
 let index = 0;
 const candidate = (symbol, mean, screeners, scores) => ({
   symbol, mean, scores, screeners, exchange:'NSE', score:10, isin:`INE${String(++index).padStart(9,'0')}`,
   holdingQuantity:0, ltp:100, currentValue:0, upstoxLtp:100, upstoxSource:'Upstox fixture', upstoxAsOf:end,
 });
 const leaders = [candidate('OVERLAP', 96, ['Swing Scan (2/3)', trend.label], {
   [swing.scorecard]:70, [trend.scorecard]:90, [tight.scorecard]:100,
 }), candidate('LATER', 81.5, [swing.label, trend.id], { [swing.scorecard]:70, [trend.scorecard]:90 })];
 const stocks = [...leaders, ...strategySetups.flatMap(({id,label,scorecard}, setupIndex) =>
   Array.from({length:11}, (_, i) => candidate(id.toUpperCase() + i,
     [45, 90, 72, 58][setupIndex] - i, [label], { [scorecard]:80 }))),
   candidate('OTHER', 99, ['CSV Screener'], { [swing.scorecard]:100 }),
 ];
 const finalRows = new Map(stocks.map(({symbol,screeners,scores}) => [`NSE:${symbol}`, {
   symbol, exchange:'NSE', screeners, scores, status:'Complete', final:10,
 }]));
 let reads = 0;
 const {useBasketDisplayCalculations} = load('../components/BasketDisplayCalculations.tsx', {...h.bindings, ...math,
   apiService:{async getBasketScoreHistory({symbols,days}) {
     reads++;
     assert.equal(days,5);
     return {...history([]), symbols, basis:'workflow_final', workflow_finals:stocks.flatMap(({symbol,mean}) => [
       {sequence:1, symbol, exchange:'NSE', covered_at:end, score:mean+0.5},
       {sequence:2, symbol, exchange:'NSE', covered_at:end, score:mean-0.5},
     ])};
   }},
 });
 const render = (allocation = defaultStrategyAllocation) => {
   h.start();
   return useBasketDisplayCalculations(true, 'india', stocks, 100_000, end, 'Zerodha',
     {portfolioValue:0, availableMargin:100_000}, 'issuer-v2', 42, finalRows, undefined, undefined, allocation);
 };
 render(); h.flush(); await tick();
 let basket = render();
 assert.deepEqual(Object.values(basket.strategies.filled), [3,8,7,7]);
 assert.equal(basket.strategies.listingTags.get('NSE:OVERLAP'), trend.id);
 assert.equal(basket.strategies.listingTags.get('NSE:LATER'), swing.id);
 assert.equal(basket.metrics(stocks.at(-1)).target, 0);
 assert.equal(stocks.filter(stock => basket.metrics(stock).shown.stocks > 0).length, 25);
 basket.setParameters({...basket.parameters, maximumStocks:30});
 basket = render(); h.flush();
 assert.equal(reads, 1);
 assert.deepEqual(Object.values(basket.strategies.filled), [3,9,9,9]);
 assert.equal(stocks.filter(stock => basket.metrics(stock).shown.stocks > 0).length, 30);
 assert.equal(basket.strategies.listingTags.get('NSE:LATER'), swing.id);
 const edited = render({swing:20, 'trend-pullback':20, 'tight-base':30, 'base-reclaim':30});
 assert.deepEqual(Object.values(edited.strategies.filled), [6,6,9,9]);
 assert.equal(edited.strategies.selected.size, 30);
});

test('Setup slots use whole-stock quotas, redistribute vacancies globally and share one tag per ISIN', () => {
 const { allocateStrategySlots, defaultStrategyAllocation, readStrategyAllocation, strategyExposure } = strategyMath;
 assert.equal(readStrategyAllocation({swing:'10', 'trend-pullback':'29.99', 'tight-base':'30', 'base-reclaim':'30'}).allocation, null);
 assert.ok(readStrategyAllocation({swing:'10.01', 'trend-pullback':'29.99', 'tight-base':'30', 'base-reclaim':'30'}).allocation);
 const ranked = ['SINGLE','DUPLICATE','OVERFLOW','OTHER'].map(key => ({key}));
 const plan = allocateStrategySlots(ranked, [
   {key:'NSE:SINGLE', issuer:'SINGLE', matches:{swing:100}},
   {key:'NSE:DUAL', issuer:'DUPLICATE', matches:{swing:90}},
   {key:'BSE:DUAL', issuer:'DUPLICATE', matches:{'trend-pullback':60}},
   {key:'NSE:OVERFLOW', issuer:'OVERFLOW', matches:{swing:86}},
 ], defaultStrategyAllocation, 7);
 assert.deepEqual(Object.values(plan.quotas), [1,2,2,2]);
 assert.deepEqual([...plan.selected], ['SINGLE','DUPLICATE','OVERFLOW','OTHER']);
 assert.deepEqual([...plan.redistributed], ['OVERFLOW','OTHER']);
 assert.equal(plan.redistributedFilled.swing, 1);
 assert.equal(plan.filled.swing, 1);
 assert.equal(plan.vacantSlots, 5);
 assert.equal(plan.listingTags.get('NSE:DUAL'), 'trend-pullback');
 assert.equal(plan.listingTags.get('BSE:DUAL'), 'trend-pullback');
 assert.equal(plan.unmappedCount, 1);
 const current = [{setup:undefined,amount:500}, {setup:'swing',amount:600}];
 const selected = strategyExposure(current, [{setup:undefined,amount:-500}, {setup:'swing',amount:200}]);
 assert.equal(selected.get(undefined), 0);
 assert.equal(selected.get('swing'), 800);
});

test('Both markets redistribute unused slots by remaining global score rank, including mapped overflow', () => {
 const setup = {swing:20, 'trend-pullback':20, 'tight-base':40, 'base-reclaim':20};
 const rows = [
   {symbol:'SWING1', score:90, matches:{swing:80}},
   {symbol:'OVERFLOW', score:85, matches:{swing:80}},
   {symbol:'TREND1', score:80, matches:{'trend-pullback':80}},
   {symbol:'UNMAPPED', score:75},
   {symbol:'LOWER', score:70, matches:{swing:90}},
   {symbol:'UNMAPPED2', score:65},
   {symbol:'BASE1', score:20, matches:{'base-reclaim':80}},
   {symbol:'ZERO', score:0, matches:{'tight-base':80}},
 ];
 const p = {...math.defaultDisplayParameters(),maximumStocks:5,normalised:95};
 const us = math.allocateUsWorkflowBasket(rows.map(r=>({...r,key:'NYSE:'+r.symbol,currentValue:0})),p,100000,0,setup);
 assert.deepEqual([...us.strategies.redistributed], ['NYSE:OVERFLOW','NYSE:UNMAPPED']);
 assert.equal(us.strategies.unmappedCount,1);
 assert.equal(us.allocation.denominator,350);
 assert.equal(us.allocation.weights.get('NYSE:OVERFLOW'),85*.95/350);
 assert.equal(us.allocation.weights.has('NYSE:LOWER'),false);
 assert.equal(us.allocation.weights.has('NYSE:ZERO'),false);
 const indiaRows=rows.map((r,i)=>({...r,key:'NSE:'+r.symbol,isin:`INE${String(i+1).padStart(9,'0')}`,holding:0,price:100}));
 // The same high-scoring issuer listed on another venue must not consume two slots.
 indiaRows.push({...indiaRows[1],key:'BSE:OVERFLOW'});
 const india=math.allocateIndiaEquities(indiaRows,p,100000,undefined,setup);
 assert.equal(india.strategies.selected.size,5);
 assert.equal(india.denominator,350);
 assert.equal(india.strategies.listingTags.get('BSE:OVERFLOW'),'swing');
 assert.equal(india.venues.get('NSE:OVERFLOW').issuerWeight,us.allocation.weights.get('NYSE:OVERFLOW'));
 assert.equal(india.venues.get('BSE:OVERFLOW').issuerWeight,us.allocation.weights.get('NYSE:OVERFLOW'));
 assert.equal(india.venues.get('NSE:LOWER').weight,0);
 assert.match(strategyMath.strategySelectionReason(us.strategies,'NYSE:OVERFLOW'),/redistributed slot.*rank #1/);
 assert.match(strategyMath.strategySelectionReason(us.strategies,'NYSE:LOWER'),/rank #3 is outside the 2 redistributed slots/);
 assert.match(strategyMath.strategySelectionReason(us.strategies,'NYSE:SWING1'),/reserved Swing Scan slot/);
});

test('Both basket weight popups explain reserved, redistributed and excluded selection without fake arithmetic', async () => {
 const {renderToStaticMarkup} = require('react-dom/server');
 const setup = {swing:20, 'trend-pullback':20, 'tight-base':40, 'base-reclaim':20};
 const inputs = [
   ['SWING1',90,'Swing Scan'], ['OVERFLOW',85,'Swing Scan'], ['TREND1',80,'Trend & Pullback Scan'],
   ['UNMAPPED',75], ['LOWER',70,'Swing Scan'], ['UNMAPPED2',65], ['BASE1',20,'Base & Reclaim Scan'],
 ];
 for (const market of ['india','us']) {
   const h=hooks(), exchange=market==='india'?'NSE':'NYSE';
   const stocks=inputs.map(([symbol,score,screener],i)=>({
     symbol,exchange,score,currentValue:0,holdingQuantity:0,isin:`INE${String(i+1).padStart(9,'0')}`,
     ltp:100,upstoxLtp:100,upstoxSource:'Upstox fixture',upstoxAsOf:end,
     vendorLtp:100,vendorSource:'US vendor fixture',vendorAsOf:end,screeners:screener?[screener]:[],
   }));
   const finalRows=new Map(stocks.map(stock=>[`${exchange}:${stock.symbol}`,{symbol:stock.symbol,exchange,status:'Complete',final:stock.score,screeners:stock.screeners}]));
   const {useBasketDisplayCalculations}=load('../components/BasketDisplayCalculations.tsx',{
     ...h.bindings,...math,apiService:{getBasketScoreHistory:async ({symbols})=>({...history([]),market,symbols,basis:'workflow_final',workflow_finals:stocks.map(stock=>({sequence:1,symbol:stock.symbol,exchange,covered_at:end,score:stock.score}))})},
   });
   const render=()=>{h.start(); return useBasketDisplayCalculations(true,market,stocks,100000,end,market==='india'?'Zerodha':'IndMoney',
     {portfolioValue:0,availableMargin:100000},market==='india'?'issuer-v2':'listing-final',42,finalRows,undefined,undefined,setup);};
   let basket=render();
   basket.setParameters({...basket.parameters,maximumStocks:5,normalised:95});
   render(); h.flush(); await tick(); basket=render();
   assert.equal(basket.strategies.selected.size,5);
   assert.ok(basket.metrics(stocks[1]).target>0);
   assert.equal(basket.metrics(stocks[4]).target,0);
   for (const [index,expected] of [[0,/reserved Swing Scan slot/],[1,/redistributed slot.*rank #1/],[4,/rank #3 is outside the 2 redistributed slots/]]) {
     find(basket.cells(stocks[index]),n=>n.props?.['aria-label']===stocks[index].symbol+' Target Weight calculation').props.onClick();
     basket=render();
     const popup=basket.renderPopup();
     assert.match(popup.props.summary.notice,expected);
     const html=renderToStaticMarkup(popup.props.calculation || popup.props.children);
     assert.match(html,expected);
     if(index===4) {
       assert.match(html,/Target weight = <strong>0%<\/strong>/i);
       assert.doesNotMatch(html,/Proportional weight = 70 ÷/);
     } else {
       assert.match(html,/Proportional weight =/);
       assert.match(html,/350/);
     }
   }
 }
});

test('Zerodha issuer target, sizing and popup use the unshifted mean of saved workflow finals', async () => {
 const h = hooks();
 const stocks = [{symbol:'HAL', exchange:'NSE', score:-3, isin:'INE000000001', holdingQuantity:0},
                 {symbol:'BEL', exchange:'NSE', score:3, isin:'INE000000002', holdingQuantity:0}]
   .map(row => ({...row, ltp:10, currentValue:0, upstoxLtp:10, upstoxSource:'Upstox test', upstoxAsOf:end}));
 const finals = (symbol, scores) => scores.map((score, i) => ({sequence:i+1, symbol, exchange:'NSE', covered_at:end, score}));
 const data = {...history([observation(42,-3)]), symbols:['BEL','HAL'], basis:'workflow_final',
   workflow_finals:[...finals('HAL',[60,80]), ...finals('BEL',[30]), {...finals('HAL',[100])[0],exchange:'BSE'}]};
 let response = data;
 const component = load('../components/BasketDisplayCalculations.tsx', {...h.bindings,...math,apiService:{
   async getBasketScoreHistory(params) { assert.equal(params.basis, 'workflow_final'); return response; }
 }});
 function render() {
   h.start(); return component.useBasketDisplayCalculations(true,'india',stocks,10000,end,'Zerodha',{availableMargin:10000},'issuer-v2');
 }
 let state = render();
 state.setParameters({...state.parameters, normalised:100, cash:0});
 state = render(); h.flush(); await tick(); state = render();
 assert.equal(state.metrics(stocks[0]).mean.score,70);
 assert.equal(state.metrics(stocks[0]).target,0.7);
 assert.equal(state.metrics(stocks[1]).target,0.3);
 assert.ok(state.metrics(stocks[0]).actionSizing.stocks > 680 && state.metrics(stocks[0]).actionSizing.stocks < 700);
 find(state.cells(stocks[0]), n=>n.props?.['aria-label']==='HAL Target Weight calculation').props.onClick();
 state=render();
 assert.deepEqual(state.renderPopup().props.summary.metrics[0],{label:'5-day mean of Workflow final score (/100)',value:'70'});
 const {renderToStaticMarkup} = require('react-dom/server');
 const allocationHtml = renderToStaticMarkup(state.renderPopup().props.calculation);
 assert.match(allocationHtml,/#1 · 60/); assert.match(allocationHtml,/#2 · 80/);
 assert.match(allocationHtml,/70 ÷ 100/);
 assert.match(allocationHtml,/Last selected/);
 find(state.cells(stocks[0]), n=>n.props?.['aria-label']==='HAL Historical Weighted Score calculation').props.onClick();
 const meanHtml = renderToStaticMarkup(render().renderPopup().props.children[0].props.calculation);
 assert.match(meanHtml,/60 \+ 80/); assert.match(meanHtml,/140 ÷ 2/);
 assert.equal((meanHtml.match(/No saved score/g)??[]).length,4);
 state.setParameters({...state.parameters, maximumStocks:1});
 state=render();
 find(state.cells(stocks[1]), n=>n.props?.['aria-label']==='BEL Target Weight calculation').props.onClick();
 const excludedHtml = renderToStaticMarkup(render().renderPopup().props.calculation);
 assert.match(excludedHtml,/#2<\/td><td>30/); assert.match(excludedHtml,/#1<\/td><td>70/);
 assert.match(excludedHtml,/outside the top 1/);
 response = {...data, workflow_finals:[]};
 state.retry(); state=render(); h.flush(); await tick(); state=render();
 assert.equal(state.metrics(stocks[0]).target,null);
 assert.equal(math.workflowFinalMean({...data,truncated:true},'HAL','NSE').score,null);
 assert.equal(math.workflowFinalMean({...data,workflow_finals:finals('HAL',[0])},'HAL','NSE').score,0);
});

test('Pairwise saved output keeps assignment identities, evidence order, unknowns and unparsed text', () => {
  const {parsePairwiseOutput} = load('../components/shared/StandardLlmOutputRenderer.tsx');
  const prompt = JSON.stringify({assigned_pairs:[{n:1,pair_id:'BSE:A~NSE:B',listings:['NSE:B','BSE:A']}]});
  const parsed = parsePairwiseOutput([
    JSON.stringify([1,'BSE:A','Stronger close',['1'],['2']]),
    JSON.stringify([2,'UNKNOWN','Missing evidence',['1'],[]]),
    JSON.stringify({pair_id:'NSE:C~NSE:D',result:'TIE',rationale:'Equal',evidence:{'NSE:C':['3'],'NSE:D':['4']}}),
    'incomplete record',
  ].join('\n'), prompt);
  assert.deepEqual(parsed.rows[0],['1','BSE:A','NSE:B','BSE:A','Stronger close','1','2']);
  assert.deepEqual(parsed.rows[1],['2','—','—','UNKNOWN','Missing evidence','1','']);
  assert.deepEqual(parsed.rows[2],['—','NSE:C','NSE:D','TIE','Equal','3','4']);
  assert.equal(parsed.outro,'incomplete record');
  assert.equal(parsePairwiseOutput('| Pair | Winner | Reason |', prompt),null);
});

test('Pairwise compact records preserve displayed side order and decode reason codes', () => {
  const {parsePairwiseOutput} = load('../components/shared/StandardLlmOutputRenderer.tsx');
  const prompt = '[PAIR_RECORDS_V3]\n'+JSON.stringify({
    listings:[['NASDAQ:A',[],[]], ['NYSE:B',[],[]]], pairs:[[2,1],[1,2]],
  });
  const parsed = parsePairwiseOutput([
    JSON.stringify([1,'B','R',1,2]),
    JSON.stringify([2,'U','X',null,null]),
    'truncated response',
  ].join('\n'), prompt);
  assert.deepEqual(parsed.rows, [
    ['1','NYSE:B','NASDAQ:A','NASDAQ:A','Relative strength','1','2'],
    ['2','NASDAQ:A','NYSE:B','UNKNOWN','Insufficient evidence','',''],
  ]);
  assert.equal(parsed.outro,'truncated response');
});

test('whole-share funding uses the reserve and costs across the 20-stock Zerodha example', () => {
  const data = [
    ['BSE:HAL',4.84,5,5074], ['BSE:ICICIBANK',4.44,34,1595], ['NSE:BEL',4.94,36,411.45],
    ['NSE:BSE',4.29,4,3945], ['BSE:SUNPHARMA',4.69,8,1900.95], ['NSE:ANGELONE',5.92,0,376],
    ['NSE:POLICYBZR',5.92,0,1186.5], ['NSE:PERSISTENT',5.15,0,6320], ['NSE:ASTRAMICRO',5.18,0,1666.9],
    ['NSE:DIVISLAB',5.55,0,11560], ['NSE:TRENT',5.39,0,3273], ['NSE:SHARDACROP',5,0,683.05],
    ['NSE:COFORGE',4.62,0,2071], ['NSE:ETERNAL',4.59,0,363], ['NSE:SOLARINDS',4.54,0,19450],
    ['NSE:HDFCBANK',4.03,0,857.25], ['NSE:AXISBANK',3.9,0,1380.1], ['NSE:LATENTVIEW',3.78,0,195.45],
    ['NSE:DIXON',4.13,0,13138], ['NSE:MEDPLUS',4.1,0,613.4], ['NSE:CGPOWER',0,13,793],
    ['NSE:ONGC',0,44,224.31], ['NSE:OIL',0,19,433.45],
  ];
  const rows = data.map(([key,score,holding,price], i) => ({key,score,holding,price,isin:'IN'+String(i).padStart(10,'0')}));
  const result = math.allocateIndiaEquities(rows, math.defaultDisplayParameters(), 418132.19, 264318.20);
  assert.equal(result.venues.get('NSE:SOLARINDS').shares, 1);
  assert.equal(result.cashPlan.cash, 21813.09);
  assert.equal(result.cashPlan.fees, 517.10);
  const { components, rounding, buyTurnover, sellTurnover, saleListings } = result.cashPlan.feeBreakdown;
  assert.equal(Object.values(components).reduce((sum,value) => sum+value, 0) + rounding, 51_710);
  assert.equal(components.dp, 1534 * saleListings);
  const gross = rows.reduce((sum,r) => sum+(result.venues.get(r.key).shares-r.holding)*r.price, 0);
  assert.equal(buyTurnover - sellTurnover, Math.round(gross*100));
  assert.equal(Math.round((264318.20-gross-result.cashPlan.fees)*100), Math.round(result.cashPlan.cash*100));
  assert.ok(rows.every(r => result.venues.get(r.key).shares*r.price <= 418132.19*0.095));
});

test('an unscored or unpriced stock cannot fund or suppress another issuer', () => {
  const p=math.defaultDisplayParameters();
  const active={key:'NSE:A',isin:'IN0000000001',holding:0,price:75,score:70};
  const base=math.allocateIndiaEquities([active],p,10000,5000);
  const excluded=[
    {key:'NSE:MDL',isin:null,holding:0,price:null,score:null},
    {key:'NSE:B',isin:'IN0000000002',holding:8,price:100,score:null},
    {key:'NSE:C',isin:'IN0000000003',holding:2,price:null,score:99},
  ];
  const mixed=math.allocateIndiaEquities([active,...excluded],p,10000,5000);
  assert.deepEqual(mixed.cashPlan,base.cashPlan);
  assert.ok(mixed.cashPlan.quantities.get('NSE:A')>0);
  for(const row of excluded) assert.equal(mixed.cashPlan.quantities.has(row.key),false);
});

test('funding respects issuer caps and fails closed when fees make the cash floor impossible', () => {
  const r = {key:'NSE:A', issuer:'A', price:10000, shares:0, budget:9900, holding:0};
  const capped = cashMath.planZerodhaCash([r], 100000, 100000, 5, 9.5);
  assert.equal(capped.quantities.get(r.key), 0);
  assert.match(capped.reason, /could not reach/);
  assert.equal(cashMath.planZerodhaCash([{...r,holding:1, budget:0}], 100000, 90000, 100, 0), null);
  assert.equal(cashMath.planZerodhaCash([r,r], 100000, 100000, 5, 10), null);
});

test('Zerodha selection cannot count an unavailable sell or spend the reserve on delivery charges',()=>{
 const sell={id:'sell',side:'SELL',exchange:'BSE',amount:5000};
 const buy1={id:'first-buy',side:'BUY',exchange:'NSE',amount:4000};
 const buy2={id:'second-buy',side:'BUY',exchange:'NSE',amount:500};
 const buy3={id:'third-buy',side:'BUY',exchange:'NSE',amount:100};
 const fit=cashMath.fundedZerodhaSelection;
 assert.deepEqual(fit([sell,buy1,buy2,buy3],500,20000,5),['sell','first-buy','third-buy']);
 assert.deepEqual(fit([buy1,buy2,buy3],500,20000,5),[]);
 assert.deepEqual(fit([sell,buy1,buy2,buy3],null,20000,5),['sell']);
 assert.deepEqual(fit([buy1],5000,20000,5),[],'the buy would breach the floor after fees');
});

test('Basket defaults fund only trades aligned with the saved complete score action', () => {
  const source = readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx', import.meta.url), 'utf8');
  const logic = source.slice(source.indexOf('  const finalRows = scoreRevision?.finalRows;'), source.indexOf('  const selectionEdited = useRef(false);'));
  const choose = new Function('scoreRevision', 'selectableRows', 'fundSelection', 'stockIdentity', 'draftDirection', 'restrictDefaults', 'usBasket', 'draftGroups',
    'fundedIndMoneySelection', 'availableMargin', 'portfolioAssets', 'displayCalculations',
    'const isZerodhaPreview = !usBasket, savedSwingRun = undefined, pilot = { restrictDefaults };\n' + logic + '\nreturn JSON.parse(defaultIds);');
  const orders = [
    { id: 'hold', symbol: 'HOLD', exchange: 'NSE', side: 'SELL', amount: 5000 },
    { id: 'add', symbol: 'ADD', exchange: 'NSE', side: 'SELL', amount: 5000 },
    { id: 'provisional', symbol: 'PROVISIONAL', exchange: 'NSE', side: 'SELL', amount: 5000 },
    { id: 'trim', symbol: 'TRIM', exchange: 'NSE', side: 'SELL', amount: 3000 },
    { id: 'buy', symbol: 'BUY', exchange: 'NSE', side: 'BUY', amount: 2500 },
  ];
  const finalRows = new Map([
    ['NSE:HOLD', { status: 'Complete', action: 'Hold' }],
    ['NSE:ADD', { status: 'Complete', action: 'Add more' }],
    ['NSE:PROVISIONAL', { status: 'Provisional', action: 'Sell All' }],
    ['NSE:TRIM', { status: 'Complete', action: 'Trim' }],
    ['NSE:BUY', { status: 'Complete', action: 'Buy New' }],
  ]);
  const fundSelection = rows => cashMath.fundedZerodhaSelection(rows, 200, 10000, 5);
  const identity = (symbol, exchange) => exchange + ':' + symbol;
  const selections = (rows, usBasket = false, draftGroups = new Map(), margin = 200) =>
    choose({ finalRows }, rows, fundSelection, identity, draftMath.draftDirection, ids => ids, usBasket, draftGroups,
      submissionSafety.fundedIndMoneySelection, margin, { totalAssets: 10000 }, { parameters: { cash: 5 } });
  assert.deepEqual(selections(orders), ['trim', 'buy']);
  assert.deepEqual(selections(orders.filter(order => order.id !== 'trim')), []);
  assert.deepEqual(selections(orders, true, new Map([['trim', 'Trim'], ['buy', 'Buy New']])), ['trim', 'buy']);
  const differentSellAction = new Map([['trim', 'Sell All'], ['buy', 'Buy New']]);
  assert.deepEqual(selections(orders, true, differentSellAction), []);
  assert.deepEqual(selections(orders, true, differentSellAction, 3000), ['buy']);
});

test("Entry stays immediately before a reordered Current Weight column and spans inline details", () => {
  const { BasketColumnTable } = load('../components/BasketColumnPicker.tsx', {
    Children: React.Children, Fragment: React.Fragment, cloneElement: React.cloneElement,
    isValidElement: React.isValidElement, Menu: () => null,
  });
  const labels = ['Stock', 'Historical Weighted Score', 'Entry', 'Current Weight', 'Target Weight'];
  const tr = (...children) => React.createElement('tr', null, ...children);
  const tree = React.createElement('table', null,
    React.createElement('thead', null, tr(...labels.map(label => React.createElement('th', {key:label}, label)))),
    React.createElement('tbody', null, tr(...labels.map(label => React.createElement('td', {key:label}, label))),
      tr(React.createElement('td', {colSpan:24}, 'Expanded row'))));
  const rendered = BasketColumnTable({children:tree, hidden:['Target Weight'], onOpen(){},
    order:['Target Weight','Stock','Current Weight','Historical Weighted Score'],
    attached:[{before:'Current Weight',labels:['Entry']}]});
  const header = find(rendered, node => node.type === 'thead').props.children[0].props.children;
  assert.deepEqual(header.filter(cell => !cell.props.hidden).map(cell => cell.props['data-basket-column']),
    ['Stock','Entry','Current Weight','Historical Weighted Score', undefined]);
  assert.equal(find(rendered, node => node.props?.children === 'Expanded row').props.colSpan, 5);
});

test('Entry uses only current exact-venue quotes, pinned bars and independent exit evidence', () => {
  const {getBasketEntryReview} = load('../lib/ogBasketEntry.ts', math);
  const now = Date.parse('2026-12-11T16:45:00Z'), venue = 'NYSE:USFIX';
  const evidence = {
    listing: venue, research_listing: venue, decision_at: '2026-12-10T21:00:00Z',
    known_at: '2026-12-11T13:00:00Z', source: 'Pinned archive fixture',
    close: 109, prior_high: 110, prior_low: 90, atr14: 8, rsi14: 58, sma20: 104,
    sma50: 95, prior_sma20: 102, exit_status: 'Chart exit supported', exit_level: 90,
    exit_reason: 'Confirmed close through support.',
  };
  const market = {side:'BUY', venue, now, marketOpen:true, checking:false, evidence,
    quote:{asOf:'2026-12-11T16:44:00Z', eligible:true, source:'Alpaca IEX fixture', price:96}};
  assert.equal(getBasketEntryReview(market).status, 'market-now');
  for(const [change, code] of [
    [{marketOpen:false}, 'market-closed'],
    [{evidence:{...evidence, research_listing:'NASDAQ:USFIX'}}, 'different-venue'],
    [{quote:{...market.quote, asOf:'2026-12-11T16:43:00Z'}}, 'quote-unverified'],
    [{evidence:{...evidence, atr14:null}}, 'incomplete-chart'],
    [{evidence:{...evidence, known_at:'2026-12-11T17:00:00Z'}}, 'incomplete-chart'],
    [{evidence:{...evidence, rsi14:70}}, 'extended'],
    [{quote:{...market.quote, price:107}}, 'near-resistance'],
    [{quote:{...market.quote, price:110}}, 'breakout-unconfirmed'],
    [{quote:{...market.quote, price:105}}, 'price-above-cap'],
    [{quote:{...market.quote, price:94}, selectedSetup:'trend-pullback'}, 'pullback-unconfirmed'],
  ]) assert.equal(getBasketEntryReview({...market, ...change}).reasonCode, code);
  const limit = getBasketEntryReview({...market, quote:{...market.quote, price:98}});
  assert.equal(limit.status, 'limit-now');
  assert.equal(limit.maxPrice, 98.88);
  assert.equal(getBasketEntryReview({...market, draftMode:'limit', draftLimit:109}).reasonCode, 'draft-above-cap');
  const exit = getBasketEntryReview({...market, side:'SELL', marketOpen:false});
  assert.equal(exit.status, 'exit');
  assert.equal(exit.label, 'Existing holding');
  assert.equal(exit.reason, evidence.exit_reason);
});

test('shared profile defaults once, autosaves tab changes and manages a named package', async () => {
  const h=hooks(), calls=[];
  const base="Moderately aggressive / 3–6 months", other="Moderately aggressive / 1–3 months";
  const weights={rebalance:45,technical:20,threats:20,pairwise:5,bottom:10};
  const board={version:8,enabled:Object.keys(weights),weights,investor_presets:{[base]:weights,[other]:{...weights,rebalance:35,technical:30}}};
  const component=load('../components/scorecards/InvestorProfile.tsx',{...h.bindings,Button:"button",cardLabel:(_,id)=>id}).InvestorProfile;
  const props={board,finalId:11,onPending(){},async onApply(values,version,name,edit){
    calls.push({name,edit,version});board.version++;board.investor_profile=name;props.saved=name;
    board.saved_profiles??={};
    if(edit?.original)delete board.saved_profiles["Custom / "+edit.original];
    if(edit && edit.operation!=="delete")board.saved_profiles[name]=values;
  }};
  const render=(collapsible=false)=>{h.start();const tree=component({...props,collapsible});h.flush();return tree;};
  const button=label=>find(render(),n=>n.type==='button' && n.props.children===label);
  render();await tick();
  assert.equal(calls[0].name,base);
  button("1–3 months").props.onClick();await tick();assert.equal(calls.at(-1).name,other);
  button("Custom").props.onClick();
  const rename=value=>find(render(),n=>n.type==="input" && n.props.maxLength===80).props.onChange({target:{value}});
  rename("My mix");await button("Save package").props.onClick();
  assert.equal(button("My mix").props["aria-pressed"],true);
  button("Rename / edit").props.onClick();rename("New mix");await button("Save package").props.onClick();
  assert.equal(button("My mix"),null);assert.ok(button("New mix"));
  button("Delete").props.onClick();await button("Confirm delete").props.onClick();
  assert.equal(button("New mix"),null);assert.equal(calls.at(-1).name,base);
  const collapsed = require('react-dom/server').renderToStaticMarkup(render(true));
  assert.match(collapsed, /^<details class="[^"]*"><summary[^>]+>Strategy Risk &amp; Horizon<\/summary>/);
  assert.match(collapsed, /Holding horizon/);
});

test('HAL and ICICIBANK use one NSE score and preserve BSE holding routes',()=>{
  for(const [symbol,isin] of [["HAL","INE066F01020"],["ICICIBANK","INE090A01021"]]){
    const nse="NSE:"+symbol,bse="BSE:"+symbol;
    const row={listing:nse,symbol,exchange:"NSE",final:76,screeners:["Swing Scan"]};
    const final={rows:[row,{...row,listing:bse,exchange:"BSE",final:64}],dual_venues:{[nse]:{isin,listings:[nse,bse]}}};
    const [r]=scorecardBasket.routeIndiaFinal(final,[{exchange:"BSE",tradingsymbol:symbol,isin,quantity:5,t1_quantity:0}]).rows;
    assert.deepEqual([r.research_listing,r.listing,r.final],[nse,bse,76]);
    assert.equal(scorecardBasket.routeIndiaFinal(final,[]).rows.length,1);
    assert.equal(final.rows.length,2);
  }
});

test('candidate sizing is blocked when dual-listing broker routing differs from the saved quote',()=>{
  const listing = 'NSE:HAL', alternate = 'BSE:HAL', isin = 'INE066F01020';
  const final = { rows:[{listing,symbol:'HAL',exchange:'NSE',final:76,trade_eligible:true,suggested_units:2,
    sizing_plan:{version:1,currency:'INR',price_listing:listing,gross_amount:8000}}],
    dual_venues:{[listing]:{isin,listings:[listing,alternate]}} };
  const nse = scorecardBasket.routeIndiaFinal(final,[]).rows[0];
  assert.deepEqual([nse.listing,nse.trade_eligible,nse.suggested_units],[listing,true,2]);
  const bse = scorecardBasket.routeIndiaFinal(final,[{exchange:'BSE',tradingsymbol:'HAL',isin,quantity:5,t1_quantity:0}]).rows[0];
  assert.deepEqual([bse.listing,bse.final,bse.trade_eligible,bse.suggested_units],[alternate,76,false,null]);
  assert.match(bse.sizing_reason,/another broker venue/);
});

test('candidate baskets use the saved native gross amount and leave a missing amount unknown',()=>{
  for (const [exchange, currency, units] of [['NSE','INR',2],['NASDAQ','USD',0.375]]) {
    const row = { stock:{exchange,symbol:'ABC',representative:{'Price Per Unit':999}}, detail:{} };
    const final = { source_runs:{}, rows:[{listing:exchange+':ABC',status:'Complete',signed:2,settled:10,price:777,
      trade_eligible:true,action:'Trim',suggested_units:units,sizing_plan:{version:1,currency,price:100,gross_amount:units*100}}] };
    const [priced] = scorecardBasket.bindIndependentBasket([row], final, {}).rows;
    assert.equal(priced.formulaEstimate.amount, units*100);
    assert.equal(priced.detail.calculatedUnitsChange, -units);
    final.rows[0].sizing_plan.gross_amount = null;
    const [missing] = scorecardBasket.bindIndependentBasket([row], final, {}).rows;
    assert.equal(missing.formulaEstimate.amount, null);
  }
});

test('Zerodha includes provisional saved listings for funding without requiring a model-based order',()=>{
 const base={listing:'NSE:OIL',symbol:'OIL',exchange:'NSE',name:'Oil',status:'Provisional',final:30.71,units:19,value:8235.55,
   scores:{},trade_eligible:false,sizing_reason:'Incomplete positive-weight scores'};
 const rows=[base,{...base,listing:'NSE:BUY',symbol:'BUY',units:0,sizing_reason:'Incomplete core scorecard evidence'},
   {...base,listing:'NSE:MISS',symbol:'MISS',final:null,status:'Unassessed'},
   {...base,listing:'NSE:ALIAS',symbol:'ALIAS',sizing_reason:'Technical alias already represented by NSE:OIL'}];
 const included=scorecardBasket.includeFinalListings([],{rows});
 assert.deepEqual(included.map(s=>s.symbol),['OIL','BUY']);
 assert.equal(included[0].positionContext.currentUnits,19);
 assert.equal(included[1].totalSuggestions,0);
 assert.deepEqual(scorecardBasket.includeFinalListings(included,{rows}),included);
 assert.equal(scorecardBasket.usableIndiaBasketScore({...base,final:0}),true);
 assert.equal(scorecardBasket.usableIndiaBasketScore({...base,sizing_reason:'Reversal entry needs a qualified support setup and breakout'}),false);
});

test('dashboard uses the saved stock cap, basket ranks and order amounts, including previously unheld listings', async () => {
  for (const market of ['india', 'us']) {
    const h = hooks(), updates = [];
    const india = market === 'india', count = india ? 22 : 2;
    const rows = Array.from({length:count}, (_, i) => {
      const symbol = india ? ['CGPOWER','ONGC'][i] ?? 'STOCK'+i : 'US'+i;
      return {listing:(india?'NSE:':'NASDAQ:')+symbol, symbol, exchange:india?'NSE':'NASDAQ',
        status:'Provisional', sizing_reason:'Incomplete positive-weight scores', final:45+i,
        signed:1, action:'Hold', units:1, settled:!india && i === count-1 ? 0 : 1, value:1000};
    });
    const holdings = rows.map((r,i)=>({tradingsymbol:r.symbol,symbol:r.symbol,exchange:r.exchange,
      isin:'IN'+String(i).padStart(10,'0'),quantity:1,t1_quantity:0,last_price:1000,
      current_value:100,invested_value:100})).filter((_, i) => i !== count - 1);
    const quoteRows = rows.map((r,i)=>({
      instrument:r.listing,isin:'IN'+String(i).padStart(10,'0'),price:1000,as_of:end,source:'Upstox quote',
    }));
    const margin = india ? 79000 : 900;
    const snapshot = {captured_at:end,holdings_count:holdings.length,holdings,available_margin:margin,
      holdings_market_value:21000,parse_status:'parsed',reported_holdings_count:holdings.length,wallet_balance:margin};
    const final={id:india ? 7 : null,updated_at:end,sequence:7,revision_id:10,source_runs:{rebalance:10},rows};
    const data = {...history([]), market, symbols:rows.map(r=>r.symbol).sort(),
      basis:'workflow_final',workflow_finals:india ? rows.map(r=>({
        sequence:7,symbol:r.symbol,exchange:r.exchange,covered_at:end,score:r.final,
      })) : [],
    };
    const shared=load('../components/BasketDisplayCalculations.tsx',{
      ...h.bindings,...math,apiService:{getBasketScoreHistory:async()=>data},
    });
    const parameterMath=load('../lib/portfolioParameters.ts');
    const app=load('../app/console/dashboard/distributions/ActionAllocation.tsx',{
      ...h.bindings,...math,...parameterMath,...draftMath,...dateMath,...load('../lib/actionColorScheme.ts'),
      useMaximumStocksPreference:()=>[20],
      useBasketDisplayCalculations:shared.useBasketDisplayCalculations,
      useBasketDisplayQuotes:()=>({loading:false,quotes:india?[]:quoteRows.map(quote=>({
        ...quote,price:100,source:'US vendor Alpaca',
      })),upstoxQuotes:india?quoteRows:[]}),
      resolveUsIdentity:()=>({holdingSafe:true,listing:{security_id:'verified'},issue:null}),
    });
    const props={market,snapshotAt:end,onChange:r=>updates.push(r),
      source:{final,snapshot,listings:[]}};
    for(let i=0;i<4;i++){h.start();app.CalculatedAllocation(props);h.flush();await tick();}
    const result=updates.at(-1);
    assert.equal(result.loading,false);
    const byListing=new Map(result.rows.map(row=>[row.listing,row]));
    if(india){
      assert.equal(byListing.get('NSE:CGPOWER').action,'Sell All');
      assert.equal(byListing.get('NSE:ONGC').action,'Sell All');
      assert.equal(result.rows.filter(row=>row.action==='Sell All').length,2);
      assert.equal(byListing.get('NSE:STOCK21').action,'Buy New');
      assert.ok(byListing.get('NSE:STOCK21').amount>0);
    } else {
      assert.equal(byListing.get('NASDAQ:US0').action,'Trim');
      assert.ok(Math.abs(byListing.get('NASDAQ:US0').amount-5)<1e-10);
      assert.equal(byListing.get('NASDAQ:US1').action,'Buy New');
      assert.equal(byListing.get('NASDAQ:US1').amount,95);
    }
  }
});

test('US dashboard follows the newest workflow preview and refreshes even with the same portfolio capture', async () => {
  const h = hooks();
  const reads = [];
  let sequence = 135;
  const pinned = {...history([]),captured_at:'2026-10-27T12:00:00Z'};
  const app = load('../app/console/dashboard/distributions/ActionAllocation.tsx',{
    ...h.bindings, ...dateMath,
    scorecardApi:()=>({
      usBasket:async seq=>{reads.push(['basket',seq]);return {id:null,sequence:seq,snapshot_id:16,snapshot_at:pinned.captured_at,rows:[]};},
      latestFinal:()=>{throw Error('Published fallback should be skipped when a preview is available.');},
    }),
    apiService:{
      getAutoRebalanceHistory:async()=>({items:[{sequence}]}),
      indmoneyVerifiedListings:async()=>({listings:[]}),
      indmoneyUsPortfolioSnapshot:async id=>{reads.push(['snapshot',id]);return pinned;},
    },
  });
  const props={market:'us',snapshotAt:end,onChange:()=>{}};
  const render=()=>{h.start();const element=app.default(props);h.flush();return element;};
  assert.equal(render(),null);
  await tick();
  assert.equal(render().props.source.snapshot,pinned);
  assert.equal(render().props.source.final.sequence,135);
  sequence=136;
  assert.equal(h.fireTimer(),60_000);
  await tick();
  assert.equal(render().props.source.final.sequence,136);
  assert.deepEqual(reads,[['basket',135],['snapshot',16],['basket',136],['snapshot',16]]);
  h.unmount();
});

test('basket chart retains zero-share trims, preview counts and estimated gross trade values', () => {
  const {orderBasketSlices}=load('../app/console/dashboard/distributions/model.ts');
  const row=(listing,action,units,amount)=>({
    listing,orderListing:listing,symbol:listing.split(':')[1],action,units,amount,score:50,revision:7,
  });
  const noTrade={...row('NSE:ABC','Trim',0,0),orderListing:'BSE:ABC'};
  const sizing=math.basketActionSizing({targetShares:2,holdingQuantity:2,totalAssets:10000,
    currentWeight:0.025,targetWeight:0.022,upstoxLtp:125});
  assert.equal(sizing.stocks,0);
  assert.match(sizing.reason,/whole-share target matches the current holding/);
  const india={market:'india',at:end,rows:[
    noTrade,row('NSE:EXIT','Sell All',5,625),row('NSE:ADD','Add more',2,250),
    ...Array.from({length:3},(_,i)=>row('NSE:NEW'+i,'Buy New',5,1000)),
  ]};
  const us={market:'us',at:end,rows:[row('NASDAQ:US','Buy New',0.2,10)]};
  const slices=orderBasketSlices([india,us],'combined',93);
  const buy=slices.find(v=>v.label==='Buy New');
  assert.equal(buy.items.length,4);
  assert.equal(buy.amount,3930);
  const trim=slices.find(v=>v.label==='Trim');
  assert.equal(trim.amount,0);
  assert.equal(trim.amountUnavailable,false);
  assert.equal(trim.items.length,1);
  assert.equal(trim.items[0].holding.signal.status,'Order via BSE · No trade');
  assert.equal(slices.find(v=>v.label==='Sell All').amount,625);
  assert.equal(slices.find(v=>v.label==='Add more').amount,250);
  assert.equal(orderBasketSlices([us],'us',null).find(v=>v.label==='Buy New').amount,10);
  assert.equal(orderBasketSlices([india,us],'combined',null).find(v=>v.label==='Buy New').amountUnavailable,true);
});

test('action charts display INR lakhs or native USD with two decimals', () => {
  const model = load('../app/console/dashboard/distributions/model.ts');
  const { AllocationChart } = load('../app/console/dashboard/distributions/AllocationChart.tsx', {
    ...model, dashboardMoney: model.money, useState: React.useState, dynamic: () => () => null, s: {},
  });
  const { renderToStaticMarkup } = require('react-dom/server');
  const cases = [
    { scope: 'combined', basket: true, amount: 345678.25, formatted: '₹3.46L', zero: '₹0.00L', unit: '₹ Lacs' },
    { scope: 'india', basket: true, amount: 12567.83, formatted: '₹0.13L', zero: '₹0.00L', unit: '₹ Lacs' },
    { scope: 'india', basket: false, amount: 100000, formatted: '₹1.00L', zero: '₹0.00L', unit: '₹ Lacs' },
    { scope: 'us', basket: true, amount: 1234.5, formatted: '$1,234.50', zero: '$0.00', unit: 'USD' },
  ];
  for (const { scope, basket, amount, formatted, zero, unit } of cases) {
    const render = visible => renderToStaticMarkup(React.createElement(AllocationChart, {
      title: model.marketNames[scope], scope, basket, family: 'action', style: 'Doughnuts',
      basis: 'value', cash: false, visible, dates: '', slices: [
        { label: 'Sell All', color: 'red', amount, items: [] },
        { label: 'Trim', color: 'orange', amount: 0, items: [] },
      ],
    }));
    const markup = render(true);
    assert.ok(markup.includes(`<th>${unit}</th>`));
    assert.ok(markup.includes(`${formatted}<small>Total</small>`));
    assert.ok(markup.includes(`<td>${formatted}</td><td>100.00%</td>`));
    assert.ok(markup.includes(`<td>${zero}</td><td>0.00%</td>`));
    assert.ok(!render(false).includes(formatted));
  }
});

test('malformed legacy INDmoney holdings return unavailable without crashing the basket', () => {
  const snapshot={parse_status:'parsed',captured_at:end,holdings_count:1,reported_holdings_count:1,
    holdings:[{quantity:2,current_value:100,invested_value:80}]};
  assert.equal(math.indmoneyHolding(snapshot,'ABC','NASDAQ',[{symbol:'ABC',exchange:'NASDAQ'}]),null);
  assert.equal(math.indmoneyHolding({...snapshot,holdings:[{symbol:'ABC',quantity:2,current_value:100,invested_value:80}]},
    'ABC','NASDAQ',[{exchange:'NASDAQ'}]),null);
});


test("Kite holding reader rejects a US snapshot passed through shared basket rendering", () => {
  const snapshot = {captured_at:end,holdings_count:1,
    holdings:[{symbol:"ABC",quantity:2,current_value:100,invested_value:80}]};
  assert.equal(math.kiteHoldingQuantity(snapshot,"ABC","NASDAQ"),null);
});

test('dashboard snapshot guard compares naive UTC and Z API timestamps as the same instant', async () => {
  for (const expected of ['2026-10-28T12:00:00', '2026-10-28T12:00:01']) {
    const h=hooks(), updates=[];
    const component=load('../app/console/dashboard/distributions/ActionAllocation.tsx',{
      ...h.bindings,parseApiTimestamp:dateMath.parseApiTimestamp,
      routeIndiaFinal:scorecardBasket.routeIndiaFinal,
      scorecardApi:()=>({latestFinal:async()=>({id:1,rows:[],source_runs:{}})}),
      apiService:{zerodhaPortfolioOverview:async()=>({latest:{captured_at:end,holdings:[]}})},
    });
    const props={market:'india',snapshotAt:expected,onChange:r=>updates.push(r)};
    h.start();component.default(props);h.flush();await tick();
    h.start();const view=component.default(props);
    if(expected.endsWith('00'))assert.ok(view?.props.source,'Same UTC snapshot must load its allocation source');
    else assert.match(updates.at(-1).error,/snapshot changed/);
  }
});


test("buy history coverage separates missing executions, reconciliation and unavailable scores", () => {
 const mk = (symbol, quantity=1) => ({listing:{symbol,exchange:'NYSE'},quantity,averagePrice:10,lastPrice:11,dayChange:0});
 const holdings = new Map([['NYSE:A',mk('A')],['NYSE:B',mk('B')],['NYSE:C',mk('C')],['NYSE:D',mk('D')]]);
 const buy = (symbol, price, purchase_score) => ({id:symbol, symbol, exchange:'NYSE',side:'BUY',trade_date:'2026-12-15',executed_at:'2026-12-15T18:59:00Z',quantity:1,price,purchase_score,purchase_score_count:purchase_score===null?0:1});
 const coverage=buyHistoryMath.buyHistoryCoverage(holdings,{'NYSE:A':[buy('A',10,60)],'NYSE:B':[],'NYSE:C':[buy('C',20,70)],'NYSE:D':[buy('D',10,null)]});
 assert.deepEqual(coverage,{total:4,reconciled:2,scored:1,missing:['NYSE:B'],unreconciled:['NYSE:C']});
});


test("anti-churning shield and decision remain visible under legacy hidden raw-trade preferences", () => {
  const { BasketColumnTable } = load('../components/BasketColumnPicker.tsx', {
    Children: React.Children, Fragment: React.Fragment, cloneElement: React.cloneElement,
    isValidElement: React.isValidElement, Menu: () => null,
  });
  const { churnColumns } = load('../components/BasketAntiChurning.tsx', {});
  for (const expanded of [false, true]) {
    const group = churnColumns(expanded);
    const labels = ['Stock', 'Action New', ...group.labels, 'Units'];
    const tr = (...children) => React.createElement('tr', null, ...children);
    const tree = React.createElement('table', null,
      React.createElement('thead', null, tr(...labels.map(label => React.createElement('th', {key:label}, label)))),
      React.createElement('tbody', null, tr(...labels.map(label => React.createElement('td', {key:label}, label))),
        tr(React.createElement('td', {colSpan:30}, 'Expanded row'))));
    const rendered = BasketColumnTable({children:tree, hidden:['Action New'], onOpen(){},
      order:['Stock','Action New','Units'], attached:[group]});
    const header = find(rendered, node => node.type === 'thead').props.children[0].props.children;
    assert.deepEqual(header.filter(cell => !cell.props.hidden).map(cell => cell.props['data-basket-column']),
      ['Stock', ...group.labels, 'Units', undefined]);
    assert.equal(find(rendered, node => node.props?.children === 'Expanded row').props.colSpan, group.labels.length + 3);
  }
});


test("broker-corroborated India delivery offsets retain raw executions and open purchase dates", () => {
 const fills = [
  ["10", "BUY", 42, 491.75, null], ["11", "SELL", 8, 492, null],
  ["15", "SELL", 8, 492, null], ["16", "BUY", 1, 496.70, 0],
  ["16", "SELL", 26, 495.10, 25], ["17", "BUY", 17, 489.80, null]
 ].map(([day, side, quantity, price, delivery_quantity], i) => ({
  id: String(i), symbol:"HEXT", exchange:"NSE", trade_date:"2026-12-"+day,
  executed_at:"2026-12-"+day+"T05:0"+i+":00Z", side, quantity, price, delivery_quantity
 }));
 const holding={listing:{symbol:"HEXT",exchange:"BSE"}, quantity:18, averagePrice:489.91,lastPrice:500,dayChange:0};
 const net=buyHistoryMath.basketBuyHistory(holding,null,fills);
 assert.equal(net.reconciled,true);
 assert.equal(net.deliveryNetted,true);
 assert.deepEqual(net.transactions.map(t=>[t.lots[0].fill.trade_date,t.metrics.quantity]),[["2026-12-17",17],["2026-12-10",1]]);
 assert.equal(buyHistoryMath.basketBuyHistory(holding,null,fills.map(f=>({...f,delivery_quantity:null}))).reconciled,false);
 assert.equal(buyHistoryMath.basketBuyHistory({...holding,listing:{symbol:"HEXT",exchange:"NYSE"}},null,fills).deliveryNetted,false);
});


test("expanded anti-churning fields distinguish entry blockers, FIFO expiry and final sizing reason", () => {
  const { churnColumns, churnCells } = load('../components/BasketAntiChurning.tsx', {
    Fragment: React.Fragment,
  });
  const row = {decision:"Hold", reason:"Guard decision permitted", checks:{},
    stage4_signal:"Add more", holding_quantity:"5", mature_fifo_quantity:"0", protected_fifo_quantity:"5",
    entry_blockers:[{code:"cash",reason:"Cash reserve"}], exit_blockers:[{code:"fifo",reason:"FIFO protected"}],
    fifo_lots:[{purchase_date:"2026-12-17",quantity:"5",completed_sessions:3,remaining_sessions:7,projected_expiry:null}],
    reentry_remaining_sessions:2, reentry_projected_expiry:"2026-12-24"};
  assert(!churnColumns(false).labels.includes("Entry Blockers"));
  for (const label of ["Entry Blockers","Exit Blockers","Mature / Protected FIFO","Protection Expiry / Recheck"]) {
    assert(churnColumns(true).labels.includes(label));
  }
  const cells = churnCells(true, row, false, .03, "Raw allocation does not agree");
  const value = label => find(cells, node => node.props?.["data-column-label"] === label)?.props.children;
  assert.match(JSON.stringify(value("Entry Blockers")), /Cash reserve/);
  assert.match(JSON.stringify(value("Exit Blockers")), /FIFO protected/);
  assert.match(JSON.stringify(value("Mature \/ Protected FIFO")), /0 mature \/ 5 protected shares/);
  assert.match(JSON.stringify(value("Protection Expiry \/ Recheck")), /7 sessions left · date unverified/);
  assert.match(JSON.stringify(value("Protection Expiry \/ Recheck")), /projected after close 2026-12-24/);
  assert.equal(value("Anti-Churning Reason"), "Raw allocation does not agree");
});

test("raw add blocked by Stage 4 never displays a sell-only FIFO protection reason", () => {
  const { directionalBlockerReason } = load('../components/BasketAntiChurning.tsx', {});
  const row = {decision:"Hold", reason:"FIFO purchase lot protected",
     entry_blockers:[{code:"stage4_entry",reason:"No eligible Stage 4 Add more signal"},
                     {code:"threat",reason:"Fresh complete threat verification required"}]};
  assert.equal(directionalBlockerReason(row, "Add more"), "No eligible Stage 4 Add more signal");
  assert.equal(directionalBlockerReason(row, "Add More"), "No eligible Stage 4 Add more signal");
  assert.equal(directionalBlockerReason(row, "Sell All"), undefined);
  assert.equal(directionalBlockerReason({...row,decision:"Manual Review"}, "Add more"), undefined);
  const cooldown = {...row,decision:"Watchlist",reason:"Recent sale — re-entry protection",
     entry_blockers:[...row.entry_blockers,{code:"reentry",reason:"Recent sale — re-entry protection"}]};
  assert.equal(directionalBlockerReason(cooldown, "Buy New"), cooldown.reason);
});
