"use client";

import {useBuyHistory} from "@/components/BuyHistoryDetails";
import {partialUsBuyHistoryCoverage, type PartialUsBuyHistoryReceipt} from "@/lib/basketBuyHistory";

/** This panel deliberately has no order, quote, scoring or import actions. */
export function PartialUsBuyHistory({receipt, sharedHistory}: {
  receipt: PartialUsBuyHistoryReceipt;
  sharedHistory?: ReturnType<typeof useBuyHistory>;
}) {
  const localHistory = useBuyHistory(!sharedHistory, "us", [...receipt.holdings.values()].map(row => row.listing), receipt.snapshot.captured_at);
  const history = sharedHistory ?? localHistory;
  const coverage = !history.loading && !history.error ? partialUsBuyHistoryCoverage(receipt, history.rows) : null;
  const complete = coverage && coverage.reconciled === coverage.total && coverage.scored === coverage.total &&
    coverage.screened === coverage.total;
  return <section aria-label="Saved partial holdings acquisition history" className="mb-3 rounded border border-amber-500/40 p-3 text-xs">
    <h4 className="mb-1 font-semibold">Saved partial holdings acquisition history</h4>
    <p>Workflow #{receipt.sequence} · Revision #{receipt.revisionId} · Final #{receipt.finalId} · Snapshot #{receipt.snapshot.id}.</p>
    <p>Holdings capture: <time dateTime={receipt.snapshot.captured_at}>{new Date(receipt.snapshot.captured_at).toLocaleString("en-IN", {timeZone:"Asia/Kolkata"})} IST</time>.</p>
    <p className="my-1">Read-only purchase evidence for this saved capture. This is not current Stage 3/4 scoring and does not enable any order.</p>
    {history.loading && <p role="status">Checking saved partial acquisition history…</p>}
    {history.error && <p role="alert">Saved partial acquisition history unavailable. <button type="button" className="underline" onClick={history.retry}>Retry</button></p>}
    {coverage && <>
      <p role="status" className={complete ? "font-semibold text-emerald-700 dark:text-emerald-400" : "font-semibold text-amber-800 dark:text-amber-300"}>
        Saved partial buy history: {coverage.reconciled}/{coverage.total} holdings reconciled · {coverage.scored}/{coverage.total} with purchase scores · {coverage.screened}/{coverage.total} with purchase screener evidence.
      </p>
      <details className="mt-2">
        <summary className="cursor-pointer font-semibold">View holding-by-holding purchase evidence</summary>
        <div className="overflow-x-auto"><table className="mt-2 text-left">
          <thead><tr><th className="pr-3">Listing</th><th className="pr-3">FIFO</th><th className="pr-3">Purchase scores</th><th className="pr-3">Purchase screeners</th></tr></thead>
          <tbody>{coverage.evidence.map(row => <tr key={row.listing} className="border-t border-slate-400/30 align-top">
            <th scope="row" className="py-1 pr-3 font-medium">{row.listing}</th>
            <td className="py-1 pr-3">{row.reconciled ? "Reconciled" : "Unreconciled / missing"}</td>
            <td className="py-1 pr-3">{row.scored ? row.lots.map(lot => lot.fill.purchase_score).join(", ") : "Incomplete"}</td>
            <td className="py-1 pr-3">{row.screened ? [...new Set(row.lots.flatMap(lot => lot.fill.buy_screeners ?? []))].join(", ") : "Incomplete"}</td>
          </tr>)}</tbody>
        </table></div>
      </details>
    </>}
  </section>;
}
