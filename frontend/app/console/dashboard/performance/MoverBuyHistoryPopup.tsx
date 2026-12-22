"use client";

import { useEffect, useId, useMemo, useState, type ReactElement } from "react";
import { X } from "lucide-react";
import { Popover } from "radix-ui";
import { buyHistoryDetailCells, buyHistoryDetailColumns, useBuyHistory } from "@/components/BuyHistoryDetails";
import { stockIdentity } from "@/lib/basketDisplayCalculations";
import { basketBuyHistory, basketBuyHoldings } from "@/lib/basketBuyHistory";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import type { IndMoneyUsPortfolioSnapshotDetail, ZerodhaPortfolioSnapshotDetail } from "@/types/api";
import { formatCapture, markets } from "./model";
import type { MoverBuyHistoryProps } from "./MoverBuyHistory";

type Snapshot = IndMoneyUsPortfolioSnapshotDetail | ZerodhaPortfolioSnapshotDetail;
type Revision = MoverBuyHistoryProps["revision"];
type SnapshotRead = { revision: Revision; snapshot: Snapshot | null } | { revision: Revision; error: true };
type DetailsProps = Omit<MoverBuyHistoryProps, "visible">;

function MoverBuyHistoryDetails({ market, row, revision, liveHolding }: DetailsProps) {
  const [read, setRead] = useState<SnapshotRead | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const url = market === "india" ? URLs.zerodha.portfolio() : URLs.indmoneyUs.portfolio();
    apiService.get<{ latest: Snapshot | null }>(`${url}?limit=1`, { cache: "no-store", signal: controller.signal })
      .then(({ latest }) => {
        if (!controller.signal.aborted) setRead({ revision, snapshot: latest });
      })
      .catch(() => {
        if (!controller.signal.aborted) setRead({ revision, error: true });
      });
    return () => controller.abort();
  }, [market, revision, attempt]);

  const result = read?.revision === revision ? read : null;
  const snapshot = result && "snapshot" in result ? result.snapshot : null;
  const { symbol, exchange, change_pct } = row;
  const key = stockIdentity(symbol, exchange);
  const holding = useMemo(() => {
    if (!snapshot) return undefined;
    // Keep NSE and BSE positions separate when the broker reports both venues.
    const candidates = "holdings_market_value" in snapshot && Array.isArray(snapshot.holdings)
      ? snapshot.holdings.map(({ tradingsymbol, exchange }) => ({ symbol: tradingsymbol.trim().toUpperCase(), exchange: exchange.trim().toUpperCase() }))
      : [{ symbol, exchange }];
    return basketBuyHoldings(snapshot, market, candidates).get(key);
  }, [snapshot, market, symbol, exchange, key]);
  const tradeRead = useBuyHistory(Boolean(holding), market, holding ? [holding.listing] : [], snapshot?.captured_at);

  if (!result || tradeRead.loading) return <p role="status" className="px-4 pb-4">Loading buy history…</p>;
  if ("error" in result || tradeRead.error) {
    const retry = () => {
      if ("error" in result) {
        setRead(null);
        setAttempt(value => value + 1);
      } else tradeRead.retry();
    };
    return <p role="alert" className="px-4 pb-4 text-red-700">
      Couldn’t load buy history. <button type="button" className="underline" onClick={retry}>Retry</button>
    </p>;
  }
  if (!holding || !snapshot) return <p className="px-4 pb-4">Buy details unavailable in the saved broker holdings.</p>;

  const livePrice = liveHolding?.quantity === holding.quantity ? liveHolding.price : null;
  const history = basketBuyHistory({ ...holding, dayChange: change_pct }, livePrice, tradeRead.rows[key] ?? []);
  const currency = markets[market].currency;
  const dayChangeTitle = "Regular-session day change shown in Portfolio movers";

  return <>
    <p className="px-4 pb-2 text-xs text-slate-600">Holdings as of {formatCapture(snapshot.captured_at)}</p>
    <div className="overflow-x-auto focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500"
      role="region" aria-label="Purchase details" tabIndex={0}>
      <table className="w-full text-left text-xs">
        <thead className="bg-emerald-50 text-emerald-900">
          <tr>
            <th scope="col" className="px-4 py-2">Position</th>
            {buyHistoryDetailColumns.map((label, index) =>
              <th key={label} scope="col" className={`px-4 py-2 ${index === buyHistoryDetailColumns.length - 1 ? "min-w-40" : "whitespace-nowrap"}`}>
                {label}
              </th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          <tr>
            <th scope="row" className="whitespace-nowrap px-4 py-2">{history.primary ? "Buy" : "Holding total"}</th>
            {buyHistoryDetailCells(currency, history.primary?.metrics ?? history.summary, history.primary ?? undefined,
              { aggregate: history.transactions.length > 0, dayChangeTitle })}
          </tr>
          {history.transactions.map(transaction => <tr key={transaction.lots[0]?.fill.trade_date ?? "unattributed"} className="bg-slate-50">
            <th scope="row" className="whitespace-nowrap px-4 py-2 font-medium">
              {transaction.lots.length ? "Buy" : "Buy details unavailable"}
            </th>
            {buyHistoryDetailCells(currency, transaction.metrics, transaction, { dayChangeTitle })}
          </tr>)}
        </tbody>
      </table>
    </div>
    {!history.reconciled && <p className="px-4 py-2 text-xs text-slate-600">Saved trades could not fully verify the open purchase lots.</p>}
    {history.deliveryNetted && <p className="px-4 py-2 text-xs text-slate-600">Delivery lots matched to the broker holdings average.</p>}
  </>;
}

export default function MoverBuyHistoryPopup({ visible, trigger, ...details }: MoverBuyHistoryProps & { trigger: ReactElement }) {
  const titleId = useId();
  const { symbol } = details.row;
  return <Popover.Root defaultOpen>
    <Popover.Trigger asChild>{trigger}</Popover.Trigger>
    <Popover.Portal>
      <Popover.Content align="start" sideOffset={4} collisionPadding={12} aria-labelledby={titleId}
        className="z-50 w-max max-w-[min(80rem,var(--radix-popover-content-available-width))] max-h-[var(--radix-popover-content-available-height)] overflow-auto rounded-lg border border-slate-200 bg-white text-sm text-slate-900 shadow-lg">
        <div className="flex items-center justify-between gap-4 px-4 py-2">
          <h5 id={titleId} className="font-semibold">{symbol} buy history</h5>
          <Popover.Close aria-label="Close buy history" className="inline-flex size-7 items-center justify-center rounded hover:bg-slate-100 focus-visible:ring-2 focus-visible:ring-blue-500">
            <X aria-hidden="true" className="size-4" />
          </Popover.Close>
        </div>
        {visible ? <MoverBuyHistoryDetails {...details} /> : <p className="px-4 pb-4">Show investment numbers to view buy history.</p>}
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}
