import { type FormEvent, useEffect, useRef, useState } from 'react';

import { csvDate, encodeCsv } from '@/components/screeners/csvScreener';
import { Table, scorecardButton, scorecardPanel } from '@/components/scorecards/ScorecardPresentation';
import { TradingViewSymbolLink } from '@/components/shared/TradingViewSymbolLink';
import { URLs } from '@/lib/urls';
import { APIError, apiService } from '@/services/api';

type Upload = { id: number; filename: string; uploaded_at: string; source: string; records: number };
type Dataset = {
  columns: string[];
  name_column: number | null;
  warnings: string[];
  rows: { line: number; cells: string[]; listing: string | null }[];
};

export function GptCsvScreenerOutput({ market }: { market: 'india' | 'us' }) {
  const endpoint = `${URLs.runs.list()}/scorecards/${market === 'india' ? 'india' : 'indmoney_us'}/gpt-output-2`;
  const timezone = market === 'india' ? 'Asia/Kolkata' : 'America/New_York';
  const [uploads, setUploads] = useState<Upload[] | null>(null);
  const [selected, setSelected] = useState('');
  const upload = uploads?.find(item => String(item.id) === selected) ?? uploads?.[0];
  const uploadId = upload?.id;
  const [snapshot, setSnapshot] = useState<{ id: number; data: Dataset }>();
  const dataset = snapshot?.id === uploadId ? snapshot?.data : undefined;
  const [loadError, setLoadError] = useState(false);
  const [failedId, setFailedId] = useState<number>();
  const [uploadError, setUploadError] = useState('');
  const [busy, setBusy] = useState(false);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [retry, setRetry] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    apiService.get<Upload[]>(endpoint, { signal: controller.signal })
      .then(items => {
        if (controller.signal.aborted) return;
        setUploads(items);
        setLoadError(false);
      })
      .catch(() => { if (!controller.signal.aborted) setLoadError(true); });
    return () => controller.abort();
  }, [endpoint, retry]);

  useEffect(() => {
    if (!uploadId) return;
    const controller = new AbortController();
    apiService.get<Dataset>(`${endpoint}/${uploadId}`, { signal: controller.signal })
      .then(data => {
        if (controller.signal.aborted) return;
        setSnapshot({ id: uploadId, data });
        setFailedId(undefined);
      })
      .catch(() => { if (!controller.signal.aborted) setFailedId(uploadId); });
    return () => controller.abort();
  }, [endpoint, uploadId, retry]);

  async function publish(file: File) {
    if (busy) return;
    setBusy(true);
    setUploadError('');
    try {
      const content = await encodeCsv(file);
      const result = await apiService.post<Upload>(endpoint, { filename: file.name, content }, { timeoutMs: 45_000 });
      setUploads(items => [result, ...(items ?? [])]);
      setSelected('');
      setPasteOpen(false);
    } catch (error) {
      if (error instanceof APIError) {
        setUploadError(error.status === 422 ? error.message : 'Could not save this CSV. Refresh to check your saved uploads.');
      } else {
        setUploadError(error instanceof Error ? error.message : 'Could not save this CSV.');
      }
    } finally {
      setBusy(false);
    }
  }

  function publishText(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const filename = String(fields.get('filename')).trim();
    const csv = String(fields.get('csv'));
    if (!csv.trim()) {
      setUploadError('Paste a CSV with a header and at least one record.');
      return;
    }
    void publish(new File([csv], filename, { type: 'text/csv' }));
  }

  const fieldStyle = 'max-w-full rounded-md border border-slate-300 bg-white p-2 text-slate-950';
  const showError = loadError || (failedId !== undefined && failedId === uploadId);
  return (
    <section aria-labelledby="gpt-csv-screener-title" className={`${scorecardPanel} space-y-4`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="gpt-csv-screener-title" className="text-base font-semibold text-slate-950">GPT inject Screener output 2</h2>
        <div className="flex flex-wrap gap-2">
          <input className="sr-only" ref={fileInput} tabIndex={-1} type="file" accept=".csv,text/csv" aria-label="CSV file"
            disabled={!uploads || busy} onChange={event => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = '';
              if (file) void publish(file);
            }} />
          <button type="button" className={scorecardButton} disabled={!uploads || busy} onClick={() => fileInput.current?.click()}>
            Upload CSV
          </button>
          <button type="button" className={scorecardButton} disabled={!uploads || busy} aria-expanded={pasteOpen}
            onClick={() => setPasteOpen(open => !open)}>
            Paste CSV
          </button>
        </div>
      </div>
      {pasteOpen && <form onSubmit={publishText} className="grid gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
        <label className="grid gap-1 font-medium">
          CSV filename
          <input name="filename" className={fieldStyle} defaultValue="screener-results.csv" required maxLength={240} disabled={busy} />
        </label>
        <label className="grid gap-1 font-medium">
          CSV content
          <textarea name="csv" className={`${fieldStyle} font-mono`} rows={5} required disabled={busy} />
        </label>
        <button type="submit" disabled={busy} className={`${scorecardButton} justify-self-start`}>Save CSV</button>
      </form>}
      {busy && <p role="status" className="text-sm text-slate-600">Saving CSV…</p>}
      {uploadError && <p role="alert" className="text-sm text-red-700">{uploadError}</p>}
      {showError && <p role="alert" className="text-sm text-red-700">
        Could not load saved CSV uploads. <button type="button" className="underline" onClick={() => {
          setLoadError(false);
          setFailedId(undefined);
          setRetry(value => value + 1);
        }}>Retry</button>
      </p>}
      {!uploads && !loadError && <p role="status" className="text-sm text-slate-600">Loading saved CSV uploads…</p>}
      {uploads?.length === 0 && <p className="text-sm text-slate-600">No CSV uploaded for this market.</p>}
      {upload && <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-slate-700">
        <label className="flex flex-wrap items-center gap-2 font-medium">
          Saved CSV
          <select className={fieldStyle} value={selected} onChange={event => setSelected(event.target.value)}>
            <option value="">Latest available</option>
            {uploads?.map(item => <option key={item.id} value={item.id}>
              {item.filename} · {csvDate(item.uploaded_at, timezone)}
            </option>)}
          </select>
        </label>
        <span className="break-all font-medium">{upload.filename}</span>
        <span><time dateTime={upload.uploaded_at}>{csvDate(upload.uploaded_at, timezone)}</time> · {upload.source}</span>
        <span className="font-medium">{upload.records.toLocaleString()} records</span>
      </div>}
      {upload && !dataset && !showError && <p role="status" className="text-sm text-slate-600">Loading CSV data…</p>}
      {dataset && <>
        {dataset.warnings.map((warning, index) => <p key={index} className="text-sm text-amber-900">{warning}</p>)}
        <Table key={uploadId} columns={dataset.columns} rows={dataset.rows.map(row => ({
          key: row.line,
          cells: row.cells.map((value, index) => index === dataset.name_column ? (
            <span key={index} data-sort-value={value}>{row.listing
              ? <TradingViewSymbolLink symbol={row.listing} market={market}>{value || row.listing}</TradingViewSymbolLink>
              : value}
            </span>
          ) : value),
        }))} empty="No records in this CSV." />
      </>}
    </section>
  );
}
