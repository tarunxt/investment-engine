"use client";
import { useEffect, useRef, useState } from "react";
import { useLivePerformance } from "../../dashboard/performance/useLivePerformance";
import { formatCapture, liveSourceLabels } from "../../dashboard/performance/model";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { liveHoldingRows, money, percentage, type Portfolio, type Row } from "./portfolio";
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
  const live = useLivePerformance(p.market, p.latest, p.at);
  const current = liveHoldingRows(p, live);
  const holdings = current ?? p.rows;
  const anchor = useRef<HTMLElement>(null);
  useEffect(() => {
    if (window.location.hash !== "#portfolio-holdings") return;
    const frame = requestAnimationFrame(() => anchor.current?.scrollIntoView({ block: "start" }));
    return () => cancelAnimationFrame(frame);
  }, []);
  const quoteAt = current ? live?.portfolio?.as_of : undefined;
  const delayed = quoteAt && live?.market_open && Date.parse(live.checked_at) - Date.parse(quoteAt) > 120_000;

  const cols: Partial<Record<Column, string>> = {
    symbol: "Holding",
    quantity: "Qty",
    average: "Average",
    price: india ? "LTP" : "Market",
    cost: "Invested",
    value: "Current",
    pnl: "P&L",
    ...(india ? { day: "Day change", dayPct: "Day move %" } : { pct: "P&L %", day: "Day change", dayPct: "Day move %" }),
    weight: "Weight",
  };
  const keys = Object.keys(cols) as Column[];
  const rows = holdings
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
    <section className={s.card} id="portfolio-holdings" ref={anchor} style={{ scrollMarginTop: "6rem" }}>
      <div className={s.tools}>
        <div>
          <h2>Equity holdings</h2>
          <p>Last {india ? "Kite sync" : "INDmoney capture"}: <time dateTime={p.at}>{formatCapture(p.at)}</time></p>
          {current && quoteAt ? <p>{india && !live?.portfolio?.holdings_as_of ? "Live Kite holdings read" : "Live prices (oldest quote)"}: <time dateTime={quoteAt}>{formatCapture(quoteAt)}</time>{delayed ? " · Delayed" : ""}</p>
            : <p>{p.latest && live?.market_open ? "Waiting for current quotes · displaying saved values" : "Saved holdings · prices as captured"}</p>}
        </div>
        <input
          type="search"
          aria-label="Search holdings"
          value={query}
          placeholder="Search holdings"
          onChange={(e) => onQuery(e.target.value)}
        />
      </div>
      <p>
        {rows.length} of {holdings.length} holdings
        {india ? " · Quantities include T1 shares" : ""}
        {current && live?.portfolio?.holdings_as_of && (india ? " · Quantities from latest saved Kite capture" : " · Quantities from latest saved INDmoney capture")}
        {current?.some(row => row.price == null && (row.quantity ?? 0) > 0) && " · Some quotes unavailable; weights not estimated"}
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
                        {r.quoteAt && r.quoteSource && <small>{liveSourceLabels[r.quoteSource]} · {formatCapture(r.quoteAt)}</small>}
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
