import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { createServer } from "node:http";
import { build } from "esbuild";
import { chromium } from "playwright";

const frontend = new URL("../", import.meta.url).pathname;
const fixtureApi = `
  const missing = {n:0,p50:null,p95:null};
  const cohort = {
    attempts:0,lifecycle_ms:missing,worker_ms:missing,queue_ms:missing,first_table_ready_ms:missing,
    provider_requests:{n:0,total:null,by_provider:{},per_input:null,rate_limited:null},
    coverage:{inputs:null,returned:null,assessed:null,missing:null,row_parity_failures:0},
    model_requests:null,model_cost_usd:null,market_data_cost_usd:null,
  };
  const validation = {
    version:1,status:"awaiting_maturity",as_of:"2026-12-02",start:"2026-01-01",top_n:5,one_way_cost_bps:10,horizons:[5,10,20],
    evidence:{source:"retained",scope:"og",attempts:2,decision_sessions:1,shadow_rows:0,paired_scores:0,verified_identities:2,
      technical_packets:0,invalid_cutoffs:0,query_limited:false,
      label_coverage:[{horizon_sessions:60,paired_score_dates:1,maturity_unconfirmed_dates:1,labeled_dates:0,missing_labels_dates:0}]},
    metrics:[],gate:{status:"awaiting_maturity",reason:"The predeclared holdout has not matured.",eligible_for_review:false,promoted:false,
      holdout_start:"2026-12-03",holdout_end:"2027-04-01",primary_horizon:20,paired_cohorts:0,
      baseline_coverage_pct:null,candidate_coverage_pct:null,paired_excess_lift_pct:null,paired_lift_ci95:null},
  };
  export const apiService = {async get(path) {
    const route = new URL(path, location.origin);
    const market = route.pathname.includes("indmoney_us") ? "indmoney_us" : "india";
    if (route.pathname.endsWith("/bottom-validation")) {
      sessionStorage.setItem("bottom-validation-query",market+"/"+route.searchParams.get("scope"));
      if (route.searchParams.get("top") === "4") throw new Error("Archive read interrupted");
      return {...validation,portfolio:market,benchmark:market==="india"?"NIFTYBEES":"SPY"};
    }
    if (route.pathname.endsWith("/bottom-performance")) {
      const scope=route.searchParams.get("scope");
      sessionStorage.setItem("bottom-performance-query",market+"/"+scope+"/"+route.searchParams.get("days"));
      const current = {...cohort,attempts:1,model_requests:0,model_cost_usd:0,
        provider_requests:{...cohort.provider_requests,n:1,total:0,per_input:0,rate_limited:0}};
      return {market,scope,window_days:90,sample_limit:250,truncated:false,
        cohorts:{original:cohort,unmetered:cohort,current,warm:cohort,cold:cohort,mixed:cohort,unknown_cache:cohort},
        targets:{first_table_ready_p95_ms:2000,warm_lifecycle_p95_ms:10000,provider_requests_reduction_pct:50,maximum_inputs:100},
        comparison:{latency_p95_reduction_pct:null,provider_requests_per_input_reduction_pct:null,
          provider_baseline_status:"unavailable_no_historical_request_records",matched_input_ranges:{},
          warm_vs_measured_cold:scope==="paper"?{"1-25":{cold_n:2,warm_n:2,latency_p95_reduction_pct:25,provider_requests_per_input_reduction_pct:75}}:{}},
      };
    }
    throw new Error("Unexpected API route "+path);
  }};
`;

const bundle = await build({absWorkingDir:frontend, stdin:{contents:`
  import React from "react";
  import {createRoot} from "react-dom/client";
  import {BottomResearchPage} from "@/components/scorecards/bottomFishing/BottomResearchPage";
  import {bottomResearchRoute} from "@/components/scorecards/bottomFishing/researchModel";
  import {setWorkflowOwner} from "@/lib/workflowOwnerLifetime";
  setWorkflowOwner(7);
  const market = location.pathname.includes("indmoney-us") ? "indmoney_us" : "india";
  createRoot(document.getElementById("root")).render(<BottomResearchPage market={market}
    {...bottomResearchRoute(Object.fromEntries(new URLSearchParams(location.search)))}/>);
`,resolveDir:frontend,loader:"tsx"}, define:{"process.env":"{}"}, jsx:"automatic", bundle:true, outdir:"out",write:false,
  plugins:[{name:"offline-ports",setup(plugin) {
    plugin.onResolve({filter:/^(next\/link|@\/(services\/api|hooks\/useAuth))$/}, args=>({path:args.path,namespace:"fixture"}));
    plugin.onLoad({filter:/.*/,namespace:"fixture"}, args=>({contents:args.path==="@/services/api" ? fixtureApi
      : args.path==="next/link" ? 'import React from "react"; export default function Link(props){return <a {...props}/>;}'
      : "export const useAuth=()=>({user:{id:7}});",loader:"tsx",resolveDir:frontend}));
  }}],
});

const server = createServer((req,res)=>{
  if(req.url==="/bundle.js") {res.setHeader("content-type","application/javascript");res.end(bundle.outputFiles[0].contents);}
  else res.end('<!doctype html><div id="root"></div><script src="/bundle.js"></script>');
});
await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));

let browser;
try {
  browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH || (existsSync("/usr/bin/chromium")?"/usr/bin/chromium":undefined),args:["--no-sandbox"]});
  const page=await browser.newPage();
  const root="http://127.0.0.1:"+server.address().port;
  await page.goto(root+"/console/zerodha/bottom-fishing/validation?attempt=1343");
  await page.getByText(/Benchmark NIFTYBEES/).waitFor();
  assert.equal(await page.getByRole("link",{name:"OG attempt #1343"}).getAttribute("href"),"/console/zerodha/bottom-fishing/attempts/1343");
  await page.getByText("The predeclared holdout has not matured.").waitFor();
  await page.getByText("Forward return evidence by horizon").click();
  await page.getByRole("columnheader", {name:"Maturity unconfirmed"}).waitFor();
  await page.getByText("Historical counts unavailable", {exact:true}).waitFor();
  const runtime = page.getByRole("region",{name:"Runtime and provider usage"});
  assert.equal(await runtime.getByRole("row").filter({hasText:"Before coverage release"}).getByRole("cell").nth(6).textContent(),"—");
  assert.equal(await runtime.getByRole("row").filter({hasText:"Measured attempts"}).getByRole("cell").nth(6).textContent(),"0");
  await page.getByLabel("Top listings").fill("4");
  await page.getByRole("button",{name:"Evaluate saved evidence"}).click();
  await page.getByRole("alert").getByText("Archive read interrupted").waitFor();
  await runtime.getByText(/Measured native model calls 0/).waitFor();
  await page.goto(root+"/console/indmoney-us/bottom-fishing/validation?scope=paper&paper=2244");
  await page.getByText(/Benchmark SPY/).waitFor();
  await page.getByText("Historical counts unavailable", {exact:true}).waitFor();
  await runtime.getByRole("row").filter({hasText:"Measured cold cache"}).getByText("75.00% lower",{exact:true}).waitFor();
  assert.equal(await page.getByRole("link",{name:"Saved run #2244"}).getAttribute("href"),"/console/indmoney-us/bottom-fishing?view=score&record=2244");
  assert.equal(await page.evaluate(()=>sessionStorage.getItem("bottom-performance-query")),"indmoney_us/paper/90");
  assert.equal(await page.evaluate(()=>sessionStorage.getItem("bottom-validation-query")),"indmoney_us/paper");
  await page.getByLabel("Lookback").selectOption("30");
  await page.waitForFunction(()=>sessionStorage.getItem("bottom-performance-query")==="indmoney_us/paper/30");
  console.log("PASS both Bottom Fishing research routes, evidence gate, separate failures and missing-versus-zero metrics");
} finally {
  await browser?.close();
  await new Promise(resolve=>server.close(resolve));
}
