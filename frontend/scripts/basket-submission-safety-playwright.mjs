#!/usr/bin/env node
/** Mounted production basket and actual submission callback in a controlled stateful parent.
 * Stock drilldown children are stubbed; market is explicitly open. All services are in-memory mocks.
 * This mounts the complete basket, not the entire dashboard workflow. No order HTTP requests. */
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp,readFile,writeFile,rm} from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import ts from 'typescript';
import {chromium} from 'playwright';
const presentation=process.env.BASKET_PARITY_VIEW==='v2'?'v2':'v1';
const require=createRequire(import.meta.url),frontend=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const temporary=await mkdtemp(path.join(os.tmpdir(),'credx-basket-fixture-'));
const counters={quotes:0,history:0,capabilities:0,denied:0},results=[],asOf='2026-10-28T12:00:00Z',scores={AAA:3,BBB:2,CCC:-1,DDD:2,CGPOWER:-1,HAL:-1,ONGC:-1,BEL:-1,OIL:-1,ICICIBANK:1,ZADD:1.5,HOLD:0};
const modulePath=name=>JSON.stringify(path.join(frontend,name));
const workflow=await readFile(path.join(frontend,'app/console/dashboard/_components/RebalanceWorkflowSections.tsx'),'utf8');
const ast=ts.createSourceFile('workflow.tsx',workflow,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
const wrapper=ast.statements.find(n=>ts.isFunctionDeclaration(n)&&n.name?.text==='ZerodhaBasketPreviewDialog');assert.ok(wrapper);
const sortNames=['ZERODHA_BASKET_SECTION_ORDER','ZERODHA_BASKET_INCREASING_SCORE_ACTIONS','ZERODHA_BASKET_DECREASING_SCORE_ACTIONS','getZerodhaBasketActionForPercent','getZerodhaBasketScore','compareZerodhaBasketOrdersByScore'];
const sorter=sortNames.map(name=>{const node=ast.statements.find(n=>ts.isFunctionDeclaration(n)?n.name?.text===name:ts.isVariableStatement(n)&&n.declarationList.declarations.some(d=>d.name.getText(ast)===name));assert.ok(node,name);return node.getText(ast);}).join('\n');

const sourceDir=path.join(frontend,'app/console/dashboard/_components');
const callbackNode=[];function visit(node){if(ts.isVariableDeclaration(node)&&node.name.getText(ast)==='placeSelectedZerodhaBasketOrders')callbackNode.push(node.initializer.arguments[0]);ts.forEachChild(node,visit);}visit(ast);
assert.equal(callbackNode.length,1);const callbackSource=callbackNode[0].getText(ast);
const reconciliationSource=workflow.slice(workflow.indexOf('  const reconcileAttempt = basketSafety.attempt;'),
  workflow.indexOf('  const [indmoneyBasketOpen',workflow.indexOf('  const reconcileAttempt = basketSafety.attempt;')));
assert.match(reconciliationSource,/useKiteBasketReconciliation/);
const recoveryStart=workflow.indexOf('  useEffect(() => {\n    if (!zerodhaBasketOpen || zerodhaBasketLoading || zerodhaBasketPlacing || !basketRecoveryKey');
const recoveryEnd=workflow.indexOf('  useEffect(()=>{',recoveryStart+1);
assert.ok(recoveryStart>0&&recoveryEnd>recoveryStart);
const recoverySource=workflow.slice(recoveryStart,recoveryEnd);

let production=workflow.slice(0,workflow.indexOf('export function RebalanceWorkflowSections'));
production=production.replace(/from "(\.\.?\/[^"]+)"/g,(_,relative)=>'from '+JSON.stringify(path.resolve(sourceDir,relative)));
production=production.replace('function getIndiaMarketStatus(now = new Date()) {','function realIndiaMarketStatus(now = new Date()) {')+'\nfunction getIndiaMarketStatus(){return {open:true,label:"Synthetic open market"};}\n';
production=production.replace('StockDetailsButton,','FixtureUnusedStockDetailsButton,').replace('ScoreMatrixButton,','FixtureUnusedScoreMatrixButton,').replace('ConsensusBreakupButton,','FixtureUnusedConsensusBreakupButton,');
const entry=production+"import React from 'react'; import {createRoot} from 'react-dom/client';\nsetWorkflowOwner(71); const fixtureOwner=captureWorkflowOwner();\nconst params=new URL(location.href).searchParams, mode=params.get('mode')??'never-sent';\nconst captured=new Date().toISOString();\nconst stock={key:'NSE:ADD',symbol:'ADD',exchange:'NSE',rows:[]};\nconst detail={calculatedScore:3,technicalScanSourceRunId:null};\nconst order={id:'add',symbol:'ADD',exchange:'NSE',side:'BUY',action:'Add more',units:5,baseUnits:5,currentUnits:1,price:100,lastPrice:100,amount:500,availableBalance:9900,percent:100,orderKind:'Market',stock,detail,technicalScan:null};\nconst snapshot={captured_at:captured,snapshot_date:captured.slice(0,10),holdings_count:1,available_margin:mode==='budget'?1:9900,holdings:[{exchange:'NSE',tradingsymbol:'ADD',quantity:1,t1_quantity:0,last_price:100}],holdings_market_value:100};\nif(mode==='budget'||mode==='stale'){snapshot.holdings_count=2;snapshot.holdings.push({exchange:'NSE',tradingsymbol:'OTHER',quantity:100,t1_quantity:0,last_price:100});}\n\nfunction Fixture(){\nconst analysisOnly=mode==='analysis-only'||mode==='analysis-empty';\nconst analysisCapture={...snapshot,available_margin:50,holdings_market_value:50,holdings:[{exchange:'NSE',tradingsymbol:'SAVED',quantity:2,t1_quantity:0,last_price:25,average_price:20}]};\nconst analysisEvidence=analysisOnly?{id:523,sequence:366,revision_id:522,updated_at:captured,analysis_only:true,selected_cards:['technical'],policy:{weights:{technical:100}},rows:mode==='analysis-empty'?[]:partialRows('NSE'),stage2_chart_rechecks:{'trend-pullback':{checked_at:captured,qualified:25,unverified:2,query_unverified:0,revision:null}},stage2_coverage:{successful:2,selected:4,holdings_available:true,sources:{swing:{status:'completed'},'trend-pullback':{status:'partial',error:'21 candidates lacked verified six-month chart data.'},'tight-base':{status:'failed',error:'Same-run Screener.in capture timed out.'},'base-reclaim':{status:'failed',error:'Same-run Screener.in capture timed out.'}}}}:undefined;\nconst [zerodhaBasketOrders]=useState(analysisOnly?[]:[order]),[selectedZerodhaBasketIds,setSelected]=useState(new Set(analysisOnly?[]:['add']));\nconst [zerodhaBasketError,setZerodhaBasketError]=useState(analysisOnly?'PARTIAL / ANALYSIS-ONLY — no executable orders':null),[zerodhaBasketPlacing,setZerodhaBasketPlacing]=useState(false),[zerodhaBasketSubmission,setZerodhaBasketSubmission]=useState(null);\nconst scoreRevision=mode==='india-freeze'?{finalId:356,sequence:356,finalRows:new Map([['NSE:ADD',{listing:'NSE:ADD',symbol:'ADD',exchange:'NSE',isin:'IN0000000001',final:100,signed:100,status:'Complete',scores:{technical:100},settled:1,units:1,value:100,action:'Add more'}]]),divisors:[],differences:[],saved:new Map(),originals:new Map()}:null,zerodhaOrderSubmissionBlockedReason=null,zerodhaExecutionMode='direct_market';\nconst [portfolio,setPortfolio]=useState(analysisOnly?null:snapshot);\nconst basketSafety=useBasketSubmissionSafety(71),zerodhaBasketLtpRefreshing=false,zerodhaBasketDetailsData={portfolioSnapshot:portfolio},setSelectedZerodhaBasketIds=setSelected;\nconst [open,setOpen]=useState(true),zerodhaBasketOpen=open; const [view,setView]=useState(params.get('presentation')==='v2'?'v2':'v1');\nconst runtimeOwner=fixtureOwner,zerodhaBasketLoading=false;\nconst zerodhaBasketPreparation=analysisOnly?'unavailable':'ready';\nconst zerodhaPreparation=useRef(0),zerodhaBasketRequest=useRef();\nconst openZerodhaBasketPreview=useCallback(async (_request,portfolio)=>{window.fixtureRebuild=portfolio.captured_at;setPortfolio(portfolio);setSelected(new Set());},[]);\n__RECONCILIATION__\n__RECOVERY__\nconst placeSelectedZerodhaBasketOrders=__CALLBACK__;\nwindow.fixtureSubmit=()=>placeSelectedZerodhaBasketOrders([{...order,units:9,amount:900,draftContext:{action:'Add More',source:'Upstox race fixture',asOf:new Date(Date.now()-(mode==='stale'?180000:0)).toISOString()}}]);\nwindow.fixtureState={error:zerodhaBasketError,placing:zerodhaBasketPlacing,selected:[...selectedZerodhaBasketIds],blocked:basketSafety.blockedReason,staleAfterBasketReconciliation};\nreturn <><button onClick={()=>setOpen(true)}>Reopen fixture</button>{open&&<ScopedZerodhaBasketPreviewDialog open={true} presentation={view} onPresentationChange={setView} scoreRevision={scoreRevision} loading={false} error={zerodhaBasketError} orders={zerodhaBasketOrders} allocationUniverse={analysisOnly?[]:[{stock,detail,formulaScore:3,formulaAction:'Add more'}]} scoreSourceRuns={[]} selectedIds={selectedZerodhaBasketIds} onClose={()=>setOpen(false)} onToggle={id=>setSelected(s=>s.has(id)?new Set():new Set([id]))} onToggleAll={()=>{}} onToggleSection={()=>{}} onOrderKindChange={()=>{}} onPercentChange={()=>{}} onUnitsChange={()=>{}} onPlaceOrder={placeSelectedZerodhaBasketOrders} placing={zerodhaBasketPlacing} directMarketAvailable={true} orderSubmissionBlockedReason={basketAttemptNotice??(staleAfterBasketReconciliation?'Review refreshed basket':null)} selectionLocked={Boolean(pendingBasketAttempt||staleAfterBasketReconciliation)} receiptReview={pendingBasketAttempt?{startedAt:pendingBasketAttempt.startedAt,...receiptCheck}:undefined} executionMode='direct_market' onExecutionModeChange={()=>{}} onRefreshLtp={()=>{}} ltpRefreshing={false} ltpRefreshedAt={captured} submission={zerodhaBasketSubmission} widthOwner={analysisOnly?71:undefined} detailsData={{portfolioSnapshot:portfolio,analysisOnly:analysisEvidence,analysisOnlyIndiaSnapshot:analysisOnly&&mode!=='analysis-empty'?analysisCapture:null}} historicalRows={[]} formulaConfig={{}} onFormulaConfigChange={()=>{}} buyThreshold={1.5} buyThresholdDraft='1.5' onBuyThresholdDraftChange={()=>{}} />}</>;\n}\ncreateRoot(document.getElementById('root')).render(<Fixture/>);\n\nfunction StockDetailsButton(){return null} function ScoreMatrixButton(){return null} function ConsensusBreakupButton(){return null}\n".replace('__CALLBACK__',callbackSource).replace('__RECONCILIATION__',reconciliationSource).replace('__RECOVERY__',recoverySource);
const swingFixture = `
function SwingFixture() {
  const [open, setOpen] = useState(true);
  const run = {
    id: 'swing-test-31', capturedAt: captured, snapshotAt: captured, riskAppetite: 'Moderately aggressive', holdingHorizon: '1–3 months',
    availableCash: 1000, portfolioValue: 3000, limits: {maximumStocks: 10, maxStockWeightPct: 8, cashReserve: 500},
    rows: [
      {listing: 'NSE:SWING', exchange: 'NSE', symbol: 'SWING', name: 'Swing fixture', playbook: 'Momentum', status: 'Ready to plan',
        rank: 1, score: 84.6, action: 'Buy New', price: 75, quoteAt: captured, quoteSource: 'Saved fixture quote',
        evidenceStatus: 'Reviewed · no blocker', reason: 'Cleared saved gates', currentValue: 500, targetWeight: 8,
        draft: {units: 3, price: 75, amount: 225, side: 'BUY'}},
      {listing: 'NSE:WAIT', exchange: 'NSE', symbol: 'WAIT', name: 'Wait fixture', playbook: 'Base Breakout', status: 'Watch',
        rank: 2, score: 80, action: 'Wait', reason: 'Entry trigger pending', evidenceStatus: 'Needs review'},
    ],
  };
  return <AuthContext.Provider value={{user: {id: 71}}}>
    <button onClick={() => setOpen(true)}>Reopen Swing fixture</button>
    <SwingPlaybooksBasketDialog open={open} initialPresentation={params.get("presentation")==="v2"?"v2":"v1"} onClose={() => setOpen(false)} run={run} />
  </AuthContext.Provider>;
}
`;
const usFixture = `
function partialRows(exchange) {
 const units=exchange==='NSE'?2:0.43219876;
 return [
  {listing:exchange+':SAVED',symbol:'SAVED',exchange,name:'Saved fixture stock',rank:1,final:75.25,status:'Provisional',
   scores:{technical:75.25},screeners:['Saved fixture screener'],units,settled:units,price:25,value:units*25,analysis_action:'Trim',
   origin:'holding',identity:exchange==='NASDAQ'?'us:'+JSON.stringify(['SEC:SAVED','XNAS','SAVED']):undefined,
   action:null,suggested_units:null,trade_eligible:false},
  {listing:exchange+':ZERO',symbol:'ZERO',exchange,name:'Zero score fixture stock',rank:2,final:0,status:'Provisional',
   scores:{technical:0},origin:'candidate',units:0,analysis_action:null,action:null,suggested_units:null,trade_eligible:false},
 ];
}
const usStocks = [{symbol:'FIXSELL',settled:0.43219876,value:60,score:0,action:'Sell All',price:42.26}, {symbol:'FIXBUY',settled:0,value:0,score:100,action:'Buy New',price:15}];
const usRows = usStocks.map(row=>({...row,listing:'NASDAQ:'+row.symbol,exchange:'NASDAQ',name:row.symbol,final:row.score,signed:row.score,units:row.settled,status:'Complete',scores:{technical:row.score},screeners:['Fixture screener']}));
const usRevision={finalId:124,sequence:184,capturedAt:captured,finalRows:new Map(usRows.map(row=>[row.listing,row])),divisors:[],differences:[],saved:new Map(),originals:new Map()};
const usUniverse=usRows.map(row=>({stock:{key:row.listing,symbol:row.symbol,exchange:row.exchange,rows:[],usIdentity:{holdingSafe:true}},detail:{calculatedScore:row.score,calculatedAction:row.action,technicalScanSourceRunId:null},formulaScore:row.score,formulaAction:row.action}));
const usOrders=usRows.map((row,i)=>({id:'us-'+i,symbol:row.symbol,exchange:row.exchange,side:i?'BUY':'SELL',action:row.action,units:i?1:row.settled,baseUnits:i?1:row.settled,currentUnits:row.settled,price:row.price,lastPrice:row.price,amount:i?15:row.settled*row.price,availableBalance:940,percent:100,orderKind:'Market',stock:usUniverse[i].stock,detail:usUniverse[i].detail,technicalScan:null}));
const usSnapshot={captured_at:captured,snapshot_date:captured.slice(0,10),parse_status:'parsed',holdings_count:1,reported_holdings_count:1,wallet_balance:940,current_value:60,holdings:[{symbol:'FIXSELL',quantity:0.43219876,current_value:60,invested_value:50}]};
const partialUsSnapshot={...usSnapshot,id:205,holdings:[{symbol:'SAVED',quantity:0.43219876,current_value:0.43219876*25,invested_value:0.43219876*20,market_price:25,average_price:20}]};
const partialUsFinal={
 id:624,sequence:200,revision_id:623,updated_at:captured,analysis_only:true,selected_cards:['technical'],
 snapshot_id:205,snapshot_at:captured,policy:{weights:{technical:100}},rows:partialRows('NASDAQ'),
 stage2_coverage:{status:'partial',analysis_only:true,holdings:1,successful:1,selected:4,sources:{'trend-pullback':{status:'failed',error:'Saved directory unavailable.'}}},
};
const partialUsReceipt=partialUsBuyHistoryReceipt(partialUsFinal,partialUsSnapshot,200);
if(!partialUsReceipt)throw Error('Invalid saved US portfolio fixture');
function UsFixture(){
 const partial=mode==='us-analysis-only';
 const [selected,setSelected]=useState(new Set()),[view,setView]=useState(params.get('presentation')==='v2'?'v2':'v1');
 function toggle(id){setSelected(previous=>{const next=new Set(previous); if(next.has(id))next.delete(id);else next.add(id);return next;});}
 function toggleAll(ids){setSelected(previous=>{const next=new Set(previous),all=ids.every(id=>next.has(id));for(const id of ids)all?next.delete(id):next.add(id);return next;});}
 return <ScopedZerodhaBasketPreviewDialog open={true} presentation={view} onPresentationChange={setView} loading={false} error={partial?'PARTIAL / ANALYSIS-ONLY — no executable orders':null} orders={partial?[]:usOrders} allocationUniverse={partial?[]:usUniverse} scoreSourceRuns={[]} selectedIds={selected} onClose={()=>{}} onToggle={toggle} onToggleAll={toggleAll} onToggleSection={(_,ids)=>toggleAll(ids)} onOrderKindChange={()=>{}} onPercentChange={()=>{}} onUnitsChange={()=>{}} onPlaceOrder={()=>{window.unexpectedUSExecution=(window.unexpectedUSExecution??0)+1;}} placing={false} widthOwner={partial?71:undefined} detailsData={partial?{portfolioSnapshot:null,partialBuyHistory:partialUsReceipt,analysisOnly:partialUsFinal}:{portfolioSnapshot:usSnapshot}} historicalRows={[]} formulaConfig={{}} onFormulaConfigChange={()=>{}} buyThreshold={1.5} buyThresholdDraft='1.5' onBuyThresholdDraftChange={()=>{}} tradingViewMarket="us" basketBrokerLabel="IndMoney" basketCurrency="USD" basketTitle="IndMoney Final Order Basket" primaryButtonLabel="Review Final Order" scoreRevision={partial?undefined:usRevision} />;
}
`;
await writeFile(path.join(temporary,'entry.tsx'),entry
  .replace("import React from 'react';", "import React from 'react'; import {AuthContext} from '@/hooks/useAuth'; import {setWorkflowOwner} from '@/lib/workflowOwnerLifetime';")
  .replace('<Fixture/>', "mode === 'swing' ? <SwingFixture/> : mode === 'us' || mode === 'us-analysis-only' ? <UsFixture/> : <Fixture/>") + swingFixture + usFixture);
await writeFile(path.join(temporary,'api.ts'),"export class APIError extends Error{constructor(status,message){super(message);this.status=status}};export class NetworkError extends Error{};export const apiService={zerodhaDisplayQuotes:async keys=>({quotes:[],missing:[],upstox_quotes:(new URL(location.href).searchParams.get('mode')==='missing'?[]:keys).map(instrument=>({instrument,isin:'IN0000000001',price:100,as_of:new Date(Date.now()-(new URL(location.href).searchParams.get('mode')==='stale'?180000:0)).toISOString(),source:'Upstox offline fixture'}))}),zerodhaQuoteCapabilities:async()=>({upstox_ltp_enabled:true}),getBasketScoreHistory:async p=>{const now=Date.now(),as_of=new Date(now).toISOString();return {market:'india',symbols:p.symbols,days:p.days,as_of,window_start:new Date(now-p.days*86400000).toISOString(),timezone:'Asia/Kolkata',truncated:false,notes:[],observations:[],basis:'workflow_final',workflow_finals:[{sequence:1,symbol:'ADD',exchange:'NSE',score:100,covered_at:as_of}]};},zerodhaOrders:async()=>{window.mockOrderChecks=(window.mockOrderChecks??0)+1;return {checked_at:new Date().toISOString(),data:location.search.includes('legacy-open')?[{order_id:'mock-open',status:'OPEN'}]:[]};},zerodhaPortfolioOverview:async()=>{window.mockPortfolioReads=(window.mockPortfolioReads??0)+1;return {latest:window.mockSynced?{captured_at:new Date(Date.now()+1).toISOString(),snapshot_date:new Date().toISOString().slice(0,10),holdings:[],holdings_count:0,positions:{net:[],day:[]},available_margin:9900,holdings_market_value:0}:{captured_at:'2026-01-01T00:00:00Z'}};},zerodhaSyncPortfolio:async()=>{window.mockSyncCalls=(window.mockSyncCalls??0)+1;window.mockSynced=location.search.includes('legacy-recovery');return {status:'queued'};},zerodhaBasketReconciliation:async tag=>{const mode=new URL(location.href).searchParams.get('mode');if(!/^cx[0-9a-f]{18}$/.test(tag))throw Error('Unexpected attempt tag');if(!['response-lost','placed','reduced','resolved'].includes(mode)){window.mockReceiptChecks=(window.mockReceiptChecks??0)+1;return {resolved:false,unresolved:1,expected:1,skipped:0,checked_at:new Date().toISOString(),orders:[],rows:[{exchange:'NSE',tradingsymbol:'ADD',transaction_type:'BUY',reviewed_quantity:9,skipped_quantity:0,state:'unverified',reason:'No matching Kite order'}]};}if(mode==='resolved')return {resolved:true,unresolved:0,expected:1,skipped:1,orders:[]};const quantity=mode==='reduced'?3:window.mockQuantity;return {resolved:true,unresolved:0,expected:1,skipped:mode==='reduced'?1:0,orders:[{exchange:'NSE',tradingsymbol:'ADD',transaction_type:'BUY',status:'COMPLETE',order_id:'mock-receipt',quantity,filled_quantity:quantity,average_price:100}]};},zerodhaPlaceProtectedMarketOrdersSequenced:async data=>{if(!/^cx[0-9a-f]{18}$/.test(data.basket_attempt))throw Error('Attempt did not carry its reference');window.mockCalls=(window.mockCalls??0)+1;window.mockQuantity=data.orders[0].quantity;window.mockPayload=structuredClone(data);const mode=new URL(location.href).searchParams.get('mode');if(mode==='race')await new Promise(resolve=>setTimeout(resolve,100));window.mockDispatched=mode==='response-lost';const base={sell_results:[],buy_results:[{exchange:'NSE',tradingsymbol:'ADD',transaction_type:'BUY',quantity:window.mockQuantity,status:'placed',order_id:'mock-receipt'}],skipped_buy_results:[],messages:[],placed_count:1,failed_count:0,skipped_count:0};if(mode==='placed')return base;if(mode==='reduced')return {...base,buy_results:[{...base.buy_results[0],quantity:3}],skipped_buy_results:[{exchange:'NSE',tradingsymbol:'ADD',transaction_type:'BUY',quantity:window.mockQuantity-3,status:'skipped',error:'Synthetic explicit reduction'}],skipped_count:1};if(mode==='empty-id')return {...base,buy_results:[{...base.buy_results[0],order_id:''}]};if(mode==='omitted')return {...base,buy_results:[],placed_count:0};if(mode==='counts')return {...base,placed_count:0};if(mode==='partial')return {...base,buy_results:[{...base.buy_results[0],quantity:3}]};if(mode==='definitive')throw new APIError(422,'Synthetic validation rejection');if(mode==='resolved')return {sell_results:[],buy_results:[],skipped_buy_results:[{exchange:'NSE',tradingsymbol:'ADD',transaction_type:'BUY',quantity:window.mockQuantity,status:'skipped',error:'Synthetic affordable quantity is zero'}],messages:[],placed_count:0,failed_count:0,skipped_count:1};throw new Error(window.mockDispatched?'Synthetic response lost after mock dispatch':'Synthetic timeout before mock dispatch');}};");
// Synthetic broker read/approval responses. No URL outside localhost is permitted.
await writeFile(path.join(temporary,'api.ts'),(await readFile(path.join(temporary,'api.ts'),'utf8'))+`
const indiaHistory=apiService.getBasketScoreHistory;
apiService.getBasketScoreHistory=async p=>{
 if (p.as_of && p.symbols.includes('SAVED')) {
   const exchange=p.market==='india'?'NSE':'NASDAQ';
   const sequence=p.market==='india'?366:200;
   const final_id=p.market==='india'?523:624;
   if (p.basis!=='analysis_workflow_final'||p.analysis_final_id!==final_id) throw Error('Wrong saved final scope');
   return {market:p.market,symbols:p.symbols,days:p.days,as_of:p.as_of,window_start:new Date(Date.parse(p.as_of)-p.days*86400000).toISOString(),
     timezone:'UTC',truncated:false,notes:[],observations:[],basis:p.basis,analysis_final_id:final_id,
     workflow_finals:[
       ...(p.market==='india'?[{sequence:sequence-2,symbol:'SAVED',exchange,score:54,source:'published',covered_at:new Date(Date.parse(p.as_of)-3600000).toISOString()}]:[]),
       {sequence:sequence-1,symbol:'SAVED',exchange,score:62,source:'analysis_only',final_id:final_id-2,covered_at:new Date(Date.parse(p.as_of)-1800000).toISOString()},
       {sequence,symbol:'SAVED',exchange,score:75.25,source:'analysis_only',final_id,covered_at:p.as_of},
       {sequence,symbol:'ZERO',exchange,score:0,source:'analysis_only',final_id,covered_at:p.as_of}]};
 }
 if (p.market!=='us') return indiaHistory(p);
 return {market:'us',symbols:p.symbols,days:p.days,as_of:p.as_of,window_start:new Date(Date.parse(p.as_of)-p.days*86400000).toISOString(),
   timezone:'UTC',truncated:false,notes:[],observations:[],basis:'workflow_final',workflow_finals:[]};
};
apiService.getWorkflowScoreChart=async ({as_of})=>({start:new Date(Date.parse(as_of)-5*86400000).toISOString(),end:as_of,scores:[],purchases:[]});
apiService.indmoneyDisplayQuotes=async keys=>{const at=new Date().toISOString();return {provider:'Alpaca',feed:'iex',checked_at:at,missing:[],quote_estimates:[],quotes:keys.map(instrument=>({instrument,provider:'Alpaca',feed:'iex',currency:'USD',security_id:instrument,listing_mic:'XNAS',share_class:'common',price:instrument.endsWith('FIXSELL')?42.26:15,as_of:at,received_at:at,source:'US vendor Alpaca · IEX offline fixture'}))};};
apiService.post=async (endpoint,body)=>{if(endpoint.endsWith('/approvals')){window.fixtureApprovals??=[];window.fixtureApprovals.push({endpoint,body:structuredClone(body)});return {id:55,approved_at:new Date().toISOString()};}if(endpoint.endsWith('/buy-history/read')&&body.listings?.some(row=>row.symbol==='SAVED')){
 const {exchange}=body.listings.find(row=>row.symbol==='SAVED');
 const units=exchange==='NSE'?2:0.43219876;
 return {[exchange+':SAVED']:[{id:19,symbol:'SAVED',exchange,side:'BUY',trade_date:'2026-01-09',executed_at:'2026-01-09T12:00:00Z',
   quantity:units,price:20,purchase_workflow_sequence:159,purchase_final_score:60,purchase_score:57,purchase_score_count:2,buy_screeners:['Original purchase screener']}]};
}if(endpoint.endsWith('/read'))return {};throw Error('Unexpected fixture POST: '+endpoint);};
`);
await writeFile(path.join(temporary,'loader.cjs'),`const ts=require(${JSON.stringify(require.resolve('typescript'))});module.exports=function(s){return ts.transpileModule(s,{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020},fileName:this.resourcePath}).outputText;};`);
await writeFile(path.join(temporary,'css-loader.cjs'),`module.exports=function(s){const names=[...s.matchAll(/\\.([a-zA-Z_][\\w-]*)/g)].map(m=>m[1]);return 'module.exports='+JSON.stringify(Object.fromEntries(names.map(n=>[n,n])))+';';};`);
let browser,server;
try{
 const w=require('next/dist/compiled/webpack/webpack');await new Promise((resolve,reject)=>w.webpack({mode:'development',devtool:false,entry:path.join(temporary,'entry.tsx'),output:{path:temporary,filename:'bundle.js'},resolve:{extensions:['.tsx','.ts','.js'],modules:[path.join(frontend,'node_modules'),'node_modules'],alias:{'@/services/api$':path.join(temporary,'api.ts'),'@':frontend}},module:{rules:[{test:/\.tsx?$/,use:path.join(temporary,'loader.cjs')},{test:/\.css$/,use:path.join(temporary,'css-loader.cjs')}]},plugins:[new w.webpack.DefinePlugin({'process.env.NODE_ENV':JSON.stringify('development'),'process.env':JSON.stringify({NEXT_PUBLIC_BASKET_V2:'true'})})]},(e,s)=>e?reject(e):s.hasErrors()?reject(new Error(s.toString({all:false,errors:true}))):resolve()));
 const bundle=await readFile(path.join(temporary,'bundle.js')),styles=(await readFile(path.join(frontend,'components/BasketMetricPopup.module.css'),'utf8')).replaceAll(':global(.dark)','.dark');
 const v2Styles=(await readFile(path.join(frontend,'app/globals.css'),'utf8')).split('/* Parallel Basket presentation.')[1];assert.ok(v2Styles);
 const html=`<!doctype html><meta charset='utf-8'><style>:root{color-scheme:light dark;--card:light-dark(white,#18202b);--card-foreground:light-dark(#172132,#eee);--muted-foreground:light-dark(#45546a,#bfcbd9);--border:light-dark(#ddd,#485263);--background:light-dark(#fff,#151a21)}${styles} /* Parallel Basket presentation.${v2Styles} body{font:14px sans-serif}button,input{padding:8px;margin:3px}td,th{padding:8px;border:1px solid #ccc}section[data-testid=basket]{position:relative;background:white;padding:16px}.fixed{position:relative}.inset-0{inset:0}.z-\\[90\\]{z-index:90}.flex{display:flex}.items-center{align-items:center}.justify-center{justify-content:center}.bg-white{background:white}.overflow-auto{overflow:auto}.max-h-\\[85vh\\]{max-height:85vh}</style><div id='root'></div><script src='/bundle.js'></script>`;
 server=createServer((req,res)=>{const url=new URL(req.url,'http://127.0.0.1');if(url.pathname==='/'){res.setHeader('Content-Type','text/html');return res.end(html);}if(url.pathname==='/bundle.js'){res.setHeader('Content-Type','text/javascript');return res.end(bundle);}let data;
 if(url.pathname==='/fixtures/quotes'){counters.quotes++;const symbols=url.searchParams.get('symbols').split(',');data={quotes:symbols.map(s=>({instrument:'NSE:'+s,price:100,as_of:asOf,source:'Kite offline fixture'})),missing:[],upstox_quotes:symbols.filter(s=>s!=='CCC').map(s=>({instrument:'NSE:'+s,price:s==='HAL'?4853.7:100,as_of:asOf,source:'Upstox offline fixture · older last trade · display only'}))};}
 else if(url.pathname==='/fixtures/capabilities'){counters.capabilities++;data={upstox_ltp_enabled:true};}
 else if(url.pathname==='/fixtures/history'){counters.history++;const days=Number(url.searchParams.get('days'));data={market:'india',symbols:url.searchParams.get('symbols').split(','),days,as_of:asOf,window_start:new Date(Date.parse(asOf)-days*86400000).toISOString(),timezone:'Asia/Kolkata',truncated:false,notes:['OFFLINE fixture'],observations:Object.entries(scores).map(([symbol,score],i)=>({id:i+1,run_id:i+1,symbol,exchange:'NSE',score,covered_at:asOf,completed:true,coverage_status:'suggested',formula_version:'offline-fixture'}))};}
 else{counters.denied++;res.writeHead(404);return res.end('Unexpected fixture request');}res.setHeader('Content-Type','application/json');res.end(JSON.stringify(data));});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const origin='http://127.0.0.1:'+server.address().port;
 browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE?{executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE}:{})});
 const context=await browser.newContext({viewport:{width:1800,height:1100},serviceWorkers:'block'}),denied=[];
 await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin!==origin){denied.push(url.origin);return route.abort('blockedbyclient');}return route.continue();});
 const results=[],payloads={};
 const viewUrl=mode=>origin+'/?mode='+mode+'&presentation='+presentation;
 async function fullColumns(page) {
   await page.locator('[data-basket-presentation="'+presentation+'"]').waitFor();
   if(presentation==='v2') await page.getByRole('button',{name:'All columns',exact:true}).click();
 }
 const us=await context.newPage(),usErrors=[];
 us.on('pageerror',e=>{usErrors.push(e.message);console.error('US PAGEERROR',e.message);});
 await us.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async content=>{window.fixtureClipboard=content;}}}));
 await us.goto(viewUrl('us'));await fullColumns(us);
 const usDialog=us.getByRole('dialog',{name:'IndMoney Final Order Basket',exact:true});
 const reviewTrigger=usDialog.getByRole('button',{name:'Review Final Order',exact:true});
 await reviewTrigger.waitFor();
 assert.equal(await reviewTrigger.isDisabled(),true);
 for(const symbol of ['FIXSELL','FIXBUY']){
   const checkbox=usDialog.getByLabel('Select NASDAQ '+symbol,{exact:true});
   await us.waitForFunction(s=>{const n=document.querySelector('[aria-label="Select NASDAQ '+s+'"]');return n&&!n.disabled;},symbol);
   await checkbox.check();
 }
 await usDialog.getByRole('status').filter({hasText:'2 selected'}).waitFor();
 await usDialog.getByRole('button',{name:presentation==='v1'?'Switch to Basket 2':'Switch to original Basket',exact:true}).click();
 await us.locator('[data-basket-presentation="'+(presentation==='v1'?'v2':'v1')+'"]').waitFor();
 await usDialog.getByRole('status').filter({hasText:'2 selected'}).waitFor();
 assert.equal(await us.evaluate(()=>window.fixtureApprovals?.length??0),0);
 await usDialog.getByRole('button',{name:presentation==='v1'?'Switch to original Basket':'Switch to Basket 2',exact:true}).click();
 await fullColumns(us);
 await reviewTrigger.click();
 const usReview=us.getByRole('dialog',{name:'Review Final Order',exact:true});
 await usReview.waitFor();
 const copy=usReview.getByRole('button',{name:'Copy selected orders',exact:true});
 await copy.click();
 await us.getByText('Selected orders copied.',{exact:true}).waitFor();
 const clipboard=await us.evaluate(()=>window.fixtureClipboard);
 assert.match(clipboard,/NASDAQ:FIXSELL\tSELL\t0\.43219876\t/);
 assert.match(clipboard,/NASDAQ:FIXBUY\tBUY\t/);
 const freeze=usReview.getByRole('button',{name:'Freeze approved basket',exact:true});
 await freeze.click();
 await usReview.getByRole('button',{name:'Approval saved',exact:true}).waitFor();
 assert.equal(await usReview.getByRole('button',{name:'Approval saved',exact:true}).isDisabled(),true);
 const approvals=await us.evaluate(()=>window.fixtureApprovals.map(entry=>{const {request_id,...body}=entry.body;if(!request_id)throw Error('No approval request reference');return {...entry,body};}));
 assert.equal(approvals.length,1);
 const previewTotals=await usReview.locator('dl').first().innerText();
 assert.equal(await us.evaluate(()=>window.unexpectedUSExecution??0),0);
 await usReview.getByRole('button',{name:'Back to basket',exact:true}).click();
 await usDialog.getByLabel('Select NASDAQ FIXSELL',{exact:true}).uncheck();
 await usDialog.getByLabel('Select NASDAQ FIXBUY',{exact:true}).uncheck();
 assert.equal(await reviewTrigger.isDisabled(),true);
 assert.deepEqual(usErrors,[]);
 results.push({mode:'us-native-final-preview',clipboard,approvals,previewTotals,realOrderRequests:0});
 await us.close();
 const inrApproval=await context.newPage();
 await inrApproval.goto(viewUrl('india-freeze'));await fullColumns(inrApproval);
 const inrFreeze=inrApproval.getByRole('button',{name:'Freeze approved basket',exact:true});
 await inrFreeze.waitFor();
 await inrApproval.waitForFunction(()=>Array.from(document.querySelectorAll('button')).some(n=>n.innerText==='Freeze approved basket'&&!n.disabled));
 assert.equal(await inrApproval.evaluate(()=>window.fixtureApprovals?.length??0),0);
 await inrFreeze.click();
 await inrApproval.getByRole('button',{name:'Approval saved',exact:true}).waitFor();
 const inrApprovals=await inrApproval.evaluate(()=>window.fixtureApprovals.map(entry=>{const {request_id,...body}=entry.body;if(!request_id)throw Error('No approval request reference');return {...entry,body};}));
 assert.equal(inrApprovals.length,1);
 assert.equal(inrApprovals[0].body.final_id,356);
 assert.equal(await inrApproval.evaluate(()=>window.mockCalls??0),0);
 await inrApproval.getByRole('button',{name:presentation==='v1'?'Switch to Basket 2':'Switch to original Basket',exact:true}).click();
 assert.equal(await inrApproval.getByRole('button',{name:'Approval saved',exact:true}).isDisabled(),true);
 assert.equal(await inrApproval.evaluate(()=>window.fixtureApprovals.length),1);
 results.push({mode:'india-native-freeze',approvals:inrApprovals,retainedFreezeOnSwitch:true,realOrderRequests:0});
 await inrApproval.close();
 if(process.env.BASKET_US_ONLY!=='true'){
 const swing=await context.newPage(), swingErrors=[];
 swing.on('pageerror',error=>swingErrors.push(error.message));
 await swing.goto(viewUrl('swing'));await fullColumns(swing);
 const swingBasket=swing.getByRole('dialog',{name:'Zerodha India Place Order Basket',exact:true});
 await swingBasket.getByRole('status').filter({hasText:'0 selected'}).waitFor();
 const swingBuy=swingBasket.getByRole('row').filter({has:swing.getByLabel('Select NSE SWING',{exact:true})});
 const swingWait=swingBasket.getByRole('row').filter({has:swing.getByLabel('Select NSE WAIT',{exact:true})});
 assert.equal(await swingBuy.locator('[data-basket-column="Units"]').textContent(),'3');
 assert.equal(await swingBuy.locator('[data-basket-column="Action Zerodha Amount"]').textContent(),'₹225.00');
 assert.equal(await swingBuy.locator('[data-basket-column="Weight Difference"]').textContent(),'-4.5%');
 assert.equal(await swingWait.locator('[data-basket-column="Action"]').textContent(),'Wait');
 assert.equal(await swingWait.getByRole('checkbox').isDisabled(),true);
 await swingBuy.getByRole('checkbox').check();
 await swingBasket.getByRole('status').filter({hasText:'1 selected'}).waitFor();
 assert.equal(await swingBasket.getByRole('button',{name:'Place Order',exact:true}).isDisabled(),true);
 await swingBasket.getByRole('button',{name:'Open saved Swing details for NSE:SWING'}).click();
 const swingDetails=swing.getByRole('dialog',{name:'NSE:SWING',exact:true});
 assert.match(await swingDetails.textContent(),/Saved fixture quote/);
 await swingDetails.getByRole('button',{name:'Done',exact:true}).click();
 await swingBasket.getByRole('button',{name:'Portfolio Parameters',exact:true}).click();
 const swingLimits=swing.getByRole('dialog',{name:'Portfolio Parameters',exact:true});
 assert.match(await swingLimits.textContent(),/Cash reserve₹500.00/);
 await swingLimits.getByRole('button',{name:'Done',exact:true}).click();
 await swingBuy.getByRole('checkbox').uncheck();
 await swingBasket.getByRole('status').filter({hasText:'0 selected'}).waitFor();
 assert.equal(await swing.evaluate(()=>window.mockCalls??0),0);
 assert.deepEqual(swingErrors,[]);
 results.push({mode:'swing', frozenDraft:true, unrelatedReviewRowUnselectable:true, brokerDisabled:true, errors:swingErrors});
 await swing.close();
 for(const mode of ['never-sent','response-lost','budget','stale','missing','definitive','resolved','empty-id','omitted','counts','partial','placed','reduced']){
 const page=await context.newPage(),errors=[];page.on('pageerror',e=>{errors.push(e.message);console.error('PAGEERROR',e.message)});let confirmations=0;
 page.on('dialog',async d=>{confirmations++;await d.accept();});
 await page.goto(viewUrl(mode));await page.evaluate(()=>localStorage.clear());await page.reload();await fullColumns(page);
 await page.getByRole('button',{name:'ADD Historical Weighted Score calculation',exact:true}).waitFor();
 const button=page.getByRole('button',{name:'Place Order',exact:true}).first();
 await page.getByRole('button',{name:'ADD Historical Weighted Score calculation',exact:true}).filter({hasText:'100.00000'}).waitFor();
 assert.equal(await page.getByLabel('Select NSE ADD',{exact:true}).count(),1);
 if(mode==='budget'||mode==='stale'||mode==='missing'){
 assert.equal(await button.isDisabled(),true);
 if (mode==='missing') {
   // Match the existing reference-price or verified-price warning; neither permits execution.
   await page.getByRole('status').filter({hasText:/Orders require a current Upstox quote|Verified prices are needed to calculate share quantities|Verified Upstox prices are required for this basket/}).first().waitFor();
   assert.equal(await button.isDisabled(),true);
   await page.getByRole('button',{name:'Retry prices',exact:true}).first().waitFor();
 }
 else {
   await page.evaluate(()=>window.fixtureSubmit());
   assert.match(await page.evaluate(()=>window.fixtureState.error), mode==='budget' ? /exceed available margin/ : /Last Upstox trade/);
 }
 assert.equal(await page.evaluate(()=>window.mockCalls??0),0);results.push({mode,budgetBlocked:true,mockCalls:0,confirmations});await page.close();continue;
 }
 await page.waitForFunction(()=>window.fixtureState?.blocked===null);assert.equal(await button.isEnabled(),true);
 const beforeSwitch=await page.evaluate(()=>({selected:window.fixtureState.selected,mockCalls:window.mockCalls??0}));
 await page.getByRole('button',{name:presentation==='v1'?'Switch to Basket 2':'Switch to original Basket',exact:true}).click();
 await page.locator('[data-basket-presentation="'+(presentation==='v1'?'v2':'v1')+'"]').waitFor();
 assert.deepEqual(await page.evaluate(()=>({selected:window.fixtureState.selected,mockCalls:window.mockCalls??0})),beforeSwitch);
 await page.getByRole('button',{name:presentation==='v1'?'Switch to original Basket':'Switch to Basket 2',exact:true}).click();
 await fullColumns(page);
 assert.equal(await button.isEnabled(),true);
 await button.click();
 await page.waitForFunction(()=>window.mockCalls===1);
 payloads[mode]=await page.evaluate(()=>{const payload=structuredClone(window.mockPayload);delete payload.basket_attempt;return payload;});
 if(['placed','reduced','response-lost','resolved'].includes(mode)){
   await page.getByText(/Reconciled with Kite/).waitFor();
   await page.waitForFunction(()=>window.fixtureState?.placing===false&&window.fixtureState?.selected.length===0&&window.fixtureState?.blocked===null);
   assert.equal(await page.getByText(/Could not place protected MARKET orders/).count(),0);
   if(mode!=='resolved') assert.equal(await page.evaluate(()=>JSON.parse(localStorage.getItem('credx:zerodha:basket-attempt:v1:71')).state),'reconciled');
   else assert.equal(await page.evaluate(()=>localStorage.length),0);
   assert.equal(await button.isDisabled(),true);assert.equal(await page.evaluate(()=>window.mockCalls),1);
   results.push({mode,receiptAccepted:true,placedRowDeselected:true,confirmations});await page.close();continue;
 }
 if(mode==='definitive'){
   await page.getByText('Synthetic validation rejection').waitFor();
   await page.waitForFunction(()=>window.fixtureState?.blocked===null);
   assert.equal(await page.evaluate(()=>localStorage.length),0);results.push({mode,blocked:false,confirmations});await page.close();continue;
 }
 await page.getByText(/1 prior basket row is unverified/).first().waitFor();
 assert.equal(await button.isDisabled(),true);const after=await page.evaluate(()=>({state:window.fixtureState,calls:window.mockCalls,dispatched:window.mockDispatched}));
 assert.equal(await page.getByRole('checkbox',{name:'Select or deselect all basket rows',exact:true}).isChecked(),false);
 assert.equal(await page.getByRole('checkbox',{name:'Select or deselect all basket rows',exact:true}).isDisabled(),true);
 await page.getByText('Previous basket order receipts (1)',{exact:true}).click();
 const receiptTable=page.getByRole('table',{name:'Previous basket order receipts',exact:true});
 assert.match(await receiptTable.innerText(),/No matching Kite order/);
 const reads=await page.evaluate(()=>window.mockReceiptChecks);
 await page.getByRole('button',{name:'Check Kite again',exact:true}).click();
 await page.waitForFunction(reads=>window.mockReceiptChecks>reads,reads);
 assert.equal(await page.evaluate(()=>window.mockCalls),1);
 const described=await button.getAttribute('aria-describedby');assert.ok(described);await page.getByText('Why Place Order is unavailable').click();assert.match(await page.locator('[id="'+described+'"]').textContent(),/prior basket row is unverified/);
 await page.getByLabel('Close Zerodha basket preview',{exact:true}).click();await page.getByRole('button',{name:'Reopen fixture',exact:true}).click();assert.equal(await page.getByRole('button',{name:'Place Order',exact:true}).first().isDisabled(),true);
 await page.reload();await page.waitForFunction(()=>window.fixtureState?.blocked?.includes('previous order attempt'));assert.equal(await page.getByRole('button',{name:'Place Order',exact:true}).first().isDisabled(),true);
 assert.equal(confirmations,1);results.push({mode,after,lockedAfterReopen:true,lockedAfterReload:true,confirmations,errors});assert.deepEqual(errors,[]);await page.close();
 }

 for (const mode of ['legacy-recovery','legacy-open','legacy-today']) {
   const page=await context.newPage();
   await page.addInitScript(mode=>{
     const startedAt=new Date(Date.now()-(mode==='legacy-today'?1000:2*86400000)).toISOString();
     localStorage.setItem('credx:zerodha:basket-attempt:v1:71',JSON.stringify({startedAt,state:'uncertain'}));
   },mode);
   await page.goto(viewUrl(mode));await fullColumns(page);
   if (mode==='legacy-recovery') {
     await page.waitForFunction(()=>window.fixtureRebuild && window.fixtureState?.blocked===null);
     assert.equal(await page.evaluate(()=>window.mockSyncCalls),1);
   } else {
     const expected=mode==='legacy-today'?/next daily reset/:/open orders or an incomplete order book/;
     await page.getByText(expected).first().waitFor();
     assert.equal(await page.getByRole('button',{name:'Place Order',exact:true}).first().isDisabled(),true);
     assert.equal(await page.evaluate(()=>window.mockSyncCalls??0),0);
   }
   assert.equal(await page.getByLabel('I checked the attempt date in Zerodha',{exact:false}).count(),0);
   assert.equal(await page.evaluate(()=>window.mockCalls??0),0);
   results.push({mode,automaticRebuild:mode==='legacy-recovery',mockOrders:0});
   await page.close();
 }

 // A settled receipt must not send an analysis-only preview back into preparation.
 const analysisPage=await context.newPage();
 await analysisPage.addInitScript(()=>{
   const startedAt=new Date(Date.now()-120_000).toISOString();
   localStorage.setItem('credx:zerodha:basket-attempt:v1:71',JSON.stringify({
     startedAt,state:'reconciled',reconciledAt:Date.now()-60_000,
   }));
 });
 await analysisPage.goto(viewUrl('analysis-only'));
 await analysisPage.waitForFunction(()=>window.fixtureState?.staleAfterBasketReconciliation);
 const analysisDialog=analysisPage.getByRole('dialog',{name:'Zerodha India Place Order Basket',exact:true});
 const partialResult=analysisDialog.getByText('PARTIAL / ANALYSIS-ONLY — no executable orders',{exact:true});
 const assertSavedScores = async (dialog, exchange) => {
   const preview=dialog.getByRole('table',{name:'Order preview',exact:true});
   const saved=preview.getByRole('row').filter({hasText:exchange+':SAVED'});
   const zero=preview.getByRole('row').filter({hasText:exchange+':ZERO'});
   assert.equal(await preview.getByRole('row').count(),3);
   assert.match(await saved.innerText(),/75\.25 \/ 100/);
   assert.match(await saved.innerText(),/Saved fixture screener/);
   assert.match(await saved.innerText(),/Trim/);
   assert.equal(await zero.getByRole('button',{name:'0.00 / 100',exact:true}).count(),1);
   assert.equal(await preview.locator('input[type=checkbox]:enabled').count(),0);
   assert.equal(await preview.locator('[data-basket-v2-executable="true"]').count(),0);
   await saved.getByRole('button',{name:'75.25 / 100',exact:true}).click();
   const savedScore=dialog.page().getByRole('dialog',{name:'Current Workflow final score',exact:true});
   await savedScore.getByText('Saved workflow calculation',{exact:true}).waitFor();
   assert.equal(await savedScore.getByRole('button',{name:'Refresh scores and basket',exact:true}).count(),0);
   await savedScore.getByRole('button',{name:'Done',exact:true}).click();
   const allColumns=dialog.getByRole('button',{name:'All columns',exact:true});
   const headerIds = () => preview.locator('thead th[data-basket-column]:visible').evaluateAll(headers=>headers.map(header=>header.getAttribute('data-basket-column')));
   const broker=exchange==='NSE'?'Zerodha':'Indmoney';
   const dateFields=['Buy Date','Buy Screener','Purchase Workflow','Purchase-time final score','Buy Qty','Buy Price',
     'Buy Amount','Current Value','P&L','Net chg.','Day chg.','5-day mean of Workflow final score at the time of purchase'];
   const initial=['Selection','Stock','Buy History','Screener','Score','Consensus','Side','Historical Weighted Score','Entry','Current Weight','Target Weight',
     'Weight Difference','Action New',`Action ${broker} Stocks`,`Action ${broker} Amount`,`Target ${broker} Stocks`,`Target ${broker} Amount`,
     'Units','%',exchange==='NSE'?'Upstox LTP':'Vendor LTP','Quoted LTP','Limit Price','Amount','Order Type','Status'];
   if (await allColumns.count()) await allColumns.click();
   const buy = preview.getByRole('button',{name:'Buy History',exact:true});
   const scores = preview.getByRole('button',{name:'Show scorecard columns',exact:true});
   assert.deepEqual(await headerIds(),initial);
   const mean = exchange==='NSE'?'63.75000':'68.62500';
   const priorMean = saved.getByRole('button',{name:'SAVED Historical Weighted Score calculation',exact:true}).filter({hasText:mean});
   await priorMean.waitFor();
   assert.match(await saved.locator('td[data-basket-column="Historical Weighted Score"]').innerText(),/2 analysis only/);
   assert.equal(await zero.locator('td[data-basket-column="Historical Weighted Score"]').getAttribute('data-sort-value'),'0');
   await priorMean.click();
   const meanDetail = dialog.page().getByRole('dialog',{name:'5-day mean of Workflow final score',exact:true});
   await meanDetail.getByText('Mean Workflow final score',{exact:true}).waitFor();
   assert.match(await meanDetail.innerText(),exchange==='NSE'?/63\.75 \/ 100/:/68\.625 \/ 100/);
   assert.match(await meanDetail.innerText(),/Current basket · Analysis only/);
   if(exchange==='NSE') assert.match(await meanDetail.innerText(),/Published ·/);
   await meanDetail.getByRole('button',{name:'Done',exact:true}).click();
   await scores.click();
   const technical=preview.locator('th[data-column-label="scorecard:technical"]');
   await technical.waitFor({state:'visible'});
   assert.match(await technical.innerText(),/^Technical/);
   await buy.click();
   await preview.getByText('Original purchase screener',{exact:true}).first().waitFor();
   const expanded = [...initial];
   expanded.splice(expanded.indexOf('Score')+1,0,'scorecard:technical');
   expanded.splice(expanded.indexOf('Buy History')+1,0,...dateFields);
   assert.deepEqual(await headerIds(),expanded);
   assert.match(await saved.locator('td[data-basket-column="Current Weight"]').innerText(),/^[0-9.]+%$/);
   assert.equal(await saved.locator('td[data-basket-column="Units"]').innerText(),'—');
   await buy.click();
   await dialog.getByRole('button',{name:'Hide scorecard columns',exact:true}).click();
   await technical.waitFor({state:'detached'});
   if (await allColumns.count()) {
     await dialog.getByRole('button',{name:'Compact',exact:true}).click();
     await preview.locator('th[data-basket-column="Historical Weighted Score"]').waitFor({state:'hidden'});
     await allColumns.click();
     await preview.locator('th[data-basket-column="Historical Weighted Score"]').waitFor({state:'visible'});
   }
 };
 const checkAnalysisOrderTable=async()=>{
   await partialResult.waitFor();
   await assertSavedScores(analysisDialog,'NSE');
   const incomplete=analysisDialog.getByRole('list',{name:'Incomplete Stage 2 sources'});
   assert.deepEqual(await incomplete.getByRole('listitem').allTextContents(),[
     'Trend & Pullback Scan · 21 candidates lacked verified six-month chart data.Latest chart check · 2 chart gaps',
     'Tight Base Scan · Same-run Screener.in capture timed out.',
     'Base & Reclaim Scan · Same-run Screener.in capture timed out.',
   ]);
   assert.equal(await analysisDialog.getByRole('link',{name:'View India run #366 evidence'}).getAttribute('href'),'/console/auto-rebalance-runs/zerodha/366');
   assert.equal(await analysisDialog.getByRole('button',{name:'Place Order',exact:true}).isDisabled(),true);
   assert.equal(await analysisDialog.getByRole('button',{name:'Freeze approved basket',exact:true}).isDisabled(),true);
 };
 await checkAnalysisOrderTable();
 await analysisDialog.getByRole('button',{name:presentation==='v1'?'Switch to Basket 2':'Switch to original Basket',exact:true}).click();
 await checkAnalysisOrderTable();
 assert.equal(await analysisDialog.getByText('Refreshing Kite holdings and rebuilding this basket.',{exact:true}).count(),0);
 const recoveryCalls=await analysisPage.evaluate(()=>({
   reads:window.mockPortfolioReads??0,syncs:window.mockSyncCalls??0,orders:window.mockCalls??0,
 }));
 assert.deepEqual(recoveryCalls,{reads:0,syncs:0,orders:0});
 results.push({mode:'analysis-only-with-settled-receipt',...recoveryCalls});
 await analysisPage.close();

 const emptyPage=await context.newPage();
 await emptyPage.goto(viewUrl('analysis-empty'));
 const emptyTable=emptyPage.getByRole('table',{name:'Order preview',exact:true});
 await emptyTable.getByText('No saved listings to preview for India run #366.',{exact:true}).waitFor();
 assert.equal(await emptyTable.getByRole('row').count(),2);
 await emptyPage.close();

 const partialUsPage=await context.newPage();
 await partialUsPage.goto(viewUrl('us-analysis-only'));
 const partialUs=partialUsPage.getByRole('dialog',{name:'IndMoney Final Order Basket',exact:true});
 const checkPartialUs=async()=>{
   await assertSavedScores(partialUs,'NASDAQ');
   assert.equal(await partialUs.getByRole('button',{name:'Review Final Order',exact:true}).isDisabled(),true);
   assert.equal(await partialUs.getByRole('button',{name:'Copy selected orders',exact:true}).count(),0);
   assert.equal(await partialUs.getByRole('link',{name:'View US run #200 evidence'}).getAttribute('href'),'/console/auto-rebalance-runs/indmoneyUs/200');
   assert.match(await partialUs.getByRole('list',{name:'Incomplete Stage 2 sources'}).innerText(),/Saved directory unavailable/);
   await partialUs.getByRole('region',{name:'Saved partial holdings acquisition history',exact:true}).waitFor();
 };
 await checkPartialUs();
 await partialUs.getByRole('button',{name:presentation==='v1'?'Switch to Basket 2':'Switch to original Basket',exact:true}).click();
 await checkPartialUs();
 const partialUsCalls=await partialUsPage.evaluate(()=>({
   approvals:window.fixtureApprovals?.length??0,orders:window.unexpectedUSExecution??0,
 }));
 assert.deepEqual(partialUsCalls,{approvals:0,orders:0});
 results.push({mode:'us-analysis-only-saved-scores',...partialUsCalls});
 await partialUsPage.close();

 // Exercise real Web Locks and localStorage across two simultaneous browser pages.
 const seed=await context.newPage();await seed.goto(viewUrl('never-sent'));await seed.evaluate(()=>localStorage.clear());await seed.close();
 const racers=await Promise.all([context.newPage(),context.newPage()]);
 await Promise.all(racers.map(async page=>{await page.goto(viewUrl('race'));await fullColumns(page);await page.waitForFunction(()=>window.fixtureState?.blocked===null);await page.evaluate(()=>{window.raceConfirmations=0;window.confirm=()=>{window.raceConfirmations++;return true;};});}));
 await Promise.all(racers.map(page=>page.evaluate(()=>window.fixtureSubmit())));
 const race=await Promise.all(racers.map(page=>page.evaluate(()=>({mockCalls:window.mockCalls??0,confirmations:window.raceConfirmations,state:window.fixtureState,record:JSON.parse(localStorage.getItem('credx:zerodha:basket-attempt:v1:71'))}))));
 assert.equal(race.reduce((n,row)=>n+row.mockCalls,0),1);for(const row of race){assert.ok(row.state.blocked);assert.deepEqual(Object.keys(row.record).sort(),['startedAt','state','tag']);}
 results.push({mode:'two-page simultaneous admission',pages:race,totalMockCalls:1});await Promise.all(racers.map(page=>page.close()));
 }
 assert.deepEqual(denied,[]);console.log(JSON.stringify({presentation,results,payloads,externalRequests:denied,realOrderRequests:0},null,2));
}finally{if(browser)await browser.close();if(server)await new Promise(r=>server.close(r));await rm(temporary,{recursive:true,force:true});}
