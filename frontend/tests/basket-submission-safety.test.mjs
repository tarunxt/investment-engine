import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {webcrypto} from 'node:crypto';
import ts from 'typescript';
const require=createRequire(import.meta.url);
function load(file,bindings={}){const ast=ts.createSourceFile(file,readFileSync(new URL(file,import.meta.url),'utf8'),ts.ScriptTarget.Latest,true);const text=ast.statements.filter(n=>!ts.isImportDeclaration(n)).map(n=>n.getText(ast)).join('\n');const js=ts.transpileModule(text,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;const module={exports:{}};new Function('module','exports','require',...Object.keys(bindings),js)(module,module.exports,require,...Object.values(bindings));return module.exports;}
const safety=load('../lib/basketSubmissionSafety.ts');
const pilot = load('../lib/basketSelectionPilot.ts');

test('reviewed-buy defaults remove only parked buys after funding and preserve the original rows', () => {
  const rows = [
    {id: 'sell', listing: 'NYSE:SELL', side: 'SELL', ready: false, units: 2},
    {id: 'wait', listing: 'NASDAQ:UAL', side: 'BUY', ready: false, units: 3},
    {id: 'ready', listing: 'NYSE:READY', side: 'BUY', ready: true, units: 4},
    {id: 'unfunded', listing: 'NYSE:OTHER', side: 'BUY', ready: true, units: 9},
  ];
  const byId = new Map(rows.map(row => [row.id, row]));
  const ordinary = ['sell', 'wait', 'ready'];
  assert.deepEqual(pilot.restrictPilotDefaults(ordinary, byId, null), ordinary);
  const readyBuys = pilot.initialReadyBuys(rows);
  assert.deepEqual(pilot.restrictPilotDefaults(ordinary, byId, readyBuys), ['sell', 'ready']);
  assert.equal(rows[1].units, 3);
  rows[1].ready = true;
  assert.equal(pilot.parkedPilotBuy(rows[1], readyBuys), true);
  assert.equal(pilot.parkedPilotBuy(rows[1], pilot.initialReadyBuys(rows)), false);
});
test('INDmoney defaults select only full drafts funded above the configured cash floor', () => {
  const buy = (id, amount) => ({ id, side: 'BUY', amount });
  const sell = (id, amount) => ({ id, side: 'SELL', amount });
  const rows = [buy('large', 250), buy('fits', 100), buy('next', 25), sell('sale', 200)];
  assert.deepEqual(safety.fundedIndMoneySelection(rows, 120, 4000, 5), ['sale', 'fits']);
  assert.deepEqual(safety.fundedIndMoneySelection(rows.slice(0, 3), 120, 4000, 5), []);
  assert.deepEqual(safety.fundedIndMoneySelection(rows, null, 4000, 5), ['sale']);
  assert.deepEqual(safety.fundedIndMoneySelection([buy('unknown', null), sell('empty', 0)], 120, 4000, 5), []);
  assert.deepEqual(safety.fundedIndMoneySelection([buy('exact', 0.3)], 5.3, 100, 5), ['exact']);
  assert.equal(rows[1].amount, 100);
});

test('affordability rejects missing/nonfinite funds and totals, includes buffer, and preserves funded sell-first',()=>{
 const buy=amount=>({side:'BUY',amount}),sell=amount=>({side:'SELL',amount});
 assert.equal(safety.basketAffordabilityIssue([buy(500)],550),null);
 for(const margin of [null,NaN,Infinity,-1,549.99])assert.ok(safety.basketAffordabilityIssue([buy(500)],margin));
 assert.equal(safety.basketAffordabilityIssue([sell(500),buy(500)],50),null);
 assert.ok(safety.basketAffordabilityIssue([sell(499),buy(500)],50));
 assert.equal(safety.basketAffordabilityIssue([sell(100)],null),null);
 for(const amount of [null,NaN,Infinity,-1])assert.ok(safety.basketAffordabilityIssue([buy(amount)],1000));
 assert.ok(safety.basketAffordabilityIssue([buy(10000)],10099));
 assert.equal(safety.basketAffordabilityIssue([buy(10000)],10100),null);
});
test('only known pre-execution HTTP failures are definitive; timeouts and 5xx remain uncertain',()=>{
 for(const status of [401,403,422])assert.equal(safety.definitiveBasketRejection({status}),true);
 for(const error of [{status:500},{status:502},{status:503},{status:504},new Error('timeout'),new Error('network'),{}])assert.equal(safety.definitiveBasketRejection(error),false);
});
function harness(storage=new Map()){
 let slots=[],cursor=0,effects=[];const listeners=new Map();
 const localStorage={getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value),removeItem:key=>storage.delete(key)};
 const bindings={...safety,crypto:webcrypto,useCallback:fn=>fn,navigator:{locks:{request:async(_,__,fn)=>fn({})}},localStorage,window:{addEventListener:(name,fn)=>listeners.set(name,fn),removeEventListener:name=>listeners.delete(name)},useState(initial){const i=cursor++;if(!(i in slots))slots[i]=initial;return[slots[i],value=>{slots[i]=typeof value==='function'?value(slots[i]):value;}];},useEffect(fn,deps){const i=cursor++;if(!slots[i]||deps.some((v,j)=>v!==slots[i][j])){slots[i]=deps;effects.push(fn);}}};
 const {useBasketSubmissionSafety}=load('../hooks/useBasketSubmissionSafety.ts',bindings);
 const render=(owner=71)=>{cursor=0;const value=useBasketSubmissionSafety(owner);for(const fn of effects.splice(0))fn();return value;};
 render();return {render,storage,localStorage,listeners,navigator:bindings.navigator};
}
test('attempt lock survives component remount and user-scoped reload; second attempt cannot start',async()=>{
 const h=harness();assert.equal(h.render().blockedReason,null);const tag=await h.render().begin();
 assert.ok(h.render().blockedReason);await assert.rejects(()=>h.render().begin());
 h.render().uncertain(tag);assert.equal(JSON.parse(h.storage.get(safety.basketAttemptKey(71))).state,'uncertain');
 const remount=harness(h.storage);assert.ok(remount.render().blockedReason);
 remount.render(72);assert.equal(remount.render(72).blockedReason,null);
 assert.ok(h.storage.get(safety.basketAttemptKey(71)));
});
test('resolved response clears persisted lock; failed storage prevents dispatch admission',async()=>{
 const h=harness();const tag=await h.render().begin();assert.equal(await h.render().complete('cx000000000000000000'),false);
 await h.render().complete(tag);assert.equal(h.render().blockedReason,null);assert.equal(h.storage.size,0);
 h.localStorage.setItem=()=>{throw Error('storage unavailable')};await assert.rejects(()=>h.render().begin(),/storage unavailable/);assert.ok(h.render().blockedReason);
});
test('reconciliation accepts a later portfolio snapshot and blocks a stale draft across reload',async()=>{
 const h=harness(),tag=await h.render().begin();assert.equal(await h.render().complete(tag,true),true);
 const remount=harness(h.storage),receipt=remount.render().attempt;
 assert.equal(remount.render().blockedReason,null);assert.equal(receipt.state,'reconciled');
 await assert.rejects(()=>remount.render().begin(new Date(receipt.reconciledAt-1).toISOString()));
 const newer=await remount.render().begin(new Date(receipt.reconciledAt+1).toISOString());
 assert.notEqual(newer,tag);
});
test('other-tab storage change updates the blocker',()=>{
 const h=harness();h.storage.set(safety.basketAttemptKey(71),'pending');h.listeners.get('storage')({key:safety.basketAttemptKey(71)});assert.ok(h.render().blockedReason);
});

test('unavailable cross-tab locking and an occupied admission lock stop before recording an attempt',async()=>{
 const unsupported=harness();unsupported.navigator.locks=null;await assert.rejects(()=>unsupported.render().begin(),/locking is unavailable/);assert.equal(unsupported.storage.size,0);assert.ok(unsupported.render().blockedReason);
 const occupied=harness();occupied.navigator.locks.request=async(_,__,fn)=>fn(null);await assert.rejects(()=>occupied.render().begin(),/Another tab/);assert.equal(occupied.storage.size,0);
});

const reviewed=[{symbol:'ADD',exchange:'NSE',side:'BUY',units:9}];
const placed=(overrides={})=>({tradingsymbol:'ADD',exchange:'NSE',transaction_type:'BUY',quantity:9,status:'placed',order_id:'receipt-1',...overrides});
const response=(overrides={})=>({sell_results:[],buy_results:[placed()],skipped_buy_results:[],messages:[],placed_count:1,failed_count:0,skipped_count:0,...overrides});
test('only complete consistent response coverage and nonempty unique receipts resolve submission',()=>{
 assert.equal(safety.basketResponseIssue(response(),reviewed),null);
 for(const order_id of [undefined,null,'','  ',7])assert.match(safety.basketResponseIssue(response({buy_results:[placed({order_id})]}),reviewed),/receipt/);
 assert.match(safety.basketResponseIssue(response({buy_results:[],placed_count:0}),reviewed),/every reviewed unit/);
 for(const overrides of [{placed_count:0},{failed_count:1},{skipped_count:1}])assert.match(safety.basketResponseIssue(response(overrides),reviewed),/counts/);
 for(const invalid of [null,{},response({messages:null}),response({buy_results:null}),response({buy_results:[null]})])assert.ok(safety.basketResponseIssue(invalid,reviewed));
});
test('partial results, failed rows, wrong identity/side, duplicate receipts and excess quantities retain uncertainty',()=>{
 for(const overrides of [{quantity:8},{quantity:10},{tradingsymbol:'OTHER'},{exchange:'BSE'},{transaction_type:'SELL'},{status:'unknown'}])assert.ok(safety.basketResponseIssue(response({buy_results:[placed(overrides)]}),reviewed));
 assert.ok(safety.basketResponseIssue(response({buy_results:[placed(),placed()],placed_count:2}),reviewed));
 const two=[...reviewed,{symbol:'OTHER',exchange:'NSE',side:'BUY',units:2}];
 assert.match(safety.basketResponseIssue(response({buy_results:[placed(),placed({tradingsymbol:'OTHER',quantity:2})],placed_count:2}),two),/duplicate broker receipt/);
 const partial=response({buy_results:[placed(),placed({tradingsymbol:'OTHER',quantity:2,status:'failed',order_id:null})],placed_count:1,failed_count:1});
 assert.match(safety.basketResponseIssue(partial,two),/uncertain execution/);
});
test('explicit fully-accounted reduction/skips and mixed sell-first receipts remain valid',()=>{
 const skip={tradingsymbol:'ADD',exchange:'NSE',transaction_type:'BUY',quantity:6,status:'skipped'};
 assert.equal(safety.basketResponseIssue(response({buy_results:[placed({quantity:3})],skipped_buy_results:[skip],skipped_count:1}),reviewed),null);
 assert.equal(safety.basketResponseIssue(response({buy_results:[],placed_count:0,skipped_buy_results:[{...skip,quantity:9}],skipped_count:1}),reviewed),null);
 assert.match(safety.basketResponseIssue(response({buy_results:[],placed_count:0,skipped_buy_results:[{...skip,quantity:9,order_id:'contradictory-receipt'}],skipped_count:1}),reviewed),/non-placed result/);
 const sellDraft={symbol:'SELL',exchange:'NSE',side:'SELL',units:2};const sell=placed({tradingsymbol:'SELL',transaction_type:'SELL',quantity:2,order_id:'receipt-sell'});
 assert.equal(safety.basketResponseIssue(response({sell_results:[sell],placed_count:2}),[sellDraft,...reviewed]),null);
});
test('persisted attempts contain no trading symbols, quantities or legacy listing fields',async()=>{
 const h=harness();const tag=await h.render().begin();const record=JSON.parse(h.storage.get(safety.basketAttemptKey(71)));assert.deepEqual(Object.keys(record).sort(),['startedAt','state','tag']);
 h.storage.set(safety.basketAttemptKey(71),JSON.stringify({...record,listings:['NSE:PRIVATE:BUY:5']}));h.render().uncertain(tag);assert.deepEqual(Object.keys(JSON.parse(h.storage.get(safety.basketAttemptKey(71)))).sort(),['startedAt','state','tag']);
});

test('hydration strips legacy listings while retaining the account lock',()=>{
 const storage=new Map([[safety.basketAttemptKey(71),JSON.stringify({startedAt:new Date().toISOString(),state:'uncertain',listings:['NSE:PRIVATE:BUY:5']})]]);
 const h=harness(storage);assert.ok(h.render().blockedReason);assert.deepEqual(Object.keys(JSON.parse(storage.get(safety.basketAttemptKey(71)))).sort(),['startedAt','state']);
});

test('automatic recovery requires the next Kite session and the exact recorded attempt, then requires a newer portfolio',async()=>{
 const key=safety.basketAttemptKey(71), previous=new Date(Date.now()-2*86400000).toISOString();
 const attempt={startedAt:previous,state:'uncertain'};
 const h=harness(new Map([[key,JSON.stringify(attempt)]]));
 assert.equal(safety.priorKiteOrderDay('2026-12-08T18:29:59Z',Date.parse('2026-12-08T18:30:00Z')),true);
 assert.equal(safety.priorKiteOrderDay('2026-12-08T18:30:00Z',Date.parse('2026-12-09T04:30:00Z')),false);
 assert.equal(safety.pastKiteBasketSession('2026-12-08T09:44:36Z',Date.parse('2026-12-09T00:29:59Z')),false);
 assert.equal(safety.pastKiteBasketSession('2026-12-08T09:44:36Z',Date.parse('2026-12-09T00:30:00Z')),true);
 const checked=Date.now();
 assert.equal(await h.render().completePastAttempt({...attempt,startedAt:new Date(checked).toISOString()},checked),false);
 assert.equal(await h.render().completePastAttempt(attempt,checked-3*86400000),false);
 const tagged={...attempt,tag:'cx000000000000000000'};
 h.storage.set(key,JSON.stringify(tagged));
 assert.equal(await h.render().completePastAttempt(attempt,checked),false);
 await assert.rejects(()=>h.render().begin(new Date(checked+1).toISOString()));
 assert.equal(await h.render().completePastAttempt(tagged,checked),true);
 assert.equal(await h.render().completePastAttempt(tagged,checked),false);
 await assert.rejects(()=>h.render().begin(new Date(checked).toISOString()));
 assert.match(await h.render().begin(new Date(checked+1).toISOString()),/^cx[0-9a-f]{18}$/);
});

test('automatic recovery requires a readable Kite book with every order terminal',()=>{
 assert.equal(safety.kiteOrdersAreTerminal([]),true);
 assert.equal(safety.kiteOrdersAreTerminal([{order_id:'a',status:'COMPLETE'},{order_id:'b',status:'CANCELLED'}]),true);
 for(const value of [undefined,{},[null],[{order_id:'a',status:'OPEN'}],[{order_id:'a',status:'TRIGGER PENDING'}],[{status:'COMPLETE'}],
   [{order_id:'a',status:'COMPLETE'},{order_id:'a',status:'COMPLETE'}]]) {
   assert.equal(safety.kiteOrdersAreTerminal(value),false);
 }
});

test('a pending delivery holding cannot be sized again as a fresh buy',()=>{
 const order={exchange:'NSE',symbol:'ADD',side:'BUY'};
 const positive={exchange:'NSE',tradingsymbol:'ADD',product:'CNC',quantity:5};
 assert.equal(safety.unsettledDeliveryBuy(order,[positive]),true);
 assert.equal(safety.unsettledDeliveryBuy({...order,side:'SELL'},[positive]),false);
 for(const position of [{...positive,product:'MIS'},{...positive,exchange:'BSE'},{...positive,quantity:-5}]){
   assert.equal(safety.unsettledDeliveryBuy(order,[position]),false);
 }
});

test('opening the basket recovers an expired attempt and rebuilds after a new sync without submitting an order', async () => {
 const source = readFileSync(new URL('../app/console/dashboard/_components/RebalanceWorkflowSections.tsx', import.meta.url), 'utf8');
 const start = source.indexOf('  useEffect(() => {\n    if (!zerodhaBasketOpen || zerodhaBasketLoading || zerodhaBasketPlacing || !basketRecoveryKey');
 const end = source.indexOf('  useEffect(()=>{', start + 1);
 assert.ok(start > 0 && end > start);
 const effect = ts.transpileModule(source.slice(start, end), {compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
 const owner = {id:71};
 const checkedAt = Date.now();
 const previous = {startedAt:new Date(checkedAt - 2 * 86400000).toISOString(),state:'uncertain'};
 const oldSnapshot = {captured_at:new Date(checkedAt - 1).toISOString()};
 const newSnapshot = {captured_at:new Date(checkedAt + 1).toISOString()};
 const request = {selectedCards:['csv'],liveSequence:123};
 const events = [];
 let orderBook = [];
 let cleanup;
 const run = async (attempt, reconciledAt, zerodhaBasketPreparation = 'ready') => {
   const bindings = {
     ...safety, useEffect:fn=>{cleanup=fn();}, runtimeOwner:owner,
     isCurrentWorkflowOwner:value=>value===owner, pendingBasketAttempt:attempt, brokerReceipt:undefined,
     zerodhaBasketOpen:true, zerodhaBasketLoading:false, zerodhaBasketPlacing:false, zerodhaBasketPreparation,
     basketRecoveryKey:attempt?.startedAt ?? String(reconciledAt), basketReconciledAt:reconciledAt,
     zerodhaPreparation:{current:0}, zerodhaBasketRequest:{current:request},
     navigator:{locks:{request:async (_key,fn)=>fn()}}, window:{setTimeout:()=>1,clearTimeout:()=>{}},
     apiService:{
       zerodhaOrders:async()=>{events.push('read book');return {data:orderBook,checked_at:new Date(checkedAt).toISOString()};},
       zerodhaPortfolioOverview:async()=>{events.push('read snapshot');return {latest:oldSnapshot};},
       zerodhaSyncPortfolio:async()=>{events.push('sync');return {status:'queued'};},
     },
     setBasketRecovery:()=>{}, setSelectedZerodhaBasketIds:()=>events.push('clear selection'),
     completePastBasketAttempt:async (record, at)=>{assert.equal(record,previous);assert.equal(at,checkedAt);events.push('record recovery');return true;},
     parseTimestampMs:Date.parse,
     waitForZerodhaPortfolioSync:async (at, stopped)=>{assert.equal(Date.parse(at),checkedAt);assert.equal(stopped(),false);return {latest:newSnapshot};},
     openZerodhaBasketPreview:async (options, portfolio)=>{assert.equal(options,request);assert.equal(portfolio,newSnapshot);events.push('rebuild');},
   };
   new Function(...Object.keys(bindings), effect)(...Object.values(bindings));
   await new Promise(resolve=>setImmediate(resolve));
   cleanup();
 };
 orderBook = [{order_id:'open',status:'OPEN'}];
 await run(previous,undefined);
 assert.deepEqual(events,['read book']);
 orderBook = [];
 await run(previous,undefined,'unavailable');
 await run(null,checkedAt,'unavailable');
 assert.deepEqual(events,['read book','read book','clear selection','record recovery']);
 await run(null,checkedAt);
 assert.deepEqual(events,['read book','read book','clear selection','record recovery','read snapshot','sync','rebuild']);
});

test('the receipt check polls using the same tag and stops after a verified result',async()=>{
 const tag='cx1234567890abcdef12', polls=[], timers=[];
 let result, cleanup;
 const hook=load('../hooks/useKiteBasketReconciliation.ts',{
   useState:()=>[null,value=>{result=value;}],
   useEffect:fn=>{cleanup=fn();},
   window:{setTimeout:fn=>(timers.push(fn),timers.length),clearTimeout:()=>{}},
 }).useKiteBasketReconciliation;
 hook(tag,true,async key=>{
   polls.push(key);
   return {resolved:polls.length>1,expected:2,unresolved:polls.length>1?0:1,orders:[]};
 });
 await Promise.resolve();
 assert.equal(result.result.resolved,false);
 assert.equal(timers.length,1);
 timers.shift()();
 await Promise.resolve();
 assert.equal(result.result.resolved,true);
 assert.deepEqual(polls,[tag,tag]);
 assert.equal(timers.length,0);
 cleanup();
});
