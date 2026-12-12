export type BasketPilotRow = {
  id: string;
  listing: string;
  side: "BUY" | "SELL";
  ready: boolean;
};

export function initialReadyBuys(rows: readonly BasketPilotRow[]): ReadonlySet<string> {
  return new Set(rows.filter(row => row.side === "BUY" && row.ready).map(row => row.id));
}

export function parkedPilotBuy(row: BasketPilotRow | undefined, initiallyReady: ReadonlySet<string> | null) {
  return initiallyReady !== null && row?.side === "BUY" && !initiallyReady.has(row.id);
}

/** Remove parked buys after normal allocation. Keep the order, budget decisions and sells. */
export function restrictPilotDefaults(ids: readonly string[], rows: ReadonlyMap<string, BasketPilotRow>,
                                      initiallyReady: ReadonlySet<string> | null): string[] {
  return ids.filter(id => !parkedPilotBuy(rows.get(id), initiallyReady));
}
