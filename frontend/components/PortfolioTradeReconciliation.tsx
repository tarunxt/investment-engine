"use client";

import {useEffect, useState} from "react";
import {reconciliationMatchesSnapshot, type BuyHistoryMarket, type ReconciliationSnapshot} from "@/lib/basketBuyHistory";
import {URLs} from "@/lib/urls";
import {apiService} from "@/services/api";

type Issue = {
  key: string; listing: string | null; reason: string;
  held_quantity: string | null; open_quantity: string | null;
  held_cost: string | null; open_cost: string | null;
};
type Status = {
  checked_at: string; snapshot_id?: number | null; snapshot_at: string | null; holding_count: number; reconciled_count: number;
  repaired_executions: number; issues: Issue[];
  delivery_netting?: {listing: string; session: string; fifo_average: string; delivery_average: string}[];
};

const messages: Record<string, string> = {
  kite_session_unavailable: "Reconnect Kite to verify recent executions.",
  holdings_snapshot_missing: "Sync a holdings snapshot to verify trade history.",
  holdings_snapshot_pending: "Newer executions are waiting for a refreshed holdings snapshot.",
  execution_missing: "Verified executions are missing. Check the broker trade report.",
  earlier_execution_missing: "The FIFO ledger needs earlier broker executions.",
  execution_order_uncertain: "The broker report does not establish the order of same-day buys and sells.",
  listing_ambiguous: "The report includes conflicting listings for this symbol.",
  holding_quantity_unverified: "The holdings snapshot lacks a verified quantity.",
  holding_cost_unverified: "The holdings snapshot lacks a verified average cost.",
  quantity_mismatch: "Open FIFO quantity differs from the holdings snapshot.",
  cost_mismatch: "Open FIFO average cost differs from the holdings snapshot.",
};

export function PortfolioTradeReconciliation({market, summaryOnly = false, expectedSnapshot}: {
  market: BuyHistoryMarket; summaryOnly?: boolean; expectedSnapshot?: ReconciliationSnapshot;
}) {
  const portfolio = market === "india" ? "india" : "indmoney_us";
  const endpoint = `${URLs.runs.create()}/scorecards/${portfolio}/buy-history/reconciliation`;
  const [loaded, setLoaded] = useState<{endpoint: string; status: Status | null} | null>(null);
  const [pending, setPending] = useState<{baseline: string | null} | null>(null);
  const [starting, setStarting] = useState(false);
  const [message, setMessage] = useState("");
  const [readError, setReadError] = useState(false);
  const status = loaded?.endpoint === endpoint ? loaded.status : null;
  const tradesHref = market === "india" ? "/console/zerodha/trades" : "/console/indmoney-us/trades";

  useEffect(() => {
    const controller = new AbortController();
    const read = async () => {
      try {
        const result = await apiService.get<Status | null>(endpoint, {signal: controller.signal});
        if (controller.signal.aborted) return;
        setLoaded({endpoint, status: result});
        setReadError(false);
        if (pending && result && (pending.baseline === null || Date.parse(result.checked_at) > Date.parse(pending.baseline))) {
          setPending(null);
          setMessage("");
        }
      } catch (error) {
        if (!controller.signal.aborted) setReadError(true);
        if (pending && !controller.signal.aborted) {
          setMessage(error instanceof Error ? error.message : "Could not read broker reconciliation.");
        }
      }
    };
    void read();
    const interval = window.setInterval(() => { if (!document.hidden) void read(); }, pending ? 4000 : 60000);
    const timeout = pending ? window.setTimeout(() => {
      setPending(null);
      setMessage("The check is queued. This panel will update when the worker finishes.");
    }, 90000) : undefined;
    return () => { controller.abort(); window.clearInterval(interval); window.clearTimeout(timeout); };
  }, [endpoint, pending]);

  const request = async () => {
    setStarting(true);
    setMessage("");
    try {
      const prior = await apiService.get<Status | null>(endpoint);
      await apiService.post(endpoint, {});
      setPending({baseline: prior?.checked_at ?? null});
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not queue the broker reconciliation.");
    } finally {
      setStarting(false);
    }
  };

  // In a basket this is an independent, read-only broker receipt. Do not
  // silently apply a receipt for another holdings capture or imply that
  // broker FIFO coverage verifies purchase-time score/listing attribution.
  if (expectedSnapshot) {
    const matches = !readError && reconciliationMatchesSnapshot(expectedSnapshot, status);
    return <section aria-label="Current broker trade reconciliation" className="mb-2 rounded border border-slate-200 px-2.5 py-2 text-xs text-slate-700">
      <div role="status">
        <strong>Current broker ledger: </strong>
        {matches && status ? <span className={status.reconciled_count === status.holding_count ? "text-emerald-700" : "text-amber-800"}>
          {status.reconciled_count}/{status.holding_count} holdings reconciled
        </span> : readError ? "Reconciliation read unavailable." : !loaded ? "Checking saved reconciliation…" :
          "No matching reconciliation receipt for this holdings snapshot."}
        {" · "}Holdings capture <time dateTime={expectedSnapshot.captured_at}>{new Date(expectedSnapshot.captured_at).toLocaleString("en-GB", {timeZone: "Asia/Kolkata"})} IST</time>.
        {matches && status && <> Checked <time dateTime={status.checked_at}>{new Date(status.checked_at).toLocaleString("en-GB", {timeZone: "Asia/Kolkata"})} IST</time>.</>}
        {" "}Broker quantities and costs only; purchase-time scores are assessed separately.
      </div>
      <a className="font-semibold underline" href={tradesHref}>View executed trades and reconciliation</a>
    </section>;
  }

  if (summaryOnly) {
    const needsReview = status?.issues.filter(issue => issue.reason !== "holdings_snapshot_pending") ?? [];
    if (!needsReview.length) return null;
    const reconnect = needsReview.some(issue => issue.reason === "kite_session_unavailable");
    return <div role="alert" className="mb-3 flex flex-wrap items-center gap-x-3 rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900">
      <span>{reconnect ? "🔴 Reconnect Kite to verify recent trades." : `🔴 Trade reconciliation needs review for ${needsReview.length} ${needsReview.length === 1 ? "item" : "items"}.`}</span>
      <a className="font-semibold underline" href={tradesHref}>View reconciliation</a>
    </div>;
  }

  const currency = new Intl.NumberFormat(market === "india" ? "en-IN" : "en-US", {
    style: "currency", currency: market === "india" ? "INR" : "USD", maximumFractionDigits: 2,
  });
  return <section aria-label="Broker trade reconciliation" className="mt-3 rounded border border-slate-200 px-2.5 py-2 text-xs text-slate-700">
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
      <span className="font-semibold">{status?.snapshot_at ? `${status.reconciled_count}/${status.holding_count} holdings reconciled` : "Broker trade reconciliation"}</span>
      <button type="button" onClick={() => void request()} disabled={starting || pending !== null}
        className="font-semibold text-blue-800 underline disabled:opacity-50">
        {starting || pending ? "Checking trade reconciliation…" : "Recheck trade reconciliation"}
      </button>
    </div>
    {status ? <p className="text-slate-600">Latest check {new Date(status.checked_at).toLocaleString("en-GB")}
      {status.repaired_executions > 0 && ` · ${status.repaired_executions} saved execution links repaired`}
    </p> : <p className="text-slate-600">Waiting for a reconciliation result.</p>}
    {!!status?.delivery_netting?.length && <ul className="mt-1 list-disc pl-4 text-emerald-800">
      {status.delivery_netting.map(receipt => <li key={receipt.listing}>
        {receipt.listing} · Broker-corroborated same-session delivery netting ({receipt.session}).
        Ledger average {currency.format(Number(receipt.fifo_average))} → delivery average {currency.format(Number(receipt.delivery_average))}.
        Raw executions unchanged.
      </li>)}
    </ul>}
    {!!status?.issues.length && <ul className="mt-1 max-h-36 list-disc space-y-1 overflow-auto pl-4 text-red-800">
      {status.issues.map(issue => <li key={issue.key}>
        {issue.listing && <strong>{issue.listing} · </strong>}{messages[issue.reason] ?? issue.reason}
        {issue.reason === "quantity_mismatch" && ` Holdings ${Number(issue.held_quantity)} · ledger ${Number(issue.open_quantity)}.`}
        {issue.reason === "cost_mismatch" && ` Holdings ${currency.format(Number(issue.held_cost))} · ledger ${currency.format(Number(issue.open_cost))}.`}
      </li>)}
    </ul>}
    {message && <p role="status">{message}</p>}
  </section>;
}
