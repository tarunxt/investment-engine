/** Presentation-only acceptance gate; no credential, live service or broker requests.
 * Uses actual allocation and column renderer; not an end-to-end broker parity test. */
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp,readFile,writeFile,rm,mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {build} from 'esbuild';
import {chromium} from 'playwright';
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
 const currency=new URL(location.href).searchParams.get('currency')==='USD'?'USD':'INR';
 const divisor=currency==='USD'?100:1;
 function App(){
   const [view,setView]=useState<'v1'|'v2'>('v1'),[tab,setTab]=useState<'orders'|'blocked'|'portfolio'|'allocation'|'audit'>('orders'),[compact,setCompact]=useState(true);
   const [selected,setSelected]=useState(false),[units,setUnits]=useState(2),[calls,setCalls]=useState(0),[pending,setPending]=useState(false);
   const current={investments:65000/divisor,cash:35000/divisor},recommended={investments:71000/divisor,cash:28800/divisor},after=selected?{investments:67500/divisor,cash:32480/divisor}:current;
   return <main className={view==='v2'?'basket-v2':''} data-basket-v2-tab={tab}>
    <button onClick={()=>setView(view==='v1'?'v2':'v1')}>Switch view</button><button onClick={()=>setPending(x=>!x)}>Toggle pending</button>
    {view==='v2'&&<BasketV2Navigation tab={tab} onTab={setTab} compact={compact} onCompact={setCompact}/>}
    {renderBasketAllocation(current,recommended,after,100000/divisor,currency,pending,view)}
    <div className="basket-preview-scroll" data-basket-v2-section="orders blocked">
     <BasketColumnTable hidden={[]} presentationColumns={view==='v2'&&compact?basketV2CompactColumns:undefined} onOpen={()=>setCompact(false)}>
       <table aria-label="Orders"><thead><tr><th data-column-label="Selection">Select</th><th>Stock</th><th>Units</th><th>Historical Weighted Score</th><th>Amount</th></tr></thead>
       <tbody><tr><td colSpan={5}>Fixture group</td></tr>
       <tr data-basket-v2-executable="true"><td><input type="checkbox" aria-label="Select fixture" checked={selected} onChange={e=>setSelected(e.target.checked)}/></td><td>OFFLINE</td><td><input type="number" aria-label="Units" value={units} onChange={e=>setUnits(Number(e.target.value))}/></td><td>2.75</td><td>{currency} 500</td></tr>
       <tr><td><input type="checkbox" aria-label="Blocked fixture" disabled/></td><td>BLOCKED</td><td>0</td><td>1.25</td><td>{currency} 0</td></tr></tbody></table>
      </BasketColumnTable>
    </div>
    <div data-basket-v2-section="portfolio audit">Native calculation disclosure</div>
    <button disabled={!selected} onClick={()=>setCalls(c=>c+1)}>Mock preview only</button><output data-testid="calls">{calls}</output>
   </main>;
 }
 createRoot(document.getElementById('root')!).render(<App/>);`);
 await build({entryPoints:[entry],bundle:true,platform:'browser',format:'iife',jsx:'automatic',outfile:path.join(dir,'bundle.js'),loader:{'.css':'empty'},define:{'process.env.NODE_ENV':'"production"','process.env.NEXT_PUBLIC_BASKET_V2':'"true"'}});
 const js=await readFile(path.join(dir,'bundle.js'));
 const css=(await readFile(path.join(root,'app/globals.css'),'utf8')).split('/* Parallel Basket presentation.')[1];
 assert.ok(css);
 server=createServer((req,res)=>{if(req.url==='/bundle.js'){res.setHeader('Content-Type','application/javascript');return res.end(js);}res.setHeader('Content-Type','text/html');res.end(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>:root{color-scheme:light dark;--card:light-dark(white,#18202b);--card-foreground:light-dark(#172132,#eee);--muted-foreground:light-dark(#45546a,#bfcbd9);--border:light-dark(#ddd,#485263);--background:light-dark(#fff,#151a21)}*{box-sizing:border-box}body{font:14px sans-serif;margin:12px}button,input{font:inherit}td,th{padding:6px} [hidden]{display:none!important} /* Parallel Basket presentation.${css}</style><div id="root"></div><script src="/bundle.js"></script>`);});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const origin='http://127.0.0.1:'+server.address().port;
 browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE?{executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE}:{})});
 const evidence=[];
 for(const currency of ['INR','USD']){
   const page=await browser.newPage({viewport:{width:1440,height:900}});const external=[],errors=[];
   await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():(external.push(r.request().url()),r.abort()));
   page.on('pageerror',e=>errors.push(e.message));
   await page.goto(origin+'/?currency='+currency);
   await page.getByRole('table',{name:'Portfolio allocation'}).waitFor();
   for(const selected of [false,true]) {
     if(selected){await page.getByLabel('Select fixture',{exact:true}).check();await page.getByLabel('Units',{exact:true}).fill('3');}
     const native=await page.getByRole('table',{name:'Portfolio allocation'}).locator('tbody tr').evaluateAll(rows=>rows.map(row=>[...row.cells].filter((_,i)=>i%2).map(c=>c.textContent)));
     await page.getByRole('button',{name:'Switch view'}).click({timeout:5000});
     for(const [i,card] of ['current','recommended','selected'].entries())for(const [j,field] of ['investments','cash'].entries())
       assert.equal(await page.locator(`[data-card="${card}"] [data-basket-balance="${field}"]`).textContent(),native[j][i]);
     assert.deepEqual(await page.locator('[data-card="target"] dd').allTextContents(),['Unavailable','Unavailable']);
     assert.equal(await page.getByLabel('Select fixture',{exact:true}).isChecked(),selected);
     assert.equal(await page.getByLabel('Blocked fixture').isDisabled(),true);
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
     await page.getByRole('button',{name:'Compact',exact:true}).click({timeout:5000});
     for(const theme of ['light','dark']) {
       await page.emulateMedia({colorScheme:theme});
       for(const width of [1440,820,390]) {
        await page.setViewportSize({width,height:900});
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
   evidence.push({currency,zeroAndNonzeroSelection:true,threeNativeAggregatesExact:true,unavailableTarget:true,pending:true,columnProjection:true,blockedDisplayFilter:true,widths:[1440,820,390],themes:['light','dark'],externalRequests:0,fixturePreviewCalls:0});
   await page.close();
 }
 console.log(JSON.stringify(evidence,null,2));
} finally {await browser?.close();if(server)await new Promise(r=>server.close(r));await rm(dir,{recursive:true,force:true});}
