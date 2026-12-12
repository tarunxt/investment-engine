"use client";
import {useCallback, useEffect, useMemo, useRef, useState} from "react";
import {apiService} from "@/services/api";
import {workflowOwnedApi} from "@/lib/workflowOwnedApi";
import type {WorkflowOwner} from "@/lib/workflowOwnerLifetime";
import {apiPath, pending, type Stage, type Manual, type Settings, type Snapshot} from "./model";

export type CapturedResults = {query:string; latest:boolean; total:number; rows:{symbol:string; name:string}[]};

export function useBottomFishing(owner:WorkflowOwner) {
  const client = useMemo(() => workflowOwnedApi(apiService,owner),[owner]);
  const [data,setData] = useState<Snapshot|null>(null);
  const [readError,setReadError] = useState<"rate-limited" | "unavailable" | null>(null);
  const [error,setError] = useState("");
  const [sending,setSending] = useState(false);
  const sequence = useRef(0);
  const refresh = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      const result = await client.get<Snapshot>(apiPath());
      if (ticket === sequence.current) { setData(result); setReadError(null); setError(""); }
    } catch (e) {
      if (ticket === sequence.current) {
        const rateLimited = typeof e === "object" && e !== null && "status" in e && e.status === 429;
        setReadError(rateLimited ? "rate-limited" : "unavailable");
      }
    }
  },[client]);
  useEffect(() => { void refresh(); return () => { sequence.current++; }; },[refresh]);
  const active = pending(data?.manual?.status);
  useEffect(() => {
    const timer = setInterval(() => void refresh(),active ? 2500 : 30000);
    return () => clearInterval(timer);
  },[refresh,active]);
  async function run(version?:number, capture?:CapturedResults, stages?:Stage[]) {
    setSending(true);
    try {
      const manual = await client.post<Manual>(apiPath()+"/run",{version,capture,stages});
      sequence.current++;
      setData(previous => previous && {...previous,manual});
      await refresh();
      return true;
    } catch (e) {
      setError(String(e));
      if(version!==undefined) throw e;
      return false;
    } finally { setSending(false); }
  }
  async function save(settings:Settings, version:number) {
    const result = await client.post<Snapshot>(apiPath()+"/inputs",{...settings,version}).catch(async e=>{
      if(e?.status===409) await refresh();
      throw e;
    });
    sequence.current++;
    setData(result); setReadError(null); setError("");
    return result.version;
  }
  return {client, data, error, readError, refresh, active, sending, run, save};
}
export type Model = ReturnType<typeof useBottomFishing>;
