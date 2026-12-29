import Link from 'next/link';
import { type FormEvent, useEffect, useRef, useState } from 'react';

import { csvDate, encodeCsv, portfolioCsvApi, portfolioCsvChanged, scanCsvPath, type PortfolioCsvDataset, type PortfolioCsvUpload, type PortfolioHoldingsCsv } from '@/components/screeners/csvScreener';
import { PortfolioCsvTable } from '@/components/screeners/PortfolioCsvTable';
import { scorecardButton, scorecardPanel, scorecardTab } from '@/components/scorecards/ScorecardPresentation';
import { csvScreenerId, playbookScans, screenerApi, screenerHref, type ScreenerInScan } from '@/lib/screenerLibrary';
import { SESSION_REFRESH_CONFLICT } from '@/lib/apiErrors';
import { APIError, apiService } from '@/services/api';

const feedNames = { fresh: "Fresh Scan", holdings: "Current Portfolio" } as const;
type Feed = keyof typeof feedNames;
type FreshScanRequest = { sequence: number; requested_at: string; request_id: number; scan: ScreenerInScan; name: string; query: string };
type CaptureRetry = { waiting: FreshScanRequest[]; published: number };
const scanNames = { [csvScreenerId]: "CSV Screener", ...playbookScans };

function combineFeeds(holdings: PortfolioHoldingsCsv, fresh: PortfolioCsvDataset): PortfolioCsvDataset {
  const occupied = new Set(holdings.rows.flatMap(row => [row.identity, row.listing].filter(Boolean)));
  const positions = holdings.columns.map(column => fresh.columns.indexOf(column));
  const newStocks = fresh.rows.filter(row => !occupied.has(row.identity) && !occupied.has(row.listing))
    .map(row => ({ ...row, cells: positions.map(index => row.cells[index] ?? "") }));
  return { ...holdings, rows: [...holdings.rows, ...newStocks].map((row, line) => ({ ...row, line })),
           warnings: [...holdings.warnings, ...fresh.warnings] };
}

export function GptCsvScreenerOutput({ market }: { market: 'india' | 'us' }) {
  const endpoint = portfolioCsvApi(market);
  const timezone = market === 'india' ? 'Asia/Kolkata' : 'America/New_York';
  const [uploads, setUploads] = useState<PortfolioCsvUpload[] | null>(null);
  const [selected, setSelected] = useState('');
  const [scan, setScan] = useState<ScreenerInScan>(csvScreenerId);
  const [requestId, setRequestId] = useState<number>();
  const [emptyCapture, setEmptyCapture] = useState(false);
  const [feeds, setFeeds] = useState<Record<Feed, boolean>>({ fresh: true, holdings: false });
  const [freshScanRequests, setFreshScanRequests] = useState<FreshScanRequest[]>([]);
  const [freshScanError, setFreshScanError] = useState<"session" | "read" | null>(null);
  const capture = freshScanRequests.find(item => item.request_id === requestId && item.scan === scan);
  const [destination, setDestination] = useState<Feed>("fresh");
  const [holdings, setHoldings] = useState<PortfolioHoldingsCsv>();
  const [holdingsError, setHoldingsError] = useState(false);
  const both = feeds.fresh && feeds.holdings;
  const uploadFeed = both ? destination : feeds.holdings ? "holdings" : "fresh";
  const canPublish = uploadFeed === "holdings" || scan === csvScreenerId || !!capture;
  const upload = uploads?.find(item => String(item.id) === selected) ?? uploads?.[0];
  const uploadId = upload?.id;
  const showSourceRows = scan === "tight-base" || Boolean(upload?.retry_of_request_id);
  const [snapshot, setSnapshot] = useState<{ id: number; data: PortfolioCsvDataset }>();
  const dataset = snapshot?.id === uploadId ? snapshot?.data : undefined;
  const [loadError, setLoadError] = useState(false);
  const [failedId, setFailedId] = useState<number>();
  const [uploadError, setUploadError] = useState('');
  const [busy, setBusy] = useState(false);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [retry, setRetry] = useState(0);
  const [reopening, setReopening] = useState(false);
  const [retryResult, setRetryResult] = useState<{ message: string; error?: boolean }>();
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    let loading = false;
    const read = async () => {
      if (loading) return;
      loading = true;
      const history = apiService.get<PortfolioCsvUpload[]>(scanCsvPath(endpoint, scan), options).then(items => {
        if (controller.signal.aborted) return;
        setUploads(items);
        setLoadError(false);
      }).catch(() => { if (!controller.signal.aborted) setLoadError(true); });
      const requests = market === "india" && feeds.fresh
        ? apiService.get<FreshScanRequest[]>(endpoint + "/fresh-scan-requests", options)
            .then(items => {
              if (controller.signal.aborted) return;
              if (!Array.isArray(items)) throw new Error("Invalid Screener.in request list");
              setFreshScanRequests(items);
              setFreshScanError(null);
            })
            .catch(error => {
              if (controller.signal.aborted) return;
              setFreshScanError(error instanceof APIError && error.details && typeof error.details === "object" &&
                "code" in error.details && error.details.code === SESSION_REFRESH_CONFLICT ? "session" : "read");
            })
        : Promise.resolve();
      await Promise.all([history, requests]);
      loading = false;
    };
    const refreshVisible = () => {
      if (!document.hidden && feeds.fresh && !selected) void read();
    };
    void read();
    const timer = window.setInterval(refreshVisible, 12_000);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [endpoint, feeds.fresh, market, retry, scan, selected]);

  useEffect(() => {
    if (!uploadId) return;
    const controller = new AbortController();
    const path = scanCsvPath(`${endpoint}/${uploadId}`, scan);
    const preview = showSourceRows ? path + "&view=source" : path;
    apiService.get<PortfolioCsvDataset>(preview, { signal: controller.signal })
      .then(data => {
        if (controller.signal.aborted) return;
        setSnapshot({ id: uploadId, data });
        setFailedId(undefined);
      })
      .catch(() => { if (!controller.signal.aborted) setFailedId(uploadId); });
    return () => controller.abort();
  }, [endpoint, uploadId, scan, retry, showSourceRows]);

  useEffect(() => {
    if (!feeds.holdings) return;
    const controller = new AbortController();
    apiService.get<PortfolioHoldingsCsv>(`${endpoint}/holdings`, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) { setHoldings(data); setHoldingsError(false); } })
      .catch(() => { if (!controller.signal.aborted) setHoldingsError(true); });
    return () => controller.abort();
  }, [endpoint, feeds.holdings, retry]);

  function selectScan(next: ScreenerInScan, request?: number) {
    if (next !== scan) {
      setUploads(null);
      setLoadError(false);
      setSnapshot(undefined);
    }
    setScan(next);
    setSelected("");
    setRequestId(request);
    setEmptyCapture(false);
    setPasteOpen(false);
    setUploadError("");
  }

  async function retryExpiredScans(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (reopening || busy) return;
    const sequence = Number(new FormData(event.currentTarget).get("run"));
    if (!Number.isSafeInteger(sequence) || sequence < 1) return;
    setReopening(true);
    setRetryResult(undefined);
    try {
      const result = await apiService.post<CaptureRetry>(`${screenerApi("india")}/workflow/${sequence}`, {
        screen_ids: "retry-expired-captures",
      });
      setRetryResult({ message: `Run #${sequence} · ${result.waiting.length} awaiting capture · ${result.published} already published` });
      setRetry(value => value + 1);
    } catch (error) {
      setRetryResult({ error: true, message: error instanceof APIError && [404, 409].includes(error.status)
        ? error.message : "Couldn’t request fresh captures. Check the waiting requests before retrying." });
    } finally {
      setReopening(false);
    }
  }

  async function publish(file: File, emptyAsOf?: string) {
    if (busy || !canPublish) return;
    setBusy(true);
    setUploadError('');
    try {
      const content = await encodeCsv(file);
      const path = uploadFeed === "holdings" ? endpoint + "?feed=holdings" : scanCsvPath(endpoint, scan);
      const result = await apiService.post<PortfolioCsvUpload>(path, { filename: file.name, content,
        ...(uploadFeed === "fresh" && capture ? { request_id: capture.request_id, empty_as_of: emptyAsOf } : {}) }, { timeoutMs: 45_000 });
      if (uploadFeed === "holdings") {
        setRetry(value => value + 1);
      } else {
        setUploads(items => [result, ...(items ?? []).filter(item => item.id !== result.id)]);
        setSelected('');
        setRetry(value => value + 1);
      }
      setPasteOpen(false);
      setEmptyCapture(false);
      window.dispatchEvent(new CustomEvent(portfolioCsvChanged, { detail: market }));
    } catch (error) {
      if (error instanceof APIError) {
        setUploadError([404, 409, 422].includes(error.status) ? error.message : 'Could not save this CSV. Refresh to check your saved uploads.');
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
    void publish(new File([csv], filename, { type: 'text/csv' }), emptyCapture ? String(fields.get('capturedAt')).trim() : undefined);
  }

  const fieldStyle = 'max-w-full rounded-md border border-slate-300 bg-white p-2 text-slate-950';
  const showError = (feeds.fresh && (loadError || (failedId !== undefined && failedId === uploadId)))
    || (feeds.holdings && holdingsError);
  const visible = both && holdings && dataset ? combineFeeds(holdings, dataset)
    : feeds.holdings && holdings ? holdings : feeds.fresh ? dataset : undefined;
  const chartCoverage = dataset?.capture?.tight_base_coverage;
  return (
    <section aria-labelledby="gpt-csv-screener-title" className={`${scorecardPanel} space-y-4`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="gpt-csv-screener-title" className="text-base font-semibold text-slate-950">GPT inject Screener output 2</h2>
        <div className="flex flex-wrap items-center gap-2">
          {both && <label className="flex items-center gap-2 text-sm">Upload to
            <select className={fieldStyle} value={destination} disabled={busy}
              onChange={event => setDestination(event.target.value as Feed)}>
              <option value="fresh">Fresh Scan</option><option value="holdings">Current Portfolio</option>
            </select>
          </label>}
          <input className="sr-only" ref={fileInput} tabIndex={-1} type="file" accept=".csv,text/csv" aria-label="CSV file"
            disabled={busy || !canPublish || (uploadFeed === "fresh" && !uploads)} onChange={event => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = '';
              if (file) void publish(file);
            }} />
          <button type="button" className={scorecardButton} disabled={busy || !canPublish || (uploadFeed === "fresh" && !uploads)} onClick={() => fileInput.current?.click()}>
            Upload CSV
          </button>
          <button type="button" className={scorecardButton} disabled={busy || !canPublish || (uploadFeed === "fresh" && !uploads)} aria-expanded={pasteOpen}
            onClick={() => setPasteOpen(open => !open)}>
            Paste CSV
          </button>
        </div>
      </div>
      <div className="flex flex-wrap gap-2" role="group" aria-label="CSV lists">
        {(Object.keys(feedNames) as Feed[]).map(feed => <button key={feed} type="button" aria-pressed={feeds[feed]}
          className={scorecardTab(feeds[feed])} onClick={() => {
            setFeeds(current => ({ ...current, [feed]: !current[feed] }));
            setPasteOpen(false);
            setUploadError("");
          }}>{feedNames[feed]}</button>)}
      </div>
      {market === "india" && feeds.fresh && <>
        {freshScanError && <p role="alert" className="text-sm text-rose-800">
          {freshScanError === "session"
            ? "Cred-X could not confirm this browser session. Sign in again in this browser, then reopen the same run."
            : "Couldn’t refresh waiting Screener.in requests."}{" "}
          <button type="button" className="underline" onClick={() => setRetry(value => value + 1)}>Retry requests</button>
        </p>}
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">Retry expired rule-scan captures</summary>
          <form onSubmit={retryExpiredScans} className="mt-2 flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2">India run number
              <input name="run" type="number" min="1" step="1" required className={`${fieldStyle} w-28`} disabled={reopening || busy} />
            </label>
            <button type="submit" className={scorecardButton} disabled={reopening || busy}>Request fresh captures</button>
          </form>
          {retryResult && <p role={retryResult.error ? "alert" : "status"} className="mt-2">{retryResult.message}</p>}
        </details>
        <label className="flex flex-wrap items-center gap-2 text-sm font-medium">Screener.in scan
          <select className={fieldStyle} value={scan} disabled={busy}
            onChange={event => selectScan(event.target.value as ScreenerInScan)}>
            {Object.entries(scanNames).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        {freshScanRequests.length > 0 && <section aria-label="Runs waiting for Screener.in captures" className="space-y-2">
          <h3 className="text-sm font-semibold">Runs waiting for Screener.in captures</h3>
          {freshScanRequests.map(item => <details key={item.request_id} className="rounded-md border border-slate-200 p-2 text-sm">
            <summary className="cursor-pointer font-medium">Run #{item.sequence} · {item.name} · Request #{item.request_id}</summary>
            <div className="mt-2 space-y-2">
              <p>Requested <time dateTime={item.requested_at}>{csvDate(item.requested_at, timezone)}</time></p>
              <textarea aria-label={item.name + " requested query"} readOnly value={item.query} rows={7}
                className={`${fieldStyle} w-full font-mono`}/>
              <button className={scorecardButton} type="button" disabled={busy} onClick={() => {
                selectScan(item.scan, item.request_id);
                setDestination("fresh");
                setPasteOpen(true);
              }}>Paste CSV for this request</button>
            </div>
          </details>)}
        </section>}
      </>}
      {pasteOpen && canPublish && <form key={capture?.request_id ?? uploadFeed} onSubmit={publishText} className="grid gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
        {capture && uploadFeed === "fresh" && <p className="font-medium">
          Run #{capture.sequence} · {capture.name} · Request #{capture.request_id}
        </p>}
        <label className="grid gap-1 font-medium">
          CSV filename
          <input name="filename" className={fieldStyle} defaultValue={uploadFeed === "holdings" ? "current-portfolio.csv" : "screener-results.csv"} required maxLength={240} disabled={busy} />
        </label>
        <label className="grid gap-1 font-medium">
          CSV content
          <textarea name="csv" className={`${fieldStyle} font-mono`} rows={5} required disabled={busy} />
        </label>
        {capture && uploadFeed === "fresh" && <label className="flex items-center gap-2">
          <input type="checkbox" checked={emptyCapture} onChange={event => setEmptyCapture(event.target.checked)} disabled={busy}/>
          Screener.in returned zero matches
        </label>}
        {capture && uploadFeed === "fresh" && emptyCapture && <label className="grid gap-1 font-medium">
          Capture time with offset
          <input name="capturedAt" className={fieldStyle} placeholder="YYYY-MM-DDTHH:mm:ss+05:30" required disabled={busy}/>
        </label>}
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
      {feeds.fresh && !uploads && !loadError && <p role="status" className="text-sm text-slate-600">Loading saved CSV uploads…</p>}
      {feeds.fresh && uploads?.length === 0 && <p className="text-sm text-slate-600">No CSV uploaded for this market.</p>}
      {feeds.fresh && upload && <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-slate-700">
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
        <span>{upload.source} · Saved <time dateTime={upload.uploaded_at}>{csvDate(upload.uploaded_at, timezone)}</time></span>
        {upload.data_as_of && <span>Data as of <time dateTime={upload.data_as_of}>{csvDate(upload.data_as_of, timezone)}</time></span>}
        <span className="font-medium">{upload.records.toLocaleString()} {showSourceRows ? "Screener.in source rows" : "records"}</span>
        {upload.workflow_sequence && upload.retry_of_request_id && <span>
          Run #{upload.workflow_sequence} · Recovery of request #{upload.retry_of_request_id}
        </span>}
        {upload.request_id && <span>Request #{upload.request_id}</span>}
        {chartCoverage && <>
          <span>{chartCoverage.qualified.toLocaleString()} chart-qualified in the saved run</span>
          <Link className="text-indigo-700 underline" href={screenerHref("og", scan) + "&record=" + upload.id + "&view=output"}>
            View chart coverage
          </Link>
        </>}
      </div>}
      {feeds.holdings && holdings && <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-slate-700">
        <span className="font-medium">{holdings.rows.length.toLocaleString()} active holdings</span>
        {holdings.holdings_as_of && <span>Stage 1 snapshot · <time dateTime={holdings.holdings_as_of}>{csvDate(holdings.holdings_as_of, timezone)}</time></span>}
        {holdings.upload && <span>{holdings.upload.filename} · {csvDate(holdings.upload.uploaded_at, timezone)}</span>}
      </div>}
      {!feeds.fresh && !feeds.holdings && <p className="text-sm text-slate-600">Select a list to view its stocks.</p>}
      {((feeds.fresh && upload && !dataset) || (feeds.holdings && !holdings)) && !showError &&
        <p role="status" className="text-sm text-slate-600">Loading CSV data…</p>}
      {visible && <PortfolioCsvTable key={`${uploadId}/${feeds.fresh}/${feeds.holdings}`} data={visible} market={market}
        empty={showSourceRows && !feeds.holdings ? "Screener.in returned zero matches." : undefined} />}
    </section>
  );
}
