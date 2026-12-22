"use client";

import {useEffect, useState, type ReactNode} from "react";
import type {basketBuyHistory, BuyHistoryListing, BuyHistoryMarket, BuyHistoryMetrics, BuyHistoryResponse} from "@/lib/basketBuyHistory";
import {formatBasketDisplayCurrency} from "@/lib/basketDisplayCalculations";
import {URLs} from "@/lib/urls";
import {apiService} from "@/services/api";

export type Currency = "INR" | "USD";
export type History = ReturnType<typeof basketBuyHistory>;
export type Transaction = History["transactions"][number];

export const buyHistoryDetailColumns = [
  "Buy Date", "Buy Screener", "Purchase Workflow", "Purchase-time final score", "Buy Qty", "Buy Price", "Buy Amount", "Current Value", "P&L", "Net chg.", "Day chg.",
  "5-day mean of Workflow final score at the time of purchase",
] as const;
export const buyHistoryCellClass = "whitespace-nowrap px-4 py-2 tabular-nums";
const tones = (value: number | null) => value !== null && value < 0 ? "text-red-700"
  : value !== null && value > 0 ? "text-emerald-700" : "text-slate-700";
const formatPercent = (value: number | null) => value === null ? "—"
  : new Intl.NumberFormat("en", {style: "percent", signDisplay: "exceptZero", minimumFractionDigits: 2,
    maximumFractionDigits: 2}).format(value / 100);

export function tradeHistoryEndpoint(market: BuyHistoryMarket, action: "read" | "import" | "executions" | "charges") {
  const portfolio = market === "india" ? "india" : "indmoney_us";
  return `${URLs.runs.create()}/scorecards/${portfolio}/buy-history/${action}`;
}

export function useBuyHistory(open: boolean, market: BuyHistoryMarket, listings: BuyHistoryListing[], snapshotAt?: string, refreshWhileOpen = false) {
  const [version, setVersion] = useState(0);
  const [read, setRead] = useState<{key: string; rows?: BuyHistoryResponse; error?: string} | null>(null);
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
    if (!open || !refreshWhileOpen) return;
    const interval = window.setInterval(() => {
      if (!document.hidden) setVersion(current => current + 1);
    }, 30_000);
    return () => window.clearInterval(interval);
  }, [open, refreshWhileOpen]);
  const result = read?.key === key ? read : null;
  return {
    retry, rows: result?.rows ?? {},
    loading: open && listings.length > 0 && !result, error: result?.error,
  };
}

function formatDate(date: string) {
  return new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short", year: "numeric", timeZone: "UTC"})
    .format(new Date(date));
}

export function buyHistoryDetailCells(currency: Currency, metrics?: BuyHistoryMetrics,
  transaction?: Transaction, {aggregate = false, dayChangeTitle = "Day change reported by the holdings snapshot"}: {
    aggregate?: boolean; dayChangeTitle?: string;
  } = {}) {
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
  const cells: Partial<Record<typeof buyHistoryDetailColumns[number], {value: ReactNode; title?: string; tone?: string}>> = metrics ? {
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
      title: metrics.dayChange != null ? dayChangeTitle : undefined},
    "5-day mean of Workflow final score at the time of purchase": {value: score, title: scoreTitle},
  } : {};
  return buyHistoryDetailColumns.map(label => <td key={label} data-column-label={label}
    className={`${buyHistoryCellClass} ${cells[label]?.tone ?? ""}`} title={cells[label]?.title}>{cells[label]?.value}</td>);
}
