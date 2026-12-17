#!/usr/bin/env node
/** Offline component acceptance. No real auth, backend, credentials or provider. */
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp,readFile,writeFile,rm} from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import ts from 'typescript';
import {chromium} from 'playwright';
const require=createRequire(import.meta.url),frontend=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const temporary=await mkdtemp(path.join(os.tmpdir(),'credx-basket-fixture-'));
const counters={quotes:0,history:0,capabilities:0,denied:0},results=[],asOf='2026-10-28T12:00:00Z',scores={AAA:3,BBB:2,CCC:-1,DDD:2,CGPOWER:-1,HAL:-1,ONGC:-1,BEL:-1,OIL:-1,ICICIBANK:1,ZADD:1.5,HOLD:0};
const modulePath=name=>JSON.stringify(path.join(frontend,name));
const workflow=await readFile(path.join(frontend,'app/console/dashboard/_components/RebalanceWorkflowSections.tsx'),'utf8');
const ast=ts.createSourceFile('workflow.tsx',workflow,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
const wrapper=ast.statements.find(n=>ts.isFunctionDeclaration(n)&&n.name?.text==='ZerodhaBasketPreviewDialog');assert.ok(wrapper);
const sortNames=['ZERODHA_BASKET_SECTION_ORDER','ZERODHA_BASKET_INCREASING_SCORE_ACTIONS','ZERODHA_BASKET_DECREASING_SCORE_ACTIONS','getZerodhaBasketActionForPercent','getZerodhaBasketScore','compareZerodhaBasketOrdersByScore'];
const sorter=sortNames.map(name=>{const node=ast.statements.find(n=>ts.isFunctionDeclaration(n)?n.name?.text===name:ts.isVariableStatement(n)&&n.declarationList.declarations.some(d=>d.name.getText(ast)===name));assert.ok(node,name);return node.getText(ast);}).join('\n');
const entry=`
import React,{useState,useEffect} from 'react';import {createRoot} from 'react-dom/client';
import {useBasketDisplayQuotes,useBasketDisplayCalculations} from ${modulePath('components/BasketDisplayCalculations.tsx')};
import {BasketColumnTable,BasketColumnPicker,BasketColumnRename} from ${modulePath('components/BasketColumnPicker.tsx')};
import {BasketDraftUnits} from ${modulePath('components/BasketDraftUnits.tsx')};
import {BasketMarketClosedNotice} from ${modulePath('components/BasketMarketClosedNotice.tsx')};
import {suggestedDraftUnits,editableDraftAmount,editableDraftIssues} from ${modulePath('lib/basketEditableDraft.ts')};
import {PortfolioParametersTile} from ${modulePath('components/PortfolioParametersTile.tsx')};
import {PortfolioTradeReconciliation} from ${modulePath('components/PortfolioTradeReconciliation.tsx')};
import {DashboardPreferences} from ${modulePath('app/console/dashboard/preferences.tsx')};
import {basketActionGroup,kiteWeightContext,kiteHoldingQuantity,verifiedFetchedDisplayQuote} from ${modulePath('lib/basketDisplayCalculations.ts')};
import {AuthContext,useAuth} from ${modulePath('hooks/useAuth.ts')};
import {readBasketColumnLayout,writeBasketColumnLayout,emptyBasketColumnLayout} from ${modulePath('lib/basketColumnPreferences.ts')};
const snapshot={captured_at:'${asOf}',snapshot_date:'2026-10-28',holdings_count:2,available_margin:350,holdings:[{exchange:'NSE',tradingsymbol:'BBB',quantity:4,t1_quantity:1,last_price:100},{exchange:'NSE',tradingsymbol:'CCC',quantity:3,t1_quantity:0,last_price:50}]};
const full=new URL(location.href).searchParams.has('allrows');
if(full){snapshot.holdings.push(...[['CGPOWER',13],['HAL',5],['ONGC',3],['BEL',2],['OIL',1],['ICICIBANK',20],['ZADD',1]].map(([tradingsymbol,quantity])=>({exchange:'NSE',tradingsymbol,quantity,t1_quantity:0,last_price:100})));snapshot.holdings_count=snapshot.holdings.length;}
const source=Object.entries(full?${JSON.stringify(scores)}:{AAA:3,BBB:2,CCC:-1,DDD:2}).map(([symbol,score])=>({symbol,score}));
const executable=JSON.stringify([{symbol:'BBB',units:2,amount:200},{symbol:'CCC',units:3,amount:150}]);
${sorter}
${wrapper.getText(ast)}
function ScopedZerodhaBasketPreviewDialog({open,onClose,columnPreferences}){
 const[marketNotice,setMarketNotice]=useState(false);const[edited,setEdited]=useState({}),[selected,setSelected]=useState(new Set());const[menu,setMenu]=useState(null);const[renaming,setRenaming]=useState(null);const quotes=useBasketDisplayQuotes(open,'india',source.map(s=>'NSE:'+s.symbol),'offline-fixture-v1');const assets=kiteWeightContext(snapshot);
 const stocks=source.map(row=>{const h=kiteHoldingQuantity(snapshot,row.symbol,'NSE'),q=verifiedFetchedDisplayQuote(quotes.upstoxQuotes,row.symbol,'NSE');return{...row,exchange:'NSE',action:row.symbol==='CCC'?'Sell All':row.symbol==='BBB'?'Trim':'Hold',currentValue:assets.values.get('NSE:'+row.symbol)??0,holdingQuantity:h?.quantity,holdingAsOf:h?.asOf,holdingSource:h?.source,ltp:100,limitPrice:999,upstoxLtp:q?.price,upstoxAsOf:q?.asOf,upstoxSource:q?.source};});
 const c=useBasketDisplayCalculations(open,'india',stocks,assets.totalAssets,'${asOf}','Zerodha',{portfolioValue:assets.portfolioValue,availableMargin:350});if(!open)return null;
 const asDraft=s=>{const m=c.metrics(s),units=Object.hasOwn(edited,s.symbol)?edited[s.symbol]:suggestedDraftUnits(m.actionSizing.stocks);return {id:s.symbol,symbol:s.symbol,exchange:s.exchange,side:['Sell All','Trim'].includes(m.comparison.action)?'SELL':'BUY',percent:s.holdingQuantity?units/s.holdingQuantity*100:100,units,amount:editableDraftAmount(units,m.actionSizing.price),detail:{calculatedScore:s.score},draftContext:{action:m.comparison.action}};};
 const sortedStocks=[...stocks].sort((a,b)=>compareZerodhaBasketOrdersByScore(asDraft(a),asDraft(b)));
 return <><section role='dialog' aria-label='Offline basket fixture' data-testid='basket' inert={c.popupOpen||menu||renaming||marketNotice?true:undefined}>
 <h1>OFFLINE fixture · dummy user 71 · no production connection</h1><BasketMarketClosedNotice closed={new URL(location.href).searchParams.get('market')!=='open'} executionMode='direct_market' onOpenChange={setMarketNotice}/><button onClick={onClose}>Close fixture basket</button><output data-testid='assets'>{assets.portfolioValue} + 350 = {assets.totalAssets}</output><output data-testid='executable'>{executable}</output>
 <PortfolioParametersTile currency='INR' portfolioValue={assets.portfolioValue} availableMargin={350} totalAssets={assets.totalAssets} capturedAt='${asOf}' onDisplayParametersChange={c.setParameters}/>{c.renderDisclosure()}
 <BasketColumnTable hidden={columnPreferences.hiddenColumns} order={columnPreferences.order} names={columnPreferences.names} onRequestRename={setRenaming} onOpen={setMenu}><table><thead><tr><th>Stock</th><th data-column-label='Selection'><input type='checkbox' aria-label='Select all fixture rows' checked={stocks.every(s=>selected.has(s.symbol))} onChange={()=>setSelected(current=>stocks.every(s=>current.has(s.symbol))?new Set():new Set(stocks.map(s=>s.symbol)))}/></th>{c.headers}<th>Units</th><th>Amount</th><th>Order Type</th></tr></thead><tbody>{sortedStocks.map(s=>{const m=c.metrics(s),suggestion=suggestedDraftUnits(m.actionSizing.stocks),qty=Object.hasOwn(edited,s.symbol)?edited[s.symbol]:suggestion,amount=editableDraftAmount(qty,m.actionSizing.price);return <tr key={s.symbol} data-symbol={s.symbol}><td>{s.symbol}</td><td><input type='checkbox' aria-label={'Select fixture '+s.symbol} checked={selected.has(s.symbol)} onChange={()=>setSelected(current=>{const next=new Set(current);next.has(s.symbol)?next.delete(s.symbol):next.add(s.symbol);return next;})}/></td>{c.cells(s)}<td><BasketDraftUnits symbol={s.symbol} action={m.comparison.action} units={qty} onChange={value=>setEdited(current=>({...current,[s.symbol]:value}))}>{c.units(s,'Units action',qty)}</BasketDraftUnits></td><td data-testid={'amount-'+s.symbol}>{amount===null?'Unavailable':String(amount)}</td><td>Market</td></tr>;})}</tbody></table></BasketColumnTable>
 </section>{c.renderPopup()}{menu&&<BasketColumnPicker covered={Boolean(renaming)} labels={menu} order={columnPreferences.order} names={columnPreferences.names} onReorder={columnPreferences.reorder} onRequestRename={setRenaming} hidden={columnPreferences.hiddenColumns} onToggle={columnPreferences.toggle} onClose={()=>setMenu(null)}/>} {renaming&&<BasketColumnRename key={renaming} id={renaming} name={columnPreferences.names[renaming]??renaming} onSave={name=>columnPreferences.rename(renaming,name)} onClose={()=>setRenaming(null)}/>}</>;
}
function Fixture(){const[open,setOpen]=useState(true);if(new URL(location.href).searchParams.has('tradeReconciliation'))return <PortfolioTradeReconciliation market='india'/>;return <><button onClick={()=>setOpen(true)}>Open fixture basket</button><ZerodhaBasketPreviewDialog open={open} onClose={()=>setOpen(false)} detailsData={{portfolioSnapshot:snapshot}} basketBrokerLabel='Zerodha' tradingViewMarket='india'/></>;}
const user=Number(new URL(location.href).searchParams.get('user')??71);createRoot(document.getElementById('root')).render(<AuthContext.Provider value={{user:{id:user}}}><DashboardPreferences owner={user}><Fixture/></DashboardPreferences></AuthContext.Provider>);`;
await writeFile(path.join(temporary,'entry.tsx'),entry);
await writeFile(path.join(temporary,'api.ts'),`
const preferenceUrl = '/fixtures/preferences?user='+encodeURIComponent(new URL(location.href).searchParams.get('user')??'71');
export const apiService={
  get:url=>fetch(url?.endsWith('/buy-history/reconciliation')?'/fixtures/trade-reconciliation':preferenceUrl).then(r=>r.json()),
  post:url=>{
    if(!url?.endsWith('/buy-history/reconciliation'))throw new Error('Unexpected fixture POST');
    return fetch('/fixtures/trade-reconciliation',{method:'POST'}).then(r=>r.json());
  },
  put:(_url,body)=>fetch(preferenceUrl,{method:'PUT',body:JSON.stringify(body)}).then(r=>r.json()),
  zerodhaDisplayQuotes:keys=>fetch('/fixtures/quotes?symbols='+encodeURIComponent(keys.map(k=>k.split(':')[1]).join(','))).then(r=>r.json()),
  zerodhaQuoteCapabilities:()=>fetch('/fixtures/capabilities').then(r=>r.json()),
  getBasketScoreHistory:p=>fetch('/fixtures/history?'+new URLSearchParams({symbols:p.symbols.join(','),days:String(p.days)})).then(r=>r.json()),
};`);
await writeFile(path.join(temporary,'loader.cjs'),`const ts=require(${JSON.stringify(require.resolve('typescript'))});module.exports=function(s){return ts.transpileModule(s,{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020},fileName:this.resourcePath}).outputText;};`);
await writeFile(path.join(temporary,'css-loader.cjs'),`module.exports=function(s){const names=[...s.matchAll(/\\.([a-zA-Z_][\\w-]*)/g)].map(m=>m[1]);return 'module.exports='+JSON.stringify(Object.fromEntries(names.map(n=>[n,n])))+';';};`);
let browser,server;
try{
 const w=require('next/dist/compiled/webpack/webpack');await new Promise((resolve,reject)=>w.webpack({mode:'development',devtool:false,entry:path.join(temporary,'entry.tsx'),output:{path:temporary,filename:'bundle.js'},resolve:{extensions:['.tsx','.ts','.js'],modules:[path.join(frontend,'node_modules'),'node_modules'],alias:{'@/services/api$':path.join(temporary,'api.ts'),'@':frontend}},module:{rules:[{test:/\.tsx?$/,use:path.join(temporary,'loader.cjs')},{test:/\.css$/,use:path.join(temporary,'css-loader.cjs')}]},plugins:[new w.webpack.DefinePlugin({'process.env.NODE_ENV':JSON.stringify('development'),'process.env.NEXT_PUBLIC_DISABLE_AUTH':JSON.stringify('false')})]},(e,s)=>e?reject(e):s.hasErrors()?reject(new Error(s.toString({all:false,errors:true}))):resolve()));
 const bundle=await readFile(path.join(temporary,'bundle.js')),styles=(await readFile(path.join(frontend,'components/BasketMetricPopup.module.css'),'utf8')).replaceAll(':global(.dark)','.dark');
 const html=`<!doctype html><meta charset='utf-8'><style>${styles}body{font:14px sans-serif}button,input{padding:8px;margin:3px}td,th{padding:8px;border:1px solid #ccc}section[data-testid=basket]{position:relative;background:white;padding:16px}.fixed{position:fixed}.inset-0{inset:0}.z-\\[90\\]{z-index:90}.flex{display:flex}.items-center{align-items:center}.justify-center{justify-content:center}.bg-white{background:white}.overflow-auto{overflow:auto}.max-h-\\[85vh\\]{max-height:85vh}</style><div id='root'></div><script src='/bundle.js'></script>`;
 const savedPreferences = new Map();
 let checkQueued=false, checksAfterQueue=0;
 server=createServer(async (req,res)=>{const url=new URL(req.url,'http://127.0.0.1');if(url.pathname==='/'){res.setHeader('Content-Type','text/html');return res.end(html);}if(url.pathname==='/bundle.js'){res.setHeader('Content-Type','text/javascript');return res.end(bundle);}let data;
 if(url.pathname==='/fixtures/quotes'){counters.quotes++;const symbols=url.searchParams.get('symbols').split(',');data={quotes:symbols.map(s=>({instrument:'NSE:'+s,price:100,as_of:asOf,source:'Kite offline fixture'})),missing:[],upstox_quotes:symbols.filter(s=>s!=='CCC').map(s=>({instrument:'NSE:'+s,price:s==='HAL'?4853.7:100,as_of:asOf,source:'Upstox offline fixture · older last trade · display only'}))};}
 else if(url.pathname==='/fixtures/capabilities'){counters.capabilities++;data={upstox_ltp_enabled:true};}
 else if(url.pathname==='/fixtures/preferences'){
   const owner=url.searchParams.get('user'), preferences=savedPreferences.get(owner)??{};
   if(req.method==='PUT'){
     const chunks=[];
     for await (const chunk of req) chunks.push(chunk);
     const {field,value}=JSON.parse(Buffer.concat(chunks).toString());
     savedPreferences.set(owner,{...preferences,[field]:value});
   }
   data=savedPreferences.get(owner)??{};
 }
 else if(url.pathname==='/fixtures/history'){counters.history++;const days=Number(url.searchParams.get('days'));data={market:'india',symbols:url.searchParams.get('symbols').split(','),days,as_of:asOf,window_start:new Date(Date.parse(asOf)-days*86400000).toISOString(),timezone:'Asia/Kolkata',truncated:false,notes:['OFFLINE fixture'],observations:Object.entries(scores).map(([symbol,score],i)=>({id:i+1,run_id:i+1,symbol,exchange:'NSE',score,covered_at:asOf,completed:true,coverage_status:'suggested',formula_version:'offline-fixture'}))};}
 else if(url.pathname==='/fixtures/trade-reconciliation'){
   if(req.method==='POST'){checkQueued=true;data={status:'queued'};}
   else {const finished=checkQueued&&++checksAfterQueue>1;data={checked_at:finished?'2026-10-28T12:00:05Z':asOf,
     snapshot_at:asOf,holding_count:30,reconciled_count:finished?29:23,repaired_executions:finished?7:0,issues:[]};}
 }
 else{counters.denied++;res.writeHead(404);return res.end('Unexpected fixture request');}res.setHeader('Content-Type','application/json');res.end(JSON.stringify(data));});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const origin='http://127.0.0.1:'+server.address().port;
 browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE?{executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE}:{})});
 const context=await browser.newContext({viewport:{width:1800,height:1100},serviceWorkers:'block'}),denied=[];
 await context.route('**/*',route=>{const url=new URL(route.request().url());if(url.origin!==origin){denied.push(url.origin);return route.abort('blockedbyclient');}return route.continue();});
 const page=await context.newPage(),errors=[];await page.clock.install();page.on('pageerror',e=>errors.push(e.message));
 await page.goto(origin);await page.getByLabel('AAA Historical Weighted Score calculation').filter({hasText:'3.0'}).waitFor();await page.getByLabel('AAA Action Zerodha Stocks calculation').filter({hasText:'+1'}).waitFor();
 assert.equal(await page.getByLabel('Maximum Stocks',{exact:true}).inputValue(),'25');
 const disclosure=page.getByRole('region',{name:'Allocation disclosure'});
 assert.doesNotMatch(await disclosure.textContent(),/Min Cash 5% is a minimum input|Weight cap 9.5%|Independent rounding can change aggregate exposure|Inputs needed for rounded allocation totals/);
 const aggregateRows=await disclosure.locator('tr').allTextContents();
 assert.deepEqual(aggregateRows,['CurrentRecommendedSelected','Investments₹650.00 (65.00%)Investments₹300.00 (30.00%)Investments₹650.00 (65.00%)','Cash₹350.00 (35.00%)Cash₹700.00 (70.00%)Cash₹350.00 (35.00%)']);
 await page.getByLabel('AAA Target Weight calculation',{exact:true}).click();
 const aggregatePopup=page.getByRole('dialog',{name:'Target Weight',exact:true});
 assert.match(await aggregatePopup.textContent(),/Residual cash before rounding/);
 await aggregatePopup.getByRole('button',{name:'Calculation details',exact:true}).click();
 assert.deepEqual(await page.getByRole('dialog',{name:'Behind the number',exact:true}).getByRole('region',{name:'Allocation disclosure'}).locator('tr').allTextContents(),aggregateRows);
 await page.keyboard.press('Escape');
 await page.keyboard.press('Escape');results.push('actual allocation table and target popup share cap, residual cash and rounded aggregate; formulas unchanged');
 const executableBaseline=await page.getByTestId('executable').textContent();
 // F10: original Trim holdings are 5 × ₹100, while target .095 × ₹1000 rounds to 1 share.
 for(const [kind,expected] of [['Target Zerodha Stocks','1'],['Target Zerodha Amount','₹100']]){
  const cell=page.getByLabel('BBB '+kind+' calculation',{exact:true});assert.equal(await cell.textContent(),expected);
  for(let attempt=0;attempt<2;attempt++){
   await cell.click();const popup=page.getByRole('dialog',{name:kind,exact:true});await popup.waitFor();assert.match(await popup.textContent(),kind.endsWith('Stocks')?/Calculated shares/:/Calculated allocation amount/);
   await popup.getByRole('button',{name:'Calculation details',exact:true}).click();const details=page.getByRole('dialog',{name:'Behind the number',exact:true});await details.waitFor();const held=details.getByRole('region',{name:'Current holdings',exact:true});assert.match(await held.textContent(),/Current holding quantity: 5/);assert.match(await held.textContent(),/Current holding value: ₹500/);assert.match(await details.textContent(),/Target Zerodha Stocks = ROUND/);assert.match(await details.textContent(),/Current holdings are separate from Target sizing/);await details.getByRole('button',{name:'Back to summary',exact:true}).click();await page.keyboard.press('Escape');await popup.waitFor({state:'detached'});assert.equal(await cell.textContent(),expected);assert.equal(await page.getByTestId('executable').textContent(),executableBaseline);
  }
 }
 results.push('F10 original Trim target cells, summary and detail use target sizing; held 5/₹500 remain separate through repeated open/close');
 const noticeQuoteBaseline=counters.quotes;const tag=page.getByRole('button',{name:'Markets closed',exact:true});
 for(const dismiss of ['Escape','Done','Close metric summary','backdrop']){
  await tag.click();const notice=page.getByRole('dialog',{name:'Markets closed',exact:true});await notice.waitFor();assert.match(await notice.textContent(),/Protected MARKET orders can be submitted only during regular market hours/);assert.doesNotMatch(await notice.textContent(),/submitted as Zerodha AMO/);assert.equal(await page.getByTestId('basket').evaluate(el=>el.inert),true);
  await page.keyboard.press('Tab');assert.equal(await page.evaluate(()=>document.activeElement.getAttribute('aria-label')),'Close metric summary');await page.keyboard.press('Shift+Tab');assert.equal(await page.evaluate(()=>document.activeElement.textContent),'Done');
  if(dismiss==='Escape')await page.keyboard.press('Escape');else if(dismiss==='backdrop')await notice.locator('..').click({position:{x:2,y:2}});else await notice.getByRole('button',{name:dismiss,exact:true}).click();
  await notice.waitFor({state:'detached'});await page.waitForFunction(()=>document.activeElement?.textContent==='Markets closed');assert.equal(await page.getByTestId('basket').evaluate(el=>el.inert),false);
 }
 assert.equal(counters.quotes,noticeQuoteBaseline);results.push('Markets closed popup traps focus, Escape/Done/X/backdrop close, trigger focus restores and reopening preserves Basket with no quote reads');
 assert.equal(counters.quotes,1);const baseline=await page.getByTestId('executable').textContent();assert.equal(await page.getByTestId('assets').textContent(),'650 + 350 = 1000');results.push('snapshot total reconciles settled + T1 holdings and margin once');
 await page.getByRole('button',{name:'Choose basket columns'}).click();const columns=page.getByRole('dialog',{name:'Basket columns'});await columns.getByLabel('Action Zerodha Amount',{exact:true}).uncheck();await columns.getByRole('button',{name:'Done',exact:true}).click();assert.equal(await page.locator('[data-basket-column="Action Zerodha Amount"]:visible').count(),0);
 await page.getByRole('button',{name:'Close fixture basket',exact:true}).click();await page.getByRole('button',{name:'Open fixture basket',exact:true}).click();await page.getByLabel('AAA Historical Weighted Score calculation').filter({hasText:'3.0'}).waitFor();assert.equal(counters.quotes,2);assert.equal(await page.locator('[data-basket-column="Action Zerodha Amount"]:visible').count(),0);results.push('column preferences survive actual keyed close/reopen; one fixture quote read per open');
 await page.getByRole('button',{name:'Choose basket columns'}).click();await columns.getByLabel('Action Zerodha Amount',{exact:true}).check();await columns.getByRole('button',{name:'Done',exact:true}).click();
 // Reorder and rename use canonical IDs; cancellation never changes configuration.
 await page.getByRole('button',{name:'Choose basket columns'}).click();
 const unitsEntry=columns.locator('[data-column-id="Units"]'),stockEntry=columns.locator('[data-column-id="Stock"]');
 await unitsEntry.dragTo(stockEntry);assert.equal(await page.locator('thead th[data-basket-column]').first().getAttribute('data-basket-column'),'Units');
 await unitsEntry.click({button:'right'});await page.getByRole('menuitem',{name:'Rename',exact:true}).click();let rename=page.getByRole('dialog',{name:'Rename column',exact:true});await rename.getByLabel('Column name',{exact:true}).fill(' ');assert.equal(await rename.getByRole('button',{name:'Save name',exact:true}).isDisabled(),true);await rename.getByRole('button',{name:'Cancel',exact:true}).click();assert.equal(await page.locator('thead th[data-basket-column]').first().textContent(),'Units');
 await unitsEntry.click({button:'right'});await page.getByRole('menuitem',{name:'Rename',exact:true}).click();rename=page.getByRole('dialog',{name:'Rename column',exact:true});await rename.getByLabel('Column name',{exact:true}).fill('Trade quantity');await rename.getByRole('button',{name:'Save name',exact:true}).click();assert.equal(await page.locator('thead th[data-basket-column]').first().textContent(),'Trade quantity');
 await unitsEntry.getByRole('button',{name:'Move Trade quantity down',exact:true}).click();await unitsEntry.getByRole('button',{name:'Move Trade quantity up',exact:true}).click();await unitsEntry.focus();await page.keyboard.press('Alt+ArrowDown');await page.keyboard.press('Alt+ArrowUp');await columns.getByRole('button',{name:'Done',exact:true}).click();
 await page.getByRole('button',{name:'Close fixture basket',exact:true}).click();await page.getByRole('button',{name:'Open fixture basket',exact:true}).click();await page.getByLabel('AAA Historical Weighted Score calculation').filter({hasText:'3.0'}).waitFor();assert.equal(await page.locator('thead th[data-basket-column]').first().textContent(),'Trade quantity');assert.equal(await page.locator('thead th[data-basket-column]').first().getAttribute('data-basket-column'),'Units');results.push('drag, keyboard reorder, rename/cancel and stable IDs persist across reopen');
 const quoteBaseline=counters.quotes;
 const weight=s=>page.locator('tr[data-symbol="'+s+'"] [data-basket-column="Target Weight"]');
 await page.getByRole('button',{name:/Portfolio Parameters/}).click();const parameters=page.getByRole('dialog',{name:'Portfolio Parameters',exact:true});await parameters.getByText('Portfolio Exposure (settled + T1)',{exact:true}).waitFor();const maximum=parameters.getByLabel('Maximum Stocks',{exact:true});
 for(const n of [1,2,3]){await maximum.fill(String(n));await maximum.blur();await page.waitForFunction(n=>document.querySelector('tr[data-symbol="'+(n===3?'DDD':'BBB')+'"] [data-basket-column="Target Weight"]').textContent===(n===1?'0.00%':'9.50%'),n);if(n<3)assert.equal(await weight('DDD').textContent(),'0.00%');}results.push('top-N selects positive scores only and deterministic exchange/symbol ties');
 for(const[key,label]of[['cash','Min Cash in Portfolio'],['max','Max Weight per Stock'],['normalised','Normalised Max Weight per Stock']]){const input=parameters.locator('#portfolio-parameter-'+key),prior=await input.inputValue();await parameters.getByRole('button',{name:'Increase '+label,exact:true}).click();assert.notEqual(await input.inputValue(),prior);await parameters.getByRole('button',{name:'Decrease '+label,exact:true}).click();assert.equal(await input.inputValue(),prior);}
 const cash=parameters.locator('#portfolio-parameter-cash');await cash.fill('0');await cash.blur();await parameters.getByRole('button',{name:'Decrease Min Cash in Portfolio',exact:true}).click();assert.equal(await cash.inputValue(),'0.00');await parameters.getByRole('alert').waitFor();await cash.fill('100');await cash.blur();await parameters.getByRole('button',{name:'Increase Min Cash in Portfolio',exact:true}).click();assert.equal(await cash.inputValue(),'100.00');await cash.fill('5');await cash.blur();await maximum.fill('20');await maximum.blur();await parameters.getByRole('button',{name:'Close Portfolio Parameters',exact:true}).click();await page.getByLabel('AAA Action Zerodha Stocks calculation').filter({hasText:'+1'}).waitFor();results.push('three percentage steppers round-trip; 0/100 bounds reject invalid changes; defaults restored');
 for(const title of['Action Zerodha Stocks','Action Zerodha Amount','Target Zerodha Stocks','Target Zerodha Amount']){await page.getByLabel('AAA '+title+' calculation',{exact:true}).click();const popup=page.getByRole('dialog',{name:title,exact:true});await popup.waitFor();assert.equal(await page.getByTestId('basket').getAttribute('inert'),'');await popup.getByRole('button',{name:'Calculation details',exact:true}).click();const details=page.getByRole('dialog',{name:'Behind the number',exact:true});await details.waitFor();if(title.startsWith('Action '))assert.match(await details.innerText(),/Total Assets = Portfolio Exposure \(settled \+ T1\) \+ Available Margin = 650 \+ 350 = 1,000 INR/);assert.match(await details.textContent(),/Display only|display calculation/i);await details.getByRole('button',{name:'Back to summary',exact:true}).click();await popup.getByRole('button',{name:'Done',exact:true}).click();assert.equal(await page.getByTestId('executable').textContent(),baseline);}
 for(const symbol of ['AAA','BBB','CCC']){assert.equal(Number(await page.getByLabel(symbol+' Units action calculation',{exact:true}).textContent()),Math.abs(Number(await page.getByLabel(symbol+' Action Zerodha Stocks calculation',{exact:true}).textContent())));}
 for(let i=0;i<3;i++){await page.getByLabel('BBB Units action calculation',{exact:true}).click();const linked=page.getByRole('dialog',{name:'Action Zerodha Stocks',exact:true});await linked.waitFor();await page.keyboard.press('Escape');await linked.waitFor({state:'detached'});}
 assert.equal(await page.getByLabel('CCC Target Zerodha Stocks calculation',{exact:true}).textContent(),'0');assert.equal(await page.getByLabel('CCC Target Zerodha Amount calculation',{exact:true}).textContent(),'₹0');results.push('positive Units initialize from Action magnitude and use its popup; zero targets stay zero without price');
 await page.getByLabel('CCC Action Zerodha Stocks calculation',{exact:true}).filter({hasText:'-3'}).waitFor();assert.equal(await page.getByLabel('CCC Action Zerodha Amount calculation',{exact:true}).textContent(),'Unavailable');await page.getByLabel('CCC Action Zerodha Stocks calculation',{exact:true}).click();const popup=page.getByRole('dialog',{name:'Action Zerodha Stocks',exact:true});assert.match(await popup.textContent(),/sell the known holding quantity, 3/);await page.keyboard.press('Escape');await popup.waitFor({state:'detached'});await page.getByLabel('BBB Action Zerodha Stocks calculation',{exact:true}).filter({hasText:'-4'}).waitFor();assert.equal(counters.quotes,quoteBaseline);assert.equal(await page.getByTestId('executable').textContent(),baseline);results.push('Action/Target popup stacking, Done/Escape, trim -4, full exit -3 and missing-price amount; no executable changes or extra quotes');
 await page.getByRole('button',{name:'Choose basket columns'}).click();await columns.getByLabel('Target Zerodha Amount',{exact:true}).uncheck();await columns.getByRole('button',{name:'Done',exact:true}).click();await page.reload();await page.getByLabel('AAA Historical Weighted Score calculation').filter({hasText:'3.0'}).waitFor();assert.equal(counters.quotes,quoteBaseline+1);assert.equal(await page.locator('[data-basket-column="Target Zerodha Amount"]:visible').count(),0);assert.equal(await page.locator('thead th[data-basket-column]').first().textContent(),'Trade quantity');results.push('visibility/order/rename survive full reload; one fixture quote read on reload');
 await page.goto(origin+'/?user=72');await page.getByLabel('AAA Historical Weighted Score calculation').filter({hasText:'3.0'}).waitFor();assert.equal(await page.locator('[data-basket-column="Target Zerodha Amount"]:visible').count(),5);assert.equal(await page.locator('thead th[data-basket-column]').first().textContent(),'Stock');await page.goto(origin+'/?user=71');await page.getByLabel('AAA Historical Weighted Score calculation').filter({hasText:'3.0'}).waitFor();assert.equal(await page.locator('[data-basket-column="Target Zerodha Amount"]:visible').count(),0);results.push('tab-session visibility is isolated by authenticated user');
 await page.goto(origin+'/?user=71&allrows=1');await page.getByLabel('HAL Units action calculation',{exact:true}).filter({hasText:'5'}).waitFor();const fullQuoteBaseline=counters.quotes;
 const stableOrder=await page.locator('tbody tr[data-symbol]').evaluateAll(rows=>rows.map(row=>row.dataset.symbol));
 await page.getByRole('button',{name:'Decrease HAL draft Units',exact:true}).click();assert.equal(await page.getByLabel('HAL Units action calculation',{exact:true}).textContent(),'4');assert.ok(Math.abs(Number(await page.getByTestId('amount-HAL').textContent())-19414.8)<1e-8);assert.deepEqual(await page.locator('tbody tr[data-symbol]').evaluateAll(rows=>rows.map(row=>row.dataset.symbol)),stableOrder);
 await page.getByRole('button',{name:'Increase HAL draft Units',exact:true}).click();assert.deepEqual(await page.locator('tbody tr[data-symbol]').evaluateAll(rows=>rows.map(row=>row.dataset.symbol)),stableOrder);
 results.push('actual production sorter preserves row identity and order when Sell All Units cross below 100 percent, with reactive Amount');

 for(const symbol of Object.keys(scores)){const checkbox=page.getByLabel('Select fixture '+symbol,{exact:true});assert.equal(await checkbox.isEnabled(),true);assert.equal(await page.locator('tr[data-symbol="'+symbol+'"] [data-basket-column="Order Type"]').textContent(),'Market');}
 await page.getByLabel('Select all fixture rows',{exact:true}).check();for(const symbol of Object.keys(scores))assert.equal(await page.getByLabel('Select fixture '+symbol,{exact:true}).isChecked(),true);
 assert.match(await page.getByTestId('units-HAL').getAttribute('class'),/bg-red-100/);assert.match(await page.getByTestId('units-AAA').getAttribute('class'),/bg-emerald-100/);assert.match(await page.getByTestId('units-HOLD').getAttribute('class'),/bg-slate-100/);
 assert.equal(await page.getByTestId('amount-HAL').textContent(),'24268.5');await page.getByRole('button',{name:'Increase HAL draft Units',exact:true}).click();assert.equal(await page.getByLabel('HAL Units action calculation',{exact:true}).textContent(),'6');assert.ok(Math.abs(Number(await page.getByTestId('amount-HAL').textContent())-29122.2)<1e-8);await page.getByRole('button',{name:/Portfolio Parameters/}).click();const fullParams=page.getByRole('dialog',{name:'Portfolio Parameters',exact:true});await fullParams.getByLabel('Maximum Stocks',{exact:true}).fill('1');await fullParams.getByLabel('Maximum Stocks',{exact:true}).blur();await fullParams.getByRole('button',{name:'Close Portfolio Parameters',exact:true}).click();assert.equal(await page.locator('tbody tr[data-symbol]').count(),Object.keys(scores).length);assert.equal(await page.getByLabel('HAL Units action calculation',{exact:true}).textContent(),'6');for(const symbol of Object.keys(scores))assert.equal(await page.getByLabel('Select fixture '+symbol,{exact:true}).isChecked(),true);
 const stableAfterParameters=await page.locator('tbody tr[data-symbol]').evaluateAll(rows=>rows.map(row=>row.dataset.symbol));
 for(let i=0;i<3;i++){await page.getByLabel('HAL Units action calculation',{exact:true}).click();const editedPopup=page.getByRole('dialog',{name:'Action Zerodha Stocks',exact:true});assert.match(await editedPopup.textContent(),/edited draft Units 6/);await page.keyboard.press('Escape');await editedPopup.waitFor({state:'detached'});assert.equal(await page.getByLabel('HAL Units action calculation',{exact:true}).textContent(),'6');}
 await page.getByRole('button',{name:'Decrease HAL draft Units',exact:true}).click();assert.equal(await page.getByTestId('amount-HAL').textContent(),'24268.5');assert.equal(await page.getByTestId('amount-CCC').textContent(),'Unavailable');assert.equal(await page.getByText('Buy Threshold',{exact:true}).count(),0);assert.equal(await page.getByText('Display Stocks (Score range)',{exact:true}).count(),0);assert.equal(await page.locator('tbody tr[data-symbol]').count(),Object.keys(scores).length);assert.equal(counters.quotes,fullQuoteBaseline);assert.deepEqual(await page.locator('tbody tr[data-symbol]').evaluateAll(rows=>rows.map(row=>row.dataset.symbol)),stableAfterParameters);results.push('full Sell All/Trim/Buy/Add/Hold universe selectable with positive colored editable Units, reactive Upstox amounts, Market and no visibility filter; popup edits persist');
 await page.getByRole('button',{name:'Increase HAL draft Units',exact:true}).click();
 const refreshResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/fixtures/quotes' && response.ok(), {timeout:10000});
 await Promise.all([refreshResponse, page.clock.fastForward(31000)]);
 await page.waitForFunction(()=>document.querySelector('[data-testid=amount-HAL]')?.textContent==='29122.199999999997'||Math.abs(Number(document.querySelector('[data-testid=amount-HAL]')?.textContent)-29122.2)<1e-8);
 assert.equal(counters.quotes,fullQuoteBaseline+1);assert.equal(await page.getByLabel('HAL Units action calculation',{exact:true}).textContent(),'6');for(const symbol of Object.keys(scores))assert.equal(await page.getByLabel('Select fixture '+symbol,{exact:true}).isChecked(),true);
 assert.deepEqual(await page.locator('tbody tr[data-symbol]').evaluateAll(rows=>rows.map(row=>row.dataset.symbol)),stableAfterParameters);results.push('automatic quote-only refresh preserves edited Units, selected rows, parameter settings and row identity in basket fixture');
 await page.goto(origin+'/?market=open');await page.getByLabel('AAA Historical Weighted Score calculation').filter({hasText:'3.0'}).waitFor();assert.equal(await page.getByRole('button',{name:'Markets closed',exact:true}).count(),0);results.push('Markets closed tag is absent for an open-session fixture');
 const saved=page.waitForResponse(response=>new URL(response.url()).pathname==='/fixtures/preferences'&&response.request().method()==='PUT'&&response.ok());
 const cap=page.getByLabel('Maximum Stocks',{exact:true});
 await cap.fill('24');
 await cap.press('Enter');
 await saved;
 await page.getByRole('button',{name:'Close fixture basket'}).click();
 await page.getByRole('button',{name:'Open fixture basket'}).click();
 assert.equal(await page.getByLabel('Maximum Stocks',{exact:true}).inputValue(),'24');
 await page.evaluate(()=>localStorage.removeItem('credx:dashboard:preferences:v1:71:indiaMaximumStocks'));
 await page.reload();
 await page.waitForFunction(()=>document.querySelector('#basket-maximum-stocks')?.value==='24');
 await page.goto(origin+'/?user=72');
 assert.equal(await page.getByLabel('Maximum Stocks',{exact:true}).inputValue(),'25');
 results.push('Maximum Stocks defaults to 25, saves when committed, reloads from the server and stays scoped to the account');
 await page.clock.setFixedTime(Date.parse(asOf)+3600000);
 await page.goto(origin+'/?tradeReconciliation=1');
 const reconciliation=page.getByRole('region',{name:'Broker trade reconciliation',exact:true});
 await reconciliation.getByText('23/30 holdings reconciled',{exact:true}).waitFor();
 await reconciliation.getByRole('button',{name:'Recheck trade reconciliation',exact:true}).click();
 await reconciliation.getByRole('button',{name:'Checking trade reconciliation…',exact:true}).waitFor();
 await reconciliation.getByText('29/30 holdings reconciled',{exact:true}).waitFor();
 await reconciliation.getByRole('button',{name:'Recheck trade reconciliation',exact:true}).waitFor();
 assert.equal(await reconciliation.getByRole('button',{name:'Recheck trade reconciliation',exact:true}).isEnabled(),true);
 assert.equal(checksAfterQueue>=2,true);
 results.push('trade reconciliation clears its pending state only after a newer server result, even with a skewed browser clock');
 assert.deepEqual(denied,[]);assert.equal(counters.denied,0);assert.deepEqual(errors,[]);console.log(JSON.stringify({kind:'OFFLINE component/browser evidence only',passed:results.length,results,counters,externalRequests:denied.length,productionCalls:0},null,2));
}finally{if(browser)await browser.close();if(server)await new Promise(r=>server.close(r));await rm(temporary,{recursive:true,force:true});}
