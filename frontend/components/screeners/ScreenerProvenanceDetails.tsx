import Link from "next/link";
import type { ScreenerProvenance } from "@/lib/independentScorecards";
import { csvDate } from "./csvScreener";

const tiers = {
  strict: "Strict",
  relaxed: "Relaxed",
  not_applicable: "Tier not applicable",
  unavailable: "Tier unavailable",
};

export function ScreenerProvenanceDetails({ items, assignedSetup }: {
  items?: readonly ScreenerProvenance[];
  assignedSetup?: string | null;
}) {
  if (!items?.length && !assignedSetup) return null;
  return <details className="mt-1 space-y-1 text-xs">
    <summary className="cursor-pointer whitespace-nowrap text-indigo-700">Discovery sources</summary>
    {assignedSetup && <p className="text-slate-700">Assigned setup · {assignedSetup}</p>}
    {items?.length ? <ul className="space-y-2">
      {items.map(item => {
        const india = /^(NSE|BSE):/.test(item.listing);
        const timestamp = item.data_as_of && Number.isFinite(Date.parse(item.data_as_of))
          ? csvDate(item.data_as_of, india ? "Asia/Kolkata" : "America/New_York") + (india ? " IST" : " ET")
          : "Data time unavailable";
        return <li key={item.scan + "/" + item.capture_id + "/" + item.listing}>
          <div className="font-medium">{item.label} · {tiers[item.match_tier]}</div>
          <div>{item.listing} · {item.source ?? "Source unavailable"} · {timestamp}</div>
          {item.href
            ? <Link href={item.href} target="_blank" rel="noreferrer" prefetch={false}
                className="text-indigo-700 underline">Open capture #{item.capture_id}</Link>
            : <span>Capture #{item.capture_id}</span>}
        </li>;
      })}
    </ul> : <p>Source unavailable for this basket row.</p>}
  </details>;
}
