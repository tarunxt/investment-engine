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
  "@/hooks/useAuth": 'export const useAuth=()=>({user:{id:7}});',
  "@/services/api": `
    const as_of="2026-11-25T16:00:00-05:00";
    const portfolio={id:9,holdings_count:5,captured_at:"2026-11-25T18:00:00Z"};
    const screen={id:12,sequence:88,status:"partial",matches:2,unknown:1,stale:false,as_of};
    const stale={...screen,id:13,stale:true};
    const paper_state={entries:1,remaining_cash_usd:919.84,planned_risk_usd:1.1184};
    const assessment={scored:1,no_setup:0,assessed:1,missing:1};
    const rows=[{listing:"NASDAQ:ONE",name:"One",score:82,setup_state:"scored",coverage:"Complete",output:{Reason:"Qualified"}},
      {listing:"NASDAQ:TWO",name:"Two",score:null,setup_state:"missing",coverage:"Unassessed",output:{Reason:"Missing benchmark evidence"}}];
    const paper_rows=[{listing:"NASDAQ:ONE",score:82,decision:"Paper buy preview",quantity:4,entry_usd:20,estimated_cost_usd:80.16,stop_usd:19.8,target_usd:22},
      {listing:"NASDAQ:TWO",score:null,decision:"Missing benchmark evidence",quantity:0}];
    const latest={id:21,screen,portfolio,status:"partial",as_of,input_count:2,assessment,paper_state,paper_cash_usd:1000,max_position_usd:100};
    export const apiService = {
      async get(url) {
        const path = url.split("/bottom-fishing")[1];
        if (!path) return {latest,portfolio,screen};
        if (path === "/screens") return {items:[screen,stale]};
        if (["/screens/12","/screens/13"].includes(path)) return {screen:path.endsWith("13")?stale:screen,
          og_attempt:50,report:{rows:[{exchange:"NASDAQ",symbol:"ONE",name:"One",close:20},{exchange:"NASDAQ",symbol:"TWO",name:"Two",close:55}]}};
        if (path === "/runs") return {items:[latest]};
        if (path === "/runs/21") return {...latest,rows,paper_rows};
        throw new Error("Unexpected API read: "+path);
      },
      async post(url, body) {
        sessionStorage.setItem("lastBfsPost", JSON.stringify({url: url.split("/bottom-fishing")[1], body}));
        if (url.endsWith("/runs")) return latest;
        if (url.endsWith("/screens")) return screen;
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
  await page.getByText("1 scored · 2 inputs").waitFor();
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
  await page.getByRole("button", {name:"Download CSV"}).click();
  const csv = await readFile(await (await download).path(), "utf8");
  assert.match(csv, /NASDAQ:ONE/);
  assert.match(csv, /NASDAQ:TWO/);
  await page.getByRole("navigation", {name:"Saved paper run"}).getByRole("link", {name:"Paper Basket"}).click();
  await page.getByText("Paper buy preview", {exact:true}).waitFor();
  await page.getByText("Missing benchmark evidence", {exact:true}).waitFor();
  assert.equal(await page.getByRole("button", {name:/order|submit|broker/i}).count(),0);
  await page.getByRole("link", {name:"History",exact:true}).click();
  assert.match(await page.getByRole("link", {name:"#21",exact:true}).getAttribute("href"), /view=score&record=21$/);
  console.log("PASS INDmoney US Bottom Fishing standalone screening, exact score and CSV, paper-only basket and history");
} finally {
  await browser?.close();
  await new Promise(resolve => server.close(resolve));
}
