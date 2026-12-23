import { useEffect, useRef, useState } from "react";
import { apiService } from "@/services/api";
import { URLs } from "./urls";

export type PairedBasketCapture = {
  sequence: number;
  final_id: number;
  revision_id: number;
  snapshot_id: number;
  checked_at: string;
  assets: string;
  cash: string;
  score_days: number;
  maximum_stocks: number;
  policy_revision?: number;
  reserve_pct: number;
  max_weight_pct: number;
  rows: Array<{
    listing: string;
    raw_action: string | null;
    raw_units: string | null;
    guarded_units: string;
    weight_difference: string | null;
    price: string | null;
    price_at: string | null;
    price_source: string | null;
  }>;
};

type Receipt = {
  id: number;
  raw_trades: number;
  guarded_trades: number;
  snapshot_issue: string | null;
};

export function usePairedBasketCapture(owner: number | string | null | undefined,
  market: "india" | "indmoney_us", body: PairedBasketCapture | null) {
  const [state, setState] = useState<{key: string; receipt?: Receipt; error?: string}>();
  const [attempt, setAttempt] = useState(0);
  const identity = owner && body ? JSON.stringify([owner, market, body.final_id, body.policy_revision ?? 0, body.snapshot_id, body.checked_at]) : null;
  const done = owner && body ? JSON.stringify([owner, market, body.final_id, body.policy_revision ?? 0]) : null;
  const payload = useRef(body);
  useEffect(() => { payload.current = body; }, [body]);

  const saved = state?.key === done ? state?.receipt : undefined;
  useEffect(() => {
    if (!identity || !done || !payload.current || saved) return;
    const controller = new AbortController();
    const request = payload.current;
    let retry: ReturnType<typeof setTimeout>;
    const submit = async (remaining: number) => {
      try {
        const receipt = await apiService.post<Receipt>(`${URLs.runs.create()}/scorecards/${market}/anti-churning/paired-basket`,
          request, {signal: controller.signal, timeoutMs: 60_000});
        if (!controller.signal.aborted) setState({key: done, receipt});
      } catch (failure) {
        if (controller.signal.aborted) return;
        if (remaining > 0 && Number((failure as {status?: number}).status) !== 409) {
          retry = setTimeout(() => void submit(remaining - 1), 5000);
          return;
        }
        setState({key: done, error: failure instanceof Error ? failure.message : "Basket receipt unavailable"});
      }
    };
    void submit(2);
    return () => { controller.abort(); clearTimeout(retry); };
  }, [identity, done, market, saved, attempt]);
  return {receipt: saved, error: state?.key === done ? state?.error : undefined,
    retry: () => {setState(undefined); setAttempt(current => current + 1);}};
}
