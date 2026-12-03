import Link from 'next/link';
import { useEffect, useState } from 'react';

import { Table, scorecardPanel } from '@/components/scorecards/ScorecardPresentation';
import { apiPath, route as bfsRoute, num, usApiPath, usRoute } from '@/components/scorecards/bottomFishing/model';
import { APIError, apiService } from '@/services/api';

type Run = {
  id: string;
  mode: 'scheduled' | 'manual' | 'close';
  revision?: string | null;
  requested_at: string;
  published_at: string | null;
  status: 'complete' | 'partial' | 'unavailable';
  market_as_of: string | null;
  scanned_at?: string;
  earlier_candle?: boolean;
  minimum?: number;
  matches?: number;
  qualified?: number;
  listings?: number;
  awaiting_evidence?: number;
  discovery_pending?: number;
  source_note?: string;
};
type Match = { company: string; symbol: string; exchange: string; price: number | null };
type IndiaRow = Match & { flags: (boolean | null)[]; status: 'qualified' | 'excluded' | 'unconfirmed' };
type UsRow = Match & {
  drawdown: number | null;
  day_change: number | null;
  prior_average: number | null;
};
type Snapshot = { header: Run } & ({ market?: never; rows: IndiaRow[] } | { market: 'us'; rows: UsRow[] });

const labels = { qualified: 'Qualified', excluded: 'Excluded', unconfirmed: 'Unconfirmed' };
const modes = { manual: 'On demand', scheduled: 'Hourly', close: 'US close' };
const timestamp = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'medium' });
const usTimestamp = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', dateStyle: 'medium', timeStyle: 'short' });
const showTime = (value: string) => `${timestamp.format(new Date(value))} IST`;
const showUsTime = (value: string) => `${usTimestamp.format(new Date(value))} ET`;
const dollars = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const usd = (value: number | null) => value == null ? '—' : dollars.format(value);
const mark = (flag: boolean | null) => flag === null ? '—' : flag ? 'Pass' : 'Fail';

export function GptScreenerOutput({ market }: { market: 'india' | 'us' }) {
  const us = market === 'us';
  const showRunTime = us ? showUsTime : showTime;
  const endpoint = us ? usApiPath('/gpt-output') : `${apiPath()}/gpt-output`;
  const screenerHref = us ? `${usRoute}?view=screen` : `${bfsRoute}/screen`;
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [selected, setSelected] = useState('');
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [listError, setListError] = useState('');
  const [failedDetail, setFailedDetail] = useState('');
  const latest = runs?.[0];
  const run = runs?.find(item => item.id === selected) ?? runs?.find(item => item.status !== 'unavailable') ?? latest;
  const detailUrl = run && run.status !== 'unavailable'
    ? `${endpoint}/${run.id}${run.revision ? `?revision=${encodeURIComponent(run.revision)}` : ''}`
    : '';
  const current = detailUrl && snapshot?.header.id === run?.id && snapshot?.header.revision === run?.revision ? snapshot : null;
  const detailError = !!detailUrl && failedDetail === detailUrl;

  useEffect(() => {
    const controller = new AbortController();
    async function refresh() {
      try {
        const result = await apiService.get<Run[]>(endpoint, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setRuns(result);
        setListError('');
      } catch (error) {
        if (controller.signal.aborted) return;
        setListError(error instanceof APIError && error.status === 404
          ? 'GPT Screener output is unavailable for this account.' : 'Could not refresh GPT Screener output.');
      }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 60_000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [endpoint]);

  useEffect(() => {
    if (!detailUrl) return;
    const controller = new AbortController();
    apiService.get<Snapshot>(detailUrl, { signal: controller.signal })
      .then(result => {
        if (controller.signal.aborted) return;
        setFailedDetail('');
        setSnapshot(result);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailedDetail(detailUrl);
      });
    return () => controller.abort();
  }, [detailUrl]);

  return (
    <section aria-labelledby="gpt-screener-title" className={`${scorecardPanel} space-y-4`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h2 id="gpt-screener-title" className="text-base font-semibold text-slate-950">GPT inject Screener output</h2>
        <Link href={screenerHref} className="text-sm font-medium text-indigo-700 hover:underline">
          Open BFS Screener 1 ({us ? 'US' : 'India'})
        </Link>
      </div>
      {listError && <p role="alert" className="text-sm text-red-700">{listError}</p>}
      {!runs && !listError && <p role="status" className="text-sm text-slate-600">Loading saved screener runs…</p>}
      {runs?.length === 0 && <p className="text-sm text-slate-600">Waiting for the first GPT Screener 1 run.</p>}
      {run && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
          <label className="flex flex-wrap items-center gap-2 font-medium text-slate-700">
            Saved run
            <select value={selected && run.id === selected ? selected : ''} onChange={event => setSelected(event.target.value)}
              className="max-w-full rounded-md border border-slate-300 bg-white p-2 text-slate-950">
              <option value="">Latest available</option>
              {runs?.map(item => <option key={item.id} value={item.id}>
                {showRunTime(item.requested_at)} · {modes[item.mode]} · {item.status}
              </option>)}
            </select>
          </label>
          {run.published_at && <p>Published <time dateTime={run.published_at}>{showTime(run.published_at)}</time></p>}
          {run.scanned_at && <p>BFS scan <time dateTime={run.scanned_at}>{showTime(run.scanned_at)}</time></p>}
          {run.market_as_of && <p>{us ? 'US market close' : 'Candle cutoff'} <time dateTime={run.market_as_of}>{showRunTime(run.market_as_of)}</time></p>}
        </div>
      )}
      {latest?.status === 'unavailable' && latest.id !== run?.id && <p role="status" className="text-sm text-amber-900">
        {us
          ? `The US close at ${showUsTime(latest.requested_at)} is still awaiting usable data. The table shows the selected saved close.`
          : `The latest run at ${showTime(latest.requested_at)} had no fresh Screener 1 results. The table shows the selected saved run.`}
      </p>}
      {run?.status === 'unavailable' && <p role="status" className="text-sm text-amber-900">
        {us ? run.source_note || 'Waiting for usable US closing data.' : 'No usable Screener 1 results were available for this run.'}
      </p>}
      {detailError && <p role="alert" className="text-sm text-red-700">Could not load this saved run.</p>}
      {detailUrl && !current && !detailError && <p role="status" className="text-sm text-slate-600">Loading matches…</p>}
      {run && current && <>
        <div className="space-y-1 text-sm text-slate-700">
          <p><strong>{num(run.matches)} confirmed matches</strong>{run.listings != null && ` across ${num(run.listings)} listings`}
            {!us && <> · {num(run.qualified)} qualified{run.minimum != null && ` (minimum ${run.minimum} of 5)`}</>}
          </p>
          {(run.status === 'partial' || run.earlier_candle) && <p className="text-amber-900">
            {[
              run.earlier_candle && 'This on-demand run used the latest saved candle.',
              run.status === 'partial' && (us ? 'Partial coverage. Review only.' : 'Partial coverage.'),
              !!run.awaiting_evidence && !us && `${num(run.awaiting_evidence)} listings awaiting query evidence.`,
              !!run.discovery_pending && `${num(run.discovery_pending)} matches awaiting discovery evidence.`,
              run.source_note,
            ].filter(Boolean).join(' ')}
          </p>}
        </div>
        {current.market === 'us' ? <Table
          columns={['Company', 'Symbol', 'Close (USD)', 'Drawdown (%)', 'Day change (%)', 'Prior 5-day average (USD)']}
          rows={current.rows.map(row => ({ key: `${row.exchange}:${row.symbol}`, cells: [
            row.company, `${row.exchange}:${row.symbol}`, usd(row.price), num(row.drawdown), num(row.day_change), usd(row.prior_average),
          ] }))}
          empty={run.status === 'complete' ? 'No stocks matched this run.' : 'No confirmed matches in the available evidence.'} />
          : <Table columns={['Company', 'Symbol', 'Price (₹)', 'Universe', 'Liquidity', 'Support touches', 'Rebound', 'Discovery price', 'BFS result']}
            rows={current.rows.map(row => ({ key: `${row.exchange}:${row.symbol}`, cells: [
              row.company, `${row.exchange}:${row.symbol}`, num(row.price), ...row.flags.map(mark), labels[row.status],
            ] }))}
            empty={run.status === 'complete' ? 'No stocks matched this run.' : 'No confirmed matches in the available evidence.'} />}
      </>}
    </section>
  );
}
