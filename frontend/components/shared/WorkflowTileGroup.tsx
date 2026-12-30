"use client";

import { useContext, useId, useLayoutEffect, useRef, type ReactNode } from "react";
import { TileRunSelection } from "./TileRunSelection";

export function WorkflowTileGroup({ title, ids = [], headingStatus, children }: {
  title: string; ids?: string[]; headingStatus?: ReactNode; children: ReactNode;
}) {
  const headingId = useId();
  const selection = useContext(TileRunSelection);
  const checkbox = useRef<HTMLInputElement>(null);
  const count = selection ? ids.filter(selection.checked).length : 0;
  const checked = ids.length > 0 && count === ids.length;
  const mixed = count > 0 && !checked;
  useLayoutEffect(() => {
    if (checkbox.current) checkbox.current.indeterminate = mixed;
  }, [mixed]);
  return <section aria-labelledby={headingId} className="mb-3 min-w-0 rounded-lg border border-slate-200 bg-slate-50/60 p-2 [&>*:last-child]:mb-0">
    <h4 className="mb-2 flex items-center gap-2 text-xs font-semibold text-slate-700">
      {selection?.select && <input ref={checkbox} type="checkbox" aria-label={"Include all " + title + " in next run"}
        checked={checked} aria-checked={mixed ? "mixed" : checked} disabled={selection.disabled || ids.length === 0}
        onChange={() => selection.select?.(ids, !checked)} className="size-4 shrink-0 accent-indigo-700"/>}
      <span id={headingId}>{title}</span>
      {headingStatus}
    </h4>
    {children}
  </section>;
}
