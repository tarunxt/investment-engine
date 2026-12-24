import type { ProtectiveShadowProposal } from "@/lib/independentScorecards";

export function ProtectiveShadow({rows, compact = false}: {rows: ProtectiveShadowProposal[]; compact?: boolean}) {
  return <details className="rounded-lg border border-slate-200 p-3 text-sm">
    <summary className="cursor-pointer font-semibold">Technical protection · {rows.filter(row => row.status === "Shadow support").length}/{rows.length} shadow supports</summary>
    <p className="text-xs text-amber-800">Shadow only. No calibrated stop, buffer, active exit level or order recommendation.</p>
    <div className="overflow-x-auto"><table className="w-full min-w-[36rem] text-left text-xs">
      <thead><tr>{["Listing / setup", "Status", "Support / bar", "Resistance", "ATR(14)", "Evidence"].map(label=><th className="p-2" key={label}>{label}</th>)}</tr></thead>
      <tbody>{rows.map(row=><tr className="border-t border-slate-200 align-top" key={row.listing+":"+row.card}>
        <td className="p-2">{compact ? row.card : row.listing}<p>{row.holding_status} · {row.setup ?? row.applicability}</p></td>
        <td className="p-2">{row.status}<p>{row.structural_status}</p></td>
        <td className="p-2">{row.support ?? "Unavailable"}<p>{row.support_date ?? "—"}</p></td>
        <td className="p-2">{row.resistance ?? "Unavailable"}</td><td className="p-2">{row.atr14 != null ? Number(row.atr14).toFixed(4) : "Unavailable"}</td>
        <td className="p-2"><details><summary>{row.reason}</summary>
          <p>{row.confidence} · {row.confirmation}</p><p>{row.invalidation}</p>
          <p>Input cutoff {row.input_cutoff ?? "Unavailable"} · Completed bar {row.decision_at ?? "Unavailable"} · Received {row.received_at ?? "Unavailable"}</p>
          <p className="break-all">Archive revision {row.bar_revision ?? "Unavailable"}</p>
          {row.source_url?.startsWith("https://") && <a href={row.source_url} target="_blank" rel="noreferrer" className="underline">Source</a>}
        </details></td>
      </tr>)}</tbody>
    </table></div>
  </details>;
}
