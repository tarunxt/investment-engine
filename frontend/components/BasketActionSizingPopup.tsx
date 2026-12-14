"use client";
import { BasketMetricPopup } from "./BasketMetricPopup";
import { formatBasketDisplayCurrency, formatBasketIntegerCurrency } from "@/lib/basketDisplayCalculations";
import type { basketActionSizing } from "@/lib/basketActionSizing";

export function BasketActionSizingPopup({ title, symbol, exchange, calculation, portfolioValue, availableMargin, snapshot, priceSource, priceAsOf, holdingSource, draftUnits, referenceEstimate = false, onClose }: {
  title: "Action Zerodha Stocks" | "Action Zerodha Amount"; symbol: string; exchange: string;
  calculation: ReturnType<typeof basketActionSizing>; draftUnits?: number; portfolioValue?: number | null; availableMargin?: number | null;
  snapshot: string | null; priceSource?: string; priceAsOf?: string; holdingSource?: string; referenceEstimate?: boolean; onClose: () => void;
}) {
  const c = calculation, shares = title === "Action Zerodha Stocks";
  const priceLabel = referenceEstimate ? "Reference price" : "Upstox LTP";
  const number = (value: number | null | undefined) => typeof value === "number" && Number.isFinite(value) ? value.toLocaleString("en-IN", { maximumFractionDigits: 10 }) : "Unavailable";
  const signed = (value: number | null) => value === null ? "Unavailable" : `${value > 0 ? "+" : ""}${number(value)}`;
  const money = (value: number | null | undefined) => value == null ? "Unavailable" : `${value > 0 ? "+" : ""}${formatBasketDisplayCurrency(value, "INR")}`;
  const percent = (value: number | null) => value === null ? "Unavailable" : `${number(value * 100)}%`;
  const summary = {
    label: `${c.direction} · display action`, value: shares && draftUnits !== undefined ? number(draftUnits) : shares ? signed(c.stocks) : formatBasketIntegerCurrency(c.amount, true),
    subtitle: shares && draftUnits !== undefined ? `Suggested magnitude ${number(c.stocks === null ? null : Math.abs(c.stocks))}; edited draft Units ${number(draftUnits)}. Direction: ${c.direction}.` : shares && c.targetShares != null ? `Issuer-constrained target ${number(c.targetShares)} shares less current holdings ${number(c.holdingQuantity)}.` : shares ? c.fullExit ? `Target Weight = 0: sell the known holding quantity, ${number(c.holdingQuantity)} shares.` : `ROUND((${number(c.totalAssets)} × ${number(c.difference)}) / ${number(c.price)}, 0), capped at current holdings for sells.` : `${signed(c.stocks)} shares × ${formatBasketDisplayCurrency(c.price, "INR")} = ${money(c.amount)}`,
    metrics: shares ? [{ label: "Total Assets", value: formatBasketDisplayCurrency(c.totalAssets, "INR") }, { label: "Weight Difference", value: percent(c.difference) }, { label: priceLabel, value: formatBasketDisplayCurrency(c.price, "INR") }] : [{ label: "Action shares", value: signed(c.stocks) }, { label: priceLabel, value: formatBasketDisplayCurrency(c.price, "INR") }, { label: "Direction", value: c.direction }],
    notice: c.reason || (referenceEstimate ? "Reference-price estimate for review. Orders require a current Upstox quote." : "Uses genuine Upstox LTP only. Positive values buy; negative values sell. Draft Units initialize from the Action quantity magnitude and can be edited. Selection does not assert execution validity."), warning: true,
  };
  return <BasketMetricPopup title={title} eyebrow={`${exchange}:${symbol} / Zerodha`} summary={summary} onClose={onClose} wide>
    <p>{draftUnits !== undefined ? `Editable Units = ${number(draftUnits)}; suggested magnitude = ${number(c.stocks === null ? null : Math.abs(c.stocks))}. Manual changes do not rewrite the suggested Action calculation. Draft Amount = ${number(draftUnits)} × ${number(c.price)} = ${c.price === null ? "Unavailable" : money(draftUnits * c.price)}. Manual delta from the suggestion = ${number(c.stocks === null ? null : draftUnits - Math.abs(c.stocks))}. Submission still requires fresh data and broker validation.` : ""}</p>
    <p>Total Assets = Portfolio Exposure (settled + T1) + Available Margin = {number(portfolioValue)} + {number(availableMargin)} = {number(c.totalAssets)} INR. Snapshot: {snapshot ?? "Unavailable"}.</p>
    <p>Weight Difference = Target Weight − Current Weight = {percent(c.targetWeight)} − {percent(c.currentWeight)} = {percent(c.difference)}. The formula uses the fraction {number(c.difference)}, not its percentage display.</p>
    <p>{priceLabel}: {number(c.price)} INR. Source: {priceSource ?? "Unavailable"}. Price as of: {priceAsOf ?? "Unavailable"}. {!referenceEstimate && "No Quoted LTP, holdings-price or Limit Price substitute is used."}</p>
    {c.targetShares != null ? <p>Action shares = issuer-constrained target {number(c.targetShares)} − held {number(c.holdingQuantity)} = {signed(c.stocks)}.</p> : c.fullExit ? <p>Zero-target Sell All rule: Action Zerodha Stocks = −current holding quantity = {signed(c.stocks)}. The exact known holding quantity is retained without rounding, including a fractional display total. {referenceEstimate ? "The estimated amount uses the displayed reference price." : "Amount still requires Upstox LTP."} Sellable units are verified separately.</p> : <>
      <p>Raw action value = Total Assets × Weight Difference = {number(c.totalAssets)} × {number(c.difference)} = {number(c.rawAmount)} INR.</p>
      <p>Raw action shares = {number(c.rawAmount)} / {number(c.price)} = {number(c.rawStocks)}. Nearest whole-share ROUND, halves away from zero = {number(c.roundedStocks)}. Sell cap = FLOOR(current holdings) = {number(c.sellCap)} when selling. Final Action Zerodha Stocks = {signed(c.stocks)}.</p>
    </>}
    <p>Current exact-venue holding quantity: {number(c.holdingQuantity)}. Source: {holdingSource ?? "Unavailable"}. A sell cannot exceed the known holdings; missing holdings prevent a capped sell calculation.</p>
    <p>Action Zerodha Amount = Action Zerodha Stocks × {priceLabel} = {signed(c.stocks)} × {number(c.price)} = {money(c.amount)}. {c.reason}</p>
    {!referenceEstimate && <p>Display only · Orders unchanged. Draft Units use this calculation as the suggestion; any manual edit is shown separately. Target Zerodha Stocks/Amount and executable order drafts remain separate. Amounts are shown rounded to nearest integer while these calculations retain full precision. Existing cash, whole-share, selection and broker validation safeguards remain in force.</p>}
  </BasketMetricPopup>;
}
