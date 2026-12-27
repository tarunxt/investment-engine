import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {nativeThreatCoverageChecklist} from '../lib/nativeThreatCoverageChecklist.ts';

const index = (channel, complete=true, documents_complete=true) => ({
  channel, source_url:'https://example.test', checked_at:'2026-12-25T00:00:00Z',
  complete, documents_complete, reason:complete?'Bounded':'HTTP 403', response_sha256:complete?'a'.repeat(64):null
});
const find = (items,label) => items.find(x=>x.label===label);
for (const market of ['india','us']) {
  const channels = market==='india'?['NSE','BSE']:['SEC EDGAR'];
  test(market+' complete recorded components do not change the saved verdict',()=>{
    const row = {identity:'fixture', quality:'provisional', coverage_indices:channels.map(c=>index(c)),
      qualification_diagnostics:{declared_reviewed_channels:['issuer_ir','regulators','independent_news'],
        submitted_likelihood:1, submitted_impact:0, submitted_confidence:'medium',
        official_documents:0,official_documents_cited_and_matched:0,coverage_digest_matches:true,research_digest_matches:true}};
    const items=nativeThreatCoverageChecklist(market,row);
    assert.ok(items.every(item=>item.state==='Recorded'));
    assert.match(find(items,'Impact').detail,/Submitted: 0/);
    assert.match(find(items,'Independent news').detail,/not independently verified/);
    assert.match(find(items,'Official document citations').detail,/alone does not establish coverage/);
    assert.equal(row.quality,'provisional');
    assert.ok(!Object.hasOwn(row,'score'));
  });
  test(market+' missing or partial official coverage, declarations and digest are distinct',()=>{
    const checks=nativeThreatCoverageChecklist(market,{identity:null,quality:'unassessed',coverage_indices:[index(channels[0],false,false)],
      qualification_diagnostics:{declared_reviewed_channels:['issuer_ir'],official_documents:3,official_documents_cited_and_matched:2,
        submitted_likelihood:null,submitted_impact:null,submitted_confidence:null,coverage_digest_matches:false}});
    assert.equal(find(checks,'Saved listing identity').state,'Incomplete');
    assert.match(find(checks,channels[0]+' official index').detail,/403/);
    assert.equal(find(checks,channels[0]+' indexed documents').state,'Incomplete');
    if(market==='india') assert.equal(find(checks,'BSE official index').state,'Not recorded');
    assert.equal(find(checks,'Official document citations').state,'Incomplete');
    assert.match(find(checks,'Official document citations').detail,/2\/3/);
    assert.equal(find(checks,'Independent news').state,'Incomplete');
    assert.equal(find(checks,'Official coverage digest').state,'Incomplete');
    assert.equal(find(checks,'Native research digest').state,'Not recorded');
  });
  test(market+' legacy missing metadata never implies a completed check',()=>{
    const checks=nativeThreatCoverageChecklist(market,{identity:'fixture'});
    assert.equal(find(checks,'Saved listing identity').state,'Recorded');
    assert.ok(checks.filter(item=>item.label!=='Saved listing identity').every(item=>item.state==='Not recorded'));
  });
}
test('both current and frozen report routes use the same checklist component',()=>{
  const stage=readFileSync(new URL('../components/shared/NativeThreatStage.tsx',import.meta.url),'utf8');
  const scans=readFileSync(new URL('../app/console/_components/broker/ExitScans.tsx',import.meta.url),'utf8');
  assert.match(stage,/<ThreatCoverageChecklist market=\{market\} row=\{row\}/);
  assert.match(scans,/<ThreatCoverageChecklist market=\{market\} row=\{\{\.\.\.row\.threat_assessment, identity: row\.identity\}\}/);
  assert.match(scans,/<NativeThreatRows rows=\{data\.threat\.frozen_rows\} market=\{market\}/);
});
for(const market of ['india','us']) test(market+' explicit genuine coverage gaps cannot be hidden by declarations or scores',()=>{
  const checks=nativeThreatCoverageChecklist(market,{identity:'fixture',quality:'provisional',qualification_diagnostics:{
    declared_reviewed_channels:['issuer_ir','regulators','independent_news'],recorded_review_channels:['issuer_ir'],
    genuine_gaps:['native_review:regulators','native_review:independent_news'],submitted_likelihood:2,submitted_impact:3,submitted_confidence:'medium'}});
  assert.equal(find(checks,'Issuer investor relations').state,'Recorded');
  assert.equal(find(checks,'Independent news').state,'Incomplete');
  assert.equal(find(checks,'Genuine evidence coverage').state,'Incomplete');
});

// Shared Exit Scans projection: run with existing native threat dashboard suite.
import "./exit-scan-summary.test.mjs";
