/** Presentation-only acceptance gate; no credential, live service or broker requests.
 * Uses actual allocation and column renderer; not an end-to-end broker parity test. */
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp,readFile,writeFile,rm,mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {build} from 'esbuild';
import {chromium} from 'playwright';
import {verifyTechnicalProtection} from './basket-technical-protection-offline.mjs';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const dir=await mkdtemp(path.join(root,'.basket-v2-offline-'));
let browser,server;
try {
 const entry=path.join(dir,'entry.tsx');
 await writeFile(entry,`import React,{useState} from 'react';
 import {createRoot} from 'react-dom/client';
 import {renderBasketAllocation} from '../components/BasketAllocationTable';
 import {BasketV2Navigation,basketV2CompactColumns} from '../components/BasketV2Presentation';
 import {BasketColumnTable} from '../components/BasketColumnPicker';
 import {NativeThreatReceiptMetrics,nativeHoldingCoverage} from '../components/shared/NativeThreatReceiptMetrics';
 const currency=new URL(location.href).searchParams.get('currency')==='USD'?'USD':'INR';
 const divisor=currency==='USD'?100:1;
 const receipt={status:'partial',sequence:null,revision_id:null,
   published_at:'2026-10-28T12:08:09Z',scheduler_identity:'ChatGPT Scheduled Tasks / Cred-X Threat Analysis',
   holdings_expected:4,holdings_quality:{complete:1,provisional:2,unassessed:1}};
 const coverage=nativeHoldingCoverage(receipt);
 const invalidCoverage=nativeHoldingCoverage({...receipt,holdings_expected:5});
 function App(){
   const [view,setView]=useState<'v1'|'v2'>('v1'),[tab,setTab]=useState<'orders'|'blocked'|'portfolio'|'allocation'|'audit'>('orders'),[compact,setCompact]=useState(true);
   const [selected,setSelected]=useState(false),[units,setUnits]=useState(2),[calls,setCalls]=useState(0),[pending,setPending]=useState(false);
   const current={investments:65000/divisor,cash:35000/divisor},recommended={investments:71000/divisor,cash:28800/divisor},after=selected?{investments:67500/divisor,cash:32480/divisor}:current;
   return <main className={view==='v2'?'basket-v2':''} data-basket-v2-tab={tab}>
    <button onClick={()=>setView(view==='v1'?'v2':'v1')}>Switch view</button><button onClick={()=>setPending(x=>!x)}>Toggle pending</button>
    {view==='v2'&&<BasketV2Navigation tab={tab} onTab={setTab} compact={compact} onCompact={setCompact}/>}
    <NativeThreatReceiptMetrics receipt={receipt} duration="00:08:09"/>
    <output data-testid="native-coverage">{coverage?.assessed}/{coverage?.total}</output>
    <output data-testid="native-invalid-coverage">{invalidCoverage?.assessed ?? 'Unavailable'}</output>
    <NativeThreatReceiptMetrics receipt={{...receipt,published_at:null}} duration="99:59:59"/>
    {renderBasketAllocation(current,recommended,after,100000/divisor,currency,pending,view)}
    <div className="basket-preview-scroll" data-basket-v2-section="orders blocked">
     <BasketColumnTable hidden={["Risk Exit Status"]} attached={[{before:"Units",labels:["Risk Exit Status"],independent:true}]} presentationColumns={view==='v2'&&compact?basketV2CompactColumns:undefined} onOpen={()=>setCompact(false)}>
       <table aria-label="Orders" style={{minWidth:'50rem',borderCollapse:'separate',borderSpacing:0}}><thead><tr><th data-column-label="Selection">Select</th><th>Stock</th><th>Risk Exit Status</th><th>Units</th><th>Historical Weighted Score</th><th>Amount</th></tr></thead>
       <tbody><tr><td colSpan={6}>Fixture group</td></tr>
       <tr data-basket-v2-executable="true"><td><input type="checkbox" aria-label="Select fixture" checked={selected} onChange={e=>setSelected(e.target.checked)}/></td><td>OFFLINE</td><td>Evidence Pending</td><td><input type="number" aria-label="Units" value={units} onChange={e=>setUnits(Number(e.target.value))}/></td><td>2.75</td><td>{currency} 500</td></tr>
       <tr><td><input type="checkbox" aria-label="Blocked fixture" disabled/></td><td>BLOCKED</td><td>Evidence Pending</td><td>0</td><td>1.25</td><td>{currency} 0</td></tr>
       {Array.from({length:18},(_,i)=><tr key={i} data-basket-v2-executable="true"><td/><td>SCROLL-{i}</td><td>Evidence Pending</td><td>0</td><td>1.25</td><td>{currency} 0</td></tr>)}</tbody></table>
      </BasketColumnTable>
    </div>
    <div data-basket-v2-section="portfolio audit">Native calculation disclosure</div>
    <button disabled={!selected} onClick={()=>setCalls(c=>c+1)}>Mock preview only</button><output data-testid="calls">{calls}</output>
   </main>;
 }
 createRoot(document.getElementById('root')!).render(<App/>);`);
 await build({entryPoints:[entry],bundle:true,platform:'browser',format:'iife',jsx:'automatic',outfile:path.join(dir,'bundle.js'),loader:{'.css':'empty'},define:{'process.env.NODE_ENV':'"production"','process.env.NEXT_PUBLIC_BASKET_V2':'"true"'}});
 const js=await readFile(path.join(dir,'bundle.js'));
 const stylesheet=await readFile(path.join(root,'app/globals.css'),'utf8');
 const headerStart=stylesheet.indexOf('.basket-preview-scroll thead th {');
 const headerEnd=stylesheet.indexOf('/* Shared by the India and US workflow basket reviews. */');
 assert.ok(headerStart>=0&&headerEnd>headerStart,'Load the actual shared sticky-header CSS');
 const headerCss=stylesheet.slice(headerStart,headerEnd);
 const css=stylesheet.split('/* Parallel Basket presentation.')[1];
 assert.ok(css);
 server=createServer((req,res)=>{if(req.url==='/bundle.js'){res.setHeader('Content-Type','application/javascript');return res.end(js);}res.setHeader('Content-Type','text/html');res.end(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>:root{color-scheme:light dark;--card:light-dark(white,#18202b);--card-foreground:light-dark(#172132,#eee);--muted-foreground:light-dark(#45546a,#bfcbd9);--border:light-dark(#ddd,#485263);--background:light-dark(#fff,#151a21)}*{box-sizing:border-box}body{font:14px sans-serif;margin:12px}button,input{font:inherit}td,th{padding:6px} [hidden]{display:none!important} .dark{color-scheme:dark;--dark-surface-subtle:#242b38} .basket-preview-scroll{height:200px;overflow:auto;border:1px solid #ddd} ${headerCss} /* Parallel Basket presentation.${css}</style><div id="root"></div><script src="/bundle.js"></script>`);});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const origin='http://127.0.0.1:'+server.address().port;
 browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE?{executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE}:{})});
 // A scrolling body may geometrically pass beneath a sticky header, but no
 // body text may show through. Use canvas alpha (also supports modern CSS colors).
 async function assertStickyHeaders(page,theme){
   await page.evaluate(theme=>document.documentElement.classList.toggle('dark',theme==='dark'),theme);
   const scroll=page.locator('.basket-preview-scroll');
   await scroll.scrollIntoViewIfNeeded();
   const result=await scroll.evaluate(el=>{
     el.scrollTop=100;
     const box=el.getBoundingClientRect();
     const canvas=document.createElement('canvas');canvas.width=canvas.height=1;
     const ctx=canvas.getContext('2d');
     const headers=[...el.querySelectorAll('thead th:not([hidden])')].map(th=>{
       ctx.clearRect(0,0,1,1);ctx.fillStyle=getComputedStyle(th).backgroundColor;ctx.fillRect(0,0,1,1);
       return {label:th.textContent,alpha:ctx.getImageData(0,0,1,1).data[3],offset:th.getBoundingClientRect().top-box.top-el.clientTop};
     });
     const scrolled=el.scrollTop;
     const darkToken=getComputedStyle(el).getPropertyValue('--dark-surface-subtle').trim();
     el.scrollTop=0;
     return {scrolled,headers,darkToken};
   });
   assert.ok(result.scrolled>=90,'Fixture body must scroll below the header');
   assert.equal(Boolean(result.darkToken),theme==='dark','Dark-only token is deliberately absent in light mode');
   assert.ok(result.headers.length>=4);
   for(const header of result.headers){
     assert.equal(header.alpha,255,'Sticky header must be opaque: '+header.label+' ('+theme+')');
     assert.ok(Math.abs(header.offset)<=2,'Header must stay at scrollport top: '+header.label);
   }
 }
 const evidence=[];
 for(const currency of ['INR','USD']){
   const page=await browser.newPage({viewport:{width:1440,height:900}});const external=[],errors=[];
   await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():(external.push(r.request().url()),r.abort()));
   page.on('pageerror',e=>errors.push(e.message));
   await page.goto(origin+'/?currency='+currency);
   await page.getByRole('table',{name:'Portfolio allocation'}).waitFor().catch(error=>{throw new Error(error.message+'; browser errors: '+errors.join('; '));});
   for(const theme of ['light','dark']){await page.emulateMedia({colorScheme:theme});await assertStickyHeaders(page,theme);}
   await page.emulateMedia({colorScheme:'light'});await page.evaluate(()=>document.documentElement.classList.remove('dark'));
   async function assertNativeReceipt() {
     assert.equal(await page.getByText('LLM Used: ChatGPT Scheduled Tasks / Cred-X Threat Analysis · Duration: 00:08:09',{exact:true}).isVisible(),true);
     assert.equal(await page.getByText(/99:59:59/).count(),0);
     assert.equal(await page.getByTestId('native-coverage').textContent(),'3/4');
     assert.equal(await page.getByTestId('native-invalid-coverage').textContent(),'Unavailable');
   }
   for(const selected of [false,true]) {
     await assertNativeReceipt();
     if(selected){await page.getByLabel('Select fixture',{exact:true}).check();await page.getByLabel('Units',{exact:true}).fill('3');}
     assert.equal(await page.locator('th[data-basket-column="Risk Exit Status"]').isVisible(),true);
     const native=await page.getByRole('table',{name:'Portfolio allocation'}).locator('tbody tr').evaluateAll(rows=>rows.map(row=>[...row.cells].filter((_,i)=>i%2).map(c=>c.textContent)));
     await page.getByRole('button',{name:'Switch view'}).click({timeout:5000});
     await assertNativeReceipt();
     for(const [i,card] of ['current','recommended','selected'].entries())for(const [j,field] of ['investments','cash'].entries())
       assert.equal(await page.locator(`[data-card="${card}"] [data-basket-balance="${field}"]`).textContent(),native[j][i]);
     assert.deepEqual(await page.locator('[data-card="target"] dd').allTextContents(),['Unavailable','Unavailable']);
     assert.equal(await page.getByLabel('Select fixture',{exact:true}).isChecked(),selected);
     assert.equal(await page.getByLabel('Blocked fixture').isDisabled(),true);
     assert.equal(await page.locator('th[data-basket-column="Risk Exit Status"]').isVisible(),true);
     assert.equal(await page.locator('tbody tr').filter({hasText:'BLOCKED'}).locator('[data-basket-column="Risk Exit Status"]').textContent(),'Evidence Pending');
     assert.equal(await page.getByLabel('Units',{exact:true}).inputValue(),selected?'3':'2');
     assert.equal(await page.getByTestId('calls').textContent(),'0');
     await page.getByRole('button',{name:'Holds & Blocked'}).click({timeout:5000});
     assert.equal(await page.getByLabel('Select fixture',{exact:true}).isVisible(),false);
     assert.equal(await page.getByLabel('Blocked fixture').isVisible(),true);
     assert.equal(await page.getByLabel('Select fixture',{exact:true}).isChecked(),selected);
     await page.getByRole('button',{name:'Portfolio Comparison'}).click({timeout:5000});assert.equal(await page.getByRole('table',{name:'Orders'}).isVisible(),false);
     await page.getByRole('button',{name:'Orders',exact:true}).click({timeout:5000});assert.equal(await page.getByLabel('Select fixture',{exact:true}).isChecked(),selected);
     assert.equal(await page.locator('th[data-basket-column="Historical Weighted Score"]').isVisible(),false);
     await page.getByRole('button',{name:'All columns'}).click({timeout:5000});assert.equal(await page.locator('th[data-basket-column="Historical Weighted Score"]').isVisible(),true);
     assert.equal(await page.locator('th[data-basket-column="Risk Exit Status"]').isVisible(),true);
     // Cover both V2 projections at desktop and narrow widths, in both themes.
     for(const theme of ['light','dark']){
       await page.emulateMedia({colorScheme:theme});
       for(const width of [1440,820,390]){await page.setViewportSize({width,height:900});await assertStickyHeaders(page,theme);}
     }
     await page.getByRole('button',{name:'Compact',exact:true}).click({timeout:5000});
     for(const theme of ['light','dark']) {
       await page.emulateMedia({colorScheme:theme});
       for(const width of [1440,820,390]) {
        await page.setViewportSize({width,height:900});
        await assertStickyHeaders(page,theme);
        const cards=await page.locator('.basket-v2-cards').evaluate(el=>({count:getComputedStyle(el).gridTemplateColumns.split(' ').length,scroll:el.scrollWidth,width:el.clientWidth}));
        assert.equal(cards.count,width>1050?4:width>560?2:1);assert.ok(cards.scroll<=cards.width+1);
        if(selected&&process.env.BASKET_SCREENSHOT_DIR) {
          await mkdir(process.env.BASKET_SCREENSHOT_DIR,{recursive:true});
          await page.screenshot({path:path.join(process.env.BASKET_SCREENSHOT_DIR,currency+'-'+theme+'-'+width+'.png'),fullPage:true});
        }
       }
     }
     await page.setViewportSize({width:1440,height:900});
     await page.getByRole('button',{name:'Switch view'}).click({timeout:5000});
     assert.equal(await page.getByLabel('Select fixture',{exact:true}).isChecked(),selected);
   }
   await page.getByRole('button',{name:'Toggle pending'}).click({timeout:5000});
   assert.match(await page.getByRole('table',{name:'Portfolio allocation'}).textContent(),/Calculating/);
   await page.getByRole('button',{name:'Switch view'}).click({timeout:5000});
   assert.deepEqual(await page.locator('[data-card="recommended"] dd').allTextContents(),['Calculating…','Calculating…']);
   assert.deepEqual(external,[]);assert.deepEqual(errors,[]);
   evidence.push({currency,zeroAndNonzeroSelection:true,threeNativeAggregatesExact:true,unavailableTarget:true,pending:true,columnProjection:true,mandatoryRiskColumn:true,blockedDisplayFilter:true,stickyHeaderOpaqueAndPinned:true,widths:[1440,820,390],themes:['light','dark'],externalRequests:0,fixturePreviewCalls:0});
   await page.close();
 }
 console.log(JSON.stringify(evidence,null,2));
 await verifyTechnicalProtection(browser);
} finally {await browser?.close();if(server)await new Promise(r=>server.close(r));await rm(dir,{recursive:true,force:true});}
