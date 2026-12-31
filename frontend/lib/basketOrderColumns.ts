type BasketMarket = "india" | "us";

export function basketSizingColumns(market: BasketMarket, includeEntry: boolean) {
  const broker = market === "india" ? "Zerodha" : "Indmoney";
  return [
    "Historical Weighted Score", ...(includeEntry ? ["Entry"] : []), "Current Weight", "Target Weight",
    "Weight Difference", "Action New", `Action ${broker} Stocks`, `Action ${broker} Amount`,
    `Target ${broker} Stocks`, `Target ${broker} Amount`,
  ];
}

export function basketOrderColumnIds(market: BasketMarket) {
  return [
    "Selection", "Stock", "Screener", "Score", "Consensus", "Side",
    ...basketSizingColumns(market, true),
    "Units", "%", market === "india" ? "Upstox LTP" : "Vendor LTP",
    "Quoted LTP", "Limit Price", "Amount", "Order Type", "Status",
  ];
}

export function basketOrderColumnNames(market: BasketMarket, scoreDays: number) {
  return {
    "Score": "Current Workflow final score",
    "Historical Weighted Score": `${scoreDays}-day mean of Workflow final score`,
    ...(market === "india" ? {
      "Consensus": "Votes for proposed trade", "Side": "Trade side",
      "Action New": "Proposed trade", "Quoted LTP": "Order estimate price",
    } : {
      "Action New": "Allocation estimate", "Vendor LTP": "Alpaca IEX price",
      "Action Indmoney Stocks": "Action IndMoney Stocks", "Action Indmoney Amount": "Action IndMoney Amount",
      "Target Indmoney Stocks": "Target IndMoney Stocks", "Target Indmoney Amount": "Target IndMoney Amount",
    }),
  };
}
