import { URLs } from "@/lib/urls";
import { csvScreenerId, screenerHref, type Strategy } from "@/lib/screenerLibrary";
import type { apiService } from "@/services/api";

export type CsvScope = { market: "india" | "us"; strategy: Strategy };
export type CsvClient = Pick<typeof apiService, "get" | "post">;
export type PortfolioCsvUpload = { id: number; filename: string; uploaded_at: string; source: string; records: number };
export type PortfolioCsvReference = Pick<PortfolioCsvUpload, "filename" | "records"> & { portfolio_upload_id?: number };
export type PortfolioCsvDataset = {
  columns: string[]; name_column: number | null; warnings: string[];
  rows: { line: number; cells: string[]; listing: string | null; identity?: string | null; holding?: boolean }[];
};
export type PortfolioHoldingsCsv = PortfolioCsvDataset & { upload: PortfolioCsvUpload | null; holdings_as_of: string | null };
export type CsvSummary = {
  id: number; upload_id: number; filename: string; uploaded_at: string; run_at?: string; source: string;
  data_as_of: string | null; records: number; valid: number; duplicate: number; unmatched: number; parameters: number;
  portfolio_upload_id?: number;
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
export const portfolioCsvChanged = "portfolio-csv-changed";

export function csvApi({ market, strategy }: CsvScope) {
  return `${URLs.runs.list()}/scorecards/${market === "us" ? "indmoney_us" : "india"}/csv-screeners/${strategy}`;
}

export function portfolioCsvApi(market: CsvScope["market"]) {
  return `${URLs.runs.list()}/scorecards/${market === "india" ? "india" : "indmoney_us"}/gpt-output-2`;
}

export function portfolioCsvHref(market: CsvScope["market"]) {
  return `/console/${market === "india" ? "zerodha" : "indmoney-us"}#gpt-screener-output-2`;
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

export async function encodeCsv(file: File) {
  if (!file.name.toLowerCase().endsWith(".csv")) throw new Error("Choose a file with a .csv extension.");
  if (!file.size || file.size > MAX_CSV_BYTES) throw new Error("Choose a CSV file between 1 byte and 640 KiB.");
  const bytes = new Uint8Array(await file.arrayBuffer());
  const chunks: string[] = [];
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    chunks.push(String.fromCharCode(...bytes.subarray(offset, offset + 8192)));
  }
  return btoa(chunks.join(""));
}
