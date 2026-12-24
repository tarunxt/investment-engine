"use client";

import Image from "next/image";
import {Fragment, useId, useState} from "react";
import type {BuyHistoryListing, BuyHistoryMarket, BuyHistoryMetrics} from "@/lib/basketBuyHistory";
import {apiService} from "@/services/api";
import {workbookBase64} from "@/lib/tradeReportFile";
import {BasketExecutionTracker} from "@/components/BasketExecutionTracker";
import {PortfolioTradeReconciliation} from "@/components/PortfolioTradeReconciliation";
import {buyHistoryCellClass, buyHistoryDetailCells, buyHistoryDetailColumns, tradeHistoryEndpoint, useBuyHistory,
  type Currency, type History, type Transaction} from "@/components/BuyHistoryDetails";

const toggleColumn = "Buy History";

export function useBasketBuyHistory(open: boolean, market: BuyHistoryMarket, listings: BuyHistoryListing[], snapshotAt?: string) {
  const [shown, setShown] = useState(false);
  const bodyId = useId();
  return {shown, setShown, bodyId, ...useBuyHistory(open, market, listings, snapshotAt, shown)};
}

export function buyHistoryColumns(shown: boolean) {
  return {before: "Screener", labels: shown ? [toggleColumn, ...buyHistoryDetailColumns] : [toggleColumn]};
}

export function buyHistoryHeaders(shown: boolean, bodyId: string, toggle: () => void) {
  return <>
    <th data-column-label={toggleColumn} className="px-2 py-2">
      <button type="button" aria-label="Buy History" aria-expanded={shown} aria-controls={bodyId}
        title={shown ? "Hide Buy History" : "Show Buy History"} onClick={toggle}
        className={`inline-flex size-8 items-center justify-center overflow-hidden rounded-md border focus-visible:ring-2 focus-visible:ring-blue-500 ${shown
          ? "border-blue-300 bg-blue-100" : "border-transparent hover:border-slate-300 hover:bg-slate-100"}`}>
        <Image src="/buy-history.webp" alt="" width={26} height={26} unoptimized className="scale-[1.55] mix-blend-multiply" />
      </button>
    </th>
    {shown && buyHistoryDetailColumns.map((label, index) => <th key={label} data-column-label={label}
      data-buy-history-header={index === 0 ? "start" : index === buyHistoryDetailColumns.length - 1 ? "end" : "middle"}
      className={`px-4 py-2 font-semibold ${index === buyHistoryDetailColumns.length - 1 ? "min-w-44 max-w-52" : "whitespace-nowrap"}`}>{label}</th>)}
  </>;
}

export function buyHistoryCells(shown: boolean, currency: Currency, metrics?: BuyHistoryMetrics,
  transaction?: Transaction, aggregate = false) {
  return <Fragment>
    <td data-column-label={toggleColumn} aria-hidden="true" />
    {shown && buyHistoryDetailCells(currency, metrics, transaction, {aggregate})}
  </Fragment>;
}

export function buyHistoryTransactionRows(history: History | null, currency: Currency, screeners: string[], executable?: boolean) {
  return history?.transactions.map(transaction => {
    const venues = [...new Set(transaction.lots.map(({fill}) => fill.exchange).filter(exchange => exchange !== "US"))].sort();
    return <tr key={transaction.lots[0]?.fill.trade_date ?? "unattributed"} data-basket-detail="true" data-basket-v2-executable={executable ? "true" : undefined} className="bg-slate-50/70">
      <td data-column-label="Stock" className={`${buyHistoryCellClass} pl-7 text-xs text-slate-700`}
        title={transaction.lots.length ? undefined : "Import the broker's executed trades to date these shares."}>
        {transaction.lots.length ? "Buy" : "Buy details unavailable"}
        {venues.length > 0 && <span className="ml-1 text-slate-500">{venues.join(" / ")}</span>}
        {history.deliveryNetted && <span className="ml-1 text-emerald-700" title="Delivery lots corroborated by the broker holdings average; raw executed trades are unchanged.">Delivery netted</span>}
      </td>
      {buyHistoryCells(true, currency, transaction.metrics, transaction)}
      <td data-column-label="Screener" className={buyHistoryCellClass} title="Screeners in this basket">
        {screeners.length ? screeners.map(label => <div key={label}>{label}</div>) : "—"}
      </td>
    </tr>;
  });
}


export function BuyHistoryTools({market, loading, error, hasTrades, onReload}: {
  market: BuyHistoryMarket; loading: boolean; error?: string; hasTrades: boolean; onReload: () => void;
}) {
  const [importing, setImporting] = useState(false);
  const [message, setMessage] = useState<{text: string; error: boolean} | null>(null);
  const [pastedCsv, setPastedCsv] = useState("");
  const importLabel = market === "india" ? "Import trades CSV" : "Import trades CSV or Excel";
  async function importTrades(input: File | string) {
    setImporting(true);
    setMessage(null);
    try {
      const size = typeof input === "string" ? new TextEncoder().encode(input).byteLength : input.size;
      if (size > 2_000_000) throw new Error("Choose a trade report under 2 MB");
      const payload = typeof input === "string" ? {csv: input}
        : input.name.toLowerCase().endsWith(".xlsx") ? {xlsx: await workbookBase64(input)} : {csv: await input.text()};
      const result = await apiService.post<{imported: number; duplicates: number; ignored: number}>(
        tradeHistoryEndpoint(market, "import"), payload, {timeoutMs: 60_000},
      );
      setMessage({text: `${result.imported} imported, ${result.duplicates} already saved${result.ignored ? `, ${result.ignored} intraday rows skipped` : ""}.`, error: false});
      if (typeof input === "string") setPastedCsv("");
      onReload();
    } catch (error) {
      setMessage({text: error instanceof Error ? error.message : "Could not import the trade CSV", error: true});
    } finally {
      setImporting(false);
    }
  }
  return <div className="sticky left-5 mb-3 max-w-2xl text-xs text-slate-700">
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
      <label className="inline-flex cursor-pointer rounded border border-slate-300 px-2 py-1 font-semibold focus-within:ring-2 focus-within:ring-blue-400">
        {importing ? "Importing trades…" : importLabel}
        <input type="file" accept={market === "us" ? ".csv,.xlsx,text/csv" : ".csv,text/csv"}
          className="sr-only" disabled={importing} aria-label={importLabel}
          onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void importTrades(file);
          }} />
      </label>
      <button type="button" disabled={loading || importing} onClick={onReload} className="underline">Refresh buy history</button>
      {loading && <span role="status">Loading dated trades…</span>}
      {!loading && !error && !hasTrades && <span>No saved trades for the active stocks in this basket.</span>}
      {error && <span role="alert" className="text-red-700">{error} <button type="button" className="underline" onClick={onReload}>Retry</button></span>}
      {message && <span role={message.error ? "alert" : "status"} className={message.error ? "text-red-700" : "text-emerald-700"}>{message.text}</span>}
    </div>
    <PortfolioTradeReconciliation market={market} />
    <details className="mt-1">
      <summary className="w-max cursor-pointer">CSV format</summary>
      {market === "india"
        ? <p>Use the equity Tradebook CSV from Zerodha Console. Include delivery buys and sells for the stocks you hold.</p>
        : <p>Use the INDmoney US Stocks Trades Report in Excel or a CSV with <code>symbol,trade_date,side,quantity,price</code>. Use the exact filled quantity, USD price, US market date (YYYY-MM-DD), and BUY or SELL. Include <code>trade_id</code> when the broker provides one.</p>}
    </details>
    <details className="mt-1">
      <summary className="w-max cursor-pointer">Paste trades CSV</summary>
      <form className="mt-2 space-y-2" onSubmit={event => {
        event.preventDefault();
        if (pastedCsv.trim() && !importing) void importTrades(pastedCsv);
      }}>
        <textarea className="block w-full rounded border border-slate-300 p-2 font-mono"
          rows={5} aria-label="Trade history CSV" value={pastedCsv} onChange={event => setPastedCsv(event.currentTarget.value)} />
        <button className="rounded border border-slate-300 px-2 py-1 font-semibold disabled:opacity-50"
          disabled={importing || !pastedCsv.trim()} type="submit">Import pasted trades</button>
      </form>
    </details>
    <BasketExecutionTracker key={market} market={market} onLinked={onReload} />
  </div>;
}

