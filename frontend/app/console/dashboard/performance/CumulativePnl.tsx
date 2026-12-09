import { useState, type PointerEvent } from "react";
import { X } from "lucide-react";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { formatSession, markets, percentChange, pnlForTradingDay, type Market, type PnlPeriod, type PnlState, type Session } from "./model";
import { PerformanceRangeOptions } from "./PerformanceRangeOptions";

const WIDTH = 600;
const HEIGHT = 220;
const LEFT = 72;
const RIGHT = WIDTH - 30;
const TOP = 12;
const BOTTOM = HEIGHT - 25;
const COLORS = ["#0f766e", "#b45309", "#0369a1", "#be185d", "#3f6212", "#7c2d12", "#4d7c0f", "#475569", "#a21caf", "#0e7490", "#9f1239", "#4338ca", "#854d0e", "#334155"];
const axisDate = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });

function extent(values: (number | undefined | null)[], minimum: number) {
  const peak = Math.max(minimum, ...values.map(value => Math.abs(value ?? 0)));
  const unit = 10 ** Math.floor(Math.log10(peak));
  return Math.ceil(peak / unit * 2) / 2 * unit;
}

function trace(values: (number | null | undefined)[], x: (index: number) => number, y: (value: number) => number) {
  return values.map((value, index) => value == null ? "" :
    `${values[index - 1] == null ? "M" : "L"}${x(index).toFixed(1)},${y(value).toFixed(1)}`,
  ).join(" ");
}

export function CumulativePnl({ market, state, period, sessions, selectedRange, onSelectRange, indices, onIndices, visible, onBackfillQueued }: {
  market: Market;
  state: PnlState;
  period: PnlPeriod;
  sessions: Session[];
  selectedRange: string;
  onSelectRange: (range: string) => void;
  indices?: string[];
  onIndices: (indices: string[]) => void;
  visible: boolean;
  onBackfillQueued: () => void;
}) {
  const [focusedDay, setFocusedDay] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [backfillError, setBackfillError] = useState("");
  const config = markets[market];
  const session = sessions.find(row => row.day === selectedRange);
  const data = state.data && session ? pnlForTradingDay(state.data, session) : state.data;
  const intraday = session?.basis === "intraday" && !state.data?.days.some(row => row.day === session.day);
  const selected = indices ?? data?.benchmarks.map(benchmark => benchmark.key) ?? [];
  const options = data?.options ?? [];
  const days = data?.days ?? [];
  const series = selected.flatMap(key => {
    const option = options.find(row => row.key === key);
    if (!option) return [];
    const benchmark = data?.benchmarks.find(row => row.key === key);
    return [{ ...option, color: COLORS[options.indexOf(option) % COLORS.length], benchmark }];
  });
  const chartIndices = series.map(index => ({
    ...index, values: days.map(day => index.benchmark?.points[day.day]),
  }));
  const chartPortfolio = visible && days.some(day => day.cumulative_pct != null);
  const chartBenchmarks = chartIndices.some(index => index.values.some(value => value != null));
  const selectedDay = days.findIndex(day => day.day === focusedDay);
  const active = selectedDay >= 0 ? selectedDay : days.length - 1;
  const day = days[active];
  const portfolioValues = days.map(point => visible ? point.cumulative_pct : null);
  const limit = extent([...portfolioValues, ...chartIndices.flatMap(index => index.values)], 0.5);
  const x = (index: number) => days.length === 1 ? (LEFT + RIGHT) / 2 : LEFT + index / (days.length - 1) * (RIGHT - LEFT);
  const y = (value: number) => TOP + (1 - value / limit) * (BOTTOM - TOP) / 2;
  const heading = `${market}-cumulative-pnl`;
  const labelDays = [...new Set([0, Math.floor((days.length - 1) / 2), days.length - 1])];
  const covered = data?.return_sessions ?? 0;
  const working = data?.backfill_status === "queued" || data?.backfill_status === "running";

  async function backfill() {
    if (!data || working || submitting) return;
    setSubmitting(true);
    setBackfillError("");
    try {
      await apiService.post(URLs.dashboard.pnlBackfill(market), { start: data.start, end: data.end });
      onBackfillQueued();
    } catch (error) {
      setBackfillError(error instanceof Error ? error.message : "Could not start the historical calculation.");
    } finally {
      setSubmitting(false);
    }
  }

  function hover(event: PointerEvent<SVGSVGElement>) {
    if (!days.length) return;
    const bounds = event.currentTarget.getBoundingClientRect();
    const position = ((event.clientX - bounds.left) * WIDTH / bounds.width - LEFT) / (RIGHT - LEFT);
    const index = Math.min(days.length - 1, Math.max(0, Math.round(position * (days.length - 1))));
    setFocusedDay(days[index].day);
  }

  return (
    <section aria-labelledby={heading} className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 id={heading} className="text-base font-semibold">{config.name} cumulative P&amp;L</h3>
          <p className="mt-0.5 text-xs text-slate-600">{session
            ? `${intraday ? "Intraday" : "Daily"} change from previous close`
            : data && `${formatSession(data.start)} – ${formatSession(data.end)}`}</p>
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <label className="min-w-0">
            <span className="sr-only">{config.name} cumulative P&amp;L range</span>
            <select value={session?.day ?? period} onChange={event => {
              setFocusedDay(null);
              onSelectRange(event.target.value);
            }} className="max-w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-blue-600">
              <PerformanceRangeOptions sessions={sessions} />
            </select>
          </label>
          {!!options.length && (
            <label className="min-w-0">
              <span className="sr-only">Add {config.name} index</span>
              <select value="" onChange={event => onIndices([...selected, event.target.value])}
                className="max-w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-blue-600">
                <option value="" disabled>Add index</option>
                {options.filter(option => !selected.includes(option.key)).map(option => (
                  <option key={option.key} value={option.key}>{option.name} ({option.symbol})</option>
                ))}
              </select>
            </label>
          )}
        </div>
      </div>
      {data ? (
        <>
          {visible && <p className="mt-3 flex flex-wrap items-baseline gap-x-2 text-xs text-slate-600">
            <strong className="text-lg text-slate-900 tabular-nums">{data.total_return_pct == null ? "—" : percentChange(data.total_return_pct)}</strong>
            {!session && <span>{covered} of {days.length} sessions
              {!!data.backfilled_sessions && ` · ${data.backfilled_sessions} reconstructed`}
              {data.estimated_sessions > (data.backfilled_sessions ?? 0) && ` · ${data.estimated_sessions - (data.backfilled_sessions ?? 0)} estimated`}</span>}
          </p>}
          <ul className="mt-3 flex flex-wrap items-center gap-1.5" aria-label={`${config.name} chart series`}>
            {chartPortfolio && <li className="flex items-center gap-1.5 px-1 text-xs font-medium"><span aria-hidden="true" className="size-2.5 rounded-full" style={{ backgroundColor: config.color }} />Portfolio P&amp;L</li>}
            {chartIndices.map(({ key, name, color, benchmark }) => (
              <li key={key}>
                <button type="button" className="flex items-center gap-1.5 rounded-full border border-slate-200 px-2 py-1 text-xs hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-blue-600"
                  aria-label={`Remove ${name} from ${config.name} chart`} onClick={() => onIndices(selected.filter(value => value !== key))}>
                  <span className="size-2 rounded-full" aria-hidden="true" style={{ backgroundColor: color }} />{name}
                  {benchmark?.status === "pending" || !benchmark ? " · loading" : benchmark.status === "unavailable" ? " · no data" : ""}
                  <X aria-hidden="true" className="size-3.5 text-slate-600" />
                </button>
              </li>
            ))}
          </ul>
          {chartPortfolio || chartBenchmarks ? (
            <>
              <p className="mt-3 px-1 text-xs font-medium text-slate-600">{session ? "Daily return (%)" : "Cumulative return (%)"}</p>
              <svg role="img" aria-label={`${config.name} cumulative P&L and index return by trading day`} viewBox={`0 0 ${WIDTH} ${HEIGHT}`} className="block w-full" onPointerMove={hover}>
                {[1, 0.5, 0, -0.5, -1].map(tick => {
                  const position = y(tick * limit);
                  return <g key={tick} className="fill-slate-600 text-[14px] tabular-nums">
                    <path d={`M${LEFT},${position}H${RIGHT}`} stroke={tick === 0 ? "#94a3b8" : "#e2e8f0"} />
                    <text x={LEFT - 7} y={position + 4} textAnchor="end">{percentChange(tick * limit)}</text>
                  </g>;
                })}
                {labelDays.map(index => <text key={index} x={x(index)} y={HEIGHT - 3} textAnchor="middle" className="fill-slate-600 text-[14px]">
                  {axisDate.format(new Date(days[index].day + "T00:00:00Z"))}
                </text>)}
                {day && <path d={`M${x(active)},${TOP}V${BOTTOM}`} stroke="#cbd5e1" strokeDasharray="3 3" />}
                {[...(chartPortfolio ? [{ key: "portfolio", color: config.color, values: portfolioValues }] : []),
                  ...chartIndices].map(({ key, color, values }) => (
                  <g key={key}>
                    <path d={trace(values, x, y)} fill="none" stroke={color} strokeWidth={key === "portfolio" ? 3 : 1.9} strokeLinejoin="round" strokeLinecap="round" />
                    {values.map((value, index) => value != null && (index === active || (values[index - 1] == null && values[index + 1] == null)) && <circle key={index} cx={x(index)} cy={y(value)} r={index === active ? 4 : 2.7} fill={color} />)}
                  </g>
                ))}
              </svg>
              {day && <div className="mt-1 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700">
                {days.length > 1 && <label className="sr-only focus-within:not-sr-only">
                  <span>{config.name} chart date</span>
                  <input type="range" min={0} max={days.length - 1} value={active} aria-valuetext={formatSession(day.day)}
                    onChange={event => setFocusedDay(days[Number(event.target.value)].day)} className="mt-1 block w-full" />
                </label>}
                <ul className="flex flex-wrap gap-x-4 gap-y-1 tabular-nums">
                  <li><time dateTime={day.day} className="font-semibold">{formatSession(day.day)}</time></li>
                  {visible && <li>{day.cumulative_pct == null ? "Portfolio return missing" : `Portfolio ${percentChange(day.cumulative_pct)}${day.source === "reconstructed" ? " · reconstructed" : day.source === "estimate" ? " · estimated" : ""}`}</li>}
                  {chartIndices.map(({ key, values, name }) => values[active] == null ? null : <li key={key}>{name} {percentChange(values[active]!)}</li>)}
                </ul>
              </div>}
            </>
          ) : <p className="mt-3 text-sm text-slate-600">{visible ? session ? "Session data is unavailable." : "Awaiting saved closing data." : "Portfolio P&L hidden."}</p>}
          {visible && !session && covered < days.length && (
            <div className="mt-2 space-y-2 text-xs text-slate-600">
              <p>Daily portfolio returns compound across the available sessions. Gaps mark missing data.</p>
              <button type="button" disabled={submitting || working} onClick={() => void backfill()}
                title="Reconstruct holdings using the complete broker trade report already imported for this period"
                className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 font-medium text-slate-800 disabled:opacity-60">
                {submitting || working ? "Reconstructing history…" : "Backfill from saved trades"}
              </button>
              {(backfillError || data.backfill_message) && <p role="status">{backfillError || data.backfill_message}</p>}
            </div>
          )}
          {state.failed && <p className="mt-2 text-xs text-slate-600">Showing the last loaded history.</p>}
        </>
      ) : <p role="status" className="mt-3 text-sm text-slate-600">{state.failed ? "Closing history is temporarily unavailable." : "Loading closing history…"}</p>}
    </section>
  );
}
