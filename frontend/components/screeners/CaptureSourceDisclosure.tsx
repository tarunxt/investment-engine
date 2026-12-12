import Link from "next/link";
import { csvDate } from "./csvScreener";

export function CaptureSourceDisclosure({ id, source, at, market, href }: {
  id: number; source?: string | null; at?: string | null; market: "india" | "us"; href: string;
}) {
  const timezone = market === "us" ? "America/New_York" : "Asia/Kolkata";
  const recorded = at && Number.isFinite(Date.parse(at)) ? csvDate(at, timezone) : null;
  return <details className="rounded-lg border border-slate-200 bg-white p-3 text-sm">
    <summary className="cursor-pointer font-medium text-indigo-700">Open capture #{id}</summary>
    <p className="mt-2">
      {source ?? "Source unavailable"} · {recorded ? recorded + (market === "us" ? " ET" : " IST") : "Data time unavailable"}
      {market === "india" && " · Match tier not applicable"}
    </p>
    <Link href={href} prefetch={false} className="mt-1 inline-block text-indigo-700 underline">Link to saved results</Link>
  </details>;
}
