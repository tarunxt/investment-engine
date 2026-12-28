import { useState, type ReactNode } from "react";
import type { ExitCoverage, ExitCoverageRow, ExitMarket } from "./ExitScans";
import { NEWS_ASSESSMENT, NewsCoverageSummary, ThreatRecommendationSummary } from "@/components/shared/ThreatRecommendation";
import { count, displayTime, duration, monitorStatus, newsPublicationCoverage, periodicStatus, positive, publicationQuality, references, setupName, technicalMetrics } from "./exitScanSummary";

const unknown = "Not yet verified";
const countText = (value: number | null | undefined) => count(value) ?? unknown;
const fraction = (value: number | null | undefined, total: number | null | undefined) =>
  count(value) == null || count(total) == null ? unknown : `${value} / ${total}`;
const money = (value: number | null | undefined, market: ExitMarket) =>
  positive(value) == null ? unknown : new Intl.NumberFormat("en-IN", {
    style: "currency", currency: market === "india" ? "INR" : "USD", maximumFractionDigits: 4,
  }).format(value!);

function Status({status}: {status: string}) {
  const tone = ["Live", "Published"].includes(status) ? "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
    : ["Monitoring Blocked", "Blocked", "Failed"].includes(status) ? "bg-red-100 text-red-900 dark:bg-red-950 dark:text-red-200"
    : ["Running", "Publishing", "Queued"].includes(status) ? "bg-blue-100 text-blue-900 dark:bg-blue-950 dark:text-blue-200"
    : "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200";
  return <span role="status" className={`inline-flex shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ${tone}`}>{status}</span>;
}
function Metric({name, value}: {name: string; value: ReactNode}) {
  return <div className="min-w-0 rounded-md bg-muted/50 p-2"><dt className="text-xs text-muted-foreground">{name}</dt>
    <dd className="mt-0.5 break-words text-sm font-semibold tabular-nums">{value}</dd></div>;
}
function Tile({title, sub, status, target, children}: {title: string; sub: string; status: string; target: string; children: ReactNode}) {
  return <article aria-label={title} className="min-w-0 space-y-3 rounded-xl border border-border bg-card p-4 text-card-foreground shadow-sm">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0"><h3 className="font-semibold leading-snug">{title}</h3><p className="mt-1 text-xs text-muted-foreground">{sub}</p></div>
      <Status status={status}/>
    </div>
    {children}
    <button type="button" className="text-sm font-semibold text-primary underline underline-offset-2"
      onClick={() => document.getElementById(target)?.scrollIntoView({block:"start", behavior:"auto"})}>View detailed evidence ↓</button>
  </article>;
}

export function ExitScanSummaryTiles({data, referenceSnapshot, market, failure, loading}: {data?: ExitCoverage | null; referenceSnapshot?: ExitCoverage; market: ExitMarket; failure?: string; loading?: boolean}) {
  const m = technicalMetrics(data);
  const referenceData = data ?? referenceSnapshot;
  const historical = !data && !!referenceSnapshot;
  const referenceMetrics = historical ? technicalMetrics(referenceSnapshot) : m;
  const [selectedListing, setSelectedListing] = useState("");
  const selectable = referenceData?.capture_valid ? referenceData.rows.filter(row => !!row.identity) : [];
  const holdingKey = (row: ExitCoverageRow) => JSON.stringify([row.listing, row.identity]);
  const selected = selectable.find(row => holdingKey(row) === selectedListing) ?? selectable[0];
  const technical = data?.technical, threat = data?.threat, periodic = threat?.periodic;
  const receipt = periodic?.receipt?.trigger === "periodic" ? periodic.receipt : null;
  const publication = periodic?.last_publication?.trigger === "periodic" ? periodic.last_publication : null;
  const quality = publicationQuality(publication);
  const news = newsPublicationCoverage(publication);
  const newsOnly = publication?.assessment_type === NEWS_ASSESSMENT;
  const operational = monitorStatus(technical, data?.capture_valid);
  const periodicState = periodicStatus(receipt, threat?.status);
  const liveRequest = receipt && ["queued","running","awaiting_publication"].includes(receipt.status);
  const missing = failure ?? (loading ? "Reading saved evidence…" : "Current saved evidence not available.");
  return <div aria-label="Exit scan summaries" className="grid grid-cols-1 gap-3 lg:grid-cols-2">
    <Tile title="Live Technical Stop-Loss Monitor" sub="Rule-based · reference data independent of monitoring" status={operational} target="exit-technical-detail">
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
        <Metric name="Verified saved holdings" value={fraction(referenceMetrics.verified, referenceMetrics.total)}/>
        <Metric name="Technical reference coverage" value={fraction(referenceMetrics.reference, referenceMetrics.total)}/>
        <Metric name="Reviewed active stop levels" value={fraction(m.stops, m.total)}/>
        <Metric name="Fresh qualified observations" value={fraction(m.fresh, m.total)}/>
        <Metric name="Unassessed live holdings" value={countText(m.unassessed)}/>
        <Metric name="Unresolved technical incidents" value={countText(m.urgent)}/>
        <Metric name="Support reference" value={fraction(referenceMetrics.support,referenceMetrics.total)}/>
        <Metric name="Resistance reference" value={fraction(referenceMetrics.resistance,referenceMetrics.total)}/>
        <Metric name="Wilder ATR(14) reference" value={fraction(referenceMetrics.atr,referenceMetrics.total)}/>
        <Metric name="Completed-close reference" value={fraction(referenceMetrics.close,referenceMetrics.total)}/>
        <Metric name="Near stop (qualified only)" value={countText(m.near)}/>
        <Metric name="Regular-session calendar" value={technical?.session_reference?.state ?? unknown}/>
      </dl>
      {selected && <div className="space-y-1 rounded-md border border-border p-2">
        <label className="flex flex-wrap items-center gap-2 text-xs font-semibold">Holding reference values
          <select aria-label="Holding reference values" className="min-w-0 rounded border border-border bg-card p-1" value={holdingKey(selected)}
            onChange={event => setSelectedListing(event.target.value)}>
            {selectable.map(row => <option key={holdingKey(row)} value={holdingKey(row)}>{row.listing}</option>)}
          </select>
        </label>
        <ReferencePreview row={selected} market={market} observedAt={referenceData?.technical.observed_at} historical={historical}/>
      </div>}
      <div className="space-y-1 text-xs">
        <p><strong>Latest reference bar:</strong> {displayTime(referenceMetrics.referenceAt)} · historical, not a live price. Individual values and their sources are visible in each holding row.</p>
        <p><strong>Saved holdings capture:</strong> {displayTime(referenceData?.captured_at)} · {historical ? "Showing the last verified capture. Current holdings could not be checked." : "not a live broker sync."}</p>
        <p><strong>Monitoring observation as of:</strong> {displayTime(technical?.observed_at)} · qualified trade {displayTime(m.lastQualifiedQuote)} · check {displayTime(m.lastQualifiedCheck)}</p>
        {m.lastSavedQuote && !m.lastQualifiedQuote && <p><strong>Last recorded trade:</strong> {displayTime(m.lastSavedQuote)} · historical; not a fresh qualified observation.</p>}
        <p><strong>Next regular session:</strong> {displayTime(technical?.session_reference?.next_open_at)} · {technical?.session_reference?.source ?? "Calendar not verified"}. Not a monitor activation promise.</p>
        <p><strong>Feed:</strong> {market === "india" ? "Upstox exchange trades" : "Alpaca IEX; not consolidated US coverage"} · {m.fresh ? "stored qualified observations at the read time; continuous feed not certified" : "live qualification not established"}.</p>
        <p><strong>Monitoring reason:</strong> {technical?.blocker ?? missing}</p>
        {technical?.reference_archive?.detail && <p><strong>Reference archive:</strong> {technical.reference_archive.detail}</p>}
        <p className="text-muted-foreground">Saved references, proposed stops, and reviewed active stops are separate. Missing live observations or zero incidents do not establish clearance.</p>
      </div>
    </Tile>
    <Tile title="Threat-Based Exit Scan" sub="Native ChatGPT (LLM) · periodic holdings scan" status={periodicState} target="exit-threat-detail">
      <div className="space-y-2">
        <p className="text-xs font-semibold">Latest periodic request · {periodicState}</p>
        <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <Metric name="Requested slot" value={displayTime(receipt?.scheduled_for)}/>
          <Metric name="Actual start" value={displayTime(receipt?.claimed_at)}/>
          <Metric name={liveRequest ? "Elapsed at receipt read" : "Recorded duration"} value={duration(receipt, liveRequest ? periodic?.observed_at : undefined)}/>
          {receipt?.assessment_type !== NEWS_ASSESSMENT && <Metric name="Evidence checkpoints" value={fraction(receipt?.evidence_rows,receipt?.expected)}/>}
          <Metric name={receipt?.assessment_type === NEWS_ASSESSMENT ? "News research checkpoints" : "Research checkpoints"} value={fraction(receipt?.research_rows,receipt?.expected)}/>
          <Metric name="Next three-hour slot" value={displayTime(periodic?.next_scheduled_run)}/>
        </dl>
        {receipt?.assessment_type === NEWS_ASSESSMENT && !receipt.published_at && <NewsCoverageSummary receipt={receipt}/>}
        <p className="text-xs break-words">{receipt?.detail ?? periodic?.detail ?? (receipt ? "Canonical periodic receipt; checkpoints are not published assessments." : threat?.blocker ?? missing)}</p>
      </div>
      <div className="space-y-2 border-t border-border pt-2">
        <p className="text-xs font-semibold">Last verified periodic publication · {publication ? periodicStatus(publication) : "Unavailable"}</p>
        <p className="text-xs">{displayTime(publication?.published_at)}{publication && <span> · {periodic?.publication_matches_capture ? "Exact saved capture" : "Historical capture — not current holdings clearance"}</span>}</p>
        {newsOnly ? <><dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <Metric name="Holdings fully news-reviewed" value={fraction(news?.reviewed,news?.total)}/>
          <Metric name="Partial news coverage" value={countText(news?.partial)}/>
          <Metric name="News unavailable / unassessed" value={countText(news?.unavailable)}/>
          <Metric name="Published research checkpoints" value={fraction(publication?.research_rows,publication?.expected)}/>
        </dl><NewsCoverageSummary receipt={publication}/></> : <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <Metric name="Holdings assessed / report total" value={fraction(quality?.assessed,quality?.total)}/>
          <Metric name="Complete evidence" value={countText(quality?.complete)}/>
          <Metric name="Provisional evidence" value={countText(quality?.provisional)}/>
          <Metric name="Unassessed" value={countText(quality?.unassessed)}/>
          <Metric name="Urgent report holdings" value={countText(quality ? periodic?.publication_urgent_holdings : null)}/>
          <Metric name="Published evidence checkpoints" value={fraction(publication?.evidence_rows,publication?.expected)}/>
        </dl>}
        <ThreatRecommendationSummary receipt={publication}/>
        <p className="text-xs text-muted-foreground">Publication counts describe the frozen report, not live progress. Partial, provisional or unassessed coverage cannot establish no risk. The rebalance Stage 3 receipt remains in its separate report below.</p>
        {publication?.scheduler_identity && <p className="text-xs">Publisher: {publication.scheduler_identity}</p>}
      </div>
    </Tile>
  </div>;
}

function ReferenceValue({value, market}: {value: ReturnType<typeof references>["atr"]; market: ExitMarket}) {
  if (!value) return <span>{unknown}</span>;
  const p = value.proposal;
  return <span className="block break-words"><strong className="tabular-nums">{money(value.value,market)}</strong>
    <span className="block text-xs text-muted-foreground">{value.source} · {p.basis} · completed {displayTime(p.decision_at)} · received {displayTime(p.received_at)} · revision <span className="break-all">{p.bar_revision}</span>{value.input != null && ` · input #${value.input}`}{value.receipt != null && ` · receipt #${value.receipt}`}
      {" · "}<a className="underline" href={p.source_url} target="_blank" rel="noreferrer">Source</a></span></span>;
}

export function HoldingTechnicalReferences({row, market, observedAt, historical = false}: {row: ExitCoverageRow; market: ExitMarket; observedAt?: string; historical?: boolean}) {
  const ref = references(row, market, observedAt);
  return <div className="space-y-2 text-xs">
    <p className="font-medium">Completed-session references · not a live rule</p>
    {ref.setups.filter(s => s.support || s.resistance).map(s => <div key={s.card} className="border-l-2 border-border pl-2">
      <p className="font-medium">{setupName(s.card)}</p>
      <p>Support:</p><ReferenceValue value={s.support} market={market}/>
      <p>Resistance:</p><ReferenceValue value={s.resistance} market={market}/>
      {!s.support && <p className="text-muted-foreground">{s.resistance?.proposal.reason ?? ref.reason}</p>}
    </div>)}
    {!ref.support && <p>Support: {unknown} · {ref.reason}</p>}
    {!ref.resistance && <p>Resistance: {unknown} · {ref.reason}</p>}
    <div>Wilder ATR(14): <ReferenceValue value={ref.atr} market={market}/>{!ref.atr && <p className="text-muted-foreground">{ref.reason}</p>}</div>
    <div>Last completed close: <ReferenceValue value={ref.close} market={market}/>{!ref.close && <p className="text-muted-foreground">{ref.reason}</p>}</div>
    {ref.legacy && <p>Historical close/support: {money(ref.legacy.close,market)} / {money(ref.legacy.support,market)} · {displayTime(ref.legacy.as_of ?? ref.legacy.published_at)} · revision {ref.legacy.evidence_revision} · <a className="underline" href={ref.legacy.source_url} target="_blank" rel="noreferrer">Source</a></p>}
    {positive(row.active_level) != null && <p>{historical ? "Last reviewed stop (historical)" : "Reviewed active stop"}: <strong>{money(row.active_level,market)}</strong> · revision {row.active_level_revision} · effective {displayTime(row.level_effective_at)}. Monitoring qualification is separate.</p>}
    {ref.scenario && <div><p className="font-medium">Proposed/shadow scenarios only · {setupName(ref.scenario.proposal.card)}</p>
      {ref.scenario.proposal.research?.scenarios.filter(s => positive(s.rounded_shadow) != null).map(s => <p key={s.k}>k={s.k}: {money(positive(s.rounded_shadow),market)} · {s.validation}</p>)}
      <p>{ref.scenario.proposal.research?.blocker} · {displayTime(ref.scenario.proposal.decision_at)} · revision {ref.scenario.proposal.bar_revision}</p></div>}
    {!ref.scenario && positive(row.active_level) == null && <p>Protective stop: {unknown} · No reviewed applicable level or verified tick-rounded shadow scenario.</p>}
    {positive(row.last_verified_ltp) != null && <p>Last stored qualified trade (historical): {money(row.last_verified_ltp,market)} · {displayTime(row.quote_at)} · exact holding lifecycle ledger; not a live feed.</p>}
    {positive(row.previous_level) != null && <p>Historical previous reviewed stop (not current): {money(row.previous_level,market)} · revision {row.previous_level_revision ?? unknown} · effective {displayTime(row.previous_level_effective_at)}</p>}
    <p className="text-muted-foreground">Reference read {displayTime(observedAt)}. Each metric retains its own bar timestamp; older valid references are not live observations.</p>
  </div>;
}

function ReferencePreview({row,market,observedAt,historical}: {row: ExitCoverageRow; market: ExitMarket; observedAt?: string; historical: boolean}) {
  const ref = references(row,market,observedAt);
  const setup = ref.setups.find(s => s.support && s.resistance) ?? ref.setups.find(s => s.support || s.resistance);
  return <div className="space-y-1 text-xs">
    <p>{setup ? setupName(setup.card) : "Setup reference not yet verified"} · review only.</p>
    <dl className="grid grid-cols-2 gap-2">
      <Metric name="Support" value={<ReferenceValue value={setup?.support ?? null} market={market}/>}/>
      <Metric name="Resistance" value={<ReferenceValue value={setup?.resistance ?? null} market={market}/>}/>
      <Metric name="Wilder ATR(14)" value={<ReferenceValue value={ref.atr} market={market}/>}/>
      <Metric name="Completed-session close" value={<ReferenceValue value={ref.close} market={market}/>}/>
      <Metric name={historical ? "Last reviewed stop (historical)" : "Reviewed active stop"} value={positive(row.active_level) ? <>{money(row.active_level,market)} · rev {row.active_level_revision} · {displayTime(row.level_effective_at)}</> : unknown}/>
      <Metric name="Proposed/shadow stops" value={ref.scenario ? ref.scenario.proposal.research?.scenarios.filter(s=>positive(s.rounded_shadow)!=null).map(s=><span key={s.k} className="block">k={s.k}: {money(positive(s.rounded_shadow),market)}</span>) : unknown}/>
    </dl>
    {ref.legacy && <p>Historical close/support: {money(ref.legacy.close,market)} / {money(ref.legacy.support,market)} · {displayTime(ref.legacy.as_of ?? ref.legacy.published_at)} · rev {ref.legacy.evidence_revision} · <a href={ref.legacy.source_url} target="_blank" rel="noreferrer" className="underline">Source</a></p>}
    {positive(row.last_verified_ltp) != null && <p>Historical qualified LTP {money(row.last_verified_ltp,market)} · {displayTime(row.quote_at)}.</p>}
    {(!setup || !ref.atr || !ref.close) && <p>{ref.reason}</p>}
  </div>;
}
