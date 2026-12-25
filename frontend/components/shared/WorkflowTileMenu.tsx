"use client";

import {TileRunCheckbox} from "./TileRunSelection";
import { StageOpenLink } from "./WorkflowStageNavigation";
import { stageRunHref, stageSectionHref, stageSectionLabels, stageSections, type StageNavigation } from "@/lib/workflowStageNavigation";
import { useRef, type ReactNode } from "react";
import { CircleMinus, Maximize2, Menu, Minimize2 } from "lucide-react";
import { DropdownMenu } from "radix-ui";

export type StageDestination = { onSelect: () => void } |
  { href: string; navigation?: StageNavigation; documentNavigation?: boolean };
export type TileAction = StageDestination & { label: string; danger?: boolean; disabled?: boolean };
export type TileRemoval = { onSelect: () => void; disabled?: boolean };
type TileDisclosure = { expanded: boolean; controls: string; onToggle: () => void };
const iconButton = "-my-1 inline-flex size-8 shrink-0 items-center justify-center rounded-lg hover:bg-white/80 focus-visible:ring-2 focus-visible:ring-indigo-600 disabled:cursor-not-allowed disabled:opacity-50";

export function stageMenuActions(actions: TileAction[], openStage: StageDestination | undefined): TileAction[] {
  return openStage ? [...actions, { label: "Open stage", ...openStage }] : actions;
}

// A stage supplies its destination once, for both the heading and its menu item.
export function WorkflowTileHeader({ tileId, title, status, openStage, actions = [], disclosure, remove, navigation }: {
  tileId?: string;
  title: string;
  status?: ReactNode;
  openStage?: StageDestination;
  actions?: TileAction[];
  navigation?: StageNavigation;
  disclosure?: TileDisclosure;
  remove?: TileRemoval;
}) {
  const label = <>{title}{status}</>;
  const titleClass = "cursor-pointer rounded-sm text-left underline-offset-4 hover:underline focus-visible:ring-2 focus-visible:ring-indigo-600";
  let heading = label;
  const destination: StageDestination | undefined = navigation
    ? { href: stageSectionHref(navigation, "output"), navigation } : openStage;
  const sections = navigation ? stageSections[navigation.kind] : [];
  const sectionLabels = new Set<string>([...sections.map(section => stageSectionLabels[section]), "Saved output", "Duration"]);
  const menu: TileAction[] = navigation ? [
    { label: "Open Stage", href: stageSectionHref(navigation, "output"), navigation },
    ...sections.map(section => ({
      label: stageSectionLabels[section], href: stageSectionHref(navigation, section),
    })),
    ...actions.filter(action => !sectionLabels.has(action.label)),
    { label: "Run This Stage", href: stageRunHref(navigation) },
  ] : stageMenuActions(actions, openStage);
  if (destination && "href" in destination) {
    heading = destination.documentNavigation
      ? <a href={destination.href} className={titleClass}>{label}</a>
      : <StageOpenLink href={destination.href} navigation={destination.navigation} className={titleClass}>{label}</StageOpenLink>;
  } else if (destination) {
    heading = <button type="button" onClick={destination.onSelect} className={titleClass}>{label}</button>;
  }
  if (remove && !navigation) menu.push({ label: "Remove", danger: true, ...remove });
  const toggleLabel = disclosure && `${disclosure.expanded ? "Collapse" : "Expand"} ${title} details`;
  const DisclosureIcon = disclosure?.expanded ? Minimize2 : Maximize2;
  const removeLabel = `Remove ${title} from strategy`;
  return <div className="flex items-start justify-between gap-2">
    <div className="flex min-w-0 items-center">{tileId && <TileRunCheckbox id={tileId} title={title}/>}<h4 className="min-w-0 font-semibold">{heading}</h4></div>
    <div className="flex shrink-0 items-center">
      {disclosure && <button type="button" className={iconButton + " text-slate-700"} aria-label={toggleLabel} title={toggleLabel}
        aria-expanded={disclosure.expanded} aria-controls={disclosure.controls} onClick={disclosure.onToggle}>
        <DisclosureIcon aria-hidden="true" className="size-4"/>
      </button>}
      {menu.length > 0 && <WorkflowTileMenu title={title} actions={menu} />}
      {remove && <button type="button" className={iconButton + " text-red-600 hover:bg-red-50"} disabled={remove.disabled}
        title={removeLabel} aria-label={removeLabel} onClick={remove.onSelect}><CircleMinus aria-hidden="true" size={18}/></button>}
    </div>
  </div>;
}

export function WorkflowTileMenu({ title, actions }: { title: string; actions: TileAction[] }) {
  const trigger = useRef<HTMLButtonElement>(null);
  const selected = useRef(false);
  const itemClass = "flex min-h-9 cursor-pointer items-center rounded-md px-3 text-sm font-medium outline-none data-[disabled]:opacity-50";
  const usual = " text-slate-800 data-[highlighted]:bg-indigo-50 data-[highlighted]:text-indigo-800";
  return <DropdownMenu.Root modal={false} onOpenChange={open => { if (open) selected.current = false; }}>
    <DropdownMenu.Trigger asChild>
      <button ref={trigger} type="button" aria-label={`${title} actions`} className={iconButton + " text-slate-700"}>
        <Menu aria-hidden="true" className="size-5" />
      </button>
    </DropdownMenu.Trigger>
    <DropdownMenu.Portal><DropdownMenu.Content align="end" sideOffset={4} collisionPadding={8}
      aria-label={`${title} actions`} className="z-50 grid max-h-[var(--radix-dropdown-menu-content-available-height)] min-w-40 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg"
      onCloseAutoFocus={event => { if (selected.current) event.preventDefault(); }}>
      {actions.map(action => "href" in action ? <DropdownMenu.Item key={action.label} asChild>
        {action.documentNavigation
          ? <a href={action.href} className={itemClass + usual}>{action.label}</a>
          : <StageOpenLink href={action.href} navigation={action.navigation} className={itemClass + usual}>{action.label}</StageOpenLink>}
      </DropdownMenu.Item> : <DropdownMenu.Item key={action.label} disabled={action.disabled}
        className={itemClass + (action.danger ? " text-red-700 data-[highlighted]:bg-red-50" : usual)} onSelect={() => {
        selected.current = true;
        trigger.current?.focus();
        action.onSelect();
      }}>{action.label}</DropdownMenu.Item>)}
    </DropdownMenu.Content></DropdownMenu.Portal>
  </DropdownMenu.Root>;
}
