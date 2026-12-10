"use client";

import { pastKiteBasketSession } from "@/lib/basketSubmissionSafety";
import type { ZerodhaBasketReconciliation, ZerodhaBasketReceiptRow } from "@/types/api";

const receiptTime = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata", day: "numeric", month: "short", hour: "numeric", minute: "2-digit", second: "2-digit",
});
const receiptPrice = new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", minimumFractionDigits: 2, maximumFractionDigits: 2,
});

function receiptStatus(row: ZerodhaBasketReceiptRow) {
  switch (row.state) {
    case "verified": return row.broker_status ?? "Verified";
    case "open": return row.broker_status ?? "Open";
    case "skipped": return "Skipped";
    case "declined": return "Declined by Kite";
    default: return "Unverified";
  }
}

export function ZerodhaBasketReceipt({
  startedAt, receipt, checking, error, recheck,
}: {
  startedAt: string;
  receipt?: ZerodhaBasketReconciliation;
  checking: boolean;
  error?: string;
  recheck?: () => void;
}) {
  const start = Date.parse(startedAt);
  const checked = Date.parse(receipt?.checked_at ?? "");
  const rows = receipt?.rows;
  const completed = receipt?.orders.filter(order => order.status === "COMPLETE").length ?? 0;
  const pending = receipt ? !receipt.resolved : true;
  return <div className="mt-2 space-y-2">
    <p>
      {Number.isFinite(start) && <>Attempt recorded {receiptTime.format(start)} IST. </>}
      {receipt && <>{receipt.expected} reviewed · {completed} filled{receipt.declined ? ` · ${receipt.declined} declined` : ""} · {receipt.skipped} skipped or reduced · {receipt.unresolved} unverified. </>}
      {Number.isFinite(checked) && <>Last checked {receiptTime.format(checked)} IST.</>}
    </p>
    {error && !checking && receipt && <p>{error} Showing results from the last successful check.</p>}
    {pending && <p>
      {pastKiteBasketSession(startedAt, Number.isFinite(checked) ? checked : Date.now())
        ? "Cred-X checks the current order book before refreshing holdings for a new basket."
        : "After 6:00 a.m. IST the next day, Cred-X can rebuild the basket from refreshed holdings once Kite shows no open orders."}
    </p>}
    <div className="flex flex-wrap gap-x-4 gap-y-1">
      {recheck && <button type="button" disabled={checking} onClick={recheck} className="font-medium underline disabled:no-underline">
        {checking ? "Checking Kite…" : "Check Kite again"}
      </button>}
      <a href="https://kite.zerodha.com/orders" target="_blank" rel="noreferrer" className="font-medium underline">Open Kite Orders</a>
    </div>
    {rows?.length ? <details>
      <summary className="cursor-pointer font-medium">Previous basket order receipts ({rows.length})</summary>
      <div className="mt-2 max-h-52 overflow-auto">
        <table aria-label="Previous basket order receipts" className="w-full text-left text-xs tabular-nums">
          <thead className="sticky top-0 bg-amber-50">
            <tr>{["Listing", "Side", "Reviewed", "Submitted", "Filled", "Skipped", "Fill price", "Kite order ID", "Status", "Details"].map(label =>
              <th key={label} scope="col" className="whitespace-nowrap px-2 py-1.5">{label}</th>)}</tr>
          </thead>
          <tbody>{rows.map(row => <tr key={`${row.exchange}:${row.tradingsymbol}:${row.transaction_type}`} className="border-t border-amber-200">
            <td className="whitespace-nowrap px-2 py-1.5">{row.exchange}:{row.tradingsymbol}</td>
            <td className="px-2 py-1.5">{row.transaction_type}</td>
            <td className="px-2 py-1.5">{row.reviewed_quantity}</td>
            <td className="px-2 py-1.5">{row.submitted_quantity ?? "—"}</td>
            <td className="px-2 py-1.5">{row.filled_quantity ?? "—"}</td>
            <td className="px-2 py-1.5">{row.skipped_quantity}</td>
            <td className="whitespace-nowrap px-2 py-1.5">{row.average_price && row.average_price > 0 ? receiptPrice.format(row.average_price) : "—"}</td>
            <td className="px-2 py-1.5">{row.order_id ?? "—"}</td>
            <td className="whitespace-nowrap px-2 py-1.5 font-medium">{receiptStatus(row)}</td>
            <td className="min-w-52 px-2 py-1.5">{row.reason ?? "—"}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </details> : null}
  </div>;
}
