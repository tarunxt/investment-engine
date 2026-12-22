/** Offline acceptance of real blocker popup/preview hook, no broker or live API. */
import assert from "node:assert/strict";
import {createServer} from "node:http";
import {mkdtemp,readFile,writeFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import path from "node:path";
import {createRequire} from "node:module";
import {fileURLToPath} from "node:url";
import {chromium} from "playwright";

const require=createRequire(import.meta.url);
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const temp=await mkdtemp(path.join(tmpdir(),"churn-preview-"));
const modulePath=name=>JSON.stringify(path.join(root,name));
let server,browser;
try {
  await writeFile(path.join(temp,"entry.tsx"),`
    import React,{useState} from "react";import {createRoot} from "react-dom/client";
    import {useAntiChurningReview} from ${modulePath("components/BasketAntiChurning.tsx")};
    import {BasketChurnSettings} from ${modulePath("components/BasketChurnSettings.tsx")};
    function Market({portfolio}) {
      const [draft,setDraft]=useState(null),[open,setOpen]=useState(false);
      const churn=useAntiChurningReview(true,portfolio,1,42,"2026-12-21",25,draft);
      const candidates=Object.entries(churn.data?.rows??{}).filter(([,r])=>r.decision==="Sell All")
        .map(([listing])=>({listing,side:"SELL",action:"Sell All",units:2,amount:100}));
      return <><span data-testid="order-ready">{churn.previewActive?"preview only":open?"modal open":"saved policy"}</span>
        <BasketChurnSettings portfolio={portfolio} review={churn.data} savedReview={churn.savedData}
        previewActive={churn.previewActive} onPreview={setDraft} onOpenChange={setOpen} loading={churn.loading}
        reviewError={churn.error} onRefresh={churn.retry} onSaved={churn.retry} currency={portfolio==="india"?"INR":"USD"}
        candidateRows={candidates} sizingReasons={new Map()} sized={new Map(candidates.map(r=>[r.listing,r]))}
        cashTarget={5} maximumStocks={25} maxWeight={10} selectableCount={candidates.length}/></>;
    }
    function App(){const [market,setMarket]=useState("india");return <><button onClick={()=>setMarket("india")}>India</button>
      <button onClick={()=>setMarket("indmoney_us")}>US</button><Market key={market} portfolio={market}/></>;}
    createRoot(document.getElementById("root")).render(<App/>);`);
  await writeFile(path.join(temp,"api.ts"),`
    const defaults={protection_sessions:10,reentry_sessions:10,decline_points:8,confirmation_sessions:2,retention_buffer:10,replacement_points:8,weight_tolerance:.01,weekly_sell_fraction:.1,cash_reserve_fraction:.05};
    const records={india:{revision:0,values:{...defaults},defaults},indmoney_us:{revision:0,values:{...defaults},defaults}};
    const fixture={previews:0,writes:0,fail:true,records};
    window.fixture=fixture;
    const market=url=>url.includes("/indmoney_us/")?"indmoney_us":"india";
    const review=(v,revision,preview=false)=>{
      const fifo=v.protection_sessions<=5,decline=v.decline_points<=5;
      const exit_blockers=[...(!fifo?[{code:"fifo",reason:"Protected"}]:[]),...(!decline?[{code:"decline",reason:"Insufficient"}]:[])];
      return {policy:"anti-churning-v2",policy_settings:{...v},policy_revision:preview?null:revision,base_policy_revision:revision,preview,
        final_id:42,max_stocks:25,checked_at:"2026-12-22T10:00:00Z",rows:{"TEST:AAA":{decision:fifo&&decline?"Sell All":"Hold",reason:"Fixture",checks:{threat:"No verified material threat",decline:"-6 pts",persistence:"2/2 sessions",replacement:"Review only"},holding_quantity:"2",mature_fifo_quantity:fifo?"2":"0",calendar_session:"2026-12-21",exit_blockers,entry_blockers:[],fifo_lots:[]}}};
    };
    export const apiService={
      get:async url=>{const r=records[market(url)];return url.includes("/settings")?structuredClone(r):review(r.values,r.revision);},
      post:async (url,body)=>{fixture.previews++; const r=records[market(url)]; if(body.revision!==r.revision)throw new Error("Conflict"); await new Promise(resolve=>setTimeout(resolve,body.values.protection_sessions===6?500:20));return review(body.values,body.revision,true);},
      put:async (url,body)=>{fixture.writes++; if(fixture.fail)throw new Error("503 save unavailable");const r=records[market(url)];if(body.revision!==r.revision)throw new Error("Conflict");r.values={...body.values};r.revision++;return structuredClone(r);}
    };`);
  await writeFile(path.join(temp,"loader.cjs"),`const ts=require(${JSON.stringify(require.resolve("typescript"))});module.exports=function(s){return ts.transpileModule(s,{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020},fileName:this.resourcePath}).outputText;};`);
  await writeFile(path.join(temp,"css-loader.cjs"),"module.exports=function(){return 'module.exports={};';};");
  const w=require("next/dist/compiled/webpack/webpack");
  await new Promise((resolve,reject)=>w.webpack({mode:"development",devtool:false,entry:path.join(temp,"entry.tsx"),output:{path:temp,filename:"bundle.js"},resolve:{extensions:[".tsx",".ts",".js"],modules:[path.join(root,"node_modules"),"node_modules"],alias:{"@/services/api$":path.join(temp,"api.ts"),"@":root}},module:{rules:[{test:/\.tsx?$/,use:path.join(temp,"loader.cjs")},{test:/\.css$/,use:path.join(temp,"css-loader.cjs")}]},plugins:[new w.webpack.DefinePlugin({"process.env.NODE_ENV":JSON.stringify("development"),"process.env.NEXT_PUBLIC_DISABLE_AUTH":JSON.stringify("false"),"process.env.NEXT_PUBLIC_DISABLE_API_PROXY":JSON.stringify("false"),"process.env.NEXT_PUBLIC_API_URL":JSON.stringify(""),"process.env.NEXT_PUBLIC_FRONTEND_URL":JSON.stringify(""),"process.env.NEXTAUTH_URL":JSON.stringify(""),"process.env.BACKEND_API_URL":JSON.stringify(""),"process.env.API_URL":JSON.stringify("")})]},(e,s)=>e?reject(e):s.hasErrors()?reject(new Error(s.toString({all:false,errors:true}))):resolve()));
  const bundle=await readFile(path.join(temp,"bundle.js"));
  server=createServer((req,res)=>{if(req.url==="/bundle.js"){res.setHeader("Content-Type","text/javascript");return res.end(bundle);}res.setHeader("Content-Type","text/html");res.end("<!doctype html><meta charset=utf-8><div id=root></div><script src=/bundle.js></script>");});
  await new Promise(r=>server.listen(0,"127.0.0.1",r));
  const origin="http://127.0.0.1:"+server.address().port;
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE?{executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE}:{})});
  const page=await browser.newPage({viewport:{width:1600,height:1000}}),errors=[],denied=[];
  page.on("pageerror",e=>{errors.push(e.message);console.error("Fixture page error:",e.message);});
  await page.route("**/*",route=>{if(new URL(route.request().url()).origin!==origin){denied.push(route.request().url());return route.abort();}return route.continue();});
  await page.goto(origin);
  const open=()=>page.getByRole("button",{name:"Blockers & Settings"}).click();
  await open();
  const dialog=page.getByRole("dialog",{name:"Anti-Churning Blockers & Settings"});
  const fifo=dialog.getByRole("spinbutton",{name:/FIFO minimum holding period threshold/});
  const decline=dialog.getByRole("spinbutton",{name:/Score deterioration threshold/});
  const save=dialog.getByRole("button",{name:"Save policy"});
  await fifo.waitFor();assert.equal(await fifo.inputValue(),"10");
  assert.deepEqual(await dialog.locator("thead th").allTextContents(),["Check","Edit threshold","Clear this check","Blocked by this check","Unverified / N/A"]);
  // Rapid edits and a delayed old reply must not replace the more recent draft.
  await fifo.fill("6");await page.waitForFunction(()=>window.fixture.previews===1);
  await fifo.fill("5");await decline.fill("5");
  await dialog.getByText("View 1 hypothetical basket candidates").waitFor();
  assert.equal(await page.getByTestId("order-ready").textContent(),"preview only");
  assert.equal(await page.evaluate(()=>window.fixture.writes),0);
  assert.equal(await page.evaluate(()=>window.fixture.records.india.values.protection_sessions),10);
  // A failed save retains the entered threshold, rather than silently restoring 10.
  await save.click();await dialog.getByText(/503 save unavailable/).waitFor();
  assert.equal(await fifo.inputValue(),"5");assert.equal(await decline.inputValue(),"5");
  await page.evaluate(()=>{window.fixture.fail=false;});
  await save.click();await dialog.getByText(/Saved and verified/).waitFor();
  await dialog.getByRole("button",{name:"Close",exact:true}).click();
  await open();await fifo.waitFor();assert.equal(await fifo.inputValue(),"5");
  assert.equal(await decline.inputValue(),"5");
  await dialog.getByRole("button",{name:"Increase FIFO minimum holding period"}).click();
  assert.equal(await fifo.inputValue(),"6");
  await dialog.getByRole("button",{name:"Discard draft & close",exact:true}).click();
  await open();await fifo.waitFor();assert.equal(await fifo.inputValue(),"5");
  await dialog.getByRole("button",{name:"Close",exact:true}).click();
  await page.getByRole("button",{name:"US",exact:true}).click();await open();await fifo.waitFor();
  assert.equal(await fifo.inputValue(),"10");
  await fifo.fill("4");await decline.fill("5");await dialog.getByText("View 1 hypothetical basket candidates").waitFor();
  await save.click();await dialog.getByText(/Saved and verified/).waitFor();
  await dialog.getByRole("button",{name:"Close",exact:true}).click();
  await open();await fifo.waitFor();assert.equal(await fifo.inputValue(),"4");
  assert.equal(await page.evaluate(()=>window.fixture.records.india.values.protection_sessions),5);
  assert.deepEqual(errors,[]);assert.deepEqual(denied,[]);
  console.log("Offline anti-churning preview, failure retention, save/read-back and independent market persistence passed.");
} finally {
  await browser?.close();
  if(server)await new Promise(r=>server.close(r));
  await rm(temp,{recursive:true,force:true});
}
