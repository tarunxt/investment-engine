"use client";

import { Children, Fragment, cloneElement, isValidElement, useState, type ComponentProps, type ReactElement, type ReactNode } from "react";
import { compareSortableValues, toggleSortState, type SortState } from "@/lib/tableSorting";

type Cell = ReactElement<{node?: {tagName?: string}; children?: ReactNode; symbol?: string; value?: string | number; "data-sort-value"?: string | number; "data-basket-column"?: string; colSpan?: number; rowSpan?: number; scope?: string; "aria-sort"?: string}>;

function element(node: ReactNode): node is Cell {
  return isValidElement(node);
}

function tag(node: Cell) {
  return node.props.node?.tagName ?? node.type;
}

function childrenOf(node: Cell) {
  return Children.toArray(node.props.children).filter(child => typeof child !== "string" || child.trim() !== "");
}

function interactive(node: ReactNode): boolean {
  if (!element(node)) return false;
  const name = tag(node);
  return (typeof name !== "string" && name !== Fragment) || ["button", "input", "select", "a", "summary"].includes(String(name)) ||
    childrenOf(node).some(interactive);
}

function textOf(node: ReactNode): string {
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (typeof node === "number" || typeof node === "string") return String(node);
  if (!element(node)) return "";
  return String(node.props["data-sort-value"] ?? node.props.value ?? node.props.symbol ?? textOf(node.props.children));
}

function sortValue(value: string) {
  const text = value.trim();
  if (/^(?:|—|–|-|n\/a|unavailable|unknown|excluded|not available)$/i.test(text)) return null;
  const normalized = text.replace(/[₹$,%\s]/g, "").replace(/^−/, "-");
  return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(normalized) ? Number(normalized) : text;
}

function firstRow(node: ReactNode): Cell | null {
  if (!element(node)) return null;
  if (tag(node) === "tr") return node;
  if (node.type === Fragment) return Children.toArray(node.props.children).map(firstRow).find(Boolean) ?? null;
  return null;
}

function sortedRows(rows: ReactNode[], index: number, direction: NonNullable<SortState<string>>["direction"]) {
  return rows.map(node => {
    const cell = childrenOf(firstRow(node)!)[index];
    const explicit = element(cell) ? cell.props["data-sort-value"] : undefined;
    const value = typeof explicit === "number" && Number.isFinite(explicit) ? explicit : sortValue(textOf(cell));
    return { node, value };
  }).sort((a, b) => compareSortableValues(a.value, b.value,
    typeof a.value === "number" && typeof b.value === "number" ? "number" : "text", direction)).map(row => row.node);
}

function sortGroupedRows(rows: ReactNode[], index: number, direction: NonNullable<SortState<string>>["direction"]) {
  return rows.map(group => {
    if (!element(group) || group.type !== Fragment) return group;
    const [heading, ...members] = childrenOf(group);
    const header = element(heading) && tag(heading) === "tr" ? childrenOf(heading)[0] : null;
    if (!element(header) || !header.props.colSpan || !members.every(member => firstRow(member))) return group;
    return cloneElement(group, {}, [heading, ...sortedRows(members, index, direction)]);
  });
}

// Reorder React rows, keeping each row's controls, links and expansion together.
export function SortableDataTable({children, sortState, onSortChange, headerLeadingControls, groupedSortColumns, ...props}: ComponentProps<"table"> & {
  sortState?: SortState<string>;
  onSortChange?: (next: SortState<string>) => void;
  headerLeadingControls?: Record<string, ReactNode>;
  groupedSortColumns?: readonly string[];
}) {
  const [localSort, setSort] = useState<SortState<string>>(null);
  const sort = sortState === undefined ? localSort : sortState;
  const changeSort = (column: string) => { const next = toggleSortState(sort,column); setSort(next); onSortChange?.(next); };
  const parts = Children.toArray(children);
  const head = parts.find(part => element(part) && tag(part) === "thead");
  const headerRows = element(head) ? childrenOf(head) : [];
  const header = headerRows.length === 1 ? firstRow(headerRows[0]) : null;
  const columns = header ? childrenOf(header) : [];
  const bodies = parts.filter(part => element(part) && tag(part) === "tbody").filter(element);
  const supported = header && columns.length && bodies.length && columns.every(col => element(col) && tag(col) === "th" && !col.props.colSpan && !col.props["aria-sort"]) &&
    bodies.every(body => childrenOf(body).every(node => firstRow(node)));
  if (!supported || !element(head)) return <table {...props}>{children}</table>;
  const id = (col: ReactNode, index: number) => element(col) ? col.props["data-basket-column"] ?? String(index) : String(index);
  const sortIndex = columns.findIndex((column, index) => id(column, index) === sort?.column);
  const headings = columns.map((col, index) => {
    if (!element(col)) return col;
    const label = textOf(col);
    // Keep existing sort controls and other interactive headers intact.
    if (!label || childrenOf(col).some(interactive)) return col;
    const active = sort && sortIndex === index ? sort.direction : null;
    const column = id(col, index);
    const leadingControl = headerLeadingControls?.[column];
    const sortButton = <button type="button" className="inline-flex items-center gap-1 text-left" onClick={() => changeSort(column)}>
        {col.props.children}<span aria-hidden="true" className="shrink-0 text-xs">{active === "asc" ? "↑" : active === "desc" ? "↓" : "↕"}</span>
      </button>;
    return cloneElement(col, {scope: col.props.scope ?? "col", "aria-sort": active === "asc" ? "ascending" : active === "desc" ? "descending" : "none"},
      leadingControl ? <span className="inline-flex items-center gap-1.5">{leadingControl}{sortButton}</span> : sortButton);
  });
  return <table {...props}>{parts.map(part => {
    if (part === head) return cloneElement(head, {}, cloneElement(header, {}, headings));
    if (!sort || sortIndex < 0 || !element(part) || tag(part) !== "tbody") return part;
    const rows = childrenOf(part);
    const sorted = groupedSortColumns?.includes(sort.column)
      ? sortGroupedRows(rows, sortIndex, sort.direction)
      : sortedRows(rows, sortIndex, sort.direction);
    return cloneElement(part, {}, sorted);
  })}</table>;
}
