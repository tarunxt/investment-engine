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
  hidden_tiles?: Partial<Record<Strategy, string[]>>;
  fields: string[];
};
export const nativeScreeners = { og: "swing", bfs: "bottom" };
export const bulkScreenerId = "bottom-bulk";
export const bulkScreenerName = "Bottom Fishing Screener 2";
export const csvScreenerId = "csv";
export const playbookScans = {
  "trend-pullback": "Trend & Pullback Scan",
  "tight-base": "Tight Base Scan",
  "base-reclaim": "Base & Reclaim Scan",
} as const;
export type PlaybookScan = keyof typeof playbookScans;
export type ScreenerInScan = typeof csvScreenerId | PlaybookScan;
export function isPlaybookScan(id: string): id is PlaybookScan {
  return Object.hasOwn(playbookScans, id);
}
export const isUsOgScreener = (id: string) => id === "swing" || id === csvScreenerId || isPlaybookScan(id);
export const upstoxScreenerId = "bottom-upstox";
export const upstoxScreenerName = "Bottom Fishing (Upstox)";
export const upstoxScreenerRoute = "/console/zerodha/bottom-fishing/upstox";
export const usBottomFishingPath = "/console/indmoney-us/bottom-fishing";

export function screenerOnBoard(library: Library, market: "india" | "us", strategy: Strategy, id: string) {
  if (market === "us" && (id === bulkScreenerId || (strategy === "bfs" && id === "bottom"))) {
    return !library.hidden_tiles?.[strategy]?.includes(id);
  }
  return library.assigned[strategy].includes(id);
}
export function screenerRecordId(value?: string | string[]) {
  const id = typeof value === "string" && /^[1-9]\d*$/.test(value) ? Number(value) : undefined;
  return Number.isSafeInteger(id) ? id : undefined;
}
export const screenerApi = (market: "india" | "us" = "india") =>
  URLs.runs.list() + "/scorecards/" + (market === "us" ? "indmoney_us" : "india") + "/screeners";
export function screenerHref(strategy: Strategy, screen = "", market: "india" | "us" = "india") {
  return (market === "us" ? usScreenerPath : screenerPath) + (screen ? "/" + encodeURIComponent(screen) : "")
    + (market === "us" && strategy === "og" ? "" : "?strategy=" + strategy);
}
export function usRuleCaptureHref(scan: ScreenerInScan, record?: number) {
  const params = new URLSearchParams({ capture: "1" });
  if (record != null) params.set("record", String(record));
  return screenerHref("og", scan, "us") + "?" + params;
}
export function nativeScreen(id: string, market: "india" | "us" = "india") {
  if (id === "swing") return market === "us" ? URLs.routes.console.indmoneyUsSwingTrade() : URLs.routes.console.zerodhaSwingTrade();
  if (id === "bottom" && market === "india") return "/console/zerodha/bottom-fishing/screen";
  if (id === upstoxScreenerId && market === "india") return upstoxScreenerRoute;
  return null;
}

export function bulkScreenerHref(market: "india" | "us", strategy: Strategy, options: {
  view?: "inputs" | "history"; sequence?: number; record?: number;
} = {}) {
  const url = screenerHref(strategy, bulkScreenerId, market);
  const params = new URLSearchParams(url.split("?")[1]);
  if (market === "us" && strategy === "bfs") params.set("strategy", strategy);
  if (options.view) params.set("view", options.view);
  if (options.sequence != null) params.set("sequence", String(options.sequence));
  if (options.record != null) params.set("record", String(options.record));
  return url.split("?")[0] + (params.size ? "?" + params.toString() : "");
}

export type DirectoryProvenance = {
  status: "live" | "cached-current" | "last-known-good" | "failed";
  observed_at?: string;
  requested_at?: string;
  attempted_at?: string;
  roster_size?: number;
  sha256?: string;
  coverage?: Record<string, { nasdaq_rows: number; sec_identities: number; eligible_exact_matches: number }>;
  sources?: Record<string, { attempt: number; status: string; duration_ms?: number }[]>;
  validation_error?: string;
  cache_error?: string;
  live_skip?: string;
};

export type PriceHistoryCheck = {
  attempt: number;
  market_as_of: string | null;
  universe: number;
  pending: number;
  resolved?: number | null;
  latest_close_missing: number;
  next_retry_at: string | null;
  error: string | null;
  provider_stats: {
    history_deadline_exceeded?: number;
    archive_read_seconds?: number;
    archive_write_seconds?: number;
    archive_read_listings_attempted?: number;
    archive_read_listings_total?: number;
    archive_unconfirmed_listings?: string[];
    provider_outcomes?: Record<string, Record<string, number>>;
  };
};

export type CandidateSelection = {
  target: number; strict_matches: number; relaxed_matches: number; shortfall: number;
  relaxed_query: string | null; minimum_target?: number; minimum_shortfall?: number;
  watchlist_count?: number; watchlist?: string[];
};

export type WorkflowScreens = Record<string, ClosingStatus & {
  id: number; status: string; market_as_of?: string; last_run_at?: string; count: number | null; error: string | null;
  parameters?: number; portfolio_upload_id?: number; duration_seconds?: number; unmatched?: number;
  started_at?: string; finished_at?: string; waiting_for_fresh_scan?: boolean;
  capture_received_at?: string; captures_received?: number; captures_total?: number;
  capture_overdue?: boolean; relay_retried?: boolean;
  checking_tight_base_charts?: boolean; tight_base_evidence_id?: number;
  checking_setup_charts?: boolean; chart_evidence_id?: number; chart_coverage_missing?: number;
  setup_coverage?: { unverified: number }; tight_base_coverage?: { unverified: number };
  chart_recovery?: { checked_at: string; qualified: number; unverified: number; query_unverified: number; revision: number | null };
  native_capture?: boolean; price_recovery?: PriceHistoryCheck; directory_provenance?: DirectoryProvenance;
  selection?: CandidateSelection; unassessed_listings?: number; universe_size?: number;
}>;

export type UsRuleCaptureRefresh = {
  id: number;
  status: string;
  error: string | null;
  scans: Partial<Record<ScreenerInScan, string>>;
  outputs?: WorkflowScreens;
};

export const usRuleCaptureRefreshPath = screenerApi("us") + "/capture-refresh";
