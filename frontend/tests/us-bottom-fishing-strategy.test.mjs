import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { build } from "esbuild";
import { chromium } from "playwright";

const frontend = new URL("../", import.meta.url).pathname;
const mocks = {
  "next/link": 'import React from "react"; export default function Link(props){return <a {...props}/>;}',
  "next/navigation": 'export const useRouter=()=>({push:path=>location.assign(path)});',
  "@/hooks/useAuth": 'import {createContext} from "react"; export const AuthContext = createContext(undefined); export const useAuth=()=>({user:{id:7}});',
  "@/services/api": `
    const as_of="2026-11-25T16:00:00-05:00";
    const portfolio={id:9,holdings_count:5,captured_at:"2026-11-25T18:00:00Z"};
    const screen={id:12,sequence:88,status:"partial",matches:2,unknown:1,stale:false,as_of};
    const stale={...screen,id:13,stale:true};
    const held={...screen,id:14,review_only:true,matches:1,unknown:2};
    const verified={...screen,id:15,status:"completed",matches:0,unknown:0};
    const screenRows=[{exchange:"NASDAQ",symbol:"ONE",name:"One",close:20},{exchange:"NASDAQ",symbol:"TWO",name:"Two",close:55}];
    const closeReport={
      rows:screenRows.slice(0,1),
      edition:{id:"us-2026-11-25",revision:2,ready:false},
      query_coverage:{universe:3,matched:1,rejected:0,unresolved:2,accounted:3},
      publication_service_level:{target_at:"2026-11-25T16:45:00-05:00",deadline_at:"2026-11-25T17:30:00-05:00",phase:"deadline_missed"},
      last_verified:{market_as_of:"2026-11-24T16:00:00-05:00",total:1,qualified:1,
        rows:[{exchange:"NASDAQ",symbol:"EARLIER",name:"Earlier company"}]},
    };
    const verifiedReport={...closeReport,edition:{...closeReport.edition,ready:true},
      query_coverage:{universe:3,matched:0,rejected:3,unresolved:0,accounted:3},
      publication_service_level:{...closeReport.publication_service_level,phase:"on_time",first_verified_at:"2026-11-25T16:20:00-05:00"},
      last_verified:undefined,rows:[]};
    const paper_state={entries:1,remaining_cash_usd:919.84,planned_risk_usd:1.1184};
    const assessment={scored:1,no_setup:0,assessed:1,missing:1};
    const rows=[{listing:"NASDAQ:ONE",name:"One",score:82,setup_state:"scored",coverage:"Complete",output:{Reason:"Qualified"}},
      {listing:"NASDAQ:TWO",name:"Two",score:null,setup_state:"missing",coverage:"Unassessed",output:{Reason:"Missing benchmark evidence"}}];
    const paper_rows=[{listing:"NASDAQ:ONE",score:82,decision:"Paper buy preview",quantity:4,entry_usd:20,estimated_cost_usd:80.16,stop_usd:19.8,target_usd:22},
      {listing:"NASDAQ:TWO",score:null,decision:"Missing benchmark evidence",quantity:0}];
    const latest={id:21,screen,portfolio,status:"partial",as_of,input_count:2,assessment,paper_state,paper_cash_usd:1000,max_position_usd:100};
    export const apiService = {
      async get(url) {
        if (url.endsWith("/screeners")) return {version:0,assigned:{og:["swing","bottom","csv"],bfs:["csv"]},fields:[],
          screeners:[{id:"csv",name:"CSV Screener",summary:"External equity candidates"}]};
        if (url.includes("/csv-screeners/")) return {version:0,active:null,output:null,fields:[],
          market:{currency:"USD",sources:["Finviz"],timezone:"America/New_York",benchmarks:["S&P 500"]}};
        const path = url.split("/bottom-fishing")[1];
        const mode = new URLSearchParams(location.search).get("close");
        const closing = mode && {as_of,status:mode==="verified"?"completed":"partial",
          report:mode==="verified"?verifiedReport:closeReport};
        if (!path) return {latest,portfolio,screen,closing};
        if (path === "/screens") return {items:[screen,stale,held]};
        if (path === "/screens/14") return {screen:held,report:closeReport};
        if (path === "/screens/15") return {screen:verified,report:verifiedReport};
        if (["/screens/12","/screens/13"].includes(path)) return {screen:path.endsWith("13")?stale:screen,
          og_attempt:50,report:{rows:screenRows}};
        if (path === "/runs") return {items:[latest]};
        if (path === "/runs/21") return {...latest,rows,paper_rows};
        throw new Error("Unexpected API read: "+path);
      },
      async post(url, body) {
        sessionStorage.setItem("lastBfsPost", JSON.stringify({url: url.split("/bottom-fishing")[1], body}));
        if (url.endsWith("/runs")) return latest;
        if (url.endsWith("/screens")) return new URLSearchParams(location.search).get("close")==="verified"?verified:screen;
        throw new Error("Unexpected API write");
      },
    };`,
};

const bundle = await build({absWorkingDir:frontend,stdin:{contents:`
  import React from "react";
  import {createRoot} from "react-dom/client";
  import {UsBottomFishingBoard,UsBottomFishingPage} from "@/components/scorecards/bottomFishing/UsBottomFishingStrategy";
  import {setWorkflowOwner} from "@/lib/workflowOwnerLifetime";
  const p = new URLSearchParams(location.search);
  const id = name => p.has(name) ? Number(p.get(name)) : undefined;
  setWorkflowOwner(7);
  createRoot(document.getElementById("root")).render(location.pathname === "/" ? <UsBottomFishingBoard/>
    : <UsBottomFishingPage view={p.get("view")} record={id("record")} screenId={id("screen")}/>);`,resolveDir:frontend,loader:"tsx"},
  define:{"process.env":"{}"},jsx:"automatic",bundle:true,outdir:"out",write:false,plugins:[{
    name:"offline-ports",setup(plugin){
      plugin.onResolve({filter:/^(next\/(link|navigation)|@\/(services\/api|hooks\/useAuth))$/},args=>({path:args.path,namespace:"fixture"}));
      plugin.onLoad({filter:/.*/,namespace:"fixture"},args=>({contents:mocks[args.path],loader:"tsx",resolveDir:frontend}));
    },
  }],
});
const server = createServer((req,res)=> {
  if(req.url === "/bundle.js") {res.setHeader("content-type","application/javascript");res.end(bundle.outputFiles[0].contents);}
  else res.end('<!doctype html><div id="root"></div><script src="/bundle.js"></script>');
});
await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));

let browser;
try {
  browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH || (existsSync("/usr/bin/chromium") ? "/usr/bin/chromium" : undefined),args:["--no-sandbox"]});
  const page = await browser.newPage();
  const root = "http://127.0.0.1:" + server.address().port;
  await page.goto(root);
  await page.getByRole("heading", {name:"Bottom Fishing Strategy",exact:true}).waitFor();
  const scorecard = page.getByRole("article").filter({has:page.getByRole("heading",{name:"Bottom Fishing Scorecard",exact:true})});
  await scorecard.getByText("Stocks Scored",{exact:true}).waitFor();
  await scorecard.getByRole("button",{name:"Expand Bottom Fishing Scorecard details"}).click();
  await scorecard.getByText("2 inputs",{exact:true}).waitFor();
  await page.getByRole("link", {name:"Open strategy"}).click();
  await page.getByRole("button", {name:"Run US screener"}).click();
  assert.deepEqual(await page.evaluate(()=>JSON.parse(sessionStorage.getItem("lastBfsPost"))), {url:"/screens",body:{}});
  await page.getByRole("link", {name:"Screen #13",exact:true}).click();
  await page.getByText("Choose an assessed screen", {exact:false}).waitFor();
  assert.equal(await page.getByRole("button", {name:"Score and preview paper basket"}).count(),0);
  await page.getByRole("link", {name:"Saved screens",exact:true}).click();
  await page.getByRole("link", {name:"Screen #12",exact:true}).click();
  assert.match(await page.getByRole("link", {name:"OG scorecard attempt #50"}).getAttribute("href"), /attempts\/50$/);
  await page.getByRole("button", {name:"Score and preview paper basket"}).click();
  await page.waitForURL(/view=score&record=21/);
  assert.deepEqual(await page.evaluate(()=>JSON.parse(sessionStorage.getItem("lastBfsPost"))), {
    url:"/runs",body:{screen_record:12,paper_cash_usd:"1000",max_position_usd:"100"},
  });
  await page.getByText("2/2 listings returned", {exact:false}).waitFor();
  const download = page.waitForEvent("download");
  await page.getByRole("button", {name:"Export CSV"}).click();
  const csv = await readFile(await (await download).path(), "utf8");
  assert.match(csv, /NASDAQ:ONE/);
  assert.match(csv, /NASDAQ:TWO/);
  await page.getByRole("navigation", {name:"Saved paper run"}).getByRole("link", {name:"Paper Basket"}).click();
  await page.getByText("Paper buy preview", {exact:true}).waitFor();
  await page.getByText("Missing benchmark evidence", {exact:true}).waitFor();
  assert.equal(await page.getByRole("button", {name:/order|submit|broker/i}).count(),0);
  await page.getByRole("link", {name:"History",exact:true}).click();
  assert.match(await page.getByRole("link", {name:"#21",exact:true}).getAttribute("href"), /view=score&record=21$/);

  const screenPage = root + "/console/indmoney-us/bottom-fishing?view=screen";
  await page.goto(screenPage + "&close=pending");
  await page.getByText("Closing verification overdue", {exact:true}).waitFor();
  await page.getByText("3 of 3 listings accounted for · 2 unresolved").waitFor();
  await page.getByText(/Last verified 2026-11-24 .* Review only/).waitFor();
  await page.getByText("View the last verified matches", {exact:true}).click();
  await page.getByText("Earlier company", {exact:false}).waitFor();
  await page.getByRole("link", {name:"Screen #14",exact:true}).click();
  await page.getByRole("heading", {name:"Saved screen #14"}).waitFor();
  assert.equal(await page.getByRole("button", {name:"Score and preview paper basket"}).count(),0);

  await page.goto(screenPage + "&close=verified");
  await page.getByText("Verified closing edition · us-2026-11-25").waitFor();
  await page.getByText("3 of 3 listings accounted for · 0 unresolved").waitFor();
  await page.getByRole("button", {name:"Save verified US close"}).click();
  await page.getByRole("heading", {name:"Saved screen #15",exact:true}).waitFor();
  assert.deepEqual(await page.evaluate(()=>JSON.parse(sessionStorage.getItem("lastBfsPost"))), {url:"/screens",body:{}});
  console.log("PASS INDmoney US closing recovery, warm output and paper run safeguards");
} finally {
  await browser?.close();
  await new Promise(resolve => server.close(resolve));
}
