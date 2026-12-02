"use client";
import { useState } from "react";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { money, percentage, type Portfolio, type Row } from "./portfolio";
import s from "./portfolio.module.css";

type Column = keyof Pick<
  Row,
  | "symbol"
  | "quantity"
  | "average"
  | "price"
  | "cost"
  | "value"
  | "pnl"
  | "pct"
  | "weight"
  | "day"
  | "dayPct"
>;
export function Holdings({
  p,
  query,
  onQuery,
}: {
  p: Portfolio;
  query: string;
  onQuery: (q: string) => void;
}) {
  const [order, setOrder] = useState<{ key: Column; ascending: boolean }>({
    key: "value",
    ascending: false,
  });
  const [expanded, setExpanded] = useState("");
  const india = p.market === "india";
  const cols: Partial<Record<Column, string>> = {
    symbol: "Holding",
    quantity: "Qty",
    average: "Average",
    price: india ? "LTP" : "Market",
    cost: "Invested",
    value: "Current",
    pnl: "P&L",
    ...(india ? { day: "Day change" } : { pct: "P&L %", dayPct: "1D %" }),
    weight: "Weight",
  };
  const keys = Object.keys(cols) as Column[];
  const rows = p.rows
    .filter((r) =>
      (r.symbol + " " + r.name + " " + (r.exchange ?? ""))
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
    )
    .sort((a, b) => {
      const lhs = a[order.key],
        rhs = b[order.key];
      if (lhs == null || rhs == null)
        return lhs == null ? (rhs == null ? 0 : 1) : -1;
      const cmp =
        typeof lhs === "string"
          ? lhs.localeCompare(String(rhs))
          : lhs - Number(rhs);
      return order.ascending ? cmp : -cmp;
    });
  function fmt(r: Row, k: Column) {
    if (k === "symbol") return r.symbol;
    if (k === "quantity")
      return (
        r.quantity?.toLocaleString("en-IN", { maximumFractionDigits: 12 }) ??
        "—"
      );
    if (["pct", "dayPct", "weight"].includes(k)) return percentage(r[k]);
    return money(p.market, r[k]);
  }
  return (
    <section className={s.card}>
      <div className={s.tools}>
        <h2>{india ? "Equity holdings" : "Parsed holdings"}</h2>
        <input
          type="search"
          aria-label="Search holdings"
          value={query}
          placeholder="Search holdings"
          onChange={(e) => onQuery(e.target.value)}
        />
      </div>
      <p>
        {rows.length} of {p.rows.length} holdings
        {india ? " · Quantities include T1 shares" : ""}
      </p>
      <div className={s.scroll}>
        <table className={s.holdings}>
          <thead>
            <tr>
              {keys.map((k) => (
                <th
                  key={k}
                  data-col={k}
                  aria-sort={
                    order.key === k
                      ? order.ascending
                        ? "ascending"
                        : "descending"
                      : "none"
                  }
                >
                  <button
                    onClick={() =>
                      setOrder({
                        key: k,
                        ascending:
                          order.key === k ? !order.ascending : k === "symbol",
                      })
                    }
                  >
                    {cols[k]}{" "}
                    {order.key === k ? (order.ascending ? "↑" : "↓") : "↕"}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={(r.exchange ?? "") + r.symbol + i}>
                {keys.map((k) => (
                  <td key={k} data-col={k}>
                    {k === "symbol" ? (
                      <>
                        <TradingViewSymbolLink
                          market={p.market}
                          symbol={r.symbol}
                          exchange={r.exchange}
                        />
                        <small>{r.name}</small>
                        <button
                          className={s.expand}
                          aria-expanded={expanded === r.symbol + i}
                          onClick={() =>
                            setExpanded(
                              expanded === r.symbol + i ? "" : r.symbol + i,
                            )
                          }
                        >
                          Details
                        </button>
                        {expanded === r.symbol + i && (
                          <dl className={s.mobileDetails}>
                            {keys
                              .filter(
                                (a) => !["symbol", "value", "pnl"].includes(a),
                              )
                              .map((a) => (
                                <div key={a}>
                                  <dt>{cols[a]}</dt>
                                  <dd>{fmt(r, a)}</dd>
                                </div>
                              ))}
                          </dl>
                        )}
                      </>
                    ) : (
                      <>
                        {fmt(r, k)}
                        {k === "quantity" && (r.pendingQuantity ?? 0) > 0 && (
                          <small>T1: {r.pendingQuantity?.toLocaleString("en-IN")}</small>
                        )}
                      </>
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!rows.length && (
        <p>
          {query
            ? "No holdings match your search."
            : "No holding rows in this capture."}
        </p>
      )}
    </section>
  );
}
