"use client";

import { Check } from "lucide-react";
import { useEffect, useState } from "react";
import { Table } from "@/components/scorecards/ScorecardPresentation";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { apiService } from "@/services/api";
import { portfolioCsvApi, scanCsvPath, tightBaseEmptyMessage, type CsvScope, type PortfolioCsvDataset, type PortfolioCsvReference } from "./csvScreener";
import type { ScreenerInScan } from "@/lib/screenerLibrary";

type Market = CsvScope["market"];

export function PortfolioCsvTable({ data, market, showMatchTier = false, empty = "No records in this CSV." }: {
  data: PortfolioCsvDataset; market: Market; showMatchTier?: boolean; empty?: string;
}) {
  return <>
    {data.warnings.map((warning, index) => <p key={index} className="text-sm text-amber-900">{warning}</p>)}
    <Table columns={showMatchTier ? [...data.columns, "Match tier"] : data.columns} rows={data.rows.map(row => ({
      key: row.line,
      pinned: row.holding,
      cells: [...row.cells.map((value, index) => index === data.name_column ? (
        <span key={index} data-sort-value={value} className="inline-flex items-start gap-1.5">
          {row.holding && <Check size={15} className="mt-0.5 shrink-0 text-emerald-700" aria-label="Active holding" role="img" />}
          {row.listing
          ? <TradingViewSymbolLink symbol={row.listing} market={market}>{value || row.listing}</TradingViewSymbolLink>
          : value}
          {row.listing_issue && <span className="text-xs text-amber-900">{row.listing_issue}</span>}
          {!showMatchTier && row.match_tier === "relaxed" && <span className="whitespace-nowrap text-xs text-slate-600">Relaxed</span>}
        </span>
      ) : value), ...(showMatchTier ? [row.match_tier === "strict" ? "Strict"
        : row.match_tier === "relaxed" ? "Relaxed" : "Tier unavailable"] : [])],
    }))} empty={empty} />
  </>;
}

function SavedTable({ uploadId, market, holdings, scan }: { uploadId: number; market: Market; holdings: boolean; scan?: ScreenerInScan }) {
  const [data, setData] = useState<PortfolioCsvDataset>();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const path = `${portfolioCsvApi(market)}/${uploadId}`;
    apiService.get<PortfolioCsvDataset>(holdings ? path + "?feed=holdings" : scan ? scanCsvPath(path, scan) : path, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [market, uploadId, attempt, holdings, scan]);

  if (data) {
    const coverage = data.capture?.tight_base_coverage;
    return <PortfolioCsvTable data={data} market={market} empty={coverage && tightBaseEmptyMessage(coverage)} />;
  }
  return failed ? <p role="alert" className="text-sm text-rose-800">
    Could not load this saved CSV. <button type="button" className="underline" onClick={() => {
      setFailed(false);
      setAttempt(value => value + 1);
    }}>Retry</button>
  </p> : <p role="status" className="text-sm text-slate-600">Loading CSV data…</p>;
}

export function FrozenPortfolioCsv({ source, market, holdings = false, scan }: {
  source: PortfolioCsvReference; market: Market; holdings?: boolean; scan?: ScreenerInScan;
}) {
  const [open, setOpen] = useState(false);
  if (!source.portfolio_upload_id) return null;
  return <details className="min-w-0 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3"
    onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer break-all text-sm font-medium">
      {holdings ? "Stage 1 holdings CSV" : "Stage 2 CSV"} · {source.filename} · {source.records.toLocaleString()} records
    </summary>
    {open && <SavedTable key={source.portfolio_upload_id} uploadId={source.portfolio_upload_id} market={market} holdings={holdings} scan={scan} />}
  </details>;
}
