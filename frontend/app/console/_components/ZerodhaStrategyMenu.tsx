"use client";

import { Check, ChevronDown, Plus } from "lucide-react";
import { DropdownMenu } from "radix-ui";
import { newStrategyName, type StrategyTemplate } from "./zerodhaStrategyPreferences";

export function PortfolioStrategyMenu({ builtIns, hidden, templates, saving, refresh, setVisible, onAdd }: {
  builtIns: readonly { id: string; label: string }[];
  hidden: string[];
  templates: StrategyTemplate[];
  saving: boolean;
  refresh: () => void;
  setVisible: (id: string, visible: boolean) => void;
  onAdd: () => void;
}) {
  const entries = [...builtIns, ...templates.map(({ id }) => ({ id, label: newStrategyName }))];
  const button = "inline-flex h-9 items-center gap-1.5 px-2.5 text-sm font-medium hover:bg-indigo-100 focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-indigo-600";
  return <div className="ml-auto flex shrink-0 items-center pl-2">
    <div className="flex rounded-lg border border-indigo-200 bg-indigo-50 text-indigo-900">
      <DropdownMenu.Root modal={false} onOpenChange={open => { if (open) refresh(); }}>
        <DropdownMenu.Trigger className={`${button} rounded-l-lg`}>
          Strategies <ChevronDown aria-hidden="true" className="size-3.5" />
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content align="end" sideOffset={6} collisionPadding={8} aria-label="Strategy visibility"
            className="z-50 grid max-h-[var(--radix-dropdown-menu-content-available-height)] min-w-56 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg">
            {entries.map(({ id, label }) => <DropdownMenu.CheckboxItem key={id} checked={!hidden.includes(id)} disabled={saving}
              onCheckedChange={checked => setVisible(id, checked)} onSelect={event => event.preventDefault()}
              className="flex min-h-10 cursor-pointer items-center gap-2 rounded-md px-2.5 text-sm text-slate-800 outline-none data-[highlighted]:bg-indigo-50">
              <span aria-hidden="true" className="grid size-4 shrink-0 place-items-center rounded border border-slate-400 text-white data-[checked=true]:border-indigo-700 data-[checked=true]:bg-indigo-700" data-checked={!hidden.includes(id)}>
                <DropdownMenu.ItemIndicator><Check className="size-3" /></DropdownMenu.ItemIndicator>
              </span>
              {label}
            </DropdownMenu.CheckboxItem>)}
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      <button type="button" aria-label="Add strategy" title="Add strategy" onClick={onAdd} disabled={saving} className={`${button} rounded-r-lg border-l border-indigo-200`}>
        <Plus aria-hidden="true" className="size-4" />
      </button>
    </div>
  </div>;
}
