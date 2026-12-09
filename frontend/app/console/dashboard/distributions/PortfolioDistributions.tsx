"use client";
import { useDashboardPreference } from "../preferences";
import { useCallback, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import type { AllocationResult } from "./ActionAllocation";
import { portfolioStrategies, portfolioStrategyNames, type PortfolioStrategy } from "@/lib/portfolioStrategies";
import { URLs } from "@/lib/urls";
import { apiService, APIError } from "@/services/api";
import { AllocationChart } from "./AllocationChart";
import { DistributionHistory } from "./DistributionHistory";
import {
  breakdown,
  evidencePollInterval,
  evidenceRefreshInterval,
  families,
  industries,
  ist,
  marketNames,
  money,
  orderBasketSlices,
  pieces,
  sum,
  titles,
  type Basis,
  type Market,
  type Piece,
  type Scope,
  type Slice,
  type Snapshot,
  type Style,
} from "./model";
import s from "./distribution.module.css";

const ActionAllocation = dynamic(() => import("./ActionAllocation"));

type DistributionState = {
  data?: Snapshot;
  failed: boolean;
  orderBasis?: { at: string | null; refresh: number };
};

function usePortfolioDistribution(market: Market, enabled: boolean, refresh: number, revision: string | number | null) {
  const [state, setState] = useState<DistributionState>({ failed: false });
  const nextEvidenceRefresh = useRef({ refresh: -1, dueAt: 0 });
  useEffect(() => {
    if (!enabled) return;

    const controller = new AbortController();
    const minimumCapture = typeof revision === "string" ? Date.parse(revision) : -Infinity;
    let timer: ReturnType<typeof setTimeout> | undefined;
    function schedule(delay: number, attempt = 0) {
      timer = setTimeout(() => void read(attempt), delay);
    }
    async function read(attempt = 0, snapshotUpdate = false) {
      try {
        const due = nextEvidenceRefresh.current;
        const savedOnly = due.refresh === refresh && (snapshotUpdate || Date.now() < due.dueAt);
        if (!savedOnly) nextEvidenceRefresh.current = { refresh, dueAt: Date.now() + evidenceRefreshInterval };
        const data = await apiService.get<Snapshot>(URLs.dashboard.distributions(market, savedOnly), {
          cache: "no-store",
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (minimumCapture !== -Infinity && !(Date.parse(data.at ?? "") >= minimumCapture)) {
          schedule(evidencePollInterval);
          return;
        }
        if (!savedOnly && !data.snapshot) nextEvidenceRefresh.current = { refresh, dueAt: Infinity };
        setState(previous => ({
          data,
          failed: false,
          // Each visible load or manual refresh can price the order basket once.
          // Saved portfolio updates keep the existing basket's quote subscription.
          orderBasis: savedOnly && previous.orderBasis?.refresh === refresh
            ? previous.orderBasis
            : { at: data.at ?? null, refresh },
        }));
        if (data.snapshot) {
          const dueAt = nextEvidenceRefresh.current.dueAt;
          if (data.evidence_state === "pending") schedule(evidencePollInterval);
          else if (Number.isFinite(dueAt)) schedule(Math.max(0, dueAt - Date.now()));
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        const transient = !(error instanceof APIError) || error.status >= 500 || error.status === 429;
        if (transient && attempt < 3) {
          schedule(3_000 * 2 ** attempt, attempt + 1);
          return;
        }
        setState(previous => ({ ...previous, failed: true }));
        if (transient) schedule(evidenceRefreshInterval);
      }
    }
    void read(0, true);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [enabled, market, refresh, revision]);
  return state;
}

type Props = {
  india: boolean;
  us: boolean;
  fx: number | null;
  fxAt: string | null;
  visible: boolean;
  refresh: number;
  kiteSnapshotAt: string | null;
  indmoneyRevision: number | null;
  cash: boolean;
  setCash: (value: boolean) => void;
};
export default function PortfolioDistributions({
  india,
  us,
  fx,
  fxAt,
  visible,
  refresh,
  kiteSnapshotAt,
  indmoneyRevision,
  cash,
  setCash,
}: Props) {
  const indiaDistribution = usePortfolioDistribution("india", india, refresh, kiteSnapshotAt);
  const usDistribution = usePortfolioDistribution("us", us, refresh, indmoneyRevision);
  const data = { india: indiaDistribution.data, us: usDistribution.data };
  const failed = { india: indiaDistribution.failed, us: usDistribution.failed };
  const orderBasis = { india: indiaDistribution.orderBasis, us: usDistribution.orderBasis };
  const [allocations, setAllocations] = useState<Partial<Record<Market, AllocationResult>>>({});
  const acceptAllocation = useCallback((result: AllocationResult) => {
    setAllocations(old => ({...old, [result.market]: result}));
  }, []);
  const [basis, setBasis] = useDashboardPreference<Basis>("basis", "value", [
    "value",
    "cost",
  ]);
  const [style, setStyle] = useDashboardPreference<Style>(
    "chartStyle",
    "Doughnuts",
    ["Doughnuts", "100% bars", "Tables"],
  );
  const [mobile, setMobile] = useDashboardPreference<Scope>(
    "marketScope",
    "combined",
    ["combined", "india", "us"],
  );
  const [limit, setLimit] = useDashboardPreference<number>(
    "positions",
    10,
    [5, 10, 20],
  );
  const [strategies, setStrategies] = useState<Record<Market, PortfolioStrategy>>({india: "ogs", us: "ogs"});
  const markets: Market[] = [
    ...(india ? ["india" as const] : []),
    ...(us ? ["us" as const] : []),
  ];
  const scopes: Scope[] = ["combined", ...markets];
  const perMarket = {
    india: pieces(data.india, basis, cash, fx),
    us: pieces(data.us, basis, cash, fx),
  };
  const error = (m: Market) =>
    failed[m]
      ? "Snapshot unavailable. Use Refresh board to retry."
      : !data[m]
        ? "Loading saved snapshot…"
        : perMarket[m].error;
  const issues = markets
    .map((m) => (error(m) ? marketNames[m] + " · " + error(m) : null))
    .filter(Boolean);
  const all = markets.flatMap((m) => perMarket[m].items);
  const top = industries(all);
  const selected = (scope: Scope) =>
    scope === "combined" ? all : perMarket[scope].items;
  const bottomFishingRows = perMarket.india.items.map(p => p.holding
    ? {...p, holding: {...p.holding, signal: p.holding.bfs_signal ?? null}} : p);
  const problem = (scope: Scope) =>
    scope === "combined" ? issues.join(" · ") : error(scope);
  const dates = (scope: Scope) =>
    markets
      .filter((m) => scope === "combined" || scope === m)
      .map(
        (m) =>
          marketNames[m] +
          " snapshot " +
          ist(data[m]?.at) +
          (cash && data[m]?.cash_at !== data[m]?.at
            ? " · Cash " + ist(data[m]?.cash_at)
            : ""),
      )
      .join(" · ");
  const mobileScope = scopes.includes(mobile) ? mobile : "combined";
  const scopeMarkets = (scope: Scope) => markets.filter(m => scope === "combined" || scope === m);
  const scopedBaskets = (scope: Scope) => scopeMarkets(scope).flatMap(m => {
    const allocation = allocations[m];
    return allocation && allocation.snapshotAt === orderBasis[m]?.at && !allocation.loading && !allocation.error
      ? [{market: m, at: allocation.snapshotAt, asOf: allocation.asOf, rows: allocation.rows}] : [];
  });
  const basketIssues = (scope: Scope) => scopeMarkets(scope).flatMap(m => {
    const allocation = allocations[m];
    const issue = failed[m] ? error(m)
      : orderBasis[m]?.at === null ? "Order basket snapshot unavailable."
      : allocation?.error || (!allocation || allocation.snapshotAt !== orderBasis[m]?.at || allocation.loading
        ? "Loading OG Strategy order basket…" : null);
    return issue ? [marketNames[m] + " · " + issue] : [];
  }).join(" · ");
  const common = { visible, cash, basis, style, hideCashLabel: true };
  const regionSlices: Slice[] = markets.map((m) => ({
    label: marketNames[m],
    color: m === "india" ? "#409b96" : "#9c8bd3",
    amount: sum(perMarket[m].items),
    items: perMarket[m].items,
  }));
  const totals = sum(all);
  const ranked = [...all.filter((r) => !r.cash)].sort(
    (a, b) => b.value - a.value,
  );
  const ranks: Slice[] = ranked.slice(0, limit).map((r, i) => ({
    label: (r.holding?.listing ?? "Holding") + " · " + marketNames[r.market],
    amount: r.value,
    items: [r],
    color: ["#5489b7", "#8f81c2", "#48a89c", "#e8ab6e", "#a8b99b"][i % 5],
  }));
  const other = ranked.slice(limit);
  if (other.length)
    ranks.push({
      label: "Remaining holdings",
      amount: sum(other),
      items: other,
      color: "#b7c4cb",
    });
  if (cash) {
    const balances = all.filter((r) => r.cash);
    ranks.push({
      label: "Cash",
      amount: sum(balances),
      items: balances,
      color: "#d0ae5b",
    });
  }
  const latest = (rows: Piece[]) =>
    rows
      .map((r) => r.holding?.signal?.as_of)
      .filter((v): v is string => !!v)
      .sort()
      .at(-1);
  const latestBasket = (scope: Scope) => scopedBaskets(scope).map(basket => basket.asOf ?? basket.at).sort().at(-1);
  return (
    <section className={s.panel} aria-label="Portfolio distributions">
      {markets.map(m => {
        const basis = orderBasis[m];
        return basis?.at && (
          <ActionAllocation key={m + ":" + basis.at + ":" + basis.refresh} market={m} snapshotAt={basis.at} onChange={acceptAllocation} />
        );
      })}
      <div className={s.head}>
        <div>
          <h2>Portfolio distributions</h2>
          <p>{markets.map((m) => marketNames[m]).join(" + ")} · INR lakhs</p>
        </div>
        <div className={s.controls}>
          <button
            className={s.switch}
            aria-label={cash ? "Exclude cash" : "Include cash"}
            aria-pressed={cash}
            onClick={() => setCash(!cash)}
          >
            {cash ? "Exclude cash" : "Include cash"}
          </button>
          <select
            className={s.control}
            aria-label="Amount basis"
            value={basis}
            onChange={(e) => setBasis(e.target.value as Basis)}
          >
            <option value="cost">Invested cost</option>
            <option value="value">Market value</option>
          </select>
        </div>
      </div>
      <div className={s.intro}>
        <div>
          <h3>India vs US</h3>
          <p>
            {basis === "cost" ? "Invested cost" : "Market value"}
          </p>
          <strong>{issues.length ? "—" : money(totals, visible)}</strong>
          <p>
            {!issues.length && (
              <>
                {money(sum(all.filter((v) => !v.cash)), visible)} holdings
                {cash &&
                  " + " +
                    money(sum(all.filter((v) => v.cash)), visible) +
                    " cash"}
              </>
            )}
          </p>
        </div>
        <AllocationChart
          {...common}
          title="Market allocation"
          family="region"
          scope="combined"
          slices={regionSlices}
          error={problem("combined")}
          dates={dates("combined")}
        />
      </div>
      <table className={s.balances}>
        <thead>
          <tr>
            <th>Market</th>
            <th>Holdings</th>
            {cash && <th>Cash</th>}
            <th>Total</th>
          </tr>
        </thead>
        <tbody>
          {markets.map((m) => (
            <tr key={m}>
              <th>{marketNames[m]}</th>
              <td>
                {error(m)
                  ? "—"
                  : money(
                      sum(perMarket[m].items.filter((r) => !r.cash)),
                      visible,
                    )}
              </td>
              {cash && (
                <td>
                  {error(m)
                    ? "—"
                    : money(
                        sum(perMarket[m].items.filter((r) => r.cash)),
                        visible,
                      )}
                </td>
              )}
              <td>
                {error(m) ? "—" : money(sum(perMarket[m].items), visible)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className={s.timestamps}>
        {markets.map((m) => (
          <span key={m}>
            <b>{marketNames[m]}</b> snapshot {ist(data[m]?.at, false)}
            {data[m]?.enriched_at && (
              <> · Classifications last run {ist(data[m]?.enriched_at, false)}</>
            )}
          </span>
        ))}
        {us && (
          <span>
            USD/INR {fx?.toFixed(4) ?? "unavailable"} · {ist(fxAt)}
          </span>
        )}
      </div>
      {markets.map((m) => {
        const d = data[m],
          reported = basis === "cost" ? d?.reported_cost : d?.reported_value;
        if (
          !d?.complete ||
          reported == null ||
          !d.rows?.every((r) => r[basis] != null)
        )
          return null;
        const delta = d.rows.reduce((x, r) => x + r[basis]!, 0) - reported;
        if (Math.abs(delta) < 0.005) return null;
        const native = m === "us" ? "US$" : "₹";
        return (
          <p key={m} className={s.notice}>
            {marketNames[m]} reconciliation · holdings sum differs from broker
            summary by {visible ? native + delta.toFixed(2) : "••••"}. Charts
            use holdings rows.
          </p>
        );
      })}
      {markets.some((m) => data[m]?.evidence_state === "pending") && (
        <p role="status">Refreshing classifications from market sources…</p>
      )}
      {markets.some((m) => data[m]?.evidence_state === "unavailable") && (
        <p role="status">
          Classification service temporarily unavailable. Broker totals are
          available.
        </p>
      )}
      <div className={s.head}>
        <h3>Holdings breakdowns</h3>
        <div className={s.controls}>
          {(["Doughnuts", "100% bars", "Tables"] as Style[]).map((v) => (
            <button
              key={v}
              className={s.control}
              aria-pressed={style === v}
              onClick={() => setStyle(v)}
            >
              {v}
            </button>
          ))}
          <select
            aria-label="Mobile market scope"
            className={s.mobile}
            value={mobileScope}
            onChange={(e) => setMobile(e.target.value as Scope)}
          >
            {scopes.map((v) => (
              <option key={v} value={v}>
                {marketNames[v]}
              </option>
            ))}
          </select>
        </div>
      </div>
      {families.map((f) => (
        <section key={f} className={s.group}>
          <div className={s.groupHead}>
            <h3>{titles[f]}</h3>
            {f === "action" && (
              <small>Latest OG Strategy basket {ist(latestBasket("combined"))}</small>
            )}
          </div>
          {f === "technical" && (
            <p className={s.legendNote}>
              Daily close versus the 50- and 200-session averages. Pullback is
              below the 50-day average and above the 200-day average. Recovery
              is the reverse.
            </p>
          )}
          {f === "action" && (
            <p className={s.legendNote}>
              OG Strategy shows stock counts and suggested trade amounts from the default Place Order Basket. The combined chart uses OG Strategy for both markets. Bottom Fishing Strategy shows holdings by its latest saved Final Basket decisions.
            </p>
          )}
          <div className={s.grid}>
            {scopes.map((scope) => {
              const basket = f === "action" && (scope !== "india" || strategies.india === "ogs");
              const orders = basket ? scopedBaskets(scope) : [];
              const slices = basket ? orderBasketSlices(orders, scope, fx)
                : breakdown(f, f === "action" ? bottomFishingRows : selected(scope), top, cash);
              const missingBaskets = basket ? basketIssues(scope) : "";
              const chartIssue = basket ? orders.length ? null : missingBaskets
                : problem(scope) || (f === "action" && data.india?.bfs_state === "unavailable"
                  ? "Bottom Fishing Strategy basket unavailable." : null);
              return (
                <div
                  key={scope}
                  className={scope === mobileScope ? s.selected : s.desktop}
                >
                  <AllocationChart
                    {...common}
                    title={marketNames[scope]}
                    scope={scope}
                    family={f}
                    dashboardBreakdown
                    controls={f === "action" && scope === "india" && portfolioStrategies[scope].length > 1 && (
                      <select className={s.control} aria-label={marketNames[scope] + " action strategy"}
                        value={strategies[scope]} onChange={e => setStrategies({...strategies, [scope]: e.target.value as PortfolioStrategy})}>
                        {portfolioStrategies[scope].map(id => <option key={id} value={id}>{portfolioStrategyNames[id]}</option>)}
                      </select>
                    )}
                    slices={slices}
                    error={chartIssue}
                    notice={orders.length && missingBaskets ? missingBaskets : undefined}
                    basket={basket}
                    dates={
                      (basket
                        ? scopeMarkets(scope).map(m => marketNames[m] + " snapshot " + ist(orderBasis[m]?.at)).join(" · ")
                        : dates(scope)) +
                      (f === "action"
                        ? " · Latest basket " + ist(basket ? latestBasket(scope) : latest(bottomFishingRows))
                        : " · Data last checked " +
                          markets
                            .filter((m) => scope === "combined" || m === scope)
                            .map(
                              (m) =>
                                marketNames[m] + " " + ist(data[m]?.enriched_at),
                            )
                            .join(" · "))
                    }
                  />
                </div>
              );
            })}
          </div>
        </section>
      ))}
      <h3>Largest positions</h3>
      <p>
        Top {limit} stocks ·{" "}
        {issues.length
          ? "Unavailable"
          : money(sum(ranked.slice(0, limit)), visible)}
        {!issues.length && totals > 0
          ? " · " +
            ((100 * sum(ranked.slice(0, limit))) / totals).toFixed(2) +
            "%"
          : ""}
      </p>
      <AllocationChart
        {...common}
        style={style === "Tables" ? style : "100% bars"}
        title="Portfolio concentration"
        controls={
          <div className={s.controls}>
            {[5, 10, 20].map((n) => (
              <button
                key={n}
                className={s.control}
                aria-pressed={limit === n}
                onClick={() => setLimit(n)}
              >
                Top {n} stocks
              </button>
            ))}
          </div>
        }
        scope="combined"
        family="positions"
        slices={ranks}
        error={problem("combined")}
        dates={dates("combined")}
      />
      {!issues.length && (
        <DistributionHistory
          data={data}
          basis={basis}
          cash={cash}
          visible={visible}
        />
      )}
    </section>
  );
}
