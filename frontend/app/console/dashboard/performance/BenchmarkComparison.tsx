import { benchmarks, formatCapture, formatDayPnl, formatSession, isPnlPeriod, markets, percentChange, pnlPeriods, type Market, type MarketState, type PnlState } from "./model";
import { UsPricePaste } from "./UsPricePaste";

export function BenchmarkComparison({ market, state, visible, onPricesSaved, selected, onSelect, history }: {
  market: Market;
  state?: MarketState;
  visible: boolean;
  onPricesSaved?: () => void;
  selected: string;
  onSelect: (dayOrPeriod: string) => void;
  history: PnlState;
}) {
  const config = markets[market];
  const data = state?.data;
  const sessions = data?.sessions ?? [];
  const automatic = sessions[0];
  const isPeriod = isPnlPeriod(selected);
  const session = sessions.find(row => row.day === selected) ?? automatic;
  const estimate = session?.us_estimate;
  const marketValue = estimate?.market_value;
  const priceSources = estimate?.price_sources?.map(source =>
    source === "imported" ? "Imported public quotes" : "Yahoo Finance prices",
  ).join(" and ");
  const rows = [
    {
      label: config.name + (marketValue != null && session?.portfolio_pct != null ? " portfolio estimate" : " portfolio"),
      color: config.color,
      value: visible ? session?.portfolio_pct : null,
      private: true,
    },
    ...config.benchmarks.map(index => ({ ...benchmarks[index], value: session?.benchmarks[index], private: false })),
  ];
  const extent = Math.ceil(Math.max(1, ...rows.map(row => Math.abs(row.value ?? 0))) * 2) / 2;
  const chartId = `performance-${market}`;
  return (
    <section className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 sm:p-5" aria-labelledby={chartId}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-base font-semibold text-slate-900" id={chartId}>{config.name} performance</h3>
          <p className="text-xs text-slate-600">{config.currency} · {isPeriod ? "Period P&L" : "Daily change"}</p>
        </div>
        <label className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
            <span className="sr-only">{config.name} trading session</span>
            <select
              className="max-w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-sm font-medium text-slate-900 focus-visible:outline-2 focus-visible:outline-blue-600"
              value={isPeriod || selected === session?.day ? selected : ""}
              onChange={event => onSelect(event.target.value)}
            >
              <option value="">{automatic ? `${formatSession(automatic.day)} · Auto` : "Latest trading session"}</option>
              <optgroup label="Periods">
                {Object.entries(pnlPeriods).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
              </optgroup>
              {!!sessions.length && <optgroup label="Trading days">
                {sessions.map(row => <option value={row.day} key={row.day}>{formatSession(row.day)}</option>)}
              </optgroup>}
            </select>
          </label>
      </div>
      {isPeriod ? (
        history.data ? <div className="space-y-2 text-sm" aria-live="polite">
          <p className="flex justify-between gap-2 font-semibold">
            <span>{config.name} portfolio P&amp;L</span>
            <span className="tabular-nums">{visible ? history.data.total == null ? "—" : formatDayPnl(market, history.data.total) : "Hidden"}</span>
          </p>
          <p className="text-xs text-slate-600">{formatSession(history.data.start)} – {formatSession(history.data.end)}
            {visible && ` · ${history.data.broker_sessions + history.data.estimated_sessions} of ${history.data.days.length} sessions`}
            {visible && history.data.estimated_sessions > 0 && ` · ${history.data.estimated_sessions} estimated`}
          </p>
          {history.data.benchmarks.map(row => {
            const option = history.data?.options.find(item => item.key === row.key);
            const value = history.data ? row.points[history.data.end] : null;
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
                    {row.private && !visible ? "Hidden" : row.value == null ? "—" : (
                      row.private && session?.portfolio_day_pnl != null
                        ? `${formatDayPnl(market, session.portfolio_day_pnl)} (${percentChange(row.value)})`
                        : percentChange(row.value)
                    )}
                  </span>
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
          <div className="mt-3 space-y-1 text-xs text-slate-600" aria-live="polite">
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
                <p>Saved US prices cover {estimate.priced_count} of {estimate.holdings_count} holdings for{" "}
                  <time dateTime={session.day}>{formatSession(session.day)}</time>.
                </p>
                {onPricesSaved && estimate.snapshot_id > 0 && (
                  <UsPricePaste key={estimate.snapshot_id} snapshotId={estimate.snapshot_id} onSaved={onPricesSaved} />
                )}
              </>
            )}
            {visible && session && !estimate && (
              <p>{session.portfolio_captured_at ? <>
                <time dateTime={session.day}>{formatSession(session.day)}</time> {session.basis === "intraday" ? "intraday" : "session"} · Captured{" "}
                <time dateTime={session.portfolio_captured_at}>{formatCapture(session.portfolio_captured_at)}</time>
              </> : <>Awaiting broker data for <time dateTime={session.day}>{formatSession(session.day)}</time>.</>}</p>
            )}
            {state?.failed ? <p>Refresh failed. Showing the last loaded comparison.</p>
              : data.benchmark_status === "pending" ? <p>Refreshing benchmarks…</p>
              : data.benchmark_status === "unavailable" ? <p>Benchmark prices are temporarily unavailable.</p>
              : config.benchmarks.some(index => session?.benchmarks[index] == null) && <p>Some benchmark prices are unavailable for this snapshot.</p>}
          </div>
        </>
      ) : <p role="status" className="text-sm text-slate-600">{state?.failed ? "Comparison unavailable. Use Refresh Portfolios to retry." : "Loading session comparison…"}</p>}
    </section>
  );
}
