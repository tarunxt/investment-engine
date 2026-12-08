import type { CsvCalculationMethods } from "./csvScorecardCalculation";
import { URLs } from "./urls";
import type { apiService } from "@/services/api";
import type { ProviderModelTarget } from "@/types/api";
import type { BasketFinal, CardFinal, CardKey, CardWeights } from "./independentScorecards";
import { SCORECARD_READ_OPTIONS } from "./independentScorecards";
import type { ScreenerInScan } from "./screenerLibrary";

export const libraryPath = "/console/zerodha/scorecards/library";
export const boardPath = "/console/zerodha#india-workflow";
export const boardChanged = "zerodha-scorecard-board-changed";
export type BoardMarket = "india" | "indmoney_us";
export const boardEvent = (market:BoardMarket) => market === "india" ? boardChanged : "indmoney-scorecard-board-changed";
export const usLibraryPath = "/console/indmoney-us/scorecards/library";
export const csvScorecardId = "csv-scorecard";
export const playbookScorecardScans: Partial<Record<string, ScreenerInScan>> = {
  "trend-pullback-scorecard": "trend-pullback",
  "tight-base-scorecard": "tight-base",
  "base-reclaim-scorecard": "base-reclaim",
};
export const isCsvScorecard = (id: string) => id === csvScorecardId || Object.hasOwn(playbookScorecardScans, id);
export function notifyWeightRefresh(owner:number, version:number, sequence?:number, market:BoardMarket="india") {
  const event = boardEvent(market);
  window.dispatchEvent(new Event(event));
  try { localStorage.setItem(event+":"+owner,JSON.stringify({version,sequence})); } catch { /* Storage may be disabled. */ }
}
export const sourceLabels = {listings:"Listing identity and price", positions:"Holdings and position sizes", swing:"Stage 2 Swing evidence", csv:"Stage 2 CSV parameters"};
export type SourceKey = keyof typeof sourceLabels;
export type Intro = {id:string; name:string; summary:string};
export type Method = Intro & {inputs:string; prompt:string; columns:string[]; calculated_columns?:Record<string,string>};
export type Definition = Method & {sources:SourceKey[]; target:ProviderModelTarget};
export type Board = {shared_cards?:string[];removed?:string[]; manual_weights?:boolean;saved_profiles?:Record<string,Record<string,number>>; investor_presets?:Record<string,Record<string,number>>; investor_profile?:string|null; latest?:Record<string,{id:number;sequence:number;status:string;quality?:string;started_at?:string;finished_at?:string;duration_seconds?:number;error?:string;assessed?:number;scored?:number;expected?:number;returned?:number}>; version:number; enabled:string[]; weights:Record<string,number>; custom:Definition[]; catalog:Intro[]};
export type PackageEdit = {operation:"create"|"update"|"delete"; original?:string};
export type Change = {remove?:string;package_edit?:PackageEdit;investor_profile?:string; version:number; add?:string; definition?:Definition; weights:Record<string,number>};
export type CsvFactorWeights = {
  version: number;
  factors: {id: string; label: string}[];
  weights: Record<string, number>;
  defaults: Record<string, number>;
  calculation: CsvCalculationMethods;
};
export function boardApi(client:Pick<typeof apiService,"get"|"post">, market:BoardMarket="india") {
  const base = URLs.runs.list()+"/scorecards/"+market;
  return {
    savePackage:(version:number,name:string,weights:Record<string,number>)=>client.post<Board>(base+"/board/profiles",{version,name,weights}),
    preview:(finalId:number,profile:string)=>client.post<{rows:CardFinal["rows"]}>(base+"/finals/"+finalId+"/profile-preview",{investor_profile:profile}),
    read:(sequence?: number)=>client.get<Board>(base+"/board"+(sequence ? "?sequence="+sequence : ""),SCORECARD_READ_OPTIONS),
    save:(change:Change)=>client.post<Board>(base+"/board",change),
    refresh:(change:Change, expectedFinalId?:number, settingsOnly=false)=>client.post<{board:Board;final:CardFinal|null}>(base+"/board/refresh",{...change,expected_final_id:expectedFinalId,...(settingsOnly?{settings_only:true}:{})}),
    refreshBasketPreview:(change:Change, cards:string[])=>client.post<{board:Board;preview:BasketFinal}>(
      base+"/board/refresh", {...change,settings_only:true,preview_cards:cards},
    ),
    method:(id:string)=>client.get<Method>(base+"/methodology/"+encodeURIComponent(id)),
    csvWeights:(id = csvScorecardId)=>client.get<CsvFactorWeights>(base+"/"+encodeURIComponent(id)+"/weights", SCORECARD_READ_OPTIONS),
    saveCsvWeights:(version:number,weights:Record<string,number>,id = csvScorecardId)=>
      client.post<CsvFactorWeights>(base+"/"+encodeURIComponent(id)+"/weights",{version,weights}),
    start:(revision:number,id:string,sequence:number,version:number)=>client.post<{id:number;run_id:number|null}>(base+"/revisions/"+revision+"/custom/"+id+"/start",{sequence, board_version:version}),
  };
}
export function additionalBoardCards(board:Board):Intro[] {
  return [...board.catalog.filter(card=>(card.id==="bottom" || isCsvScorecard(card.id)) && board.enabled.includes(card.id)),
    ...board.custom.filter(card=>board.enabled.includes(card.id))];
}
export function boardWeights(board:Board):CardWeights {
  return {rebalance:0, technical:0, threats:0, pairwise:0, ...board.weights};
}
export const cardLabel = (board:Board, id:string) => [...board.catalog,...board.custom].find(d=>d.id===id)?.name ?? id;
export function initialPercentages(board:Board, addition?:string) {
  const exact = board.enabled.map(id=>({id, points: (board.weights[id] ?? 0)*100}));
  const values:Record<string,number> = Object.fromEntries(exact.map(({id,points})=>[id, Math.floor(points+1e-8)]));
  const remainder = 10000-Object.values(values).reduce((a,b)=>a+b,0);
  exact.sort((a,b)=>(b.points-values[b.id])-(a.points-values[a.id])).slice(0,Math.max(0,remainder)).forEach(({id})=>values[id]++);
  if (addition) values[addition]=0;
  return Object.fromEntries(Object.entries(values).map(([id,v])=>[id,String(v/100)]));
}
export type BoardRunChoices = Partial<Record<CardKey,number>> & Record<string,number|undefined>;
