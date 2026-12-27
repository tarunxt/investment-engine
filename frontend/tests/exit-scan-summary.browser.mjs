import assert from "node:assert/strict";
import {build} from "esbuild";
import {chromium} from "playwright";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";
import {readFile} from "node:fs/promises";
import {resolve} from "node:path";

const cssPath = resolve("app/globals.css");
const css = (await postcss([tailwind({base:process.cwd()})]).process(await readFile(cssPath,"utf8"),{from:cssPath})).css;
const bundle = await build({stdin:{resolveDir:process.cwd(),loader:"tsx",contents:`
import React from "react"; import {createRoot} from "react-dom/client";
import {ExitScanSummaryTiles,HoldingTechnicalReferences} from "./app/console/_components/broker/ExitScanSummaryTiles";
const fixtureRoot = createRoot(document.getElementById("root"));
window.renderFixture = (market, mode, scenario) => {
  document.documentElement.classList.toggle("dark",mode==="dark");
  const now="2026-12-28T06:00:00Z", bar="2026-12-24T10:00:00Z";
  const listing=market==="india"?"NSE:FIXTURE":"NASDAQ:FIXTURE";
  const proposal={listing,identity:"exact",market,review_only:true,basis:"verified-basis",card:"csv-scorecard",bar_revision:"verified-fixture-revision",
    source_url:"https://example.test/reference",decision_at:bar,received_at:bar,status:"Shadow support",support:100,resistance:120,atr14:"3",last_completed_close:110};
  const row={listing,identity:"exact",units:1,technical_status:"Evidence Pending",active_level:null,verified_ltp:null,
    shadow_proposals:{proposals:{"csv-scorecard":proposal}}};
  const last={trigger:"periodic",status:scenario==="partial"?"partial":"completed",published_at:"2026-12-28T05:00:00Z",claimed_at:"2026-12-28T04:30:00Z",result_digest:"proof",
    holdings_expected:1,holdings_quality:{complete:scenario==="partial"?0:1,provisional:scenario==="partial"?1:0,unassessed:0},
    expected:1,evidence_rows:1,research_rows:1};
  if(scenario==="news") Object.assign(last,{assessment_type:"News-based LLM assessment",evidence_rows:0,holdings_quality:{complete:0,provisional:1,unassessed:0},
    holdings_news_coverage:{"News reviewed — material adverse news found":1,"News reviewed — no material adverse news found":0,"Partial news coverage":0,"News unavailable / unassessed":0},
    holdings_recommendation_counts:{"No Exit Signal":0,"Monitor":0,"Urgent Exit Review":1,"Unverified":0}});
  const running={trigger:"periodic",status:"running",claimed_at:"2026-12-28T05:50:00Z",expected:1,evidence_rows:0,research_rows:1};
  const technical={observed_at:now,status:"Blocked",worker_enabled:true,recovery_contained:scenario==="blocked",
    blocker:"Fixture only: worker not qualified",current_reviewed_levels:0,fresh_observations:0,session_reference:{state:"Market Closed",source:"Fixture saved calendar"}};
  if(scenario==="active"){technical.status="Active";technical.fresh_observations=1;technical.current_reviewed_levels=1;technical.session_reference.state="Open";row.verified_ltp=105;row.active_level=100;}
  const data={market,capture_valid:true,expected_holdings:1,reconciled_holdings:1,captured_at:bar,rows:[row],events:[],
    technical,threat:{periodic:{observed_at:now,receipt:scenario==="running"?running:last,last_publication:last,publication_matches_capture:true,publication_urgent_holdings:0,next_scheduled_run:"2026-12-28T08:30:00Z"}}};
  fixtureRoot.render(<main className="p-3" data-scenario={scenario} data-market={market} data-theme={mode}>
    <ExitScanSummaryTiles data={scenario==="unavailable"?null:data} market={market} failure={scenario==="unavailable"?"Read unavailable":undefined}/>
    <section id="exit-technical-detail" className="mt-8"><HoldingTechnicalReferences row={row} market={market} observedAt={now}/></section>
    <section id="exit-threat-detail" style={{marginTop:"100px",height:"650px"}}>Threat detail</section></main>);
};`},bundle:true,write:false,format:"iife",jsx:"automatic"});
const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE||undefined,args:["--no-sandbox"]});
try {
  const page=await browser.newPage();
  await page.route("**/*", route=>route.abort());
  await page.setContent('<html><head><style>'+css+'</style></head><body><div id="root"></div></body></html>');
  await page.addScriptTag({content:bundle.outputFiles[0].text});
  for(const market of ["india","us"]) for(const theme of ["light","dark"]) for(const width of [390,1440]) {
    await page.setViewportSize({width,height:900});
    for(const scenario of ["blocked","running","partial","active","unavailable","news"]) {
      await page.evaluate(([m,t,s])=>window.renderFixture(m,t,s),[market,theme,scenario]);
      await page.locator(`main[data-scenario="${scenario}"][data-market="${market}"][data-theme="${theme}"]`).waitFor();
      const technical=page.getByRole("article",{name:"Live Technical Stop-Loss Monitor"});
      const threat=page.getByRole("article",{name:"Threat-Based Exit Scan"});
      await technical.waitFor(); await threat.waitFor();
      const expected=scenario==="unavailable"?"Evidence Pending":scenario==="active"?"Live":scenario==="blocked"?"Monitoring Blocked":"Market Closed";
      await technical.getByRole("status").filter({hasText:expected}).waitFor();
      const state=scenario==="unavailable"?"Unavailable":scenario==="running"?"Running":scenario==="partial"?"Partial":"Published";
      await threat.getByRole("status").filter({hasText:state}).waitFor();
      const a=await technical.boundingBox(), b=await threat.boundingBox();
      if(width<1024) assert.ok(b.y>a.y+a.height-1); else assert.ok(Math.abs(a.y-b.y)<2 && b.x>a.x);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"no page overflow");
      if(scenario!=="unavailable") assert.ok((await technical.innerText()).includes("verified-fixture-revision"));
      if(scenario==="running") assert.ok((await threat.innerText()).includes("Last verified periodic publication · Published"));
      if(scenario==="news") {
        const counts=threat.getByLabel("Holding recommendation counts");
        await counts.waitFor();
        for (const label of ["No Exit Signal","Monitor","Urgent Exit Review","Unverified"]) await counts.getByText(label,{exact:false}).waitFor();
        assert.ok((await threat.innerText()).includes("News-based LLM assessment"));
        assert.ok(!(await threat.innerText()).includes("Complete evidence"));
      }
      if(scenario==="blocked") {
        await technical.getByRole("button",{name:"View detailed evidence"}).click();
        assert.ok(await page.locator("#exit-technical-detail").isVisible());
      }
    }
    console.log(market,theme,width,"6 scenarios passed");
  }
} finally {await browser.close()}
