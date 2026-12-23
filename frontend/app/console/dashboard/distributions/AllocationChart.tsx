"use client";
import { useState } from "react";
import dynamic from "next/dynamic";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import {
  ist,
  marketNames,
  money as dashboardMoney,
  percent,
  sourceDetail,
  unknown,
  sum,
  type Basis,
  type Family,
  type Market,
  type Scope,
  type Slice,
  type Style,
} from "./model";
import s from "./distribution.module.css";

const DashboardDetailDialog = dynamic(() => import("../_components/DashboardDetailDialog"));
const usdMoney = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

type Props = {
  title: string;
  scope: Scope;
  family: Family | "region" | "positions";
  slices: Slice[];
  style: Style;
  visible: boolean;
  basis: Basis;
  cash: boolean;
  dashboardBreakdown?: boolean;
  hideCashLabel?: boolean;
  error?: string | null;
  dates: string;
  onHolding?: (symbol: string) => void;
  controls?: React.ReactNode;
  basket?: boolean;
  currency?: Market;
  notice?: string;
};
export function AllocationChart({
  title,
  scope,
  family,
  slices,
  style,
  visible,
  basis,
  cash,
  error,
  dates,
  dashboardBreakdown = false,
  hideCashLabel = false,
  onHolding,
  controls,
  basket = false,
  currency,
  notice,
}: Props) {
  const [hover, setHover] = useState<string | null>(null),
    [detail, setDetail] = useState<{ label: string; trigger: HTMLElement | null } | null>(null);
  const [expanded, setExpanded] = useState(false);
  const total = slices.reduce((n, v) => n + v.amount, 0);
  const legend = dashboardBreakdown && family !== "region" && family !== "positions"
    ? slices.filter(v => v.label !== unknown[family] || (v.amount !== 0 &&
        (dashboardMoney(v.amount, true) !== dashboardMoney(0, true) || percent(v.amount, total) !== percent(0, total))))
    : slices;
  const limited = dashboardBreakdown && legend.length > 8;
  // Dashboard holdings are already INR-converted; broker holdings and US basket amounts are native USD.
  const inDollars = currency === "us" || (basket && scope === "us");
  const money = (n: number) => inDollars && visible ? usdMoney.format(n) : dashboardMoney(n, visible);
  const chosen = slices.find((v) => v.label === detail?.label),
    active = slices.find((v) => v.label === hover);
  const signed = slices.some((v) => v.items.some((p) => p.value < 0)),
    incomplete = slices.some((v) => v.amountUnavailable),
    showGraph = !error && !signed && (basket || !incomplete) && total > 0;
  const info = [
    basket ? "Estimated trade amount" : basis === "cost" ? "Invested cost" : "Market value",
    ...(hideCashLabel ? [] : [cash ? "Cash included" : "Cash excluded"]),
  ].join(" · ");
  const stockCount = (count: number) => `${count} stock${count === 1 ? "" : "s"}`;
  const sliceAmount = (v: Slice) => v.amountUnavailable
    ? v.amount > 0 ? money(v.amount) + " priced" : "Unavailable"
    : money(v.amount);
  const sliceInfo = (v: Slice) => {
    const category = basket ? `${v.label} (${stockCount(v.items.length)})` : v.label;
    return incomplete ? `${category}: ${sliceAmount(v)}`
      : `${category}: ${sliceAmount(v)} of ${money(total)} · ${percent(v.amount, total)}`;
  };
  function openDetails(label: string) {
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setDetail({ label, trigger });
  }
  function events(v: Slice) {
    return {
      onMouseEnter: () => setHover(v.label),
      onMouseLeave: () => setHover(null),
      onFocus: () => setHover(v.label),
      onBlur: () => setHover(null),
      onClick: () => {
        setHover(null);
        openDetails(v.label);
      },
      "aria-label": sliceInfo(v),
    };
  }
  const positive = slices.filter((v) => v.amount > 0);
  return (
    <article
      className={s.card}
      onKeyDown={(e) => {
        if (e.key === "Escape") setHover(null);
      }}
    >
      <div className={s.cardHead}>
        <b>{title}</b>
        {controls}
        <span>{info}</span>
      </div>
      {notice && <p role="status">{notice}</p>}
      {error ? (
        <p role="status">{error}</p>
      ) : (
        <>
          <div
            className={
              style === "Doughnuts" && showGraph ? s.inside : undefined
            }
          >
            {showGraph && style === "Doughnuts" ? (
              <div className={s.ring}>
                <svg viewBox="0 0 100 100" aria-label={title + " distribution"}>
                  {positive.map((v, index) => {
                    const share = v.amount / total;
                    const a =
                      positive
                        .slice(0, index)
                        .reduce((n, slice) => n + slice.amount, 0) / total;
                    const start = a + share;
                    const point = (f: number, r: number) =>
                      [
                        50 + r * Math.sin(f * 2 * Math.PI),
                        50 - r * Math.cos(f * 2 * Math.PI),
                      ].join(" ");
                    const d = `M ${point(a, 47)} A 47 47 0 ${share > 0.5 ? 1 : 0} 1 ${point(start, 47)} L ${point(start, 32)} A 32 32 0 ${share > 0.5 ? 1 : 0} 0 ${point(a, 32)} Z`;
                    const props = {
                      ...events(v),
                      tabIndex: 0,
                      role: "button",
                      onKeyDown: (e: React.KeyboardEvent) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          openDetails(v.label);
                        }
                      },
                    };
                    return share >= 1 ? (
                      <circle
                        key={v.label}
                        {...props}
                        cx="50"
                        cy="50"
                        r="39.5"
                        fill="none"
                        stroke={v.color}
                        strokeWidth="15"
                      />
                    ) : (
                      <path
                        key={v.label}
                        {...props}
                        d={d}
                        fill={v.color}
                        stroke="white"
                        strokeWidth=".8"
                      />
                    );
                  })}
                </svg>
                <div className={s.center}>
                  {money(total)}
                  <small>{incomplete ? "Priced trades" : "Total"}</small>
                </div>
              </div>
            ) : (
              <div className={s.sum}>{incomplete ? total > 0 ? "Priced trades " + money(total) : "Trade amounts unavailable" : "Total " + money(total)}</div>
            )}
            {showGraph && style === "100% bars" && (
              <div className={s.bar}>
                {slices
                  .filter((v) => v.amount > 0)
                  .map((v) => (
                    <button
                      key={v.label}
                      {...events(v)}
                      style={{
                        background: v.color,
                        width: (100 * v.amount) / total + "%",
                      }}
                    />
                  ))}
              </div>
            )}
            <table className={s.legend}>
              <thead>
                <tr>
                  <th>Category</th>
                  <th>{inDollars ? "USD" : "₹ Lacs"}</th>
                  <th>Share</th>
                </tr>
              </thead>
              <tbody>
                {(limited && !expanded ? legend.slice(0, 8) : legend).map((v) => (
                  <tr key={v.label}>
                    <td>
                      <button {...events(v)}>
                        <i style={{ background: v.color }} />
                        {v.label}{basket ? ` (${v.items.length})` : ""}
                      </button>
                    </td>
                    <td>{sliceAmount(v)}</td>
                    <td>{incomplete ? "—" : percent(v.amount, total)}</td>
                  </tr>
                ))}
                {limited && <tr><td colSpan={3}>
                  <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
                    {expanded ? "Less" : "More"}
                  </button>
                </td></tr>}
              </tbody>
            </table>
          </div>
          {signed && <p>Signed balances shown in the table.</p>}
          {basket && incomplete && <p>Stock counts include all available action tags. Amounts cover trades with a usable price estimate.</p>}
          {!incomplete && total === 0 && <p>{basket ? "No estimated trades in this basket." : "Zero allocation in this scope."}</p>}
        </>
      )}
      {active && !error && (
        <div role="tooltip" className={s.tooltip}>
          <b>
            {active.label} · {marketNames[scope]}
          </b>
          <br />
          {sliceInfo(active)}
          <br />
          {scope === "combined" && !incomplete && (
            <>
              India{" "}
              {money(sum(active.items.filter((v) => v.market === "india")))}{" "}
              · US{" "}
              {money(sum(active.items.filter((v) => v.market === "us")))}
              <br />
            </>
          )}
          {info} · {dates}
          <br />
          {basket ? stockCount(active.items.length) : `${active.items.filter((i) => !i.cash).length} holdings`} · Select for
          details
        </div>
      )}
      {detail && chosen && <DashboardDetailDialog title={chosen.label+" · "+marketNames[scope]}
        description={info+" · "+sliceInfo(chosen)+" · "+dates} overlay={s.overlay} panel={s.drawer}
        closeClass={s.control} trigger={detail.trigger} onClose={() => setDetail(null)}>
            <div>
              {chosen.items.map((p, i) => {
                const { holding, market } = p;
                return (
                  <div className={s.detail} key={i}>
                    <b>
                      {holding ? onHolding ? (
                        <button type="button" onClick={() => { setDetail(null); onHolding(holding.symbol); }}>
                          {holding.listing}
                        </button>
                      ) : (
                        <TradingViewSymbolLink
                          symbol={holding.listing.startsWith("INDIA:") ? holding.symbol : holding.listing}
                          market={market}
                        >
                          {holding.listing}
                        </TradingViewSymbolLink>
                      ) : "Cash"} · {marketNames[market]}
                    </b>
                    <strong>{p.basket?.amountUnavailable ? "Unavailable" : money(p.value)}</strong>
                    <small>
                      {visible && p.basket?.units != null && `${p.basket.units.toLocaleString("en-IN", {maximumFractionDigits: 8})} units · `}
                      {sourceDetail(p, family, visible)} · Snapshot {ist(p.at)}
                    </small>
                  </div>
                );
              })}
              {!chosen.items.length && (
                <p>No invested holdings in this category.</p>
              )}
            </div>
      </DashboardDetailDialog>}
    </article>
  );
}
