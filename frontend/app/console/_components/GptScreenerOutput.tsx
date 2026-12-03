import Link from 'next/link';
import { useEffect, useState } from 'react';

import { Table, scorecardPanel } from '@/components/scorecards/ScorecardPresentation';
import { apiPath, route as bfsRoute, num } from '@/components/scorecards/bottomFishing/model';
import { APIError, apiService } from '@/services/api';

type Run = {
  id: string;
  mode: 'scheduled' | 'manual';
  requested_at: string;
  published_at: string;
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
type Snapshot = {
  header: Run;
  rows: {
    company: string;
    symbol: string;
    exchange: string;
    price: number | null;
    flags: (boolean | null)[];
    status: 'qualified' | 'excluded' | 'unconfirmed';
  }[];
};

const labels = { qualified: 'Qualified', excluded: 'Excluded', unconfirmed: 'Unconfirmed' };
const timestamp = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'medium' });
const showTime = (value: string) => `${timestamp.format(new Date(value))} IST`;
const mark = (flag: boolean | null) => flag === null ? '—' : flag ? 'Pass' : 'Fail';

export function GptScreenerOutput() {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [selected, setSelected] = useState('');
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [listError, setListError] = useState('');
  const [detailError, setDetailError] = useState<{ id: string; text: string } | null>(null);
  const latest = runs?.[0];
  const run = runs?.find(item => item.id === selected) ?? runs?.find(item => item.status !== 'unavailable') ?? latest;
  const runId = run?.status === 'unavailable' ? undefined : run?.id;
  const current = snapshot?.header.id === runId ? snapshot : null;

  const endpoint = `${apiPath()}/gpt-output`;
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
    if (!runId) return;
    const controller = new AbortController();
    apiService.get<Snapshot>(`${endpoint}/${runId}`, { signal: controller.signal })
      .then(result => {
        if (controller.signal.aborted) return;
        setDetailError(null);
        setSnapshot(result);
      })
      .catch(() => {
        if (!controller.signal.aborted) setDetailError({ id: runId, text: 'Could not load this saved run.' });
      });
    return () => controller.abort();
  }, [endpoint, runId]);

  return (
    <section aria-labelledby="gpt-screener-title" className={`${scorecardPanel} space-y-4`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h2 id="gpt-screener-title" className="text-base font-semibold text-slate-950">GPT inject Screener output</h2>
        <Link href={`${bfsRoute}/screen`} className="text-sm font-medium text-indigo-700 hover:underline">Open BFS Screener 1 (India)</Link>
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
                {showTime(item.requested_at)} · {item.mode === 'manual' ? 'On demand' : 'Hourly'} · {item.status}
              </option>)}
            </select>
          </label>
          <p>Published <time dateTime={run.published_at}>{showTime(run.published_at)}</time></p>
          {run.scanned_at && <p>BFS scan <time dateTime={run.scanned_at}>{showTime(run.scanned_at)}</time></p>}
          {run.market_as_of && <p>Candle cutoff <time dateTime={run.market_as_of}>{showTime(run.market_as_of)}</time></p>}
        </div>
      )}
      {latest?.status === 'unavailable' && latest.id !== run?.id && <p role="status" className="text-sm text-amber-900">
        The latest run at {showTime(latest.requested_at)} had no fresh Screener 1 results. The table shows the selected saved run.
      </p>}
      {run?.status === 'unavailable' && <p role="status" className="text-sm text-amber-900">No usable Screener 1 results were available for this run.</p>}
      {detailError && detailError.id === runId && <p role="alert" className="text-sm text-red-700">{detailError.text}</p>}
      {runId && !current && detailError?.id !== runId && <p role="status" className="text-sm text-slate-600">Loading matches…</p>}
      {run && current && <>
        <div className="space-y-1 text-sm text-slate-700">
          <p><strong>{num(run.matches)} confirmed matches</strong>{run.listings != null && ` across ${num(run.listings)} listings`} · {num(run.qualified)} qualified{run.minimum != null && ` (minimum ${run.minimum} of 5)`}</p>
          {(run.status === 'partial' || run.earlier_candle) && <p className="text-amber-900">
            {[
              run.earlier_candle && 'This on-demand run used the latest saved candle.',
              run.status === 'partial' && 'Partial coverage.',
              !!run.awaiting_evidence && `${num(run.awaiting_evidence)} listings awaiting query evidence.`,
              !!run.discovery_pending && `${num(run.discovery_pending)} matches awaiting discovery evidence.`,
              run.source_note,
            ].filter(Boolean).join(' ')}
          </p>}
        </div>
        <Table columns={['Company', 'Symbol', 'Price (₹)', 'Universe', 'Liquidity', 'Support touches', 'Rebound', 'Discovery price', 'BFS result']}
          rows={current.rows.map(row => ({ key: `${row.exchange}:${row.symbol}`, cells: [
            row.company, `${row.exchange}:${row.symbol}`, num(row.price), ...row.flags.map(mark), labels[row.status],
          ] }))}
          empty={run.status === 'complete' ? 'No stocks matched this run.' : 'No confirmed matches in the available evidence.'} />
      </>}
    </section>
  );
}
