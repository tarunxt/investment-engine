"use client";
import {useCallback, useEffect, useState} from "react";
import {boardApi, boardEvent, type Board, type BoardMarket} from "@/lib/scorecardBoard";
import type {apiService} from "@/services/api";

export function useScorecardBoard(client:typeof apiService, market:BoardMarket="india", enabled=true) {
  const [board,setBoard]=useState<Board|null>(null);
  const [issue,setIssue]=useState("");
  const [refresh,setRefresh]=useState(0);
  const reload=useCallback(()=>setRefresh(n=>n+1),[]);
  useEffect(()=>{
    if (!enabled) return;
    let current=true;
    boardApi(client,market).read().then(b=>{if(current){setBoard(prior=>prior && prior.version>b.version?prior:b);setIssue("");}})
      .catch(e=>{if(current){setBoard(null);setIssue(String(e));}});
    return ()=>{current=false;};
  },[client,refresh,market,enabled]);
  useEffect(()=>{
    if (!enabled) return;
    const event = boardEvent(market);
    window.addEventListener(event,reload);window.addEventListener("focus",reload);
    const storage=(change:StorageEvent)=>{if (market==="indmoney_us" && change.key?.startsWith(event+":")) reload();};
    window.addEventListener("storage",storage);
    return ()=>{window.removeEventListener(event,reload);window.removeEventListener("focus",reload);window.removeEventListener("storage",storage);};
  },[reload,market,enabled]);
  return {board,issue,reload,setBoard};
}
