import {date, num, type Output, type Row} from "./model";
import {editableDraftAmount} from "@/lib/basketEditableDraft";
import {formatBasketDisplayCurrency} from "@/lib/basketDisplayCalculations";

export const valueLabels = {
  reason:"Decision", price:"Price", breakout:"Breakout", max_buy:"Max buy", qty:"Qty",
  amount:"Amount", stop:"Stop", target:"Target", potentialReturn:"Return", rr:"Net R/R",
};
export type ValueField = keyof typeof valueLabels;
export const decisionFields = ["price","breakout","max_buy","qty","amount","stop","target","rr"] as const;
export type Draft = {quantity:number; edited:boolean};

const exact = (n?:number|null) => n == null ? "—" : n.toLocaleString("en-IN",{maximumFractionDigits:6});
const buyFactor = 1.002, sellFactor = 0.998; // Paper strategy v1, 0.20% cost per side.
const costNote = "The strategy allows 0.20% for charges and slippage on each side.";
const unavailable = "This run did not save all the inputs for this calculation.";

export function valueText(field:ValueField, row:Row, draft?:Draft) {
  const qty = draft?.quantity ?? row.qty;
  switch (field) {
    case "reason": return row.reason;
    case "qty": return num(qty);
    case "amount": {
      const amount = qty === 0 ? 0 : editableDraftAmount(qty ?? null, row.price ?? null);
      return draft ? formatBasketDisplayCurrency(amount) : num(amount ?? undefined);
    }
    case "potentialReturn":
      return row.price && row.price > 0 && row.target && row.target > 0
        ? ((row.target-row.price)/row.price).toLocaleString("en-IN",{style:"percent",minimumFractionDigits:2,maximumFractionDigits:2}) : "—";
    default: return num(row[field]);
  }
}

export function calculationLines(field:ValueField, row:Row, output:Output, draft?:Draft):string[] {
  const setup = output.state.setups?.[row.symbol];
  const {price,stop,target,breakout,max_buy:maxBuy} = row;
  const {low,high,tick,breakout_highs:highs} = setup ?? {};
  const qty = draft?.quantity ?? row.qty;
  const width = high != null && low != null ? high-low : undefined;
  const stamp = output.state.at ?? output.state.market_as_of;
  const reason = `Saved decision · ${row.reason}`;
  const sizing = row.sizing;
  switch (field) {
    case "price":
      return ["Price = closing trade price of the completed five-minute Upstox candle.",
        stamp ? `Candle ending ${date(stamp)} IST · ${row.symbol}` : "Candle time unavailable in this run.",
        price != null ? `Observed close = ₹${exact(price)}` : reason];
    case "breakout": {
      const steps = ["Breakout = highest adjusted daily high of the preceding three sessions + one exchange tick."];
      if (highs?.length === 3 && tick != null) {
        steps.push(`max(${highs.map(exact).join(", ")}) + ${exact(tick)} = ₹${exact(Math.max(...highs)+tick)}`);
      } else if (breakout != null && tick != null) {
        steps.push(`Implied highest high = ₹${exact(breakout)} − ₹${exact(tick)} = ₹${exact(breakout-tick)}. The three individual highs were not saved.`);
      } else steps.push(unavailable);
      return steps;
    }
    case "stop":
    case "target": {
      const base = field === "stop" ? low : high;
      return [field === "stop" ? "Stop = range low − 10% of the range." : "Target = range high − 10% of the range.",
        width != null && base != null ? `Adjusted daily range = ₹${exact(high)} − ₹${exact(low)} = ₹${exact(width)}` : unavailable,
        ...(width != null && base != null ? [`₹${exact(base)} − 0.10 × ₹${exact(width)} = ₹${exact(base-.1*width)}`] : [])];
    }
    case "max_buy": {
      const raw = stop != null && target != null ? (target+2*stop)*sellFactor/(3*buyFactor) : undefined;
      return ["Max buy is the highest exchange tick that preserves 2:1 reward to risk after costs.",costNote,
        "Unrounded ceiling = (target + 2 × stop) × 0.998 ÷ (3 × 1.002).",
        raw != null ? `(${exact(target)} + 2 × ${exact(stop)}) × 0.998 ÷ (3 × 1.002) ≈ ₹${exact(raw)}` : unavailable,
        tick != null ? `Round down to a ₹${exact(tick)} tick · saved ceiling ₹${exact(maxBuy)}` : "The tick size was not saved."];
    }
    case "rr": {
      const steps = ["Net R/R = net reward per share ÷ net risk per share.", costNote];
      if (price == null || target == null || stop == null) return [...steps, unavailable];
      const reward = target*sellFactor-price*buyFactor, risk = price*buyFactor-stop*sellFactor;
      return [...steps, `Reward = ${exact(target)} × 0.998 − ${exact(price)} × 1.002 = ₹${exact(reward)}`,
        `Risk = ${exact(price)} × 1.002 − ${exact(stop)} × 0.998 = ₹${exact(risk)}`,
        risk > 0 ? `${exact(reward)} ÷ ${exact(risk)} ≈ ${exact(reward/risk)}. Saved to four decimals and displayed to two.` : "The ratio requires positive risk."];
    }
    case "qty": {
      const steps = [reason];
      if (sizing) {
        steps.push(`Paper capital ₹${exact(sizing.capital)} · available cash ₹${exact(sizing.cash)} · already reserved risk ₹${exact(sizing.reserved_risk)}.`,
          `Order cap = 10,000 ÷ ${exact(price)} = ${exact(sizing.order_cap)} shares`,
          `Cash cap = ${exact(sizing.cash)} ÷ (${exact(price)} × 1.002) = ${exact(sizing.cash_cap)} shares`,
          `Trade risk cap = ${exact(sizing.capital)} × 0.005 ÷ ${exact(row.risk)} = ${exact(sizing.trade_risk_cap)} shares`,
          `Portfolio risk cap = (${exact(sizing.capital)} × 0.015 − ${exact(sizing.reserved_risk)}) ÷ ${exact(row.risk)} = ${exact(sizing.portfolio_risk_cap)} shares`,
          `Round the smallest cap down to whole shares, with a minimum of zero. Strategy quantity = ${row.qty ?? 0}.`);
      } else if (row.qty != null || row.reason === "Cash or planned-risk limit") {
        steps.push(`Strategy quantity = ${row.qty ?? 0}. The run did not save the per-order, cash and risk limits used for sizing.`);
      } else steps.push("No strategy quantity was assigned to this row.");
      if (draft) steps.push(`${draft.edited ? "Edited preview quantity" : "Basket preview quantity"} = ${draft.quantity} shares.`);
      return steps;
    }
    case "amount":
      return [`Amount before fees = ${draft ? "preview" : "strategy"} quantity × price per share.`,
        qty === 0 ? "0 shares selected · amount = ₹0." : qty == null ? `No strategy quantity was assigned. ${reason}` :
          price == null ? `${qty} shares selected. Price unavailable in this run.` : `${qty} × ₹${exact(price)} = ₹${exact(qty*price)}`];
    case "potentialReturn":
      return ["Potential return before fees = (target − price) ÷ price × 100%.",
        price != null && price>0 && target != null && target>0 ? `(${exact(target)} − ${exact(price)}) ÷ ${exact(price)} × 100% ≈ ${valueText(field,row)}` : unavailable];
    case "reason":
      return [reason, `Score ≥ 70 · saved score ${num(row.score)}`,
        `Fresh breakout requires previous five-minute close < breakout ≤ current close · ${exact(row.previous_close)} < ${exact(breakout)} ≤ ${exact(price)}`,
        `Entry also requires positive risk and price ≤ max buy · ₹${exact(price)} ≤ ₹${exact(maxBuy)}`,
        ...(row.reason==="Closing score only" ? ["This closing review recorded a score without generating an entry."] : [])];
  }
}
