"use client";

import Link from "next/link";
import {useContext, useEffect, useState} from "react";
import {BuyHistoryTools} from "@/components/BasketBuyHistory";
import {tradeHistoryEndpoint} from "@/components/BuyHistoryDetails";
import {AuthContext} from "@/hooks/useAuth";
import type {BuyHistoryFill, BuyHistoryMarket} from "@/lib/basketBuyHistory";
import {apiService} from "@/services/api";

type Trade = Pick<BuyHistoryFill, "id" | "symbol" | "exchange" | "trade_date" | "executed_at" | "side" | "quantity" | "price">;
type TradePage = {rows: Trade[]; has_more: boolean};
const pageSize = 100;
const refreshMs = 60_000;

export function PortfolioTradeLedger({market}: {market: BuyHistoryMarket}) {
  const owner = useContext(AuthContext)?.user?.id;
  return owner ? <TradeLedger key={`${owner}:${market}`} market={market}/> : null;
}

function TradeLedger({market}: {market: BuyHistoryMarket}) {
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [since, setSince] = useState("");
  const [state, setState] = useState<{key: string; page?: TradePage; error?: string} | null>(null);
  const key = `${market}:${offset}:${since}`;
  const page = state?.key === key ? state.page : undefined;
  const error = state?.key === key ? state.error : undefined;
  const india = market === "india";
  const currency = india ? "INR" : "USD";
  const marketTime = india ? "Asia/Kolkata" : "America/New_York";
  const date = new Intl.DateTimeFormat("en-GB", {dateStyle: "medium", timeZone: "UTC"});
  const time = new Intl.DateTimeFormat("en-GB", {timeStyle: "medium", timeZone: marketTime});
  const quantity = new Intl.NumberFormat(india ? "en-IN" : "en-US", {maximumFractionDigits: 12});
  const price = new Intl.NumberFormat(india ? "en-IN" : "en-US", {style: "currency", currency, maximumFractionDigits: 6});
  const reload = () => setRevision(previous => previous + 1);

  useEffect(() => {
    const controller = new AbortController();
    const parameters = new URLSearchParams({offset: String(offset), limit: String(pageSize)});
    if (since) parameters.set("since", since);
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const result = await apiService.get<TradePage>(`${tradeHistoryEndpoint(market, "executions")}?${parameters}`,
          {signal: controller.signal});
        if (!controller.signal.aborted) setState({key, page: result});
      } catch (failure) {
        if (!controller.signal.aborted) setState(previous => ({key, page: previous?.key === key ? previous.page : undefined,
          error: failure instanceof Error ? failure.message : "Unable to read executed trades."}));
      } finally {
        if (!controller.signal.aborted && offset === 0) timer = setTimeout(read, refreshMs);
      }
    };
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [key, market, offset, revision, since]);

  return <main className="mx-auto max-w-6xl space-y-5 p-4 sm:p-6">
    <Link className="text-sm text-blue-700 underline" href={india ? "/console/zerodha#broker-portfolio" : "/console/indmoney-us#broker-portfolio"}>
      Back to portfolio
    </Link>
    <div className="space-y-1">
      <h1 className="text-2xl font-semibold text-slate-900">{india ? "Zerodha India" : "INDmoney US"} executed trades</h1>
      <p className="text-sm text-slate-600">Buy and sell executions in {india ? "India" : "New York"} market time.</p>
    </div>
    <BuyHistoryTools market={market} loading={false} hasTrades={true} onReload={() => {setOffset(0); reload();}} />
    <div className="flex flex-wrap items-end gap-3 text-sm">
      <label className="grid gap-1">From trade date
        <input className="rounded border border-slate-300 px-2 py-1" type="date" value={since}
          onChange={event => {setSince(event.currentTarget.value); setOffset(0);}} />
      </label>
      <button className="rounded border border-slate-300 px-3 py-1" type="button" onClick={reload}>Refresh trades</button>
    </div>
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    {!page && !error && <p role="status" className="text-sm text-slate-600">Loading executed trades…</p>}
    {page && <div className="overflow-x-auto rounded-lg border border-slate-200">
      <table aria-label="Executed trades" className="w-full min-w-[38rem] text-left text-sm">
        <thead className="bg-slate-100"><tr>
          {["Trade date", "Time", "Stock", "Side", "Quantity", "Fill price"].map(label =>
            <th key={label} scope="col" className="px-4 py-2">{label}</th>)}
        </tr></thead>
        <tbody className="divide-y divide-slate-100">
          {page.rows.map(fill => <tr key={fill.id} className="tabular-nums">
            <td className="px-4 py-2"><time dateTime={fill.trade_date}>{date.format(new Date(fill.trade_date))}</time></td>
            <td className="px-4 py-2">{fill.executed_at ? <time dateTime={fill.executed_at}>{time.format(new Date(fill.executed_at))}</time> : "—"}</td>
            <td className="px-4 py-2">{fill.exchange === "US" ? fill.symbol : `${fill.exchange}:${fill.symbol}`}</td>
            <td className="px-4 py-2">{fill.side === "BUY" ? "Buy" : "Sell"}</td>
            <td className="px-4 py-2">{quantity.format(fill.quantity)}</td>
            <td className="px-4 py-2">{price.format(fill.price)}</td>
          </tr>)}
          {!page.rows.length && <tr><td className="px-4 py-6 text-slate-600" colSpan={6}>No saved executions in this date range.</td></tr>}
        </tbody>
      </table>
    </div>}
    {page && (offset > 0 || page.has_more) && <nav aria-label="Trade pages" className="flex gap-3 text-sm">
      <button type="button" disabled={offset === 0} className="rounded border px-3 py-1 disabled:opacity-50"
        onClick={() => setOffset(offset - pageSize)}>Previous</button>
      <button type="button" disabled={!page.has_more} className="rounded border px-3 py-1 disabled:opacity-50"
        onClick={() => setOffset(offset + pageSize)}>Next</button>
    </nav>}
  </main>;
}
