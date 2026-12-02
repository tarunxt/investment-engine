"use client";
import { useEffect, useState } from "react";
import { apiService } from "@/services/api";
import { URLs } from "@/lib/urls";
import { AllocationChart } from "../../dashboard/distributions/AllocationChart";
import {
  breakdown,
  evidencePollInterval,
  evidenceRefreshInterval,
  families,
  industries,
  ist,
  pieces,
  sum,
  titles,
  unknown,
  type Basis,
  type Slice,
  type Snapshot,
  type Style,
} from "../../dashboard/distributions/model";
import { money, percentage, type Portfolio } from "./portfolio";
import s from "./portfolio.module.css";

export function BrokerDistributions({
  p,
  openRow,
}: {
  p: Portfolio;
  openRow: (symbol: string) => void;
}) {
  const [basis, setBasis] = useState<Basis>("value"),
    [cash, setCash] = useState(false),
    [style, setStyle] = useState<Style>("Doughnuts");
  const [result, setResult] = useState<Snapshot | null>(null),
    [failed, setFailed] = useState(false),
    [retry, setRetry] = useState(0);
  const { market, at, latest, key } = p;
  useEffect(() => {
    if (!latest) return;
    let stopped = false,
      timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const next = await apiService.get<Snapshot>(
          URLs.dashboard.distributions(market),
          { cache: "no-store" },
        );
        if (stopped) return;
        setResult(next);
        setFailed(false);
        if (next.snapshot) {
          timer = setTimeout(read, next.evidence_state === "pending" ? evidencePollInterval : evidenceRefreshInterval);
        }
      } catch {
        if (!stopped) setFailed(true);
      }
    }
    void read();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [market, at, key, latest, retry]);
  const local: Snapshot = {
    market,
    snapshot: 1,
    at,
    complete: p.complete,
    cash: p.balance.cash?.value,
    cash_at: p.balance.cash?.at,
    rows: p.rows.map((r) => ({
      listing: r.exchange ? r.exchange + ":" + r.symbol : r.symbol,
      symbol: r.symbol,
      name: r.name,
      value: r.value,
      cost: r.cost,
      facts: {},
      signal: null,
    })),
  };
  const match =
    result?.at &&
    Date.parse(result.at) === Date.parse(at) &&
    (market === "india" || String(result.snapshot) === key) &&
    latest
      ? result
      : null;
  const { items, error } = pieces(local, basis, cash, null, true);
  const sorted = items.filter((x) => !x.cash).sort((a, b) => b.value - a.value);
  const top = sorted.slice(0, 5),
    rest = sorted.slice(5),
    liquid = items.filter((x) => x.cash);
  const colors = ["#409b96", "#9c8bd3", "#5886b0", "#e4a66c", "#96af96"];
  const slices: Slice[] = top.map((v, i) => ({
    label: v.holding!.listing,
    amount: v.value,
    color: colors[i],
    items: [v],
  }));
  if (rest.length)
    slices.push({
      label: "Remaining holdings",
      amount: sum(rest),
      items: rest,
      color: "#a9b8bf",
    });
  if (cash && liquid.length)
    slices.push({
      label: "Cash",
      amount: sum(liquid),
      items: liquid,
      color: "#d0ae5b",
    });
  const props = {
    scope: market,
    basis,
    style,
    visible: true,
    cash,
    dates: ist(at),
    currency: market,
    onHolding: openRow,
  };
  const classified = pieces(match ?? undefined, basis, cash, null, true);
  return (
    <div className={s.stack}>
      <div className={s.tools}>
        <h2>Portfolio distributions</h2>
        <label>
          Basis{" "}
          <select
            aria-label="Basis"
            value={basis}
            onChange={(e) => setBasis(e.target.value as Basis)}
          >
            <option value="value">Market value</option>
            <option value="cost">Invested cost</option>
          </select>
        </label>
        <button aria-pressed={cash} onClick={() => setCash(!cash)}>
          Include cash · {cash ? "On" : "Off"}
        </button>
        <label>
          View{" "}
          <select
            aria-label="View"
            value={style}
            onChange={(e) => setStyle(e.target.value as Style)}
          >
            {["Doughnuts", "100% bars", "Tables"].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </label>
      </div>
      <div className={s.hero}>
        <div>
          <h3>Largest five holdings</h3>
          <strong>
            {!error && sum(items) > 0
              ? percentage((100 * sum(top)) / sum(items))
              : "—"}
          </strong>
          <p>
            {error ??
              money(market, sum(top)) + " of " + money(market, sum(items))}
          </p>
          <small>
            {market === "us" ? "Parsed holdings" : "Equity holdings including T1"} ·{" "}
            {basis === "cost" ? "invested cost" : "market value"}
          </small>
        </div>
        <AllocationChart
          {...props}
          family="positions"
          title="Portfolio concentration"
          slices={slices}
          error={error}
        />
      </div>
      {cash && <p>Cash captured {ist(p.balance.cash?.at)}</p>}
      <h3>Holdings breakdowns</h3>
      {!match ? (
        <div className={s.card} role="status">
          {!latest
            ? "Classification history is unavailable for this saved capture."
            : failed
              ? "Classification read failed."
              : result
                ? "Latest classifications belong to a different capture."
                : "Loading classifications…"}{" "}
          {latest && (
            <button onClick={() => setRetry((v) => v + 1)}>Retry</button>
          )}
        </div>
      ) : (
        <>
          <p>
            Classifications last run {ist(match.enriched_at)} ·{" "}
            {match.evidence_state ?? "unavailable"}
          </p>
          <div className={s.grid}>
            {families.map((f) => {
              const error =
                classified.error ||
                (f === "action" && match.action_state === "unavailable"
                  ? "Action history temporarily unavailable."
                  : null);
              const groups = breakdown(
                f,
                classified.items,
                industries(classified.items),
                cash,
              );
              const base = sum(classified.items.filter((x) => !x.cash)),
                missing =
                  groups.find((x) => x.label === unknown[f])?.amount ?? 0;
              return (
                <div key={f}>
                  <AllocationChart
                    {...props}
                    title={titles[f]}
                    family={f}
                    slices={groups}
                    error={error}
                  />
                  <small>
                    Classified holdings value ·{" "}
                    {error || base <= 0
                      ? "—"
                      : percentage(((base - missing) * 100) / base)}
                  </small>
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
