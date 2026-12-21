'use client';

import { formatPortfolioTimestamp } from "@/lib/portfolioTimestamp";

import { BrokerPortfolio } from '../../_components/broker/BrokerPortfolio';
import { usPortfolio } from '../../_components/broker/portfolio';
import brokerStyles from '../../_components/broker/portfolio.module.css';
import { useEffect, useState } from 'react';
import { LastPasteDialog } from './LastPasteDialog';
import { Eye, Loader2, RefreshCw } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { cn } from '@/lib/utils';
import { apiService } from '@/services/api';
import type {
  IndMoneyUsPortfolioOverviewResponse,
  IndMoneyUsPortfolioSnapshotCreateRequest,
  IndMoneyUsPortfolioSnapshotDetail,
} from '@/types/api';
import { IndMoneyUsPasteCard } from './IndMoneyUsPasteCard';
import { IndMoneySessionDate } from './IndMoneySessionDate';
import { IndMoneyUsSnapshotsPanel, MarketIndicesTable } from './IndMoneyUsSnapshotsPanel';

const views = [
  { value: 'saved', label: 'Saved US snapshot' },
  { value: 'paste', label: 'Paste snapshot' },
];
const loadSessionSuggestion = (capturedAt?: string) => apiService.indmoneyUsSessionSuggestion(capturedAt);

function ConfirmSourceSession({ snapshot, disabled, error, onConfirm }: {
  snapshot: IndMoneyUsPortfolioSnapshotDetail;
  disabled: boolean;
  error: string | null;
  onConfirm: (payload: IndMoneyUsPortfolioSnapshotCreateRequest) => Promise<void>;
}) {
  const [session, setSession] = useState("");
  return <details className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm">
    <summary className="cursor-pointer font-medium text-amber-900">Confirm missing US session for snapshot #{snapshot.id}</summary>
    <p className="my-2 text-xs">Only confirm a date verified from the original broker source. This creates a separate revision with the exact original capture timestamp, unchanged holdings and raw text; the historical snapshot remains intact.</p>
    <IndMoneySessionDate value={session} onChange={setSession} capturedAt={snapshot.captured_at} disabled={disabled} loadSuggestion={loadSessionSuggestion}/>
    <button type="button" disabled={!session || disabled} className="mt-2 rounded-md border border-amber-500 px-3 py-1 text-sm disabled:opacity-50"
      onClick={() => void onConfirm({source_snapshot_id: snapshot.id, raw_text: snapshot.raw_text, market_session_date: session}).catch(() => {/* parent presents the error */})}>Save confirmed session revision</button>
    {error && <p role="alert" className="mt-1 text-xs text-red-800">{error}</p>}
  </details>;
}

export function IndMoneyUsSnapshotWorkspace({
  overview, selectedSnapshot, selectedSnapshotId, loading, selecting, saving,
  loadError, saveError, onRefresh, onCreateSnapshot, onSelectSnapshot,
}: {
  overview: IndMoneyUsPortfolioOverviewResponse | null;
  selectedSnapshot: IndMoneyUsPortfolioSnapshotDetail | null;
  selectedSnapshotId: number | null;
  loading: boolean;
  selecting: boolean;
  saving: boolean;
  loadError: string | null;
  saveError: string | null;
  onRefresh: () => Promise<void>;
  onCreateSnapshot: (payload: IndMoneyUsPortfolioSnapshotCreateRequest) => Promise<void>;
  onSelectSnapshot: (id: number) => void;
}) {
  const [view, setView] = useState('saved');

  const [showLastPaste, setShowLastPaste] = useState(false);

  useEffect(() => {
    const update = () => setView(window.location.hash === '#us-snapshot-panel-paste' ? 'paste' : 'saved');
    update(); window.addEventListener('hashchange',update); return () => window.removeEventListener('hashchange',update);
  }, []);
  function switchView(next: string) {
    setView(next);
    window.location.hash = next === 'paste' ? '#us-snapshot-panel-paste' : '#us-snapshot-panel-saved';
  }
  async function save(payload: IndMoneyUsPortfolioSnapshotCreateRequest) {
    await onCreateSnapshot(payload); switchView('saved');
  }
  const confirmation = selectedSnapshot && !selectedSnapshot.market_session_date && selectedSnapshot.source === "manual_paste" && <ConfirmSourceSession
    key={selectedSnapshot.id} snapshot={selectedSnapshot} disabled={saving || loading || selecting} error={saveError} onConfirm={save}/>;
  if (process.env.NEXT_PUBLIC_US_PORTFOLIO_DESIGN !== 'legacy' && selectedSnapshot) {
    return <div className="min-w-0 space-y-3">
      <header><h1 className="text-xl font-semibold">INDmoney US portfolio</h1><p className="text-sm text-muted-foreground">Manual snapshot · Holdings parse status: {selectedSnapshot.parse_status}</p></header>
      {view==='paste' ? <section id="us-snapshot-panel-paste"><button onClick={()=>switchView('saved')}>‹ Saved US snapshot</button>
        <IndMoneyUsPasteCard saving={saving} error={saveError} onSubmit={save} loadSessionSuggestion={loadSessionSuggestion}/></section> :
      <section id="us-snapshot-panel-saved">{confirmation}<BrokerPortfolio p={usPortfolio(selectedSnapshot,overview?.history??[],overview?.latest?.id===selectedSnapshot.id)}
        error={loadError} select={key=>onSelectSnapshot(Number(key))} selecting={selecting||loading||saving}
        actions={<><button className={brokerStyles.primary} onClick={()=>switchView('paste')}>Paste snapshot</button><button disabled={loading||selecting||saving} onClick={()=>void onRefresh()}>{loading?'Refreshing…':'Refresh displayed data'}</button></>}
        sourceDetails={<><section className={brokerStyles.card}><h3>Saved source</h3><p>Refresh displayed data reloads saved records. Save a paste to capture new holdings.</p><button onClick={()=>setShowLastPaste(true)}>View last pasted snapshot</button>{showLastPaste&&<LastPasteDialog onClose={()=>setShowLastPaste(false)}/>}</section><MarketIndicesTable indices={selectedSnapshot.market_indices}/></>}/></section>}
    </div>;
  }
  return (
    <Tabs value={view} onValueChange={switchView} className="mx-auto min-w-0 flex-col gap-3">
      <TabsList aria-label="US snapshot views" className="h-auto w-full flex-wrap justify-start gap-2 bg-transparent p-0">
        {views.map((item) => (
          <div key={item.value} className="inline-flex items-stretch rounded-md bg-purple-50">
          <TabsTrigger
            value={item.value}
            id={`us-snapshot-tab-${item.value}`}
            aria-controls={`us-snapshot-panel-${item.value}`}
            className="h-auto flex-none whitespace-normal rounded-md bg-purple-50 px-3 py-2 text-sm font-medium normal-case tracking-normal text-purple-800 hover:bg-purple-100 data-[state=active]:bg-purple-700 data-[state=active]:text-white"
          >
            {item.label}
          </TabsTrigger>
          {item.value === 'paste' && (
            <button type="button" aria-label="View last pasted snapshot" aria-haspopup="dialog" title="View last pasted snapshot"
              onClick={() => setShowLastPaste(true)} className="rounded-r-md border-l border-purple-200 px-2 text-purple-800 hover:bg-purple-100 focus-visible:outline-2">
              <Eye className="size-4" aria-hidden="true" />
            </button>
          )}
          </div>
        ))}
      </TabsList>
      {showLastPaste && <LastPasteDialog onClose={() => setShowLastPaste(false)} />}

      <div className="min-w-0 rounded-lg border border-gray-200 bg-gray-50 p-4 sm:p-5">
        <header className="mb-3 flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold tracking-tight text-gray-950">INDmoney US snapshot</h1>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-gray-600">
              <span className="font-medium">Manual snapshot</span>
              <span aria-live="polite">
                {selectedSnapshot ? <>Captured: <time dateTime={selectedSnapshot.captured_at}>{formatPortfolioTimestamp(selectedSnapshot.captured_at)}</time></> : loading ? 'Loading saved snapshot…' : overview ? 'No saved snapshot yet.' : 'Saved snapshot unavailable.'}
              </span>
              {selectedSnapshot ? <span className="rounded border border-gray-300 bg-white px-2 py-0.5 text-xs text-gray-700">Holdings parse status: <span className="capitalize">{selectedSnapshot.parse_status}</span></span> : null}
              <details className="text-sm">
                <summary className="cursor-pointer rounded text-purple-800 underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-purple-700">Source details</summary>
                <div className="mt-2 max-w-xl rounded border border-gray-200 bg-white p-3 text-gray-600">
                  <p className="mt-1">Paste the INDmoney portfolio screen daily and save a timestamped snapshot. Raw text is parsed into holdings, allocation, returns, market context and reconciliation checks as far as the pasted structure allows.</p>
                  {selectedSnapshot ? <p className="mt-1 capitalize">Source: {selectedSnapshot.source.replaceAll('_', ' ')} · Snapshot date: {selectedSnapshot.snapshot_date}</p> : null}
                </div>
              </details>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <Button type="button" variant="outline" size="sm" disabled={loading || selecting || saving} onClick={() => void onRefresh()} title="Reload saved records only; does not import a snapshot or sync broker prices.">
              <RefreshCw className={cn('mr-2 size-3.5', loading && 'animate-spin')} />Refresh displayed data
            </Button>
          </div>
        </header>

        {loadError ? (
          <div role="alert" className="mb-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            <p>{selectedSnapshot ? 'Display read failed. Showing previously loaded saved data.' : 'Saved portfolio data could not be loaded.'}</p>
            <p>{loadError}</p>
          </div>
        ) : null}
        {loading && overview ? <p role="status" className="mb-3 flex items-center gap-2 text-sm text-gray-600"><Loader2 className="size-4 animate-spin" />Refreshing saved records…</p> : null}

        <TabsContent value="saved" forceMount hidden={view !== 'saved'} id="us-snapshot-panel-saved" aria-labelledby="us-snapshot-tab-saved">
          {confirmation}<IndMoneyUsSnapshotsPanel overview={overview} selectedSnapshot={selectedSnapshot} selectedSnapshotId={selectedSnapshotId} loading={loading} selecting={selecting} error={null} onSelectSnapshot={onSelectSnapshot} />
        </TabsContent>
        <TabsContent value="paste" forceMount hidden={view !== 'paste'} id="us-snapshot-panel-paste" aria-labelledby="us-snapshot-tab-paste">
          <IndMoneyUsPasteCard saving={saving} error={saveError} onSubmit={save}
            loadSessionSuggestion={view === 'paste' ? loadSessionSuggestion : undefined}
          />
        </TabsContent>

      </div>
    </Tabs>
  );
}
