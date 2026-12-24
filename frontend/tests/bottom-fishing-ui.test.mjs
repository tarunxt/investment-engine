import assert from "node:assert/strict";
import {createServer} from "node:http";
import {existsSync} from "node:fs";
import {build} from "esbuild";
import {chromium} from "playwright";

const frontend = new URL("../",import.meta.url).pathname;
const mocks = {
  "next/link": 'import React from "react"; export default function Link(props){return <a {...props}/>;}',
  "next/navigation": 'export const useRouter=()=>({replace:path=>location.assign(path),push:path=>location.assign(path)});',
  "@/hooks/useAuth": 'import {createContext} from "react"; export const AuthContext = createContext(undefined); export const useAuth=()=>({user:{id:7}});',
  "@/services/api": `const row={symbol:"NSE:TEST",score:82,price:100,qty:2,max_buy:100.05,stop:96,target:111,rr:2.2,reason:"Proposed buy",sources:["bottom"]};
    const state={kite_sync:{captured_at:"2026-11-25T15:30:00+05:30",holdings_count:1,available_margin:10000,holdings_market_value:242,holdings:[{exchange:"NSE",tradingsymbol:"TEST",quantity:11,average_price:20,last_price:22,invested_value:220,market_value:242,pnl:22}]},at:"2026-11-25T15:30:00+05:30",rows:[row,{...row,symbol:"NSE:WATCH",qty:undefined,score:67.57,price:222,target:235.3,reason:"Score below 70"},{...row,symbol:"NSE:MISSING",qty:undefined,score:undefined,price:undefined,target:undefined,reason:"Missing current closed candle"}],positions:{},setups:{"NSE:TEST":{discovered:"2026-11-25T15:30:00+05:30",discovery:99}}};
    const data={live:{mode:"Cloud screen",state:{status:"completed",original_results:{rows:[{symbol:"TEST",name:"Test",exchange:"NSE"}],universe_size:1,unknown:0}}},version:0,settings:{screen_query:"Current price > 10",latest_results:false,inputs:["bottom"],capital:100000,weights:{bounce:20,proximity:15,strength:15,recovery:10,roce:12,sales:10,profit:10,leverage:8}},state:{},review:{request_id:42,mode:"Manual review",state}};
    state.rows.push({symbol:"NSE:TENNIND",sources:["bottom"],score:70.72,price:449.75,breakout:459,max_buy:434.1,stop:411.91,target:483.81,rr:.8137,reason:"Closing score only"});
    state.setups["NSE:TENNIND"]={low:419.10,high:491,tick:.05,breakout_highs:[455,458.95,457]};
    const cutoff="2026-11-26T15:30:00+05:30";
    data.review.finished_at="2026-11-27T01:30:43Z";
    state.actionables={status:"completed",evaluated:3,sized:1,blocked:[]};
    Object.assign(data.live.state.original_results,{source:"Cred-X cloud",at:"2026-11-27T01:10:21Z"});
    const empty = location.search.includes("empty-cloud");
    Object.assign(data.live.state,{screen_status:"partial",score_status:"completed",scored_at:"2026-11-27T01:20:32Z",at:cutoff,
      market_as_of:cutoff,rows:empty?[]:[{...row,score:79,financials:{basis:"standalone",quarter:"Sep 2026",source:"https://www.screener.in/company/TEST/consolidated/"},points:{bounce:20,proximity:15,strength:15,recovery:0,roce:12,sales:9,profit:0,leverage:8},qty:undefined,reason:"Waiting for fresh breakout"}],
      setups:empty?{}:state.setups});
    if (location.search.includes("partial-tiles")) {
      data.manual={id:42,status:"partial",stage:"actionables"};
      delete state.actionables;
      Object.assign(state,{status:"partial",screen_status:"partial",score_status:"completed",
        original_results:{rows:[],complete:false,unknown:4}});
      Object.assign(data.live.state.original_results,{complete:false,unknown:7,error:"Daily history unavailable (ReadTimeout)."});
    }
    if (location.search.includes("partial-scores")) {
      Object.assign(data.live.state,{screen_status:"completed",score_status:"partial",rows:state.rows});
    }
    if (location.search.includes("corrected-close")) {
      Object.assign(data.live.state.original_results,{
        closing_edition:true, complete:false, unknown:1,
        edition:{id:"2026-11-26-fixture",revision:2,ready:false,replaying:true,next_retry_at:"2026-11-26T17:10:00+05:30"},
        query_coverage:{universe:3,matched:1,rejected:1,unresolved:1,accounted:3},
        publication_service_level:{target_at:"2026-11-26T16:15:00+05:30",deadline_at:"2026-11-26T17:00:00+05:30",phase:"deadline_missed"},
        last_verified:{market_as_of:cutoff,total:1,qualified:1}
      });
    }
    if (location.search.includes("failed-sync")) {
      data.manual={id:51,status:"failed",stage:"sync",finished_at:"2026-11-28T01:00:00Z",error:"Connect Kite and retry."};
      Object.assign(state,{status:"completed",error:"Previous review failed."});
    }
    if (location.search.includes("no-saved-sync")) {
      data.manual={id:42,status:"partial",stage:"actionables"};
      delete state.kite_sync;
      Object.assign(state,{status:"partial",sync:{at:cutoff,covered:8}});
    }
    if (empty) {
      data.manual={id:50,status:"failed",stage:"screen"};
      data.review={mode:"Manual review",state:{status:"failed",error:"ReadTimeout"}};
    }
    const catalog={catalog:[["Sales","most_used annual_pl","Recent","Sales"],["Industry PE","ratios","Recent","Ind PE"],["Volume","price","Recent","Volume"]],defaults:["Sales"],names:JSON.parse(sessionStorage.getItem("bfsColumns")??'["Sales"]'),version:1};
    data.columns={names:catalog.names,version:1,session:"2026-11-26",imported:{}};
    Object.assign(data.live.state.original_results.rows[0],{columns:{Sales:12345,Volume:56789},universe:true,liquidity:true,touches:true});
    if (location.search.includes("stage4-")) {
      const blocked = location.search.includes("stage4-missing") ? [{symbol:"NSE:MISSING",reason:"Missing current closed candle"}] : [];
      state.rows = Array.from({length:9},(_,i)=>({...row,symbol:"NSE:T"+i,qty:undefined,reason:i?"Score below 70":"Closing score only"}));
      state.rows.push(...blocked);
      Object.assign(state,{status:"partial",screen_status:"partial",original_results:{complete:false,unknown:1879,rows:[]},
        actionables:{status:blocked.length?"partial":"completed",evaluated:9,sized:0,blocked}});
    }
    let selected;
    const inputState=()=>({version:selected===undefined?0:1,groups:[{id:"bottom",name:"Bottom Fishing Screen",runs:[{id:45,at:cutoff,status:"completed",count:1}],pinned_older:[],latest:[45],selected:selected??[45],automatic:selected===undefined}]});
    const upstox={enabled:true,status:"idle",query:"Current price > 10"};
    const screeners={assigned:{og:["swing"],bfs:["bottom","bottom-upstox"]},screeners:[
      {id:"bottom-upstox",name:"Bottom Fishing (Upstox)",summary:"Upstox data"}]};
    export const apiService={
      zerodhaStatus:async()=>({connected:true}),zerodhaLoginUrl:async()=>({configured:true,login_url:"https://kite.zerodha.com/connect/login?api_key=offline-fixture"}),
      get:async path=>path.endsWith("/screen/upstox")?upstox:path.endsWith("/board")?{version:1,enabled:["bottom"],weights:{bottom:100},custom:[],catalog:[],investor_presets:{"Moderately aggressive / 3–6 months":{bottom:100}}}:path.endsWith("/screeners")?screeners:path.endsWith("/columns")?catalog:path.includes("/screeners/inputs/")?inputState():path.split("?")[0].endsWith("/history")?{items:[{id:45,mode:"Manual review",scored:1,entries:1,candidates:1,status:"completed"}]}:path.endsWith("/history/45")?data.review:path.endsWith("/history/46")?data.live:data,
      post:async (path,v)=>{
        if(path.endsWith("/screen/upstox")) {
          window.upstoxSubmits=(window.upstoxSubmits??0)+1;
          if(v.codes){
            window.comparisonCodes=v.codes;
            Object.assign(upstox,{status:"partial",id:55,codes:v.codes,as_of:cutoff,report:{
              universe:2,matched:0,rejected:1,unresolved:1,rows:[],comparison:[
                {code:"LOW",listing:"NSE:LOW",name:"Low price listing",status:"rejected",reasons:["Current price > 10 (values 8, 10)"]},
                {code:"543363",listing:"BSE:PREVEST",name:"Prevest",status:"unresolved",reasons:["Current-session quote"]}
              ]
            }});
            return {...upstox,status:"queued",report:undefined};
          }
          Object.assign(upstox,{status:"partial",id:54,as_of:cutoff,report:{
            universe:3,matched:1,rejected:1,unresolved:1,evidence_gaps:{"Operating cash flow":1},
            warnings:["One listing awaits financial data."],market_sessions:{NSE:"2026-11-26",BSE:"2026-11-26"},
            markets:{NSE:{universe:2,matched:1,rejected:1,unresolved:0},BSE:{universe:1,matched:0,rejected:0,unresolved:1}},
            rows:[{symbol:"TEST",exchange:"NSE",name:"Upstox test listing",price:100,price_at:cutoff}]
          }});
          return {...upstox,status:"queued",report:undefined};
        }
        if(path.endsWith("/screen/closing-export")){window.closingExport=v;return {total:v.total};}if(path.endsWith("/columns")){sessionStorage.setItem("bfsColumns",JSON.stringify(v.names));return v;}if(v.discovery){window.savedRules=v.discovery;data.live.state.original_results.minimum=v.discovery.minimum;}if(path.includes("/screeners/inputs/")){selected=v.selected.bottom;return inputState();}if(path.endsWith("/run")){window.submits=(window.submits??0)+1;window.runVersion=v.version;window.runStages=v.stages;data.manual={id:46,status:"queued"};return data.manual;}
        data.settings=v;data.version++;return {...data};}
    };`,
};
const bundle=await build({absWorkingDir:frontend,stdin:{contents:`
 import React from "react";import {createRoot} from "react-dom/client";
 import {StagePage} from "@/components/scorecards/bottomFishing/StagePage";
 import {UpstoxScreen} from "@/components/scorecards/bottomFishing/UpstoxScreen";
 import {BottomFishingBoard} from "@/components/scorecards/BottomFishingBoard";
 import {setWorkflowOwner} from "@/lib/workflowOwnerLifetime";
 setWorkflowOwner(7);
 createRoot(document.getElementById("root")).render(location.pathname.endsWith("/upstox")?<UpstoxScreen/>:location.pathname.includes("bottom-fishing")?<StagePage stage={location.pathname.split("/").at(-1)} view={new URLSearchParams(location.search).get("view")} record={Number(new URLSearchParams(location.search).get("record"))}/>:<BottomFishingBoard/>);
  `,resolveDir:frontend,loader:"tsx"},define:{"process.env":"{}"},jsx:"automatic",bundle:true,outdir:"out",write:false,plugins:[{
  name:"offline-ports",setup(b){
    b.onResolve({filter:/^(next\/(link|navigation)|@\/(services\/api|hooks\/useAuth))$/},args=>({path:args.path,namespace:"fixture"}));
    b.onLoad({filter:/.*/,namespace:"fixture"},args=>({contents:mocks[args.path],loader:"tsx",resolveDir:frontend}));
  }}]});
const server=createServer((req,res)=>{
  if(req.url==="/bundle.js"){res.setHeader("content-type","application/javascript");res.end(bundle.outputFiles[0].contents);}
  else res.end('<!doctype html><div id="root"></div><script src="/bundle.js"></script>');
});
await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
let browser;
try {
  browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||(existsSync("/usr/bin/chromium")?"/usr/bin/chromium":undefined),args:["--no-sandbox"]});
  const page=await browser.newPage();
  page.on("pageerror",error=>console.error(error.message));
  const root="http://127.0.0.1:"+server.address().port;
  const tile = title => page.getByRole("article").filter({has:page.getByRole("heading",{name:new RegExp(title)})});
  await page.goto(root+"/console/zerodha/bottom-fishing/screen?corrected-close");
  await page.getByText(/Rechecking corrected exchange data/).waitFor();
  await page.getByText("Closing verification overdue",{exact:true}).waitFor();
  await page.getByText("3 of 3 listings accounted for · 1 unresolved",{exact:true}).waitFor();
  await page.getByText(/Last verified 2026-11-26 .* Review only/).waitFor();
  await page.getByRole("link",{name:"Bottom Fishing (Upstox)",exact:true}).click();
  await page.getByRole("heading",{name:"Bottom Fishing (Upstox)",exact:true}).waitFor();
  const upstoxRun = page.getByRole("button",{name:"Run Bottom Fishing (Upstox)",exact:true});
  await upstoxRun.click();
  await page.getByRole("status").getByText("queued",{exact:true}).waitFor();
  assert.equal(await upstoxRun.isDisabled(),true);
  await page.getByRole("status").getByText("partial",{exact:true}).waitFor();
  await page.getByRole("row").filter({hasText:"Upstox test listing"}).waitFor();
  await page.getByText("One listing awaits financial data.",{exact:true}).waitFor();
  assert.equal(await page.getByText("BSE market session",{exact:true}).evaluate(label=>label.nextElementSibling.textContent),"2026-11-26");
  await page.getByText("Coverage by exchange",{exact:true}).click();
  await page.getByRole("row",{name:"BSE 1 0 0 1",exact:true}).waitFor();
  assert.match(await page.getByText("Awaiting data",{exact:true}).evaluate(label=>label.nextElementSibling.textContent),/^1$/);
  assert.deepEqual(await page.evaluate(()=>[window.upstoxSubmits,window.submits??0]),[1,0]);
  console.log("PASS independent Upstox run, polling and partial coverage");
  await page.getByText("Compare stock lists",{exact:true}).click();
  await page.getByLabel("Stock symbols or BSE codes",{exact:true}).fill("low, 543363");
  await page.getByRole("button",{name:"Compare stocks",exact:true}).click();
  const comparison = page.getByRole("region",{name:"Stock comparison results"});
  await comparison.getByRole("row",{name:/LOW NSE:LOW Low price listing Failed Current price > 10/}).waitFor();
  await comparison.getByRole("row",{name:/543363 BSE:PREVEST Prevest Awaiting data Current-session quote/}).waitFor();
  assert.deepEqual(await page.evaluate(()=>window.comparisonCodes),["LOW","543363"]);
  async function assertTileError(title, expected, excluded) {
    const card = tile(title);
    if (title === "Bottom Fishing Screen" || title === "Bottom Fishing Scorecard") {
      await card.getByRole("button",{name:`Expand ${title} details`}).click();
    }
    await card.getByText("Error",{exact:true}).waitFor();
    const trigger = card.getByRole("button",{name:"Show error details for "+title});
    await trigger.click();
    const dialog = page.getByRole("dialog",{name:title+" · Error details"});
    for (const text of expected) await dialog.getByText(text,{exact:false}).waitFor();
    if (excluded) assert.equal(await dialog.getByText(excluded,{exact:false}).count(),0);
    await page.keyboard.press("Escape");
    await dialog.waitFor({state:"hidden"});
    assert.equal(await trigger.evaluate(button=>button===document.activeElement),true);
  }
  await page.goto(root+"?partial-tiles");
  const syncTile = tile("Sync Kite portfolio");
  await page.getByText("Latest manual run · partial",{exact:true}).waitFor();
  assert.equal(await syncTile.getByRole("img").getAttribute("aria-label"),"completed");
  assert.equal(await syncTile.getByText("Error",{exact:true}).count(),0);
  await assertTileError("Bottom Fishing Screen",["Daily history unavailable (ReadTimeout).","Query evidence missing for 7 listings."],"Run #42");
  await assertTileError("Bottom Fishing Actionables",["The final basket used","Query evidence missing for 4 listings."],"Daily history unavailable");
  assert.equal(await tile("Bottom Fishing Scorecard").getByText("Error",{exact:true}).count(),0);
  await page.goto(root+"?partial-scores");
  await assertTileError("Bottom Fishing Scorecard",["NSE:MISSING · Missing current closed candle"],"Score below 70");
  assert.equal(await tile("Bottom Fishing Screen").getByText("Error",{exact:true}).count(),0);
  await page.goto(root+"?failed-sync");
  await assertTileError("Sync Kite portfolio",["Connect Kite and retry.","Run #51"],"Previous review failed.");
  assert.equal(await syncTile.getByRole("img").getAttribute("aria-label"),"failed · Access denied");
  assert.equal(await syncTile.getByRole("definition").first().innerText(),"—");
  assert.match(await syncTile.getByRole("definition").nth(1).innerText(),/06:30:00/);
  await page.goto(root+"?no-saved-sync");
  await page.getByText("Latest manual run · partial",{exact:true}).waitFor();
  assert.equal(await syncTile.getByRole("img").getAttribute("aria-label"),"idle");
  console.log("PASS Bottom Fishing partial and failed tile diagnostics, run attribution and dialog focus");
  for (const outcome of ["complete","missing"]) {
    await page.goto(root+"?stage4-"+outcome);
    const tile = page.getByRole("article").filter({hasText:"Bottom Fishing Actionables"});
    const partial = outcome === "missing";
    await tile.getByRole("img",{name:partial?"partial · Price history incomplete":"completed",exact:true}).waitFor();
    await tile.getByText((partial?"Partial":"Completed")+" · 9 evaluated · 0 sized",{exact:true}).waitFor();
    await tile.getByText("Screener coverage partial · 1,879 awaiting evidence").waitFor();
    if (partial) {
      await tile.getByText("NSE:MISSING · Missing current closed candle",{exact:true}).waitFor();
      await assertTileError("Bottom Fishing Actionables",["NSE:MISSING · Missing current closed candle"],"Manual run partially completed");
    } else {
      assert.equal(await tile.getByText("Error",{exact:true}).count(),0);
    }
  }
  console.log("PASS actionable status, zero-entry close, upstream warning and missing sizing evidence");
  await page.goto(root);
  await page.getByRole("heading",{name:"Bottom fishing",exact:true}).waitFor();
  const strategy = page.getByRole("region",{name:"Bottom fishing strategy"});
  await strategy.getByText(/Last\/Current run #42: 27 Nov 07:00/).waitFor();
  await strategy.getByRole("button",{name:"Strategy Risk & Horizon",exact:true}).click();
  const profile = page.getByRole("dialog",{name:"Strategy Risk & Horizon",exact:true});
  await profile.getByRole("group",{name:"Risk appetite"}).waitFor();
  await profile.getByText(/Bottom Fishing uses its own factor weights/).waitFor();
  await profile.getByRole("button",{name:"Done"}).click();
  assert.equal(await page.locator("article").count(),5);
  assert.equal(await page.getByRole("link",{name:"Bottom Fishing (Upstox)",exact:true}).getAttribute("href"),"/console/zerodha/bottom-fishing/upstox?strategy=bfs&view=output");
  for (const [title,expected] of Object.entries({
    "Sync Kite portfolio":"15:30:00","Bottom Fishing Screen":"06:40:21",
    "Bottom Fishing Scorecard":"06:50:32","Bottom Fishing Actionables":"07:00:43",
  })) {
    const card = tile(title);
    const ruleTile = title === "Bottom Fishing Screen" || title === "Bottom Fishing Scorecard";
    if (ruleTile) await card.getByRole("button",{name:`Expand ${title} details`}).click();
    const index = ruleTile ? 6 : 1;
    assert.equal(await card.locator("dt").nth(index).innerText(),"Last run (IST)");
    assert.ok((await card.locator("dd").nth(index).innerText()).endsWith(expected));
  }
  for (const [stage, title] of Object.entries({
    sync:"Sync Kite portfolio", screen:"Bottom Fishing Screen", score:"Bottom Fishing Scorecard", actionables:"Bottom Fishing Actionables",
  })) {
    const card = tile(title);
    const link = card.getByRole("heading").getByRole("link");
    const normalized = stage === "screen" || stage === "score";
    const path = "/console/zerodha/bottom-fishing/"+stage+(normalized?"?view=output":"");
    await card.getByRole("button",{name:title+" actions"}).click();
    assert.equal(await page.getByRole("menuitem",{name:normalized?"Open Stage":"Open stage",exact:true}).getAttribute("href"),path);
    await page.keyboard.press("Escape");
    assert.equal(await link.getAttribute("href"),path);
    if (stage === "screen") await link.getByRole("img").click();
    else await link.press("Enter");
    await page.waitForURL(root+path);
    await page.getByRole("heading",{level:1,name:title,exact:true}).waitFor();
    await page.goBack();
  }
  console.log("PASS all four BFS title links open their menu destination by keyboard or status-icon click");
  const run=page.getByRole("button",{name:"Run Bottom fishing",exact:true});
  const boxes = page.getByRole("checkbox",{name:/^Include .* in next run$/});
  await page.getByRole("checkbox",{name:"Include Bottom Fishing (Upstox) in next run",exact:true}).waitFor();
  assert.equal(await boxes.count(),5);
  for (const checkbox of await boxes.all()) { assert.equal(await checkbox.isChecked(),true); await checkbox.uncheck(); }
  assert.equal(await run.isDisabled(),true);
  await boxes.nth(1).check();
  await run.click();
  await page.getByText(/Queued for immediate analysis/).waitFor();
  assert.equal(await run.isDisabled(),true);
  assert.equal(await page.evaluate(()=>window.submits),1);
  assert.deepEqual(await page.evaluate(()=>window.runStages),["screen"]);
  await page.getByRole("button",{name:"View Final Basket"}).click();
  const basket=page.getByRole("dialog",{name:"Bottom Fishing Final Basket"});
  async function verifyChart(scope) {
    const link = scope.getByRole("link",{name:"NSE:TEST",exact:true});
    assert.equal(await link.getAttribute("href"),"https://www.tradingview.com/chart/?symbol=NSE%3ATEST");
    assert.equal(await link.getAttribute("target"),"_blank");
  }
  await verifyChart(basket);
  assert.equal(await basket.getByRole("columnheader",{name:"Stop ₹"}).count(),1);
  assert.equal(await basket.getByRole("columnheader",{name:"Amount ₹"}).count(),1);
  const place = basket.getByRole("button",{name:"Place Order in Kite"});
  const selected = basket.getByRole("checkbox",{name:"Select NSE:TEST"});
  assert.equal(await selected.isChecked(),true);
  assert.equal(await basket.getByRole("checkbox",{name:"Select NSE:WATCH"}).isDisabled(),true);
  await selected.uncheck();
  assert.equal(await place.isDisabled(),true);
  await selected.check();
  await place.waitFor();
  assert.equal(await place.isEnabled(),true);
  async function checkCalculation(scope, field, symbol, expected) {
    const name = field+" calculation for "+symbol;
    const opener = scope.getByRole("button",{name,exact:true});
    await opener.click();
    const detail = page.getByRole("dialog",{name,exact:true});
    for (const step of expected) await detail.getByText(step,{exact:false}).first().waitFor();
    await page.keyboard.press("Escape");
    await detail.waitFor({state:"hidden"});
    assert.equal(await opener.evaluate(el=>el===document.activeElement),true);
  }
  for (const [field,expected] of Object.entries({
    Score:["Saved total 70.72"],"Buy price":["Observed close = ₹449.75"],
    Breakout:["max(455, 458.95, 457)"],"Max buy":["434.13664"],Amount:["0 shares selected"],
    Stop:["₹71.9"],Target:["₹71.9"],Return:["7.57%"],"Net R/R":["39.56332","32.19288"]
  })) await checkCalculation(basket,field,"NSE:TENNIND",expected);
  const zeroQty = basket.getByRole("textbox",{name:"NSE:TENNIND preview Qty"});
  await zeroQty.focus();
  await page.keyboard.press("Enter");
  await page.getByRole("dialog",{name:"Qty calculation for NSE:TENNIND"}).getByText("Basket preview quantity = 0 shares.").waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await zeroQty.evaluate(el=>el===document.activeElement),true);
  // Native close events are delivered asynchronously. Reopening in the same
  // turn must not let the old close event clear the newly selected row/field.
  await zeroQty.press("Enter");
  await page.getByRole("dialog",{name:"Qty calculation for NSE:TENNIND"}).waitFor();
  await page.evaluate(() => {
    const dialog = document.querySelector('dialog[aria-label="Qty calculation for NSE:TENNIND"]');
    assertForBrowser(dialog instanceof HTMLDialogElement && dialog.open);
    dialog.close();
    const next = document.querySelector('input[aria-label="NSE:WATCH preview Qty"]');
    assertForBrowser(next instanceof HTMLInputElement);
    next.click();
    function assertForBrowser(condition) {if (!condition) throw new Error("Missing calculation fixture");}
  });
  const reopened = page.getByRole("dialog",{name:"Qty calculation for NSE:WATCH"});
  await reopened.getByText("Basket preview quantity = 0 shares.",{exact:true}).waitFor();
  // Wait past the queued event and prove the new selection is still present.
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.equal(await reopened.getByText("Basket preview quantity = 0 shares.",{exact:true}).isVisible(),true);
  await page.keyboard.press("Escape");
  await reopened.waitFor({state:"hidden"});
  const decisionTable=basket.getByRole("table",{name:"Bottom Fishing basket decisions"});
  const priced=decisionTable.getByRole("row").filter({hasText:"NSE:WATCH"});
  const qty=priced.getByRole("textbox",{name:"NSE:WATCH preview Qty"});
  assert.equal(await qty.inputValue(),"0");
  await priced.getByText("₹0.00",{exact:true}).waitFor();
  await priced.getByText("5.99%",{exact:true}).waitFor();
  await priced.getByRole("button",{name:"Increase NSE:WATCH draft Units"}).click();
  await priced.getByText("₹222.00",{exact:true}).waitFor();
  await qty.fill("10");
  await priced.getByText("₹2,220.00",{exact:true}).waitFor();
  assert.equal(await basket.getByLabel("Preview basket amount").innerText(),"₹2,420.00");
  await priced.getByRole("button",{name:"Decrease NSE:WATCH draft Units"}).click();
  assert.equal(await qty.inputValue(),"9");
  await qty.click();
  const qtyDetail = page.getByRole("dialog",{name:"Qty calculation for NSE:WATCH"});
  await qtyDetail.getByText("Edited preview quantity = 9 shares.").waitFor();
  await qtyDetail.getByLabel("Edit preview quantity").fill("7");
  await page.keyboard.press("Escape");
  assert.equal(await qty.inputValue(),"7");
  await checkCalculation(priced,"Amount","NSE:WATCH",["7 × ₹222 = ₹1,554"]);
  await checkCalculation(priced,"Return","NSE:WATCH",["5.99%"]);
  await priced.getByText("Score below 70").waitFor();
  const missing=decisionTable.getByRole("row").filter({hasText:"NSE:MISSING"});
  await missing.getByRole("textbox").fill("1");
  assert.equal(await missing.getByRole("cell").nth(11).innerText(),"—");
  assert.equal(await basket.getByLabel("Preview basket amount").innerText(),"—");
  await basket.getByRole("button",{name:"Reset quantities"}).click();
  assert.equal(await qty.inputValue(),"0");
  assert.equal(await basket.getByLabel("Preview basket amount").innerText(),"₹200.00");
  const tradeQty = basket.getByRole("textbox",{name:"NSE:TEST preview Qty"});
  await tradeQty.fill("3");
  assert.equal(await place.isDisabled(),true);
  await tradeQty.fill("1");
  await page.evaluate(() => {
    window.open = () => ({close() {}});
    HTMLFormElement.prototype.submit = function () {
      window.kiteBaskets = [...(window.kiteBaskets ?? []), {
        url: this.action, orders: JSON.parse(new FormData(this).get("data")),
      }];
    };
  });
  page.once("dialog", dialog => dialog.accept());
  await place.click();
  await basket.getByText("Kite baskets opened.",{exact:false}).waitFor();
  assert.equal(await place.isDisabled(),true);
  assert.deepEqual(await page.evaluate(() => window.kiteBaskets), [{
    url:"https://kite.zerodha.com/connect/basket?api_key=offline-fixture",
    orders:[{variety:"regular",tradingsymbol:"TEST",exchange:"NSE",transaction_type:"BUY",order_type:"LIMIT",
      quantity:1,price:100,product:"CNC",validity:"DAY",readonly:true,tag:"credxbfs"}],
  }]);
  assert.equal(await page.evaluate(()=>window.submits),1);

  await page.keyboard.press("Escape");
  await basket.waitFor({state:"hidden"});
  const titles=["Sync Kite portfolio","Bottom Fishing Screen","Bottom Fishing Scorecard","Bottom Fishing Actionables"];
  for(const title of titles){
    await page.getByRole("button",{name:title+" actions"}).click();
    const labels=await page.getByRole("menuitem").allTextContents();
    const normalized = title===titles[1] || title===titles[2];
    if (!normalized) {
      for(const label of ["Inputs","Saved output","Stock Flow","History","Open stage"])assert.ok(labels.includes(label));
      await page.getByRole("menuitem",{name:"Saved output",exact:true}).click();
      await verifyChart(page.getByRole("dialog",{name:title+" · Saved output"}));
      await page.keyboard.press("Escape");
      continue;
    }
    assert.deepEqual(labels,["Open Stage","Inputs","Data Coverage",title===titles[1]?"Rules & Filters":"Scoring & Weights",
      "Results","Stock Flow","Run Details","History","Run This Stage"]);
    await page.getByRole("menuitem",{name:"Results",exact:true}).click();
    await page.getByRole("heading",{level:1,name:title,exact:true}).waitFor();
    await verifyChart(page);
    if (title === titles[2]) {
      const scoreButton = page.getByRole("button",{name:"Score calculation for NSE:TEST"});
      await scoreButton.click();
      await page.keyboard.press("Escape");
      assert.equal(await page.getByRole("dialog").count(),0);
      assert.equal(await scoreButton.evaluate(button=>button===document.activeElement),true);
    }
    await page.goBack();
  }
  await page.getByRole("button",{name:"Bottom Fishing Screen actions"}).click();
  await page.getByRole("menuitem",{name:"Inputs",exact:true}).click();
  assert.equal(await page.getByRole("textbox",{name:"Query",exact:true}).inputValue(),"Current price > 10");
  await page.goBack();
  const menu=page.getByRole("button",{name:"Bottom Fishing Scorecard actions"});
  await menu.click(); await page.getByRole("menuitem",{name:"Scoring & Weights",exact:true}).click();
  await page.getByRole("spinbutton",{name:"Support bounce"}).waitFor();
  await page.goBack();
  await menu.click(); await page.getByRole("menuitem",{name:"Inputs",exact:true}).click();
  const input=page.getByRole("checkbox",{name:/Run #45/});
  assert.equal(await input.isChecked(),true);
  await input.uncheck();
  await page.getByRole("button",{name:"Save inputs",exact:true}).click();
  await page.getByText("Scorecard inputs saved.").waitFor();
  await page.goBack();
  await menu.click(); await page.getByRole("menuitem",{name:"Stock Flow"}).click();
  await page.getByText("Waiting for fresh breakout").waitFor();
  await page.goBack();
  await menu.click(); await page.getByRole("menuitem",{name:"History",exact:true}).click();
  await page.getByRole("link",{name:"Scorecard attempts",exact:true}).click();
  await page.getByRole("link",{name:/#45/}).click();
  await page.getByRole("heading",{name:"Saved run #45"}).waitFor();
  assert.equal(await page.getByRole("button",{name:"Score calculation for NSE:TEST"}).innerText(),"82.00");
  await verifyChart(page);
  await page.goto(root+"/console/zerodha/bottom-fishing/screen?record=46");
  await page.getByRole("heading",{name:"Saved query matches",exact:true}).waitFor();
  assert.equal(await page.getByRole("heading",{name:"Live query matches",exact:true}).count(),0);
  await page.goto(root+"/console/zerodha/bottom-fishing/actionables?record=45");
  for (const [field,expected] of Object.entries({
    Price:["Observed close = ₹449.75"],Breakout:["max(455, 458.95, 457) + 0.05 = ₹459"],
    "Max buy":["434.13664","₹0.05 tick"],Qty:["Closing score only","No strategy quantity was assigned"],
    Amount:["No strategy quantity was assigned"],Stop:["419.1 − 0.10 × ₹71.9"],Target:["491 − 0.10 × ₹71.9"],
    "Net R/R":["32.19288","39.56332"], Decision:["Closing score only"]
  })) await checkCalculation(page,field,"NSE:TENNIND",expected);
  await checkCalculation(page,"Qty","NSE:TEST",["Strategy quantity = 2","did not save"]);
  await checkCalculation(page,"Price","NSE:MISSING",["Missing current closed candle"]);
  console.log("PASS individual calculations, archived inputs, missing data, draft edits and focus restoration");
  for(const stage of ["screen","score","actionables"]){
    await page.goto(root+"/console/zerodha/bottom-fishing/"+stage+"?view=stock-flow");
    await verifyChart(page);
  }
  await page.goto(root+"/console/zerodha/bottom-fishing/screen?view=inputs");
  const query=page.getByRole("textbox",{name:"Query",exact:true});
  assert.equal(await query.inputValue(),"Current price > 10");
  assert.equal(await page.getByRole("link",{name:"Inputs",exact:true}).getAttribute("aria-current"),"page");
  await query.fill("Current price < 100\nAND MACD > MACD Previous Day");
  await page.getByRole("checkbox",{name:/Only companies with/}).check();
  await page.getByRole("button",{name:"Save query",exact:true}).click();
  await page.getByText("Query applied to the cloud screen.",{exact:true}).waitFor();
  await page.getByRole("button",{name:"View live results",exact:true}).click();
  await page.getByText("Live query matches",{exact:true}).waitFor();
  await verifyChart(page);
  await page.getByRole("cell",{name:"12,345",exact:true}).waitFor();
  await page.getByRole("combobox",{name:"Minimum discovery filters to pass"}).selectOption("3");
  await page.getByText("✓ Qualified (3/5)").waitFor();
  assert.equal(await page.evaluate(()=>window.savedRules.minimum),3);
  await page.getByText("Import closing Screener results",{exact:true}).click();
  await page.getByLabel("Trading date of export").fill("2026-11-26");
  await page.getByLabel("Result count shown by Screener").fill("1");
  await page.getByLabel("Query used for the export").fill("Current price > 10");
  await page.getByLabel("Full closing CSV (NSE Code and Name)").fill("NSE Code,Name\nTEST,Test");
  await page.getByRole("button",{name:"Import closing results"}).click();
  await page.getByText("Saved 1 source results.",{exact:false}).waitFor();
  const closingExport = await page.evaluate(()=>window.closingExport);
  assert.equal(closingExport.session,"2026-11-26");
  assert.equal(closingExport.latest,false);
  assert.equal(closingExport.total,1);
  await page.getByRole("link",{name:"Edit Columns"}).click();
  await page.getByRole("button",{name:"Price",exact:true}).click();
  await page.getByRole("checkbox",{name:"Volume",exact:true}).check();
  await page.getByRole("button",{name:"Remove Sales"}).click();
  await page.getByRole("button",{name:"Save columns"}).click();
  await page.getByRole("cell",{name:"56,789",exact:true}).waitFor();
  await page.getByRole("link",{name:"Inputs",exact:true}).click();
  await page.getByRole("spinbutton",{name:"Liquidity value 1",exact:true}).fill("5000000");
  await page.getByRole("button",{name:"Save query",exact:true}).click();
  assert.equal(await page.evaluate(()=>window.savedRules.formulas.liquidity),"Median turnover >= 5000000");
  console.log("PASS actual selected column value, saved column order, threshold requalification and numeric formula edit");
  await page.goto(root+"?empty-cloud");
  const scoreTile=page.getByRole("article").filter({hasText:"Bottom Fishing Scorecard"});
  await scoreTile.getByRole("img",{name:"completed",exact:true}).waitFor();
  assert.equal(await scoreTile.getByText("Stocks Scored",{exact:true}).locator("..").locator("dd").innerText(),"0");
  await scoreTile.getByRole("button",{name:"Bottom Fishing Scorecard actions"}).click();
  const emptyResult = await page.getByRole("menuitem",{name:"Results",exact:true}).getAttribute("href");
  await page.goto(root+emptyResult+"&empty-cloud");
  await page.getByText("Scorecard ran. No eligible listings among the confirmed results.").waitFor();
  await page.goto(root+"/console/zerodha/bottom-fishing/score");
  await page.getByRole("button",{name:"Score calculation for NSE:TEST"}).click();
  const calculation=page.getByRole("dialog",{name:"Score calculation for NSE:TEST"});
  await calculation.getByText("Reporting basis · standalone · Quarter Sep 2026").waitFor();
  assert.equal(await calculation.getByRole("link",{name:"Financial statement source"}).getAttribute("href"),"https://www.screener.in/company/TEST/consolidated/");
  await calculation.getByText("20 + 15 + 15 + 0 + 12 + 9 + 0 + 8 ≈ 79.00 / 100").waitFor();
  await page.keyboard.press("Escape");
  await calculation.waitFor({state:"hidden"});
  console.log("PASS cloud scorecard on the board and stage page, including zero candidates after a failed manual review");
  console.log("PASS editable Stage 2 Inputs, checkbox, versioned save and live results");
  console.log("PASS immediate analysis request, review basket, four stage menus, settings, saved outputs, stock flow and frozen scorecard history");
} finally {
  await browser?.close();
  server.close();
}
