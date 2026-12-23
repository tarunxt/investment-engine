import { benchmarks, extendPnlHistory, formatCapture, formatDayPnl, formatQuoteTime, formatSession, isPnlPeriod, pnlForTradingDay, liveSourceLabels, markets, percentChange, type Benchmark, type LivePerformance, type Market, type MarketState, type PnlState } from "./model";
import { PerformanceRangeOptions } from "./PerformanceRangeOptions";
import { UsPricePaste } from "./UsPricePaste";

const indexLevel = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function BenchmarkComparison({ market, state, visible, onPricesSaved, selected, onSelect, history, live, indices }: {
  market: Market;
  state?: MarketState;
  visible: boolean;
  onPricesSaved?: () => void;
  selected: string;
  onSelect: (dayOrPeriod: string) => void;
  history: PnlState;
  live?: LivePerformance;
  indices?: string[];
}) {
  const config = markets[market];
  const data = state?.data;
  const sessions = data?.sessions ?? [];
  const automatic = sessions[0];
  const isPeriod = isPnlPeriod(selected);
  const session = sessions.find(row => row.day === selected) ?? automatic;
  const liveSession = live?.day === session?.day ? live : undefined;
  const livePortfolio = session?.live_portfolio;
  const usesLivePnl = !!session?.uses_live_return;
  const marketOpen = liveSession?.market_open;
  const holdings = livePortfolio?.holdings?.filter(row => row.quantity !== 0) ?? [];
  const priced = holdings.filter(row => row.price != null).length;
  const changes = holdings.filter(row => row.day_pnl != null).length;
  const delayed = (stamp: string) => liveSession && marketOpen &&
    Date.parse(liveSession.checked_at) - Date.parse(stamp) > 120_000;
  const estimate = session?.us_estimate;
  const marketValue = estimate?.market_value;
  const priceSources = estimate?.price_sources?.map(source =>
    source === "imported" ? "Imported public quotes" : "Yahoo Finance prices",
  ).join(" and ");
  const selectedIndices = indices ?? config.benchmarks;
  const historicalDay = history.data && session && session.basis === "close"
    ? pnlForTradingDay(history.data, { ...session, live_portfolio: undefined }) : undefined;
  const shownReturn = session?.portfolio_pct ?? historicalDay?.total_return_pct;
  const partial = shownReturn == null && livePortfolio?.partial_day_pct != null;
  const estimateReturn = partial || (usesLivePnl ? !!livePortfolio?.holdings_as_of : marketValue != null && session?.portfolio_pct != null);
  const shownPnl = partial ? livePortfolio?.partial_day_pnl : session?.portfolio_day_pnl ?? historicalDay?.total;
  const periodData = isPeriod && history.data ? extendPnlHistory(history.data, automatic) : undefined;
  const rows = [
    {
      label: config.name + (partial ? " portfolio estimate (partial)" : estimateReturn ? " portfolio estimate" : " portfolio"),
      color: config.color,
      value: visible ? shownReturn ?? livePortfolio?.partial_day_pct : null,
      private: true,
      quote: undefined,
    },
    ...selectedIndices.map(index => ({
      ...(benchmarks[index as Benchmark] ?? {
        label: history.data?.options.find(row => row.key === index)?.name ?? index,
        color: "#475569",
      }),
      value: session?.benchmarks[index as Benchmark] ?? historicalDay?.benchmarks.find(row => row.key === index)?.points[session!.day],
      private: false, quote: session?.live_indices?.[index as Benchmark],
    })),
  ];
  const missingBenchmarks = rows.some(row => !row.private && row.value == null);
  const waitingForClose = rows.some(row => row.quote && row.quote.change_pct == null);
  const extent = Math.ceil(Math.max(1, ...rows.map(row => Math.abs(row.value ?? 0))) * 2) / 2;
  const chartId = `performance-${market}`;
  return (
    <section className="min-w-0" aria-labelledby={chartId}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-base font-semibold text-slate-900" id={chartId}>{config.name} performance</h3>
          <p className="text-xs text-slate-600">{config.currency} · {isPeriod ? "Period P&L" : "Daily change"}
            {!isPeriod && liveSession && (marketOpen ? " · Market open" : " · Market closed")}
          </p>
        </div>
        <label className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
            <span className="sr-only">{config.name} trading session</span>
            <select
              className="max-w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-sm font-medium text-slate-900 focus-visible:outline-2 focus-visible:outline-blue-600"
              value={isPeriod || selected === session?.day ? selected : ""}
              onChange={event => onSelect(event.target.value)}
            >
              <option value="">{automatic ? `${formatSession(automatic.day)} · Auto` : "Latest trading session"}</option>
              <PerformanceRangeOptions sessions={sessions} />
            </select>
          </label>
      </div>
      {isPeriod ? (
        periodData ? <div className="space-y-2 text-sm" aria-live="polite">
          <p className="flex justify-between gap-2 font-semibold">
            <span>{config.name} portfolio P&amp;L</span>
            <span className="tabular-nums">{visible ? periodData.total == null ? "—" : formatDayPnl(market, periodData.total) : "Hidden"}</span>
          </p>
          <p className="text-xs text-slate-600">{formatSession(periodData.start)} – {formatSession(periodData.end)}
            {visible && ` · ${periodData.broker_sessions + periodData.estimated_sessions} of ${periodData.days.length} sessions`}
            {visible && periodData.estimated_sessions > 0 && ` · ${periodData.estimated_sessions} estimated`}
          </p>
          {periodData.benchmarks.map(row => {
            const option = periodData.options.find(item => item.key === row.key);
            const value = row.points[periodData.end];
            return <p key={row.key} className="flex justify-between gap-2 text-slate-700">
              <span>{option?.name}</span><span className="tabular-nums">{value != null ? percentChange(value) : row.status === "pending" ? "Loading…" : "—"}</span>
            </p>;
          })}
        </div> : <p role="status" className="text-sm text-slate-600">{history.failed ? "Period data unavailable." : "Loading period P&L…"}</p>
      ) : data ? (
        <>
          <div role="group" aria-label={config.name + " daily percentage change chart"} className="space-y-2.5">
            {rows.map(row => {
              const width = row.value == null ? 0 : 50 * Math.abs(row.value) / extent;
              return (
                <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-1 text-sm" key={row.label}>
                  <span className="flex items-center gap-2 font-medium">
                    <span className="size-2.5 shrink-0 rounded-full" aria-hidden="true" style={{ backgroundColor: row.color }} />
                    {row.label}
                  </span>
                  <span className="text-right font-semibold tabular-nums">
                    {row.quote && <>
                      <span className="text-xs font-normal text-slate-600">{indexLevel.format(row.quote.level)}</span>
                      <span className="mx-1.5 text-slate-400">·</span>
                    </>}
                    {row.private && !visible ? "Hidden" : row.value == null ? "—" : (
                      row.private && shownPnl != null
                        ? `${formatDayPnl(market, shownPnl)} (${percentChange(row.value)})`
                        : percentChange(row.value)
                    )}
                  </span>
                  {row.quote && <span className="col-span-2 text-xs text-slate-600">
                    {liveSourceLabels[row.quote.source]} · <time dateTime={row.quote.as_of}>{formatQuoteTime(row.quote.as_of)}</time>
                    {delayed(row.quote.as_of) && " · Delayed"}
                  </span>}
                  <div className="relative col-span-2 h-2.5 rounded-full bg-slate-100" aria-hidden="true">
                    {row.value != null && row.value !== 0 && (
                      <span className="absolute inset-y-0 rounded-full" style={{
                        backgroundColor: row.color,
                        left: `${row.value < 0 ? 50 - width : 50}%`,
                        width: `${width}%`,
                      }} />
                    )}
                    <span className="absolute inset-y-0 left-1/2 w-px bg-slate-500" />
                  </div>
                </div>
              );
            })}
            <div aria-hidden="true" className="grid grid-cols-3 text-xs tabular-nums text-slate-600">
              <span>{percentChange(-extent)}</span><span className="text-center">0%</span><span className="text-right">{percentChange(extent)}</span>
            </div>
          </div>
          <div className="mt-3 space-y-1 text-xs text-slate-600">
            {visible && livePortfolio && (
              <>
                {liveSession?.portfolio_intraday && <p>Using the last intraday prices while closing prices are collected.</p>}
                {livePortfolio.market_value != null && marketValue == null && <p>
                  {livePortfolio.holdings_as_of ? "Estimated holdings value" : "Holdings value"}{" "}
                  <strong className="tabular-nums">{formatDayPnl(market, livePortfolio.market_value)}</strong>
                </p>}
                {livePortfolio.total_pnl != null && <p>
                  Total holdings P&amp;L{" "}
                  <strong className="tabular-nums">{formatDayPnl(market, livePortfolio.total_pnl)}
                    {livePortfolio.total_pct != null && ` (${percentChange(livePortfolio.total_pct)})`}
                  </strong>
                </p>}
                {(usesLivePnl || partial || livePortfolio.market_value != null || livePortfolio.total_pnl != null) && <p>
                  {livePortfolio.sources.map(source => liveSourceLabels[source]).join(" and ")}{" "}
                  {market === "india" && !livePortfolio.holdings_as_of ? "holdings read" : "prices as of"}{" "}
                  <time dateTime={livePortfolio.as_of}>{formatQuoteTime(livePortfolio.as_of)}</time>
                  {delayed(livePortfolio.as_of) && " · Delayed"}
                </p>}
                {livePortfolio.holdings_as_of && <p>{market === "india" ? "Kite quantities from" : "INDmoney quantities from"}{" "}
                  <time dateTime={livePortfolio.holdings_as_of}>{formatCapture(livePortfolio.holdings_as_of)}</time>
                </p>}
                {holdings.length > 0 && (partial || (marketOpen && changes < holdings.length)) && <p role="status">
                  {partial ? `Daily estimate covers ${changes} of ${holdings.length} holdings with both prices.`
                    : `Regular-session prices: ${priced} of ${holdings.length} holdings · Daily changes: ${changes} of ${holdings.length}.`}
                </p>}
                {marketOpen && shownReturn == null && !partial && <p>Daily P&amp;L awaits {priced < holdings.length ? "remaining verified holding prices" : "previous closing prices"}.</p>}
              </>
            )}
            {visible && estimate && marketValue != null && (
              <>
                <p>Estimated holdings value <strong className="tabular-nums">{formatDayPnl("us", marketValue)}</strong></p>
                <p>INDmoney quantities from <time dateTime={estimate.quantities_captured_at}>{formatCapture(estimate.quantities_captured_at)}</time></p>
                {estimate.first_price_at && (
                  <p>{priceSources || "Saved prices"} as of <time dateTime={estimate.first_price_at}>{formatCapture(estimate.first_price_at)}</time>
                    {estimate.last_price_at && formatCapture(estimate.last_price_at) !== formatCapture(estimate.first_price_at) && <>
                      {" to "}<time dateTime={estimate.last_price_at}>{formatCapture(estimate.last_price_at)}</time>
                    </>}
                  </p>
                )}
                {session?.portfolio_pct == null && <p>Daily return awaits previous closing prices.</p>}
              </>
            )}
            {visible && estimate && session && marketValue == null && (
              <>
                {!holdings?.length && <p>Saved US prices cover {estimate.priced_count} of {estimate.holdings_count} holdings for{" "}
                  <time dateTime={session.day}>{formatSession(session.day)}</time>.
                </p>}
                {onPricesSaved && estimate.snapshot_id > 0 && (
                  <UsPricePaste key={estimate.snapshot_id} snapshotId={estimate.snapshot_id} onSaved={onPricesSaved} />
                )}
              </>
            )}
            {visible && session && !estimate && !usesLivePnl && !partial && (
              <p>{session.portfolio_captured_at ? <>
                <time dateTime={session.day}>{formatSession(session.day)}</time> {session.basis === "intraday" ? "intraday" : "session"} · Captured{" "}
                <time dateTime={session.portfolio_captured_at}>{formatCapture(session.portfolio_captured_at)}</time>
              </> : shownReturn != null ? <>Closing history for <time dateTime={session.day}>{formatSession(session.day)}</time>.</>
                : !livePortfolio ? <>Awaiting broker data for <time dateTime={session.day}>{formatSession(session.day)}</time>.</> : null}</p>
            )}
            {visible && marketOpen && liveSession?.portfolio_status === "reconnect_kite" && <p>Reconnect Kite to refresh your portfolio.</p>}
            {visible && marketOpen && liveSession?.portfolio_status === "import_holdings" && <p>Import your latest INDmoney holdings to refresh your portfolio estimate.</p>}
            {visible && marketOpen && liveSession?.portfolio_status === "waiting" && <p>Waiting for updated portfolio prices.</p>}
            {marketOpen && liveSession?.refreshed_at && <p>
              Server refresh: <time dateTime={liveSession.refreshed_at}>{formatQuoteTime(liveSession.refreshed_at)}</time>
              {liveSession.refresh_lane === "dedicated" ? " · Automatic background refresh" : liveSession.refresh_lane === "fallback" ? " · Fallback refresh" : ""}
            </p>}
            {state?.failed ? <p>Saved comparison could not be refreshed.</p>
              : missingBenchmarks && (marketOpen ? <p>{waitingForClose ? "Waiting for the previous closing price." : "Waiting for current benchmark quotes."}</p>
                : data.benchmark_status === "pending" ? <p>Refreshing benchmarks…</p>
                : data.benchmark_status === "unavailable" ? <p>Benchmark prices are temporarily unavailable.</p>
                : <p>Some benchmark prices are unavailable for this snapshot.</p>)}
          </div>
        </>
      ) : <p role="status" className="text-sm text-slate-600">{state?.failed ? "Comparison unavailable. Use Refresh Portfolios to retry." : "Loading session comparison…"}</p>}
    </section>
  );
}
