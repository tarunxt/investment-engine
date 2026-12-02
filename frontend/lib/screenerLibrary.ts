import { URLs } from "./urls";
import type {ClosingStatus} from "@/components/scorecards/bottomFishing/model";

export const screenerPath = "/console/zerodha/screener-library";
export const usScreenerPath = "/console/indmoney-us/screener-library";
export const strategies = { og: "OG Strategy", bfs: "Bottom Fishing" } as const;
export type Strategy = keyof typeof strategies;
export type Screener = {
  id: string;
  name: string;
  summary: string;
  query?: string;
  latest_results?: boolean;
  methodology?: string;
};
export type Library = {
  version: number;
  screeners: Screener[];
  assigned: Record<Strategy, string[]>;
  fields: string[];
};
export const nativeScreeners = { og: "swing", bfs: "bottom" };
export const screenerApi = (market: "india" | "us" = "india") =>
  URLs.runs.list() + "/scorecards/" + (market === "us" ? "indmoney_us" : "india") + "/screeners";
export function screenerHref(strategy: Strategy, screen = "", market: "india" | "us" = "india") {
  return (market === "us" ? usScreenerPath : screenerPath) + (screen ? "/" + encodeURIComponent(screen) : "") + (market === "us" ? "" : "?strategy=" + strategy);
}
export function nativeScreen(id: string, market: "india" | "us" = "india") {
  if (id === "swing") return market === "us" ? URLs.routes.console.indmoneyUsSwingTrade() : URLs.routes.console.zerodhaSwingTrade();
  if (id === "bottom" && market === "india") return "/console/zerodha/bottom-fishing/screen";
  return null;
}

export type WorkflowScreens = Record<string, ClosingStatus&{id: number; status: string; market_as_of?:string; last_run_at?:string; count: number | null; error: string | null}>;
