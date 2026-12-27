import { nativeThreatCoverageChecklist, type ChecklistEvidence } from "../../lib/nativeThreatCoverageChecklist";

type Market = "india" | "us";

export function ThreatCoverageChecklist({market, row}: {market?: Market; row: ChecklistEvidence}) {
  const checks = nativeThreatCoverageChecklist(market, row);
  return <details className="text-xs"><summary className="cursor-pointer underline">Evidence qualification checklist</summary>
    <p className="my-1">Saved verdict: {row.quality ?? "Not recorded"}. Individual checks are diagnostic only; they do not establish a qualified score or absence of risk.</p>
    <dl className="my-2 space-y-2">{checks.map(check => <div key={check.label} className="border-l border-slate-200 pl-2"><dt className="font-medium">{check.label} · {check.state}</dt><dd>{check.detail}</dd></div>)}</dl>
  </details>;
}

