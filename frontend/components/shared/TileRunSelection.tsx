"use client";
import {createContext, useContext} from "react";

type Selection = {checked:(id:string)=>boolean; toggle:(id:string)=>void; select?:(ids:string[], checked:boolean)=>void; disabled:boolean};
export const TileRunSelection = createContext<Selection|null>(null);

export function TileRunCheckbox({id,title}:{id:string;title:string}) {
  const selection = useContext(TileRunSelection);
  if (!selection) return null;
  return <input type="checkbox" aria-label={`Include ${title} in next run`} checked={selection.checked(id)}
    disabled={selection.disabled} onChange={()=>selection.toggle(id)} className="mr-2 size-4 shrink-0 align-middle accent-indigo-700"/>;
}
