"use client";

import {useEffect, useRef, useState} from "react";
import {apiService} from "@/services/api";
import {URLs} from "@/lib/urls";
import type {BuyHistoryMarket} from "@/lib/basketBuyHistory";

export type ApprovalRow = {
  listing: string; action: "Sell All" | "Trim" | "Add more" | "Buy New"; side: "BUY" | "SELL";
  quantity: string | null; amount: string | null; order_type: "Market" | "Limit";
  limit_price: string | null; final_score: number | null; mean_score: number | null;
  mean_count: number; mean_days: number; screeners: string[];
};
type ApprovalSummary = {id: number; sequence: number; approved_at: string; selected: number};
type LedgerFill = {
  id: string; executed_at: string; symbol: string; exchange: string; side: string;
  quantity: string; price: string; notional: string; broker_order_id: string | null;
};
type ReconciliationRow = ApprovalRow & {
  status: "unlinked" | "matched_quantity" | "partial_quantity" | "quantity_variance" | "amount_review";
  linked: LedgerFill[]; candidates: LedgerFill[]; filled_quantity: string; filled_notional: string; variance: string | null;
};
type Receipt = {id: number; sequence: number; final_id: number; approved_at: string; rows: ReconciliationRow[]};

const endpoint = (market: BuyHistoryMarket) =>
  `${URLs.runs.create()}/scorecards/${market === "india" ? "india" : "indmoney_us"}/buy-history/approvals`;
const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Approval data is unavailable";
const time = (value: string) => new Date(value).toLocaleString("en-IN", {timeZone: "Asia/Kolkata"}) + " IST";
const amount = (value: string | null, market: BuyHistoryMarket) => value == null ? "—" :
  new Intl.NumberFormat("en-IN", {style: "currency", currency: market === "india" ? "INR" : "USD"}).format(Number(value));
const quantity = (value: string | null) => value == null ? "—" : Number(value).toLocaleString("en-US", {maximumFractionDigits: 12});

export function FreezeBasketButton({market, finalId, sequence, rows, disabled}: {
  market: BuyHistoryMarket; finalId?: number; sequence?: number; rows: ApprovalRow[]; disabled?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{signature: string; text: string; error: boolean} | null>(null);
  const request = useRef<{signature: string; id: string} | null>(null);
  const signature = JSON.stringify({market, final_id: finalId, sequence, rows});
  const current = notice?.signature === signature ? notice : null;
  async function freeze() {
    if (busy || disabled || !finalId || !sequence || !rows.length) return;
    if (request.current?.signature !== signature) request.current = {signature, id: crypto.randomUUID()};
    setBusy(true);
    try {
      const result = await apiService.post<{id: number; approved_at: string}>(endpoint(market), {
        request_id: request.current.id, final_id: finalId, sequence, rows,
      });
      setNotice({signature, text: `Approved basket #${result.id} saved · workflow #${sequence} · ${time(result.approved_at)}. No order submitted.`, error: false});
    } catch (error) {
      setNotice({signature, text: errorMessage(error), error: true});
    } finally { setBusy(false); }
  }
  return <div className="min-w-0 text-xs">
    <button type="button" onClick={() => void freeze()} disabled={busy || disabled || !finalId || !sequence || !rows.length || !!current && !current.error}
      className="rounded border border-blue-500 px-3 py-2 font-semibold text-blue-800 disabled:opacity-50">
      {busy ? "Saving approval…" : current && !current.error ? "Approval saved" : "Freeze approved basket"}
    </button>
    {current && <p role={current.error ? "alert" : "status"} className={current.error ? "mt-1 text-red-700" : "mt-1 text-emerald-700"}>{current.text}</p>}
    {notice && !notice.error && notice.signature !== signature && <p className="mt-1 text-amber-700">The displayed draft has changed since the saved approval. Review the frozen receipt in Buy History.</p>}
    {!finalId && <p className="mt-1 text-slate-600">A published workflow final is required.</p>}
  </div>;
}

const statusText: Record<ReconciliationRow["status"], [string, string]> = {
  unlinked: ["Unverified / not linked", "bg-slate-100 text-slate-700"],
  matched_quantity: ["Quantity matched", "bg-emerald-100 text-emerald-900"],
  partial_quantity: ["Partial quantity", "bg-amber-100 text-amber-900"],
  quantity_variance: ["Quantity variance", "bg-red-100 text-red-900"],
  amount_review: ["Linked · debit review", "bg-amber-100 text-amber-900"],
};

export function BasketExecutionTracker({market, onLinked}: {market: BuyHistoryMarket; onLinked: () => void}) {
  const [open, setOpen] = useState(false);
  const [version, setVersion] = useState(0);
  const [list, setList] = useState<ApprovalSummary[]>([]);
  const [id, setId] = useState<number | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [selected, setSelected] = useState<Record<string, string[]>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setLoading(true); setError(null);
    apiService.get<ApprovalSummary[]>(endpoint(market), {signal: controller.signal}).then(result => {
      if (!controller.signal.aborted) {
        setList(result);
        setId(previous => previous !== null && result.some(row => row.id === previous) ? previous : result[0]?.id ?? null);
      }
    }).catch(cause => { if (!controller.signal.aborted) setError(errorMessage(cause)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [open, market, version]);
  useEffect(() => {
    setReceipt(null); setSelected({});
    if (!open || id === null) return;
    const controller = new AbortController();
    apiService.get<Receipt>(`${endpoint(market)}/${id}`, {signal: controller.signal}).then(result => {
      if (!controller.signal.aborted) setReceipt(result);
    }).catch(cause => { if (!controller.signal.aborted) setError(errorMessage(cause)); });
    return () => controller.abort();
  }, [open, id, market, version]);
  async function link(row: ReconciliationRow) {
    if (busy || id === null || !selected[row.listing]?.length) return;
    setBusy(true); setError(null);
    try {
      const next = await apiService.post<Receipt>(`${endpoint(market)}/${id}/link`, {
        listing: row.listing, fill_ids: selected[row.listing],
      });
      setReceipt(next);
      setSelected(previous => ({...previous, [row.listing]: []}));
      onLinked();
    } catch (cause) { setError(errorMessage(cause)); }
    finally { setBusy(false); }
  }
  const rows = receipt?.rows ?? [];
  const matched = rows.filter(row => row.status === "matched_quantity").length;
  const linked = rows.filter(row => row.linked.length).length;
  return <section className="mt-2 rounded border border-slate-200 p-2">
    <button type="button" aria-expanded={open} onClick={() => setOpen(previous => !previous)} className="font-semibold text-blue-800 underline">
      {open ? "Hide" : "Show"} approved basket execution tracker
    </button>
    {open && <div className="mt-2 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <label>Approved basket <select className="rounded border p-1" value={id ?? ""} disabled={busy || !list.length}
          onChange={event => setId(Number(event.target.value))}>
          {!list.length && <option value="">No saved approval</option>}
          {list.map(item => <option key={item.id} value={item.id}>#{item.id} · run #{item.sequence} · {time(item.approved_at)} · {item.selected} orders</option>)}
        </select></label>
        <button type="button" disabled={busy || loading} className="rounded border px-2 py-1" onClick={() => setVersion(value => value + 1)}>Refresh executions</button>
      </div>
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {loading && <p role="status">Loading approvals…</p>}
      {!loading && !list.length && !error && <p>No approved basket saved yet. Freeze the reviewed basket before placing orders.</p>}
      {id !== null && !receipt && !error && <p role="status">Loading linked execution evidence…</p>}
      {receipt && <div>
        <p className="font-semibold">Workflow #{receipt.sequence} · approved {time(receipt.approved_at)}</p>
        <div role="status" className="my-2 flex flex-wrap gap-2">
          <span className="rounded bg-blue-100 px-2 py-1">Selected {rows.length}</span>
          <span className="rounded bg-emerald-100 px-2 py-1">Quantity matched {matched}</span>
          <span className="rounded bg-amber-100 px-2 py-1">Partial / variance / debit review {linked - matched}</span>
          <span className="rounded bg-slate-100 px-2 py-1">Unlinked {rows.length - linked}</span>
        </div>
        <p>Candidate fills are broker-ledger records after approval, within seven days. Confirm the exact execution only after checking the broker. Date-only fills, pending/failed status, charges, and order-type verification are not established by this ledger view.</p>
        <div className="mt-2 max-h-96 overflow-auto">
          <table className="w-full border-collapse text-left">
            <thead><tr>{["Stock", "Approved", "Linked actual", "Reconciliation", "Confirm ledger fill"].map(label => <th key={label} className="sticky top-0 bg-slate-100 p-2">{label}</th>)}</tr></thead>
            <tbody>{rows.map(row => <tr key={row.listing} className="border-t align-top">
              <td className="p-2 font-semibold">{row.listing}<div className="font-normal">{row.action} · {row.side}</div></td>
              <td className="p-2">{quantity(row.quantity)} shares · {amount(row.amount, market)}<div>{row.order_type}{row.limit_price && ` · ${row.limit_price}`}</div>
                {row.side === "BUY" && <div>Final {row.final_score ?? "—"} · {row.mean_days}d mean {row.mean_score?.toFixed(5) ?? "—"}<div>{row.screeners.join(", ") || "No screener assigned"}</div></div>}</td>
              <td className="p-2">{row.linked.length ? <>{quantity(row.filled_quantity)} shares<div>{amount(row.filled_notional, market)} before charges</div>
                {row.linked.map(fill => <div key={fill.id}>{time(fill.executed_at)} · {quantity(fill.quantity)} @ {fill.price}</div>)}</> : "—"}</td>
              <td className="p-2"><span className={`rounded px-1.5 py-1 ${statusText[row.status][1]}`}>{statusText[row.status][0]}</span>
                {row.variance != null && <div className="mt-1">{row.status === "amount_review" ? `Notional − approved debit: ${amount(row.variance, market)} (fees excluded)` : `Share difference: ${quantity(row.variance)}`}</div>}</td>
              <td className="p-2">{row.candidates.map(fill => <label key={fill.id} className="block pb-1">
                <input type="checkbox" className="mr-1" disabled={busy} checked={selected[row.listing]?.includes(fill.id) ?? false}
                  onChange={event => setSelected(previous => ({...previous, [row.listing]: event.target.checked ? [...(previous[row.listing] ?? []), fill.id] : (previous[row.listing] ?? []).filter(id => id !== fill.id)}))}/>
                {time(fill.executed_at)} · {quantity(fill.quantity)} @ {fill.price} {fill.broker_order_id && `· order ${fill.broker_order_id}`}
              </label>)}
                {row.candidates.length ? <button type="button" disabled={busy || !selected[row.listing]?.length} className="rounded border border-blue-500 px-2 py-1 text-blue-800 disabled:opacity-50"
                  onClick={() => void link(row)}>Confirm selected fill links</button> : "No unlinked candidates"}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </div>}
    </div>}
  </section>;
}
