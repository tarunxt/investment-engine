import type { ProtectiveShadowProposal } from "@/lib/independentScorecards";

export function ProtectiveShadow({rows, compact = false}: {rows: ProtectiveShadowProposal[]; compact?: boolean}) {
  return <details className="rounded-lg border border-slate-200 p-3 text-sm">
    <summary className="cursor-pointer font-semibold">Technical protection · {rows.filter(row => row.status === "Shadow support").length}/{rows.length} shadow supports</summary>
    <p className="text-xs text-amber-800">Shadow only. Research scenarios are not calibrated stops, active exit levels or order recommendations.</p>
    <div className="overflow-x-auto"><table className="w-full min-w-[36rem] text-left text-xs">
      <thead><tr>{["Listing / setup", "Status", "Support / bar", "Resistance", "ATR(14)", "Evidence"].map(label=><th className="p-2" key={label}>{label}</th>)}</tr></thead>
      <tbody>{rows.map(row=><tr className="border-t border-slate-200 align-top" key={row.listing+":"+row.card}>
        <td className="p-2">{compact ? row.card : row.listing}<p>{row.holding_status} · {row.setup ?? row.applicability}</p></td>
        <td className="p-2">{row.status}<p>{row.structural_status}</p></td>
        <td className="p-2">{row.support ?? "Unavailable"}<p>{row.support_date ?? "—"}</p></td>
        <td className="p-2">{row.resistance ?? "Unavailable"}</td><td className="p-2">{row.atr14 != null ? Number(row.atr14).toFixed(4) : "Unavailable"}</td>
        <td className="p-2"><details><summary>{row.reason}</summary>
          <p>{row.confidence} · {row.confirmation}</p><p>{row.invalidation}</p>
          {row.research_baseline && <p>{row.research_baseline}</p>}
          {row.research && <div className="mt-2 space-y-1">
            <p className="font-semibold">Research: {row.research.status}</p>
            <p>{row.research.formula}</p>
            <p>Tick {row.research.tick ?? "Unverified"} · {row.research.tick_observed_at ?? "No verified observation"} {row.research.tick_source?.startsWith("https://") && <a href={row.research.tick_source} target="_blank" rel="noreferrer" className="underline">Tick source</a>}</p>
            {row.research.scenarios.map(s=><p key={s.k}>k={s.k} · unrounded {s.unrounded ?? "Unavailable"} · rounded shadow {s.rounded_shadow ?? "Unavailable"} · buffer {s.buffer ?? "Unavailable"} · {s.validation}</p>)}
            <p className="text-amber-800">{row.research.blocker}</p>
          </div>}
          <p>Input cutoff {row.input_cutoff ?? "Unavailable"} · Completed bar {row.decision_at ?? "Unavailable"} · Received {row.received_at ?? "Unavailable"}</p>
          {row.observation_cutoff && <p>Research observation boundary {row.observation_cutoff}</p>}
          {row.history_diagnostic && <p>Archive {row.history_diagnostic.raw_count ?? 0} bars · contiguous {row.history_diagnostic.contiguous_count ?? 0} · accepted {row.history_diagnostic.accepted_count ?? 0}. {row.history_diagnostic.reason} {row.history_diagnostic.missing_sessions?.length ? `Missing sessions: ${row.history_diagnostic.missing_sessions.join(", ")}` : ""}</p>}
          <p className="break-all">Archive revision {row.bar_revision ?? "Unavailable"}</p>
          {row.source_url?.startsWith("https://") && <a href={row.source_url} target="_blank" rel="noreferrer" className="underline">Source</a>}
        </details></td>
      </tr>)}</tbody>
    </table></div>
  </details>;
}
