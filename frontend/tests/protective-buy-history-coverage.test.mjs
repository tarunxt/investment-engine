import assert from "node:assert/strict";
import test from "node:test";
import { basketBuyHoldings, recoverSavedUsBuyHoldings, basketBrokerBuyCoverage, selectBasketBuyHistorySnapshot, brokerReconciliationSnapshot, reconciliationMatchesSnapshot, partialUsBuyHistoryReceipt, partialUsBuyHistoryCoverage } from "../lib/basketBuyHistory.ts";

const stamp = "2026-12-10T21:00:00Z";
const row = (i) => ({symbol:"TEST"+i, quantity:1, average_price:10, invested_value:10, market_price:11, market_change_percent:0});
const broker = {id:50, captured_at:stamp, parse_status:"parsed", holdings_count:25, reported_holdings_count:25,
  holdings:Array.from({length:25}, (_,i)=>row(i))};
const final = broker.holdings.map(({symbol})=>({symbol, exchange:"NASDAQ", listing:"NASDAQ:"+symbol,
  identity:"us:"+JSON.stringify(["SEC:1:"+symbol,"XNAS",symbol]), origin:"holding", settled:1, units:1}));
const live = final.map((row,i)=>({...row,usIdentityIssue:i>=4}));
const fills = Object.fromEntries(final.map(({symbol,listing,exchange})=>[listing,[
  {id:symbol, symbol, exchange, side:"BUY", trade_date:"2026-12-01", executed_at:"2026-12-01T15:00:00Z",
   quantity:1, price:10, purchase_score:60, purchase_score_count:1}]]));
const mapped = () => basketBuyHoldings(broker,"us",live);

test("four live mappings out of 25 are not full broker coverage",()=>{
  const result=basketBrokerBuyCoverage(mapped(),fills,broker,"us");
  assert.equal(result.total,25);
  assert.equal(result.reconciled,4);
  assert.equal(result.identityGaps.length,21);
});
test("exact frozen final restores display-only history without fabricating vendor mappings",()=>{
  const result=recoverSavedUsBuyHoldings(broker,broker,mapped(),live,final);
  assert.equal(result.size,25);
  assert.equal(mapped().size,4);
  assert.equal(live.filter(r=>r.usIdentityIssue).length,21);
  const coverage=basketBrokerBuyCoverage(result,fills,broker,"us");
  assert.equal(coverage.reconciled,25);
  assert.equal(coverage.scored,25);
  assert.deepEqual(coverage.identityGaps,[]);
});
test("another broker snapshot or different timestamp cannot inherit frozen identity",()=>{
  for(const source of [{...broker,id:51},{...broker,captured_at:"2026-12-11T21:00:00Z"}])
    assert.equal(recoverSavedUsBuyHoldings(broker,source,mapped(),live,final).size,4);
});
test("wrong identity MIC, conflicting venue and changed or missing quantity stay unresolved",()=>{
  const changed=final.map((r,i)=>i===4?{...r,identity:"us:"+JSON.stringify(["SEC:1:TEST4","XNYS","TEST4"])}
      :i===5?{...r,settled:2,units:2}:i===6?{...r,identity:undefined}:r);
  const result=recoverSavedUsBuyHoldings(broker,broker,mapped(),[...live,{symbol:"TEST7",exchange:"NYSE"}],changed);
  assert.equal(result.size,21);
  const coverage=basketBrokerBuyCoverage(result,fills,broker,"us");
  assert.equal(coverage.reconciled,21);
  assert.deepEqual(coverage.identityGaps,["TEST4","TEST5","TEST6","TEST7"]);
});
test("no mappings still exposes complete broker denominator and parser shortfall",()=>{
  const incomplete={...broker,parse_status:"partial",reported_holdings_count:26};
  const c=basketBrokerBuyCoverage(new Map(),{},incomplete,"us");
  assert.equal(c.total,26);
  assert.equal(c.reconciled,0);
  assert.equal(c.identityGaps.length,26);
});
test("verified saved membership is not equivalent to reconciled trade history",()=>{
  const restored=recoverSavedUsBuyHoldings(broker,broker,mapped(),live,final);
  const c=basketBrokerBuyCoverage(restored,{},broker,"us");
  assert.equal(c.total,25);
  assert.equal(c.reconciled,0);
  assert.equal(c.missing.length,25);
  assert.deepEqual(c.identityGaps,[]);
});


test("a held listing that is also a contender recovers from the same verified snapshot",()=>{
  const dual=final.map((r,i)=>i===4?{...r,origin:"both"}:r);
  const key=dual[4].listing;
  const purchase={...fills[key][0],quantity:1.3};
  const sales=[
    {...purchase,id:"sale1",side:"SELL",trade_date:"2026-12-03",executed_at:"2026-12-03T15:00:00Z",quantity:0.1},
    {...purchase,id:"sale2",side:"SELL",trade_date:"2026-12-04",executed_at:"2026-12-04T15:00:00Z",quantity:0.2},
  ];
  const result=recoverSavedUsBuyHoldings(broker,broker,mapped(),live,dual);
  const coverage=basketBrokerBuyCoverage(result,{...fills,[key]:[purchase,...sales]},broker,"us");
  assert.equal(coverage.reconciled,25);
  assert.equal(coverage.scored,25);
  assert.deepEqual(coverage.identityGaps,[]);
  assert.equal(mapped().size,4);
  assert.equal(live[4].usIdentityIssue,true);
});
test("a contender-only or unknown role never admits a holding even if quantity matches",()=>{
  for(const origin of ["contender","unknown",""]){
    const rows=final.map((r,i)=>i===4?{...r,origin}:r);
    const result=recoverSavedUsBuyHoldings(broker,broker,mapped(),live,rows);
    const coverage=basketBrokerBuyCoverage(result,fills,broker,"us");
    assert.equal(coverage.reconciled,24);
    assert.deepEqual(coverage.identityGaps,["TEST4"]);
  }
});

test("a published basket remains pinned when a newer broker capture arrives",()=>{
  const newer={...broker,id:51,captured_at:"2026-12-11T21:00:00Z",
    holdings:broker.holdings.map((h,i)=>i===0?{...h,quantity:2}:h)};
  const snapshot=selectBasketBuyHistorySnapshot("us",broker,newer,true);
  assert.equal(snapshot,broker);
  const candidates=basketBuyHoldings(snapshot,"us",live);
  const recovered=recoverSavedUsBuyHoldings(snapshot,broker,candidates,live,final);
  const coverage=basketBrokerBuyCoverage(recovered,fills,snapshot,"us");
  assert.equal(coverage.reconciled,25);
  assert.equal(coverage.scored,25);
  assert.equal(recovered.get(final[0].listing).quantity,1);
  // The newer capture retains its own reconciliation lineage.
  assert.equal(brokerReconciliationSnapshot(newer).id,51);
});

test("failed or analysis-only US workflow cannot report zero basket reconciliation from the broker roster alone",()=>{
  assert.equal(selectBasketBuyHistorySnapshot("us",broker,broker,false),null);
  assert.equal(selectBasketBuyHistorySnapshot("us",null,broker,true),null);
  assert.equal(selectBasketBuyHistorySnapshot("us",null,broker,false),null);
});

test("broker ledger receipt uses snapshot id, capture time, full roster and checked time",()=>{
  const expected=brokerReconciliationSnapshot(broker);
  const valid={snapshot_id:broker.id,snapshot_at:stamp,holding_count:25,reconciled_count:25,
    checked_at:"2026-12-10T21:05:00Z"};
  assert.equal(reconciliationMatchesSnapshot(expected,valid),true);
  assert.equal(reconciliationMatchesSnapshot(expected,{...valid,reconciled_count:4}),true);
  for(const bad of [null,{...valid,snapshot_id:51},{...valid,snapshot_at:"2026-12-09T21:00:00Z"},
    {...valid,holding_count:4,reconciled_count:4},{...valid,reconciled_count:26},
    {...valid,checked_at:"2026-12-10T20:59:00Z"},{...valid,checked_at:"unknown"}])
    assert.equal(reconciliationMatchesSnapshot(expected,bad),false);
  const partial=brokerReconciliationSnapshot({...broker,reported_holdings_count:26});
  assert.equal(partial.holdingCount,26);
  assert.equal(reconciliationMatchesSnapshot(partial,valid),false);
});

test("the India selection contract remains unchanged",()=>{
  const pinned={id:90,captured_at:stamp,holdings_market_value:100,holdings:[]};
  const current={...pinned,id:91};
  assert.equal(selectBasketBuyHistorySnapshot("india",pinned,current,true),current);
  assert.equal(selectBasketBuyHistorySnapshot("india",pinned,null,false),pinned);
  assert.equal(brokerReconciliationSnapshot(current),null);
});


const partial = {id:3508, revision_id:3503, sequence:193, analysis_only:true, snapshot_id:50, snapshot_at:stamp,
  stage2_coverage:{status:"partial",analysis_only:true,holdings:25},
  rows:[...final.map(row=>({...row,trade_eligible:false,suggested_units:null})),
    {symbol:"NEW",exchange:"NYSE",listing:"NYSE:NEW",origin:"contender",settled:0,units:0,trade_eligible:false,suggested_units:0}]};
const scoredAndScreened = Object.fromEntries(Object.entries(fills).map(([key,entries])=>
  [key,entries.map(fill=>({...fill,buy_screeners:["Saved Swing Scan"]}))]));

test("partial final admits exactly 25 held listings for historical evidence only",()=>{
  const receipt=partialUsBuyHistoryReceipt(partial,broker,193);
  assert.ok(receipt);
  assert.equal(receipt.snapshot,broker);
  assert.equal(receipt.sequence,193);
  assert.equal(receipt.finalId,3508);
  assert.equal(receipt.revisionId,3503);
  assert.equal(receipt.holdings.size,25);
  assert.equal(receipt.holdings.has("NYSE:NEW"),false);
  const result=partialUsBuyHistoryCoverage(receipt,scoredAndScreened);
  assert.deepEqual([result.total,result.reconciled,result.scored,result.screened],[25,25,25,25]);
  assert.ok(partial.rows.every(row=>row.trade_eligible===false && !row.suggested_units));
});

test("partial history rejects wrong or incomplete immutable receipts",()=>{
  for(const bad of [
    {...partial,id:null},{...partial,revision_id:0},{...partial,sequence:194},
    {...partial,analysis_only:false},{...partial,snapshot_id:51},{...partial,snapshot_at:"2026-12-10T20:00:00Z"},
    {...partial,stage2_coverage:undefined},{...partial,stage2_coverage:{...partial.stage2_coverage,holdings:24}},
    {...partial,stage2_coverage:{...partial.stage2_coverage,analysis_only:false}},
    ...[{trade_eligible:true},{trade_eligible:undefined},{suggested_units:1},{suggested_units:undefined},
      {origin:"contender"},{settled:2,units:2},{identity:undefined},{identity:final[1].identity}]
      .map(patch=>({...partial,rows:partial.rows.map((row,i)=>i===0?{...row,...patch}:row)})),
    {...partial,rows:[...partial.rows,partial.rows[0]]}
  ]) assert.equal(partialUsBuyHistoryReceipt(bad,broker,193),null);
  for(const bad of [null,{...broker,id:51},{...broker,captured_at:"2026-12-10T20:00:00Z"},
    {...broker,parse_status:"partial"},{...broker,holdings_count:24},{...broker,reported_holdings_count:26},
    {...broker,holdings:broker.holdings.slice(1)},{...broker,holdings:[...broker.holdings.slice(1),broker.holdings[1]]}])
    assert.equal(partialUsBuyHistoryReceipt(partial,bad,193),null);
});

test("partial buy-history evidence records missing ledger and distinct missing score/screener gaps",()=>{
  const receipt=partialUsBuyHistoryReceipt(partial,broker,193);
  const history={...scoredAndScreened};
  delete history[final[0].listing];
  history[final[1].listing]=[{...history[final[1].listing][0],purchase_score:null}];
  history[final[2].listing]=[{...history[final[2].listing][0],buy_screeners:[]}];
  const coverage=partialUsBuyHistoryCoverage(receipt,history);
  assert.deepEqual([coverage.total,coverage.reconciled,coverage.scored,coverage.screened],[25,24,23,23]);
  assert.deepEqual(coverage.missing,[final[0].listing]);
  const empty=partialUsBuyHistoryCoverage(receipt,{});
  assert.deepEqual([empty.total,empty.reconciled,empty.scored,empty.screened],[25,0,0,0]);
});
