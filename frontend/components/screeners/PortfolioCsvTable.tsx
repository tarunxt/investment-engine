"use client";

import { useEffect, useState } from "react";
import { Table } from "@/components/scorecards/ScorecardPresentation";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { apiService } from "@/services/api";
import { portfolioCsvApi, type CsvScope, type PortfolioCsvDataset, type PortfolioCsvReference } from "./csvScreener";

type Market = CsvScope["market"];

export function PortfolioCsvTable({ data, market }: { data: PortfolioCsvDataset; market: Market }) {
  return <>
    {data.warnings.map((warning, index) => <p key={index} className="text-sm text-amber-900">{warning}</p>)}
    <Table columns={data.columns} rows={data.rows.map(row => ({
      key: row.line,
      cells: row.cells.map((value, index) => index === data.name_column ? (
        <span key={index} data-sort-value={value}>{row.listing
          ? <TradingViewSymbolLink symbol={row.listing} market={market}>{value || row.listing}</TradingViewSymbolLink>
          : value}
        </span>
      ) : value),
    }))} empty="No records in this CSV." />
  </>;
}

function SavedTable({ uploadId, market }: { uploadId: number; market: Market }) {
  const [data, setData] = useState<PortfolioCsvDataset>();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    apiService.get<PortfolioCsvDataset>(`${portfolioCsvApi(market)}/${uploadId}`, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [market, uploadId, attempt]);

  if (data) return <PortfolioCsvTable data={data} market={market} />;
  return failed ? <p role="alert" className="text-sm text-rose-800">
    Could not load this saved CSV. <button type="button" className="underline" onClick={() => {
      setFailed(false);
      setAttempt(value => value + 1);
    }}>Retry</button>
  </p> : <p role="status" className="text-sm text-slate-600">Loading CSV data…</p>;
}

export function FrozenPortfolioCsv({ source, market }: { source: PortfolioCsvReference; market: Market }) {
  const [open, setOpen] = useState(false);
  if (!source.portfolio_upload_id) return null;
  return <details className="min-w-0 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3"
    onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer break-all text-sm font-medium">
      Stage 2 CSV · {source.filename} · {source.records.toLocaleString()} records
    </summary>
    {open && <SavedTable key={source.portfolio_upload_id} uploadId={source.portfolio_upload_id} market={market} />}
  </details>;
}
