import assert from "node:assert/strict";
import { createServer } from "node:http";
import { existsSync } from "node:fs";
import { build } from "esbuild";
import { chromium } from "playwright";

const frontend = new URL("../", import.meta.url).pathname;
const mocks = {
  "next/link": 'export default function Link(props){return <a {...props}/>;}',
  "next/navigation": 'export const useRouter=()=>({push:path=>location.assign(path)}); export const useSearchParams=()=>new URLSearchParams(location.search);',
  "@/hooks/useAuth": `import {createContext} from "react";
    const session={user:{id:Number(new URLSearchParams(location.search).get("owner"))||7}};
    export const AuthContext=createContext(session);
    export const useAuth=()=>session;`,
  "./WorkflowSurfaceSlots": 'export const PortfolioWorkflowSlot=()=> <h2>OG Strategy</h2>;',
  "@/components/scorecards/swingPlaybooks/SwingPlaybooksBoard": 'export const SwingPlaybooksBoard=()=> <h2>Swing Playbooks Strategy</h2>;',
  "@/components/scorecards/BottomFishingBoard": 'export const BottomFishingBoard=()=> <h2>Bottom Fishing Strategy</h2>;',
  "@/services/api": `export class APIError extends Error { constructor(status) { super(String(status)); this.status = status; } }
    function strategyPreferences(path, body) {
      const owner = new URLSearchParams(location.search).get("owner") || "7";
      const url = new URL(path, location.origin);
      return fetch("/test-strategy-preferences" + url.search, body ? {
        method:"PUT", headers:{"X-Fixture-Owner":owner}, body:JSON.stringify(body),
      } : {headers:{"X-Fixture-Owner":owner}}).then(response => {
        if (!response.ok) throw new APIError(response.status);
        return response.json();
      });
    }
    const key="custom-"+"a".repeat(32);
    const bulkCard={id:"bottom-bulk",name:"Bottom Fishing Screener 2",summary:"Verified bulk closing data"};
    const upstoxCard={id:"bottom-upstox",name:"Bottom Fishing (Upstox)",summary:"Upstox data"};
    const csvCard={id:"csv",name:"CSV Screener",summary:"Import externally screened equities"};
    const initial={version:0, fields:["Current price"], assigned:{og:["swing","csv"],bfs:["bottom","csv"]},
      screeners:[{id:"swing",name:"Swing Scan",summary:"Research"},{id:"bottom",name:"Bottom Fishing Screen",summary:"Query"},bulkCard,upstoxCard,csvCard]};
    const initialUs={version:0, fields:[], assigned:{og:["swing","csv"],bfs:["csv"]},
      screeners:[{id:"swing",name:"Swing Scan",summary:"US research"},{id:"bottom",name:"Bottom Fishing Screener",summary:"US reversals",methodology:"Completed closes"},bulkCard,csvCard]};
    const market=path=>path.includes("/indmoney_us/")?"us":"india";
    const captureFixture=location.pathname.endsWith("/test-us-capture");
    const read=path=>{
      const data=JSON.parse(sessionStorage[market(path)+"board"]||JSON.stringify(market(path)==="us"?initialUs:initial));
      if(location.pathname.endsWith("/test-selection")) data.assigned.og=[...new Set([...data.assigned.og,"bottom"])];
      if (captureFixture) {
        data.assigned.og.push("base-reclaim");
        data.screeners.push({id:"base-reclaim",name:"Base & Reclaim Scan",summary:"US rule scan"});
      }
      return data;
    };
    const savedCapture={id:31,status:"partial",count:3,error:"Missing inputs: rsi (1)",native_capture:true,parameters:33,
      last_run_at:"2026-12-10T14:00:00Z",market_as_of:"2026-12-09T21:00:00Z"};
    const standaloneCapture={...savedCapture,id:32,status:"completed",error:null,finished_at:"2026-12-10T15:00:00Z",
      market_as_of:location.search.includes("stale")?"2026-12-08T21:00:00Z":savedCapture.market_as_of};
    function bulkResult(path) {
      const country=market(path);
      if (sessionStorage[country+"privateBulk"]) {
        const symbols=JSON.parse(sessionStorage[country+"privateSymbols"]||"[]");
        const saved=sessionStorage[country+"privateRun"];
        const close="2026-12-02T21:00:00Z";
        const info={symbols,max_symbols:20,can_run:symbols.length>0,ready_at:"2026-12-02T21:20:00Z"};
        if (!saved) return {status:"awaiting_data",can_run:info.can_run,market_as_of:close,private:info};
        const [exchange,symbol]=symbols[0].split(":");
        return {status:"completed",id:71,market_as_of:close,private:info,
          report:{edition:{id:"private-2026-12-02",revision:1,ready:true},total:1,
            query_coverage:{universe:symbols.length,accounted:symbols.length,matched:1,rejected:symbols.length-1,unresolved:0},
            rows:[{exchange,symbol,name:"Private Watchlist Company",close:110}]}};
      }
      if (sessionStorage[country+"bulkPending"] && !sessionStorage[country+"bulkReady"]) {
        return {status:"awaiting_data",enabled:true,can_run:false,market_as_of:"2026-12-02T10:00:00Z",error:"Bulk evidence pending for this query."};
      }
      if (!sessionStorage[country+"bulkReady"]) return {status:"awaiting_data",enabled:false,can_run:false,error:"Bulk data qualification pending."};
      const exchange=country==="us"?"NASDAQ":"NSE";
      return {status:"completed",enabled:true,can_run:true,id:sessionStorage[country+"bulkRun"]?61:undefined,
        market_as_of:"2026-12-02T21:00:00Z",inputs:{rule_version:"bulk-v1",query:country==="india"?"Current price > 100":undefined},
        report:{edition:{id:country+"-2026-12-02",revision:1,ready:true},total:1,
          query_coverage:{universe:100,accounted:100,unresolved:0},
          rows:[{exchange,symbol:"BULKTEST",name:"Bulk Test Company",close:110,qualified:true}]}};
    }
    const usReport={status:"completed",report:{total:1,unknown:0,universe_size:100,
      rows:[{symbol:"USONE",exchange:"NASDAQ",name:"US Company",close:20,drawdown_percent:18.1}]}};
    usReport.report.assessments=[{...usReport.report.rows[0],outcome:"matched",price_source:"Nasdaq",
      filters:{minimum_price:true,drawdown:true,near_low:true,up_day:true,reclaimed_average:true}},
      {symbol:"GAP",exchange:"NYSE",name:"Gap Company",outcome:"unassessed",provider_errors:{"Nasdaq":"HTTP 429"}}];
    function inputs(path) {
      const prefs=JSON.parse(sessionStorage.getItem(path)||"{}");
      return {version:1,groups:["swing","bottom"].map(id=>({id,name:id==="swing"?"Swing Scan":"Bottom Fishing Screen",
        automatic:!(id in prefs),selected:prefs[id]??[15],latest:[15],pinned_older:[],
        runs:[15,14,13,12,11].map(n=>({id:n,at:"2026-11-26T10:00:00Z",status:"completed",count:2}))}))};
    }
    const csvKey=path=>market(path)+"-csv-"+path.split("/csv-screeners/")[1].split(/[/?]/)[0];
    const hasWorkflowCsv=()=>location.pathname==="/og-run"&&!new URLSearchParams(location.search).has("without-csv");
    function csvState(path) {
      const country=market(path);
      return JSON.parse(sessionStorage[csvKey(path)] || JSON.stringify({version:0,active:null,output:null,fields:["symbol","market_cap"],
        portfolio_csv:hasWorkflowCsv()?{id:72,filename:"workflow.csv",source:"Screener.in",records:37,uploaded_at:"2026-12-03T21:00:00Z"}:null,
        market:country==="us"?{currency:"USD",timezone:"America/New_York",sources:["Finviz"],benchmarks:["S&P 500"]}:
          {currency:"INR",timezone:"Asia/Kolkata",sources:["Screener.in"],benchmarks:["Nifty 50"]}}));
    }
    function csvRead(path) {
      const state=csvState(path);
      if (path.includes("/history")) return {items:state.saved?[{id:1,...state.saved}]:[],next_before:null};
      if (!path.includes("/analyses/")) return state;
      const security=market(path)==="us"?{exchange:"NASDAQ",symbol:"AAPL"}:{exchange:"NSE",symbol:"HAL"};
      return {summary:state.active,columns:[{index:0,name:"Ticker",field:"symbol",kind:"identity",unit:"auto"},
        {index:1,name:"Custom Cap",field:state.mapped?"market_cap":"parameter",kind:"parameter",unit:"auto"}],mapping:{columns:{}},
        warnings:[],offset:0,total:1,rows:[{line:2,status:"valid",security,raw:[security.symbol,"25"],
          imported:{values:[25],units:[state.market.currency],as_of:null}}]};
    }
    function csvWrite(path,body) {
      const state=csvState(path);
      if (body.version!==state.version) throw Error("Stale CSV state");
      if (path.endsWith("/upload")) {
        if (!atob(body.content).startsWith("Ticker,Custom Cap")) throw Error("Unexpected file content");
        state.saved=state.active={id:1,upload_id:1,filename:body.filename,source:state.market.sources[0],uploaded_at:"2026-12-03T21:00:00Z",
          records:1,valid:1,duplicate:0,unmatched:0,parameters:1};
        state.output=null;
      }
      if (path.endsWith("/mapping")) { state.mapped=body.mapping.columns[1].field==="market_cap"; state.active.id=2; }
      if (path.endsWith("/run")) state.output=state.active;
      if (path.endsWith("/clear")) state.active=state.output=null;
      if (path.endsWith("/reuse")) state.active=state.saved;
      state.version++;
      sessionStorage[csvKey(path)]=JSON.stringify(state);
      return state;
    }
    const archivedCsv={columns:["Name","NSE Code","Custom Signal"],name_column:0,warnings:[],rows:[
      {line:2,cells:["Example","HAL","Watch"],listing:"NSE:HAL"},{line:3,cells:["Unmatched row","","Preserve this cell"],listing:null}]};
    const publishedCsv={...archivedCsv,rows:[
      {line:2,cells:["Latest example","HAL","Fresh data"],listing:"NSE:HAL"},archivedCsv.rows[1]]};
    const firstUpload={id:72,filename:"workflow.csv",source:"Screener.in",records:2,uploaded_at:"2026-12-03T21:00:00Z"};
    const latestUpload={...firstUpload,id:73,filename:"fresh.csv",data_as_of:"2026-12-04T09:01:00Z",uploaded_at:"2026-12-04T09:02:00Z"};
    function readParameters(path) {
      const query = new URL(path, location.origin).searchParams;
      if (query.get("sequence") !== "42") throw Error("Wrong run");
      const us = market(path)==="us", venue = us ? "NASDAQ" : "NSE";
      const saved = sessionStorage.getItem(market(path)+"-parameters");
      const rows = [
        ["Held example", "HELD", ["holdings", "csv"]],
        ["CSV example", "CSV", ["csv"]],
        ["Swing example", "SWING", ["swing"]],
        ["Rule example", "RULE", ["bottom"]],
      ].map(([name,symbol,sources],index)=>({line:index+2,listing:venue+":"+symbol,
        holding:sources.includes("holdings"), sources, cells:[name,symbol,us?venue:"","2026-12-03T21:00:00Z","10"]}));
      return {sequence:42,base_revision_id:70,revision_id:saved?71:70,
        tabs:[{id:"holdings",name:"Current Portfolio"},{id:"csv",name:"CSV Screener"},
              {id:"swing",name:"Swing Scan"},{id:"bottom",name:"Bottom Fishing"}],
        columns:["Name",us?"Symbol":"NSE Code",us?"Exchange":"BSE Code","Data as of","Price"],
        name_column:0, rows, warnings:[], blank_values:0, holdings_as_of:"2026-12-03T21:00:00Z",
        upload:saved?{filename:saved,uploaded_at:"2026-12-03T21:30:00Z",records:4}:null};
    }
    let savedRunReads = 0;
    function savedScreenerStatus() {
      savedRunReads++;
      if (savedRunReads === 2) throw Error("Temporary workflow read failure");
      return {csv: savedRunReads === 1
        ? {id: 747, status:"running", waiting_for_fresh_scan:true, captures_received:0, captures_total:1}
        : {id: 73, status:"completed", count:37, portfolio_upload_id:72}};
    }
    function workflowScreens(path) {
      const outputs = { ...(window.screenStatus ? {bottom:{id:123,status:window.screenStatus,market_as_of:"2026-11-27T10:00:00Z",
        last_run_at:"2026-11-29T08:58:00Z",count:window.screenStatus==="completed"?4:null,error:null}} : {}),
        ...(window.screenStatus && hasWorkflowCsv() ? {csv:{id:73,status:"completed",count:37,last_run_at:"2026-12-04T18:07:00+00:00",
          parameters:33,duration_seconds:155,portfolio_upload_id:72,error:null}} : {}) };
      return path.includes("include_fresh_scan_email=true")
        ? {outputs,fresh_scan_email_status:window.gmailStatus ?? null} : outputs;
    }
    export const apiService={get:async path=>path.includes("/profile/strategy-preferences?")?strategyPreferences(path):
      path.endsWith("/buy-history/reconciliation")?null:
      path.endsWith("/board") && location.pathname.endsWith("/test-strategies")?
      {catalog:[{id:"csv-scorecard",name:"CSV Scorecard"}],custom:[]}:
      path.includes("/screener-parameters")?readParameters(path):path.endsWith("/workflow-selection")?
      JSON.parse(localStorage[path] || '{"excluded":[]}') : path.endsWith("/gpt-output-2/holdings")?
      {columns:archivedCsv.columns,name_column:0,warnings:[],upload:null,holdings_as_of:"2026-12-03T09:30:00Z",rows:[
        {line:2,cells:["Active HAL","HAL","Held data"],listing:"NSE:HAL",holding:true},
        {line:3,cells:["Active RELIANCE","RELIANCE","More held data"],listing:"NSE:RELIANCE",holding:true}]}:
      path.endsWith("/gpt-output-2/fresh-scan-requests")?(sessionStorage.freshScanReadFailure
        ? Promise.reject(Error("Temporary fresh scan queue failure")) : sessionStorage.freshScanPublished?[]:[
        {sequence:42,request_id:747,scan:"csv",name:"CSV Screener",query:"Current price > 100",requested_at:"2026-12-04T09:00:00Z"}]):
      path.endsWith("/gpt-output-2")?(sessionStorage.freshScanPublished?[latestUpload,firstUpload]:[firstUpload]):
      path.endsWith("/gpt-output-2/72")?archivedCsv:
      path.endsWith("/gpt-output-2/73")?publishedCsv:
      path.includes("/csv-screeners/")?csvRead(path):path.includes("/bottom-bulk/history")?{items:sessionStorage[market(path)+"privateBulk"]?
      (sessionStorage[market(path)+"privateRun"]?[{id:71,status:"completed",total:1,unknown:0,private:true}]:[]):sessionStorage[market(path)+"bulkRun"]?
      [{id:61,status:"completed",total:1,unknown:0,market_as_of:"2026-12-02T21:00:00Z"}]:[]}:
      path.includes("/bottom-bulk/result")?bulkResult(path):path.includes("/bottom/history")?{items:[
      {id:123,sequence:42,finished_at:"2026-11-30T21:30:00Z",status:"completed",total:1,unknown:0},
      {id:110,sequence:null,finished_at:"2026-11-29T21:30:00Z",status:"partial",total:1,unknown:1}]}:
      path.endsWith("/capture-refresh") ? (captureFixture ? {id:32,status:"completed",error:null,
        scans:{"base-reclaim":"completed"},outputs:{"base-reclaim":standaloneCapture}} : null) :
      path.includes("/workflow/") && captureFixture ? {"base-reclaim":savedCapture} :
      path.includes("/workflow/") && location.pathname==="/saved-screener-run" ? savedScreenerStatus() :
      path.includes("/workflow/") ? workflowScreens(path)
      : path.includes("/inputs/")?inputs(path):path.includes("/result")?((path.includes("?sequence=")||path.includes("?record="))?usReport:JSON.parse(sessionStorage[market(path)+"result"]||"null")):read(path),
      post:async(path,body)=>{
        if (path.includes("/screener-parameters")) {
          if(body.base_revision_id!==70 || !atob(body.content).includes("HELD")) throw Error("Wrong CSV baseline");
          sessionStorage.setItem(market(path)+"-parameters",body.filename);
          return readParameters(path);
        }
        if (path.endsWith("/workflow-selection")) {
          const saved = new Set(JSON.parse(localStorage[path] || '{"excluded":[]}').excluded);
          for (const tile of body.tiles) if (body.selected) saved.delete(tile); else saved.add(tile);
          const result = {excluded:[...saved]};
          localStorage[path] = JSON.stringify(result);
          return result;
        }
        if(path.includes("/csv-screeners/")) return csvWrite(path,body);
        if(path.includes("/inputs/")) {sessionStorage.setItem(path,JSON.stringify(body.selected));return inputs(path);}
        if(path.includes("/bottom-bulk/run")) {
          if (sessionStorage[market(path)+"privateBulk"]) {
            if (bulkResult(path).private.can_run) sessionStorage[market(path)+"privateRun"]="1";
            return bulkResult(path);
          }
          if (bulkResult(path).can_run) sessionStorage[market(path)+"bulkRun"]="1";
          return bulkResult(path);
        }
        if(path.endsWith("/run")) {sessionStorage[market(path)+"result"]=JSON.stringify(market(path)==="us"?usReport:{status:"partial",report:{total:1,unknown:2,universe_size:10,rows:[{symbol:"ONE",exchange:"NSE",name:"One Company"}]}});return {status:"queued"};}
        const board=read(path);if(body.version!==board.version)throw Error("stale update");
        if(body.definition)board.screeners.push({id:key,...body.definition});
        const hidden=(board.hidden_tiles??={})[body.strategy]??=[];
        if (path.endsWith("/assignment/remove")) {
          board.assigned[body.strategy]=board.assigned[body.strategy].filter(id=>id!==body.id);
          if(market(path)==="us"&&(body.id==="bottom-bulk"||body.strategy==="bfs"&&body.id==="bottom"))hidden.push(body.id);
        } else if (hidden.includes(body.existing)) {
          hidden.splice(hidden.indexOf(body.existing),1);
        } else board.assigned[body.strategy].push(body.existing||key);
        board.version++;sessionStorage[market(path)+"board"]=JSON.stringify(board);return board;
      }, put:async(path,body)=>{
        if(path.includes("/profile/strategy-preferences?")) return strategyPreferences(path,body);
        if(!path.includes("/bottom-bulk/watchlist")||!sessionStorage[market(path)+"privateBulk"])throw Error("Unavailable watchlist");
        sessionStorage[market(path)+"privateSymbols"]=JSON.stringify(body.symbols);
        return bulkResult(path);
      }};`,
};
const bundle = await build({absWorkingDir:frontend, stdin:{contents:`
 import {createRoot} from "react-dom/client";
 import {BrokerPortfolioTabs} from "@/app/console/_components/BrokerPortfolioTabs";
 import {GptCsvScreenerOutput} from "@/app/console/_components/GptCsvScreenerOutput";
 import {RunScreenerParameters} from "@/components/screeners/RunScreenerParameters";
 import {ScreenerLibrary} from "@/components/screeners/ScreenerLibrary";
 import {ScorecardInputs} from "@/components/screeners/ScorecardInputs";
 import {ScreenerLane} from "@/components/screeners/ScreenerLane";
 import {CsvScorecardInputs} from "@/components/scorecards/CsvScorecardInputs";
 import {WorkflowStageLedger} from "@/components/shared/WorkflowStageLedger";
 import {CustomBoardTiles} from "@/components/scorecards/CustomBoardTiles";
 import {TileRunSelection} from "@/components/shared/TileRunSelection";
 import {useWorkflowRunSelection} from "@/lib/useWorkflowRunSelection";
 import {apiService} from "@/services/api";
 import {WorkflowStageTile} from "@/components/shared/WorkflowStageTile";
 import {UsBottomFishingBoard} from "@/components/scorecards/bottomFishing/UsBottomFishingStrategy";
 import {useState} from "react";
 function StrategyBoard({us}) {
   const [count,setCount]=useState(20);
   return us ? <BrokerPortfolioTabs market="indmoneyUs" strategySync={{latest:{captured_at:"2026-12-07T17:00:00Z",holdings_count:18},
     running:false,error:null,action:{label:"Sync IndMoney Portfolio",href:"#broker-portfolio"}}}>US Portfolio</BrokerPortfolioTabs>
     : <BrokerPortfolioTabs market="zerodha" strategySync={{latest:{captured_at:"2026-12-07T17:00:00Z",holdings_count:count},
       running:false,error:null,action:{label:"Sync Now",onSelect:()=>setCount(21)}}}>Zerodha Portfolio</BrokerPortfolioTabs>;
 }
 function RunBoard({us=false}) {
   const [sync,setSync]=useState(!us);
   const handoff = new URLSearchParams(location.search).get("handoff");
   const [sequence, setSequence] = useState(42);
   const [now,setNow]=useState(Date.parse("2026-12-07T17:01:46Z"));
   const state=us?"completed":sync?"queued":"running";
   return <>{!us && <button onClick={()=>{window.screenStatus="running";setSync(false)}}>Complete sync</button>}
    {handoff && <><button onClick={()=>setSequence(43)}>Open next workflow</button>
      <button onClick={()=>setNow(value=>value+1000)}>Advance a second</button></>}
    <WorkflowStageLedger workflowSequence={sequence} market={us?"indmoneyUs":"zerodha"} active={!us} board enabled historyHref="/" onStockFlowClick={()=>{}}>
      {["sync","swing"].map(stage=><WorkflowStageTile key={stage} stage={stage} now={now} info={{
        state:stage==="sync"?(sync?"running":"completed"):state,
        ...(stage==="swing" && handoff ? {workflowSequence:42,sourceRevision:70,sourceListingCount:72,
          parameterCsv:{sequence:42,status:handoff,revision:71,startedAt:"2026-12-07T17:00:00Z",
            endedAt:["accepted","failed"].includes(handoff)?"2026-12-07T17:01:42Z":undefined}} : {}),
      }}/>)}
    </WorkflowStageLedger></>;
 }
 function SelectionBoard({us}) {
   const market = us ? "indmoney_us" : "india";
   const settings = useWorkflowRunSelection(apiService, market, true);
   const checked = id => !settings.excluded.includes(id);
   const toggle = id => settings.select([id], !checked(id));
   const board = {enabled:["technical","pairwise","bottom","csv-scorecard"],custom:[],
     catalog:[{id:"bottom",name:"Bottom Fishing Scorecard"},{id:"csv-scorecard",name:"CSV Scorecard"}],
     version:1,weights:{technical:40,pairwise:20,bottom:20,"csv-scorecard":20}};
   return <TileRunSelection.Provider value={{checked,toggle,select:settings.select,disabled:!settings.ready}}>
     {settings.saving && <p>Saving selection</p>}
     <WorkflowStageLedger market={us?"indmoneyUs":"zerodha"} board enabled scorecardBoard={board} historyHref="/" onStockFlowClick={()=>{}}
       renderScorecards={tiles=><CustomBoardTiles board={board} market={market} issue="" reload={()=>{}} client={apiService}
         status={{}} active={false} selected={id=>checked("card/"+id)} onStockFlow={()=>{}}>{tiles}</CustomBoardTiles>}>
       {["sync","swing","technical","pairwise","actionables"].map(stage=><WorkflowStageTile key={stage} stage={stage} now={0} info={{state:"idle"}}/>)}
     </WorkflowStageLedger>
   </TileRunSelection.Provider>;
 }
 import {setWorkflowOwner} from "@/lib/workflowOwnerLifetime";
 setWorkflowOwner(Number(new URLSearchParams(location.search).get("owner"))||7);
 const market=location.pathname.startsWith("/console/indmoney-us")?"us":"india";
 const route=(market==="us"?"/console/indmoney-us":"/console/zerodha")+"/screener-library";
 const screen=location.pathname.slice(route.length+1)||"explore";
 const query=new URLSearchParams(location.search);
 const strategy=query.get("strategy")||"og";
 if(market==="us")window.screenStatus="completed";
 createRoot(document.querySelector("main")).render(location.pathname.endsWith("/test-us-capture")?
   <ScreenerLane market="us" strategy="og" sequence={42} active={location.search.includes("active")}/>:
   location.pathname.endsWith("/test-strategies")?<StrategyBoard us={market==="us"}/>:location.pathname.endsWith("/screener-parameters")?<RunScreenerParameters market={market}/>:location.pathname.endsWith("/test-selection")?<SelectionBoard us={market==="us"}/>:location.pathname==="/gpt-output-2"?<GptCsvScreenerOutput market="india"/>:location.pathname==="/csv-scorecard"?<CsvScorecardInputs market="india"
   manifest={{stocks:[],screener_runs:{"csv:42":{csv:{portfolio_upload_id:72,filename:"frozen.csv",records:2}}}}}/>:location.pathname==="/og-run"?<RunBoard/>:location.pathname==="/inputs"?<ScorecardInputs strategy="og" card={new URLSearchParams(location.search).get("card")}/>:location.pathname.endsWith("/test-standalone")?<UsBottomFishingBoard/>:location.pathname.startsWith(route)
   ? <ScreenerLibrary screen={screen} strategy={strategy} market={market} sequence={Number(query.get("sequence"))||undefined} record={Number(query.get("record"))||undefined} view={query.get("view")??undefined}/>
   : location.pathname==="/saved-screener-run" ? <ScreenerLane strategy="og" sequence={42}/>
   : market==="us"? <RunBoard us/> : <><section aria-label="OG"><ScreenerLane strategy="og"/></section><section aria-label="BFS"><ScreenerLane strategy="bfs"/></section></>);
 `,resolveDir:frontend,loader:"tsx"}, define:{"process.env":"{}"},jsx:"automatic",bundle:true,outdir:"out",write:false,plugins:[{
  name:"mock-api",setup(b) {
    b.onResolve({filter:/^(next\/|@\/|\.\/WorkflowSurfaceSlots$)/}, args=>args.path in mocks ? {path:args.path,namespace:"fixture"} : undefined);
    b.onLoad({filter:/.*/,namespace:"fixture"}, args=>({contents:mocks[args.path],loader:"tsx",resolveDir:frontend}));
  }}]});
const savedStrategies = new Map();
const server = createServer(async (req,res) => {
  if(req.url === "/bundle.js") { res.setHeader("content-type","application/javascript"); res.end(bundle.outputFiles[0].contents); }
  else if (req.url.startsWith("/test-strategy-preferences?")) {
    const key = `${req.headers["x-fixture-owner"]}:${new URL(req.url,"http://localhost").searchParams.get("market")}`;
    let saved = savedStrategies.get(key) ?? {revision:0,hidden:[],templates:[]};
    if (req.method === "PUT") {
      let body = "";
      for await (const chunk of req) body += chunk;
      const next = JSON.parse(body);
      if (next.revision !== saved.revision) { res.writeHead(409).end(); return; }
      saved = {...next,revision:saved.revision+1};
      savedStrategies.set(key,saved);
    }
    res.writeHead(200,{"content-type":"application/json"}).end(JSON.stringify(saved));
  }
  else res.end('<!doctype html><main></main><script src="/bundle.js"></script>');
});
await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
let browser;
try {
  browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||(existsSync("/usr/bin/chromium")?"/usr/bin/chromium":undefined),args:["--no-sandbox"]});
  const page=await browser.newPage();
  const originForSelection = "http://127.0.0.1:"+server.address().port;
  for (const view of ["", "?active", "?stale"]) {
    await page.goto(originForSelection + "/console/indmoney-us/test-us-capture" + view);
    const tile = page.getByRole("article").filter({has:page.getByRole("heading",{name:/Base & Reclaim Scan/})});
    const status = view ? /partial/ : "completed";
    await tile.getByRole("img",{name:status}).waitFor();
    assert.match(await tile.getByRole("link",{name:/Base & Reclaim Scan/}).getAttribute("href"),view ? /record=31/ : /record=32/);
    assert.match(await tile.getAttribute("class"),view ? /bg-amber-50/ : /bg-emerald-50/);
    if (!view) {
      await tile.getByText("Standalone refresh").waitFor();
      assert.match(await tile.getByRole("link",{name:"Workflow capture"}).getAttribute("href"),/record=31&view=coverage/);
    } else {
      assert.equal(await tile.getByText("Standalone refresh").count(),0);
    }
  }
  console.log("PASS Newer standalone rule capture is visible without replacing saved workflow evidence.");
  await page.goto(originForSelection+"/saved-screener-run");
  await page.getByText("0 of 1 snapshots received",{exact:true}).waitFor();
  await page.getByRole("button",{name:"Retry screener status"}).waitFor({timeout:7000});
  const recoveredScreener = page.locator("article").filter({has:page.getByRole("heading",{name:/CSV Screener/})});
  await recoveredScreener.getByRole("img",{name:"completed",exact:true}).waitFor({timeout:7000});
  assert.equal(await page.getByRole("button",{name:"Retry screener status"}).count(),0);
  await page.goto(originForSelection+"/console/indmoney-us");
  const usGmail = page.getByRole("region",{name:"Rule based Screeners"}).locator("h4")
    .getByRole("img",{name:"Gmail: US rule scans run directly in Cred-X",exact:true});
  await usGmail.waitFor();
  assert.equal(await usGmail.locator("svg").count(),1);
  for (const start of ["/og-run", "/console/indmoney-us"]) {
    for (const [status, message, fill] of [
      ["requesting", "Requesting run CSV… · 72 listings", "bg-yellow-50"],
      ["waiting", "CSV requested · Waiting for run file · 72 listings", "bg-yellow-50"],
      ["accepted", "CSV accepted · Revision #71 · 72 listings", "bg-emerald-50"],
      ["failed", "Could not request or check the run CSV.", "bg-red-100"],
    ]) {
      await page.goto(originForSelection+start+"?handoff="+status);
      const tile = page.locator("article").filter({has:page.getByRole("link",{name:"Get Technical and Fundamental parameters",exact:true})});
      await tile.getByText(message,{exact:true}).waitFor();
      assert.equal(await tile.count(),1);
      assert.ok((await tile.getAttribute("class")).split(" ").includes(fill));
      const running = status === "requesting" || status === "waiting";
      assert.equal(await tile.locator('svg[class*="animate-spin"]').count(), Number(running));
      assert.equal(await tile.locator("dd").innerText(), running ? "00:01:46" : "00:01:42");
      await page.getByRole("button",{name:"Advance a second"}).click();
      await tile.getByText(running ? "00:01:47" : "00:01:42", { exact:true }).waitFor();
      const merge = page.getByText("Stage 2 output",{exact:true}).locator("..");
      await merge.getByText("72 unique listings").waitFor();
      assert.match(await merge.getAttribute("class"), /bg-emerald-50/);
      await page.getByRole("button",{name:"Open next workflow"}).click();
      await tile.getByText("Select to wait for the 33-input CSV before Stage 3.",{exact:true}).waitFor();
      assert.ok((await tile.getAttribute("class")).split(" ").includes("bg-indigo-50"));
      assert.equal(await tile.locator("dd").innerText(), "—");
    }
  }
  const strategiesUrl = originForSelection + "/console/zerodha/test-strategies";
  await page.goto(strategiesUrl + "#india-workflow");
  const strategies = page.getByRole("button", { name:"Strategies", exact:true });
  await strategies.click();
  const visibility = label => page.getByRole("menuitemcheckbox", { name:label, exact:true });
  for (const title of ["OG Strategy", "Swing Playbooks Strategy", "Bottom Fishing Strategy"]) {
    assert.equal(await visibility(title).getAttribute("aria-checked"), "true");
    await visibility(title).click();
    await page.getByRole("heading", { name:title, exact:true }).waitFor({ state:"hidden" });
  }
  await page.getByText("Select a strategy from the Strategies menu to show it here.").waitFor();
  await page.keyboard.press("Escape");
  await page.getByRole("link", { name:"My Zerodha Portfolio" }).click();
  await strategies.waitFor({state:"detached"});
  assert.equal(await page.getByRole("button", { name:"Add strategy", exact:true }).count(), 0);
  await page.getByRole("link", { name:"Rebalance", exact:true }).click();
  await page.getByRole("button", { name:"Add strategy", exact:true }).click();
  const template = page.getByRole("region", { name:"New Strategy", exact:true });
  await template.getByRole("heading", { name:"1 · Sync portfolio" }).waitFor();
  assert.equal(await template.getByRole("heading", { name:"Swing Scan", exact:true }).count(), 0);
  await template.getByRole("button", { name:"Sync Kite Portfolio actions" }).click();
  await page.getByRole("menuitem", { name:"Sync Now" }).click();
  await template.getByText("21", { exact:true }).waitFor();
  for (const [label, choice] of [["Add Screeners", "Swing Scan"], ["Add Scorecards", "CSV Scorecard"]]) {
    await template.getByRole("button", { name:label }).click();
    const dialog = page.getByRole("dialog", { name:label });
    const option = dialog.getByRole("checkbox", { name:choice });
    await option.click();
    await option.and(page.locator(":checked")).waitFor();
    await dialog.getByRole("button", { name:"Close" }).click();
    await template.getByRole("heading", { name:choice, exact:true }).waitFor();
  }
  await template.getByRole("button", { name:"View Final Basket" }).click();
  await page.getByRole("dialog", { name:/New Strategy.*Final Basket/ }).getByText("This strategy template has no saved basket.").waitFor();
  await page.reload();
  await template.getByRole("heading", { name:"CSV Scorecard", exact:true }).waitFor();
  await strategies.click();
  assert.equal(await visibility("New Strategy").getAttribute("aria-checked"), "true");
  assert.equal(await visibility("OG Strategy").getAttribute("aria-checked"), "false");
  await visibility("OG Strategy").click();
  await page.getByRole("heading", { name:"OG Strategy", exact:true }).waitFor();
  const secondBrowser = await browser.newPage();
  try {
    await secondBrowser.goto(strategiesUrl + "#india-workflow");
    await secondBrowser.getByRole("region", { name:"New Strategy", exact:true }).getByRole("heading", { name:"CSV Scorecard", exact:true }).waitFor();
    await secondBrowser.getByRole("button", { name:"Strategies", exact:true }).click();
    assert.equal(await secondBrowser.getByRole("menuitemcheckbox", { name:"Swing Playbooks Strategy" }).getAttribute("aria-checked"), "false");
  } finally {
    await secondBrowser.close();
  }
  await page.goto(strategiesUrl + "?owner=8#india-workflow");
  await page.getByRole("heading", { name:"Swing Playbooks Strategy", exact:true }).waitFor();
  assert.equal(await template.count(), 0);
  await page.goto(originForSelection + "/console/indmoney-us/test-strategies#us-workflow");
  await page.getByRole("link", { name:"My IndMoney Portfolio" }).waitFor();
  await strategies.click();
  assert.equal(await visibility("OG Strategy").getAttribute("aria-checked"), "true");
  assert.equal(await visibility("Swing Playbooks Strategy").count(), 0);
  await page.keyboard.press("Escape");
  assert.equal(await template.count(), 0);
  await page.getByRole("button", { name:"Add strategy", exact:true }).click();
  await template.getByRole("button", { name:"Sync IndMoney Portfolio actions", exact:true }).waitFor();
  await template.getByRole("button", { name:"Add Screeners" }).click();
  const usChoices = page.getByRole("dialog", { name:"Add Screeners" });
  const usSwing = usChoices.getByRole("checkbox", { name:"Swing Scan", exact:true });
  await usSwing.click();
  await usSwing.and(page.locator(":checked")).waitFor();
  assert.equal(await usChoices.getByRole("checkbox", { name:"Bottom Fishing Screener", exact:true }).count(), 0);
  await usChoices.getByRole("button", { name:"Close" }).click();
  await template.getByRole("heading", { name:"Swing Scan", exact:true }).waitFor();
  console.log("PASS shared strategy visibility and isolated broker templates.");
  for (const [start, broker] of [["/og-run", "zerodha"], ["/console/indmoney-us", "indmoney-us"]]) {
    await page.goto(originForSelection+start);
    const parameters = page.getByRole("link",{name:"Get Technical and Fundamental parameters",exact:true});
    const stage2 = page.getByRole("heading",{name:"2 · Screeners",exact:true}).locator("..");
    const add = stage2.getByRole("link",{name:"Add Screener",exact:true});
    await add.waitFor();
    assert.match(await add.getAttribute("href"), new RegExp("^/console/" + broker + "/screener-library"));
    const parametersTile = stage2.getByRole("article").filter({has:parameters});
    assert.equal(await parametersTile.locator("xpath=following-sibling::*[1]").getByRole("link",{name:"Add Screener",exact:true}).count(),1);
    assert.equal(await stage2.locator(":scope > :last-child").getByRole("link",{name:"Add Screener",exact:true}).count(),1);
    await parameters.click();
    await page.waitForURL("**/console/"+broker+"/screener-parameters#run-42");
    await page.getByRole("heading",{name:"Run #42"}).waitFor();
    assert.deepEqual(await page.getByRole("group",{name:"CSV lists"}).getByRole("button").allTextContents(),
      ["Current Portfolio (1)","CSV Screener (2)","Swing Scan (1)","Bottom Fishing (1)"]);
    assert.equal(await page.getByRole("link",{name:"Held example",exact:true}).count(),1);
    await page.getByRole("button",{name:"Swing Scan (1)",exact:true}).click();
    await page.getByRole("link",{name:"Swing example",exact:true}).waitFor({state:"hidden"});
    await page.getByRole("button",{name:"Paste CSV",exact:true}).click();
    await page.getByLabel("CSV content").fill("Name,Symbol\nHeld example,HELD");
    await page.getByRole("button",{name:"Save CSV",exact:true}).click();
    await page.getByText(/Stage 3 input revision #71/).waitFor();
    await page.reload();
    await page.getByText(/Stage 3 input revision #71/).waitFor();
  }
  for (const broker of ["zerodha", "indmoney-us"]) {
    await page.goto(originForSelection+`/console/${broker}/test-selection`);
    const rules = page.getByRole("region",{name:"Rule Based Scorecards",exact:true});
    await rules.waitFor();
    const threat = rules.locator("xpath=following-sibling::*[1]").getByRole("article",{name:"Threat Analysis",exact:true});
    await threat.getByRole("link",{name:"Threat Analysis / Exit Analysis",exact:true}).waitFor();
    assert.equal(await rules.getByRole("article",{name:"Threat Analysis",exact:true}).count(),0);
  }
  console.log("PASS Stage 2 Add Screener and Stage 3 Threat Analysis placement in both markets.");
  await page.goto(originForSelection+"/console/zerodha/test-selection");
  const selectionGroup = label => page.getByRole("checkbox",{name:"Include all "+label+" in next run",exact:true});
  const member = label => page.getByRole("checkbox",{name:"Include "+label+" in next run",exact:true});
  await selectionGroup("AI based Screeners").uncheck();
  assert.equal(await member("Swing Scan").isChecked(), false);
  await selectionGroup("Rule based Screeners").uncheck();
  assert.equal(await member("CSV Screener").isChecked(), false);
  await member("CSV Screener").check();
  assert.equal(await selectionGroup("Rule based Screeners").getAttribute("aria-checked"), "mixed");
  await selectionGroup("AI based Scorecards").uncheck();
  assert.equal(await member("Technical Scan").isChecked(), false);
  await selectionGroup("Rule Based Scorecards").uncheck();
  assert.equal(await member("CSV Scorecard").isChecked(), false);
  assert.equal(await member("Bottom Fishing Scorecard").isChecked(), false);
  await page.waitForFunction(()=>Object.entries(localStorage).some(([key,value])=>key.endsWith("/india/workflow-selection")
    && JSON.parse(value).excluded.includes("card/csv-scorecard")));
  await page.reload();
  await member("CSV Scorecard").waitFor();
  await page.waitForFunction(()=>Array.from(document.querySelectorAll("input")).some(input=>input.getAttribute("aria-label")==="Include CSV Scorecard in next run"&&!input.disabled&&!input.checked));
  assert.equal(await member("CSV Screener").isChecked(), true);
  assert.equal(await selectionGroup("Rule based Screeners").getAttribute("aria-checked"), "mixed");
  await page.goto(originForSelection+"/console/indmoney-us/test-selection");
  await member("CSV Scorecard").waitFor();
  assert.equal(await member("CSV Scorecard").isChecked(), true);
  await selectionGroup("Rule Based Scorecards").uncheck();
  assert.equal(await member("Bottom Fishing Scorecard").isChecked(), false);
  await page.goto("http://127.0.0.1:"+server.address().port+"/gpt-output-2");
  const freshTab = page.getByRole("button",{name:"Fresh Scan",exact:true});
  const heldTab = page.getByRole("button",{name:"Current Portfolio",exact:true});
  await page.getByRole("link",{name:"Example",exact:true}).waitFor();
  const freshScanWait = page.getByRole("region",{name:"Runs waiting for Screener.in captures"});
  await freshScanWait.waitFor();
  await page.evaluate(() => {
    sessionStorage.freshScanReadFailure = "true";
    document.dispatchEvent(new Event("visibilitychange"));
  });
  const retryRequests = page.getByRole("button",{name:"Retry requests",exact:true});
  await retryRequests.waitFor();
  assert.equal(await freshScanWait.isVisible(), true);
  await page.evaluate(() => {
    sessionStorage.removeItem("freshScanReadFailure");
    sessionStorage.freshScanPublished = "true";
  });
  await retryRequests.click();
  await page.getByRole("link",{name:"Latest example",exact:true}).waitFor();
  await freshScanWait.waitFor({state:"hidden"});
  assert.equal(await retryRequests.count(), 0);
  assert.equal(await page.getByLabel("Saved CSV").inputValue(),"");
  await page.getByText(/Data as of 4 Dec 2026/).waitFor();
  await heldTab.click();
  const table = page.getByRole("table");
  await table.getByRole("link",{name:"Active HAL",exact:true}).waitFor();
  assert.equal(await table.getByRole("link",{name:"Example",exact:true}).count(),0);
  assert.equal(await table.getByRole("img",{name:"Active holding"}).count(),2);
  await table.getByRole("button",{name:"Name",exact:true}).click();
  await table.getByRole("button",{name:"Name",exact:true}).click();
  assert.match((await table.locator("tbody tr").first().innerText()), /^Active/);
  await freshTab.click();
  await page.getByText("Unmatched row",{exact:true}).waitFor({state:"hidden"});
  await heldTab.click();
  await page.getByText("Select a list to view its stocks.").waitFor();
  await page.goto("http://127.0.0.1:"+server.address().port+"/console/zerodha");
  await page.getByRole("region",{name:"BFS"}).getByRole("link",{name:"Add Screener"}).click();
  await page.getByRole("heading",{name:"Swing Scan"}).waitFor();
  assert.equal(await page.getByLabel("Stage 2 board").inputValue(),"bfs");
  const swing=page.getByRole("article").filter({hasText:"Swing Scan"});
  await swing.getByRole("button",{name:"Add Screener"}).click();
  await swing.getByText("Added to Bottom Fishing").waitFor();
  await page.getByRole("link",{name:"Back to Bottom Fishing · Stage 2"}).click();
  await page.getByRole("region",{name:"BFS"}).getByRole("link",{name:/Swing Scan/}).waitFor();
  await page.getByRole("region",{name:"OG"}).getByRole("link",{name:"Add Screener"}).click();
  const upstoxCard = page.getByRole("article").filter({has:page.getByRole("heading",{name:"Bottom Fishing (Upstox)",exact:true})});
  await upstoxCard.getByRole("link",{name:"Open Upstox screener",exact:true}).click();
  await page.waitForURL("**/console/zerodha/bottom-fishing/upstox");
  await page.goBack();
  await upstoxCard.getByRole("button",{name:"Add Screener",exact:true}).click();
  await upstoxCard.getByText("Added to OG Strategy",{exact:true}).waitFor();
  const bulkCard = page.getByRole("article").filter({has:page.getByRole("heading",{name:"Bottom Fishing Screener 2",exact:true})});
  await bulkCard.getByRole("button",{name:"Add Screener",exact:true}).click();
  await bulkCard.getByText("Added to OG Strategy",{exact:true}).waitFor();
  await page.getByRole("link",{name:"Back to OG Strategy · Stage 2"}).click();
  const og = page.getByRole("region",{name:"OG"});
  const bfs = page.getByRole("region",{name:"BFS"});
  await og.getByRole("link",{name:"Bottom Fishing (Upstox)",exact:true}).waitFor();
  await og.getByRole("link",{name:"Bottom Fishing Screener 2",exact:true}).waitFor();
  assert.equal(await bfs.getByRole("link",{name:"Bottom Fishing (Upstox)",exact:true}).count(),0);
  await bfs.getByRole("link",{name:"Add Screener",exact:true}).click();
  await upstoxCard.getByRole("button",{name:"Add Screener",exact:true}).click();
  await upstoxCard.getByText("Added to Bottom Fishing",{exact:true}).waitFor();
  await bulkCard.getByRole("link",{name:"Open Screener 2",exact:true}).click();
  assert.equal(await page.getByRole("button",{name:"Run Screener 2"}).isDisabled(),true);
  await page.getByRole("button",{name:"Add Screener",exact:true}).click();
  await page.getByText("Added to Bottom Fishing",{exact:true}).waitFor();
  await page.getByRole("link",{name:"Back to Bottom Fishing · Stage 2"}).click();
  await bfs.getByRole("link",{name:"Bottom Fishing (Upstox)",exact:true}).waitFor();
  await bfs.getByRole("link",{name:"Bottom Fishing Screener 2",exact:true}).waitFor();
  await og.getByRole("link",{name:"Add Screener",exact:true}).click();
  await page.getByRole("link",{name:"Create New Screener"}).click();
  await page.getByLabel("Screener name").fill("Liquid stocks");
  await page.getByLabel("Short description").fill("Price threshold");
  await page.getByLabel("Screening query").fill("Current price > 100");
  await page.getByRole("button",{name:"Save and add to OG Strategy"}).click();
  await page.getByRole("heading",{name:"Liquid stocks"}).waitFor();
  await page.getByRole("button",{name:"Run screener"}).click();
  await page.getByRole("cell",{name:"NSE:ONE"}).waitFor();
  await page.reload();
  await page.getByRole("cell",{name:"One Company"}).waitFor();
  await page.getByRole("link",{name:"Back to OG Strategy · Stage 2"}).click();
  await page.getByRole("region",{name:"OG"}).getByRole("link",{name:/Liquid stocks/}).waitFor();
  assert.equal(await page.getByRole("region",{name:"BFS"}).getByRole("link",{name:/Liquid stocks/}).count(),0);
  const origin=new URL(page.url()).origin;
  await page.evaluate(()=>{const board=JSON.parse(sessionStorage.indiaboard);board.assigned.og.push("bottom");sessionStorage.indiaboard=JSON.stringify(board);});
  await page.goto(origin+"/og-run");
  const screeners=page.getByRole("heading",{name:"2 · Screeners"});
  await screeners.waitFor();
  const lane=screeners.locator("..");
  assert.deepEqual(await lane.locator(":scope > section > h4").allTextContents(),["AI based Screeners","Rule based Screeners"]);
  const swingTile=lane.getByRole("region",{name:"AI based Screeners"}).getByRole("article").filter({hasText:"Swing Scan"});
  const rules=lane.getByRole("region",{name:"Rule based Screeners"});
  const gmail = name => rules.locator("h4").getByRole("img",{name,exact:true});
  const idleGmail = gmail("Gmail: No Fresh Scan request sent for this run");
  await idleGmail.waitFor();
  assert.equal(await idleGmail.locator("svg").count(),1);
  const bottom=rules.getByRole("article").filter({has:page.getByRole("button",{name:"Bottom Fishing Screen actions",exact:true})});
  const csvDuringRun=rules.getByRole("article").filter({has:page.getByRole("button",{name:"CSV Screener actions",exact:true})});
  const custom=rules.getByRole("article").filter({hasText:"Liquid stocks"});
  assert.equal(await rules.getByRole("button",{name:"Merge contenders actions"}).count(),0);
  await lane.getByRole("button",{name:"Merge contenders actions"}).waitFor();
  for (const tile of [swingTile,bottom,custom,csvDuringRun]) {
    await tile.getByRole("img",{name:"queued"}).waitFor();
    assert.match(await tile.getAttribute("class"),/bg-sky-50/);
  }
  const screenPath="/console/zerodha/bottom-fishing/screen?strategy=og";
  assert.equal(await bottom.getByRole("link",{name:/Bottom Fishing Screen/}).getAttribute("href"),screenPath+"&view=output");
  await bottom.getByRole("button",{name:"Bottom Fishing Screen actions"}).click();
  const ruleTabs = [["Inputs","inputs"],["Data Coverage","coverage"],["Rules & Filters","rules"],["Results","output"],
    ["Stock Flow","flow"],["Run Details","duration"],["History","history"]];
  assert.deepEqual(await page.getByRole("menuitem").allTextContents(),["Open Stage",...ruleTabs.map(([name])=>name),"Run This Stage"]);
  for(const [name,view] of ruleTabs) {
    assert.equal(await page.getByRole("menuitem",{name,exact:true}).getAttribute("href"),screenPath+"&view="+view);
  }
  assert.equal(await page.getByRole("menuitem",{name:"Run This Stage",exact:true}).getAttribute("href"),screenPath+"&view=duration#run-stage");
  await page.keyboard.press("Escape");
  await page.evaluate(()=>{window.gmailStatus="sent";});
  await page.getByRole("button",{name:"Complete sync"}).click();
  await gmail("Gmail: Fresh Scan request sent").locator("svg.lucide-check").waitFor();
  for (const tile of [swingTile,bottom]) {
    await tile.getByText("(Running)",{exact:true}).waitFor();
    assert.match(await tile.getAttribute("class"),/bg-yellow-50/);
  }
  await csvDuringRun.getByRole("img",{name:"completed",exact:true}).waitFor();
  await csvDuringRun.getByText("04 Dec 23:37",{exact:true}).waitFor();
  assert.deepEqual(await csvDuringRun.locator("dt").allTextContents(),["Last Scan","LLMs Used","Stocks recommended","Input Parameters","Duration"]);
  assert.deepEqual(await csvDuringRun.locator("dd").allTextContents(),["04 Dec 23:37","GPT Scheduler","37","33","00:02:35"]);
  assert.equal(await csvDuringRun.getByRole("link",{name:"View Screener Output"}).count(),0);
  await csvDuringRun.getByRole("button",{name:"Expand CSV Screener details"}).click();
  assert.match(await csvDuringRun.getAttribute("class"),/bg-emerald-50/);
  assert.match(await csvDuringRun.getByRole("link",{name:"View Screener Output"}).getAttribute("href"),/record=73/);
  assert.match(await swingTile.getAttribute("class"),/bg-yellow-50/);
  await page.evaluate(()=>{window.screenStatus="completed";window.gmailStatus="processed";});
  await gmail("Gmail: Fresh Scan request fully processed").locator("svg.lucide-check-check").waitFor();
  await bottom.getByText("4",{exact:true}).waitFor();
  assert.deepEqual(await bottom.locator("dt").allTextContents(),["Last Scan","LLMs Used","Stocks recommended","Input Parameters","Duration"]);
  assert.equal(await bottom.locator("dd").first().innerText(),"29 Nov 14:28");
  await bottom.getByRole("button",{name:"Expand Bottom Fishing Screen details"}).click();
  assert.match(await bottom.locator("dd").nth(5).innerText(),/15:30:00/);
  assert.match(await bottom.locator("dd").nth(6).innerText(),/14:28:00/);
  assert.match(await bottom.getAttribute("class"),/bg-emerald-50/);
  assert.match(await swingTile.getAttribute("class"),/bg-yellow-50/);
  console.log("PASS Fresh Scan Gmail states in India and the grey Gmail icon in US.");
  console.log("PASS Stage 2 waiting colours, parallel running tiles, and independent completion.");
  await page.goto(origin+"/og-run?without-csv=1");
  await csvDuringRun.getByRole("button",{name:"Expand CSV Screener details"}).click();
  await csvDuringRun.getByText("No CSV uploaded.",{exact:true}).waitFor();
  await csvDuringRun.getByRole("img",{name:"skipped · Skipped",exact:true}).waitFor();
  assert.equal(await csvDuringRun.getByRole("link",{name:"View Screener Output"}).count(),0);
  await page.goto(origin+"/inputs?card=technical");
  const group=page.getByRole("group",{name:"Swing Scan"});
  await group.getByRole("checkbox",{name:/Run #15/}).waitFor();
  assert.equal(await group.getByRole("checkbox").count(),6);
  await group.getByRole("checkbox",{name:/Run #14/}).check();
  await group.getByRole("checkbox",{name:/Run #15/}).uncheck();
  assert.equal(await group.getByRole("checkbox",{name:/automatically/}).isChecked(),false);
  await page.getByRole("button",{name:"Save inputs"}).click();
  await page.getByText("Scorecard inputs saved.").waitFor();
  await page.reload();
  assert.equal(await group.getByRole("checkbox",{name:/Run #14/}).isChecked(),true);
  await page.goto(origin+"/inputs?card=rebalance");
  assert.equal(await group.getByRole("checkbox",{name:/Run #14/}).isChecked(),false);
  assert.equal(await group.getByRole("checkbox",{name:/Run #15/}).isChecked(),true);
  await page.goto(origin+"/console/indmoney-us/screener-library");
  await page.getByRole("heading",{name:"Swing Scan",exact:true}).waitFor();
  assert.equal(await page.getByRole("heading",{name:"Bottom Fishing (Upstox)",exact:true}).count(),0);
  const usScreener=page.getByRole("article").filter({has:page.getByRole("heading",{name:"Bottom Fishing Screener",exact:true})});
  await usScreener.getByRole("button",{name:"Add Screener"}).click();
  await usScreener.getByText("Added to IndMoney US").waitFor();
  await usScreener.getByRole("link",{name:"Bottom Fishing Screener"}).click();
  await page.getByRole("button",{name:"Run screener"}).click();
  await page.getByRole("cell",{name:"NASDAQ:USONE"}).waitFor();
  assert.equal(await page.getByRole("cell",{name:"18.10%"}).count(),1);
  await page.getByRole("link",{name:"Back to IndMoney US · Stage 2"}).click();
  await screeners.waitFor();
  const usLane=screeners.locator("..");
  assert.deepEqual(await usLane.locator(":scope > section > h4").allTextContents(),["AI based Screeners","Rule based Screeners"]);
  await usLane.getByRole("region",{name:"AI based Screeners"}).getByRole("button",{name:"Swing Scan actions"}).waitFor();
  const usRules=usLane.getByRole("region",{name:"Rule based Screeners"});
  await usRules.getByRole("button",{name:"Expand Bottom Fishing Screener details"}).click();
  await usRules.getByText("completed · 4 matches").waitFor();
  await usRules.getByRole("button",{name:"Strategy Risk & Horizon",exact:true}).waitFor();
  await usRules.getByRole("article").filter({
    has:page.getByRole("button",{name:"Bottom Fishing Screener actions",exact:true}),
  }).getByRole("link",{name:/Bottom Fishing Screener/}).click();
  assert.equal(new URL(page.url()).searchParams.get("sequence"),"42");
  await page.getByRole("cell",{name:"US Company"}).waitFor();
  assert.equal(await page.getByRole("button",{name:"Run screener"}).count(),0);
  await page.getByRole("link",{name:"Edit Columns"}).click();
  await page.getByRole("checkbox",{name:"Prior 20-session low (USD)",exact:true}).check();
  await page.getByRole("button",{name:"Save columns"}).click();
  await page.getByRole("columnheader",{name:"Prior 20-session low (USD)"}).waitFor();
  assert.equal(new URL(page.url()).searchParams.get("sequence"),"42");
  await page.getByRole("link",{name:"Stock Flow",exact:true}).click();
  await page.getByRole("cell",{name:"Gap Company"}).waitFor();
  await page.getByText("Missing query evidence (1)").click();
  await page.getByRole("cell",{name:"Nasdaq · HTTP 429"}).waitFor();
  await page.getByRole("link",{name:"History",exact:true}).click();
  await page.getByRole("link",{name:/#110$/}).click();
  await page.getByText("Saved run #110",{exact:true}).waitFor();
  assert.equal(await page.getByRole("button",{name:"Run screener"}).count(),0);
  for (const {country, board, exchange, legacy} of [
    {country:"india",board:"/console/zerodha",exchange:"NSE",legacy:"Bottom Fishing Screen"},
    {country:"us",board:"/console/indmoney-us/test-standalone",exchange:"NASDAQ",legacy:"Bottom Fishing Screener"},
  ]) {
    await page.goto(origin + board);
    const lane = country === "india" ? page.getByRole("region",{name:"OG"}) : page.getByRole("region",{name:"Bottom Fishing Strategy"});
    await lane.getByRole("heading",{name:legacy,exact:true}).waitFor();
    const bulk = lane.getByRole("article").filter({has:page.getByRole("heading",{name:"Bottom Fishing Screener 2",exact:true})});
    await bulk.getByRole("button",{name:"Expand Bottom Fishing Screener 2 details"}).click();
    await bulk.getByText(/Awaiting verified data/).waitFor();
    assert.equal(await bulk.getByRole("button",{name:"Run Screener 2"}).isDisabled(),true);
    await bulk.getByRole("link",{name:"Bottom Fishing Screener 2",exact:true}).click();
    await page.getByRole("heading",{name:"Bottom Fishing Screener 2",exact:true}).waitFor();
    assert.equal(await page.getByRole("button",{name:"Run Screener 2"}).isDisabled(),true);
    assert.equal(await page.getByText("This verified edition has no matches.").count(),0);
    if (country === "india") {
      await page.evaluate(()=>{sessionStorage.indiabulkPending="1";});
      await page.reload();
      await page.getByRole("button",{name:"Request evaluation"}).click();
      await page.getByText("Evaluation requested for this session.").waitFor();
      assert.equal(await page.getByRole("link",{name:"View receipt #61"}).count(),0);
    }
    await page.evaluate(country=>{sessionStorage[country+"bulkReady"]="1";},country);
    await page.reload();
    await page.getByRole("cell",{name:exchange+":BULKTEST"}).waitFor();
    await page.getByRole("button",{name:"Run Screener 2"}).click();
    await page.getByRole("link",{name:"View receipt #61"}).waitFor();
    await page.getByRole("link",{name:"Inputs",exact:true}).click();
    await page.getByText("Rule version · bulk-v1").waitFor();
    await page.getByRole("link",{name:"History",exact:true}).click();
    await page.getByRole("link",{name:"#61",exact:true}).click();
    await page.getByRole("heading",{name:"Saved screen #61",exact:true}).waitFor();
    assert.equal(await page.getByRole("button",{name:"Run Screener 2"}).count(),0);
  }
  for (const {country, board, symbol, second} of [
    {country:"india",board:"/console/zerodha",symbol:"NSE:INFY",second:"BSE:500325"},
    {country:"us",board:"/console/indmoney-us/test-standalone",symbol:"NASDAQ:AAPL",second:"NYSE:JPM"},
  ]) {
    await page.evaluate(country=>{sessionStorage[country+"privateBulk"]="1";},country);
    await page.goto(origin+board);
    const lane = country === "india" ? page.getByRole("region",{name:"OG"}) : page.getByRole("region",{name:"Bottom Fishing Strategy"});
    const bulk = lane.getByRole("article").filter({has:page.getByRole("heading",{name:"Bottom Fishing Screener 2",exact:true})});
    await bulk.getByRole("button",{name:"Expand Bottom Fishing Screener 2 details"}).click();
    await bulk.getByText(/Private watchlist · 0 listings/).waitFor();
    assert.equal(await bulk.getByRole("button",{name:"Run Screener 2"}).isDisabled(),true);
    await bulk.getByRole("link",{name:"Bottom Fishing Screener 2",exact:true}).click();
    await page.getByRole("heading",{name:"Private watchlist",exact:true}).waitFor();
    assert.equal(await page.getByRole("button",{name:"Add Screener",exact:true}).count(),0);
    await page.getByText("Edit watchlist",{exact:true}).click();
    const symbols=page.getByLabel("Watchlist symbols");
    await symbols.fill(Array.from({length:21},(_,i)=>"NSE:"+i).join(","));
    await page.getByRole("button",{name:"Save watchlist"}).click();
    await page.getByText("Enter between 1 and 20 distinct symbols.").waitFor();
    await symbols.fill(`${symbol.toLowerCase()}, ${second}\n${symbol}`);
    await page.getByRole("button",{name:"Save watchlist"}).click();
    await page.getByText("Private watchlist saved.").waitFor();
    assert.equal(await symbols.inputValue(),`${symbol}, ${second}`);
    await page.getByRole("button",{name:"Run Screener 2"}).click();
    await page.getByRole("cell",{name:symbol,exact:true}).waitFor();
    await page.getByText("1 matched · 1 rejected · 0 unresolved").waitFor();
    await page.getByRole("link",{name:"History",exact:true}).click();
    await page.getByRole("cell",{name:"Private watchlist",exact:true}).waitFor();
    await page.getByRole("link",{name:"#71",exact:true}).click();
    await page.getByRole("heading",{name:"Saved screen #71",exact:true}).waitFor();
    assert.equal(await page.getByRole("button",{name:"Save watchlist"}).count(),0);
    await page.evaluate(country=>{delete sessionStorage[country+"privateBulk"];},country);
  }
  console.log("PASS owner-private India and US watchlist editing, verified results and receipt labels.");
  console.log("PASS separate India and US bulk tiles, readiness, runs, inputs and immutable history receipts.");
  console.log("PASS IndMoney US assignment, standalone run, and saved workflow results.");
  console.log("PASS independent per-card choices across five screener runs and reload.");
  console.log("PASS both board entry points, built-ins, cross-assignment, custom creation, results and reload.");
  const csvBoard = await browser.newPage();
  for (const board of ["/console/zerodha", "/console/indmoney-us/test-standalone"]) {
    await csvBoard.goto(origin + board);
    const tile = csvBoard.getByRole("article").filter({has:csvBoard.getByRole("link",{name:"CSV Screener",exact:true})}).first();
    assert.equal(await tile.getByRole("button",{name:"Remove CSV Screener from strategy"}).count(),1);
    await tile.getByRole("button",{name:"Expand CSV Screener details"}).click();
    await tile.getByRole("link",{name:"GPT inject Screener output 2",exact:true}).waitFor();
    assert.equal(await tile.getByRole("button",{name:/^(Upload CSV|Replace CSV|Remove Screener)$/}).count(),0);
    assert.equal(await tile.getByRole("link",{name:"Upload History",exact:true}).count(),0);
  }
  for (const {market,strategy} of [{market:"zerodha",strategy:"og"},{market:"indmoney-us",strategy:"bfs"}]) {
    await csvBoard.goto(origin + "/console/" + market + "/screener-library?strategy=" + strategy);
    const card = csvBoard.getByRole("article").filter({has:csvBoard.getByRole("link",{name:"CSV Screener",exact:true})});
    await card.getByRole("button",{name:"CSV Screener actions"}).click();
    const menu = csvBoard.getByRole("menu");
    assert.deepEqual(await menu.getByRole("menuitem").allTextContents(),["Open stage","Remove"]);
    assert.match(await menu.getByRole("menuitem",{name:"Remove"}).getAttribute("class"),/text-red-/);
    if (market==="zerodha") await menu.getByRole("menuitem",{name:"Remove"}).click();
    else {
      await csvBoard.keyboard.press("Escape");
      await card.getByRole("button",{name:"Remove CSV Screener from strategy"}).click();
    }
    await card.getByRole("button",{name:"Add Screener"}).waitFor();
    await csvBoard.reload();
    await card.getByRole("button",{name:"Add Screener"}).click();
    await card.getByRole("button",{name:"Remove CSV Screener from strategy"}).waitFor();
  }
  await csvBoard.goto(origin + "/csv-scorecard");
  await csvBoard.getByText("Stage 2 CSV · frozen.csv · 2 records", {exact:true}).click();
  await csvBoard.getByRole("cell",{name:"Preserve this cell",exact:true}).waitFor();
  assert.equal(await csvBoard.getByRole("link",{name:"Example",exact:true}).getAttribute("href"),
    "https://www.tradingview.com/chart/?symbol=NSE%3AHAL");
  assert.equal(await csvBoard.getByRole("columnheader").count(),3);
  for (const { market, strategy, ticker } of [
    {market:"zerodha",strategy:"og",ticker:"HAL"}, {market:"indmoney-us",strategy:"bfs",ticker:"AAPL"},
  ]) {
    const root = origin + "/console/" + market + "/screener-library";
    await csvBoard.goto(root + "?strategy=" + strategy);
    await csvBoard.getByRole("link",{name:"CSV Screener",exact:true}).click();
    await csvBoard.getByText("No CSV uploaded.").waitFor();
    const picker = csvBoard.waitForEvent("filechooser");
    await csvBoard.getByRole("button",{name:"Upload CSV",exact:true}).click();
    await (await picker).setFiles({name:market+".csv",mimeType:"text/csv",buffer:Buffer.from("Ticker,Custom Cap\n"+ticker+",25\n")});
    await csvBoard.getByRole("link",{name:"View Column Mapping"}).click();
    await csvBoard.getByRole("group",{name:"Custom Cap"}).getByLabel("Field").selectOption("market_cap");
    await csvBoard.getByRole("button",{name:"Apply column mapping"}).click();
    await csvBoard.getByText("Column mapping applied.").waitFor();
    const csvTabs = csvBoard.getByRole("navigation",{name:"Screener sections"});
    await csvTabs.getByRole("link",{name:"Run Details",exact:true}).click();
    await csvBoard.getByRole("button",{name:"Run This Stage",exact:true}).click();
    await csvBoard.getByText("Stage run requested.",{exact:true}).waitFor();
    await csvTabs.getByRole("link",{name:"Results",exact:true}).click();
    await csvBoard.getByRole("cell",{name:new RegExp(":"+ticker+"$")}).waitFor();
    await csvBoard.reload();
    await csvBoard.getByRole("cell",{name:new RegExp(":"+ticker+"$")}).waitFor();
    await csvBoard.getByRole("navigation",{name:"Screener sections"}).getByRole("link",{name:"Inputs",exact:true}).click();
    await csvBoard.getByRole("button",{name:"Clear Imported Data"}).click();
    await csvBoard.getByText("No CSV uploaded.").waitFor();
    await csvBoard.getByRole("link",{name:"Upload History"}).click();
    await csvBoard.getByRole("button",{name:"Reuse import"}).click();
    await csvBoard.getByRole("navigation",{name:"Screener sections"}).getByRole("link",{name:"Inputs",exact:true}).click();
    await csvBoard.getByRole("button",{name:"Replace CSV"}).waitFor();
    await csvBoard.getByRole("button",{name:"Remove Screener"}).click();
    await csvBoard.getByRole("button",{name:"Add Screener",exact:true}).click();
    await csvBoard.getByRole("button",{name:"Replace CSV"}).waitFor();
  }
  console.log("PASS CSV catalogue membership, file upload, mapping, output, reload, history, clear and re-add for India OG and US BFS.");
} finally { await browser?.close(); server.close(); }
