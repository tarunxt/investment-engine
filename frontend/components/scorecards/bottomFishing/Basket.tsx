"use client";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import {ActionablesResult} from "./ActionablesResult";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import {useEffect,useState} from "react";
import {createPortal} from "react-dom";
import {X} from "lucide-react";
import {renderBasketAllocation} from "@/components/BasketAllocationTable";
import {BasketDraftUnits} from "@/components/BasketDraftUnits";
import {BasketResizeHandles} from "@/components/BasketResizeHandles";
import {useReviewDialog} from "@/hooks/useReviewDialog";
import {formatBasketDisplayCurrency as money} from "@/lib/basketDisplayCalculations";
import {editableDraftAmount} from "@/lib/basketEditableDraft";
import {date, type Output, type Row} from "./model";
import {useValueCalculation} from "./ValueCalculation";
import {ScoreCalculation} from "./ScoreCalculation";
import {bottomFishingLimitOrder} from "./orderDraft";
import {chunkKitePublisherBasket, getZerodhaPublisherApiKey, postKitePublisherBasket} from "@/lib/kitePublisherBasket";
import {requireWorkflowOwner, type WorkflowOwner} from "@/lib/workflowOwnerLifetime";
import {workflowOwnedApi} from "@/lib/workflowOwnedApi";
import {apiService} from "@/services/api";

const columns = ["Select", "Stock", "Decision", "Score /100", "Buy price ₹", "Breakout ₹", "Max buy ₹",
  "Qty", "Amount ₹", "Stop ₹", "Target ₹", "Return", "Net R/R"];

export function Basket({output,owner,onClose}:{output:Output;owner:WorkflowOwner;onClose:()=>void}) {
  const dialog = useReviewDialog<HTMLDivElement>(true, onClose);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [handoff, setHandoff] = useState<"ready" | "opened">("ready");
  const [orderError, setOrderError] = useState("");
  const [kite, setKite] = useState<{apiKey: string | null; issue: string | null}>({apiKey: null, issue: "Checking Kite connection…"});
  useEffect(() => {
    let active = true;
    const client = workflowOwnedApi(apiService, owner);
    void Promise.all([client.zerodhaStatus(), client.zerodhaLoginUrl()]).then(([status, login]) => {
      if (!active) return;
      const apiKey = login.configured ? getZerodhaPublisherApiKey(login.login_url) : null;
      const issue = status.order_submission_blocked_reason ?? login.order_submission_blocked_reason
        ?? (!apiKey ? "Kite Publisher is unavailable." : !status.connected ? "Connect Kite before opening an order basket." : null);
      setKite({apiKey, issue});
    }).catch(() => {
      if (active) setKite({apiKey: null, issue: "Kite connection could not be checked. Reopen this basket to retry."});
    });
    return () => { active = false; };
  }, [owner]);
  const draftFor = (row:Row) => ({
    quantity:Number(edits[row.symbol] ?? row.qty ?? 0), edited:edits[row.symbol] !== undefined,
  });
  const calculation = useValueCalculation(output,draftFor);
  const {state} = output;
  const rows = (state.rows ?? []).map(row => {
    const strategyQty = row.qty ?? 0;
    const qty = draftFor(row).quantity;
    const eligible = bottomFishingLimitOrder(row, strategyQty) !== null;
    const checked = eligible && !excluded.has(row.symbol);
    return {stock:row, strategyQty, qty, eligible, checked,
      amount:qty === 0 || excluded.has(row.symbol) ? 0 : editableDraftAmount(qty, row.price ?? null)};
  });
  const total = (draft: boolean) => rows.reduce<number | null>((sum, row) => {
    const amount = draft ? row.amount : row.strategyQty === 0 ? 0 : editableDraftAmount(row.strategyQty, row.stock.price ?? null);
    return sum == null || amount == null ? null : sum + amount;
  }, 0);
  const selected = total(true);
  const recommended = total(false);
  const selectedRows = rows.filter(row => row.checked && row.qty > 0);
  const selectedCount = selectedRows.length;
  const orderValue = selectedRows.reduce((sum, row) => sum + (row.amount ?? Infinity), 0);
  const recommendedCount = rows.filter(row => row.strategyQty > 0).length;
  const cash = state.kite_sync?.available_margin;
  const held = state.kite_sync?.holdings_market_value;
  const assets = cash == null || held == null ? null : cash + held;
  const invalidRows = selectedRows.filter(({stock, qty}) => !bottomFishingLimitOrder(stock, qty)).map(({stock}) => stock.symbol);
  const blocker = kite.issue ?? (
    !selectedCount ? "Select a proposed buy with a positive quantity."
      : invalidRows.length ? `Use a whole quantity up to the strategy quantity for ${invalidRows.join(", ")}.`
      : cash == null || !Number.isFinite(cash) || orderValue > cash ? "Selected purchases exceed available Kite margin or margin is unavailable."
      : null
  );
  const allocation = (buys: number | null) => ({
    investments:buys == null || held == null ? null : held + buys,
    cash:buys == null || cash == null ? null : cash - buys,
  });
  function changeQty(symbol: string, value: string) {
    if (handoff !== "opened" && /^\d*$/.test(value) && Number.isSafeInteger(Number(value))) {
      setEdits(previous => ({...previous, [symbol]:value}));
    }
  }

  function openKiteBasket() {
    if (blocker || !kite.apiKey || handoff === "opened") return;
    const orders = selectedRows.flatMap(({stock, qty}) => {
      const order = bottomFishingLimitOrder(stock, qty);
      return order ? [order] : [];
    });
    if (orders.length !== selectedCount || new Set(orders.map(order => order.tradingsymbol)).size !== orders.length) {
      setOrderError("The selected rows contain a missing or duplicate order. Reopen the basket and review the selection.");
      return;
    }
    const apiKey = kite.apiKey;
    const trays = chunkKitePublisherBasket(orders);
    if (!window.confirm(`Open ${orders.length} LIMIT buy order${orders.length === 1 ? "" : "s"} in ${trays.length} Kite basket${trays.length === 1 ? "" : "s"}? Check your Kite account and confirm the orders there.`)) return;
    const targets: {name: string; popup: Window}[] = [];
    try {
      requireWorkflowOwner(owner);
      const prefix = `credx-bfs-${Date.now()}`;
      for (const [index] of trays.entries()) {
        const name = `${prefix}-${index}`;
        const popup = window.open("about:blank", name);
        if (!popup) throw new Error("Allow popups for Cred-X to open all selected Kite orders.");
        targets.push({name, popup});
      }
    } catch (error) {
      targets.forEach(({popup}) => popup.close());
      setOrderError(error instanceof Error ? error.message : "Could not open Kite.");
      return;
    }
    setOrderError("");
    dialog.ref.current?.focus();
    setHandoff("opened");
    try {
      trays.forEach((orders, index) => postKitePublisherBasket(apiKey, orders, targets[index].name));
    } catch {
      setOrderError("Some Kite baskets may have opened. Check those tabs and your Kite order book before retrying.");
    }
  }

  return createPortal(<div className="basket-review-backdrop" onClick={onClose}>
    <div {...dialog} role="dialog" aria-modal="true" aria-label="Bottom Fishing Final Basket" className="basket-review-panel" onClick={event => event.stopPropagation()}>
      <BasketResizeHandles panelRef={dialog.ref} owner={owner.id}/>
      <div className="basket-review-layout">
        <header className="flex items-start justify-between gap-4 border-b border-slate-200 p-5">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.35em] text-slate-400">Bottom Fishing · {output.mode}</div>
            <h3 className="mt-2 text-xl font-bold text-slate-950">Bottom Fishing Final Basket</h3>
            {output.finished_at && <p className="mt-2 text-xs font-semibold text-slate-600">Run #{output.request_id} · Saved {date(output.finished_at)} IST</p>}
          </div>
          <button type="button" onClick={onClose} aria-label="Close Bottom Fishing basket preview" className="rounded-full border border-slate-200 p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-700"><X className="size-5"/></button>
        </header>
        <div role="region" aria-label="Bottom Fishing basket, scroll to inspect" tabIndex={0} className="basket-review-content">
          <div className="sticky left-5 pt-3">
            {renderBasketAllocation(allocation(0), allocation(recommended), allocation(selected), assets, "INR")}
            <div className="mb-5 grid gap-3 md:grid-cols-2">
              <section className="rounded-2xl border border-emerald-100 bg-emerald-50 p-4">
                <h4 className="text-xs font-bold uppercase tracking-wide text-emerald-700">Buy Basket</h4>
                <p className="mt-2 text-2xl font-black text-emerald-950" aria-label="Preview basket amount">{money(selected)}</p>
                <p className="mt-2 text-sm text-emerald-900">{selectedCount} selected · {recommendedCount} sized by the strategy</p>
              </section>
              <section className="rounded-2xl border border-violet-200 bg-violet-50 p-4">
                <h4 className="text-xs font-bold uppercase tracking-wide text-violet-700">Kite portfolio</h4>
                <p className="mt-2 text-sm">Available margin <strong>{money(cash ?? null)}</strong></p>
                <p className="mt-1 text-xs text-slate-600">Holdings at synced market value · Preview amounts before fees</p>
                <p className="mt-1 text-xs text-slate-600">Market data {date(state.market_as_of ?? state.at)} IST</p>
              </section>
            </div>
            <ActionablesResult state={state}/>
            {state.error && <p role="alert" className="mb-3 text-sm text-red-700">{state.error}</p>}
            <h4 className="mb-2 text-lg font-bold text-slate-900">Basket decisions</h4>
          </div>
          <div className="basket-preview-scroll mb-5 w-max min-w-full rounded-2xl border border-slate-200">
            <SortableDataTable aria-label="Bottom Fishing basket decisions" className="tabular-nums">
              <thead><tr>{columns.map(column => <th scope="col" className="whitespace-nowrap" key={column}
                title={column === "Return" ? "(Target − Buy price) / Buy price, before fees" : undefined}>{column}</th>)}</tr></thead>
              <tbody>
                {rows.map(({stock:row,strategyQty,qty,eligible,checked}) => <tr key={row.symbol} className="whitespace-nowrap bg-white text-slate-700">
                  <td><input type="checkbox" aria-label={`Select ${row.symbol}`} disabled={!eligible || handoff === "opened"} checked={checked}
                    onChange={event => {
                      const selected = event.target.checked;
                      setExcluded(previous => {
                        const next = new Set(previous);
                        if (selected) next.delete(row.symbol);
                        else next.add(row.symbol);
                        return next;
                      });
                    }}/></td>
                  <td className="font-bold text-slate-950"><TradingViewSymbolLink symbol={row.symbol} /></td>
                  <td><span className={'rounded-full px-3 py-1 text-xs font-bold ' + (strategyQty > 0 ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-700')}>{calculation.button(row,"reason")}</span></td>
                  <td className="font-semibold text-slate-800"><ScoreCalculation row={row} output={output}/></td>
                  {(["price","breakout","max_buy"] as const).map(field=><td key={field}>{calculation.button(row,field)}</td>)}
                  <td><BasketDraftUnits symbol={row.symbol} action="Buy" units={qty}
                    onChange={value => changeQty(row.symbol, String(value))}>
                    <input aria-label={row.symbol + " preview Qty"} inputMode="numeric" pattern="[0-9]*" autoComplete="off"
                      readOnly={handoff === "opened"}
                      className="w-16 bg-transparent py-2 text-center text-inherit focus-visible:outline-blue-600"
                      aria-haspopup="dialog" title="View quantity calculation" onClick={()=>calculation.open(row,"qty")}
                      onKeyDown={event=>{if(event.key==="Enter"){event.preventDefault();calculation.open(row,"qty");}}}
                      value={edits[row.symbol] ?? strategyQty} onFocus={event => event.currentTarget.select()}
                      onChange={event => changeQty(row.symbol, event.target.value)}
                      onBlur={() => { if (edits[row.symbol] !== undefined) changeQty(row.symbol, String(qty)); }}/>
                  </BasketDraftUnits></td>
                  {(["amount","stop","target","potentialReturn","rr"] as const).map(field=><td key={field}>{calculation.button(row,field)}</td>)}
                </tr>)}
                {!rows.length && <tr><td colSpan={columns.length} className="text-slate-500">{state.error ? "No final basket was produced." : state.at ? "No entry qualified in this run." : "Awaiting the first completed run."}</td></tr>}
              </tbody>
            </SortableDataTable>
          </div>
        </div>
        <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-sm">
          <div>
            <p><strong>{selectedCount} selected</strong> · Review and confirm LIMIT orders in Kite.</p>
            {handoff === "opened" && !orderError && <p role="status">Kite baskets opened. Review each tab to place its orders.</p>}
            {orderError && <p role="alert" className="text-red-700">{orderError}</p>}
            {handoff !== "opened" && blocker && <p className="text-amber-800">{blocker}</p>}
          </div>
          <button type="button" className="rounded-full border border-slate-200 px-4 py-2 font-semibold text-blue-700 disabled:text-slate-400"
            disabled={handoff === "opened" || !Object.keys(edits).length} onClick={() => { dialog.ref.current?.focus(); setEdits({}); }}>Reset quantities</button>
          <button type="button" className="rounded-full bg-blue-600 px-4 py-2 font-semibold text-white disabled:opacity-50"
            disabled={Boolean(blocker) || handoff === "opened"} onClick={openKiteBasket}>Place Order in Kite</button>
        </footer>
      </div>
      {calculation.popup(row=><label className="mt-4 flex items-center gap-3 font-semibold">
        Edit preview quantity
        <input inputMode="numeric" pattern="[0-9]*" className="w-24 rounded border px-2 py-1"
          readOnly={handoff === "opened"}
          value={edits[row.symbol] ?? row.qty ?? 0} onFocus={event=>event.currentTarget.select()}
          onChange={event=>changeQty(row.symbol,event.target.value)}/>
      </label>)}
    </div></div>, document.body);
}
