import type { Row } from "./model";

export function bottomFishingLimitOrder(row: Row, quantity: number) {
  const symbol = /^NSE:([A-Z0-9&.-]{1,40})$/.exec(row.symbol)?.[1];
  const cap = Math.min(row.price ?? 0, row.max_buy ?? 0);
  const price = Number(cap.toFixed(2));
  if (row.reason !== "Proposed buy" || !symbol || !Number.isSafeInteger(quantity) || quantity <= 0
    || !Number.isSafeInteger(row.qty) || quantity > row.qty! || !Number.isFinite(price) || price <= 0 || price > cap + 1e-8) {
    return null;
  }
  return {
    variety: "regular", tradingsymbol: symbol, exchange: "NSE", transaction_type: "BUY",
    order_type: "LIMIT", quantity, price, product: "CNC", validity: "DAY", readonly: true, tag: "credxbfs",
  } as const;
}
