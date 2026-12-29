import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {count, monitorStatus, periodicReceipts, periodicStatus, publicationQuality, newsPublicationCoverage, references, retainExitReferences, technicalMetrics, duration} from "../app/console/_components/broker/exitScanSummary.ts";

const now = "2026-12-28T06:00:00Z";
const bar = "2026-12-24T10:00:00Z";
const receipt = {trigger:"periodic",status:"completed",published_at:"2026-12-28T05:00:00Z",result_digest:"proof",holdings_expected:2,
  holdings_quality:{complete:2,provisional:0,unassessed:0},claimed_at:"2026-12-28T04:30:00Z"};
for (const market of ["india","us"]) {
  const listing = market === "india" ? "NSE:TEST" : "NASDAQ:TEST";
  const base = {listing,identity:"exact-fixture",units:1,technical_status:"Evidence Pending",active_level:null,verified_ltp:null};
  const proposal = {listing,identity:base.identity,market,review_only:true, basis:"verified-basis",card:"csv-scorecard",
    bar_revision:"verified-revision",source_url:"https://example.test/verified",decision_at:bar,received_at:bar,
    status:"Shadow support",support:100,resistance:120,atr14:"3",last_completed_close:110};
  const group = {proposals:{"csv-scorecard":proposal}};
  const data = {market,capture_valid:true,expected_holdings:2,reconciled_holdings:1,rows:[{...base,shadow_proposals:group},{...base,listing:"UNKNOWN",identity:null}],
    technical:{status:"Blocked",recovery_contained:true,worker_enabled:false,observed_at:now,current_reviewed_levels:0,fresh_observations:0},
    threat:{},events:[]};
  test(market+" preserves only the same authenticated capture through repeated temporary read failures",()=>{
    const snapshot = {...data,captured_at:now};
    const scope = `account:${market}:true`;
    assert.equal(retainExitReferences({scope,data:snapshot,error:false},scope,true),snapshot);
    assert.equal(retainExitReferences({scope,data:null,error:true,referenceSnapshot:snapshot},scope,true),snapshot);
    assert.equal(retainExitReferences({scope,data:snapshot,error:false},`other:${market}:true`,true),undefined);
    assert.equal(retainExitReferences({scope,data:snapshot,error:false},scope,false),undefined);
    assert.equal(retainExitReferences({scope,data:{...snapshot,capture_valid:false},error:false},scope,true),undefined);
    assert.equal(retainExitReferences(null,scope,true),undefined);
  });
  test(market+" contained, zero observations, verified references retained with partial membership",()=>{
    const m=technicalMetrics(data);
    assert.equal(m.reference,1); assert.equal(m.support,1); assert.equal(m.atr,1); assert.equal(m.close,1);
    assert.equal(m.fresh,0); assert.equal(m.stops,0); assert.equal(m.unassessed,2); assert.equal(m.urgent,0);
    assert.equal(monitorStatus(data.technical,true),"Monitoring Blocked");
    assert.notEqual(m.referenceAt,null);
  });
  test(market+" newest incomplete archive does not erase older verified metric; identities never cross",()=>{
    const fresh={...proposal,decision_at:"2026-12-27T00:00:00Z",received_at:"2026-12-27T00:00:00Z",support:null,status:"N/A",resistance:125};
    const r=references({...base,shadow_proposals:group,archive_references:{proposals:{"csv-scorecard":fresh}}},market,now);
    assert.equal(r.setups[0].support.value,100); assert.equal(r.setups[0].resistance.value,125);
    assert.equal(r.setups[0].support.proposal.decision_at,bar);
    assert.equal(references({...base,identity:"different",shadow_proposals:group},market,now).support,false);
    assert.equal(references({...base,shadow_proposals:{proposals:{"csv-scorecard":{...proposal,listing:"OTHER:TEST"}}}},market,now).support,false);
    assert.equal(references({...base,shadow_proposals:{proposals:{"csv-scorecard":{...proposal,received_at:"2026-12-29T00:00:00Z"}}}},market,now).support,false);
  });
  test(market+" off hours, disabled, restored canonical active and unavailable are distinct",()=>{
    assert.equal(monitorStatus({status:"Blocked",worker_enabled:true,session_reference:{state:"Market Closed"}},true),"Market Closed");
    assert.equal(monitorStatus({status:"Blocked",worker_enabled:false},true),"Monitoring Inactive");
    assert.equal(monitorStatus({status:"Partial",worker_enabled:true,fresh_observations:1},true),"Evidence Pending");
    assert.equal(monitorStatus({status:"Active",worker_enabled:true,fresh_observations:1},true),"Live");
    assert.equal(technicalMetrics({...data,capture_valid:false}).total,null);
    assert.equal(technicalMetrics(undefined).reference,null);
  });
}
test("periodic publication quality, queued/running/publishing and zero distinct from missing",()=>{
  assert.equal(periodicStatus(receipt),"Published");
  assert.equal(publicationQuality(receipt).assessed,2);
  assert.equal(periodicStatus({...receipt,trigger:"stage2"}),"Unavailable");
  for (const [status,label] of [["queued","Queued"],["running","Running"],["awaiting_publication","Publishing"],["failed","Failed"],["blocked","Blocked"],["partial","Partial"]]) {
    assert.equal(periodicStatus({...receipt,status}),label);
  }
  assert.equal(publicationQuality({...receipt,published_at:null}),null);
  assert.equal(periodicStatus({...receipt,holdings_quality:{complete:1,provisional:0,unassessed:1}}),"Partial");
  assert.equal(publicationQuality({...receipt,holdings_expected:0,holdings_quality:{complete:0,provisional:0,unassessed:0}}).assessed,0);
  assert.notEqual(periodicStatus({...receipt,holdings_expected:0,holdings_quality:{complete:0,provisional:0,unassessed:0}}),"Published");
  assert.equal(count(null),null); assert.equal(count(0),0);
  assert.equal(duration(receipt),"0:30:00"); assert.equal(duration({...receipt,claimed_at:null}),"Not yet verified");
});
test("both summaries precede every detailed table and use same read, no new timer",()=>{
  const source=readFileSync(new URL("../app/console/_components/broker/ExitScans.tsx",import.meta.url),"utf8");
  assert.ok(source.indexOf("<ExitScanSummaryTiles")<source.indexOf("<NativeThreatRun market="));
  assert.match(source,/id="exit-technical-detail"/); assert.match(source,/id="exit-threat-detail"/);
  assert.equal((source.match(/setTimeout\(read, 60_000\)/g)||[]).length,1);
  const summary=readFileSync(new URL("../app/console/_components/broker/ExitScanSummaryTiles.tsx",import.meta.url),"utf8");
  assert.doesNotMatch(summary,/apiService|setTimeout|setInterval|fetch\(/);
});

test("news-only publication uses its own complete coverage, never official evidence",()=> {
  const news={...receipt,assessment_type:"News-based LLM assessment",holdings_quality:{complete:0,provisional:2,unassessed:0},
    holdings_news_coverage:{"News reviewed — material adverse news found":1,"News reviewed — no material adverse news found":1,"Partial news coverage":0,"News unavailable / unassessed":0}};
  assert.equal(publicationQuality(news),null);
  assert.equal(newsPublicationCoverage(news).reviewed,2); assert.equal(periodicStatus(news),"Published");
  const partial={...news,holdings_news_coverage:{...news.holdings_news_coverage,"News reviewed — no material adverse news found":0,"News unavailable / unassessed":1}};
  assert.equal(periodicStatus(partial),"Partial"); assert.equal(newsPublicationCoverage(partial).unavailable,1);
  assert.equal(newsPublicationCoverage({...news,holdings_expected:3}),null);
  assert.equal(periodicStatus({...news,status:"unverified"}),"Unverified");
});

test("basket and Exit Scans use the held-only periodic request and its separate publication", () => {
  const stage3 = { ...receipt, trigger: "stage2", research_rows: 59 };
  const failed = { trigger: "periodic", status: "failed", expected: 31, research_rows: 0 };
  const current = { receipt: failed, last_publication: receipt, publication_matches_capture: false };
  assert.deepEqual(periodicReceipts(current), { receipt: failed, publication: receipt });
  assert.deepEqual(periodicReceipts({ ...current, receipt: stage3 }), { receipt: null, publication: receipt });
  assert.deepEqual(periodicReceipts({ ...current, last_publication: stage3 }), { receipt: failed, publication: null });
  assert.deepEqual(periodicReceipts(), { receipt: null, publication: null });
});
