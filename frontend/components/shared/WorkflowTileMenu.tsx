"use client";

import {TileRunCheckbox} from "./TileRunSelection";
import Link from "next/link";
import { useRef, type ReactNode } from "react";
import { Menu } from "lucide-react";
import { DropdownMenu } from "radix-ui";

export type StageDestination = { onSelect: () => void } | { href: string };
export type TileAction = StageDestination & { label: string };

export function stageMenuActions(actions: TileAction[], openStage: StageDestination | undefined): TileAction[] {
  return openStage ? [...actions, { label: "Open stage", ...openStage }] : actions;
}

// A stage supplies its destination once, for both the heading and its menu item.
export function WorkflowTileHeader({ tileId, title, status, openStage, actions, children }: {
  tileId?: string;
  title: string;
  status?: ReactNode;
  openStage: StageDestination | undefined;
  actions: TileAction[];
  children?: ReactNode;
}) {
  const label = <>{title}{status}</>;
  const titleClass = "cursor-pointer rounded-sm text-left underline-offset-4 hover:underline focus-visible:ring-2 focus-visible:ring-indigo-600";
  let heading = label;
  if (openStage) {
    heading = "href" in openStage
      ? <Link href={openStage.href} className={titleClass}>{label}</Link>
      : <button type="button" onClick={openStage.onSelect} className={titleClass}>{label}</button>;
  }
  return <div className="flex items-start justify-between gap-2">
    <div className="flex min-w-0 items-center">{tileId && <TileRunCheckbox id={tileId} title={title}/>}<h4 className="min-w-0 font-semibold">{heading}</h4></div>
    <div className="flex shrink-0 items-center">
      {children}
      <WorkflowTileMenu title={title} actions={stageMenuActions(actions, openStage)} />
    </div>
  </div>;
}

export function WorkflowTileMenu({ title, actions }: { title: string; actions: TileAction[] }) {
  const trigger = useRef<HTMLButtonElement>(null);
  const selected = useRef(false);
  const itemClass = "flex min-h-9 cursor-pointer items-center rounded-md px-3 text-sm font-medium text-slate-800 outline-none data-[highlighted]:bg-indigo-50 data-[highlighted]:text-indigo-800";
  return <DropdownMenu.Root modal={false} onOpenChange={open => { if (open) selected.current = false; }}>
    <DropdownMenu.Trigger asChild>
      <button ref={trigger} type="button" aria-label={`${title} actions`} className="-my-1 inline-flex size-9 shrink-0 items-center justify-center rounded-lg text-slate-700 hover:bg-white/80 focus-visible:ring-2 focus-visible:ring-indigo-600">
        <Menu aria-hidden="true" className="size-5" />
      </button>
    </DropdownMenu.Trigger>
    <DropdownMenu.Portal><DropdownMenu.Content align="end" sideOffset={4} collisionPadding={8}
      aria-label={`${title} actions`} className="z-50 grid max-h-[var(--radix-dropdown-menu-content-available-height)] min-w-40 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg"
      onCloseAutoFocus={event => { if (selected.current) event.preventDefault(); }}>
      {actions.map(action => "href" in action ? <DropdownMenu.Item key={action.label} asChild>
        <Link href={action.href} className={itemClass}>{action.label}</Link>
      </DropdownMenu.Item> : <DropdownMenu.Item key={action.label} className={itemClass} onSelect={() => {
        selected.current = true;
        trigger.current?.focus();
        action.onSelect();
      }}>{action.label}</DropdownMenu.Item>)}
    </DropdownMenu.Content></DropdownMenu.Portal>
  </DropdownMenu.Root>;
}
