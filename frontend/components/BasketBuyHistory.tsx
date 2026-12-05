"use client";

import Image from "next/image";
import {Fragment, useEffect, useId, useState} from "react";
import {basketBuyHistory, type BuyHistoryListing, type BuyHistoryMarket, type BuyHistoryMetrics, type BuyHistoryResponse} from "@/lib/basketBuyHistory";
import {formatBasketDisplayCurrency} from "@/lib/basketDisplayCalculations";
import {URLs} from "@/lib/urls";
import {apiService} from "@/services/api";

type Currency = "INR" | "USD";
type History = ReturnType<typeof basketBuyHistory>;
type Transaction = History["transactions"][number];

const columns = [
  "Buy Date", "Buy Qty", "Buy Price", "Buy Amount", "Current Value", "P&L", "Net chg.", "Day chg.",
  "5-day mean of Workflow final score at the time of purchase",
];
const toggleColumn = "Buy History";
const cellClass = "whitespace-nowrap px-4 py-2 tabular-nums";
const tones = (value: number | null) => value !== null && value < 0 ? "text-red-700"
  : value !== null && value > 0 ? "text-emerald-700" : "text-slate-700";
const formatPercent = (value: number | null) => value === null ? "—"
  : new Intl.NumberFormat("en", {style: "percent", signDisplay: "exceptZero", minimumFractionDigits: 2,
    maximumFractionDigits: 2}).format(value / 100);

function endpoint(market: BuyHistoryMarket, action: "read" | "import") {
  const portfolio = market === "india" ? "india" : "indmoney_us";
  return `${URLs.runs.create()}/scorecards/${portfolio}/buy-history/${action}`;
}

export function useBasketBuyHistory(open: boolean, market: BuyHistoryMarket, listings: BuyHistoryListing[]) {
  const [shown, setShown] = useState(false);
  const [version, setVersion] = useState(0);
  const [read, setRead] = useState<{key: string; rows?: BuyHistoryResponse; error?: string} | null>(null);
  const bodyId = useId();
  const key = JSON.stringify(listings);
  const retry = () => {
    setRead(null);
    setVersion(current => current + 1);
  };
  useEffect(() => {
    if (!open || key === "[]") return;
    const controller = new AbortController();
    apiService.post<BuyHistoryResponse>(endpoint(market, "read"), {listings: JSON.parse(key)}, {
      signal: controller.signal, timeoutMs: 60_000,
    }).then(rows => {
      if (!controller.signal.aborted) setRead({key, rows});
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setRead({key, error: error instanceof Error ? error.message : "Trade history is unavailable"});
    });
    return () => controller.abort();
  }, [open, market, key, version]);
  const result = read?.key === key ? read : null;
  return {
    shown, setShown, bodyId, retry, rows: result?.rows ?? {},
    loading: open && listings.length > 0 && !result, error: result?.error,
  };
}

export function buyHistoryColumns(shown: boolean) {
  return {before: "Screener", labels: shown ? [toggleColumn, ...columns] : [toggleColumn]};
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
    {shown && columns.map(label => <th key={label} data-column-label={label} className="max-w-44 px-4 py-2 font-semibold">{label}</th>)}
  </>;
}

function formatDate(date: string) {
  return new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short", year: "numeric", timeZone: "UTC"})
    .format(new Date(date));
}

export function buyHistoryCells(shown: boolean, currency: Currency, metrics?: BuyHistoryMetrics,
  transaction?: Transaction, aggregate = false) {
  const date = transaction ? <time dateTime={transaction.fill.trade_date}
    title={transaction.fill.executed_at ? new Intl.DateTimeFormat("en-GB", {
      timeZone: currency === "INR" ? "Asia/Kolkata" : "America/New_York", timeStyle: "medium",
    }).format(new Date(transaction.fill.executed_at)) : undefined}>{formatDate(transaction.fill.trade_date)}</time> : null;
  const score = transaction?.score != null
    ? transaction.score.toFixed(5) : transaction ? "—" : null;
  const values = metrics ? [
    date, new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US", {maximumFractionDigits: 12}).format(metrics.quantity),
    metrics.price === null ? "—" : new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US",
      {style: "currency", currency, minimumFractionDigits: 2, maximumFractionDigits: 6}).format(metrics.price),
    formatBasketDisplayCurrency(metrics.buyAmount, currency), formatBasketDisplayCurrency(metrics.currentValue, currency),
    formatBasketDisplayCurrency(metrics.profit, currency), formatPercent(metrics.netChange),
    aggregate ? null : formatPercent(metrics.dayChange), score,
  ] : [];
  const classes = metrics ? [null, null, null, null, null, tones(metrics.profit), tones(metrics.netChange), tones(metrics.dayChange)] : [];
  const sell = transaction?.fill.side === "SELL";
  const scoreTitle = transaction?.mixedPurchaseScores
    ? "This sale matched purchases with different score histories"
    : transaction?.basis.length
      ? transaction.basis.map(lot => `${formatDate(lot.trade_date)} · ${lot.purchase_score_count} saved workflow final(s)${lot.executed_at ? "" : " · as of start of trade date"}`).join("\n")
      : undefined;
  const titles = [
    undefined, sell ? "Shares sold" : undefined, sell ? "FIFO purchase cost per share" : undefined,
    sell ? "FIFO purchase cost of shares sold" : undefined,
    transaction ? "Trade quantity × latest available price" : undefined,
    sell ? "Gross realized P&L using matched purchase costs" : undefined,
    sell ? "Gross realized return on matched purchase costs" : undefined,
    metrics?.dayChange != null ? "Day change reported by the holdings snapshot" : undefined, scoreTitle,
  ];
  return <Fragment>
    <td data-column-label={toggleColumn} aria-hidden="true" />
    {shown && columns.map((label, index) => <td key={label} data-column-label={label}
      className={`${cellClass} ${classes[index] ?? ""}`} title={titles[index]}>{values[index]}</td>)}
  </Fragment>;
}

export function buyHistoryTransactionRows(history: History | null, currency: Currency, screeners: string[]) {
  return history?.transactions.map(transaction => <tr key={transaction.fill.id} data-basket-detail="true" className="bg-slate-50/70">
    <td data-column-label="Stock" className={`${cellClass} pl-7 text-xs text-slate-700`}>
      {transaction.fill.side === "SELL" ? `Sell · ${formatBasketDisplayCurrency(transaction.fill.price, currency)}` : "Buy"}
      <span className="ml-1 text-slate-500">{transaction.fill.exchange === "US" ? "" : transaction.fill.exchange}</span>
    </td>
    {buyHistoryCells(true, currency, transaction.metrics, transaction)}
    <td data-column-label="Screener" className={cellClass} title="Screeners in this basket">
      {screeners.length ? screeners.map(label => <div key={label}>{label}</div>) : "—"}
    </td>
  </tr>);
}

export function BuyHistoryTools({market, loading, error, hasTrades, onReload}: {
  market: BuyHistoryMarket; loading: boolean; error?: string; hasTrades: boolean; onReload: () => void;
}) {
  const [importing, setImporting] = useState(false);
  const [message, setMessage] = useState<{text: string; error: boolean} | null>(null);
  async function importTrades(file: File) {
    setImporting(true);
    setMessage(null);
    try {
      if (file.size > 2_000_000) throw new Error("Choose a trade CSV smaller than 2 MB");
      const result = await apiService.post<{imported: number; duplicates: number; ignored: number}>(
        endpoint(market, "import"), {csv: await file.text()}, {timeoutMs: 60_000},
      );
      setMessage({text: `${result.imported} imported, ${result.duplicates} already saved${result.ignored ? `, ${result.ignored} intraday rows skipped` : ""}.`, error: false});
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
        {importing ? "Importing trades…" : "Import trades CSV"}
        <input type="file" accept=".csv,text/csv" className="sr-only" disabled={importing} aria-label="Import trades CSV"
          onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void importTrades(file);
          }} />
      </label>
      {loading && <span role="status">Loading dated trades…</span>}
      {!loading && !error && !hasTrades && <span>No saved trades for the active stocks in this basket.</span>}
      {error && <span role="alert" className="text-red-700">{error} <button type="button" className="underline" onClick={onReload}>Retry</button></span>}
      {message && <span role={message.error ? "alert" : "status"} className={message.error ? "text-red-700" : "text-emerald-700"}>{message.text}</span>}
    </div>
    <details className="mt-1">
      <summary className="w-max cursor-pointer">CSV format</summary>
      {market === "india"
        ? <p>Use the equity Tradebook CSV from Zerodha Console. Include delivery fills for the stocks you hold.</p>
        : <p>Use INDmoney US trade confirmations or statement data. CSV columns <code>trade_id,symbol,trade_date,side,quantity,price</code>. Use USD prices, YYYY-MM-DD dates, and BUY or SELL. Optional columns <code>exchange,executed_at</code>.</p>}
    </details>
  </div>;
}
