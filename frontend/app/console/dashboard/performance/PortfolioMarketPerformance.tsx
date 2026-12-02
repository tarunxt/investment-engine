"use client";

import { useEffect, useState } from "react";
import { TrendingDown, TrendingUp } from "lucide-react";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { BenchmarkComparison } from "./BenchmarkComparison";
import { formatCapture, markets, percentChange, type Market, type MarketState, type Performance } from "./model";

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

function Movers({ market, state, visible }: { market: Market; state?: MarketState; visible: boolean }) {
  const id = `portfolio-movers-${market}`;
  const config = markets[market];
  const movers = state?.data?.movers;
  return (
    <section className="min-w-0" aria-labelledby={id}>
      <div className="mb-2 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <h3 className="text-sm font-semibold" id={id}>{config.name} · {config.broker}</h3>
        {movers && <time className="text-xs text-slate-600" dateTime={movers.captured_at}>{formatCapture(movers.captured_at)}</time>}
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {(["gainers", "losers"] as const).map(direction => {
          const configDirection = directions[direction];
          const title = `${config.name} ${configDirection.label.toLowerCase()}`;
          const rows = movers?.[direction] ?? [];
          const heading = id + "-" + direction;
          return (
            <div key={direction} className="min-w-0 overflow-hidden rounded-xl border border-slate-200 bg-white">
              <h4 className={`flex items-center gap-2 px-3 py-2 text-sm font-semibold ${configDirection.accent}`} id={heading}>
                <configDirection.icon aria-hidden="true" className="size-4 shrink-0" />{title}
              </h4>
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
                        <TradingViewSymbolLink
                          symbol={row.symbol}
                          exchange={row.exchange}
                          market={market}
                          className="block px-3 py-2.5 focus-visible:-outline-offset-2"
                        >
                          {row.name}
                          {row.name !== row.symbol && <span className="mt-0.5 block text-xs font-normal text-slate-600">{row.symbol}</span>}
                        </TradingViewSymbolLink>
                      </th>
                      <td className={`whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular-nums ${configDirection.value}`}>
                        {visible ? percentChange(row.change_pct) : "••••"}
                      </td>
                    </tr>
                  ))}
                  {!rows.length && <tr><td colSpan={2} className="px-3 py-4 text-xs text-slate-600">
                    {movers ? configDirection.empty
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

export default function PortfolioMarketPerformance({ india, us, visible, refresh }: {
  india: boolean;
  us: boolean;
  visible: boolean;
  refresh: number;
}) {
  const [state, setState] = useState<Partial<Record<Market, MarketState>>>({});
  const enabled: Market[] = [];
  if (india) enabled.push("india");
  if (us) enabled.push("us");
  useEffect(() => {
    const controller = new AbortController();
    const timers: Partial<Record<Market, ReturnType<typeof setTimeout>>> = {};
    function schedule(market: Market, delay: number, attempts = 0) {
      timers[market] = setTimeout(() => void read(market, attempts), delay);
    }
    async function read(market: Market, attempts = 0) {
      try {
        const data = await apiService.get<Performance>(URLs.dashboard.performance(market), {
          cache: "no-store", signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        setState(previous => ({ ...previous, [market]: { data } }));
        if (data.benchmark_status === "pending" && attempts < 18) schedule(market, 5_000, attempts + 1);
        else schedule(market, 120_000);
      } catch {
        if (controller.signal.aborted) return;
        setState(previous => ({ ...previous, [market]: { ...previous[market], failed: true } }));
      }
    }
    if (india) void read("india");
    if (us) void read("us");
    return () => {
      controller.abort();
      Object.values(timers).forEach(clearTimeout);
    };
  }, [india, us, refresh]);

  return (
    <section className="space-y-5 rounded-2xl border border-slate-200/90 bg-gradient-to-br from-white via-white to-indigo-50/70 p-3 text-slate-900 sm:p-5" aria-label="Portfolio market performance">
      <div>
        <h2 className="text-lg font-semibold tracking-tight">Portfolio movers</h2>
        <p className="mb-3 text-sm text-slate-600">Largest daily price moves in your latest saved holdings, up to five per table.</p>
        <div className={`grid gap-4 ${enabled.length === 2 ? "lg:grid-cols-2" : ""}`}>
          {enabled.map(market => <Movers key={market} market={market} state={state[market]} visible={visible} />)}
        </div>
      </div>
      <div>
        <h2 className="text-lg font-semibold tracking-tight">Portfolio vs benchmarks</h2>
        <p className="mb-3 text-sm text-slate-600">Daily percentage changes from the previous close. Choose a date to see an earlier session.</p>
        <div className={`grid gap-3 ${enabled.length === 2 ? "md:grid-cols-2" : ""}`}>
          {enabled.map(market => <BenchmarkComparison key={market} market={market} state={state[market]} visible={visible} />)}
        </div>
        <p className="mt-2 text-xs text-slate-600">
          {india && "India uses the price change of saved holdings. "}
          {us && "US uses the broker’s daily return. "}
          Index returns use Yahoo Finance closing prices or the latest completed 15-minute bar near an intraday snapshot.
        </p>
      </div>
    </section>
  );
}
