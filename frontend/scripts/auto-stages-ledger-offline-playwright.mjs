/** Real ledger component, deterministic local data, isolated network. No workflow execution. */
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp, readFile, writeFile, mkdir, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';
const require=createRequire(import.meta.url);
const frontend=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const temporary=await mkdtemp(path.join(tmpdir(),'auto-stages-ledger-'));
const evidence=process.env.AUTO_STAGES_EVIDENCE || '/tmp/auto-stages-evidence';
const mixedFailure=process.env.AUTO_STAGES_MIXED_FAILURE === '1';
await mkdir(evidence,{recursive:true});
let server,browser;
try {
 await writeFile(path.join(temporary,'entry.tsx'),`
 import React,{useState} from 'react';
 import {createRoot} from 'react-dom/client';
 import {TileRunSelection} from ${JSON.stringify(path.join(frontend,'components/shared/TileRunSelection.tsx'))};
 import {WorkflowStageLedger,WorkflowStageLedgerViews} from ${JSON.stringify(path.join(frontend,'components/shared/WorkflowStageLedger.tsx'))};
 import {ZerodhaRunGate} from ${JSON.stringify(path.join(frontend,'components/shared/ZerodhaRunGate.tsx'))};
 import {WorkflowStageTile,STAGE_ORDER} from ${JSON.stringify(path.join(frontend,'components/shared/WorkflowStageTile.tsx'))};
 import {useWorkflowRunSelection} from ${JSON.stringify(path.join(frontend,'lib/useWorkflowRunSelection.ts'))};
 window.actions=[];
 const now=Date.parse('2026-11-01T03:00:00Z');
 const getStatus=async()=>({connected:Boolean(window.brokerConnected)});
 const connect=async()=>{window.actions.push('connect');if(window.rejectLogin)throw new Error('Broker sign-in cancelled');window.brokerConnected=true;};
 const selectionClient={
   get:(path,options)=>new Promise((resolve,reject)=>{
     const responseMs=6000, timeoutMs=options?.timeoutMs??5000;
     setTimeout(()=>timeoutMs<responseMs?reject(new Error('Saved selection timed out')):resolve({excluded:[]}),
       Math.min(responseMs,timeoutMs));
   }),
   post:async()=>{throw new Error('This saved selection fixture is read only');},
 };
 function Fixture(){
 const [market,setMarket]=useState('India'),[view,setView]=useState('ledger'),[state,setState]=useState(new URLSearchParams(location.search).get('fixture')||'loaded'),[checks,setChecks]=useState({});
 const board=new URLSearchParams(location.search).has('board');
 const slowSelection=new URLSearchParams(location.search).has('slow-selection');
 const selection=useWorkflowRunSelection(selectionClient,'india',slowSelection);
 const basketUnavailable=state==='loading'||(slowSelection&&!selection.ready)?'Waiting for saved workflow evidence':undefined;
 const call=(name)=>()=>window.actions.push(name);
 const stages=[...STAGE_ORDER].sort((a,b)=>["sync","swing","rebalance","technical","threats","pairwise","actionables"].indexOf(a)-["sync","swing","rebalance","technical","threats","pairwise","actionables"].indexOf(b)).map((stage,index)=>{
 const palette=new URLSearchParams(location.search).get('palette');
 const partial=stage==='rebalance'&&state==='loaded';
 const completed=state==='empty'?null:'2026-10-30T14:13:00Z';
 const info=state==='empty'?{state:'idle'}:{state:state==='loading'?'queued':state==='failed'&&stage==='rebalance'?'failed':'completed',completedAt:completed,startedAt:'2026-10-30T14:11:00Z',endedAt:'2026-10-30T14:13:00Z',totalLlms:2,completedLlms:2,passedLlms:partial?1:2,partialLlms:partial?${mixedFailure ? 0 : 1}:0,failedLlms:partial?${mixedFailure ? 1 : 0}:0,recommendedStocks:state==='zero'?0:stage==="threats"?null:13,rebalanceInputs:1,costInr:null,runStatus:partial?'partial':state==='stale'?'stale':null,error:state==='failed'&&stage==='rebalance'?'Provider timeout':null,partialNotice:partial?'${mixedFailure ? 'One provider completed and one provider failed.' : 'One saved LLM response was partial.'}':null};
 if(palette)Object.assign(info,{state:palette,runStatus:null,partialLlms:0,failedLlms:0,partialNotice:null});
 if(stage==='sync' && state!=='empty')info.portfolioStockCount=state==='zero'?0:8;
 if(board && state==='loaded' && stage==='swing'){
   const total=market==='India'?85:46;
   info.sourceListingCount=total;
   info.parameterCsv={
     sequence:215, status:'accepted', revision:market==='India'?2680:2690,
     listingBreakdown:{total,groups:[
       {sources:['holdings'],label:'Active Stocks',count:19},
       {sources:['swing'],label:'Swing Scan',count:total-21},
       {sources:['holdings','swing'],label:'Active Stocks + Swing Scan (Common)',count:2},
       {sources:['tight-base'],label:'Tight Base Scan',count:0},
     ]},
   };
 }
 if(state==='recovered' && stage==='rebalance'){
   info.state='idle';
   info.runStatus='completed';
   info.lastRunId=502;
   info.workflowSequence=215;
   info.evidence={kind:'saved',references:['Run #502']};
 }
 if(state==='derived'){
   info.state=stage==='technical'?'failed':'idle';
   info.runStatus=stage==='technical'?'failed':stage==='actionables'?'derived from latest rebalance/technical scan':'completed';
   info.evidence=stage==='actionables'?{kind:'derived',references:['Timestamp source: run #102 · failed · 2026-11-01T12:00:00Z','Stock-count source: run #101 · completed · 2026-10-30T12:00:00Z']}:{kind:'saved',references:['india workflow #7 · '+stage+' · '+info.runStatus+' · 2026-10-30T12:00:00Z']};
 }
 return <WorkflowStageTile key={stage} stage={stage} info={info} now={now} selectable={state==='selection'} selected={Boolean(checks[stage])} onClick={state==='selection'?()=>setChecks({...checks,[stage]:!checks[stage]}):call('open:'+stage)} onInfoClick={!['sync','actionables'].includes(stage)?call('models:'+stage):undefined} onInputClick={stage!=='sync'?call('inputs:'+stage):undefined} onPromptClick={!['sync','actionables'].includes(stage)?call('prompt:'+stage):undefined} onOutputClick={call('output:'+stage)} onSyncNowClick={stage==='sync'?call('sync'):undefined}
   onPlaceOrderClick={stage==='actionables'?call('order:'+market):undefined} onPlaceOrderV2Click={stage==='actionables'?call('order-v2:'+market):undefined}
   placeOrderUnavailable={basketUnavailable} placeOrderLabel={market==='US'?'Final Order':'Place Order'} onCalculationsClick={stage==='actionables'?call('calculation'):undefined}/>;
 });
 return <main className="mx-auto max-w-[1380px] p-4 text-slate-700"><h1 className="mb-3 text-xl font-bold text-slate-950">Automated rebalance · offline fixture</h1>
 <WorkflowStageLedgerViews market={market==='India'?'zerodha':'indmoneyUs'} view={view} onChange={(m,v)=>{setMarket(m==='zerodha'?'India':'US');setView(v)}}/>
 <label className="mb-3 block text-xs">Fixture state <select value={state} onChange={e=>setState(e.target.value)}>{['loaded','loading','empty','failed','stale','zero','selection','derived','recovered'].map(s=><option key={s}>{s}</option>)}</select></label>
 <article className="rounded-2xl border border-indigo-200 bg-indigo-50/50 p-4"><div className="flex justify-between gap-3"><div><h2 className="text-xl font-bold text-slate-950">Run {market==='India'?'Zerodha':'Indmoney'} Auto-Rebalance</h2><p className="mt-2 text-sm">Last run: {state==='empty'?'n/a':'30 Oct 19:43'}</p></div><section aria-label="Run controls"><h3 className="text-sm font-semibold">Run controls</h3><ZerodhaRunGate getStatus={getStatus} connect={connect} disabled={false}><button className="mt-2 rounded-lg bg-indigo-700 px-4 py-2 text-white" onClick={call('run')}>Run</button></ZerodhaRunGate></section></div>
 <div data-palette-tiles hidden={!new URLSearchParams(location.search).has('palette')}>{stages}</div>
 <TileRunSelection.Provider value={{checked:id=>Boolean(checks[id]),toggle:id=>setChecks(old=>({...old,[id]:!old[id]})),disabled:false}}><WorkflowStageLedger board={board} workflowSequence={board?215:undefined} enabled view={view} market={market==='India'?'zerodha':'indmoneyUs'} historyHref="#history" onOpenStage={stage=>call('open:'+stage)()} onManageSource={call('open:source')} onStockFlowClick={call('flow')}>{stages}</WorkflowStageLedger></TileRunSelection.Provider>
 <footer className="mt-3 rounded-xl border border-emerald-100 bg-emerald-50 p-3 text-sm">Cumulative LLM time: 00:08:39 · Total cost incurred in last Auto-rebalance: n/a</footer></article><p id="history">Offline fixture history destination</p></main>;
 }
 createRoot(document.getElementById('root')).render(<Fixture/>);
 `);
 await writeFile(path.join(temporary,'loader.cjs'),`const ts=require(${JSON.stringify(require.resolve('typescript'))});module.exports=function(s){return ts.transpileModule(s,{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020},fileName:this.resourcePath}).outputText;};`);
 // This fixture styles the ledger with Tailwind. Popups can import CSS modules without loading their styles here.
 await writeFile(path.join(temporary,'css.cjs'),`module.exports=function(){return 'module.exports = {};';};`);
 await writeFile(path.join(temporary,'navigation.cjs'),`exports.useRouter=()=>({push:url=>location.assign(url),replace:url=>location.replace(url)});`);
 const w=require('next/dist/compiled/webpack/webpack');
 await new Promise((resolve,reject)=>w.webpack({mode:'development',devtool:false,entry:path.join(temporary,'entry.tsx'),output:{path:temporary,filename:'bundle.js'},resolve:{extensions:['.tsx','.ts','.js'],modules:[path.join(frontend,'node_modules')],alias:{'@':frontend,'next/navigation$':path.join(temporary,'navigation.cjs')}},module:{rules:[{test:/\.tsx?$/,use:path.join(temporary,'loader.cjs')},{test:/\.module\.css$/,use:path.join(temporary,'css.cjs')}]},plugins:[new w.webpack.DefinePlugin({'process.env':JSON.stringify({NODE_ENV:'development'})})]},(error,stats)=>error?reject(error):stats.hasErrors()?reject(new Error(stats.toString({all:false,errors:true}))):resolve()));
 const postcss=require('postcss'),tailwind=require('@tailwindcss/postcss');
 const css=(await postcss([tailwind({base:frontend})]).process(await readFile(path.join(frontend,'app/globals.css'),'utf8'),{from:path.join(frontend,'app/globals.css')})).css;
 const bundle=await readFile(path.join(temporary,'bundle.js'));
 server=createServer((req,res)=>{res.setHeader('Content-Type',req.url==='/bundle.js'?'text/javascript':req.url==='/style.css'?'text/css':'text/html');res.end(req.url==='/bundle.js'?bundle:req.url==='/style.css'?css:'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Offline stage ledger</title><link rel="stylesheet" href="/style.css"><div id="root"></div><script src="/bundle.js"></script>');});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const origin=`http://127.0.0.1:${server.address().port}`;
 browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE||chromium.executablePath(),headless:true,args:['--no-sandbox']});
 const page=await browser.newPage({viewport:{width:1180,height:757},deviceScaleFactor:1});
 const consoleErrors=[];page.on('pageerror',error=>consoleErrors.push(error.message));
 await page.route('**/*',route=>route.request().url().startsWith(origin)?route.continue():route.abort());
 await page.goto(origin+'?board=1');
 const board=page.getByLabel('Rebalance workflow');
 await board.waitFor();
 async function verifyThreatTile(portfolio){
   const card=board.getByRole('article',{name:'Threat Analysis',exact:true});
   assert.equal(await card.count(),1);
   const heading=card.getByRole('heading',{level:4});
   assert.equal(await heading.getByRole('link').getAttribute('href'),
     '/console/'+portfolio+'?threat_run=215#exit-scans');
   assert.deepEqual(await card.locator('dt').allTextContents(),[
     'Last Run','LLM Used','Holdings Analyzed','Frozen Universe','Universe Quality','Evidence Checkpoints','Score Quality','Duration',
   ]);
   for (const label of ['Holdings Analyzed','Frozen Universe','Universe Quality','Evidence Checkpoints']) {
     // The isolated fixture has no authenticated receipt. Unknown evidence
     // must render as unavailable, never as a fabricated zero-risk result.
     const metric=card.getByText(label,{exact:true}).locator('..');
     assert.equal(await metric.locator('dd').innerText(),'—');
   }
 }
 await verifyThreatTile('zerodha');
 const expandTiles=board.getByRole('button',{name:/^Expand .+ details$/});
 const tileNames=await expandTiles.evaluateAll(buttons=>buttons.map(button=>button.getAttribute('aria-label')));
 assert.equal(tileNames.length,10);
 assert.ok(tileNames.includes('Expand Threat Analysis / Exit Analysis details'));
 for(const name of tileNames){
   const toggle=board.getByRole('button',{name,exact:true});
   const region=page.locator('[id="'+await toggle.getAttribute('aria-controls')+'"]');
   const summary=await region.isVisible()?await region.innerText():null;
   assert.equal(await toggle.getAttribute('aria-expanded'),'false');
   assert.match(await toggle.evaluate(el=>el.nextElementSibling.getAttribute('aria-label')),/ actions$/);
   await toggle.press('Enter');
   const minimise=board.getByRole('button',{name:name.replace('Expand','Collapse'),exact:true});
   assert.equal(await minimise.getAttribute('aria-expanded'),'true');
   assert.equal(await region.isVisible(),true);
   if(summary!==null)assert.notEqual(await region.innerText(),summary);
   assert.equal(await expandTiles.count(),tileNames.length-1);
   await minimise.press('Space');
   if(summary===null)assert.equal(await region.isVisible(),false);
   else assert.equal(await region.innerText(),summary);
 }
 async function verifyParameterBreakdown(revision,total){
   const title='Get Technical and Fundamental parameters';
   const tile=board.locator('article').filter({has:page.getByRole('heading',{name:title,exact:true})});
   const expand=tile.getByRole('button',{name:'Expand '+title+' details',exact:true});
   assert.equal(await tile.getByRole('status').innerText(),'CSV accepted · Revision #'+revision+' · '+total+' listings');
   await expand.click();
   const rows=await tile.locator('dl[aria-label="Listings by source"] > div').evaluateAll(groups=>groups.map(group=>[
     group.querySelector('dt').textContent,Number(group.querySelector('dd').textContent),
   ]));
   assert.deepEqual(rows,[
     ['Active Stocks:',19],['Swing Scan:',total-21],['Active Stocks + Swing Scan (Common):',2],['Tight Base Scan:',0],
   ]);
   assert.equal(rows.reduce((sum,[,count])=>sum+count,0),total);
   await tile.getByRole('button',{name:'Collapse '+title+' details',exact:true}).click();
 }
 await verifyParameterBreakdown(2680,85);
 const connectButton=page.getByRole('button',{name:'Connect Broker',exact:true});
 await connectButton.waitFor();
 assert.equal(await page.getByRole('button',{name:'Run',exact:true}).count(),0);
 await page.evaluate(()=>{window.rejectLogin=true;});
 await connectButton.click();
 await page.getByRole('alert').filter({hasText:'Broker sign-in cancelled'}).waitFor();
 await page.evaluate(()=>{window.rejectLogin=false;});
 await connectButton.click();
 await page.getByRole('status').filter({hasText:'Congratulations'}).waitFor();
 await page.getByRole('button',{name:'Run',exact:true}).waitFor();
 assert.deepEqual(await page.evaluate(()=>window.actions),['connect','connect']);
 assert.equal(await board.locator(':scope > section').count(),4);
 assert.equal(await board.getByRole('button',{name:/ actions$/}).count(),10);
 assert.equal(await page.getByRole('menuitem').count(),0);
 for (const tile of await board.locator('article').all()) {
   const title = tile.getByRole('heading',{level:4}).getByRole('button');
   if (!await title.count()) {
     const link = tile.getByRole('heading',{level:4}).getByRole('link');
     const destination = await link.getAttribute('href');
     await tile.getByRole('button',{name:/ actions$/}).click();
     assert.equal(await page.getByRole('menuitem',{name:/^Open [sS]tage$/}).getAttribute('href'),destination);
     await page.keyboard.press('Escape');
     continue;
   }
   await title.press('Enter');
   const destination = await page.evaluate(()=>window.actions.at(-1));
   assert.match(destination,/^open:/);
   await tile.getByRole('button',{name:/ actions$/}).click();
   await page.getByRole('menuitem',{name:'Open stage',exact:true}).click();
   assert.equal(await page.evaluate(()=>window.actions.at(-1)),destination);
 }
 await page.getByLabel('Fixture state').selectOption('selection');
 const swingTile=board.locator('article').filter({has:page.getByRole('heading',{name:/Swing Scan/})});
 const swingLink = swingTile.getByRole('heading').getByRole('link');
 assert.match(await swingLink.getAttribute('href'),/\/swing-trade.*tab=output/);
 assert.equal(await swingTile.getByRole('checkbox').isChecked(),false);
 await page.getByLabel('Fixture state').selectOption('loaded');
 await board.getByRole('button',{name:'Swing Scan actions',exact:true}).focus();
 await page.keyboard.press('Enter');
 assert.deepEqual(await page.getByRole('menuitem').allTextContents(),['Open Stage','Inputs','Data Coverage','Models','Prompt','Results','Stock Flow','Run Details','History','Run This Stage']);
 await page.keyboard.press('Escape');
 assert.equal(await board.getByRole('button',{name:'Swing Scan actions'}).evaluate(el=>el===document.activeElement),true);
 await board.getByRole('button',{name:'Sync Kite Portfolio actions'}).click();
 await page.getByRole('menuitem',{name:'Sync Now',exact:true}).click();
 assert.equal(await page.evaluate(()=>window.actions.at(-1)),'sync');
 assert.equal(await board.getByText('Query Screener',{exact:true}).count(),0);
 await board.getByRole('button',{name:'Actionables actions'}).click();
 assert.equal(await page.getByRole('menuitem',{name:'Place Order',exact:true}).count(),0);
 await page.keyboard.press('Escape');
 await board.getByRole('button',{name:'Place Order',exact:true}).click();
 assert.equal(await page.evaluate(()=>window.actions.at(-1)),'order:India');
 await page.getByRole('button',{name:'US stage ledger',exact:true}).click();
 await verifyParameterBreakdown(2690,46);
 await verifyThreatTile('indmoney-us');
 await board.getByRole('button',{name:'Actionables actions'}).click();
 assert.equal(await page.getByRole('menuitem',{name:'Final Order',exact:true}).count(),0);
 await page.keyboard.press('Escape');
 await board.getByRole('button',{name:'Final Order',exact:true}).click();
 assert.equal(await page.evaluate(()=>window.actions.at(-1)),'order:US');
 for(const [view, market, original] of [['India stage ledger','India','Place Order'],['US stage ledger','US','Final Order']]){
   await page.getByRole('button',{name:view,exact:true}).click();
   const buttons=[board.getByRole('button',{name:original,exact:true}),board.getByRole('button',{name:'View Final Basket 2',exact:true})];
   await page.getByLabel('Fixture state').selectOption('loading');
   for(const button of buttons){
     assert.equal(await button.isDisabled(),true);
     assert.equal(await button.getAttribute('title'),'Waiting for saved workflow evidence');
   }
   await page.getByLabel('Fixture state').selectOption('loaded');
   for(const [index,button] of buttons.entries()){
     assert.equal(await button.isEnabled(),true);
     await button.click();
     assert.equal(await page.evaluate(()=>window.actions.at(-1)),(index?'order-v2:':'order:')+market);
   }
 }
 await page.goto(origin+'?board=1&slow-selection=1');
 for(const name of ['Place Order','View Final Basket 2']){
   const control=board.getByRole('button',{name,exact:true});
   await control.waitFor();
   assert.equal(await control.isDisabled(),true);
 }
 for(const [name,label] of [['Place Order','order:India'],['View Final Basket 2','order-v2:India']]){
   await board.getByRole('button',{name,exact:true}).click({timeout:11000});
   assert.equal(await page.evaluate(()=>window.actions.at(-1)),label);
 }
 for (const [market, fragment] of [['zerodha','india-workflow'],['indmoney-us','us-workflow']]) {
   await page.goto(origin+'?board=1#'+fragment);
   await page.getByRole('button',{name:market==='zerodha'?'India stage ledger':'US stage ledger',exact:true}).click();
   const threat=board.getByRole('article',{name:'Threat Analysis',exact:true});
   const destination=origin+'/console/'+market+'?threat_run=215#exit-scans';
   await threat.getByRole('heading',{level:4}).getByRole('link').click();
   await page.waitForURL(url=>url.href===destination,{waitUntil:'domcontentloaded',timeout:8000}).catch(error=>{
     throw new Error('Threat Analysis navigation ended at '+page.url()+' instead of '+destination,{cause:error});
   });
   assert.equal(page.url(),destination);
 }
 await page.goto(origin);await page.getByRole('table').waitFor();
 assert.equal(await page.locator('tbody tr').count(),7);
 const headers=['Stage','Evidence time','Completion / inputs','Stocks','Duration','Error'];
 assert.equal(await page.getByRole('columnheader').count(),headers.length);
 for (const [index,name] of headers.entries()) assert.equal(await page.getByRole('columnheader',{name,exact:true}).evaluate(el=>el.cellIndex),index);
 assert.equal(await page.getByRole('status').count(),0);
 const indiaError=page.getByRole('cell').getByRole('button',{name:'Show error details for Rebalance'});
 await indiaError.click();await page.getByRole('dialog').waitFor();await page.keyboard.press('Escape');await page.getByRole('dialog').waitFor({state:'detached'});
 assert.equal(await page.locator('tbody tr').first().locator('td').nth(2).innerText(),'8');
 assert.match(await page.locator('tbody tr').first().locator('th').getAttribute('class'),/bg-blue-100/);
 await page.screenshot({path:path.join(evidence,'india-desktop.png'),fullPage:true});
 await page.getByRole('button',{name:'US stage ledger',exact:true}).focus();await page.keyboard.press('Enter');
 assert.equal(await page.getByRole('status').count(),0);
 if(mixedFailure){assert.match(await page.locator('tbody').innerText(),/Passed:1/);assert.match(await page.locator('tbody').innerText(),/Failed:1/);}
 const partialRow=page.locator('tbody tr').filter({hasText:mixedFailure?'1 model job failed':'1 partial model response'});
 assert.equal(await partialRow.count(),1);
 assert.match(await partialRow.getAttribute('class'),/\bbg-orange-50\b/);
 await page.screenshot({path:path.join(evidence,'us-partial-desktop.png'),fullPage:true});
 // Error dialog repeated opening, Escape and native focus restoration.
 const errors=page.getByRole('button',{name:/Show error details/});
 for(let i=0;i<2;i++){await errors.click();await page.getByRole('dialog').waitFor();await page.keyboard.press('Escape');await page.getByRole('dialog').waitFor({state:'detached'});assert.equal(await errors.evaluate(el=>el===document.activeElement),true);}
 const rebalance=page.getByRole('button',{name:/03.1 Rebalance/});await rebalance.focus();await page.keyboard.press('Enter');
 assert.match(await page.getByRole('region',{name:'Saved evidence and configuration'}).innerText(),/Rebalance/);
 assert.equal(await rebalance.getAttribute('aria-pressed'),'true');
 assert.match(await page.locator('tbody tr').nth(2).locator('th').getAttribute('class'),/bg-blue-100/);
 assert.doesNotMatch(await page.locator('tbody tr').first().locator('th').getAttribute('class'),/bg-blue-100/);
 await page.getByLabel('Fixture state').selectOption('recovered');
 assert.equal(await page.getByRole('status').count(),0);
 assert.equal(await page.getByRole('button',{name:'Show error details for Rebalance'}).count(),0);
 assert.match(await page.locator('tbody tr').nth(2).getAttribute('class'),/bg-emerald-50/);
 assert.equal(await page.getByRole('button',{name:'Open Rebalance LLM details'}).getAttribute('data-workflow-run-id'),'502');
 await page.getByLabel('Fixture state').selectOption('loaded');
 for(const [name,action] of [['Inputs','inputs:rebalance'],['Models','models:rebalance'],['Prompt','prompt:rebalance'],['Saved output','output:rebalance'],['Stock Flow','flow'],['Open stage','open:rebalance']]){await page.getByRole('button',{name,exact:true}).click();assert.equal(await page.evaluate(()=>window.actions.at(-1)),action);}
 assert.equal(await page.evaluate(()=>window.actions.some(a=>a==='run'||a==='sync'||a.startsWith('order:'))),false);
 await page.getByRole('link',{name:'History',exact:true}).click();assert.match(page.url(),/#history$/);await page.goBack();assert.equal(await page.locator('tbody tr').count(),7);
 const duration=page.getByRole('region',{name:'Saved evidence and configuration'}).getByRole('button',{name:'Duration',exact:true});
 for(let i=0;i<2;i++){await duration.click();const dialog=page.getByRole('dialog');await dialog.waitFor();assert.equal(await dialog.evaluate(el=>el.contains(document.activeElement)),true);await page.keyboard.press('Tab');assert.equal(await dialog.evaluate(el=>el.contains(document.activeElement)),true);await page.keyboard.press('Escape');await dialog.waitFor({state:'detached'});assert.equal(await duration.evaluate(el=>el===document.activeElement),true);}
 await page.getByRole('button',{name:'Saved evidence and configuration',exact:true}).click();await page.getByLabel('Stage',{exact:true}).selectOption('actionables');
 await page.getByRole('button',{name:'Calculation',exact:true}).click();assert.equal(await page.evaluate(()=>window.actions.at(-1)),'calculation');
 await page.screenshot({path:path.join(evidence,'evidence-desktop.png'),fullPage:true});
 await page.getByRole('button',{name:'Run and order controls',exact:true}).click();assert.equal(await page.getByRole('button',{name:'Run and order controls',exact:true}).getAttribute('aria-pressed'),'true');assert.equal(await page.getByRole('table').count(),0);assert.equal(await page.getByRole('button',{name:'Final Order',exact:true}).count(),1);assert.equal(await page.getByRole('button',{name:'Place Order',exact:true}).count(),0);
 await page.screenshot({path:path.join(evidence,'execution-desktop.png'),fullPage:true});
 await page.getByRole('button',{name:'India stage ledger',exact:true}).click();assert.equal(await page.getByRole('button',{name:'Place Order',exact:true}).count(),1);assert.equal(await page.getByRole('button',{name:'Final Order',exact:true}).count(),0);
 for(const state of ['loading','empty','failed','stale','zero','selection']){
 await page.getByLabel('Fixture state').selectOption(state);assert.equal(await page.locator('tbody tr').count(),7);
 if(state==='loading')assert.ok(await page.locator('tbody').getByRole('img',{name:'queued',exact:true}).count()>0);
 if(state==='empty'){assert.match(await page.locator('tbody').innerText(),/Not available/);assert.doesNotMatch(await page.locator('tbody').innerText(),/Passed:2/);}
 if(state==='failed')assert.equal(await page.locator('tbody tr').filter({hasText:'Request timed out'}).count(),1);
 if(state==='stale')assert.ok(await page.locator('tbody').getByText('Stale input',{exact:false}).count()>0);
 if(state==='zero'){assert.equal(await page.locator('tbody tr').nth(4).locator('td').nth(2).innerText(),'0');assert.equal(await page.locator('tbody tr').nth(1).locator('td').nth(2).innerText(),'0');}
 if(state==='selection'){const check=page.getByRole('checkbox',{name:/Select Rebalance/});await check.focus();await page.keyboard.press('Space');assert.equal(await check.isChecked(),true);await page.getByRole('button',{name:'Run and order controls',exact:true}).click();assert.match(await page.getByRole('region',{name:'Sync and order controls'}).innerText(),/Next run: Rebalance/);assert.equal(await page.getByRole('checkbox',{name:'Rebalance',exact:true}).isChecked(),true);await page.getByRole('button',{name:'India stage ledger',exact:true}).click();}
 }
 await page.getByLabel('Fixture state').selectOption('loaded');
 await page.setViewportSize({width:390,height:844});await page.getByRole('button',{name:'US stage ledger',exact:true}).click();
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 await page.screenshot({path:path.join(evidence,'us-partial-narrow-left.png'),fullPage:true});
 const region=page.getByRole('region',{name:'Saved stage ledger, scroll for all columns'});await region.focus();await page.keyboard.press('ArrowRight');await region.evaluate(el=>el.scrollLeft=el.scrollWidth);
 assert.equal(await region.evaluate(el=>el.scrollLeft>0),true);
 await page.screenshot({path:path.join(evidence,'us-partial-narrow.png'),fullPage:true});
 await page.getByRole('button',{name:/04 Actionables/}).click();await page.getByRole('button',{name:'Calculation',exact:true}).focus();await page.keyboard.press('Enter');assert.equal(await page.evaluate(()=>window.actions.at(-1)),'calculation');
 // Reload and repeated stage selection retain separate failed/historical/derived labels.
 await page.goto(origin+'/?fixture=derived');
 for(let i=0;i<2;i++){
 await page.getByRole('button',{name:/04 Actionables/}).click();
 assert.match(await page.locator('tbody tr').last().innerText(),/Derived summary · saved final execution not established/);
 const sources=page.getByRole('list',{name:'Evidence sources'});
 assert.match(await sources.innerText(),/Timestamp source: run #102 · failed/);
 assert.match(await sources.innerText(),/Stock-count source: run #101 · completed/);
 await page.getByRole('button',{name:/03.2 Technical/}).click();
 assert.match(await page.getByRole('list',{name:'Evidence sources'}).innerText(),/india workflow #7 · technical · failed/);
 await page.reload();await page.getByRole('table').waitFor();
 }
 assert.equal(await page.evaluate(()=>window.actions.length),0);
 await page.screenshot({path:path.join(evidence,'derived-provenance.png'),fullPage:true});
 // Verify the actual shared tiles and ledger rows with application CSS in both themes.
 // Canvas normalizes equivalent browser oklab/oklch serialization into RGBA.
 const backgroundRgba=el=>{
   const context=document.createElement('canvas').getContext('2d');
   context.fillStyle=getComputedStyle(el).backgroundColor;
   context.fillRect(0,0,1,1);
   return Array.from(context.getImageData(0,0,1,1).data).join(',');
 };
 const stateClasses={completed:'bg-emerald-50',running:'bg-yellow-50',queued:'bg-sky-50',idle:'bg-slate-100',failed:'bg-red-100'};
 for(const dark of [false,true])for(const market of ['India','US']){
   const colours=[];
   for(const [state,background] of Object.entries(stateClasses)){
     await page.goto(origin+'?palette='+state);await page.getByRole('table').waitFor();
     if(market==='US')await page.getByRole('button',{name:'US stage ledger',exact:true}).click();
     await page.addStyleTag({content:'*, *::before, *::after { transition: none !important; }'});
     await page.evaluate(dark=>document.documentElement.classList.toggle('dark',dark),dark);
     const rows=page.locator('tbody tr'),tiles=page.locator('[data-palette-tiles] article');
     assert.equal(await rows.count(),7);assert.equal(await tiles.count(),7);
     for(const targets of [rows,tiles])for(let i=0;i<7;i++){
       assert.equal(await targets.nth(i).evaluate((el,bg)=>el.classList.contains(bg),background),true,market+' '+state);
     }
     const rowColour=await rows.first().evaluate(backgroundRgba);
     const tileColour=await tiles.first().evaluate(backgroundRgba);
     assert.equal(rowColour,tileColour,market+' '+state+' theme '+dark);
     assert.notEqual(rowColour.split(',').at(-1),'0');colours.push(rowColour);
     // Selecting another stage must preserve its state colour.
     await page.getByRole('button',{name:/03.1 Rebalance/}).click();
     assert.equal(await rows.nth(3).evaluate(backgroundRgba),rowColour);
     if(state==='idle'){
       await page.getByLabel('Fixture state').selectOption('selection');
       assert.equal(await tiles.first().evaluate(backgroundRgba),tileColour);
     }
   }
   assert.equal(new Set(colours).size,5,market+' distinguishable state colours, dark='+dark);
 }
 console.log('PASS: all 5 statuses × 7 steps × both brokers × both themes; tiles and ledger computed backgrounds match; selection preserves state colours.');
 assert.deepEqual(consoleErrors,[]);
 console.log('PASS: 7 rows; value inventory; India/US; partial row and summary; all evidence callbacks; loading/empty/failed/stale/zero/selection; repeated dialogs; Escape/focus/keyboard; back navigation; narrow scroll; market-specific orders; no execution callbacks triggered.');
 console.log('Screenshots: '+evidence);
}finally{await browser?.close();if(server)await new Promise(resolve=>server.close(resolve));await rm(temporary,{recursive:true,force:true});}

