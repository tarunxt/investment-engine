import { URLs } from "@/lib/urls";
import { csvScreenerId, screenerHref, type ScreenerInScan, type Strategy, type CandidateSelection } from "@/lib/screenerLibrary";
import type { apiService } from "@/services/api";

export type CsvScope = { market: "india" | "us"; strategy: Strategy };
export type CsvClient = Pick<typeof apiService, "get" | "post">;
export type PortfolioCsvUpload = { id: number; filename: string; uploaded_at: string; source: string; records: number;
  request_id?: number; query?: string; valid?: number; parameters?: number; data_as_of?: string; duration_seconds?: number;
  workflow_sequence?: number; retry_of_request_id?: number };
export type PortfolioCsvReference = Pick<PortfolioCsvUpload, "filename" | "records"> & { portfolio_upload_id?: number };
export type TightBaseGapReason = "calendar" | "bars" | "actions" | "basis_or_volume";
export type TightBaseCoverage = {
  candidates: number; qualified: number; unverified: number; excluded?: number; history_ineligible?: number;
  verified_short_window_rejections?: number;
  chart_qualified?: number; query_unverified?: number; rejected_reasons?: Record<string, number>;
  selection?: CandidateSelection;
  gaps?: Partial<Record<TightBaseGapReason, number>>;
  unverified_listings?: { listing: string; reason: TightBaseGapReason; provider_issue?: string }[];
  recovery_batch?: { size: number; batches: number; remaining_in_sweep: number };
  archive_check?: { actions?: string; action_window?: string; session_files_needed?: number; session_files_used?: number;
    session_files_attempted?: number; session_files_deferred?: number; session_file_failures?: Record<string, number>;
    private_requests?: number; private_action_windows?: number; private_cached_action_windows?: number; private_candle_windows?: number;
    private_stop?: "budget" | "rate_limit" | "access" | "connection" };
};
export type PortfolioCsvDataset = {
  columns: string[]; name_column: number | null; warnings: string[];
  capture?: {
    id: number;
    source: string | null;
    data_as_of: string | null;
    query?: string | null;
    required_query?: string;
    tight_base_coverage?: TightBaseCoverage;
    setup_coverage?: TightBaseCoverage;
    setup_policy?: string;
    selection?: TightBaseCoverage["selection"];
    chart_checked_at?: string;
    chart_revision?: number;
    recovered_chart_revision?: number;
    chart_recovery?: { coverage: TightBaseCoverage; checked_at: string };
  };
  rows: { line: number; cells: string[]; listing: string | null; identity?: string | null; holding?: boolean;
    match_tier?: "strict" | "relaxed"; listing_issue?: string }[];
};
export type PortfolioHoldingsCsv = PortfolioCsvDataset & { upload: PortfolioCsvUpload | null; holdings_as_of: string | null };
export type RunParameterCsv = Omit<PortfolioCsvDataset, "rows"> & {
  sequence: number; base_revision_id: number; revision_id: number; holdings_as_of: string | null; blank_values: number;
  analysis_only?: boolean; stage2_coverage?: import("@/lib/independentScorecards").Stage2PartialCoverage;
  tabs: { id: string; name: string }[];
  rows: (PortfolioCsvDataset["rows"][number] & { sources: string[] })[];
  upload: (Omit<PortfolioCsvUpload, "id"> & { data_as_of: string; recovered_from?: number }) | null;
  same_run_held_evidence?: { listing: string; as_of: string; source_reference: string; portfolio_upload_id: number }[];
  input_readiness?: import("@/lib/independentScorecards").ParameterReadiness;
  saved_recovery?: { available: boolean; id?: number; status?: "queued" | "running" | "completed" | "unchanged" | "cancelled";
    final_id?: number; revision_id?: number; missing?: number; retry_at?: string | null; error?: string | null };
};
export type CsvSummary = {
  id: number; upload_id: number; filename: string; uploaded_at: string; run_at?: string; source: string;
  data_as_of: string | null; records: number; valid: number; duplicate: number; unmatched: number; parameters: number;
  portfolio_upload_id?: number; duration_seconds?: number;
};
export type CsvState = {
  version: number; active: CsvSummary | null; output: CsvSummary | null; fields: string[];
  portfolio_csv?: PortfolioCsvUpload | null;
  market: { currency: string; timezone: string; sources: string[]; benchmarks: string[] };
};
export type CsvColumn = {
  index: number; name: string; field: string; kind: "identity" | "parameter"; unit: string; mapping: string;
};
export type CsvMapping = { columns: Record<number, { field: string; unit: string }>; source?: string; as_of?: string };
type ImportedValue = string | number | null;
export type CsvDetails = {
  summary: Omit<CsvSummary, "id">; columns: CsvColumn[]; mapping: CsvMapping; warnings: string[]; total: number; offset: number;
  rows: { line: number; status: "valid" | "duplicate" | "unmatched"; reason: string | null; warning?: string;
    security?: { exchange: string; symbol: string; name: string }; raw: string[];
    imported: { as_of: string | null; values: ImportedValue[]; units: (string | null)[]; benchmarks?: string[] }; }[];
};
export type CsvHistory = { items: { id: number; filename: string; uploaded_at: string }[]; next_before: number | null };

export const MAX_CSV_BYTES = 640 * 1024;
export const MAX_RUN_CSV_BYTES = 8 * 1024 * 1024;
export const portfolioCsvChanged = "portfolio-csv-changed";

export function csvApi({ market, strategy }: CsvScope) {
  return `${URLs.runs.list()}/scorecards/${market === "us" ? "indmoney_us" : "india"}/csv-screeners/${strategy}`;
}

export function portfolioCsvApi(market: CsvScope["market"]) {
  return `${URLs.runs.list()}/scorecards/${market === "india" ? "india" : "indmoney_us"}/gpt-output-2`;
}

export function scanCsvPath(path: string, scan: ScreenerInScan) {
  return scan === csvScreenerId ? path : `${path}?scan=${scan}`;
}

export function tightBaseEmptyMessage(coverage: TightBaseCoverage) {
  if (!coverage.candidates) return "Screener.in returned zero matches.";
  return coverage.unverified || coverage.excluded === coverage.candidates
    ? "No verified Tight Base matches. Some source candidates could not be assessed."
    : "No candidates passed the Tight Base chart filter.";
}

export function portfolioCsvHref(market: CsvScope["market"]) {
  return `/console/${market === "india" ? "zerodha" : "indmoney-us"}#gpt-screener-output-2`;
}

export function screenerParametersApi(market: CsvScope["market"], sequence?: number) {
  const base = `${URLs.runs.list()}/scorecards/${market === "india" ? "india" : "indmoney_us"}/screener-parameters`;
  return sequence === undefined ? base : `${base}?sequence=${sequence}`;
}

export function screenerParametersHref(market: CsvScope["market"], sequence?: number | null) {
  const base = `/console/${market === "india" ? "zerodha" : "indmoney-us"}/screener-parameters`;
  return sequence ? `${base}#run-${sequence}` : base;
}

export function csvHref({ market, strategy }: CsvScope, view?: string, record?: number) {
  const [path, query] = screenerHref(strategy, csvScreenerId, market).split("?");
  const params = new URLSearchParams(query);
  if (view) params.set("view", view);
  if (record) params.set("record", String(record));
  return path + (params.size ? `?${params}` : "");
}

export function csvDate(value: string, timezone: string) {
  return new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: timezone }).format(new Date(value));
}

export function mappingField(value: string) {
  const names: Record<string, string> = { parameter: "Keep original parameter", symbol: "Ticker or symbol", name: "Company name",
    as_of: "Data date or timestamp", nse: "NSE symbol", bse: "BSE symbol or code", isin: "ISIN", roe: "ROE", roce: "ROCE",
    roa: "ROA", pe: "P/E", pb: "P/B", rsi_14: "RSI (14)", fii_holding: "FII holding", dii_holding: "DII holding" };
  return names[value] ?? value.replaceAll("_", " ");
}

export async function encodeCsv(file: File, maxBytes = MAX_CSV_BYTES) {
  if (!file.name.toLowerCase().endsWith(".csv")) throw new Error("Choose a file with a .csv extension.");
  if (!file.size || file.size > maxBytes) throw new Error(`Choose a CSV file between 1 byte and ${(maxBytes / 1024).toLocaleString()} KiB.`);
  const bytes = new Uint8Array(await file.arrayBuffer());
  const chunks: string[] = [];
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    chunks.push(String.fromCharCode(...bytes.subarray(offset, offset + 8192)));
  }
  return btoa(chunks.join(""));
}
