import { useId, type ReactNode } from "react";

export function WorkflowTileGroup({ title, children }: { title: string; children: ReactNode }) {
  const headingId = useId();
  return <section aria-labelledby={headingId} className="mb-3 min-w-0 rounded-lg border border-slate-200 bg-slate-50/60 p-2 [&>*:last-child]:mb-0">
    <h4 id={headingId} className="mb-2 text-xs font-semibold text-slate-700">{title}</h4>
    {children}
  </section>;
}
