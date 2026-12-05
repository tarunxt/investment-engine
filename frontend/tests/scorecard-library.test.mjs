import assert from "node:assert/strict";
import {createServer} from "node:http";
import {existsSync, readFileSync} from "node:fs";
import {build, transform} from "esbuild";
import {chromium} from "playwright";

const frontend = new URL("../",import.meta.url).pathname;
const routePath = frontend+"app/console/zerodha/scorecards/library/[[...path]]/page.tsx";
const route = await transform(readFileSync(routePath,"utf8"), {loader:"tsx",format:"cjs",jsxFactory:"element"});
const routeModule = {exports:{}};
const routeImports = {
  "next/navigation": {notFound:()=>{throw new Error("404");}},
  "@/components/scorecards/ScorecardLibrary": {ScorecardLibrary:()=>null},
};
new Function("require","module","element",route.code)(name=>routeImports[name],routeModule,(_,props)=>props);
const openRoute = (path, query = {}) => routeModule.exports.default({params:Promise.resolve({path}),searchParams:Promise.resolve(query)});
assert.equal((await openRoute(["csv-scorecard"])).screen,"csv-scorecard");
assert.equal((await openRoute(["technical"])).screen,"technical");
assert.equal((await openRoute(["csv-scorecard"],{tab:"output",attempt:"71"})).attempt,71);
await assert.rejects(openRoute(["unknown-scorecard"]),/404/);

const mocks = {
   "next/link": 'import React from "react"; export default function Link({onNavigate,prefetch,scroll,onClick,...props}){return <a {...props} onClick={event=>{onClick?.(event);onNavigate?.(event);}}/>;}',
  "next/navigation": 'export const useRouter=()=>({replace:path=>location.assign(path),push:path=>location.assign(path)});',
  "@/hooks/useAuth": 'export const useAuth=()=>({user:{id:7,full_name:"Tarun Singh"}});',
  "@/services/api": `export class APIError extends Error {};
  const rsi = {label:"RSI setup",share:1,expression:"100 × max(0, min(1, (RSI − 20) ÷ 15, (65 − RSI) ÷ 20))",
    keys:["rsi"],bounds:null,unit:"number",rule:"Scores 100 from 35 to 45."};
  const fields = {rsi:{label:"RSI (14)",unit:"number"}};
  const factor = {id:"rsi",label:"RSI setup",score:100,weight:10,contribution:10};
  const csvMethod = {id:"csv-scorecard",name:"CSV Scorecard",inputs:"Frozen CSV",summary:"CSV factor scores",
    prompt:"Scoring rules",columns:["Listing","Score /100","RSI setup"],calculated_columns:{"Score /100":"total","RSI setup":"rsi"}};
  export const apiService={
    get:async path=> path.includes("/csv-calculation?") ? {listing:"NSE:OGTEST",company:"CSV Test",attempt_id:169,
      score:10,unrounded_score:10,currency:"INR",input_source:"Current Portfolio",data_as_of:"2026-12-04T10:00:00Z",
      factors:[path.includes("factor=rsi")?{...factor,components:[{...rsi,value:42,score:100,decision:null}]}:factor],
      inputs:{rsi:{...fields.rsi,value:42}}}
      : path.endsWith("/csv-scorecard/weights") ? {version:0,weights:{rsi:100},defaults:{rsi:100},factors:[{id:"rsi",label:"RSI setup"}],
        calculation:{fields,factors:{rsi:[rsi]}}}
      : path.endsWith("/methodology/csv-scorecard") ? csvMethod
      : path.endsWith("/attempts/169") ? {id:169,status:"completed",card:"csv-scorecard",
        rows:[{listing:"NSE:OGTEST",score:10,output:{Listing:"NSE:OGTEST","Score /100":10,"RSI setup":100}}]}
      : path.endsWith("/card-history/csv-scorecard") ? [{id:169,revision_id:null,sequence:298,status:"completed"}]
      : path.includes("/card-history/") ? [] : path.includes("/indmoney_us/") ? (
      path.endsWith("/methodology/bottom") ? {id:"bottom",name:"Bottom Fishing Scorecard",inputs:"Completed SPY sessions",summary:"US reversal setup",prompt:"Use verified US candles.",columns:["Listing","Score /100"]} :
      path.endsWith("/attempts/71") ? {id:71,card:"bottom",status:"partial",input_count:2,rows:[
        {listing:"NASDAQ:TEST",score:85,output:{Listing:"NASDAQ:TEST","Score /100":85}},
        {listing:"NASDAQ:INCOMPLETE",score:null,setup_state:"missing",output:{Reason:"Missing SPY-aligned candles"}}]} :
      path.endsWith("/board") ? JSON.parse(sessionStorage.usBoard) : {latest:{}}) :
      path.endsWith("/methodology/bottom") ? {prompt:"Saved factor methodology"} :
      path.endsWith("/attempts/71") ? {id:71,card:"bottom",status:"partial",input_count:4,rows:[
        {listing:"NSE:OGTEST",score:72,setup_state:"scored",output:{Reason:"OG saved row"}},
        {listing:"NSE:ZERO",name:"=Imported",score:0,setup_state:"scored",output:{Reason:"Zero total is measured"}},
        {listing:"NSE:NONE",score:null,setup_state:"no_setup",output:{Reason:"No qualifying support setup"}},
        {listing:"NSE:WAIT",score:null,setup_state:"pending",output:{Reason:"Waiting for candles"}},
      ],native_output:{mode:"OG Strategy",state:{rows:[{symbol:"NSE:OGTEST",score:72,reason:"OG saved row"}]}}} :
      path.includes("/screeners/inputs/") ? {version:0,groups:[]} :
      path.endsWith("/board?sequence=272") ? {latest:{}} : path.endsWith("/board") ? JSON.parse(sessionStorage.board) : {id:"technical",name:"Technical",summary:"Price evidence",inputs:"OHLCV",prompt:"Assess the price",columns:["Listing","Score /100"]},
    getProviders:async()=>[{configured:true,name:"fixture",models:["offline"]}],
    post:async (path,change)=>{const us=path.includes("/indmoney_us/"), key=us?"usBoard":"board";
      const b=JSON.parse(sessionStorage[key]);b.weights=change.add?{...b.weights,[change.add]:us?10:0}:change.weights;b.version++;
      if(change.add)b.enabled.push(change.add);if(change.definition)b.custom.push(change.definition);
      if(change.remove)b.enabled=b.enabled.filter(id=>id!==change.remove);
      if(change.investor_profile)b.investor_profile=change.investor_profile;
      sessionStorage[key]=JSON.stringify(b);return path.endsWith("/refresh")?{board:b,final:change.settings_only?null:{id:9,sequence:42}}:b;}
  };`,
};
const bundle=await build({absWorkingDir:frontend,stdin:{contents:`
  import React from "react";import {createRoot} from "react-dom/client";
  import {WorkflowScorePlot} from "@/components/WorkflowScoreHistory";
  import {WeightDialog} from "@/components/scorecards/WeightDialog";
  import {SavedBasketScore} from "@/components/scorecards/SavedBasketScore";
  import {CustomBoardTiles} from "@/components/scorecards/CustomBoardTiles";
  import {WorkflowStageLedger} from "@/components/shared/WorkflowStageLedger";
  import {WorkflowStageTile} from "@/components/shared/WorkflowStageTile";
  import {apiService} from "@/services/api";
  import {BottomAttemptPage} from "@/components/scorecards/bottomFishing/BottomAttemptPage";
  import {ScorecardLibrary} from "@/components/scorecards/ScorecardLibrary";
  import {setWorkflowOwner} from "@/lib/workflowOwnerLifetime";
  setWorkflowOwner(7);
  const catalog=["rebalance","technical","threats","pairwise"].map(id=>({id,name:id[0].toUpperCase()+id.slice(1),summary:"Research methodology"}));
  sessionStorage.board??=JSON.stringify({catalog,version:1,enabled:["technical"],weights:{technical:100},custom:[]});
  const screen=location.pathname.split("scorecards/library")[1]?.slice(1)||"explore";
  if (screen==="csv-scorecard") {
    const board = JSON.parse(sessionStorage.board);
    board.enabled = [...new Set([...board.enabled,"csv-scorecard"])];
    sessionStorage.board = JSON.stringify(board);
  }
  function ScoreBasket(){
    const [open,setOpen]=React.useState(false), [ready,setReady]=React.useState(false);
    const [board,setBoard]=React.useState({catalog,enabled:["rebalance","technical","threats","pairwise","bottom"],weights:{rebalance:30,technical:20,threats:10,pairwise:25,bottom:15},version:1,custom:[]}), [finalId,setId]=React.useState(1);
    const [saved,setSaved]=React.useState({rebalance:75.72727,technical:22.27273,threats:1,pairwise:1,bottom:0});
    const scores={rebalance:29.48718,technical:50,threats:null,pairwise:37.5,bottom:null};
    const available_weight=saved.rebalance+saved.technical+saved.pairwise;
    const final=(scores.rebalance*saved.rebalance+scores.technical*saved.technical+scores.pairwise*saved.pairwise)/available_weight;
    const row={listing:"NSE:TEST",scores,final,status:"Provisional",available_weight};
    return <><SavedBasketScore row={row} onOpen={()=>setOpen(true)}/>{open && <WeightDialog board={board} row={row}
      weights={saved} onCancel={()=>setOpen(false)} basketState={{finalId,ready,error:!ready?"Basket history unavailable":undefined}}
      retryBasket={()=>setReady(true)} onSave={async(weights)=>{
        await new Promise(resolve=>window.addEventListener("finish-test-save",resolve,{once:true}));
        if(window.failSave) throw Error("Unable to save this workflow.");
        setBoard({...board,weights,version:2});setSaved(weights);setId(2);
        return {message:"Final scores and basket updated.",finalId:2,version:2};}}/>}</>;
  }
  const capture={symbol:"HAL",exchange:"NSE",score:75,covered_at:"2026-11-29T06:30:02Z",sequence:42,
    calculation:{kind:"weighted",divisor:100,terms:[{name:"technical",score:75,weight:100}]}};
  const bottomBoard={catalog:[{id:"bottom",name:"Bottom Fishing Scorecard"}],enabled:["bottom"],weights:{bottom:5},custom:[],
    latest:{bottom:{id:71,sequence:271,status:"partial",duration_seconds:19}}};
  const us=location.pathname.includes("/indmoney-us/");
  sessionStorage.usBoard??=JSON.stringify({version:0,enabled:["technical"],weights:{technical:100},custom:[],
    investor_profile:"Moderately aggressive / 3–6 months",
    investor_presets:{"Moderately aggressive / 3–6 months":{technical:100},"Lower aggressive / 3–6 months":{technical:100}},
    catalog:[...catalog,...bottomBoard.catalog]});
  function BottomTile(){
    const [sequence,setSequence]=React.useState(272);
    const [status,setStatus]=React.useState({});
    const board={...bottomBoard,enabled:[...catalog.map(card=>card.id),"bottom","research"],
      custom:[{id:"research",name:"Custom research",summary:"Model-based research"}]};
    return <>
      <WorkflowStageLedger board enabled market={us?"indmoneyUs":"zerodha"} scorecardBoard={board} historyHref="/" onStockFlowClick={()=>{}}
        renderScorecards={tiles=><CustomBoardTiles board={board} client={apiService} status={status} sequence={sequence}
          market={us?"indmoney_us":"india"} active={sequence===272} selected={()=>true}>
          {tiles}
        </CustomBoardTiles>}>
        {catalog.map(({id})=><WorkflowStageTile key={id} stage={id} info={{state:"idle"}} now={0}/>)}
      </WorkflowStageLedger>
      <button onClick={()=>setStatus({bottom:"Running"})}>Start scoring</button>
      <button onClick={()=>setStatus({bottom:"completed · 8 listings scored"})}>Finish scoring</button>
      <button onClick={()=>{setStatus({});setSequence(271);}}>Open saved run</button>
    </>;
  }
  const attemptPath = location.pathname.split("/bottom-fishing/attempts/")[1];
  const section = new URLSearchParams(location.search).get("tab") ?? undefined;
  createRoot(document.getElementById("root")).render(attemptPath ? <BottomAttemptPage market={us?"indmoney_us":"india"} attempt={Number(attemptPath)} section={section}/> : screen==="test-bottom"?<BottomTile/>:screen==="test-chart"?<WorkflowScorePlot data={{start:"2026-11-27",end:"2026-11-29",scores:[capture,{...capture,sequence:43}],purchases:[{date:"2026-11-28",listing:"NSE:HAL",quantity:3,price:100,amount:300,captured_at:"2026-11-28T10:00:00Z"}]}}/>:screen==="test-basket"?<ScoreBasket/>:<ScorecardLibrary screen={screen} market={us?"indmoney_us":"india"} section={new URLSearchParams(location.search).get("tab")??undefined}/>);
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
  const root="http://127.0.0.1:"+server.address().port+"/console/zerodha/scorecards/library";
  const assertScorecardGroups = async () => {
    const scorecards=page.getByRole("heading",{name:"3 · Scorecards"});
    await scorecards.waitFor();
    const lane=scorecards.locator("..");
    assert.deepEqual(await lane.locator(":scope > section > h4").allTextContents(),["AI based Scorecards","Rule Based Scorecards"]);
    const ai=lane.getByRole("region",{name:"AI based Scorecards"});
    const rules=lane.getByRole("region",{name:"Rule Based Scorecards"});
    for (const name of ["Rebalance","Technical Scan","Threats","Pairwise","Custom research"]) {
      await ai.getByRole("button",{name:name+" actions",exact:true}).waitFor();
    }
    assert.equal(await rules.getByRole("article").count(),1);
    await rules.getByRole("link",{name:"Bottom Fishing Scorecard"}).waitFor();
  };
  await page.goto(root + "/test-bottom");
  await assertScorecardGroups();
  const scorePath = "/console/zerodha/scorecards/library/bottom?tab=output";
  const title = page.getByRole("link", {name:/Bottom Fishing Scorecard/});
  await title.waitFor();
  assert.equal(await title.getAttribute("href"), scorePath);
  const tile = page.locator("article").filter({has:title});
  await tile.getByRole("img",{name:"queued"}).waitFor();
  assert.deepEqual(await tile.locator("dt").allTextContents(),["Last Scoring","LLMs Used","Stocks Scored","Score Quality","Duration"]);
  await page.getByRole("button",{name:"Start scoring"}).click();
  await tile.getByText("(Running)").waitFor();
  await page.getByRole("button",{name:"Finish scoring"}).click();
  await tile.getByRole("img",{name:"completed"}).waitFor();
  await page.getByRole("button",{name:"Open saved run"}).click();
  await tile.getByText("00:00:19",{exact:true}).waitFor();
  assert.equal(await tile.getByText("Listings assessed").count(),0);
  await tile.getByRole("button",{name:"Expand Bottom Fishing Scorecard details"}).click();
  await tile.getByText("Listings assessed").waitFor();
  await tile.getByRole("button",{name:"Collapse Bottom Fishing Scorecard details"}).click();
  assert.equal(await tile.getByText("Listings assessed").count(),0);
  assert.equal(await page.getByText("Saved output · workflow #271").count(), 0);
  const menu = page.getByRole("button", {name:"Bottom Fishing Scorecard actions"});
  const attemptPath = "/console/zerodha/bottom-fishing/attempts/71";
  assert.equal(await title.getAttribute("href"), attemptPath + "?tab=output");
  const tabs = [["Inputs","inputs"],["Data Coverage","coverage"],["Scoring & Weights","scoring"],
    ["Results","output"],["Stock Flow","flow"],["Run Details","duration"],["History","history"]];
  await menu.click();
  assert.deepEqual(await page.getByRole("menuitem").allTextContents(),["Open Stage",...tabs.map(([label])=>label),"Run This Stage"]);
  for(const [label,tab] of tabs) {
    assert.equal(await page.getByRole("menuitem",{name:label,exact:true}).getAttribute("href"),attemptPath+"?tab="+tab);
  }
  assert.equal(await page.getByRole("menuitem",{name:"Run This Stage",exact:true}).getAttribute("href"),attemptPath+"?tab=duration#run-stage");
  await page.getByRole("menuitem",{name:"Results",exact:true}).click();
  await page.getByText("4/4 listings returned", {exact:false}).waitFor();
  const attemptTabs = page.getByRole("navigation",{name:"Scorecard sections"});
  assert.deepEqual(await attemptTabs.getByRole("link").allTextContents(),tabs.map(([label])=>label));
  await page.getByRole("button",{name:"Score calculation for NSE:OGTEST"}).click();
  const breakdown = page.getByRole("dialog",{name:"Score calculation for NSE:OGTEST"});
  await breakdown.getByText("Factor formula").waitFor();
  await breakdown.getByRole("button",{name:"Close",exact:true}).click();
  await page.getByRole("button",{name:"Score /100",exact:true}).click();
  const listings=page.locator("tbody tr td:first-child");
  assert.deepEqual(await listings.allTextContents(),["NSE:ZERO","NSE:OGTEST","NSE:NONE","NSE:WAIT"]);
  await page.getByRole("combobox",{name:"Outcome"}).selectOption("no_setup");
  assert.deepEqual(await listings.allTextContents(),["NSE:NONE"]);
  const download=page.waitForEvent("download");
  await page.getByRole("button",{name:"Export CSV"}).click();
  const csv=readFileSync(await (await download).path(),"utf8");
  for(const listing of ["NSE:ZERO","NSE:OGTEST","NSE:NONE","NSE:WAIT"]) assert.ok(csv.includes(listing));
  assert.ok(csv.includes("'=Imported"));
  await attemptTabs.getByRole("link",{name:"Data Coverage"}).click();
  await page.getByRole("heading",{name:"Data Coverage"}).waitFor();
  await page.goto(root+"/test-bottom");
  await page.getByRole("button",{name:"Open saved run"}).click();
  await menu.click();
  await page.getByRole("menuitem",{name:"Open Stage",exact:true}).click();
  await page.waitForURL("**/attempts/71?tab=coverage");
  await page.goto(root);
  await page.getByRole("heading",{name:"Explore Scorecards"}).waitFor();
  assert.equal(await page.locator("article").count(),4);
  const add=page.locator("article").filter({has:page.getByRole("link",{name:"Threats",exact:true})}).getByRole("button",{name:"Add Scorecard"});
  await add.click();
  const addedDialog=page.getByRole("dialog",{name:"Edit weights"});
  await addedDialog.getByRole("region",{name:"Strategy Risk & Horizon",exact:true}).waitFor();
  await addedDialog.getByText("Threats",{exact:true}).waitFor();
  await addedDialog.getByRole("button",{name:"Done"}).click();
  await page.reload();
  await page.getByRole("heading",{name:"Explore Scorecards"}).waitFor();
  assert.equal(await page.getByText("Scorecard added",{exact:true}).count(),2);
  await page.getByRole("button",{name:"Edit weights"}).click();
  assert.equal(await page.getByRole("button",{name:"Refresh scores and basket"}).count(),0);
  await page.getByRole("button",{name:"Edit individual strategy weights"}).click();
  await page.getByRole("spinbutton",{name:"Technical"}).fill("85");
  await page.getByRole("spinbutton",{name:"Threats"}).fill("15");
  await page.getByRole("button",{name:"Refresh scores and basket"}).click();
  await page.getByRole("status").filter({hasText:"Final scores and place-order basket updated for workflow #42."}).waitFor();
  await page.getByRole("button",{name:"Done"}).click();
  await page.getByRole("link",{name:"Technical",exact:true}).click();
  await page.getByRole("heading",{name:"Inputs"}).waitFor();
  const sections = page.getByRole("navigation",{name:"Scorecard sections"});
  assert.deepEqual(await sections.getByRole("link").allTextContents(), [
    "Inputs", "Data Coverage", "Models", "Prompt", "Scoring & Weights", "Results", "Stock Flow", "Run Details", "History",
  ]);
  await sections.getByRole("link",{name:"Prompt",exact:true}).click();
  await page.getByRole("heading",{name:"Prompt template"}).waitFor();
  await sections.getByRole("link",{name:"Results",exact:true}).click();
  await page.getByText("Output columns include Listing, Score /100.").waitFor();
  await page.getByRole("link",{name:"Create New Scorecard"}).click();
  await page.getByLabel("Name",{exact:true}).fill("Liquidity check");
  await page.getByLabel("Model",{exact:true}).selectOption("0");
  await page.getByLabel("Short description").fill("Assess liquidity.");
  await page.getByLabel("How should").fill("Use the frozen listing and price.");
  await page.getByLabel("Prompt",{exact:true}).fill("Give a liquidity score using available evidence.");
  await page.getByRole("button",{name:"Add Scorecard"}).click();
  await addedDialog.getByText("Liquidity check",{exact:true}).waitFor();
  await addedDialog.getByRole("button",{name:"Done"}).click();
  await page.goto(root+"/test-basket");
  await page.getByRole("button",{name:/100$/}).click();
  const popup=page.getByRole("dialog",{name:"Current Workflow final score"});
  const refresh=popup.getByRole("button",{name:"Refresh scores and basket"});
  const formula=popup.getByLabel("Last refreshed calculation");
  const original=await formula.innerText();
  const effective=name=>popup.getByRole("row").filter({has:page.getByRole("rowheader",{name,exact:true})}).getByRole("cell").last();
  assert.equal(await effective("Rebalance").innerText(),"40%");
  assert.equal(await refresh.isVisible(),true); // Settings already differ from the saved calculation.
  await popup.getByRole("button",{name:"Increase Rebalance weight"}).click();
  assert.equal(await effective("Rebalance").innerText(),"40.78947%");
  assert.equal(await effective("Technical").innerText(),"26.31579%");
  assert.equal(await effective("Threats").innerText(),"Excluded");
  assert.equal(await formula.innerText(),original);
  await refresh.click();
  await popup.getByRole("alert").filter({hasText:"Remove 1 percentage point to reach 100%"}).waitFor();
  await popup.getByRole("spinbutton",{name:"Technical"}).fill("19");
  await page.evaluate(()=>{window.failSave=true;});
  await refresh.click();
  await popup.getByRole("status").filter({hasText:"Recalculating workflow scores"}).waitFor();
  assert.equal(await formula.innerText(),original);
  await page.evaluate(()=>window.dispatchEvent(new Event("finish-test-save")));
  await popup.getByRole("alert").filter({hasText:"Unable to save this workflow."}).waitFor();
  assert.equal(await formula.innerText(),original);
  await page.evaluate(()=>{window.failSave=false;});
  await refresh.click();
  await popup.getByRole("status").filter({hasText:"Recalculating workflow scores"}).waitFor();
  await page.evaluate(()=>window.dispatchEvent(new Event("finish-test-save")));
  await formula.filter({hasText:"÷ 75"}).waitFor();
  await popup.getByRole("alert").filter({hasText:"Basket history unavailable"}).waitFor();
  assert.equal(await popup.getByText("Final scores and basket updated.",{exact:true}).count(),0);
  await popup.getByRole("button",{name:"Retry basket refresh"}).click();
  await popup.getByRole("status").filter({hasText:"Final scores and basket updated."}).waitFor();
  await popup.getByRole("button",{name:"Done"}).click();
  await page.getByRole("button",{name:((29.48718*31+50*19+37.5*25)/75).toFixed(2)+" / 100"}).waitFor();
  await page.goto(root+"/test-chart");
  const point=page.getByRole("button",{name:/Workflow 42/});
  await point.hover();
  const mini=page.getByLabel("Saved score calculation");
  await mini.getByText(/12:00:02 IST/).first().waitFor();
  assert.equal(await mini.getByText("technical",{exact:true}).count(),2);
  await mini.getByText(/75 × 100/).first().waitFor();
  await point.click();
  await page.mouse.move(0,0);
  assert.equal(await mini.isVisible(),true);
  await page.mouse.click(1,1);
  assert.equal(await mini.count(),0);
  const star=page.getByRole("button",{name:"Delivery purchases on 2026-11-28"});
  await star.hover();
  const purchase=page.getByLabel("Delivery purchase details");
  await purchase.getByText(/Gross purchase amount ₹300/).waitFor();
  await star.click();
  await page.mouse.click(1,1);
  assert.equal(await purchase.count(),0);
  assert.equal(await mini.count(),0);
  const usRoot=root.replace("/zerodha/", "/indmoney-us/");
  await page.goto(usRoot);
  const usCard=page.locator("article").filter({has:page.getByRole("link",{name:"Bottom Fishing Scorecard"})});
  await usCard.getByRole("button",{name:"Add Scorecard"}).click();
  await page.getByRole("dialog",{name:"Edit weights"}).getByRole("button",{name:"Done"}).click();
  await usCard.getByText("10% weight").waitFor();
  await usCard.getByRole("link").click();
  await page.getByText("Completed SPY sessions").waitFor();
  await sections.getByRole("link",{name:"Scoring & Weights",exact:true}).click();
  await page.getByRole("heading",{name:"Scoring & Weights",exact:true}).waitFor();
  await page.goto(usRoot + "/test-bottom");
  await assertScorecardGroups();
  await page.getByRole("button",{name:"Expand Bottom Fishing Scorecard details"}).click();
  const profileButton=page.getByRole("region",{name:"Rule Based Scorecards"}).getByRole("button",{name:"Strategy Risk & Horizon",exact:true});
  await profileButton.click();
  const profile=page.getByRole("dialog",{name:"Strategy Risk & Horizon",exact:true});
  const lower=profile.getByRole("button",{name:"Lower aggressive",exact:true});
  await lower.click();
  await profile.getByRole("button",{name:"Lower aggressive",pressed:true}).waitFor();
  await profile.getByRole("button",{name:"Done"}).click();
  await profileButton.click();
  await profile.getByRole("button",{name:"Lower aggressive",pressed:true}).waitFor();
  await profile.getByRole("button",{name:"Done"}).click();
  await page.getByRole("button",{name:"Open saved run"}).click();
  await page.getByRole("button",{name:"Bottom Fishing Scorecard actions"}).click();
  await page.getByRole("menuitem",{name:"Results",exact:true}).click();
  const usOutput=page.locator("body");
  await usOutput.getByRole("columnheader",{name:"Score /100"}).waitFor();
  const usScore=usOutput.getByRole("button",{name:"Score calculation for NASDAQ:TEST",exact:true});
  await usScore.waitFor();
  assert.equal(await usScore.innerText(),"85.00");
  await usOutput.getByText("Missing SPY-aligned candles",{exact:true}).waitFor();
  await page.goto(root + "/csv-scorecard?tab=scoring");
  const factorName = page.getByRole("button",{name:"RSI setup",exact:true});
  await factorName.click();
  let calculation = page.getByRole("dialog",{name:"Calculation of the factor score"});
  await calculation.getByText("Scores 100 from 35 to 45.").waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await factorName.evaluate(button => button === document.activeElement), true);
  await page.getByRole("link",{name:"Results",exact:true}).click();
  await page.getByRole("button",{name:"Calculate RSI setup for NSE:OGTEST",exact:true}).click();
  calculation = page.getByRole("dialog",{name:"Calculation of the factor score"});
  await calculation.getByText("42",{exact:true}).waitFor();
  await calculation.getByText(/10% weight this factor contributes 10 points/).waitFor();
  await calculation.getByRole("button",{name:"Done"}).click();
  await page.getByRole("button",{name:"Calculate Score /100 for NSE:OGTEST",exact:true}).click();
  calculation = page.getByRole("dialog",{name:"Calculation of the CSV score"});
  await calculation.getByRole("columnheader",{name:"Saved weight"}).waitFor();
  await calculation.getByText("Total 10 → 10.00 / 100",{exact:true}).waitFor();
  for (const market of ["zerodha","indmoney-us"]) {
    await page.goto(root.replace("/zerodha/","/"+market+"/"));
    const technical = page.getByRole("article").filter({has:page.getByRole("link",{name:"Technical",exact:true})});
    await technical.getByRole("button",{name:"Technical actions"}).click();
    const menu = page.getByRole("menu");
    assert.deepEqual(await menu.getByRole("menuitem").allTextContents(),["Open stage","Remove"]);
    assert.match(await menu.getByRole("menuitem",{name:"Remove",exact:true}).getAttribute("class"),/text-red-/);
    if (market==="zerodha") await menu.getByRole("menuitem",{name:"Remove",exact:true}).click();
    else {
      await page.keyboard.press("Escape");
      await technical.getByRole("button",{name:"Remove Technical from strategy"}).click();
    }
    await technical.getByRole("button",{name:"Add Scorecard"}).waitFor();
    await page.reload();
    await technical.getByRole("button",{name:"Add Scorecard"}).waitFor();
  }
  console.log("PASS Explore, methodology, create, account weights, cancellation, total validation and reload.");
} finally {
  await browser?.close();
  server.close();
}
