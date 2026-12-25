"use client";

import { ChevronDown, ChevronRight } from "lucide-react";
import { useEffect, useId, useMemo, useState, useSyncExternalStore, type ReactNode, type RefObject } from "react";
import { BasketMetricPopup } from "@/components/BasketMetricPopup";
import { exitScansHref, useExitCoverage } from "@/app/console/_components/broker/ExitScans";
import { scorecardApi, type FinalRow } from "@/lib/independentScorecards";
import { scorecardDetailHref } from "@/lib/scorecardNavigation";
import {
  projectTechnicalProtection, protectionCards, protectionCurrency, protectionEvidenceUnavailable, protectionIdentity,
  protectionMetrics, readTechnicalProtection, type ProtectionEvidence, type ProtectionMarket, type ProtectionMetric,
  type ProtectionPin, type ProtectionProjection,
} from "@/lib/technicalProtection";
import { onWorkflowOwnerInvalidated, captureWorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { apiService } from "@/services/api";

const group = "Technical Protection";
const coverage = "Technical Protection Coverage";
const status = "Protection status";
export const technicalProtectionColumnIds = [group, ...protectionMetrics.map(([, label]) => label), coverage, status];
const detailClass = "whitespace-nowrap px-4 py-2 tabular-nums";
type ProtectionCell = { content: ReactNode; sortValue?: string | number };
type ProtectionListing = Pick<FinalRow, "listing" | "isin" | "identity">;

function subscribePreference(listener: () => void) {
  window.addEventListener("storage", listener);
  return () => window.removeEventListener("storage", listener);
}

function readPreference(key: string) {
  for (const storage of ["localStorage", "sessionStorage"] as const) {
    try {
      const value = window[storage].getItem(key);
      if (value !== null) return value === "expanded";
    } catch { /* Restricted storage can fall back to the tab. */ }
  }
  return false;
}

function writePreference(key: string, expanded: boolean) {
  for (const storage of ["localStorage", "sessionStorage"] as const) {
    try {
      window[storage].setItem(key, expanded ? "expanded" : "collapsed");
      return;
    } catch { /* The in-memory preference still works. */ }
  }
}

function currencyText(value: string | null, market: ProtectionMarket, missing = "Unavailable") {
  if (value == null) return missing;
  const symbol = market === "india" ? "₹" : "$";
  return value.startsWith("<") ? "<" + symbol + value.slice(1) : symbol + value;
}

function fraction(count: number) { return `${count}/${protectionCards.length}`; }

function ProtectionBreakdown({ projection, market, pin, listing, evidence, metric, loading, opener, portal, onClose }: {
  projection: ProtectionProjection; market: ProtectionMarket; pin: ProtectionPin | null; evidence: ProtectionEvidence;
  listing: ProtectionListing; metric: ProtectionMetric; loading: boolean; opener: HTMLElement;
  portal?: HTMLElement | null; onClose: () => void;
}) {
  const chosen = projection.averages[metric];
  const title = protectionMetrics.find(([key]) => key === metric)![2];
  const broker = market === "india" ? "Zerodha India" : "INDmoney US";
  const root = `/console/${market === "india" ? "zerodha" : "indmoney-us"}/scorecards/library`;
  const identity = protectionIdentity(market, listing);
  return <BasketMetricPopup title={title} eyebrow={`${broker} / ${listing.listing}`} wide onClose={onClose}
    portalTarget={portal} returnFocusTo={opener}
    summary={{
      label: listing.listing,
      value: loading ? "Checking…" : currencyText(chosen.display, market),
      subtitle: `${protectionCurrency(market)} · ${loading ? "Loading saved scorecard evidence" : fraction(chosen.count) + " valid contributors"}`,
      metrics: protectionMetrics.map(([key, label]) => ({
        label, value: loading ? "Checking…" : `${currencyText(projection.averages[key].display, market)} · ${fraction(projection.averages[key].count)}`,
      })),
      notice: "Descriptive chart references. The Protection status column shows the separate current active level.",
      status: loading ? "loading" : undefined,
    }}
    calculation={<>
      <h3>Saved scorecard evidence</h3>
      <p className="break-words">{broker} · {listing.listing} · Identity {identity ?? "unverified"}</p>
      <p>Run {pin ? `#${pin.sequence} · Input revision #${pin.revisionId} · ${pin.finalId ? `Final #${pin.finalId}` : "Provisional preview"}` : "unavailable"}</p>
      <p>Saved input cutoff {evidence.cutoff ?? "unavailable"}</p>
      {evidence.recovery && <p>Recovered chart research · Receipt #{evidence.recovery.receiptId} · Observed {evidence.recovery.observedAt}</p>}
      {evidence.recoveryIssue && <p role="status">{evidence.recoveryIssue}</p>}
      <div className="mt-3 max-w-full overflow-x-auto" tabIndex={0} role="region" aria-label="Scorecard protection evidence, scroll for more">
        <table className="min-w-[38rem]" aria-label="Scorecard protection evidence">
          <thead><tr>{["Scorecard source", "Support price", "Support bar date", "Resistance price", "ATR (14)", "Status / evidence"].map(label =>
            <th key={label} scope="col" className="whitespace-nowrap">{label}</th>)}</tr></thead>
          <tbody>{projection.sources.map((source, index) => <tr key={source.card} className="align-top">
            <th scope="row">
              <span className="block font-semibold">{protectionCards[index][1]}</span>
              {source.attemptId !== null && <a className="underline" target="_blank" rel="noreferrer"
                href={scorecardDetailHref(`${root}/${source.card}`, "output", source.attemptId)}>
                Attempt #{source.attemptId}
              </a>}
            </th>
            <td className="whitespace-nowrap">{currencyText(source.values.support, market, "N/A")}</td>
            <td className="whitespace-nowrap">{source.proposal?.support_date ?? "—"}</td>
            <td className="whitespace-nowrap">{currencyText(source.values.resistance, market, "N/A")}</td>
            <td className="whitespace-nowrap">{currencyText(source.values.atr14, market, "N/A")}</td>
            <td>
              <strong>{loading ? "Checking…" : source.status}</strong> · {source.reason}
              {source.status === "Applicable" && <ul>{protectionMetrics.filter(([key]) => source.exclusions[key]).map(([key, label]) =>
                <li key={key}>{label} excluded · {source.exclusions[key]}</li>)}</ul>}
              {source.proposal?.source_url?.startsWith("https://") && <a className="block underline" target="_blank" rel="noreferrer" href={source.proposal.source_url}>Chart source</a>}
            </td>
          </tr>)}</tbody>
          <tfoot><tr>
            <th scope="row">Average / coverage</th>
            <td className="whitespace-nowrap">{currencyText(projection.averages.support.display, market)}<br />{fraction(projection.averages.support.count)}</td>
            <td>—</td>
            <td className="whitespace-nowrap">{currencyText(projection.averages.resistance.display, market)}<br />{fraction(projection.averages.resistance.count)}</td>
            <td className="whitespace-nowrap">{currencyText(projection.averages.atr14.display, market)}<br />{fraction(projection.averages.atr14.count)}</td>
            <td>{loading ? "Checking…" : projection.status}</td>
          </tr></tfoot>
        </table>
      </div>
      <dl className="mt-3 space-y-2" aria-label="Average calculations">
        {protectionMetrics.map(([key, , label]) => {
          const item = projection.averages[key];
          return <div key={key}>
            <dt className="font-semibold">{label}</dt>
            <dd className="tabular-nums">{loading ? "Checking…" : item.count > 0 ?
              `(${item.terms.map(value => currencyText(value, market)).join(" + ")}) ÷ ${item.count} ≈ ${currencyText(item.display, market)}`
              : "Unavailable · 0/4 valid contributors"}</dd>
            {!loading && projection.sources.filter(source => source.exclusions[key]).map(source =>
              <dd key={source.card} className="text-xs">{protectionCards.find(([card]) => card === source.card)?.[1]} excluded · {source.exclusions[key]}</dd>)}
          </div>;
        })}
      </dl>
    </>}>
    {projection.sources.map(({ card, proposal, attemptId, reason }, index) => <section key={card} className="my-3">
      <h3 className="font-semibold">{protectionCards[index][1]}{attemptId != null ? ` · Attempt #${attemptId}` : ""}</h3>
      <p>{reason}{proposal?.confidence ? ` · ${proposal.confidence}` : ""}</p>
      {proposal && <>
        <p>Receipt identity {proposal.listing} · {proposal.identity ?? "unverified"}<br />
          Source cutoff {proposal.input_cutoff ?? "unavailable"}<br />
          Completed bar {proposal.decision_at ?? "unavailable"}<br />
          Received {proposal.received_at ?? "unavailable"}<br />
          Bar revision {proposal.bar_revision ?? "unavailable"}<br />
          Price basis {proposal.basis ?? "unavailable"}</p>
        <p>{proposal.setup} {proposal.structural_status} {proposal.invalidation}<br />
          {proposal.atr_method ?? "ATR evidence unavailable"}{proposal.bar_count ? ` · ${proposal.bar_count} completed sessions` : ""}<br />
          {proposal.confirmation}</p>
        {[...new Set([proposal.source_url, ...(proposal.history_sources ?? []), ...(proposal.action_sources ?? [])])]
          .filter(url => url?.startsWith("https://")).map((url, sourceIndex) => <a key={url} href={url} target="_blank" rel="noreferrer" className="mr-3 underline">Source {sourceIndex + 1}</a>)}
      </>}
    </section>)}
  </BasketMetricPopup>;
}

export function useTechnicalProtectionColumns({ enabled, market, pin, surface, exitState, portal, tableBodyId }: {
  enabled: boolean; market: ProtectionMarket; pin: ProtectionPin | null; surface: "basket" | "final";
  exitState?: ReturnType<typeof useExitCoverage>; portal?: RefObject<HTMLElement | null>; tableBodyId?: string;
}) {
  const generatedId = useId();
  const bodyId = tableBodyId ?? generatedId;
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const key = `credx:technical-protection:${owner?.id}:${market}:${surface}`;
  const [local, setLocal] = useState<{ key: string; expanded: boolean } | null>(null);
  const persisted = useSyncExternalStore(subscribePreference, () => !!owner && readPreference(key), () => false);
  const expanded = enabled && (local?.key === key ? local.expanded : persisted);
  const finalExitState = useExitCoverage(market, expanded && surface === "final");
  const currentExitState = surface === "final" ? finalExitState : exitState;
  const broker = market === "india" ? "india" : "indmoney_us";
  const api = useMemo(() => scorecardApi(workflowOwnedApi(apiService, owner), broker), [owner, broker]);
  const scope = JSON.stringify([owner?.id, owner?.generation, market, pin?.sequence, pin?.revisionId, pin?.finalId,
    ...protectionCards.map(([card]) => pin?.attempts[card])]);
  const [saved, setSaved] = useState<{ scope: string; evidence: ProtectionEvidence } | null>(null);
  const [selected, setSelected] = useState<{ scope: string; row: ProtectionListing; metric: ProtectionMetric; opener: HTMLElement } | null>(null);
  const selection = expanded && selected?.scope === scope ? selected : null;
  const current = saved?.scope === scope ? saved.evidence : null;
  const loading = !!(owner && pin && !current);
  const evidence = current ?? protectionEvidenceUnavailable(pin, loading ? "Loading saved scorecard output."
    : pin ? "Authentication is required to read saved evidence." : "No immutable rule-based final or preview is available.");
  useEffect(() => {
    if (!expanded || !pin || !owner) return;
    const controller = new AbortController();
    void readTechnicalProtection(api, market, pin, controller.signal).catch(() =>
      protectionEvidenceUnavailable(pin, "The immutable scoring input revision could not be read.")
    ).then(result => {
      if (!controller.signal.aborted) setSaved({ scope, evidence: result });
    });
    return () => controller.abort();
  }, [api, expanded, market, owner, pin, scope]);

  const Icon = expanded ? ChevronDown : ChevronRight;
  const columns = enabled ? [{
    id: group, label: <button type="button" aria-expanded={expanded} aria-controls={bodyId} aria-label={group}
      title={expanded ? "Hide Technical Protection columns" : "Show Technical Protection columns"}
      className="inline-flex min-h-8 items-center gap-1.5 rounded-md border border-blue-200 bg-blue-50 px-2 text-xs font-semibold normal-case text-blue-800 hover:bg-blue-100 focus-visible:ring-2 focus-visible:ring-blue-500"
      onClick={() => {
        setLocal({ key, expanded: !expanded });
        if (owner) writePreference(key, !expanded);
        if (expanded) setSelected(null);
      }}><Icon size={15} aria-hidden="true" />{group}</button>,
  }, ...(expanded ? [
    ...protectionMetrics.map(([, label]) => ({ id: label, label })),
    { id: coverage, label: "Coverage" }, { id: status, label: "Protection status" },
  ] : [])] : [];

  function cells(row: ProtectionListing): ProtectionCell[] {
    if (!enabled) return [];
    if (!expanded) return [{ content: null }];
    const projection = projectTechnicalProtection(evidence, market, row);
    const counts = protectionMetrics.map(([metric]) => projection.averages[metric].count);
    const coverageText = counts.every(count => count === counts[0]) ? fraction(counts[0])
      : `S ${fraction(counts[0])} · R ${fraction(counts[1])} · ATR ${fraction(counts[2])}`;
    const exactIdentity = protectionIdentity(market, row);
    const active = exactIdentity && currentExitState?.data?.capture_valid && currentExitState.data.market === market
      ? currentExitState.data.rows.find(item => item.listing === row.listing && item.identity === exactIdentity)
      : undefined;
    const activePrice = active?.active_level != null && Number.isFinite(active.active_level) && active.active_level > 0
      ? new Intl.NumberFormat(market === "india" ? "en-IN" : "en-US", {
        style: "currency", currency: protectionCurrency(market), maximumFractionDigits: 4,
      }).format(active.active_level)
      : null;
    return [
      { content: null },
      ...protectionMetrics.map(([metric, label]) => ({
        content: <button type="button" aria-haspopup="dialog" aria-label={`${label} calculation for ${row.listing}`}
          className="min-h-8 whitespace-nowrap rounded px-1.5 text-blue-800 underline decoration-blue-400 underline-offset-2 hover:bg-blue-50 focus-visible:ring-2 focus-visible:ring-blue-500 dark:text-blue-300"
          onClick={event => setSelected({ scope, row, metric, opener: event.currentTarget })}>
          {loading ? "Checking…" : currencyText(projection.averages[metric].display, market)}
        </button>,
        sortValue: projection.averages[metric].sortValue ?? "",
      })),
      {
        content: loading ? "Checking…" : <>{coverageText}<span className="block text-xs text-slate-600">{projection.status}</span></>,
        sortValue: loading ? "" : counts.reduce((sum, count) => sum + count, 0),
      },
      {
        content: <div className="min-w-32 text-xs">
          {activePrice ? <a href={exitScansHref(market)} className="font-semibold underline">Active level {activePrice}</a> : "Active level unavailable"}
          {active && <span className="block">{active.technical_status}</span>}
          <span className="block text-slate-600">{loading ? "Checking saved shadow evidence…"
            : counts.some(count => count > 0) ? evidence.recovery ? "Recovered shadow research" : "Shadow research" : "Shadow reference unavailable"}</span>
        </div>,
        sortValue: activePrice && active?.active_level != null ? active.active_level : "",
      },
    ];
  }

  const popup = selection && <ProtectionBreakdown projection={projectTechnicalProtection(evidence, market, selection.row)}
    evidence={evidence} market={market} pin={pin} listing={selection.row} metric={selection.metric} loading={loading}
    opener={selection.opener} portal={portal?.current} onClose={() => setSelected(null)} />;
  return {
    bodyId, columns, cells, popup, popupOpen: !!selection, expanded,
    headers: columns.map(({ id, label }) => <th key={id} data-column-label={id} className={detailClass}>{label}</th>),
    tableCells: (row: ProtectionListing) => cells(row).map(({ content, sortValue }, index) =>
      <td key={columns[index].id} aria-hidden={content === null || undefined} data-sort-value={sortValue} className={detailClass}>{content}</td>),
  };
}
