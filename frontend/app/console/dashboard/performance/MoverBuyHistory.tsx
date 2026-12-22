"use client";

import { lazy, Suspense, useState } from "react";
import type { LiveHolding, Market, Mover } from "./model";

const MoverBuyHistoryPopup = lazy(() => import("./MoverBuyHistoryPopup"));

export type MoverBuyHistoryProps = {
  market: Market;
  row: Mover;
  revision: string | number | null;
  visible: boolean;
  liveHolding?: LiveHolding;
};

export function MoverBuyHistory(props: MoverBuyHistoryProps) {
  const [requested, setRequested] = useState(false);
  const label = `Buy history for ${props.row.symbol}`;
  const button = {
    type: "button" as const,
    "aria-label": label,
    "aria-haspopup": "dialog" as const,
    title: label,
    className: "group inline-flex size-6 shrink-0 items-center justify-center rounded text-slate-600 hover:bg-slate-100 focus-visible:ring-2 focus-visible:ring-blue-500 data-[state=open]:bg-blue-50 data-[state=open]:text-blue-700",
  };
  const triangle = <span aria-hidden="true" className="border-y-[4px] border-l-[6px] border-y-transparent border-l-current group-data-[state=open]:rotate-90" />;

  if (!requested) return <button {...button} aria-expanded={false} onClick={() => setRequested(true)}>{triangle}</button>;

  return <Suspense fallback={<button {...button} aria-busy="true" aria-expanded="true"
    onClick={() => setRequested(false)} onKeyDown={event => { if (event.key === "Escape") setRequested(false); }}>{triangle}</button>}>
    <MoverBuyHistoryPopup {...props} trigger={<button {...button}>{triangle}</button>} />
  </Suspense>;
}
