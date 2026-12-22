"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { TrendingDown, TrendingUp } from "lucide-react";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { URLs } from "@/lib/urls";
import { apiService, APIError } from "@/services/api";
import { BenchmarkComparison } from "./BenchmarkComparison";
import { CumulativePnl } from "./CumulativePnl";
import { MoverBuyHistory } from "./MoverBuyHistory";
import { useLivePerformance } from "./useLivePerformance";
import { usePnlHistory } from "./usePnlHistory";
import { formatCapture, isPnlPeriod, markets, mergeLivePerformance, percentChange, type LivePerformance, type Market, type MarketState, type Performance } from "./model";

const directions = {
  gainers: {
    label: "Top gainers",
    accent: "bg-emerald-50 text-emerald-800",
    value: "text-emerald-800",
    icon: TrendingUp,
    empty: "No holdings with a recorded gain.",
  },
  losers: {
    label: "Top losers",
    accent: "bg-rose-50 text-rose-800",
    value: "text-rose-800",
    icon: TrendingDown,
    empty: "No holdings with a recorded loss.",
  },
};

const BENCHMARK_REFRESH_MS = 120_000;

function Movers({ market, state, visible, live, revision }: {
  market: Market; state?: MarketState; visible: boolean; live?: LivePerformance; revision: string | number | null;
}) {
  const id = `portfolio-movers-${market}`;
  const config = markets[market];
  const movers = state?.data?.movers;
  const liveHoldings = movers === live?.portfolio?.movers ? live?.portfolio?.holdings : null;
  return (
    <section className="min-w-0" aria-labelledby={id}>
      <div className="mb-2 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <h3 className="text-sm font-semibold" id={id}>{config.name} · {config.broker}</h3>
        {movers && <time className="text-xs text-slate-600" dateTime={movers.captured_at}>{formatCapture(movers.captured_at)}</time>}
        {live && !live.market_open && <span className="text-xs text-slate-600">{live.portfolio?.movers || market === "india" ? "Regular session close" : "Awaiting verified close"}</span>}
        {movers && live?.market_open && Date.parse(live.checked_at) - Date.parse(movers.captured_at) > 120_000 && <span className="text-xs text-amber-700">Delayed</span>}
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {(["gainers", "losers"] as const).map(direction => {
          const configDirection = directions[direction];
          const title = `${config.name} ${configDirection.label.toLowerCase()}`;
          const rows = movers?.[direction] ?? [];
          const heading = id + "-" + direction;
          return (
            <div key={direction} className="min-w-0 overflow-hidden rounded-xl border border-slate-200 bg-white">
              <div className={`flex items-center gap-2 px-3 py-2 text-sm font-semibold ${configDirection.accent}`}>
                <h4 className="flex min-w-0 items-center gap-2" id={heading}>
                  <configDirection.icon aria-hidden="true" className="size-4 shrink-0" />{title}
                </h4>
                <Link href={market === "india" ? "/console/zerodha#portfolio-holdings" : "/console/indmoney-us#portfolio-holdings"}
                  className="ml-auto shrink-0 text-xs font-medium underline underline-offset-2" aria-label={`See all ${title}`}>See All</Link>
              </div>
              <table aria-labelledby={heading} className="w-full text-sm">
                <thead className="bg-slate-50 text-xs text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium" scope="col">Company</th>
                    <th className="whitespace-nowrap px-3 py-2 text-right font-medium" scope="col">Day move</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.map(row => (
                    <tr key={row.exchange + ":" + row.symbol}>
                      <th className="min-w-0 text-left font-medium leading-tight [overflow-wrap:anywhere]" scope="row">
                        <div className="flex items-end gap-1 px-2 py-1.5">
                          <MoverBuyHistory market={market} row={row} visible={visible} revision={revision}
                            liveHolding={liveHoldings?.find(holding => holding.symbol === row.symbol && holding.exchange === row.exchange)} />
                          <TradingViewSymbolLink symbol={row.symbol} exchange={row.exchange} market={market}
                            className="min-w-0 py-1 focus-visible:-outline-offset-2">
                            {row.name}
                            {row.name !== row.symbol && <span className="mt-0.5 block text-xs font-normal text-slate-600">{row.symbol}</span>}
                          </TradingViewSymbolLink>
                        </div>
                      </th>
                      <td className={`whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular-nums ${configDirection.value}`}>
                        {visible ? percentChange(row.change_pct) : "••••"}
                      </td>
                    </tr>
                  ))}
                  {!rows.length && <tr><td colSpan={2} className="px-3 py-4 text-xs text-slate-600">
                    {movers ? (movers.missing_changes > 0 ? "Awaiting verified regular-session prices." : configDirection.empty)
                      : state?.failed ? "Couldn’t load saved holdings."
                      : state?.data ? "No saved portfolio snapshot." : "Loading saved holdings…"}
                  </td></tr>}
                </tbody>
              </table>
            </div>
          );
        })}
      </div>
      {movers && (movers.missing_changes > 0 || movers.partial_holdings || state?.failed) && (
        <div className="mt-2 space-y-1 text-xs text-slate-600">
          {movers.partial_holdings && <p>The saved holdings snapshot may be incomplete.</p>}
          {movers.missing_changes > 0 && <p>Daily change unavailable for {movers.missing_changes} {movers.missing_changes === 1 ? "holding" : "holdings"}.</p>}
          {state?.failed && <p>Refresh failed. Showing the last loaded movers.</p>}
        </div>
      )}
    </section>
  );
}

function useMarketPerformance(market: Market, enabled: boolean, refresh: number, revision: string | number | null, savedPrices = 0) {
  const [state, setState] = useState<MarketState>({});
  const nextBenchmarkRefresh = useRef({ refresh: -1, dueAt: 0 });
  useEffect(() => {
    if (!enabled) return;

    const controller = new AbortController();
    const minimumCapture = typeof revision === "string" ? Date.parse(revision) : -Infinity;
    let timer: ReturnType<typeof setTimeout> | undefined;
    function schedule(delay: number, attempts = 0) {
      timer = setTimeout(() => void read(attempts), delay);
    }
    async function read(attempts = 0, snapshotUpdate = false) {
      const retry = () => schedule(Math.min(5_000 * 2 ** attempts, 120_000), attempts + 1);
      try {
        const due = nextBenchmarkRefresh.current;
        const savedOnly = due.refresh === refresh && (snapshotUpdate || Date.now() < due.dueAt);
        if (!savedOnly) nextBenchmarkRefresh.current = { refresh, dueAt: Date.now() + BENCHMARK_REFRESH_MS };
        const data = await apiService.get<Performance>(URLs.dashboard.performance(market, savedOnly), {
          cache: "no-store", signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (minimumCapture !== -Infinity && !(Date.parse(data.movers?.captured_at ?? "") >= minimumCapture)) {
          retry();
          return;
        }
        setState({ data });
        if (data.benchmark_status === "pending" && attempts < 18) schedule(5_000, attempts + 1);
        else schedule(Math.max(0, nextBenchmarkRefresh.current.dueAt - Date.now()));
      } catch (error) {
        if (controller.signal.aborted) return;
        setState(previous => ({ ...previous, failed: true }));
        if (!(error instanceof APIError) || error.status >= 500 || error.status === 429) retry();
      }
    }
    void read(0, true);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [enabled, market, refresh, revision, savedPrices]);
  return state;
}

export default function PortfolioMarketPerformance({ india, us, visible, refresh, kiteSnapshotAt, indmoneyRevision }: {
  india: boolean;
  us: boolean;
  visible: boolean;
  refresh: number;
  kiteSnapshotAt: string | null;
  indmoneyRevision: number | null;
}) {
  const [savedUsPrices, setSavedUsPrices] = useState(0);
  const [selection, setSelection] = useState({ india: "", us: "" });
  const [chartSelection, setChartSelection] = useState({ india: "3mo", us: "3mo" });
  const [indices, setIndices] = useState<Partial<Record<Market, string[]>>>({});
  const periods = {
    india: isPnlPeriod(chartSelection.india) ? chartSelection.india : "3mo" as const,
    us: isPnlPeriod(chartSelection.us) ? chartSelection.us : "3mo" as const,
  };
  const history = {
    india: usePnlHistory("india", india, periods.india, indices.india, kiteSnapshotAt, refresh),
    us: usePnlHistory("us", us, periods.us, indices.us, indmoneyRevision, refresh),
  };
  const comparisonPeriods = {
    india: isPnlPeriod(selection.india) ? selection.india : "3mo" as const,
    us: isPnlPeriod(selection.us) ? selection.us : "3mo" as const,
  };
  const performanceHistory = {
    india: usePnlHistory("india", india && comparisonPeriods.india !== periods.india, comparisonPeriods.india, indices.india, kiteSnapshotAt, refresh, isPnlPeriod(selection.india)),
    us: usePnlHistory("us", us && comparisonPeriods.us !== periods.us, comparisonPeriods.us, indices.us, indmoneyRevision, refresh, isPnlPeriod(selection.us)),
  };
  const saved = {
    india: useMarketPerformance("india", india, refresh, kiteSnapshotAt),
    us: useMarketPerformance("us", us, refresh, indmoneyRevision, savedUsPrices),
  };
  const live = {
    india: useLivePerformance("india", india, refresh, indices.india),
    us: useLivePerformance("us", us, refresh, indices.us),
  };
  const state = {
    india: mergeLivePerformance("india", saved.india, live.india),
    us: mergeLivePerformance("us", saved.us, live.us),
  };
  const enabled: Market[] = [];
  if (india) enabled.push("india");
  if (us) enabled.push("us");

  return (
    <section className="space-y-5 rounded-2xl border border-slate-200/90 bg-gradient-to-br from-white via-white to-indigo-50/70 p-3 text-slate-900 sm:p-5" aria-label="Portfolio market performance">
      <div>
        <h2 className="text-lg font-semibold tracking-tight">Portfolio movers</h2>
        <p className="mb-3 text-sm text-slate-600">Largest regular-session price moves in your holdings, up to five per table.</p>
        <div className={`grid gap-4 ${enabled.length === 2 ? "lg:grid-cols-2" : ""}`}>
          {enabled.map(market => <Movers key={market} market={market} state={state[market]} visible={visible}
            live={live[market]} revision={market === "india" ? kiteSnapshotAt : indmoneyRevision} />)}
        </div>
      </div>
      <div>
        <h2 className="text-lg font-semibold tracking-tight">Portfolio vs benchmarks</h2>
        <p className="mb-3 text-sm text-slate-600">Choose independent ranges; index selections apply to both charts for each market.</p>
        <div className={`grid gap-3 ${enabled.length === 2 ? "md:grid-cols-2" : ""}`}>
          {enabled.map(market => (
            <div key={market} className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 sm:p-5">
            <BenchmarkComparison key={market} market={market} state={state[market]} visible={visible}
              selected={selection[market]} onSelect={value => setSelection(previous => ({ ...previous, [market]: value }))}
              history={comparisonPeriods[market] !== periods[market] ? performanceHistory[market] : history[market]} live={live[market]}
              indices={indices[market]}
              onPricesSaved={market === "us" ? () => setSavedUsPrices(revision => revision + 1) : undefined} />
            <div className="mt-4 border-t border-slate-200 pt-4">
              <CumulativePnl market={market} state={history[market]} period={periods[market]}
                sessions={state[market].data?.sessions ?? []} selectedRange={chartSelection[market]}
                onSelectRange={value => setChartSelection(previous => ({ ...previous, [market]: value }))}
                indices={indices[market]} onIndices={value => setIndices(previous => ({ ...previous, [market]: value }))} visible={visible} />
            </div>
            </div>
          ))}
        </div>
        <p className="mt-2 text-xs text-slate-600">
          {us && "US estimates use your latest saved INDmoney quantities. "}
          The dashboard refreshes during regular trading hours. Quote sources and times appear with the values.
        </p>
      </div>
    </section>
  );
}
