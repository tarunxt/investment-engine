"use client";

import { useId, useState, type ComponentProps, type ReactNode } from "react";
import { WorkflowTileHeader } from "./WorkflowTileMenu";

export function WorkflowDetailTile({ className, summary, details, children, initiallyExpanded = false, ...header }: Omit<
  ComponentProps<typeof WorkflowTileHeader>, "disclosure"
> & {
  className: string;
  summary?: ReactNode;
  details: ReactNode;
  children?: ReactNode;
  initiallyExpanded?: boolean;
}) {
  const id = useId();
  const [expanded, setExpanded] = useState(initiallyExpanded);
  return <article className={className}>
    <WorkflowTileHeader {...header} disclosure={{ expanded, controls: id, onToggle: () => setExpanded(value => !value) }}/>
    {summary}
    <div id={id} hidden={!expanded}>{expanded && details}</div>
    {children}
  </article>;
}
