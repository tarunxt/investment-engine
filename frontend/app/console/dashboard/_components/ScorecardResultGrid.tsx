"use client";
import type { ReactNode } from "react";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { stockTableCell, tradingViewText } from "@/components/shared/TradingViewSymbolLink";
import { stockIdentityForColumns } from "@/lib/tradingview";

type AddedColumns = {
  after: string;
  bodyId: string;
  columns: { id: string; label: ReactNode }[];
  cells: (row: Record<string, unknown>) => { content: ReactNode; sortValue?: string | number }[];
};

export function Grid({ rows, renderCell, added }: {
  rows: Record<string, unknown>[];
  renderCell?: (column: string, row: Record<string, unknown>) => ReactNode;
  added?: AddedColumns;
}) {
  const columns = [...new Set(rows.flatMap(row => Object.keys(row)))];
  return <div className="max-h-[52vh] overflow-auto">
    <SortableDataTable aria-label={added ? "Stage 4 Final Actionables" : undefined} className="w-full border-collapse text-left text-xs">
      <thead className="sticky top-0 bg-slate-100"><tr>
        {columns.flatMap(column => [
          <th className="whitespace-nowrap p-2" key={column} data-basket-column={added ? column : undefined}>{column}</th>,
          ...(column === added?.after ? added.columns.map(({ id, label }) =>
            <th className="whitespace-nowrap p-2" key={id} data-basket-column={id}>{label}</th>) : []),
        ])}
      </tr></thead>
      <tbody id={added?.bodyId}>{rows.map((row, index) => {
        const identity = stockIdentityForColumns(columns, columns.map(column => row[column]));
        return <tr className="border-b" key={index}>{columns.flatMap(column => {
          const value = row[column];
          const cell = <td data-sort-value={typeof value === "number" || typeof value === "string" ? value : undefined} className="max-w-96 p-2 align-top" key={column}>
            {renderCell?.(column, row) ?? (value == null ? "—" : typeof value === "object"
              ? <details><summary>Details</summary><pre className="max-h-60 w-72 overflow-auto whitespace-pre-wrap">{tradingViewText(JSON.stringify(value, null, 2))}</pre></details>
              : stockTableCell(column, typeof value === "number" ? String(Number(value.toFixed(2))) : String(value), identity))}
          </td>;
          return column === added?.after ? [cell, ...added.cells(row).map(({ content, sortValue }, cellIndex) =>
            <td className="whitespace-nowrap p-2 align-top" key={added.columns[cellIndex].id}
              aria-hidden={content === null || undefined} data-sort-value={sortValue}>{content}</td>)] : [cell];
        })}</tr>;
      })}</tbody>
    </SortableDataTable>
  </div>;
}
