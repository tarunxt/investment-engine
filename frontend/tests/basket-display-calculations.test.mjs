import { chartBindings } from "./fixtures/tradingview-bindings.mjs";
import { addRecoveredProtectionFixture, technicalProtectionFixture, protectionFixtureCards } from "./fixtures/technical-protection.mjs";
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
const { readTechnicalProtection, projectTechnicalProtection } = load('../lib/technicalProtection.ts');
const reviewDialogHooks=load('../hooks/useReviewDialog.ts',{useRef:initial=>({current:initial}),useEffect:()=>{},useCallback:fn=>fn});
const draftMath=load('../lib/basketEditableDraft.ts');
const cashMath = load('../lib/zerodhaCashAllocation.ts');
const strategyMath = load('../lib/basketStrategyAllocation.ts');
const parameterMath=load('../lib/portfolioParameters.ts');
Object.assign(sharedColumnBindings, cashMath, strategyMath, parameterMath);
const math=load('../lib/basketDisplayCalculations.ts');

function protectionReader(fixture) {
  const calls = [];
  const signal = new AbortController().signal;
  const api = {
    read: async (id, card, latest, requestSignal) => {
      assert.equal(id, fixture.pin.revisionId);
      assert.equal(card, undefined);
      assert.equal(latest, false);
      assert.equal(requestSignal, signal);
      calls.push(id);
      return fixture.detail;
    },
    result: async (id, review, requestSignal) => {
      assert.equal(review, false);
      assert.equal(requestSignal, signal);
      calls.push(id);
      if (!fixture.outputs[id]) throw new Error("Fixture read unavailable");
      return fixture.outputs[id];
    },
  };
  return { calls, read: () => readTechnicalProtection(api, fixture.market, fixture.pin, signal) };
}

for (const market of ["india", "us"]) {
  test(`technical protection reconciles every ${market} listing and each metric against its four saved attempts`, async () => {
    const fixture = technicalProtectionFixture(market);
    const before = structuredClone(fixture);
    const reader = protectionReader(fixture);
    const evidence = await reader.read();
    assert.deepEqual(reader.calls, [700, 701, 702, 703, 704]);
    const [complete, partial, empty] = fixture.listings.map(row => projectTechnicalProtection(evidence, market, row));
    for (const [projection, status, counts] of [
      [complete, "Verified", [4, 4, 4]], [partial, "Partial", [2, 3, 1]], [empty, "Unverified", [0, 0, 0]],
    ]) {
      assert.equal(projection.status, status);
      assert.deepEqual(Object.values(projection.averages).map(metric => metric.count), counts);
      assert.deepEqual(projection.sources.map(source => source.card), protectionFixtureCards);
    }
    assert.deepEqual(Object.values(complete.averages).map(metric => metric.display), ["100.0025", "121.00", "0.25"]);
    assert.deepEqual(Object.values(partial.averages).map(metric => metric.display), ["110.0025", "126.00", "0.30"]);
    assert.deepEqual(Object.values(empty.averages).map(metric => metric.display), [null, null, null]);
    assert.equal(complete.averages.atr14.terms[0], "0.1000000000000000000000000001");
    assert.deepEqual(complete.sources.map(source => source.proposal.support_date),
      ["2026-10-21", "2026-10-22", "2026-10-23", "2026-10-24"]);
    assert.match(partial.sources[1].exclusions.support, /prior support bar date/);
    assert.match(partial.sources[3].exclusions.atr14, /No confirmed setup/);
    assert.match(empty.sources[0].reason, /exact exchange and listing/);
    assert.match(empty.sources[1].reason, /input cutoff/);
    assert.match(empty.sources[2].reason, /identity/);
    assert.equal(empty.sources[3].reason, "60 verified adjusted completed sessions required");
    assert.deepEqual(fixture, before);
  });
}

test("technical protection refuses conflicting archives, currencies, bases and duplicate receipts", async () => {
  const fixture = technicalProtectionFixture("us");
  const receipt = id => fixture.outputs[id].technical_protection.rows[0];
  receipt(701).bar_revision = "other-capture";
  let evidence = await protectionReader(fixture).read();
  let projection = projectTechnicalProtection(evidence, "us", fixture.listings[0]);
  assert.deepEqual(Object.values(projection.averages).map(metric => metric.count), [0, 0, 0]);
  assert.ok(projection.sources.every(source => /Conflicting completed-bar revisions/.test(source.reason)));
  receipt(701).bar_revision = receipt(702).bar_revision;
  receipt(702).currency = "INR";
  receipt(703).basis = "nasdaq-continuous";
  fixture.outputs[704].technical_protection.rows.push({ ...receipt(704) });
  evidence = await protectionReader(fixture).read();
  projection = projectTechnicalProtection(evidence, "us", fixture.listings[0]);
  assert.deepEqual(Object.values(projection.averages).map(metric => metric.count), [1, 1, 1]);
  assert.match(projection.sources[2].reason, /adjustment basis/);
  assert.match(projection.sources[3].reason, /Duplicate/);
});

test("technical protection fails closed on stale inputs and preserves full saved decimal precision", async () => {
  const fixture = technicalProtectionFixture("india");
  for (const output of Object.values(fixture.outputs)) output.technical_protection.rows[0].atr14 = "0.1000499999999999999999999999";
  fixture.outputs[701].technical_protection.rows[0].received_at = "2026-10-28T14:00:01Z";
  fixture.outputs[702].revision_id = 699;
  fixture.outputs[703].as_of = "2026-10-27T14:00:00Z";
  let projection = projectTechnicalProtection(await protectionReader(fixture).read(), "india", fixture.listings[0]);
  assert.equal(projection.averages.atr14.count, 1);
  assert.equal(projection.averages.atr14.display, "0.10");
  assert.match(projection.sources[1].reason, /input revision/);
  assert.match(projection.sources[2].reason, /cutoff/);
  fixture.detail.manifest.sequence += 1;
  const reader = protectionReader(fixture);
  projection = projectTechnicalProtection(await reader.read(), "india", fixture.listings[0]);
  assert.equal(projection.averages.atr14.display, null);
  assert.deepEqual(reader.calls, [700]);
});

test("technical protection includes a unique prior unscored attempt without substituting ambiguous or late attempts", async () => {
  const fixture = technicalProtectionFixture("india");
  const [first, second, third] = protectionFixtureCards;
  delete fixture.pin.attempts[first];
  delete fixture.pin.attempts[second];
  delete fixture.pin.attempts[third];
  fixture.detail.attempts.push({ card: first, id: 721 }, { card: second, id: 707 });
  fixture.detail.attempts.find(ref => ref.card === third).id = 722;
  delete fixture.outputs[704];
  const reader = protectionReader(fixture);
  const projection = projectTechnicalProtection(await reader.read(), "india", fixture.listings[0]);
  assert.deepEqual(reader.calls, [700, 701, 704]);
  assert.equal(projection.averages.support.count, 1);
  assert.match(projection.sources[1].reason, /Multiple prior attempts/);
  assert.match(projection.sources[2].reason, /No qualifying/);
  assert.match(projection.sources[3].reason, /could not be read/);
});

test("technical protection reads a common immutable recovery receipt for a legacy final while enforcing the original decision cutoff", async () => {
  const fixture = technicalProtectionFixture("us");
  const observed = addRecoveredProtectionFixture(fixture);
  const recovered = await protectionReader(fixture).read();
  assert.deepEqual(recovered.recovery, { receiptId: 730, observedAt: observed });
  const complete = projectTechnicalProtection(recovered, "us", fixture.listings[0]);
  assert.equal(complete.status, "Verified");
  assert.equal(complete.averages.support.display, "100.0025");
  fixture.outputs[701].protective_history_research.rows[0].decision_at = "2026-10-29T20:00:00Z";
  fixture.outputs[702].protective_history_research.rows[0].received_at = "2026-11-01T15:00:01Z";
  const partial = projectTechnicalProtection(await protectionReader(fixture).read(), "us", fixture.listings[0]);
  assert.equal(partial.averages.support.count, 2);
  assert.match(partial.sources[0].reason, /input cutoff/);
  assert.match(partial.sources[1].reason, /input cutoff/);
  fixture.outputs[704].protective_history_research.receipt_id = 731;
  const conflicting = await protectionReader(fixture).read();
  assert.equal(conflicting.recovery, undefined);
  assert.match(conflicting.recoveryIssue, /conflict across the saved attempts/);
  assert.equal(projectTechnicalProtection(conflicting, "us", fixture.listings[0]).averages.support.count, 0);
});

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

test('actual broker preview renders US copy and labels without India routing controls and preserves handlers',async()=>{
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
 const bindings={...load('../components/BasketV2Presentation.tsx'),basketV2Enabled:true,useAntiChurningReview:()=>({loading:false,expanded:false}),churnColumns:()=>({after:"Action New",labels:[]}),churnHeaders:()=>null,churnCells:()=>null,directionalBlockerReason:load('../components/BasketAntiChurning.tsx',{}).directionalBlockerReason,usEquitySession:()=>"open",...scorecardBasket,...cashMath,SortableDataTable:"table",...load("../components/scorecards/SavedBasketScore.tsx",{useState:React.useState}),...math,...load("../lib/actionColorScheme.ts"),...submissionSafety,...reviewDialogHooks,FreezeBasketButton:stub,BasketResizeHandles:stub,BasketMarketClosedNotice:({closed})=>closed?React.createElement("button",{"aria-haspopup":"dialog"},"Markets closed"):null,basketActionGroup:math.basketActionGroup,...draftMath,BasketDraftUnits:load('../components/BasketDraftUnits.tsx',draftMath).BasketDraftUnits,BasketColumnTable:props=>props.children,kiteWeightContext:math.kiteWeightContext,kiteHoldingQuantity:math.kiteHoldingQuantity,stockIdentity:math.stockIdentity,validDisplayPrice:math.validDisplayPrice,useRef:initial=>({current:initial}),useId:()=>"fixture-order-blockers",useBasketDisplayQuotes:(_open,market,instruments)=>({quotes:market==="us"?providerQuotes.filter(row=>instruments.includes(row.instrument)):[],vendorQuotes:market==="us"?providerQuotes:[],upstoxQuotes:providerQuotes,loading:false,retry:()=>{}}),verifiedFetchedDisplayQuote:math.verifiedFetchedDisplayQuote,useState:initial=>[typeof initial==='function'?initial():initial,()=>{}],useEffect:()=>{},useBasketDisplayCalculations:(_open,_market,_stocks,assets)=>{sizingAssets=assets;return({parameters:math.defaultDisplayParameters(),metrics:reviewDeltas.size ? stock=>{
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
   SortableDataTable:({headerLeadingControls, groupedSortColumns, ...tableProps}) => React.createElement('table', tableProps),
   useCallback: callback => callback,
   ...strategyMath,
   ...load('../lib/ogBasketEntry.ts', math),
   ...load('../components/BasketEntryReview.tsx', {...math, ...load('../lib/ogBasketEntry.ts', math)}),
   useBasketChartReview: () => ({ loading: false, rows: {} }),
   useTechnicalProtectionColumns: () => ({ columns: [], headers: [], tableCells: () => [] }),
   technicalProtectionColumnIds: [],
   useExitCoverage: () => null,
   exitScansHref: market => market === "india" ? "/exit-scans/india" : "/exit-scans/us",
   ExitRiskCell: () => React.createElement("span", {}, "Evidence Pending"),
   ExitRiskBanner: () => React.createElement("div", {}, "Independent Risk Exit"),
   usePairedBasketCapture: () => ({}),
   captureWorkflowOwner: () => null,
   useBasketSelectionPilot: () => ({ active: false, pending: false, isParked: () => false, restrictDefaults: ids => ids }),
   ScreenerProvenanceDetails: stub,
   ...load('../components/BasketStrategySetups.tsx', { useId: React.useId }),
 });
 const result={exports:{}};new Function('exports','module','require',...Object.keys(bindings),output)(result.exports,result,require,...Object.values(bindings));
 const props={open:true,loading:false,error:null,orders:[{id:'row',symbol:'ABC',exchange:'NASDAQ',action:'Buy New',side:'BUY',units:1,lastPrice:20,price:20,amount:20,percent:100,orderKind:'Market',stock:{},detail:{calculatedScore:2}}],selectedIds:new Set(),detailsData:{portfolioSnapshot:null},historicalRows:[],formulaConfig:{},buyThreshold:2.5,buyThresholdDraft:'2.50',onBuyThresholdDraftChange:()=>{},onClose:()=>{},onToggle:()=>{},onToggleAll:()=>{},onToggleSection:()=>{},onUnitsChange:()=>{},onPercentChange:()=>{},onOrderKindChange:()=>{},onExecutionModeChange:()=>{},onRefreshLtp:()=>{},onFormulaConfigChange:()=>{},executionMode:'publisher_limit',placing:false,directMarketAvailable:false,submission:null,ltpRefreshing:false,ltpRefreshedAt:null};
 let executions=0;const onPlaceOrder=()=>{executions++;};
 const us=result.exports.ScopedZerodhaBasketPreviewDialog({...props,tradingViewMarket:'us',basketBrokerLabel:'IndMoney',basketTitle:'IndMoney Final Order Basket',previewLabel:'IndMoney Basket Preview',primaryButtonLabel:'Final Order',basketCurrency:'USD',onPlaceOrder});
 const {renderToStaticMarkup}=require('react-dom/server');const html=renderToStaticMarkup(us);
 assert.doesNotMatch(html,/Zerodha|NSE\/BSE|AMO|Kite|Protected LIMIT|Execution Mode|Refresh LTP/);
 assert.match(html,/IndMoney US basket review/);assert.match(html,/Select or deselect Unavailable IndMoney basket orders/);assert.match(html,/USD/);assert.equal(executions,0);
 assert.match(html,/draft quantities and amounts are allocation estimates/);
 const columnLabels = find(us, n => n.props?.names?.["Action New"] === "Allocation estimate");
 assert.ok(columnLabels);
 assert.match(html,/Risk Exit Status/); assert.match(html,/Evidence Pending/);
 assert.deepEqual(columnLabels.props.attached.find(group=>group.labels.includes("Risk Exit Status")), {before:"Screener", labels:["Risk Exit Status"], independent:true});
 assert.deepEqual(columnLabels.props.attached.at(-1), {before:"Current Weight", labels:["Entry"]});
 assert.doesNotMatch(html, /Saved workflow action|scorecard action of Hold/);
 const button=find(us,n=>n.type===Button);assert.ok(button);assert.equal(typeof button.props.onClick,'function');
 const india=result.exports.ScopedZerodhaBasketPreviewDialog({...props,tradingViewMarket:'india',basketBrokerLabel:'Zerodha',onPlaceOrder});
 const indiaV2=result.exports.ScopedZerodhaBasketPreviewDialog({...props,presentation:'v2',tradingViewMarket:'india',basketBrokerLabel:'Zerodha',onPlaceOrder});
 assert.equal(find(indiaV2,n=>n.props?.['data-basket-presentation']==='v2').props['data-basket-presentation'],'v2');
 const indiaTable=tree=>find(tree,node=>node.props?.['aria-label']==='Order Basket');
 assert.equal(renderToStaticMarkup(indiaTable(indiaV2)),renderToStaticMarkup(indiaTable(india)));
 assert.equal(find(indiaV2,n=>n.type===Button).props.disabled,find(india,n=>n.type===Button).props.disabled);

 for (const tree of [us, india]) {
   assert.equal(find(tree, node => node.props?.['aria-label'] === 'Buy History').props['aria-expanded'], false);
   assert.doesNotMatch(renderToStaticMarkup(tree), />Buy Qty</);
 }
 for (const market of ['india','us']) {
   const finalRows = new Map([
     ['NSE:ONE', {listing:'NSE:ONE', symbol:'ONE', exchange:'NSE', name:'One', final:73.53, signed:1.41, status:'Provisional', scores:{rebalance:73.53, technical:null}}],
     ['NSE:TWO', {listing:'NSE:TWO', symbol:'TWO', exchange:'NSE', name:'Two', final:null, signed:null, status:'Unassessed', scores:{}}],
     ['NSE:ZERO', {listing:'NSE:ZERO', symbol:'ZERO', exchange:'NSE', name:'Zero', final:0, signed:-3, status:'Provisional', scores:{rebalance:0}}],
   ]);
   const review=result.exports.ScopedZerodhaBasketPreviewDialog({...props,orders:[],tradingViewMarket:market,onPlaceOrder,scoreRevision:{finalRows,divisors:[],differences:[],saved:new Map()}});
   const reviewHtml=renderToStaticMarkup(review);
   assert.match(reviewHtml,/73.53 \/ 100/); assert.match(reviewHtml,/0.00 \/ 100/); assert.match(reviewHtml,/Unassessed/);
   assert.equal((reviewHtml.match(/data-display-only="true"/g)??[]).length,market==='us'?3:0);
   for (const row of finalRows.values()) {
     const label = market === 'india' ? 'Select NSE ' + row.symbol : row.listing + ' review only';
     const checkbox = find(review, n => n.props?.['aria-label'] === label);
     assert.equal(checkbox.props.disabled,true);
   }
   assert.doesNotMatch(reviewHtml,/No basket rows available/);
   assert.doesNotMatch(reviewHtml,/>Market</);
   assert.equal(find(review,n=>n.type===Button&&n.props.children==='Place Order').props.disabled,true);
 }
 const listings = [
   {symbol:'MAXHEALTH', exchange:'NSE', name:'Max Healthcare'},
   {symbol:'BEL', exchange:'BSE', name:'Bharat Electronics'},
 ];
 const finalRows = new Map(listings.map(stock => {
   const listing = stock.exchange + ':' + stock.symbol;
   return [listing, {...stock, listing, status:'Provisional', scores:{}}];
 }));
 const linkedReview = result.exports.ScopedZerodhaBasketPreviewDialog({
   ...props, orders:[], tradingViewMarket:'india', onPlaceOrder,
   scoreRevision:{finalRows, divisors:[], differences:[], saved:new Map()},
 });
 for (const [listing, stock] of finalRows) {
   const link = find(linkedReview, element => element.type === TradingViewSymbolLink && element.props.children === listing);
   assert.ok(link, listing + ' should be a chart link in a review-only row');
   assert.equal(link.props.symbol, stock.symbol);
   assert.equal(link.props.exchange, stock.exchange);
   const anchor = TradingViewSymbolLink(link.props);
   assert.equal(anchor.props.href, 'https://www.tradingview.com/chart/?symbol=' + encodeURIComponent(listing));
   assert.equal(anchor.props.target, '_blank');
 }
 reviewDeltas.set('ONE',97).set('TWO',-13).set('ZERO',0);
 const reviewStocks = ['ONE','TWO','ZERO','UNKNOWN'].map(symbol=>({
   listing:'NSE:'+symbol,symbol,exchange:'NSE',status:'Provisional',scores:{},
 }));
 const scoreRevision={finalRows:new Map(reviewStocks.map(row=>[row.listing,row])),divisors:[],differences:[],saved:new Map(),originals:new Map()};
 const sizedReview=renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog({...props,orders:[],tradingViewMarket:'india',onPlaceOrder,scoreRevision}));
 for (const [symbol, expected] of [['ONE','97'],['TWO','13'],['ZERO','0'],['UNKNOWN','Unavailable']]) {
   assert.ok(sizedReview.includes(`aria-label="${symbol} Units action calculation">${expected}</button>`));
   assert.ok(sizedReview.includes(`aria-label="Increase ${symbol} draft Units" class=`));
   assert.equal(sizedReview.includes(`aria-label="Decrease ${symbol} draft Units" disabled`), ['ZERO','UNKNOWN'].includes(symbol));
 }
 assert.match(sizedReview, /INR 41904/); // 97 × 432
 assert.match(sizedReview, /INR 5616/); // 13 × 432
 assert.equal((sizedReview.match(/>Market</g) ?? []).length, 2);
 const unitHooks=hooks(), interactive={exports:{}};
 const copiedPayloads=[];
 const interactiveBindings={...bindings,useState:unitHooks.bindings.useState,navigator:{clipboard:{writeText:async text=>copiedPayloads.push(text)}}};
 new Function('exports','module','require',...Object.keys(interactiveBindings),output)(interactive.exports,interactive,require,...Object.values(interactiveBindings));
 const preview=()=>{unitHooks.start();return interactive.exports.ScopedZerodhaBasketPreviewDialog({...props,orders:[],tradingViewMarket:'india',onPlaceOrder,scoreRevision});};
 for (const [step,units] of [['Increase',98],['Decrease',97]]) {
   const control=find(preview(),n=>n.type===bindings.BasketDraftUnits && n.props.symbol==='ONE');
   find(control.type(control.props),n=>n.props?.['aria-label']===step+' ONE draft Units').props.onClick();
   const after=renderToStaticMarkup(preview());
   assert.ok(after.includes('aria-label="ONE Units action calculation">'+units+'</button>'));
   assert.ok(after.includes('INR '+(units*432)));
 }
 const scorecardRows = [
   {...reviewStocks[0], final:72, scores:{technical:0, 'csv-scorecard':72}},
   {...reviewStocks[1], final:64, available_weight:60, scores:{technical:null, 'csv-scorecard':64},
     score_details:{technical:{used:null,reason:'No usable 20-session candles'}}},
 ];
 const previewFinal = {id:null, preview:true, selected_cards:['technical','csv-scorecard','threats'],
   policy:{weights:{technical:40,'csv-scorecard':60,threats:0}}, assigned_weights:{technical:20,'csv-scorecard':30,threats:50},
   scorecard_input_count:3, rows:scorecardRows, source_runs:{}, attempts:{technical:1,'csv-scorecard':2}, pending_cards:['threats'], threats:{}};
 const bound = scorecardBasket.bindIndependentBasket([], previewFinal, {}).revision;
 const breakdown = () => {
   unitHooks.start();
   return interactive.exports.ScopedZerodhaBasketPreviewDialog({...props,orders:[],onPlaceOrder,scoreRevision:bound,
     weightBoard:{investor_presets:{}},refreshWeights:async()=>({})});
 };
 const control = tree => find(tree,n=>n.props?.headerLeadingControls)?.props.headerLeadingControls.Score;
 let breakdownTree = breakdown();
 assert.equal(control(breakdownTree).props.expanded,false);
 assert.equal(find(breakdownTree,n=>n.props?.['data-column-label']==='scorecard:technical'),null);
 const risk = find(breakdownTree,n=>n.type===bindings.InvestorProfile);
 assert.equal(risk.props.autoApply,false);
 assert.equal(risk.props.collapsible,true);
 assert.match(renderToStaticMarkup(breakdownTree),/Threats evidence<\/details><div class="contents" data-basket-v2-section="allocation"><section>Strategy Risk &amp; Horizon/);
 control(breakdownTree).props.onToggle();
 breakdownTree = breakdown();
 assert.equal(control(breakdownTree).props.expanded,true);
 const expanded = renderToStaticMarkup(breakdownTree);
 assert.match(expanded,/Technical<\/span><span[^>]+>20% - 1\/3/);
 assert.match(expanded,/Threats<\/span><span[^>]+>50% - 0\/3/);
 assert.match(expanded,/CSV<\/span><span[^>]+>30% - 2\/3/);
 assert.match(expanded,/data-sort-value="0">0.00 \/ 100/);
 assert.match(expanded,/title="No usable 20-session candles"><span[^>]+>Unavailable<\/span>/);
 assert.match(expanded,/title="This scorecard is still pending for this run\."><span[^>]+>Pending<\/span>/);
 historyState = {error:'History request timed out.'};
 const timedOutBasket = breakdown();
 const timedOutMarkup = renderToStaticMarkup(timedOutBasket);
 assert.match(timedOutMarkup,/Basket allocations are paused.*Retry historical scores/);
 assert.match(timedOutMarkup,/Review scores \(2 stocks\)/);
 assert.match(timedOutMarkup,/72\.00 \/ 100/);
 assert.doesNotMatch(timedOutMarkup,/Unavailable \(2 stocks\)/);
 assert.equal(find(timedOutBasket,n=>n.type===Button && n.props.children==='Place Order').props.disabled,true);
 historyState = {};
 control(breakdownTree).props.onToggle();
 assert.equal(find(breakdown(),n=>n.props?.['data-column-label']==='scorecard:technical'),null);
 // Unscored and review-only listings never enter selection or buy/sell totals.
 const selectionPreview=result.exports.ScopedZerodhaBasketPreviewDialog({
   ...props,tradingViewMarket:'india',scoreRevision,selectedIds:new Set(['review:NSE:ONE','review:NSE:UNKNOWN']),onPlaceOrder,
 });
 const checkbox=label=>find(selectionPreview,n=>n.props?.['aria-label']===label);
 for(const symbol of ['ONE','TWO','ZERO','UNKNOWN']) {
   assert.equal(checkbox('Select NSE '+symbol).props.disabled,true);
   assert.equal(checkbox('Select NSE '+symbol).props.checked,false);
 }
 assert.equal(checkbox('Select or deselect all basket rows').props.disabled,true);
 assert.equal(checkbox('Select or deselect all basket rows').props.checked,false);
 const selectedHtml=renderToStaticMarkup(selectionPreview);
 assert.match(selectedHtml,/0 selected/);
 assert.match(selectedHtml,/Buy Basket \(0 stocks\)<[^>]+><div[^>]*>INR 0/);
 assert.match(selectedHtml,/Sell Basket \(0 stocks\)<[^>]+><div[^>]*>INR 0/);
 assert.equal(executions,0);
 const usReview=renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog({...props,orders:[],tradingViewMarket:'us',onPlaceOrder,scoreRevision}));
 assert.doesNotMatch(usReview,/draft Units/);
 reviewDeltas.clear();
 const valuationFixture={captured_at:end,snapshot_date:'2026-10-28',holdings_count:2,holdings_market_value:500,available_margin:1000,holdings:[{exchange:'NSE',tradingsymbol:'HAL',quantity:5,t1_quantity:2,last_price:100},{exchange:'BSE',tradingsymbol:'OIL',quantity:0,t1_quantity:3,last_price:200}]};
 const valued=result.exports.ScopedZerodhaBasketPreviewDialog({...props,detailsData:{portfolioSnapshot:valuationFixture},tradingViewMarket:'india',basketBrokerLabel:'Zerodha',onPlaceOrder});
 const tile=find(valued,node=>node.type===tileComponent);assert.equal(tile.props.portfolioValue,1300);assert.equal(tile.props.availableMargin,1000);assert.equal(tile.props.totalAssets,2300);assert.equal(sizingAssets,2300);assert.match(tile.props.valuationNote,/T1/);
 const comparison=math.weightComparison(700,tile.props.totalAssets,.095);assert.equal(comparison.current,700/2300);assert.equal(comparison.difference,.095-700/2300);assert.equal(math.brokerDisplayAllocation(.095,tile.props.totalAssets,100,'india').stocks,2);
 const indiaHtml=renderToStaticMarkup(india);assert.match(indiaHtml,/Markets closed/);assert.doesNotMatch(indiaHtml,/selected regular orders will be submitted as Zerodha AMO/i);assert.match(indiaHtml,/Place Order/);assert.equal(executions,0);
 assert.equal((indiaHtml.match(/>Place Order<\/button>/g)??[]).length,1);
 assert.doesNotMatch(indiaHtml,/Execution Mode|Protected MARKET: Sell first|Refresh LTP/);
 const scanHtml=renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog({...props,tradingViewMarket:'india',basketBrokerLabel:'Zerodha',onPlaceOrder,scoreScanCompletedAt:'2026-10-30T14:13:50Z'}));assert.match(scanHtml,/Last score scan: 30 Oct 19:43/);assert.doesNotMatch(scanHtml,/Stock score scan completed/);
 const place=find(india,node=>node.type===Button&&node.props.children==='Place Order');assert.equal(place.props.disabled,true);assert.equal(place.props['aria-describedby'],'fixture-order-blockers');
 assert.match(indiaHtml,/Select at least one stock/);assert.match(indiaHtml,/sticky bottom-0/);
 const blockedHtml=renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog({...props,selectedIds:new Set(['row']),tradingViewMarket:'india',basketBrokerLabel:'Zerodha',onPlaceOrder}));
 assert.match(blockedHtml,/Select at least one stock/);assert.equal(executions,0);
 assert.doesNotMatch(html,/Upstox LTP/);
 assert.match(indiaHtml,/>%<\/th><th[^>]*>Upstox LTP<\/th><th[^>]*>Quoted LTP/);
 assert.match(indiaHtml,/data-provider="upstox"[^>]*>Unavailable/);
 providerQuotes=[{instrument:'NSE:ABC',price:123.45,as_of:end,source:'Upstox exact venue older last trade display only'}];
 const comparisonProps={...props,orders:[{...props.orders[0],exchange:'NSE'}],tradingViewMarket:'india',basketBrokerLabel:'Zerodha',onPlaceOrder};
 const providerHtml=renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog(comparisonProps));
 assert.match(providerHtml,/data-provider="upstox"[^>]*><div>INR 123.45/);
 assert.match(providerHtml,/28 Oct: 17:30:00 IST/);assert.match(providerHtml,/older last trade display only/);
 assert.match(providerHtml,/(?:dateTime|datetime)="2026-10-28T12:00:00Z"/);
 assert.match(providerHtml,/>Last trade before market close</);
 assert.match(providerHtml,/Upstox prices refresh automatically while this basket is visible/);
 assert.equal(comparisonProps.orders[0].lastPrice,20);assert.equal(comparisonProps.orders[0].units,1);assert.equal(executions,0);
 reviewDeltas.set('ABC',1);
 const estimateMarkup=renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog(comparisonProps));
 assert.match(estimateMarkup,/title="Exact-venue Upstox price used for the order estimate">INR 432<\/td>/);
 reviewDeltas.clear();
 for(const rows of [[],[{...providerQuotes[0],instrument:'BSE:ABC'}],[{...providerQuotes[0],price:0}],[{...providerQuotes[0],source:'Kite exact venue'}]]){
   providerQuotes=rows;const partial=renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog(comparisonProps));assert.match(partial,/data-provider="upstox"[^>]*>Unavailable/);
 }
 providerQuotes=[{instrument:'NASDAQ:ABC',price:42.25,as_of:end,source:'US vendor Alpaca · IEX only',stale:true}];
 const usQuoted=renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog({...props,tradingViewMarket:'us',basketBrokerLabel:'IndMoney',basketCurrency:'USD',onPlaceOrder}));
 assert.match(usQuoted,/data-provider="alpaca-iex"[^>]*><div>USD 42.25/);
 assert.match(usQuoted,/>Last trade over 2 min old</);
 historyState={historyReady:true};
 reviewDeltas.set('ABC',-1).set('NEW',1);
 usAllocations.set('ABC',{value:60,held:1,target:0}).set('NEW',{value:0,held:0,target:.3});
 const usListing={listing:'NASDAQ:ABC',symbol:'ABC',exchange:'NASDAQ',status:'Complete',final:72,signed:72,settled:1,action:'Sell All',scores:{}};
 const newListing={...usListing,listing:'NASDAQ:NEW',symbol:'NEW',settled:0,action:'Buy New'};
 const usPricePreview=(presentation="v1")=>{
   unitHooks.start();
   return interactive.exports.ScopedZerodhaBasketPreviewDialog({
     ...props, presentation, orders:[props.orders[0],{...props.orders[0],id:'buy',symbol:'NEW'}],
     tradingViewMarket:'us', basketBrokerLabel:'IndMoney', basketCurrency:'USD', onPlaceOrder,
     primaryButtonLabel:'Review Final Order',
     scoreRevision:{...scoreRevision,finalId:124,sequence:184,finalRows:new Map([[usListing.listing,usListing],[newListing.listing,newListing]])},
     selectedIds:new Set(['row','buy']),
   });
 };
 const closedBasket=usPricePreview();
 for (const symbol of ['ABC','NEW']) {
   const checkbox=find(closedBasket,node=>node.props?.['aria-label']==='Select NASDAQ '+symbol);
   assert.equal(checkbox.props.disabled,false);
   assert.equal(checkbox.props.checked,true);
 }
 const basketMarkup=renderToStaticMarkup(closedBasket);
 const redesignedBasket=usPricePreview('v2');
 assert.equal(find(redesignedBasket,n=>n.props?.['data-basket-presentation']==='v2').props['data-basket-presentation'],'v2');
 for(const label of ['Select NASDAQ ABC','Select NASDAQ NEW','Select or deselect all basket rows']) {
   const control = (tree) => find(tree,node=>node.props?.['aria-label']===label);
   for(const key of ['checked','disabled']) assert.equal(control(redesignedBasket).props[key],control(closedBasket).props[key],label+' '+key);
 }
 const nativeTable=tree=>find(tree,node=>node.props?.['aria-label']==='Order Basket');
 assert.equal(renderToStaticMarkup(nativeTable(redesignedBasket)),renderToStaticMarkup(nativeTable(closedBasket)));
 assert.equal(executions,0);
 assert.match(basketMarkup,/Uses last known IEX price/);
 assert.match(basketMarkup,/Uses saved portfolio values/);
 assert.match(basketMarkup,/Buy Basket \(1 stock\)<\/div><div[^>]*>USD 30/);
 assert.match(basketMarkup,/Sell Basket \(1 stock\)<\/div><div[^>]*>USD 42.25/);
 const reviewButton=find(closedBasket,node=>node.type===Button && node.props.children==='Review Basket Estimates');
 assert.equal(reviewButton.props.disabled,false);
 reviewButton.props.onClick();
 const reviewLayer=tree=>find(tree,node=>node.type===bindings.BasketModalLayer);
 const copyControl=tree=>find(reviewLayer(tree).props.footer,node=>node.props.children==='Copy selected orders');
 let review=usPricePreview();
 assert.equal(reviewLayer(review).props.title,'Review Basket Estimates');
 assert.equal(copyControl(review).props.disabled,true);
 assert.match(renderToStaticMarkup(review),/Buy Basket estimate<\/dt><dd[^>]*>USD 30/);
 assert.match(renderToStaticMarkup(review),/Sell Basket estimate<\/dt><dd[^>]*>USD 42.25/);
 const lastKnown=providerQuotes[0];
 providerQuotes=[];
 assert.match(renderToStaticMarkup(usPricePreview()),/Sell Basket estimate<\/dt><dd[^>]*>USD 60/);
 providerQuotes=[
   {...lastKnown,price:42.26,stale:false,price_kind:'bid_ask_midpoint'},
   {...lastKnown,instrument:'NASDAQ:NEW',price:15,stale:false},
 ];
 const recovered=usPricePreview();
 assert.equal(reviewLayer(recovered).props.title,'Review Final Order');
 assert.equal(copyControl(recovered).props.disabled,false);
 assert.match(renderToStaticMarkup(recovered),/>IEX bid\/ask midpoint</);
 // In-place view switch must retain the existing review modal and exact rows.
 const redesignedReview=usPricePreview('v2');
 assert.equal(renderToStaticMarkup(reviewLayer(redesignedReview)),renderToStaticMarkup(reviewLayer(recovered)));
 assert.equal(copyControl(redesignedReview).props.disabled,false);
 await copyControl(recovered).props.onClick();
 await copyControl(redesignedReview).props.onClick();
 assert.equal(copiedPayloads.length,2);
 assert.equal(copiedPayloads[0],copiedPayloads[1]);
 assert.match(copiedPayloads[0],/^Stock\tSide\tUnits\tEstimated USD\tOrder Type\n/);
 assert.match(copiedPayloads[0],/NASDAQ:ABC\tSELL/);
 assert.match(copiedPayloads[0],/NASDAQ:NEW\tBUY/);
 assert.equal(executions,0);
 const fractionalHolding = 0.43219876;
 usListing.settled = fractionalHolding;
 usAllocations.set('ABC',{value:60,held:fractionalHolding,target:0});
 const fractionalReview = renderToStaticMarkup(usPricePreview());
 assert.match(fractionalReview,/>Estimate price \(USD\)<\/th>/);
 assert.match(fractionalReview,/>0\.43219876<\/td><td>USD 42\.26<\/td>/);
 assert.match(fractionalReview,/>Projected cash<\/dt>/);
 assert.match(fractionalReview,/>Minimum cash<\/dt>/);
 const fractionalV1=usPricePreview('v1'), fractionalV2=usPricePreview('v2');
 const approvalProps = tree => find(reviewLayer(tree).props.footer,node=>node.type===bindings.FreezeBasketButton && node.props.finalId===124 && Array.isArray(node.props.rows)).props;
 const v1Approval=approvalProps(fractionalV1),v2Approval=approvalProps(fractionalV2);
 assert.deepEqual(v2Approval,v1Approval);
 assert.equal(v1Approval.disabled,false);
 assert.equal(v1Approval.rows.length,2);
 assert.equal(v1Approval.rows.find(row=>row.listing==='NASDAQ:ABC').quantity,'0.432198760000');
 // Mount the native freeze handler using the exact props emitted by both views,
 // with an isolated hook harness and in-memory approval transport.
 const approvals=[];
 const indianControl = tree => find(tree,node=>node.type===bindings.FreezeBasketButton && node.props.market==='india' && Array.isArray(node.props.rows)).props;
 assert.deepEqual(indianControl(india),indianControl(indiaV2));
 assert.equal(indianControl(india).disabled,true);
 // The same approval component handles both markets; use a separate synthetic
 // INR approval fixture to exercise the market-specific path and saved notice.
 const inrFixture={market:'india',finalId:356,sequence:356,disabled:false,rows:[{...v1Approval.rows[0],listing:'NSE:FIXTURE',quantity:'3.000000000000',amount:'300.00'}]};
 for (const nativeProps of [v1Approval,v2Approval,inrFixture,structuredClone(inrFixture)]) {
   const freezeHooks=hooks();
   const {FreezeBasketButton}=load('../components/BasketExecutionTracker.tsx',{
     ...freezeHooks.bindings,URLs:{runs:{create:()=>'/fixture/runs'}},
     apiService:{post:async(endpoint,body)=>{approvals.push({endpoint,body});return {id:55,approved_at:end};}},
     crypto:{randomUUID:()=> 'fixture-approval-request'},
   });
   const render=()=>{freezeHooks.start();return FreezeBasketButton(nativeProps);};
   let freeze=find(render(),node=>node.type==='button');
   assert.equal(freeze.props.disabled,false);
   freeze.props.onClick();
   await tick();
   const frozen=render();
   freeze=find(frozen,node=>node.type==='button');
   assert.equal(freeze.props.disabled,true);
   assert.equal(freeze.props.children,'Approval saved');
   assert.match(renderToStaticMarkup(frozen),/No order submitted/);
   freezeHooks.start();
   const changed=FreezeBasketButton({...nativeProps,rows:nativeProps.rows.map((row,i)=>i===0?{...row,quantity:'2.000000000000'}:row)});
   assert.match(renderToStaticMarkup(changed),/displayed draft has changed since the saved approval/);
   assert.equal(find(changed,node=>node.type==='button').props.disabled,false);
 }
 assert.equal(approvals.length,4);
 assert.deepEqual(approvals[0],approvals[1]);
 assert.deepEqual(approvals[2],approvals[3]);
 assert.deepEqual(approvals[0].body.rows,v1Approval.rows);
 assert.deepEqual(approvals[2].body.rows,inrFixture.rows);
 assert.match(approvals[0].endpoint,/indmoney_us/);
 assert.match(approvals[2].endpoint,/india/);

 assert.equal(renderToStaticMarkup(reviewLayer(fractionalV1)),renderToStaticMarkup(reviewLayer(fractionalV2)));
 await copyControl(fractionalV1).props.onClick();await copyControl(fractionalV2).props.onClick();
 assert.equal(copiedPayloads[2],copiedPayloads[3]);
 assert.match(copiedPayloads[2],/0\.43219876/);
 reviewDeltas.clear();
 usAllocations.clear();
 historyState={};
 providerQuotes=[];
 assert.match(html,/>Alpaca IEX price<\/th>/);assert.match(html,/data-provider="alpaca-iex"[^>]*>Unavailable/);assert.match(html,/Verified US vendor price/);assert.match(html,/No calculated buy or sell quantity is available/);
 bindings.ZERODHA_BASKET_SECTION_ORDER.push('Sell All','Trim','Add more');
 const actions=['Sell All','Trim','Buy New','Add more','Hold'];
 const allocationUniverse=actions.map((action,index)=>({id:`display-${index}`,formulaAction:action,formulaScore:index/10,stock:{key:`NSE:FIXTURE${index}`,symbol:`FIXTURE${index}`,exchange:'NSE',rows:[]},detail:{calculatedScore:index/10}}));
 const display=result.exports.ScopedZerodhaBasketPreviewDialog({...props,orders:[],allocationUniverse,tradingViewMarket:'india',basketBrokerLabel:'Zerodha',onPlaceOrder});
 const displayHtml=renderToStaticMarkup(display);
 for(let i=0;i<actions.length;i++)assert.ok(displayHtml.includes(`FIXTURE${i}`));
 assert.equal((displayHtml.match(/aria-label="Select NSE FIXTURE/g)??[]).length,5);
 assert.doesNotMatch(displayHtml,/>Market</);
 assert.doesNotMatch(displayHtml,/visible selectable selected|display-only/);
 const regroupedBindings={...bindings,basketActionGroup:math.basketActionGroup,actionQuantityMatchesDraft:math.actionQuantityMatchesDraft,useBasketDisplayCalculations:()=>({parameters:math.defaultDisplayParameters(),popupOpen:false,showAll:true,lower:-2,upper:1.5,cells:()=>Array.from({length:9},(_,i)=>React.createElement('td',{key:i},'derived')),headers:null,renderDisclosure:()=>null,renderPopup:()=>null,setParameters:()=>{},metrics:stock=>({comparison:{action:stock.symbol==='ABC'?'Sell All':'Trim'},actionSizing:{stocks:-5}}),units:()=>React.createElement('button',{},'-5')})};
 const regrouped={exports:{}};new Function('exports','module','require',...Object.keys(regroupedBindings),output)(regrouped.exports,regrouped,require,...Object.values(regroupedBindings));
 const originalHold={formulaAction:'Hold',formulaScore:1,stock:{key:'NSE:ICICIBANK',symbol:'ICICIBANK',exchange:'NSE',rows:[]},detail:{calculatedScore:1}};
 const regroupedTree=regrouped.exports.ScopedZerodhaBasketPreviewDialog({...comparisonProps,selectedIds:new Set(['row']),allocationUniverse:[originalHold]});const regroupedHtml=renderToStaticMarkup(regroupedTree);
 assert.match(regroupedHtml,/Select or deselect Sell All Zerodha basket orders/);assert.match(regroupedHtml,/<span>Trim \(1 stock\)<\/span>/);assert.match(regroupedHtml,/ICICIBANK/);assert.match(regroupedHtml,/Market/);assert.ok(find(regroupedTree,n=>n.type===Button&&n.props.children==='Place Order').props.disabled);assert.equal(comparisonProps.orders[0].side,'BUY');assert.equal(comparisonProps.orders[0].units,1);assert.equal(executions,0);
 bindings.ZERODHA_BASKET_SECTION_LABELS["Add more"]="Buy More";
 const savedActions = ['Sell All','Trim','Add more','Buy New','Hold',null];
 const savedListings = savedActions.map((action,i)=>({listing:'NSE:SAVED'+i,symbol:'SAVED'+i,exchange:'NSE',name:'Listing '+i,action,final:0,signed:0,status:'Provisional',scores:{}}));
 const frozenRows = new Map(savedListings.map(r=>[r.listing,r]));
 const reviewHtml = renderToStaticMarkup(result.exports.ScopedZerodhaBasketPreviewDialog({...comparisonProps,orders:[],allocationUniverse:[],scoreRevision:{finalRows:frozenRows,divisors:[],differences:[],saved:new Map(),originals:new Map()}}));
 const headings = [...reviewHtml.matchAll(/aria-label="Select or deselect ([^"]+) Zerodha basket orders"/g)].map(m=>m[1]);
 assert.deepEqual(headings,['Unavailable']); // No weight comparison is available in this fixture.
 const section = reviewHtml.slice(reviewHtml.indexOf('aria-label="Select or deselect Unavailable Zerodha basket orders"'));
 for (const row of savedListings) {
   assert.ok(section.includes('aria-label="Select NSE '+row.symbol+'"'));
   assert.ok(section.includes('0.00 / 100'));
 }



});

test('current displayed calculation is counted once with complete source-run overlap dedup and eligible other runs',()=>{
 const current={symbol:'HAL',exchange:'NSE',market:'india',score:2.4,calculatedAt:end,sources:[{runId:20,createdAt:end,completed:true,market:'india'},{runId:21,createdAt:'2026-10-28T11:00:00Z',completed:true,market:'india'}]};
 let mean=math.historicalMean(history([]),'HAL','NSE',current);assert.equal(mean.score,2.4);assert.equal(mean.rows.length,1);assert.deepEqual(mean.rows[0].source_run_ids,[20,21]);assert.match(mean.rows[0].formula_version,/Current calculation/);
 const saved=[observation(20,1),observation(21,3),observation(22,1.2),observation(23,2,{covered_at:'2026-10-25T12:00:00Z'}),observation(24,3,{covered_at:start}),observation(25,3,{exchange:'BSE'}),observation(22,1.2)];
 const original=structuredClone(saved);mean=math.historicalMean(history(saved),'HAL','NSE',current);assert.equal(mean.rows.length,3);assert.deepEqual(mean.rows.map(row=>row.run_id),[21,22,23]);assert.ok(Math.abs(mean.score-(2.4+1.2+2)/3)<1e-12);assert.deepEqual(saved,original);
 for(const change of [{score:NaN},{score:4},{symbol:'OTHER'},{exchange:'BSE'},{market:'us'},{calculatedAt:start},{calculatedAt:'2026-10-28T12:00:01Z'},{sources:[]},{sources:[{...current.sources[0],completed:false}]},{sources:[{...current.sources[0],market:'us'}]},{sources:[{...current.sources[0],createdAt:start}]},{sources:[{...current.sources[0],createdAt:'bad'}]}]){
  const read=math.historicalMean(history([observation(20,1)]),'HAL','NSE',{...current,...change});assert.equal(read.score,1,'invalid current context must retain original score without overlap suppression');
 }
 assert.equal(math.historicalMean({...history([]),timezone:'America/New_York'},'HAL','NSE',{...current,calculatedAt:'2026-10-28T08:00:00-04:00'}).score,2.4);
});

test('modern basket current Score appears after saved-history read and disappears on navigation or error',async()=>{
 const h=hooks(),pending=[];
 class FixedDate extends Date { constructor(...args){super(...(args.length?args:['2026-10-28T11:59:59Z']));} }
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,Date:FixedDate,apiService:{getBasketScoreHistory:params=>new Promise((resolve,reject)=>pending.push({params,resolve,reject}))},createPortal:n=>n});
 const stock={symbol:'HAL',exchange:'NSE',score:2.55,ltp:40,scoreSources:[{runId:100,createdAt:'2026-10-28T10:00:00Z',completed:true,market:'india'}]};
 const render=(open=true,market='india',stocks=[stock])=>{h.start();return component.useBasketDisplayCalculations(open,market,stocks,1000,end,'Zerodha');};
 let state=render();assert.equal(state.loading,true);h.flush();pending.shift().resolve(history([]));await tick();state=render();
 const score=find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Historical Weighted Score calculation');assert.equal(score.props.children,'2.6');score.props.onClick();state=render();assert.match(JSON.stringify(state.renderPopup().props.children),/Current calculation/);assert.match(JSON.stringify(state.renderPopup().props.children),/#100/);
 render(false);h.flush();state=render(true,'us',[{...stock,exchange:'NYSE'}]);h.flush();assert.equal(state.loading,true);pending.shift().reject(new Error('different owner/scope read failed'));await tick();state=render(true,'us',[{...stock,exchange:'NYSE'}]);assert.equal(state.error,'different owner/scope read failed');assert.doesNotMatch(JSON.stringify(state.cells({...stock,exchange:'NYSE'})),/2\.55|9\.5%/);
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');assert.match(source,/scoreSourceRuns=\{zerodhaBasketHistoryRuns\}/);assert.match(source,/scoreSourceRuns=\{indmoneyBasketHistoryRuns\}/);assert.match(source,/row\.stock\.rows\.map\(source => source\.meta\.runId\)/);
});

test('current calculation retains actual displayed action and finite currency display suppresses binary tails without changing arithmetic',()=>{
 for(const action of ['Sell All','Trim','Hold','Add more','Buy New',null,'Invented']){
  const current={symbol:'HAL',exchange:'NSE',market:'india',score:-1.966666666667,action,calculatedAt:end,sources:[{runId:444,createdAt:end,completed:true,market:'india'}]};
  const mean=math.historicalMean(history([]),'HAL','NSE',current);assert.equal(mean.score,current.score);assert.equal(mean.rows[0].action,action==='Invented'?null:action);
 }
 assert.equal(math.formatBasketDisplayCurrency(7403.849999999999,'INR'),'₹7,403.85');assert.equal(math.formatBasketDisplayCurrency(17865.899999999998,'INR'),'₹17,865.90');assert.equal(math.formatBasketDisplayCurrency(-1.25,'USD'),'-$1.25');assert.equal(math.formatBasketDisplayCurrency(0,'USD'),'$0.00');
 for(const value of [null,undefined,NaN,Infinity,-Infinity])assert.equal(math.formatBasketDisplayCurrency(value,'INR'),'—');
 const amount=68*367.95;const before=amount;math.formatBasketDisplayCurrency(amount,'INR');assert.equal(amount,before);
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');assert.match(source,/action: currentOrder \? getZerodhaBasketActionForPercent\(currentOrder\) : row.formulaAction/);assert.match(source,/return formatBasketDisplayCurrency\(value, currency\)/);
});

test('current score uses authoritative server observation time despite client clock skew and preserves original window timestamps',async()=>{
 for(const offset of [1,-1,1000,-1000,60000,-60000,0]){
  const h=hooks(),pending=[];class ClientDate extends Date {constructor(...args){super(...(args.length?args:[Date.parse(end)+offset]));}}
  const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,Date:ClientDate,apiService:{getBasketScoreHistory:()=>new Promise(resolve=>pending.push(resolve))},createPortal:node=>node});
  const stock={symbol:'HAL',exchange:'NSE',score:2.4,action:'Add more',ltp:100,scoreSources:[{runId:444,createdAt:'2026-10-28T10:00:00Z',completed:true,market:'india'}]};
  const render=()=>{h.start();return component.useBasketDisplayCalculations(true,'india',[stock],1000,end,'Zerodha');};
  let state=render();h.flush();pending.shift()(history([observation(444,3),observation(445,1.2,{covered_at:'2026-10-27T12:00:00Z'}),observation(446,2,{covered_at:start})]));await tick();state=render();
  const score=find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Historical Weighted Score calculation');assert.equal(score.props.children,'1.8',`client offset ${offset}ms`);score.props.onClick();state=render();const text=JSON.stringify(state.renderPopup().props.children);assert.match(text,/server response/);assert.match(text,/#444/);assert.match(text,/#445/);assert.doesNotMatch(text,/#446/);
  state.retry();state=render();h.flush();pending.shift()(history([]));await tick();state=render();assert.equal(find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Historical Weighted Score calculation').props.children,'2.4');
 }
});

test('non-held Buy New sizing uses only verified exact-venue broker quotes, with bounded read-only requests and stale dismissal',async()=>{
 const quote={instrument:'NSE:CDSL',price:1234.5,as_of:end,source:'Broker exact venue server receipt'};
 assert.equal(math.verifiedFetchedDisplayQuote([quote],'CDSL','NSE').price,1234.5);assert.equal(math.verifiedFetchedDisplayQuote([quote],'CDSL','BSE'),null);assert.equal(math.verifiedFetchedDisplayQuote([quote,quote],'CDSL','NSE'),null);
 for(const change of [{price:0},{price:NaN},{price:-1},{as_of:'bad'}])assert.equal(math.verifiedFetchedDisplayQuote([{...quote,...change}],'CDSL','NSE'),null);
 const sized=math.brokerDisplayAllocation(.095,288049.85,quote.price,'india');assert.equal(sized.stocks,22);assert.equal(sized.amount,27159);
 const h=hooks(),pending=[];const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{zerodhaDisplayQuotes:keys=>new Promise((resolve,reject)=>pending.push({keys,resolve,reject}))},createPortal:node=>node});
 const render=(open=true,market='india',keys=['NSE:CDSL'],scope='snapshot-a')=>{h.start();return component.useBasketDisplayQuotes(open,market,keys,scope);};
 let state=render();h.flush();assert.equal(state.loading,true);assert.deepEqual(pending[0].keys,['NSE:CDSL']);render(false);h.flush();pending.shift().resolve({quotes:[quote],missing:[]});await tick();state=render(true,'us');h.flush();assert.deepEqual(state.quotes,[]);assert.equal(pending.length,0);
 state=render();h.flush();pending.shift().resolve({quotes:[quote],missing:[]});await tick();state=render();assert.equal(state.quotes[0].price,1234.5);
 const keys=Array.from({length:120},(_,i)=>`NSE:FIXTURE${i}`);state=render(true,'india',keys);h.flush();assert.equal(pending[0].keys.length,50);pending.shift().resolve({quotes:[],missing:keys.slice(0,50)});await tick();assert.equal(pending[0].keys.length,50);render(false);h.flush();pending.shift().resolve({quotes:[],missing:[]});await tick();assert.equal(pending.length,0);
 state=render();h.flush();pending.shift().reject(new Error('synthetic quote failure'));await tick();state=render();assert.equal(state.error,'synthetic quote failure');assert.deepEqual(state.quotes,[]);state.retry();state=render();h.flush();assert.equal(state.loading,true);pending.shift().resolve({quotes:[quote],missing:[]});await tick();state=render();assert.equal(state.error,undefined);assert.equal(state.quotes[0].price,1234.5);
 state=render(true,'india',['NSE:CDSL'],'snapshot-b');h.flush();const stale=pending.shift();state=render(true,'india',['NSE:CDSL'],'snapshot-c');h.flush();stale.resolve({quotes:[quote],missing:[]});await tick();state=render(true,'india',['NSE:CDSL'],'snapshot-c');assert.equal(state.loading,true);assert.deepEqual(state.quotes,[]);pending.shift().resolve({quotes:[quote],missing:[]});await tick();state=render(true,'india',['NSE:CDSL'],'snapshot-c');assert.equal(state.quotes[0].price,1234.5);
});

test('display sizing prefers valid row Quoted LTP, otherwise labels Limit Price estimate without changing inputs',()=>{
 assert.deepEqual(math.displaySizingPrice(50,40),{price:50,basis:'quoted_ltp',label:'Quoted LTP shown in this row'});
 for(const quoted of [null,undefined,0,-1,NaN,Infinity]){
  const pricing=math.displaySizingPrice(quoted,40);assert.equal(pricing.price,40);assert.equal(pricing.basis,'limit_estimate');assert.match(pricing.label,/not live LTP/);
  const estimate=math.brokerDisplayAllocation(.095,1000,pricing.price,'india');assert.equal(estimate.stocks,2);assert.equal(estimate.amount,80);
 }
 for(const limit of [null,undefined,0,-1,NaN,Infinity]){assert.equal(math.displaySizingPrice(null,limit).price,null);assert.equal(math.brokerDisplayAllocation(.095,1000,math.displaySizingPrice(null,limit).price,'india').stocks,null);}
 const inputs={quoted:null,limit:40};const before={...inputs};math.displaySizingPrice(inputs.quoted,inputs.limit);assert.deepEqual(inputs,before);
});

test('limit-price estimates show their actual price in popup, preserve quote field, and clear across close/reopen',async()=>{
 const h=hooks(),pending=[];const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:()=>new Promise((resolve,reject)=>pending.push({resolve,reject}))},createPortal:node=>node});
 const stock={symbol:'HAL',exchange:'NSE',score:2,ltp:null,limitPrice:40,quoteLoading:true};
 const render=(open=true,rows=[stock])=>{h.start();return component.useBasketDisplayCalculations(open,'india',rows,1000,end,'Zerodha');};
 let state=render();h.flush();pending.shift().resolve(history([observation(1,2)]));await tick();state=render();
 const amount=find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Target Zerodha Amount calculation');assert.equal(amount.props.title,'Estimate using Limit Price; not live LTP');assert.match(JSON.stringify(amount.props.children),/₹80/);assert.doesNotMatch(JSON.stringify(amount.props.children),/Estimate/);amount.props.onClick();state=render();let text=JSON.stringify(state.renderPopup().props.children);assert.match(text,/Estimate using Limit Price; not live LTP/);assert.match(text,/Used price/);assert.equal(stock.ltp,null);assert.equal(stock.limitPrice,40);
 const quoted={...stock,ltp:50,quoteLoading:false};state=render(true,[quoted]);text=JSON.stringify(state.renderPopup().props.children);assert.doesNotMatch(text,/Estimate using Limit Price; not live LTP/);assert.equal(find(state.cells(quoted),node=>node.props?.['aria-label']==='HAL Target Zerodha Amount calculation').props.children,'₹100');
 render(false);h.flush();state=render(true,[{...stock,limitPrice:null,quoteLoading:false}]);h.flush();assert.equal(state.loading,true);pending.shift().resolve(history([observation(2,2)]));await tick();state=render(true,[{...stock,limitPrice:null,quoteLoading:false}]);assert.equal(find(state.cells({...stock,limitPrice:null,quoteLoading:false}),node=>node.props?.['aria-label']==='HAL Target Zerodha Amount calculation').props.children,'Unavailable');
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');assert.match(source,/limitPrice: tradingViewMarket === "india" \? validDisplayPrice\(order\?\.price\)/);assert.doesNotMatch(source,/ltp:\s*validDisplayPrice\(order\?\.price/);
});

 test('popup final currency results use shared rounding while retaining precise intermediates',async()=>{
 const h=hooks(),pending=[];const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:()=>new Promise(resolve=>pending.push(resolve))},createPortal:node=>node});
 const stock={symbol:'HAL',exchange:'NSE',score:2,ltp:1374.3};
 const render=()=>{h.start();return component.useBasketDisplayCalculations(true,'india',[stock],190000,end,'Zerodha');};
 let state=render();h.flush();pending.shift()(history([observation(1,2)]));await tick();state=render();
 find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Target Zerodha Amount calculation').props.onClick();state=render();
 const text=JSON.stringify(state.renderPopup().props.children);assert.match(text,/₹17,865.90/);assert.doesNotMatch(text,/17,865.899999999998/);
 assert.equal(math.brokerDisplayAllocation(.095,190000,1374.3,'india').amount,13*1374.3);
 const source=readFileSync(new URL('../components/BasketDisplayCalculations.tsx',import.meta.url),'utf8');assert.match(source,/formatBasketDisplayCurrency\(derived\?\.amount, "USD"\)/);
 });

test('partial current source remains usable and overlapping saved runs count only once', () => {
 const current={symbol:'HAL',exchange:'NSE',market:'india',score:2.4,calculatedAt:end,sources:[{runId:447,createdAt:end,completed:false,status:'partial',market:'india'},{runId:448,createdAt:end,completed:true,status:'completed',market:'india'}]};
 const result=math.historicalMean(history([observation(447,1,{completed:false,eligible:true,run_status:'partial'}),observation(440,1.2,{completed:false,eligible:true,run_status:'partial'})]),'HAL','NSE',current);
 assert.equal(result.rows.length,2);assert.ok(Math.abs(result.score-1.8)<1e-12);assert.match(result.rows[0].formula_version,/partially usable/);
 for(const status of ['failed','processing','pending',undefined])assert.equal(math.historicalMean(history([]),'HAL','NSE',{...current,sources:[{...current.sources[0],status}]}).score,null);
 assert.equal(math.historicalMean(history([observation(1,null,{eligible:true,completed:false})]),'HAL','NSE').score,null);
});

test('summary sources show newer retained partial runs without fabricating recorded scores', () => {
 const {mergeSummarySourceRows}=load('../lib/summarySourceRows.ts');
 const saved=[{id:1,rebalance_run_id:400,covered_at:'2026-09-02T12:00:00Z',score:2,coverage_status:'suggested'}];
 const retained=[{runId:447,coveredAt:end,formulaScore:1.7,stock:{symbol:'HAL',exchange:'NSE'}},{runId:400,coveredAt:start,formulaScore:3,stock:{symbol:'HAL',exchange:'NSE'}}];
 const before=structuredClone([saved,retained]);const rows=mergeSummarySourceRows(saved,[...retained,retained[0]]);
 assert.deepEqual(rows.map(row=>[row.runId,row.kind]),[[447,'retained'],[400,'saved']]);assert.equal(rows[0].item.score,undefined);assert.equal(rows[1].item.score,2);assert.deepEqual([saved,retained],before);
 assert.equal(mergeSummarySourceRows([{...saved[0],rebalance_run_id:447,coverage_status:'parse_failed'}],retained).filter(row=>row.kind==='retained').length,2);
});

test('current weights include T1 holdings and cash with exact venue identity',()=>{
 const ctx=math.kiteWeightContext({captured_at:end,holdings_count:2,available_margin:500,holdings:[{exchange:'BSE',tradingsymbol:'OIL',quantity:0,t1_quantity:19,last_price:100},{exchange:'NSE',tradingsymbol:'HAL',quantity:3,t1_quantity:2,last_price:100}]});
 assert.equal(ctx.totalAssets,2900);assert.equal(ctx.values.get('BSE:OIL'),1900);assert.equal(ctx.values.get('NSE:HAL'),500);assert.equal(ctx.values.get('NSE:OIL'),undefined);
 assert.equal(math.weightComparison(ctx.values.get('BSE:OIL'),ctx.totalAssets,.1).current,1900/2900);
 assert.equal(math.kiteWeightContext(null).valid,false);
});
test('weight differences implement all action branches without rounding away small differences',()=>{
 for(const [value,target,action] of [[0,.095,'Buy New'],[10,.2,'Add More'],[20,.1,'Trim'],[20,0,'Sell All'],[20,.2,'Hold'],[0,0,'Hold']]){
  const r=math.weightComparison(value,100,target);assert.equal(r.action,action);assert.equal(r.difference,target-value/100);
 }
 assert.equal(math.weightComparison(20,100,.200001).action,'Add More');
 for(const args of [[null,100,.2],[20,null,.2],[20,0,.2],[20,100,null]]) assert.equal(math.weightComparison(...args).action,null);
});

test('shared settled plus T1 valuation rejects missing inputs and keeps cash, venues and snapshot prices separate',()=>{
 const holding={exchange:'NSE',tradingsymbol:'HAL',quantity:5,t1_quantity:2,last_price:100};const snapshot={captured_at:end,holdings_count:1,available_margin:1000,holdings:[holding]};const before=JSON.stringify(snapshot);
 assert.equal(math.kiteWeightContext(snapshot).portfolioValue,700);assert.equal(math.kiteWeightContext(snapshot).totalAssets,1700);assert.equal(JSON.stringify(snapshot),before);
 for(const change of [{available_margin:null},{captured_at:'bad'},{holdings_count:2},{holdings:[{...holding,t1_quantity:undefined}]},{holdings:[{...holding,t1_quantity:-1}]},{holdings:[{...holding,last_price:0}]},{holdings:[{...holding,exchange:''}]}]){const ctx=math.kiteWeightContext({...snapshot,...change});assert.equal(ctx.valid,false);assert.equal(ctx.totalAssets,null);}
 const cents=math.kiteWeightContext({...snapshot,holdings_count:2,holdings:[{...holding,quantity:1,t1_quantity:0,last_price:.1},{...holding,exchange:'BSE',quantity:1,t1_quantity:0,last_price:.2}]});assert.equal(cents.portfolioValue,.3);assert.equal(cents.values.get('NSE:HAL'),.1);assert.equal(cents.values.get('BSE:HAL'),.2);
});

test('Upstox comparison maps its own API field and clears partial values across scopes',async()=>{
 const h=hooks(),pending=[];
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{zerodhaDisplayQuotes:keys=>new Promise(resolve=>pending.push({keys,resolve}))},createPortal:node=>node});
 const render=(scope='owner-a',open=true)=>{h.start();return component.useBasketDisplayQuotes(open,'india',['NSE:ABC','NSE:MISSING'],scope);};
 const kite={instrument:'NSE:ABC',price:20,as_of:end,source:'Kite exact venue'};
 const upstox={...kite,price:25,source:'Upstox exact venue older last trade display only'};
 let state=render();h.flush();pending.shift().resolve({quotes:[kite],upstox_quotes:[upstox],missing:['NSE:MISSING']});await tick();state=render();
 assert.equal(state.quotes[0].price,20);assert.equal(state.upstoxQuotes[0].price,25);assert.equal(state.upstoxQuotes.length,1);
 state=render('owner-b');h.flush();assert.deepEqual(state.upstoxQuotes,[]);pending.shift().resolve({quotes:[kite],missing:['NSE:MISSING']});await tick();state=render('owner-b');assert.deepEqual(state.upstoxQuotes,[]);
 for(const invalid of [null,[{...upstox,instrument:'BSE:ABC'}],[{...upstox,source:'Kite exact venue'}]]){
   state.retry();state=render('owner-b');h.flush();pending.shift().resolve({quotes:[kite],upstox_quotes:invalid,missing:[]});await tick();state=render('owner-b');assert.match(state.error,/Upstox response/);assert.deepEqual(state.upstoxQuotes,[]);
 }
 state=render('owner-b',false);h.flush();assert.deepEqual(state.quotes,[]);assert.deepEqual(state.upstoxQuotes,[]);
});

test('Units explanation uses captured executable rounding and caps, with explicit missing history',()=>{
 const unitMath=load('../lib/basketUnitsExplanation.ts');
 const row={symbol:'HCLTECH',exchange:'NSE',side:'BUY',baseUnits:8.5,currentUnits:0,price:100,availableBalance:700,percent:100,units:7,unitsTrace:{initial:{sourceUnits:8.5,baseUnits:8.5,requestedPercent:100,rawUnits:8.5,roundedUnits:8,cap:7,result:7,price:100},manualAdjusted:false}};
 let result=unitMath.explainBasketUnits(row);assert.equal(result.summary.value,'7');assert.match(result.summary.subtitle,/8.5 × 100% = 8.5.*FLOOR.*8.*cap 7.*7 units/);assert.match(result.summary.notice,/separate from display-only/);
 const adjusted={...row,units:6,unitsTrace:{...row.unitsTrace,manualAdjusted:true,latest:{kind:'Manual Units adjustment',previousUnits:7,requestedUnits:6,roundedUnits:6,cap:7,result:6}}};result=unitMath.explainBasketUnits(adjusted);assert.equal(result.summary.value,'6');assert.match(result.summary.notice,/manual Units adjustment/);assert.equal(result.initial.result,7);
 result=unitMath.explainBasketUnits({...adjusted,units:5});assert.equal(result.reconciles,false);assert.match(result.summary.notice,/not captured/);
 result=unitMath.explainBasketUnits({...row,unitsTrace:undefined,price:null});assert.match(result.summary.subtitle,/unavailable/);assert.equal(result.summary.value,'7');
 result=unitMath.explainBasketUnits({...row,allowFractionalUnits:true,units:8.5,unitsTrace:{initial:{...row.unitsTrace.initial,roundedUnits:8.5,cap:null,result:8.5}}});assert.match(result.summary.subtitle,/Keep fractional units 8.5/);
 const blocked={...row,units:null,wholeShareReview:'required',unitsTrace:{initial:{...row.unitsTrace.initial,result:null}}};assert.match(unitMath.explainBasketUnits(blocked).summary.notice,/Whole-share review: required/);
});

test('real Units sizing functions capture baseline, manual delta, price cap and percent results without changing guards',()=>{
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8'),ast=ts.createSourceFile('workflow.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
 const names=['calculatePercentBasketUnits','getZerodhaBasketSellUnitLimit','getZerodhaBasketBuyUnitLimit','getZerodhaBasketUnitLimit','clampZerodhaBasketUnits','calculateZerodhaBasketAmount','calculateZerodhaBasketPercent','applyZerodhaBasketUnitDelta','applyZerodhaBasketLivePricing','applyZerodhaBasketPercent','getZerodhaBasketBaseUnits','getBasketPrice','buildZerodhaBasketPreviewOrders'];
 const functions=ast.statements.filter(n=>ts.isFunctionDeclaration(n)&&names.includes(n.name?.text)).map(n=>n.getText(ast)).join('\n');
 const bindings={...submissionSafety,ZERODHA_BASKET_ACTIONS:new Set(['Sell All','Trim','Buy New','Add more']),buildZerodhaHoldingExchangeMap:()=>new Map(),buildZerodhaHoldingUnitsMap:()=>new Map(),buildZerodhaSnapshotPriceMap:()=>new Map(),normalizeZerodhaBasketSymbol:String,isExplicitNonBuyDecision:()=>false,needsWholeShareTrimReview:()=>false,getZerodhaBasketExchange:()=> 'NSE',getTechnicalScanForStock:()=>null,compareZerodhaBasketOrdersByScore:()=>0};
 const result={exports:{}};const compiled=ts.transpileModule(`${functions}\nexport {${names.join(',')}}`,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;new Function('exports',...Object.keys(bindings),compiled)(result.exports,...Object.values(bindings));const f=result.exports;
 const rows=[{id:'fixture',formulaAction:'Buy New',formulaEstimate:{units:8.5,currentUnits:0,amount:850},stock:{symbol:'HCLTECH',exchange:'NSE',rows:[],representative:{}},detail:{}}];
 const [initial]=f.buildZerodhaBasketPreviewOrders(rows,{}, {available_margin:700});assert.equal(initial.units,7);assert.equal(initial.unitsTrace.initial.rawUnits,8.5);assert.equal(initial.unitsTrace.initial.roundedUnits,8);assert.equal(initial.unitsTrace.initial.cap,7);assert.equal(initial.unitsTrace.initial.result,7);
 const before=structuredClone(initial),manual=f.applyZerodhaBasketUnitDelta(initial,-1);assert.equal(manual.units,6);assert.equal(manual.unitsTrace.manualAdjusted,true);assert.equal(manual.unitsTrace.latest.previousUnits,7);assert.equal(manual.unitsTrace.initial.result,7);assert.deepEqual(initial,before);
 const capped=f.applyZerodhaBasketLivePricing(manual,200,201);assert.equal(capped.units,3);assert.equal(capped.unitsTrace.latest.cap,3);assert.equal(capped.unitsTrace.latest.result,capped.units);assert.equal(capped.unitsTrace.manualAdjusted,true);
 const percentage=f.applyZerodhaBasketPercent(initial,50);assert.equal(percentage.units,4);assert.equal(percentage.unitsTrace.latest.requestedUnits,4.25);assert.equal(percentage.unitsTrace.latest.roundedUnits,4);assert.equal(percentage.unitsTrace.manualAdjusted,false);
 assert.equal(f.applyZerodhaBasketUnitDelta({...initial,wholeShareReview:'required'},1).units,7);
 const missingPrice=f.applyZerodhaBasketLivePricing(manual,null,null);assert.equal(missingPrice.units,6);assert.equal(missingPrice.amount,null);assert.equal(missingPrice.unitsTrace.latest.cap,null);
});

test('stacked Units summary supports detail/back, Done, Escape and focus containment',()=>{
 const h=hooks(),styles=new Proxy({}, {get:(_target,key)=>String(key)}),icon=()=>null;
 let closed=0,restored=0,firstFocus=0,lastFocus=0,prevented=0;
 const opener={isConnected:true,focus(){restored++;}},document={body:{},activeElement:opener};
 const component=load('../components/BasketMetricPopup.tsx',{...h.bindings,styles,BasketResizeHandles:()=>null,createPortal:node=>node,document,Menu:icon,X:icon,ArrowLeft:icon});
 const props={title:'Units calculation',eyebrow:'NSE:HCLTECH / Zerodha',wide:true,summary:{label:'Executable basket units',value:'7',subtitle:'8.5 → 8 → capped to 7',metrics:[],notice:'Display only'},children:'Actual captured calculation',onClose:()=>{closed++;}};
 const render=()=>{h.start();return component.BasketMetricPopup(props);};let tree=render();const summary=React.Children.toArray(tree.props.children)[0];assert.equal(summary.props.wide,true);assert.equal(summary.props.covered,false);
 const summaryLayer=summary.type(summary.props),section=find(summaryLayer,node=>node.type==='section');
 const first={focus(){firstFocus++;}},last={focus(){lastFocus++;}},panel={focus(){document.activeElement=panel;},contains:node=>node===panel,querySelectorAll:()=>[first,last],querySelector:()=>first};section.props.ref.current=panel;h.flush();assert.equal(document.activeElement,panel);assert.equal(section.props.role,'dialog');assert.equal(section.props['aria-modal'],true);
 const event=(key,shiftKey=false)=>({key,shiftKey,stopPropagation(){},preventDefault(){prevented++;}});document.activeElement=last;summaryLayer.props.onKeyDown(event('Tab'));assert.equal(firstFocus,1);document.activeElement=first;summaryLayer.props.onKeyDown(event('Tab',true));assert.equal(lastFocus,1);
 const menu=summary.props.tools;menu.props.onClick();tree=render();let layers=React.Children.toArray(tree.props.children);assert.equal(layers.length,2);assert.equal(layers[0].props.covered,true);assert.equal(layers[1].props.details,true);assert.equal(layers[1].props.title,'Behind the number');layers[1].props.onClose();tree=render();assert.equal(React.Children.toArray(tree.props.children).length,1);
 const done=React.Children.toArray(tree.props.children)[0].props.footer;done.props.onClick();assert.equal(closed,1);summaryLayer.props.onKeyDown(event('Escape'));assert.equal(closed,2);assert.ok(prevented>=3);h.unmount();assert.equal(restored,1);
});

test('column picker hides complete columns, preserves controls, and keeps its hamburger reachable',()=>{
 const component=load('../components/BasketColumnPicker.tsx',{Children:React.Children,Fragment:React.Fragment,cloneElement:React.cloneElement,isValidElement:React.isValidElement,Menu:()=>null,BasketModalLayer:()=>null});
 const labels=['Selection','Stock','Score','Consensus','Action','Side','Historical Weighted Score','Current Weight','Target Weight','Weight Difference','Action New','Action Zerodha Stocks','Action Zerodha Amount','Target Zerodha Stocks','Target Zerodha Amount','Units','%','Upstox LTP','Quoted LTP','Limit Price','Amount','Order Type','Status'];
 let clicked=0,opened;const table=React.createElement('table',{},React.createElement('thead',{},React.createElement('tr',{},React.createElement(React.Fragment,{},labels.map(label=>React.createElement('th',{key:label},label))))),React.createElement('tbody',{},React.createElement('tr',{},React.createElement('td',{colSpan:21},'Sell All')),React.createElement('tr',{},labels.map(label=>React.createElement('td',{key:label},React.createElement('button',{onClick:()=>clicked++},label))))));
 assert.deepEqual(component.basketTableColumns(table),labels);
 const render=hidden=>component.BasketColumnTable({children:table,hidden,onOpen:value=>{opened=value;}});
 const baseline=render([]);find(baseline,node=>node.props?.['aria-label']==='Choose basket columns').props.onClick();assert.deepEqual(opened,labels);
 for(const hidden of labels){const output=render([hidden]),all=[];function collect(node){if(!node||typeof node!=='object')return;if(node.props?.['data-basket-column']===hidden)all.push(node);React.Children.toArray(node.props?.children).forEach(collect);}collect(output);assert.equal(all.length,2);assert.ok(all.every(cell=>cell.props.hidden===true));assert.ok(find(output,node=>node.props?.['data-column-control']));assert.equal(find(output,node=>node.props?.colSpan).props.colSpan,23);}
 const none=render(labels);assert.equal(find(none,node=>node.props?.colSpan).props.colSpan,1);assert.ok(find(none,node=>node.props?.['aria-label']==='Choose basket columns'));
 const stock=find(baseline,node=>node.props?.['data-basket-column']==='Stock'&&node.type==='td');find(stock,node=>node.type==='button').props.onClick();assert.equal(clicked,1);
 const picker=component.BasketColumnPicker({labels,hidden:['Status'],onToggle:label=>{opened=label;},onClose:()=>{clicked++;}});const status=find(picker,node=>node.type==='label'&&React.Children.toArray(node.props.children).includes('Status'));const input=find(status,node=>node.type==='input');assert.equal(input.props.type,'checkbox');assert.equal(input.props.checked,false);input.props.onChange();assert.equal(opened,'Status');picker.props.onClose();assert.equal(clicked,2);
 const empty=React.createElement('table',{},table.props.children[0],React.createElement('tbody',{},React.createElement('tr',{},React.createElement('td',{colSpan:21},'No basket rows available.'))));assert.ok(find(component.BasketColumnTable({children:empty,hidden:['Status'],onOpen:()=>{}}),node=>node.props?.['aria-label']==='Choose basket columns'));
});

test('buy history hides squared-off trades and pins the surviving purchase beside Screener', () => {
 const {basketBuyHistory, basketBuyHoldings} = buyHistoryMath;
 const component = load('../components/BasketBuyHistory.tsx', {...buyHistoryDetails, Fragment:React.Fragment, Image:()=>null});
 const picker = load('../components/BasketColumnPicker.tsx',{
   Children:React.Children, Fragment:React.Fragment, cloneElement:React.cloneElement,
   isValidElement:React.isValidElement, Menu:()=>null,
 });
 const holding = {symbol:'ABC', quantity:0.5, average_price:80, market_price:75, market_change_percent:0.4};
 const listings = [{symbol:'ABC', exchange:'NASDAQ'}, {symbol:'NEW', exchange:'NYSE'}];
 const active = basketBuyHoldings({parse_status:'parsed', captured_at:end, holdings_count:1,
   reported_holdings_count:1, holdings:[holding]}, 'us', listings);
 assert.deepEqual([...active.keys()], ['NASDAQ:ABC']);
 const fill = (id, side, quantity, price, day, purchase_score) => ({
   id, side, quantity, price, trade_date:day, executed_at:day+'T15:00:00Z', purchase_score, purchase_score_count:1, exchange:'NASDAQ',
 });
 const trades = [
   fill('buy-old','BUY',0.25,65,'2026-10-26',50),
   fill('sale','SELL',0.25,85,'2026-10-28',null),
   {...fill('buy-recent','BUY',0.5,80,'2026-10-27',70), buy_screeners:['Bottom Fishing'],
     buy_screener_source:'saved_buy_signal', buy_signal_sequence:21},
 ];
 const account = active.get('NASDAQ:ABC');
 const history = basketBuyHistory(account, 75, trades);
 assert.equal(history.reconciled, true);
 assert.deepEqual(history.summary, {quantity:0.5, price:80, buyAmount:40,
   currentValue:37.5, profit:-2.5, netChange:-6.25, dayChange:null});
 assert.deepEqual(history.transactions.flatMap(row=>row.lots.map(lot=>lot.fill.id)), ['buy-recent']);
 assert.equal(history.transactions[0].metrics.profit, -2.5);
 assert.equal(basketBuyHistory(account, 75, [trades[2]]).primary.lots[0].fill.purchase_score, 70);
 const el = React.createElement;
 let toggled = false;
 const table = el('table',{},
   el('thead',{},el('tr',{},el('th',{},'Stock'),component.buyHistoryHeaders(true,'history-body',()=>{toggled=true;}),
     el('th',{},'Screener'),el('th',{},'Score'),el('th',{'data-column-label':'scorecard:technical'},'Technical'))),
   el('tbody',{},el('tr',{},el('td',{},'ABC'),component.buyHistoryCells(true,'USD',history.summary,undefined,true),
     el('td',{},'Swing Scan'),el('td',{},'84'),el('td',{},'75.00 / 100')),
     component.buyHistoryTransactionRows(history,'USD',['Swing Scan'])));
 const attachments = [component.buyHistoryColumns(true), {after:'Score', labels:['scorecard:technical']}];
 const tree = picker.BasketColumnTable({children:table, hidden:[], order:['Stock','Screener','Score'],
   attached:attachments, onOpen:()=>{}});
 const header = find(tree,node=>node.type==='thead').props.children[0];
 const labels = React.Children.toArray(header.props.children).map(cell=>cell.props['data-basket-column']);
 assert.deepEqual(labels.slice(0,8), ['Stock','Buy History','Buy Date','Buy Screener','Purchase Workflow','Purchase-time final score','Buy Qty','Buy Price']);
 assert.equal(labels[labels.indexOf('Screener')-1], '5-day mean of Workflow final score at the time of purchase');
 assert.equal(labels[labels.indexOf('Score')+1], 'scorecard:technical');
 const hiddenScore = picker.BasketColumnTable({children:table, hidden:['Score'], attached:attachments, onOpen:()=>{}});
 assert.equal(find(hiddenScore,n=>n.props?.['data-basket-column']==='scorecard:technical').props.hidden,true);
 const highlighted = React.Children.toArray(header.props.children).filter(cell => cell.props['data-buy-history-header']);
 assert.deepEqual(highlighted.map(cell => cell.props['data-basket-column']), labels.slice(2,labels.indexOf('Screener')));
 assert.equal(highlighted[0].props['data-buy-history-header'], 'start');
 assert.equal(highlighted.at(-1).props['data-buy-history-header'], 'end');
 const control = find(tree,node=>node.props?.['aria-label']==='Buy History');
 assert.equal(control.props['aria-expanded'], true);
 control.props.onClick();
 assert.equal(toggled, true);
 const buy = find(tree,node=>node.props?.['data-basket-detail']==='true');
 assert.equal(find(buy,node=>node.props?.['data-basket-column']==='Stock').props.children[0], 'Buy');
 assert.equal(find(buy,node=>node.props?.['data-basket-column']==='Screener').props.children[0].props.children, 'Swing Scan');
 assert.equal(find(buy,node=>node.props?.['data-basket-column']==='Buy Screener').props.title, 'Prior saved buy signal · Workflow #21');
 assert.match(find(buy,node=>node.props?.['data-basket-column']==='P&L').props.className, /text-red/);
 assert.equal(find(buy,node=>node.type==='input'), null);
});

test('US buy dates survive differences in fractional share rounding', () => {
 const holding = { listing:{symbol:'ABC',exchange:'NASDAQ'}, quantity:1.126345681,
   averagePrice:80, lastPrice:75, dayChange:0.4 };
 const older = {id:'older',side:'BUY',quantity:0.6,price:80,trade_date:'2026-10-27',executed_at:null};
 const recent = {id:'recent',side:'BUY',quantity:0.526345675,price:80,trade_date:'2026-12-10',executed_at:null};
 const history = buyHistoryMath.basketBuyHistory(holding, 75, [older,recent]);
 assert.equal(history.reconciled, true);
 assert.deepEqual(history.transactions.map(({lots})=>lots[0].fill.trade_date), ['2026-12-10','2026-10-27']);
 const missing = buyHistoryMath.basketBuyHistory(holding, 75, [older]);
 assert.ok(missing.transactions.some(({lots,metrics})=>!lots.length && metrics.quantity > 0.5));
});

test('FIFO groups remaining units by date and shows two-decimal weighted prices', () => {
 const {basketBuyHistory} = buyHistoryMath;
 const account = {listing:{symbol:'ABC',exchange:'NSE'}, quantity:14, averagePrice:135, lastPrice:160, dayChange:1};
 const fill = (id, side, quantity, price, day, time, exchange = 'NSE') => ({
   id, side, quantity, price, exchange, trade_date:day, executed_at:`${day}T${time}Z`,
   purchase_score:null, purchase_score_count:0,
 });
 const older = fill('old','BUY',20,100,'2026-05-26','04:00:00','BSE');
 const first = {...fill('first','BUY',7,130,'2026-06-15','04:00:00'),purchase_score:70,purchase_score_count:2,
   buy_screeners:['Swing Scan'],buy_screener_source:'prior_screener',buy_signal_sequence:10};
 const second = {...fill('second','BUY',7,140,'2026-06-15','06:00:00','BSE'),purchase_score:90,purchase_score_count:4,
   purchase_score_at:'2026-06-15T05:59:54Z',buy_screeners:['Swing Scan','CSV Screener'],
   buy_screener_source:'linked_order',buy_signal_sequence:11};
 const sale = fill('sold','SELL',22,155,'2026-12-01','04:00:00','BSE');
 const trades = [sale,second,older,first];
 const units = history => history.transactions.map(row => [row.lots.map(lot => lot.fill.id),row.metrics.quantity]);
 const partial = basketBuyHistory({...account,quantity:12,averagePrice:1630/12}, 160, trades);
 assert.deepEqual(units(partial), [[['second','first'],12]]);
 assert.deepEqual(partial.transactions[0].lots.map(lot => lot.quantity), [7,5]);
 assert.deepEqual(partial.transactions[0].metrics, {quantity:12,price:1630/12,buyAmount:1630,
   currentValue:1920,profit:290,netChange:100*290/1630,dayChange:1});
 assert.equal(partial.reconciled, true);
 const component = load('../components/BasketBuyHistory.tsx', {...buyHistoryDetails, Fragment:React.Fragment, Image:()=>null});
 const [day] = component.buyHistoryTransactionRows(partial,'INR',[]);
 const cell = label => find(day, node => node.props?.['data-column-label'] === label);
 assert.equal(cell('Buy Price').props.children, '₹135.83');
 assert.equal(cell('5-day mean of Workflow final score at the time of purchase').props.children, '81.66667');
 assert.match(JSON.stringify(cell('Buy Screener').props.children), /CSV Screener/);
 assert.match(cell('Buy Screener').props.title, /Pre-buy screener · Workflow #10/);
 assert.match(cell('Buy Screener').props.title, /Linked Cred-X order · Workflow #11/);
 assert.equal(cell('Stock').props.children[1].props.children, 'BSE / NSE');
 const excess = basketBuyHistory(account, 160, [{...sale,quantity:18},second,older,first]);
 assert.deepEqual(units(excess), [[['second','first'],14]]);
 assert.equal(excess.reconciled, false);
 const missing = basketBuyHistory({...account,quantity:17}, 160, trades);
 assert.deepEqual(units(missing), [[['second','first'],12],[[],5]]);
 assert.equal(missing.transactions[1].metrics.price, null);
 assert.equal(missing.transactions[1].metrics.profit, null);
 assert.equal(find(component.buyHistoryTransactionRows(missing,'INR',[])[1], row => row.props?.['data-column-label'] === 'Stock')
   .props.children[0], 'Buy details unavailable');
 assert.deepEqual(units(basketBuyHistory(account, 160, undefined)), []);
 assert.deepEqual(units(basketBuyHistory(account, 160, [])), [[[],14]]);
 const fractional = basketBuyHistory({...account,quantity:0.1}, 160, [
   {...older,quantity:0.3},{...sale,quantity:0.2},
 ]);
 assert.deepEqual(units(fractional), [[['old'],0.1]]);
});

test('Sell All and Trim retain exact-venue holding evidence without substituting it for target sizing',async()=>{
 const snapshot={holdings_count:3,captured_at:end,holdings:[{tradingsymbol:'HAL',exchange:'NSE',quantity:3,t1_quantity:1},{tradingsymbol:'HAL',exchange:'NSE',quantity:.5,t1_quantity:.5},{tradingsymbol:'HAL',exchange:'BSE',quantity:99,t1_quantity:0}]};
 const holding=math.kiteHoldingQuantity(snapshot,'HAL','NSE');assert.equal(holding.quantity,5);assert.equal(math.kiteHoldingQuantity(snapshot,'OTHER','NSE').quantity,0);assert.equal(math.kiteHoldingQuantity(null,'HAL','NSE'),null);assert.equal(math.kiteHoldingQuantity({...snapshot,holdings_count:4},'HAL','NSE'),null);assert.equal(math.kiteHoldingQuantity({...snapshot,holdings:[{...snapshot.holdings[0],quantity:NaN}],holdings_count:1},'HAL','NSE'),null);
 for(const action of ['Sell All','Trim']){
   const stock={symbol:'HAL',exchange:'NSE',action,score:-1,currentValue:1000,holdingQuantity:holding.quantity,holdingAsOf:holding.asOf,holdingSource:holding.source,ltp:200,ltpAsOf:end,ltpSource:'Kite exact venue',upstoxLtp:210,upstoxAsOf:end,upstoxSource:'Upstox exact venue',limitPrice:999};
   assert.equal(math.sellHoldingDisplay(stock).amount,1000);assert.equal(math.sellHoldingDisplay({...stock,ltp:null}).amount,1050);assert.equal(math.sellHoldingDisplay({...stock,ltp:null,upstoxLtp:null}).amount,null);assert.equal(math.sellHoldingDisplay({...stock,holdingQuantity:0}).amount,0);assert.equal(math.sellHoldingDisplay({...stock,holdingQuantity:null}).stocks,null);
   const h=hooks();const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:()=>Promise.resolve(history([observation(1,2)]))},createPortal:node=>node});const render=()=>{h.start();return component.useBasketDisplayCalculations(true,'india',[stock],10000,end,'Zerodha');};let state=render();assert.equal(find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Target Zerodha Stocks calculation'),null);h.flush();await tick();state=render();
   // Mean (-1 + 2)/2 = .5; capped target .095 × 10000 / 200 rounds to 5.
   // Choose assets 10000 and price 200 here; a separate matrix below proves divergence.
   const amount=find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Target Zerodha Amount calculation');assert.equal(amount.props.children,'₹1,000');amount.props.onClick();state=render();assert.equal(state.renderPopup().props.summary.label,'Calculated allocation amount');assert.equal(state.renderPopup().props.summary.value,'₹1,000');assert.match(JSON.stringify(state.renderPopup().props.children),/Current Holdings/);assert.match(JSON.stringify(state.renderPopup().props.children),/No Limit Price estimate/);

 }
 for(const action of ['Buy New','Add more','Hold'])assert.equal(math.sellHoldingDisplay({action,holdingQuantity:5,ltp:200}),null);
});

test('Upstox enabled flag comes from owner-scoped capabilities and is dismissed on scope change',async()=>{
 const h=hooks();const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{zerodhaDisplayQuotes:async()=>{throw new Error('prices unavailable');},zerodhaQuoteCapabilities:async()=>({upstox_ltp_enabled:true})},createPortal:node=>node});
 const render=(scope='owner-a')=>{h.start();return component.useBasketDisplayQuotes(true,'india',['NSE:ABC'],scope);};let state=render();assert.equal(state.upstoxEnabled,false);h.flush();await tick();state=render();assert.equal(state.upstoxEnabled,true);assert.equal(state.error,'prices unavailable');state=render('owner-b');assert.equal(state.upstoxEnabled,false);
});

test('column preferences survive the actual keyed basket close/reopen and snapshot remount',()=>{
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8'),ast=ts.createSourceFile('workflow.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
 const node=ast.statements.find(node=>ts.isFunctionDeclaration(node)&&node.name?.text==='ZerodhaBasketPreviewDialog');const preset=ast.statements.find(node=>ts.isVariableStatement(node)&&node.declarationList.declarations.some(d=>d.name.getText(ast)==='indmoneyBasketColumns')); const compiled=ts.transpileModule(`${preset.getText(ast)}\n${node.getText(ast)}\nexport {ZerodhaBasketPreviewDialog}`,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText;
 const h=hooks(),loaded={exports:{}};new Function('exports','require','useState','useEffect','useAuth','readBasketColumnLayout','writeBasketColumnLayout','emptyBasketColumnLayout','ScopedZerodhaBasketPreviewDialog',compiled)(loaded.exports,require,h.bindings.useState,h.bindings.useEffect,()=>({user:{id:71}}),sharedColumnBindings.emptyBasketColumnLayout,()=>{},sharedColumnBindings.emptyBasketColumnLayout,()=>null);
 const props={open:true,detailsData:{portfolioSnapshot:{captured_at:end}},basketBrokerLabel:'Zerodha',tradingViewMarket:'india'};
 const render=(changes={})=>{h.start();return loaded.exports.ZerodhaBasketPreviewDialog({...props,...changes});};let view=render();const firstKey=view.key;view.props.columnPreferences.toggle('Status');view=render({open:false});assert.notEqual(view.key,firstKey);assert.deepEqual(view.props.columnPreferences.hiddenColumns,['Status']);
 view=render();assert.deepEqual(view.props.columnPreferences.hiddenColumns,['Status']);view=render({detailsData:{portfolioSnapshot:{captured_at:'2026-10-30T12:00:00Z'}}});assert.deepEqual(view.props.columnPreferences.hiddenColumns,['Status']);
 view=render({basketBrokerLabel:'IndMoney',tradingViewMarket:'us'});assert.deepEqual(view.props.columnPreferences.hiddenColumns,['Consensus','Action','Side','Action New','Quoted LTP','Limit Price','Status']);view.props.columnPreferences.toggle('Amount');view=render();assert.deepEqual(view.props.columnPreferences.hiddenColumns,['Status']);
 view.props.columnPreferences.toggle('Status');assert.deepEqual(render().props.columnPreferences.hiddenColumns,[]);
});

test('Action New pills follow the displayed derived action and match Side colors',async()=>{
 for(const fixture of [{score:-1,current:200,action:'Sell All',tone:'bg-red-100 text-red-700'},{score:1,current:200,action:'Trim',tone:'bg-red-100 text-red-700'},{score:1,current:0,action:'Buy New',tone:'bg-emerald-100 text-emerald-700'},{score:1,current:10,action:'Add More',tone:'bg-emerald-100 text-emerald-700'},{score:1,current:95,action:'Hold',tone:'bg-slate-100 text-slate-700'}]){
  const h=hooks();const stock={symbol:'HAL',exchange:'NSE',action:'Hold',score:fixture.score,currentValue:fixture.current,ltp:100};const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:async()=>history([observation(1,fixture.score)])},createPortal:node=>node});const render=()=>{h.start();return component.useBasketDisplayCalculations(true,'india',[stock],1000,end,'Zerodha');};let state=render();h.flush();await tick();state=render();const pill=find(state.cells(stock),node=>node.type==='span'&&node.props.children===fixture.action);assert.ok(pill,fixture.action);assert.ok(pill.props.className.includes(fixture.tone));assert.match(pill.props.className,/rounded-full.*font-bold/);
 }
});

test('selection header keeps its checkbox and a usable picker label without visible All Stocks text',()=>{
 const workflow=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');assert.doesNotMatch(workflow,/<span>All Stocks<\/span>/);assert.match(workflow,/aria-label="Select or deselect all basket rows"/);
 const component=load('../components/BasketColumnPicker.tsx',{Children:React.Children,Fragment:React.Fragment,cloneElement:React.cloneElement,isValidElement:React.isValidElement,Menu:()=>null,BasketModalLayer:()=>null});const input=React.createElement('input',{type:'checkbox','aria-label':'Select all basket orders'});const table=React.createElement('table',{},React.createElement('thead',{},React.createElement('tr',{},React.createElement('th',{'data-column-label':'Selection'},input),React.createElement('th',{},'Status'))));assert.deepEqual(component.basketTableColumns(table),['Selection','Status']);const output=component.BasketColumnTable({children:table,hidden:[],onOpen:()=>{}});assert.ok(find(output,node=>node.type==='input'));assert.ok(find(output,node=>node.props?.['aria-label']==='Choose basket columns'));
});

test('action sizing uses signed fractional weight difference, nearest whole shares and a holdings cap',()=>{
 const base={totalAssets:10000,currentWeight:.1,targetWeight:.2,upstoxLtp:400,holdingQuantity:5};
 const buy=math.basketActionSizing(base);assert.equal(buy.rawStocks,2.5);assert.equal(buy.stocks,3);assert.equal(buy.amount,1200);assert.equal(buy.direction,'Buy');
 const sell=math.basketActionSizing({...base,currentWeight:.2,targetWeight:.1});assert.equal(sell.rawStocks,-2.5);assert.equal(sell.stocks,-3);assert.equal(sell.amount,-1200);
 const capped=math.basketActionSizing({...base,currentWeight:.9,targetWeight:.1,holdingQuantity:2.9});assert.equal(capped.stocks,-2);assert.equal(capped.sellCap,2);
 const zero=math.basketActionSizing({...base,currentWeight:.2,targetWeight:.2});assert.equal(zero.stocks,0);assert.equal(zero.amount,0);assert.equal(zero.direction,'Hold');
 assert.equal(math.basketActionSizing({...base,currentWeight:.200001,targetWeight:.2}).stocks,0);
 assert.deepEqual(base,{totalAssets:10000,currentWeight:.1,targetWeight:.2,upstoxLtp:400,holdingQuantity:5});
});

test('zero target sells all known holdings even without price; missing holdings are not invented',()=>{
 const base={totalAssets:10000,currentWeight:.5,targetWeight:0,upstoxLtp:null,holdingQuantity:5.5};
 const exit=math.basketActionSizing(base);assert.equal(exit.stocks,-5.5);assert.equal(exit.fullExit,true);assert.equal(exit.amount,null);
 assert.equal(math.basketActionSizing({...base,upstoxLtp:100}).amount,-550);
 assert.equal(math.basketActionSizing({...base,holdingQuantity:0}).stocks,0);
 assert.equal(math.basketActionSizing({...base,holdingQuantity:null,upstoxLtp:100}).stocks,null);
});

test('action sizing rejects missing, zero, invalid or overflowing inputs without price substitutes',()=>{
 const base={totalAssets:10000,currentWeight:.1,targetWeight:.2,upstoxLtp:100,holdingQuantity:5};
 for(const change of [{upstoxLtp:null},{upstoxLtp:0},{upstoxLtp:-1},{upstoxLtp:NaN},{totalAssets:null},{totalAssets:0},{currentWeight:null},{currentWeight:-1},{targetWeight:null},{targetWeight:20},{totalAssets:Number.MAX_VALUE,upstoxLtp:1e-300}])assert.equal(math.basketActionSizing({...base,...change}).stocks,null,JSON.stringify(change));
 assert.equal(math.basketActionSizing({...base,currentWeight:.5,holdingQuantity:null}).stocks,null);
 assert.equal(math.basketActionSizing({...base,currentWeight:.5,holdingQuantity:0}).stocks,0);
});

test('action columns are ordered before target columns and open reconciled Upstox-only stacked calculations',async()=>{
 for(const score of [1,-1]){
 const stock={symbol:'HAL',exchange:'NSE',action:'Trim',score,currentValue:500,holdingQuantity:5,holdingSource:'Kite exact venue',ltp:99,limitPrice:999,upstoxLtp:100,upstoxSource:'Upstox exact venue',upstoxAsOf:end};
 const h=hooks(),component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:async()=>history([observation(1,score)])},createPortal:node=>node});
 const render=()=>{h.start();return component.useBasketDisplayCalculations(true,'india',[stock],1000,end,'Zerodha',{portfolioValue:500,availableMargin:500});};let state=render();h.flush();await tick();state=render();
 const header=React.Children.toArray(state.headers.props.children).flatMap(n=>n?.props?.children&&n.type===React.Fragment?React.Children.toArray(n.props.children):[n]).filter(n=>n?.type==='th').map(n=>n.props.children);assert.deepEqual(header.slice(-4),['Action Zerodha Stocks','Action Zerodha Amount','Target Zerodha Stocks','Target Zerodha Amount']);
 for(const kind of ['Action Zerodha Stocks','Action Zerodha Amount']){
 const button=find(state.cells(stock),node=>node.props?.['aria-label']===`HAL ${kind} calculation`);assert.ok(button);button.props.onClick();state=render();assert.equal(state.renderPopup().props.title,kind);const calculation=state.renderPopup().props.calculation;assert.equal(calculation.price,100);assert.ok(calculation.stocks<=0);assert.ok(calculation.stocks>=-5);assert.equal(calculation.amount,calculation.stocks*100);if(score<0){assert.equal(calculation.fullExit,true);assert.equal(calculation.stocks,-5);}
 state.renderPopup().props.onClose();state=render();assert.equal(state.renderPopup(),null);
 }
 stock.upstoxSource='Kite';find(state.cells(stock),node=>node.props?.['aria-label']==='HAL Action Zerodha Amount calculation').props.onClick();state=render();assert.equal(state.renderPopup().props.calculation.amount,null);assert.equal(stock.ltp,99);assert.equal(stock.limitPrice,999);
 }
});

test('action popup explains fractions, sources, rounding and full exits using the shared accessible modal',()=>{
 const component=load('../components/BasketActionSizingPopup.tsx',{...math,BasketMetricPopup:()=>null});let closed=0;
 for(const target of [.2,0]){
 const calculation=math.basketActionSizing({totalAssets:1000,currentWeight:.5,targetWeight:target,upstoxLtp:100,holdingQuantity:5});
 const popup=component.BasketActionSizingPopup({title:'Action Zerodha Stocks',symbol:'HAL',exchange:'NSE',calculation,portfolioValue:500,availableMargin:500,snapshot:end,priceSource:'Upstox exact venue',priceAsOf:end,holdingSource:'Kite exact venue',onClose:()=>closed++});
 assert.equal(popup.props.wide,true);assert.match(popup.props.summary.value,/-/);const body=JSON.stringify(popup.props.children);assert.match(body,/fraction/);assert.match(body,/No Quoted LTP/);assert.match(body,/Orders unchanged/);assert.match(body,target===0?/without rounding/:/halves away from zero/);popup.props.onClose();
 }assert.equal(closed,2);
});

test('requested verbose basket notes are removed while selection and funding guards remain',()=>{
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');
 for(const text of ['Protected MARKET requires backend direct-order access','Using latest synced portfolio snapshot prices until the first quote refresh','Refresh updates the preview and the next basket payload only','Includes safety buffer','rows stay selected only when Final Score'])assert.ok(!source.includes(text),text);
 assert.ok(source.includes('No affordable BUY rows remain after refreshed margin and safety buffer'));
 const display=readFileSync(new URL('../components/BasketDisplayCalculations.tsx',import.meta.url),'utf8');assert.ok(!display.includes('Current displayed Score:'));
});


test('compact quote time uses exact 24-hour IST presentation across date boundaries',()=>{
 const cases=[
  ['2026-10-30T10:28:33Z','30 Oct: 15:58:33 IST'],
  ['2026-10-30T15:58:33+05:30','30 Oct: 15:58:33 IST'],
  ['2026-10-30 10:28:33','30 Oct: 15:58:33 IST'],
  ['2026-10-31T18:29:59Z','31 Oct: 23:59:59 IST'],
  ['2026-10-31T18:30:00Z','1 Nov: 00:00:00 IST'],
  ['2026-12-31T18:30:00Z','1 Jan: 00:00:00 IST'],
  ['2028-02-28T18:30:00Z','29 Feb: 00:00:00 IST'],
 ];
 for(const [raw,expected] of cases)assert.equal(dateMath.formatCompactQuoteTime(raw),expected);
 for(const raw of [null,undefined,'','invalid'])assert.equal(dateMath.formatCompactQuoteTime(raw),'Unavailable');
});

test('integer amount presentation rounds signed halves away from zero without changing calculation precision',()=>{
 for(const [raw,expected] of [[243.5,'₹244'],[-243.5,'-₹244'],[-.4,'₹0'],[243.49,'₹243']])assert.equal(math.formatBasketIntegerCurrency(raw),expected);
 assert.equal(math.formatBasketIntegerCurrency(243.5,true),'+₹244');assert.equal(math.formatBasketIntegerCurrency(null),'Unavailable');
});

test('zero targets remain zero with holdings/missing price while Units share signed Action quantity and popup',async()=>{
 for(const score of [-1,1]){
 const stock={symbol:'HAL',exchange:'NSE',action:'Sell All',score,currentValue:500,holdingQuantity:5,ltp:null,limitPrice:null,upstoxLtp:score<0?null:100,upstoxAsOf:end,upstoxSource:'Upstox fixture'};
 const h=hooks(),component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:async()=>history([observation(1,score)])},createPortal:n=>n});const render=()=>{h.start();return component.useBasketDisplayCalculations(true,'india',[stock],1000,end,'Zerodha');};let state=render();h.flush();await tick();state=render();
 if(score<0){for(const kind of ['Target Zerodha Stocks','Target Zerodha Amount']){const button=find(state.cells(stock),n=>n.props?.['aria-label']===`HAL ${kind} calculation`);assert.match(String(button.props.children),/0/);button.props.onClick();state=render();assert.match(state.renderPopup().props.summary.value,/0/);assert.match(state.renderPopup().props.summary.notice,/Zero Target/);state.renderPopup().props.onClose();state=render();}assert.equal(state.metrics(stock).actionSizing.stocks,-5);}
 const action=find(state.cells(stock),n=>n.props?.['aria-label']==='HAL Action Zerodha Stocks calculation'),units=state.units(stock,'Units action');assert.equal(units.props.children,action.props.children);
 for(let i=0;i<3;i++){state.units(stock,'Units action').props.onClick();state=render();assert.equal(state.renderPopup().props.title,'Action Zerodha Stocks');assert.equal(state.renderPopup().props.calculation.stocks,state.metrics(stock).actionSizing.stocks);state.renderPopup().props.onClose();state=render();assert.equal(state.renderPopup(),null);}
 }
});

test('Zerodha allocation distinguishes loading prices from missing prices', async () => {
  const stock = { symbol: 'HAL', exchange: 'NSE', isin: 'INE066F01020', score: -1, currentValue: 500,
    holdingQuantity: 5, ltp: null, limitPrice: null };
  const h = hooks();
  const component = load('../components/BasketDisplayCalculations.tsx', {
    ...h.bindings, ...math, apiService: { getBasketScoreHistory: async () => ({
      ...history([]), basis: 'workflow_final', workflow_finals: [{ sequence: 1, symbol: 'HAL', exchange: 'NSE', covered_at: end, score: 60 }],
    }) },
  });
  const render = (pending, listing = stock) => {
    h.start();
    return component.useBasketDisplayCalculations(true, 'india', [listing], 1000, end, 'Zerodha',
      { portfolioValue: 500, availableMargin: 500 }, 'issuer-v2', undefined, undefined, undefined, undefined, undefined, pending);
  };
  render(true);
  h.flush();
  await tick();
  const pending = render(true);
  assert.equal(pending.units(stock).props.children, 'Calculating…');
  assert.equal(find(pending.cells(stock), node => node.type === 'td' && node.props.children === 'Calculating…').props.children, 'Calculating…');
  assert.equal(render(false).units(stock).props.children, 'Unavailable');
  assert.equal(render(false).metrics(stock).target, 0.095);
});

test('Zerodha estimates size verified closes while leaving unassessed rows out', async () => {
  const priced = {symbol:'HAL', exchange:'NSE', isin:'INE066F01020', score:60,
    holdingQuantity:0, currentValue:0, ltp:null, limitPrice:null,
    referencePrice:{price:100, asOf:end, source:'NSE official closing price'}};
  const unassessed = {symbol:'KWIL', exchange:'BSE', isin:'INE070A01015', score:null,
    holdingQuantity:5, currentValue:500, ltp:null, limitPrice:null,
    referencePrice:{price:110, asOf:end, source:'BSE official closing price'}};
  const candidates = [priced, unassessed];
  const saved = new Map([['NSE:HAL', {status:'Complete', final:60}], ['BSE:KWIL', {status:'Unassessed', final:null}]]);
  const h = hooks();
  const {useBasketDisplayCalculations} = load('../components/BasketDisplayCalculations.tsx', {...h.bindings, ...math,
    apiService:{async getBasketScoreHistory({symbols}) { return {...history([]), symbols, basis:'workflow_final',
      workflow_finals:[{sequence:1,symbol:'HAL',exchange:'NSE',covered_at:end,score:60},
        {sequence:1,symbol:'KWIL',exchange:'BSE',covered_at:end,score:95}]}; }},
  });
  const render = (rows = candidates) => {
    h.start();
    return useBasketDisplayCalculations(true, 'india', rows, 10_000, end, 'Zerodha',
      {portfolioValue:500,availableMargin:9500}, 'issuer-v2', undefined, saved);
  };
  render(); h.flush(); await tick();
  const estimate = render();
  assert.equal(estimate.indiaBasis, 'reference');
  assert.equal(estimate.metrics(priced).target, .095);
  assert.equal(estimate.metrics(priced).actionSizing.stocks, 9);
  assert.equal(estimate.metrics(priced).actionSizing.amount, 900);
  assert.equal(estimate.metrics(unassessed).mean.score, 95);
  assert.equal(estimate.metrics(unassessed).target, null);
  assert.equal(estimate.metrics(unassessed).actionSizing.stocks, null);
  const live = {...priced, upstoxLtp:200, upstoxAsOf:end, upstoxSource:'Upstox fixture'};
  const current = render([live, unassessed]);
  assert.equal(current.indiaBasis, 'upstox');
  assert.equal(current.metrics(live).actionSizing.stocks, 4);
  assert.equal(current.metrics(live).actionSizing.amount, 800);
});

test('Action New group identity is independent of original Side/action and mismatched executable drafts fail closed',()=>{
 assert.equal(math.basketActionGroup('Hold',0,0),'No Action');
 assert.equal(math.basketActionGroup('Hold',.2,.2),'Hold');
 assert.equal(math.basketActionGroup(null,0,null),'Unavailable');
 assert.equal(math.basketActionGroup('Add More'),'Add more');assert.equal(math.basketActionGroup(null),'Unavailable');
 for(const [current,target,group]of[[500,0,'Sell All'],[500,.1,'Trim'],[0,.1,'Buy New'],[10,.1,'Add more'],[100,.1,'Hold']])assert.equal(math.basketActionGroup(math.weightComparison(current,1000,target).action),group);
 assert.equal(math.actionQuantityMatchesDraft(-5,'SELL',5),true);assert.equal(math.actionQuantityMatchesDraft(25,'BUY',25),true);for(const args of [[-5,'BUY',5],[25,'BUY',7],[null,'SELL',5],[0,'BUY',0],[-5,'SELL',2]])assert.equal(math.actionQuantityMatchesDraft(...args),false);
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');assert.match(source,/draftGroups\.get\(order\.id\) === action/);assert.match(source,/disabled=\{orderBlockers.length > 0\}/);assert.match(source,/After sales: <strong>/);
});

test('reordered and renamed table uses stable IDs for every cell and preserves selection controls',()=>{
 const component=load('../components/BasketColumnPicker.tsx',{Children:React.Children,Fragment:React.Fragment,cloneElement:React.cloneElement,isValidElement:React.isValidElement,Menu:()=>null,BasketModalLayer:()=>null});let rename;
 const table=React.createElement('table',{},React.createElement('thead',{},React.createElement('tr',{},React.createElement('th',{'data-column-label':'Selection'},React.createElement('input',{type:'checkbox'})),React.createElement('th',{},'Units'))),React.createElement('tbody',{},React.createElement('tr',{},React.createElement('td',{},'selected'),React.createElement('td',{},'-5'))));
 const output=component.BasketColumnTable({children:table,hidden:[],order:['Units','Selection'],names:{Units:'Trade size',Selection:'Choose rows'},onOpen:()=>{},onRequestRename:id=>rename=id});const head=find(output,n=>n.type==='tr');const cells=React.Children.toArray(head.props.children);assert.equal(cells[0].props['data-basket-column'],'Units');assert.equal(cells[0].props.children,'Trade size');assert.ok(find(cells[1],n=>n.type==='input'));cells[0].props.onContextMenu({preventDefault(){}});assert.equal(rename,'Units');
});

test('editable Units use positive suggestions, whole steps and reactive genuine-price amounts',()=>{
 assert.equal(draftMath.suggestedDraftUnits(-13),13);assert.equal(draftMath.suggestedDraftUnits(25),25);assert.equal(draftMath.suggestedDraftUnits(null),null);
 assert.equal(draftMath.stepDraftUnits(13,1),14);assert.equal(draftMath.stepDraftUnits(0,-1),0);assert.equal(draftMath.stepDraftUnits(null,1),1);assert.equal(draftMath.stepDraftUnits(3.5,-1),3);assert.equal(draftMath.stepDraftUnits(3.5,1),4);
 assert.equal(draftMath.editableDraftAmount(5,4853.7),24268.5);assert.equal(draftMath.editableDraftAmount(25,1185),29625);assert.ok(Math.abs(draftMath.editableDraftAmount(6,4853.7)-29122.2)<1e-9);assert.equal(draftMath.editableDraftAmount(0,null),null);
 for(const action of ['Sell All','Trim','Sell'])assert.equal(draftMath.draftDirection(action),'SELL');for(const action of ['Buy New','Add More','Buy'])assert.equal(draftMath.draftDirection(action),'BUY');assert.equal(draftMath.draftDirection('Hold'),null);
});

test('selection stays independent but every invalid draft is rejected before the Market boundary',()=>{
 const now=Date.parse(end),base={units:5,price:100,currentUnits:5,exchange:'NSE',draftContext:{action:'Sell All',suggestedUnits:5,source:'Upstox fixture',asOf:end}};
 assert.deepEqual(draftMath.editableDraftIssues(base,now),[]);
 for(const patch of [{units:0},{units:null},{units:1.5},{units:-1},{units:6},{price:null},{price:0},{exchange:'NYSE'},{currentUnits:null},{draftContext:{...base.draftContext,asOf:start}},{draftContext:{...base.draftContext,source:'Kite'}},{draftContext:{...base.draftContext,action:'Hold'}}])assert.ok(draftMath.editableDraftIssues({...base,...patch},now).length,JSON.stringify(patch));
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');const handler=source.slice(source.indexOf('const placeSelectedZerodhaBasketOrders ='),source.indexOf('const placeSelectedZerodhaBasketOrders =')+3200);assert.match(handler,/missingIds/);assert.match(handler,/editableDraftIssues/);assert.match(handler,/Market drafts require direct broker access/);assert.match(handler,/assertWholeShareOrdersReviewed/);assert.doesNotMatch(handler,/\.filter\(isWholeShareOrderSelectable\)/);
 const view=source.slice(source.indexOf('function ScopedZerodhaBasketPreviewDialog'),source.indexOf('function IndMoneySnapshotDialog'));assert.doesNotMatch(view,/>Buy Threshold<|Display Stocks \(Score range\)|visible selectable selected/);assert.match(view,/const visibleScore = \(_score: number \| null\) => true/);assert.match(view,/onPlaceOrder\(selectableRows/);assert.match(view,/Market<\/span>/);
});

test('draft Units popup distinguishes suggested calculation from manual positive edits',async()=>{
 const stock={symbol:'HAL',exchange:'NSE',action:'Sell All',score:-1,currentValue:500,holdingQuantity:5,ltp:null,upstoxLtp:100,upstoxAsOf:end,upstoxSource:'Upstox fixture'};
 const h=hooks(),component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:async()=>history([observation(1,-1)])},createPortal:n=>n});const render=()=>{h.start();return component.useBasketDisplayCalculations(true,'india',[stock],1000,end,'Zerodha');};let state=render();h.flush();await tick();state=render();
 for(let i=0;i<3;i++){const button=state.units(stock,'Units action',4);assert.equal(button.props.children,'4');assert.doesNotMatch(button.props.className,/underline|dotted/);button.props.onClick();state=render();assert.equal(state.renderPopup().props.draftUnits,4);assert.equal(state.renderPopup().props.calculation.stocks,-5);state.renderPopup().props.onClose();state=render();}
 assert.equal(state.renderDisclosure().props["aria-label"],"Allocation disclosure");assert.equal(state.showAll,true);
});

test('real submission handler rejects every invalid selection and reviews edited draft quantity without sending orders',async()=>{
 let error='',reviewed=null,confirms=0;const selected=new Set(['HAL','ONGC']);
 const send=callback('placeSelectedZerodhaBasketOrders',{useCallback:fn=>fn,...submissionSafety,scoreRevision:{finalId:21},basketSafety:{blockedReason:null},staleAfterBasketReconciliation:false,zerodhaBasketPlacing:false,zerodhaBasketLtpRefreshing:false,zerodhaBasketDetailsData:{portfolioSnapshot:null},portfolioParameterMargin:()=>1000,zerodhaOrderSubmissionBlockedReason:null,selectedZerodhaBasketIds:selected,zerodhaBasketOrders:[],zerodhaBasketSubmission:null,zerodhaExecutionMode:'direct_market',setZerodhaBasketError:value=>error=value,editableDraftIssues:draftMath.editableDraftIssues,stockIdentity:math.stockIdentity,compareZerodhaBasketOrdersByScore:()=>0,assertWholeShareOrdersReviewed:()=>{},getIndiaMarketStatus:()=>({open:true,label:'offline market fixture'}),chunkZerodhaBasketOrders:orders=>{reviewed=orders;return[orders];},window:{alert(){},confirm(){confirms++;return false;}},apiService:new Proxy({},{get(){throw new Error('Provider/order operation forbidden in offline test');}})});
 const context={action:'Sell All',suggestedUnits:5,source:'Upstox fixture',asOf:new Date().toISOString()};const rows=[{id:'HAL',symbol:'HAL',exchange:'NSE',units:0,currentUnits:5,price:100,side:'SELL',draftContext:context},{id:'ONGC',symbol:'ONGC',exchange:'NSE',units:3,currentUnits:3,price:null,side:'SELL',draftContext:context}];
 await send(rows);assert.match(error,/HAL/);assert.match(error,/ONGC/);assert.equal(confirms,0);assert.equal(selected.size,2);
 await send(rows.slice(0,1));assert.match(error,/missing.*ONGC/);
 error='';const valid=rows.map(row=>({...row,units:row.id==='HAL'?4:2,price:100}));await send(valid);assert.equal(error,'');assert.equal(confirms,1);assert.equal(reviewed[0].units,4);assert.equal(reviewed[1].units,2);assert.equal(selected.size,2);
});

test('closed-market explanation follows the existing protected Market route without an AMO promise',()=>{
 const notice=load('../components/BasketMarketClosedNotice.tsx');
 for(const mode of ['direct_market','publisher_limit']){
  assert.match(notice.basketClosedMarketMessage(mode),/regular market appears closed now/);
  assert.match(notice.basketClosedMarketMessage(mode),/regular market hours/);
  assert.doesNotMatch(notice.basketClosedMarketMessage(mode),/submitted as Zerodha AMO/);
 }
 const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');
 const ast=ts.createSourceFile('market.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX),names=['INDIA_MARKET_TIME_ZONE','INDIA_MARKET_OPEN_MINUTES','INDIA_MARKET_CLOSE_MINUTES'];
 const text=ast.statements.filter(n=>ts.isFunctionDeclaration(n)?n.name?.text==='getIndiaMarketStatus':ts.isVariableStatement(n)&&n.declarationList.declarations.some(d=>names.includes(d.name.getText(ast)))).map(n=>n.getText(ast)).join('\n');
 const code=ts.transpileModule(text+'\nexport {getIndiaMarketStatus};',{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const out={};new Function('exports',code)(out);
 assert.equal(out.getIndiaMarketStatus(new Date('2026-10-31T06:00:00Z')).open,false); // app's Saturday rule
 for(const [time,open] of [['03:44',false],['03:45',true],['10:00',true],['10:01',false]])assert.equal(out.getIndiaMarketStatus(new Date('2026-10-30T'+time+':00Z')).open,open);
 assert.match(source,/zerodhaExecutionMode !== 'direct_market' \|\| !getIndiaMarketStatus\(\)\.open/);
});


test('nullable Kite exposure cannot become known units or popup asset totals', () => {
  const base = { captured_at: '2026-10-20T14:49:00Z', holdings_count: 1, available_margin: 0, holdings: [{ tradingsymbol: 'SYNTH', exchange: 'NSE', quantity: 0, t1_quantity: 0, last_price: 0 }] };
  assert.equal(math.kiteHoldingQuantity(base, 'SYNTH', 'NSE').quantity, 0);
  for (const field of ['quantity', 't1_quantity', 'last_price']) {
    const snapshot = { ...base, holdings: [{ ...base.holdings[0], [field]: null }] };
    assert.equal(math.kiteWeightContext(snapshot).totalAssets, null);
    if (field !== 'last_price') assert.equal(math.kiteHoldingQuantity(snapshot, 'SYNTH', 'NSE'), null);
  }
});

test('Audit7 F03 settled saved value and exposure denominator remain distinct',()=>{
 const snapshot={captured_at:end,holdings_count:1,available_margin:300,holdings_market_value:1000,holdings:[{exchange:'NSE',tradingsymbol:'SYNTHETIC',quantity:10,t1_quantity:2,last_price:100,market_value:1000}]};
 const before=JSON.stringify(snapshot), context=math.kiteWeightContext(snapshot);
 assert.equal(context.values.get('NSE:SYNTHETIC'),1200);
 assert.equal(context.portfolioValue,1200);assert.equal(context.totalAssets,1500);
 assert.equal(math.weightComparison(1200,context.totalAssets,0.8).current,0.8);
 assert.equal(math.weightComparison(1200,context.totalAssets,0.8).difference,0);
 assert.equal(JSON.stringify(snapshot),before);
 for(const patch of [{quantity:0,t1_quantity:2},{quantity:0,t1_quantity:0},{quantity:10,t1_quantity:0}]){
  const holding={...snapshot.holdings[0],...patch};const value=(patch.quantity+patch.t1_quantity)*100;
  const result=math.kiteWeightContext({...snapshot,holdings:[holding]});assert.equal(result.portfolioValue,value);assert.equal(result.totalAssets,value+300);
 }
 for(const patch of [{t1_quantity:undefined},{quantity:null},{last_price:NaN},{t1_quantity:-1}]){
  assert.equal(math.kiteWeightContext({...snapshot,holdings:[{...snapshot.holdings[0],...patch}]}).valid,false);
 }
 assert.equal(math.kiteWeightContext({...snapshot,holdings_count:2}).valid,false);
 assert.equal(math.kiteWeightContext(null).valid,false);
});

test('allocation disclosure preserves caps and exposes rounded exposure, residual and unknown provenance',()=>{
 const weights=math.allocateDisplayScores([{key:'A',score:3},{key:'B',score:2}],math.defaultDisplayParameters()).weights;
 const amounts=[...weights.values()].map(w=>math.brokerDisplayAllocation(w,1000,60,'india').amount);
 assert.deepEqual(amounts,[120,120]);
 assert.deepEqual(math.allocationDisclosure(weights,amounts,1000,true),{weight:.19,residualWeight:.81,roundedAmount:240,roundedResidual:760});
 assert.deepEqual(math.allocationDisclosure(weights,[120,null],1000,true),{weight:.19,residualWeight:.81,roundedAmount:null,roundedResidual:null});
 assert.deepEqual(math.allocationDisclosure(weights,amounts,1000,false),{weight:null,residualWeight:null,roundedAmount:null,roundedResidual:null});
 assert.equal(math.allocationDisclosure(weights,amounts,null,true).roundedAmount,null);
 assert.deepEqual(math.allocationDisclosure(new Map(),[],0,true),{weight:0,residualWeight:1,roundedAmount:0,roundedResidual:0});
 assert.equal(math.allocationDisclosure(weights,[Infinity,120],1000,true).roundedAmount,null);
 assert.equal(math.allocationDisclosure(new Map([['A',.95]]),[120],100,true).roundedResidual,-20);
});
test('disclosure table and popup share totals; missing, interrupted, repeated and error history stay unavailable',async()=>{
 const h=hooks(),pending=[];
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:()=>new Promise((resolve,reject)=>pending.push({resolve,reject}))},createPortal:n=>n,document:{body:{}}});
 const stocks=[{symbol:'HAL',exchange:'NSE',score:2,ltp:60}];
 const render=(open=true)=>{h.start();return component.useBasketDisplayCalculations(open,'india',stocks,1000,end,'Zerodha',{portfolioValue:650,availableMargin:350});};
 let state=render();
 assert.match(JSON.stringify(state.renderDisclosure(-50)),/₹600.00 \(60.00%\)/);
 assert.match(JSON.stringify(state.renderDisclosure(-50)),/₹400.00 \(40.00%\)/);
 assert.match(JSON.stringify(state.renderDisclosure(100)),/₹750.00 \(75.00%\)/);
assert.match(JSON.stringify(state.renderDisclosure()),/Unavailable/);h.flush();
 pending.shift().resolve(history([observation(1,2)]));await tick();state=render();assert.match(JSON.stringify(state.renderDisclosure()),/88.00%/);assert.match(JSON.stringify(state.renderDisclosure()),/120/);
 find(state.cells(stocks[0]),n=>n.props?.['aria-label']==='HAL Target Weight calculation').props.onClick();state=render();assert.match(JSON.stringify(state.renderPopup()),/88.00%/);
 state=render(false);h.flush();assert.match(JSON.stringify(state.renderDisclosure()),/Unavailable/);
 state=render();h.flush();assert.match(JSON.stringify(state.renderDisclosure()),/Unavailable/);pending.shift().reject(new Error('fixture unavailable'));await tick();state=render();assert.match(JSON.stringify(state.renderDisclosure()),/Unavailable/);
 state.retry();state=render();h.flush();pending.shift().resolve({...history([observation(1,2)]),truncated:true});await tick();state=render();assert.match(JSON.stringify(state.renderDisclosure()),/Unavailable/);
 state.retry();state=render();h.flush();pending.shift().resolve(history([]));await tick();state=render();assert.match(JSON.stringify(state.renderDisclosure()),/Unavailable/);
 state.retry();state=render();h.flush();pending.shift().resolve(history([observation(1,0)]));await tick();state=render();assert.match(JSON.stringify(state.renderDisclosure()),/100.00%/);assert.match(JSON.stringify(state.renderDisclosure()),/₹0.00/);
});

const syntheticHistory = rows => ({...history(rows), symbols:['SYNTHF10'], observations:rows.map(row=>({...row,symbol:'SYNTHF10'}))});

test('F10 target cells, summary and details agree for original sell rows across partial and missing inputs',async()=>{
 for(const action of ['Sell All','Trim']) for(const fixture of [
  {ltp:100,holdingQuantity:20,assets:10000,expectedStocks:10,expectedAmount:1000},
  {ltp:100,holdingQuantity:0,assets:10000,expectedStocks:10,expectedAmount:1000},
  {ltp:100,holdingQuantity:null,assets:10000,expectedStocks:10,expectedAmount:1000},
  {ltp:null,holdingQuantity:20,assets:10000,expectedStocks:null,expectedAmount:null},
  {ltp:null,limitPrice:200,holdingQuantity:20,assets:10000,expectedStocks:5,expectedAmount:1000},
  {ltp:100,holdingQuantity:20,assets:null,expectedStocks:null,expectedAmount:null},
  {ltp:100,holdingQuantity:20,assets:0,expectedStocks:0,expectedAmount:0},
 ]){
  const stock={symbol:'SYNTHF10',exchange:'NSE',action,score:2,currentValue:2000,holdingAsOf:end,holdingSource:'Synthetic exact venue',ltpAsOf:end,ltpSource:'Synthetic quote',...fixture};const original=JSON.stringify(stock);
  const h=hooks();let resolve;const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:()=>new Promise(r=>resolve=r)}});
  const render=(open=true)=>{h.start();return component.useBasketDisplayCalculations(open,'india',[stock],fixture.assets,end,'Zerodha');};let state=render();h.flush();resolve(syntheticHistory([observation(1,2,{run_status:'partial',completed:false,eligible:true})]));await tick();state=render();
  assert.equal(state.metrics(stock).target,.095);
  assert.equal(state.metrics(stock).shown?.stocks??null,fixture.expectedStocks);assert.equal(state.metrics(stock).shown?.amount??null,fixture.expectedAmount);
  for(const kind of ['Target Zerodha Stocks','Target Zerodha Amount']){
   const button=find(state.cells(stock),n=>n.props?.['aria-label']===`SYNTHF10 ${kind} calculation`);
   const expected=kind.endsWith('Stocks')?fixture.expectedStocks===null?'Unavailable':String(fixture.expectedStocks):fixture.expectedAmount===null?'Unavailable':math.formatBasketIntegerCurrency(fixture.expectedAmount);
   assert.equal(button.props.children,expected);button.props.onClick();state=render();assert.equal(state.renderPopup().props.summary.value,expected);assert.match(JSON.stringify(state.renderPopup().props.children),/Target Zerodha Stocks = ROUND/);assert.match(JSON.stringify(state.renderPopup().props.children),/Current holdings are separate from Target sizing/);state.renderPopup().props.onClose();state=render();
  }
  render(false);h.flush();assert.equal(render(false).popupOpen,false);assert.equal(JSON.stringify(stock),original);h.unmount();
 }
});


test('F10 interrupted, stale, failed and truncated history never substitutes holdings for targets',async()=>{
 const stock={symbol:'SYNTHF10',exchange:'NSE',action:'Trim',score:2,ltp:100,holdingQuantity:20};const h=hooks(),pending=[];
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:()=>new Promise((resolve,reject)=>pending.push({resolve,reject}))}});
 const render=(open=true)=>{h.start();return component.useBasketDisplayCalculations(open,'india',[stock],10000,end,'Zerodha');};
 const absent=state=>{assert.equal(state.metrics(stock).shown,null);assert.equal(find(state.cells(stock),n=>n.props?.['aria-label']==='SYNTHF10 Target Zerodha Stocks calculation'),null);};
 let state=render();h.flush();absent(state);const stale=pending.shift();render(false);h.flush();render();h.flush();stale.resolve(syntheticHistory([observation(1,2)]));await tick();absent(render());
 pending.shift().reject(new Error('Synthetic history failure'));await tick();state=render();assert.equal(state.error,'Synthetic history failure');absent(state);
 state.retry();render();h.flush();pending.shift().resolve({...syntheticHistory([observation(2,2)]),truncated:true});await tick();absent(render());h.unmount();
});


test('USD formulas retain fractions, subtract invested cost, and preserve missing inputs', () => {
 const r=math.indmoneyActionSizing(9.5/100,1050,75,400);assert.equal(r.targetAmount,99.75);assert.equal(r.targetStocks,.249375);assert.equal(r.amount,24.75);assert.equal(r.stocks,.061875);
 assert.equal(math.indmoneyActionSizing(.1,1000,140,80).stocks,-.5);assert.equal(math.indmoneyActionSizing(0,1000,140,80).stocks,-1.75);assert.equal(math.indmoneyActionSizing(0,0,0,80).stocks,0);
 for(const v of [null,NaN,Infinity,-1]){assert.equal(math.indmoneyActionSizing(.1,v,75,400).amount,null);assert.equal(math.indmoneyActionSizing(.1,1000,v,400).amount,null);assert.equal(math.indmoneyActionSizing(.1,1000,75,v).stocks,null);}
 assert.equal(math.indmoneyActionSizing(.1,1000,75,0).stocks,null);assert.equal(math.indmoneyActionSizing(null,1000,75,400).targetAmount,null);assert.equal(math.indmoneyActionSizing(.1,1000,null,null).targetAmount,100);assert.equal(math.indmoneyActionSizing(9.5,1000,0,400).targetAmount,null);
 assert.equal(math.brokerDisplayAllocation(.095,67545,243,'india').amount,6318);
});
test('US holdings require unique explicit listing and complete snapshot; generic US is not a second holding',()=>{
 const holding={symbol:'ABC',current_value:120,invested_value:100,quantity:.5};const snap={parse_status:'parsed',captured_at:end,holdings_count:1,reported_holdings_count:1,holdings:[holding]},listing={symbol:'ABC',exchange:'NASDAQ'};
 assert.deepEqual(math.indmoneyHolding(snap,'ABC','NASDAQ',[listing]),{currentValue:120,investedValue:100,quantity:.5});
 for(const venue of ['US','NYSE'])assert.equal(math.indmoneyHolding(snap,'ABC',venue,[listing]),null);
 for(const venue of ['US','NYSE'])assert.equal(math.indmoneyHolding(snap,'ABC','NASDAQ',[listing,{symbol:'ABC',exchange:venue}]),null);
 assert.equal(math.indmoneyHolding({...snap,holdings_count:2},'ABC','NASDAQ',[listing]),null);assert.equal(math.indmoneyHolding({...snap,holdings_count:2,reported_holdings_count:2,holdings:[holding,holding]},'ABC','NASDAQ',[listing]),null);
 assert.deepEqual(math.indmoneyHolding({...snap,holdings:[],holdings_count:0,reported_holdings_count:0},'ABC','NASDAQ',[listing]),{currentValue:0,investedValue:0,quantity:0});
});
test('unconfigured Alpaca quote adapter fails closed without Google Finance or India APIs',async()=>{
 const h=hooks();let forbidden=0,reads=0;const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{indmoneyDisplayQuotes:async()=>{reads++;return {provider:'Alpaca',feed:'iex',quotes:[],missing:[{instrument:'NASDAQ:ABC',reason:'Alpaca IEX display data is not configured for this owner'}]};},zerodhaDisplayQuotes:()=>{forbidden++;},indmoneyUsCurrentPrices:()=>{forbidden++;}}});const render=()=>{h.start();return component.useBasketDisplayQuotes(true,'us',['NASDAQ:ABC']);};render();h.flush();await tick();const result=render();assert.equal(reads,1);assert.equal(forbidden,0);assert.deepEqual(result.quotes,[]);assert.match(result.error,/not configured/);assert.equal(result.loading,false);
});

test('US basket refreshes IEX quotes automatically and keeps last known prices at their original timestamp',async()=>{
 const h=hooks();
 const checked=Date.parse(end);
 let now=checked+3600000, reads=0; // The device clock is an hour ahead of the server.
 class DeviceDate extends Date { static now(){return now;} }
 const makeQuote=(instrument,age,price)=>({instrument,provider:'Alpaca',feed:'iex',currency:'USD',
   listing_mic:'XNYS',security_id:'fixture:'+instrument,share_class:'common',price,
   as_of:new Date(checked-age).toISOString(),received_at:end,stale:age>120000,source:'US vendor Alpaca fixture',session:'regular'});
 const trade=makeQuote('NYSE:AAA',110000,40), oldTrade=makeQuote('NYSE:BBB',180000,50);
 const midpoint=(instrument,price)=>({...makeQuote(instrument,100000,price),price_kind:'bid_ask_midpoint'});
 let response={provider:'Alpaca',feed:'iex',checked_at:end,quotes:[trade,oldTrade,makeQuote('NYSE:CCC',180000,60)],
   quote_estimates:[midpoint('NYSE:AAA',41),midpoint('NYSE:BBB',51),midpoint('NYSE:DDD',71)],
   missing:[{instrument:'NYSE:DDD',reason:'IEX trade unavailable'}]};
 let signal;
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,Date:DeviceDate,
   apiService:{indmoneyDisplayQuotes:async(_keys,requestSignal)=>{reads++;signal=requestSignal;return response;}}});
 const render=()=>{h.start();const state=component.useBasketDisplayQuotes(true,'us',['NYSE:AAA','NYSE:BBB','NYSE:CCC','NYSE:DDD']);h.flush();return state;};
 render();await tick();let state=render();
 const row=(key)=>state.vendorQuotes.find(item=>item.instrument==='NYSE:'+key);
 assert.equal(row('AAA').price,40);
 assert.equal(row('BBB').price,51);
 assert.equal(row('CCC').stale,true);
 assert.equal(row('DDD').price,71);
 assert.equal(state.error,undefined);
 const runTimer=delay=>{
   const entry=[...h.timers].find(([,timer])=>timer.delay===delay);
   assert.ok(entry,`expected ${delay}ms timer`);
   h.timers.delete(entry[0]);
   entry[1].callback();
 };
 now+=10000;runTimer(10000);state=render();
 assert.equal(row('AAA').price,41);
 now+=10000;runTimer(10000);state=render();
 assert.equal(row('BBB').price,50);
 assert.equal(row('BBB').stale,true);
 assert.equal(row('DDD').stale,true);
 assert.equal(reads,1);
 response={...response,quotes:[],quote_estimates:[],missing:[{instrument:'NYSE:BBB',reason:'IEX trade unavailable'}]};
 now+=10000;runTimer(30000);await tick();state=render();
 assert.equal(reads,2);
 assert.equal(row('BBB').as_of,oldTrade.as_of);
 assert.equal(row('BBB').stale,true);
 const refreshedAt=new Date(checked+60000).toISOString();
 response={...response,checked_at:refreshedAt,quotes:[{...oldTrade,price:52,as_of:refreshedAt,received_at:refreshedAt,stale:false}],missing:[]};
 now+=30000;runTimer(30000);await tick();state=render();
 assert.equal(reads,3);
 assert.equal(row('BBB').price,52);
 assert.equal(row('BBB').stale,false);
 h.unmount();
 assert.equal(signal.aborted,true);
 assert.equal(h.timers.size,0);
});

test('US shared columns and calculation dialogs use exact USD formulas and relocate score context',async()=>{
 const stock={symbol:'ABC',exchange:'NASDAQ',score:2,action:'Buy New',currentValue:20,investedValue:75,ltp:900,vendorLtp:400,vendorAsOf:end,vendorSource:'US vendor fixture'};
 const data={...history([{...observation(1,2),symbol:'ABC',exchange:'NASDAQ'}]),market:'us',symbols:['ABC']};
 const h=hooks();const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:async()=>data}});const render=()=>{h.start();return component.useBasketDisplayCalculations(true,'us',[stock],1050,end,'Indmoney',{portfolioValue:1000,availableMargin:50});};
 render();h.flush();await tick();let state=render();const headers=React.Children.toArray(state.headers.props.children).map(n=>n.props.children);
 assert.deepEqual(headers,['Historical Weighted Score','Current Weight','Target Weight','Weight Difference','Action New','Action Indmoney Stocks','Action Indmoney Amount','Target Indmoney Stocks','Target Indmoney Amount']);
 assert.equal(state.metrics(stock).actionSizing.amount,24.75);assert.equal(state.metrics(stock).actionSizing.stocks,.061875);assert.equal(state.metrics(stock).pricing.price,400,'snapshot price is never used for USD target sizing');
 assert.equal(find(state.cells(stock),n=>n.type===sharedColumnBindings.AllocationScoreContext),null);
 for(const kind of ['Action Indmoney Stocks','Target Indmoney Amount','Historical Weighted Score']){
  find(state.cells(stock),n=>n.props?.['aria-label']===`ABC ${kind} calculation`).props.onClick();state=render();assert.ok(state.popupOpen);assert.equal(state.renderPopup().props.title,kind);if(kind==='Historical Weighted Score')assert.ok(find(state.renderPopup(),n=>n.type===sharedColumnBindings.AllocationScoreContext));state.renderPopup().props.onClose();state=render();assert.equal(state.popupOpen,false);
 }
 const ambiguous={...stock,exchange:'US'};h.start();const invalid=component.useBasketDisplayCalculations(true,'us',[stock,ambiguous],1050,end,'Indmoney');assert.equal(invalid.metrics(stock).target,null);
});
test('fractional USD draft step preserves the fractional remainder and India keeps its existing step',()=>{
 const component=load('../components/BasketDraftUnits.tsx',{...draftMath});let value;
 const render=fractional=>component.BasketDraftUnits({symbol:'ABC',action:'Buy New',units:.25,fractional,onChange:n=>{value=n;},children:'quantity'});
 find(render(true),n=>n.props?.['aria-label']==='Increase ABC draft Units').props.onClick();assert.equal(value,1.25);
 find(render(true),n=>n.props?.['aria-label']==='Decrease ABC draft Units').props.onClick();assert.equal(value,0);
 find(render(false),n=>n.props?.['aria-label']==='Increase ABC draft Units').props.onClick();assert.equal(value,1);
});

test('verified US aliases contribute original historical observations once without rewriting saved identities',()=>{
 const original={...history([observation(1,2,{symbol:'ABC',exchange:'US'}),observation(1,2,{symbol:'ABC',exchange:'NASDAQ'}),observation(2,1,{symbol:'ABC',exchange:'NASDAQ'})]),market:'us',symbols:['ABC']},before=structuredClone(original);
 const proof={securityId:'synthetic:ABC:common:XNAS',exchangeAliases:['US']};const result=math.historicalMean(original,'ABC','NASDAQ',undefined,proof);
 assert.equal(result.rows.length,2);assert.equal(result.score,1.5);assert.equal(result.rows[0].exchange,'US');assert.deepEqual(original,before);
 assert.equal(math.historicalMean(original,'ABC','NASDAQ').rows.length,2,'without verified proof only explicit NASDAQ observations count');
 const conflicting={...original,observations:[observation(1,2,{symbol:'ABC',exchange:'US',action:'Buy New'}),observation(1,-2,{symbol:'ABC',exchange:'NASDAQ',action:'Sell All'}),observation(2,1,{symbol:'ABC',exchange:'NASDAQ'})]};
 const rejected=math.historicalMean(conflicting,'ABC','NASDAQ',undefined,proof);assert.equal(rejected.score,1);assert.equal(rejected.rows.length,1);assert.equal(rejected.excludedRows.length,2);assert.match(rejected.excludedRows[0].reason,/Conflicting saved alias/);
});

test('saved US basket uses its source-run cutoff and keeps verified US history in the mean', async () => {
 const h = hooks(), pending = [];
 const component = load('../components/BasketDisplayCalculations.tsx', {
   ...h.bindings, ...math,
   apiService: {getBasketScoreHistory: params => new Promise(resolve => pending.push({params, resolve}))},
 });
 const stock = {symbol:'SMCI', exchange:'NASDAQ', score:-2.22, ltp:20,
   verifiedUsIdentity:{securityId:'smci',exchangeAliases:['US']},
   scoreSources:[{runId:462,createdAt:end,completed:false,status:'partial',market:'us'}]};
 const render = () => { h.start(); return component.useBasketDisplayCalculations(true,'us',[stock],1000,end,'IndMoney'); };
 render(); h.flush();
 assert.equal(Date.parse(pending[0].params.as_of), Date.parse(end));
 pending[0].resolve({...history([observation(461,-1.78,{symbol:'SMCI',exchange:'US'})]), market:'us',symbols:['SMCI']});
 await tick();
 const state = render();
 const value = name => find(state.cells(stock), n=>n.props?.['aria-label'] === 'SMCI '+name+' calculation').props.children;
 assert.equal(Number(value('Historical Weighted Score')), -2);
 assert.match(String(value('Target Weight')), /^0(?:\.0+)?%$/);
});

test('India stale score diagnostics identify actual source window without admitting old scores',async()=>{
 const h=hooks(),pending=[];
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,apiService:{getBasketScoreHistory:params=>new Promise(resolve=>pending.push({params,resolve}))}});
 const stock={symbol:'HAL',exchange:'NSE',score:2,ltp:100,scoreSources:[{runId:42,createdAt:'2026-10-20T12:00:00Z',completed:true,market:'india'}]};
 const render=(open=true)=>{h.start();return component.useBasketDisplayCalculations(open,'india',[stock],1000,end,'Zerodha');};
 render();h.flush();assert.equal(pending[0].params.as_of,undefined,'India current window must not silently move backwards');pending.shift().resolve(history([]));await tick();let state=render();
 assert.equal(state.metrics(stock).target,null);assert.equal(state.metrics(stock).mean.score,null);
 const notice=find(state.renderDisclosure(),n=>n.props?.['aria-label']==='Unavailable score reasons');assert.ok(notice);assert.match(JSON.stringify(notice),/Run #42: recorded 2026-10-20T12:00:00Z/);assert.match(JSON.stringify(notice),/too old/);assert.match(JSON.stringify(notice),/not zero or a recommendation to sell/);
 state.retry();render();h.flush();pending.shift().resolve(history([observation(50,2)]));await tick();state=render();assert.equal(find(state.renderDisclosure(),n=>n.props?.['aria-label']==='Unavailable score reasons'),null,'resolved score must remove the stale warning');assert.equal(state.metrics(stock).mean.score,2);
 render(false);h.flush();assert.equal(find(render(false).renderDisclosure(),n=>n.props?.['aria-label']==='Unavailable score reasons'),null);
});

test('score source diagnostics distinguish provenance, status and timestamps without changing data',()=>{
 const source={runId:42,createdAt:end,completed:false,status:'failed',market:'india'},before=structuredClone(source);
 assert.match(math.scoreSourceIssues(history([]),[source]).join(' '),/status failed/);
 assert.match(math.scoreSourceIssues(history([]),[{...source,completed:true,market:null}]).join(' '),/market provenance/);
 assert.match(math.scoreSourceIssues(history([]),[{...source,createdAt:'invalid'}]).join(' '),/timestamp is unavailable/);
 assert.match(math.scoreSourceIssues(history([]),[]).join(' '),/No saved source-run provenance/);
 assert.deepEqual(math.scoreSourceIssues(history([]),[{...source,status:'partial'}]),[]);
 assert.deepEqual(source,before);
});

test('quote effect fixture owns polling timers, visibility listeners and aborted request cycles',async()=>{
 const h=hooks(),pending=[];let now=0;
 const FakeDate=class extends Date {static now(){return now;}};
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,Date:FakeDate,apiService:{zerodhaDisplayQuotes:(keys,signal)=>new Promise((resolve,reject)=>pending.push({keys,signal,resolve,reject}))}});
 const render=(open=true,scope='a',keys=['NSE:AAA'])=>{h.start();return component.useBasketDisplayQuotes(open,'india',keys,scope);};
 const finish=async request=>{request.resolve({quotes:[],missing:[],upstox_quotes:[]});await tick();};
 render();h.flush();assert.equal(h.listeners.size,1);assert.equal(pending.length,1);assert.equal(h.timers.size,0);
 h.visibility('hidden');await finish(pending[0]);assert.equal(h.timers.size,0,'hidden completion cannot restart polling');
 now=30000;h.visibility('visible');assert.equal(pending.length,2);assert.equal(h.timers.size,0);
 now=210000;await finish(pending[1]);assert.equal([...h.timers.values()][0].delay,30000);
 h.visibility('hidden');assert.equal(h.timers.size,0);now+=10000;h.visibility('visible');assert.equal([...h.timers.values()][0].delay,20000,'visibility retains remaining interval');
 now+=20000;assert.equal(h.fireTimer(),20000);assert.equal(pending.length,3);h.visibility('visible');assert.equal(pending.length,3,'pending read cannot overlap');
 pending[2].reject(new Error('HTTP 429'));await tick();assert.equal([...h.timers.values()][0].delay,60000);
 h.visibility('hidden');now+=10000;h.visibility('visible');assert.equal([...h.timers.values()][0].delay,50000,'visibility retains error cooldown');
 now+=50000;h.fireTimer();assert.equal(pending.length,4);
 render(true,'b',['NSE:BBB']);h.flush();assert.equal(pending[3].signal.aborted,true);assert.equal(pending.length,5);assert.equal(h.listeners.size,1);
 await finish(pending[3]);assert.equal(render(true,'b',['NSE:BBB']).loading,true,'late old cycle cannot publish');assert.equal(h.timers.size,0,'late old cycle cannot schedule');
 await finish(pending[4]);assert.equal(h.timers.size,1);render(false,'b',['NSE:BBB']);h.flush();assert.equal(pending[4].signal.aborted,true);assert.equal(h.timers.size,0);assert.equal(h.listeners.size,0);
 render(true,'b',['NSE:BBB']);h.flush();assert.equal(pending.length,6);h.unmount();assert.equal(pending[5].signal.aborted,true);assert.equal(h.listeners.size,0);await finish(pending[5]);assert.equal(h.timers.size,0);
});

test('India quote retries retain only failed-batch prices from the same preview with their original timestamp',async()=>{
 const h=hooks(),pending=[];let now=Date.parse(end)+30_000;
 const FakeDate=class extends Date {static now(){return now;}};
 const component=load('../components/BasketDisplayCalculations.tsx',{...h.bindings,...math,Date:FakeDate,apiService:{
   zerodhaDisplayQuotes:(keys,signal)=>new Promise((resolve,reject)=>pending.push({keys,signal,resolve,reject})),
 }});
 const quote={instrument:'NSE:AAA',price:100,as_of:end,source:'Upstox exact venue'};
 const render=(scope='before')=>{h.start();return component.useBasketDisplayQuotes(true,'india',['NSE:AAA'],scope);};
 render();h.flush();pending.shift().resolve({quotes:[quote],missing:[],upstox_quotes:[quote]});await tick();
 render().retry();let during=render();h.flush();
 assert.equal(during.refreshing,true);assert.deepEqual(during.upstoxQuotes,[quote]);
 pending.shift().reject(new Error('quote timeout'));await tick();
 assert.equal(render().error,'quote timeout');assert.deepEqual(render().upstoxQuotes,[quote]);
 render().retry();render();h.flush();pending.shift().resolve({quotes:[],missing:['NSE:AAA'],upstox_quotes:[]});await tick();
 assert.deepEqual(render().upstoxQuotes,[],'a successful missing quote supersedes the old one');
 render().retry();render();h.flush();pending.shift().resolve({quotes:[quote],missing:[],upstox_quotes:[quote]});await tick();
 now=Date.parse(end)+120_001;
 render().retry();render();h.flush();pending.shift().reject(new Error('quote timeout'));await tick();assert.deepEqual(render().upstoxQuotes,[]);
 render().retry();render();h.flush();pending.shift().resolve({quotes:[quote],missing:[],upstox_quotes:[quote]});await tick();
 const switched=render('after');h.flush();assert.deepEqual(switched.upstoxQuotes,[]);assert.equal(switched.loading,true);
 pending.shift().reject(new Error('quote timeout'));await tick();assert.deepEqual(render('after').upstoxQuotes,[]);
 h.unmount();
});

test('India issuer policy sizes dual listings once and floors the post-rounding exposure', () => {
  const rows = [
    {key:'BSE:TWIN', isin:'IN0000000001', score:1, price:37, holding:34},
    {key:'NSE:TWIN', isin:'IN0000000001', score:3, price:38, holding:0},
    {key:'NSE:OTHER', isin:'IN0000000002', score:2, price:91, holding:0},
    {key:'NSE:NEG', isin:'IN0000000003', score:-1, price:50, holding:2},
    {key:'NSE:UNKNOWN', isin:null, score:3, price:5, holding:0},
  ];
  const {venues, denominator} = math.allocateIndiaEquities(rows, math.defaultDisplayParameters(), 10000);
  assert.equal(denominator, 4);
  assert.equal(venues.get('BSE:TWIN').issuerWeight, 0.095);
  assert.equal(venues.get('BSE:TWIN').shares, 25);
  assert.equal(venues.get('NSE:TWIN').shares, 0);
  assert.equal(venues.get('NSE:OTHER').shares, 10);
  assert.equal(venues.get('NSE:NEG').reason, 'Nonpositive issuer score');
  assert.equal(venues.has('NSE:UNKNOWN'), false);
  const twoHeld = rows.map(row => row.key === 'NSE:TWIN' ? {...row,holding:5} : row);
  const result = math.allocateIndiaEquities(twoHeld, math.defaultDisplayParameters(), 10000).venues;
  assert.ok(result.get('BSE:TWIN').shares <= 34 && result.get('NSE:TWIN').shares <= 5);
});

test('a positive quote rounding to zero paise cannot produce actionable shares', () => {
  const listing = {key:'NSE:TEST', isin:'IN0000000000', price:0.004, holding:0, score:2};
  const target = math.allocateIndiaEquities([listing], math.defaultDisplayParameters(), 10000).venues.get(listing.key);
  assert.equal(target.shares, null);
  assert.match(target.reason, /prices/);
});

test('all four basket edges use the release position when the final pointer move is coalesced', () => {
  const { BasketResizeHandles } = load('../components/BasketResizeHandles.tsx', {
    useEffect: () => {},
    useRef: current => ({ current }),
    useState: () => [{ width: 900, height: 900, availableWidth: 1400, availableHeight: 1200 }, () => {}],
  });
  for (const side of ['left', 'right', 'top', 'bottom']) {
    let width = 900;
    const panel = {
      getBoundingClientRect: () => ({ width, height: width }),
      style: { getPropertyValue: () => width + 'px', setProperty: (axis, value) => { assert.equal(axis, ["top","bottom"].includes(side) ? "--basket-height" : "--basket-width"); width = parseFloat(value); } },
    };
    const handle = BasketResizeHandles({ panelRef: { current: panel } }).find(edge => edge.key === side);
    const target = { dataset: { side }, setPointerCapture() {} };
    const event = (type, clientX) => ({
      type, clientX, clientY: clientX, currentTarget: target, isPrimary: true, button: 0, pointerId: 1, preventDefault() {},
    });
    const direction = ['left','top'].includes(side) ? 1 : -1;
    handle.props.onPointerDown(event('pointerdown', 400));
    handle.props.onPointerMove(event('pointermove', 400 + direction * 6));
    assert.equal(width, 888);
    handle.props.onPointerUp(event('pointerup', 400 + direction * 25));
    assert.equal(width, 850);
    handle.props.onLostPointerCapture(event('lostpointercapture', 0));
    assert.equal(width, 850);
  }
});

test('basket width restores after the parent attaches its ref and stays scoped to the owner', () => {
  const saved = new Map([['basket-width:user:42', '1000']]);
  for (const owner of [42, 19]) {
    const h = hooks();
    const { BasketResizeHandles } = load('../components/BasketResizeHandles.tsx', {
      ...h.bindings,
      localStorage: { getItem: key => saved.get(key), setItem: (key, value) => saved.set(key, value) },
      getComputedStyle: () => ({paddingLeft: '16px', paddingRight: '16px', paddingTop:'16px', paddingBottom:'16px'}),
      ResizeObserver: class { observe() {} disconnect() {} },
    });
    const panelRef = { current: null };
    const render = () => { h.start(); return BasketResizeHandles({ panelRef, owner }); };
    render();
    let width = 900;
    panelRef.current = {
      parentElement: { clientWidth: 1440, clientHeight: 900 },
      getBoundingClientRect: () => ({ width }),
      style: { removeProperty() {}, setProperty: (_, value) => { width = parseFloat(value); }, getPropertyValue: () => width + 'px' },
    };
    h.flush();
    const expected = owner === 42 ? 1000 : 900;
    assert.equal(width, expected);
    const right = render().find(edge => edge.key === 'right');
    assert.equal(right.props['aria-valuemax'], 1408);
    right.props.onKeyDown({ key: 'ArrowRight', currentTarget: { dataset: { side: 'right' } }, preventDefault() {} });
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
    'fundedIndMoneySelection', 'availableMargin', 'portfolioAssets', 'displayCalculations', 'needsThreatReview',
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
  const selections = (rows, usBasket = false, draftGroups = new Map(), margin = 200, needsThreatReview = () => false) =>
    choose({ finalRows }, rows, fundSelection, identity, draftMath.draftDirection, ids => ids, usBasket, draftGroups,
      submissionSafety.fundedIndMoneySelection, margin, { totalAssets: 10000 }, { parameters: { cash: 5 } }, needsThreatReview);
  assert.deepEqual(selections(orders), ['trim', 'buy']);
  assert.deepEqual(selections(orders.filter(order => order.id !== 'trim')), []);
  assert.deepEqual(selections(orders, true, new Map([['trim', 'Trim'], ['buy', 'Buy New']])), ['trim', 'buy']);
  const differentSellAction = new Map([['trim', 'Sell All'], ['buy', 'Buy New']]);
  assert.deepEqual(selections(orders, true, differentSellAction), []);
  assert.deepEqual(selections(orders, true, differentSellAction, 3000), ['buy']);
  assert.deepEqual(selections(orders, false, new Map(), 200, order => order.id === 'trim'), []);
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

test('parallel presentation preserves frozen allocation values and availability in both currencies',()=>{
 const {renderToStaticMarkup}=require('react-dom/server');
 const {renderBasketAllocation}=load('../components/BasketAllocationTable.tsx',math);
 for(const currency of ['INR','USD'])for(const pending of [false,true])for(const selected of [{investments:650,cash:350},{investments:725.13,cash:272.26}]){
   const inputs=[{investments:650,cash:350},{investments:710.27,cash:288.14},selected,1000,currency,pending];
   const legacy=renderToStaticMarkup(renderBasketAllocation(...inputs,'v1'));
   const cards=renderToStaticMarkup(renderBasketAllocation(...inputs,'v2'));
   const values=(s)=>[...s.matchAll(/(?:₹|\$)[\d,.]+ \(\d+\.\d+%\)|Calculating…/g)].map(m=>m[0]).sort();
   assert.deepEqual(values(cards),values(legacy));
   assert.match(cards,/Saved Scorecard Target/);
   assert.equal((cards.match(/>Unavailable</g)??[]).length,2);
 }
});

const {reconcileRawExits} = load('../lib/basketExitReconciliation.ts');
for (const market of ['NSE','NASDAQ']) {
  test(`raw exits reconcile independently from buys and refined exits (${market})`, () => {
    const id = s => `${market}:${s}`;
    const raw = new Set(['A','B','C','D','E','F'].map(id));
    const blocker = code => ({code,reason:code});
    const reviews = {
      [id('A')]: {decision:'Hold',reason:'No material deterioration',exit_blockers:[blocker('stage4_exit'),blocker('threat')]},
      [id('B')]: {decision:'Manual Review',reason:'Verified support break — urgent exit review',exit_blockers:[blocker('stage4_exit'),blocker('threat'),blocker('threat')]},
      [id('C')]: {decision:'Trim',reason:'Qualified',exit_blockers:[]},
      [id('E')]: {decision:'Trim',reason:'No verified quote',exit_blockers:[]},
      [id('F')]: {decision:'Hold',reason:'Legacy missing evidence'},
    };
    const trades = [{listing:id('A'),side:'BUY'},{listing:id('C'),side:'SELL'},
      {listing:id('C'),side:'SELL'},{listing:id('G'),side:'SELL'}];
    const before = structuredClone(reviews);
    const result = reconcileRawExits(raw,trades,reviews);
    assert.deepEqual({...result,blockers:undefined},{raw:6,matchingSells:1,outsideRawSells:1,
      hold:1,manualReview:1,urgentReview:1,otherNotSelectable:1,unavailable:2,blockers:undefined});
    assert.deepEqual(result.blockers.map(({code,count})=>[code,count]),[['stage4_exit',2],['threat',2]]);
    assert.equal(result.raw,result.matchingSells+result.hold+result.manualReview+result.otherNotSelectable+result.unavailable);
    assert.deepEqual(reviews,before);
  });
}
test('all 29 raw exits remain non-selectable with Hold signals and missing threat/thesis evidence',()=>{
  const raw = new Set(Array.from({length:29},(_,i)=>`NSE:FIXTURE${i}`));
  const rows = Object.fromEntries([...raw].map((listing,i)=>[listing,{
    decision:i<4?'Hold':'Manual Review', reason:i===28?'Verified support break — urgent exit review':'Fixture',
    exit_blockers:['stage4_exit','threat','thesis'].map(code=>({code,reason:code})),
  }]));
  const result = reconcileRawExits(raw,[],rows);
  assert.equal(result.matchingSells,0);
  assert.equal(result.hold,4);
  assert.equal(result.manualReview,25);
  assert.equal(result.urgentReview,1);
  assert.equal(result.unavailable,0);
  assert.deepEqual(result.blockers.map(row=>row.count),[29,29,29]);
});
test('empty and absent guard evidence are distinct from eligibility',()=>{
  assert.equal(reconcileRawExits(new Set(),[],{}).raw,0);
  const result = reconcileRawExits(new Set(['NSE:A']),[],{});
  assert.equal(result.unavailable,1);
  assert.equal(result.matchingSells,0);
  assert.equal(result.hold,0);
});

test('shared basket readiness and blocker dialog use the same distinct raw exit cohort',()=>{
  const source=readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx',import.meta.url),'utf8');
  const settings=readFileSync(new URL('../components/BasketChurnSettings.tsx',import.meta.url),'utf8');
  assert.match(source,/const rawExitListings = new Set/);
  assert.match(source,/reconcileRawExits\(rawExitListings, \(churn.previewActive \? candidateRows : selectableRows\)/);
  assert.match(source,/rawSellListings=\{rawExitsReady \? rawExitListings : undefined\}/);
  assert.match(source,/aria-label="Raw exit reconciliation"/);
  assert.match(source,/const rawExitsReady = !scoreRevision\?\.preview/);
  assert.match(settings,/useState\(Boolean\(rawSellListings\?\.size\)\)/);
  assert.match(settings,/Missing review rows are not clear checks/);
});
