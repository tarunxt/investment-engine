"use client";

import {useRef, useState, type ReactNode} from "react";
import {type Output, type Row} from "./model";
import {calculationLines, valueLabels, valueText, type Draft, type ValueField} from "./valueCalculations";

export function useValueCalculation(output:Output, draftFor?:(row:Row)=>Draft) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [selection,setSelection] = useState<{symbol:string; field:ValueField}|null>(null);
  const row = output.state.rows?.find(r => r.symbol === selection?.symbol);
  const field = selection?.field;
  const draft = row && draftFor?.(row);
  function open(row:Row, field:ValueField) {
    setSelection({symbol:row.symbol,field});
    dialog.current?.showModal();
  }
  const labelFor = (field:ValueField) => field === "price" && draftFor ? "Buy price" : valueLabels[field];
  function button(row:Row, field:ValueField) {
    return <button type="button" key={field} aria-haspopup="dialog"
      aria-label={`${labelFor(field)} calculation for ${row.symbol}`}
      className="text-indigo-700 underline decoration-indigo-300 underline-offset-2 hover:decoration-current"
      onClick={()=>open(row,field)}>{valueText(field,row,draftFor?.(row))}</button>;
  }
  function popup(editor?:(row:Row)=>ReactNode) {
    const label = field && row ? `${labelFor(field)} calculation for ${row.symbol}` : "Calculation details";
    // The native close event is queued. A rapid keyboard/click reopen can\n    // occur before the old close event is delivered; never clear a new modal.\n    return <dialog ref={dialog} aria-label={label} onClose={event=>{if(!event.currentTarget.open)setSelection(null);}}
      className="m-auto max-h-[85vh] w-[min(40rem,94vw)] overflow-auto whitespace-normal rounded-xl border border-slate-200 p-5 text-left text-sm text-slate-800 shadow-lg backdrop:bg-slate-900/40">
      <div className="mb-3 flex items-start justify-between gap-4">
        <h2 className="text-lg font-semibold">{row?.symbol} · {field && labelFor(field)} calculation</h2>
        <button type="button" className="text-indigo-700" onClick={()=>dialog.current?.close()}>Close</button>
      </div>
      {row && field && <>
        <p className="mb-3 text-lg font-bold tabular-nums">{valueText(field,row,draft)}</p>
        <ul className="list-disc space-y-2 pl-5">{calculationLines(field,row,output,draft).map((step,i)=><li key={i}>{step}</li>)}</ul>
        {field === "qty" && editor?.(row)}
      </>}
    </dialog>;
  }
  return {button,open,popup};
}
