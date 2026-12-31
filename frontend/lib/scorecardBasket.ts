import type { DashboardActionRow, ScoreMatrixFormulaConfig, StockConsensus } from "@/app/console/_components/FinalActionablesConsole";
import { scorecardMean, type BasketFinal, type FinalRow } from "./independentScorecards";
import { parseActionLabel, STANDARD_ACTION_ORDER } from "./actionColorScheme";

export type BasketScorecard = { id: string; weight: number | null; scored: number; inputs: number; pending: boolean; equalShare?: boolean };
const coreScorecards = ["rebalance", "technical", "threats", "pairwise", "csv-scorecard"];

function scoreOutOf100(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 100 ? value : null;
}

export function basketScorecardScore(row: FinalRow | undefined, card: string) {
  return scoreOutOf100(row?.scores?.[card]);
}

export function indiaBasketSourceNotice(final: BasketFinal, label: (card: string) => string) {
  if (final.analysis_only) return final.stage2_coverage?.reason ?? "PARTIAL / ANALYSIS-ONLY — no executable orders";
  if (final.pending_cards?.length) return `Results from this run. Waiting for ${final.pending_cards.map(label).join(", ")}.`;
  if (!("preview" in final)) return undefined;
  const sources = Object.entries(final.source_sequences ?? {}).map(([card, sequence]) => `${label(card)} #${sequence}`).join(", ");
  return `Basket from saved scorecards${sources ? ` (${sources})` : ""}. Final Actionables publication is pending.`;
}

export function basketScorecards(final: BasketFinal, inputRows: FinalRow[]): BasketScorecard[] {
  const selected = new Set(final.selected_cards ?? [...Object.keys(final.attempts ?? {}), ...(final.pending_cards ?? [])]);
  const ids = [...coreScorecards.filter(id => selected.has(id)), ...[...selected].filter(id => !coreScorecards.includes(id))];
  const weights = ("preview" in final ? final.assigned_weights : undefined) ?? final.policy?.weights;
  const inputs = ("preview" in final ? final.scorecard_input_count : undefined) ?? inputRows.length;
  const pending = new Set(final.pending_cards);
  const equalShare = final.policy?.aggregation === scorecardMean;
  return ids.map(id => ({
    id, weight: equalShare ? null : scoreOutOf100(weights?.[id]), inputs, pending: pending.has(id),
    ...(equalShare ? {equalShare: true} : {}),
    scored: inputRows.filter(row => basketScorecardScore(row, id) !== null).length,
  }));
}

// The basket calculates its own whole-share order from the target allocation.
const allocationReasons = new Set([
  "Subject to broker order checks", "Hold", "Incomplete positive-weight scores",
  "Incomplete core scorecard evidence", "Suggested quantity unavailable",
  "Incomplete scorecard evidence",
  "Rebalance buy sizing unavailable", "No position to sell",
]);

export function usableIndiaBasketScore(row: FinalRow) {
  return (row.status === "Complete" || row.status === "Provisional")
    && typeof row.final === "number" && Number.isFinite(row.final) && row.final >= 0 && row.final <= 100
    && (row.sizing_reason ? allocationReasons.has(row.sizing_reason) : row.trade_eligible !== false);
}

// Score a verified dual listing once on NSE. Keep the broker's actual held
// venue for quantities, quotes and drafts. Out-of-basket holdings still block routing.
export function routeIndiaFinal<T extends BasketFinal>(final:T|null, holdings:readonly {exchange:string;tradingsymbol:string;isin?:string|null;quantity:number|null;t1_quantity:number|null}[]): T|null {
  if (!final || !Object.keys(final.dual_venues ?? {}).length) return final;
  const rows=new Map(final.rows.map(row=>[row.listing,row]));
  for (const [canonical,group] of Object.entries(final.dual_venues ?? {})) {
    const source=rows.get(canonical);
    if (!source) continue;
    const members=group.listings.map(key=>rows.get(key)).filter((r):r is FinalRow=>!!r);
    const discovery = new Map(members.flatMap(row => (row.screener_provenance ?? [])
      .map(item => [item.scan + "/" + item.capture_id + "/" + item.listing, item] as const)));
    const held=holdings.filter(h=>h.isin===group.isin && group.listings.includes(h.exchange+":"+h.tradingsymbol) && (h.quantity==null || h.t1_quantity==null || h.quantity+h.t1_quantity>0));
    held.sort((a,b)=>(b.quantity ?? 0)-(a.quantity ?? 0) || Number(b.exchange==="NSE")-Number(a.exchange==="NSE"));
    const route=held.length ? held[0].exchange+":"+held[0].tradingsymbol : canonical;
    for (const key of group.listings) rows.delete(key);
    const [exchange,symbol]=route.split(":");
    const pricingMismatch=source.sizing_plan && (source.sizing_plan.price_listing
      ? route !== source.sizing_plan.price_listing : route !== canonical);
    rows.set(route,{...source,listing:route,exchange,symbol,research_listing:canonical,verified_venues:group,
      ...(pricingMismatch ? {
        trade_eligible:false, suggested_units:null, sizing_reason:"Verified sizing price is for another broker venue",
      } : {}),
      ...(discovery.size ? {screener_provenance:[...discovery.values()]} : {}),
      screeners:[...new Set(members.flatMap(row=>row.screeners ?? []))]});
  }
  return {...final,rows:[...rows.values()]};
}

export function includeFinalListings(stocks: StockConsensus[], final?: BasketFinal | null, includeUnassessed = false): StockConsensus[] {
  if (!final) return stocks;
  const existing = new Set(stocks.map(stock => stock.exchange + ":" + stock.symbol));
  const missing = final.rows.filter(row => !existing.has(row.listing) && (includeUnassessed || usableIndiaBasketScore(row)));
  return [...stocks, ...missing.map((row): StockConsensus => {
    const position = {currentUnits: row.units, currentInvestmentAmount: row.value};
    return {
      key:row.listing, exchange:row.exchange, symbol:row.symbol,
      representative:{"Exchange Symbol":row.exchange,"Stock Symbol":row.symbol,"Stock Name":row.name},
      positionContext:{source:"portfolio-snapshot",...position},
      consensusAction:"Hold", totalSuggestions:0,
      actionCounts:Object.fromEntries(STANDARD_ACTION_ORDER.map(key=>[key,0])) as StockConsensus["actionCounts"],
      actionAverages:Object.fromEntries(STANDARD_ACTION_ORDER.map(key=>[key,{...position,units:null,amount:null}])) as StockConsensus["actionAverages"],
      rows:[], breakupEntries:[], swingScanEntries:[],
    };
  })];
}

export function basketSourceRunIds(final: BasketFinal): number[] {
  const ids = new Set<number>();
  for (const [card, id] of Object.entries(final.source_runs)) {
    // Evidence-only scorecards have a saved output but no model run.
    if (id == null) continue;
    if (!Number.isSafeInteger(id) || id <= 0) {
      throw new Error(`The saved ${card} scorecard has an invalid source run ID.`);
    }
    ids.add(id);
  }
  return [...ids];
}

export function bindIndependentBasket(rows:DashboardActionRow[], final:BasketFinal, formula:ScoreMatrixFormulaConfig, inputRows=final.rows) {
  const evidence=new Map(final.rows.map(row=>[row.listing,row]));
  const saved=new Map<string,{score:number}>();
  for (const source of final.rows) {
    if (source.signed != null) saved.set(source.listing, {score: source.signed});
  }
  const bound=rows.flatMap(row=>{
    const listing=row.stock.exchange+":"+row.stock.symbol;
    const source=evidence.get(listing);
    if(!source)return [];
    const action=source.action ? parseActionLabel(source.action) : null;
    const units=source.suggested_units;
    const calculatedPlan=source.sizing_plan;
    const price=calculatedPlan ? calculatedPlan.price : source.price ?? Number(row.stock.representative["Price Per Unit"]);
    const estimate={currentUnits:source.settled,currentInvestmentAmount:source.value,
      units,amount:units == null ? null : calculatedPlan ? calculatedPlan.gross_amount
        : price!=null&&Number.isFinite(price)&&price>0 ? units*price : null};
    return [{...row,formulaScore:source.signed,formulaAction:action,formulaEstimate:estimate,
      independentEligible:!final.analysis_only && (source.trade_eligible ?? (source.sizing_reason == null || source.sizing_reason === "Subject to broker order checks" || source.sizing_reason === "Hold")) && source.status==="Complete" && source.signed!=null && source.settled!=null && source.action!=null,
      detail:{...row.detail,calculationPolicy:final.schema,calculatedScore:source.signed,detailedRationaleFinalScore:source.signed,
        calculatedAction:action,calculatedUnitsChange:units==null?null:action==="Sell All"||action==="Trim"?-units:units,
        technicalScanSourceRunId:final.source_runs.technical??null}}];
  });
  return {rows:bound,revision:{investorProfile:final.policy?.investor_profile,finalId:final.id ?? undefined,preview:final.id == null,sequence:final.sequence,inputRevision:final.revision_id,version:final.schema,formula,weights:final.policy?.weights,capturedAt:final.updated_at ?? null,replayed:false,threats:final.threats,
    differences:[],divisors:[],originals:new Map<string,number>(),saved, finalRows:evidence,
    protectionPin:{sequence:final.sequence,revisionId:final.revision_id,finalId:final.id ?? undefined,attempts:final.attempts},
    scorecards:basketScorecards(final, inputRows)}};
}

