"use client";

import Image from "next/image";
import {Fragment, useEffect, useId, useState, type ReactNode} from "react";
import {basketBuyHistory, type BuyHistoryListing, type BuyHistoryMarket, type BuyHistoryMetrics, type BuyHistoryResponse} from "@/lib/basketBuyHistory";
import {formatBasketDisplayCurrency} from "@/lib/basketDisplayCalculations";
import {URLs} from "@/lib/urls";
import {apiService} from "@/services/api";
import {workbookBase64} from "@/lib/tradeReportFile";
import {BasketExecutionTracker} from "@/components/BasketExecutionTracker";
import {PortfolioTradeReconciliation} from "@/components/PortfolioTradeReconciliation";

type Currency = "INR" | "USD";
type History = ReturnType<typeof basketBuyHistory>;
type Transaction = History["transactions"][number];

const columns = [
  "Buy Date", "Buy Screener", "Purchase Workflow", "Purchase-time final score", "Buy Qty", "Buy Price", "Buy Amount", "Current Value", "P&L", "Net chg.", "Day chg.",
  "5-day mean of Workflow final score at the time of purchase",
] as const;
const toggleColumn = "Buy History";
const cellClass = "whitespace-nowrap px-4 py-2 tabular-nums";
const tones = (value: number | null) => value !== null && value < 0 ? "text-red-700"
  : value !== null && value > 0 ? "text-emerald-700" : "text-slate-700";
const formatPercent = (value: number | null) => value === null ? "—"
  : new Intl.NumberFormat("en", {style: "percent", signDisplay: "exceptZero", minimumFractionDigits: 2,
    maximumFractionDigits: 2}).format(value / 100);

export function tradeHistoryEndpoint(market: BuyHistoryMarket, action: "read" | "import" | "executions") {
  const portfolio = market === "india" ? "india" : "indmoney_us";
  return `${URLs.runs.create()}/scorecards/${portfolio}/buy-history/${action}`;
}

export function useBasketBuyHistory(open: boolean, market: BuyHistoryMarket, listings: BuyHistoryListing[], snapshotAt?: string) {
  const [shown, setShown] = useState(false);
  const [version, setVersion] = useState(0);
  const [read, setRead] = useState<{key: string; rows?: BuyHistoryResponse; error?: string} | null>(null);
  const bodyId = useId();
  const key = JSON.stringify({market, snapshotAt, listings});
  const retry = () => {
    setRead(null);
    setVersion(current => current + 1);
  };
  useEffect(() => {
    const {listings: requested, snapshotAt: asOf} = JSON.parse(key) as {listings: BuyHistoryListing[]; snapshotAt?: string};
    if (!open || !requested.length) return;
    const controller = new AbortController();
    apiService.post<BuyHistoryResponse>(tradeHistoryEndpoint(market, "read"), {listings: requested, as_of: asOf}, {
      signal: controller.signal, timeoutMs: 60_000,
    }).then(rows => {
      if (!controller.signal.aborted) setRead({key, rows});
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setRead({key, error: error instanceof Error ? error.message : "Trade history is unavailable"});
    });
    return () => controller.abort();
  }, [open, market, key, version]);
  useEffect(() => {
    if (!open || !shown) return;
    const interval = window.setInterval(() => {
      if (!document.hidden) setVersion(current => current + 1);
    }, 30_000);
    return () => window.clearInterval(interval);
  }, [open, shown]);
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
    {shown && columns.map((label, index) => <th key={label} data-column-label={label}
      data-buy-history-header={index === 0 ? "start" : index === columns.length - 1 ? "end" : "middle"}
      className={`px-4 py-2 font-semibold ${index === columns.length - 1 ? "min-w-44 max-w-52" : "whitespace-nowrap"}`}>{label}</th>)}
  </>;
}

function formatDate(date: string) {
  return new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short", year: "numeric", timeZone: "UTC"})
    .format(new Date(date));
}

export function buyHistoryCells(shown: boolean, currency: Currency, metrics?: BuyHistoryMetrics,
  transaction?: Transaction, aggregate = false) {
  const lots = transaction?.lots ?? [];
  const fill = lots[0]?.fill;
  const tradeTime = (stamp: string) => new Intl.DateTimeFormat("en-GB", {
    timeZone: currency === "INR" ? "Asia/Kolkata" : "America/New_York", timeStyle: "medium",
  }).format(new Date(stamp));
  const dateTitle = lots.length > 1 ? `${lots.length} open fills`
    : fill?.executed_at ? tradeTime(fill.executed_at) : undefined;
  const date = fill ? <time dateTime={fill.trade_date} title={dateTitle}>{formatDate(fill.trade_date)}</time>
    : transaction ? "—" : null;
  const scored = lots.filter(({fill}) => fill.purchase_score != null && (fill.purchase_score_window_days == null || fill.purchase_score_window_days === 5));
  const scoredUnits = scored.reduce((sum, lot) => sum + lot.quantity, 0);
  const score = scoredUnits > 0
    ? (scored.reduce((sum, lot) => sum + lot.fill.purchase_score! * lot.quantity, 0) / scoredUnits).toFixed(5)
    : transaction ? "—" : null;
  const scoreNotes = scored.map(({fill}) => {
    const cutoff = fill.purchase_score_at ? ` · saved at order time ${tradeTime(fill.purchase_score_at)}`
      : fill.executed_at ? ` · as of ${tradeTime(fill.executed_at)}` : " · as of start of trade date";
    return `${fill.purchase_score_count} saved workflow final(s)${cutoff}`;
  });
  const scoreTitle = [
    ...(lots.length > 1 && scored.length ? ["Weighted by remaining units with saved scores"] : []),
    ...(scored.length < lots.length ? ["Some purchase scores are unavailable"] : []),
    ...new Set(scoreNotes),
  ].join("\n") || undefined;
  const screenerNotes = new Map<string, Set<string>>();
  for (const {fill} of lots) {
    const source = fill.buy_screener_source === "approved_basket" ? "Frozen approved basket" : fill.buy_screener_source === "linked_order" ? "Linked Cred-X order"
      : fill.buy_screener_source === "prior_screener" ? "Pre-buy screener" : "Prior saved buy signal";
    const day = fill.buy_signal_at ? ` · ${formatDate(fill.buy_signal_at)}` : "";
    for (const label of fill.buy_screeners ?? []) {
      const notes = screenerNotes.get(label) ?? new Set<string>();
      notes.add(`${source} · Workflow #${fill.buy_signal_sequence}${day}`);
      screenerNotes.set(label, notes);
    }
  }
  const cells: Partial<Record<typeof columns[number], {value: ReactNode; title?: string; tone?: string}>> = metrics ? {
    "Buy Date": {value: date},
    "Buy Screener": {value: screenerNotes.size ? <>
      {[...screenerNotes.keys()].map(label => <div key={label}>{label}</div>)}
      {lots.some(({fill}) => fill.buy_screener_source === "approved_basket")
        && <div className="text-xs text-emerald-700">Frozen approved basket</div>}
      {lots.some(({fill}) => fill.buy_screener_source === "saved_buy_signal")
        && <div className="text-xs text-slate-500">Prior buy signal</div>}
      {lots.some(({fill}) => fill.buy_screener_source === "prior_screener")
        && <div className="text-xs text-slate-500">Pre-buy screener</div>}
    </> : transaction ? "—" : null,
      title: screenerNotes.size ? [...new Set([...screenerNotes.values()].flatMap(notes => [...notes]))].join("\n")
        : transaction ? "Purchase-time screener evidence is unavailable" : undefined},
    "Purchase Workflow": {value: transaction ? <>
      {[...new Set(lots.flatMap(({fill}) => {
        const sequence = fill.purchase_workflow_sequence ?? (fill.purchase_approval_id != null ? fill.buy_signal_sequence : null);
        if (sequence == null) return [];
        return [`Run #${sequence}${fill.purchase_approval_id != null ? ` · approval #${fill.purchase_approval_id}` : " · broker order"}`];
      }))].map(value => <div key={value}>{value}</div>)}
      {lots.some(({fill}) => fill.purchase_workflow_sequence == null && fill.purchase_approval_id == null) && <div>Not explicitly linked</div>}
      {!lots.length && "—"}
    </> : null},
    "Purchase-time final score": {value: transaction ? <>
      {[...new Set(lots.map(({fill}) => fill.purchase_final_score == null ? "—" : fill.purchase_final_score.toFixed(2)))].map(value => <div key={value}>{value}</div>)}
      {!lots.length && "—"}
    </> : null},
    "Buy Qty": {value: new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US",
      {maximumFractionDigits: 12}).format(metrics.quantity), title: fill ? "Shares still held from this purchase" : undefined},
    "Buy Price": {value: metrics.price === null ? "—" : new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US",
      {style: "currency", currency, minimumFractionDigits: 2, maximumFractionDigits: 2}).format(metrics.price)},
    "Buy Amount": {value: formatBasketDisplayCurrency(metrics.buyAmount, currency)},
    "Current Value": {value: formatBasketDisplayCurrency(metrics.currentValue, currency),
      title: transaction ? "Shares still held × latest available price" : undefined},
    "P&L": {value: formatBasketDisplayCurrency(metrics.profit, currency), tone: tones(metrics.profit)},
    "Net chg.": {value: formatPercent(metrics.netChange), tone: tones(metrics.netChange)},
    "Day chg.": {value: aggregate ? null : formatPercent(metrics.dayChange), tone: tones(metrics.dayChange),
      title: metrics.dayChange != null ? "Day change reported by the holdings snapshot" : undefined},
    "5-day mean of Workflow final score at the time of purchase": {value: score, title: scoreTitle},
  } : {};
  return <Fragment>
    <td data-column-label={toggleColumn} aria-hidden="true" />
    {shown && columns.map(label => <td key={label} data-column-label={label}
      className={`${cellClass} ${cells[label]?.tone ?? ""}`} title={cells[label]?.title}>{cells[label]?.value}</td>)}
  </Fragment>;
}

export function buyHistoryTransactionRows(history: History | null, currency: Currency, screeners: string[]) {
  return history?.transactions.map(transaction => {
    const venues = [...new Set(transaction.lots.map(({fill}) => fill.exchange).filter(exchange => exchange !== "US"))].sort();
    return <tr key={transaction.lots[0]?.fill.trade_date ?? "unattributed"} data-basket-detail="true" className="bg-slate-50/70">
      <td data-column-label="Stock" className={`${cellClass} pl-7 text-xs text-slate-700`}
        title={transaction.lots.length ? undefined : "Import the broker's executed trades to date these shares."}>
        {transaction.lots.length ? "Buy" : "Buy details unavailable"}
        {venues.length > 0 && <span className="ml-1 text-slate-500">{venues.join(" / ")}</span>}
        {history.deliveryNetted && <span className="ml-1 text-emerald-700" title="Delivery lots corroborated by the broker holdings average; raw executed trades are unchanged.">Delivery netted</span>}
      </td>
      {buyHistoryCells(true, currency, transaction.metrics, transaction)}
      <td data-column-label="Screener" className={cellClass} title="Screeners in this basket">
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

