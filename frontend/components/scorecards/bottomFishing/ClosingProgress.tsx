import {TradingViewSymbolLink} from "@/components/shared/TradingViewSymbolLink";
import {date, num, type ClosingStatus} from "./model";

export function ClosingProgress({report, compact=false}:{report:ClosingStatus; compact?:boolean}) {
  const {edition, last_verified: previous, query_coverage: query, discovery_coverage: discovery} = report;
  const timing = report.publication_service_level;
  if (!edition && !previous && !report.external_matches_only) return null;
  const label = edition?.ready ? "Verified closing edition"
    : edition?.replaying ? "Rechecking corrected exchange data" : "Closing evidence pending";

  return <div className="mt-2 space-y-1 text-xs text-slate-700">
    {edition && <>
      <p className={edition.ready ? "font-semibold text-emerald-800" : "font-semibold text-amber-800"}>
        {label} · {edition.id}
      </p>
      {query && <p>{num(query.accounted)} of {num(query.universe)} listings accounted for · {num(query.unresolved)} unresolved</p>}
      {discovery && <p>{num(discovery.qualified)} discovery-qualified · {num(discovery.unresolved)} unresolved</p>}
      {!compact && timing?.phase === "collecting" && <p>Verification target {date(timing.target_at)} IST</p>}
      {timing?.phase === "retrying" && <p>Verification target passed · Recovery in progress</p>}
      {timing?.phase === "deadline_missed" && <p className="font-medium text-amber-800">Closing verification overdue</p>}
      {!compact && edition.ready && timing?.first_verified_at && <p>First verified {date(timing.first_verified_at)} IST</p>}
      {!edition.ready && edition.next_retry_at && <p>Next retry {date(edition.next_retry_at)} IST</p>}
    </>}
    {report.external_matches_only && <p className="font-semibold text-amber-800">External matches · Review only</p>}
    {previous && <>
      <p>Last verified {previous.market_as_of.slice(0,10)} · {num(previous.qualified)} qualified · Review only</p>
      {!compact && previous.rows?.length ? <details>
        <summary className="cursor-pointer font-medium">View the last verified matches</summary>
        <ul className="mt-1 max-h-48 list-disc space-y-1 overflow-auto pl-4">
          {previous.rows.map(row=><li key={row.exchange+":"+row.symbol}>
            <TradingViewSymbolLink symbol={row.exchange+":"+row.symbol}/> {row.name} {row.qualified ? "· Qualified" : ""}
          </li>)}
        </ul>
      </details> : null}
    </>}
  </div>;
}
