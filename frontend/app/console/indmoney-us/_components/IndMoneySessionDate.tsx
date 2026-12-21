"use client";

import { useEffect, useId, useState } from "react";
import { formatSession } from "../../dashboard/performance/model";

export type ReadIndMoneySession = (capturedAt?: string) => Promise<{ market_session_date: string | null }>;

export function IndMoneySessionDate({ value, onChange, capturedAt, disabled, loadSuggestion }: {
  value: string;
  onChange: (date: string) => void;
  capturedAt?: string;
  disabled?: boolean;
  loadSuggestion?: ReadIndMoneySession;
}) {
  const id = useId();
  const [suggestion, setSuggestion] = useState<{ day: string; capture: string | undefined }>();

  useEffect(() => {
    if (!loadSuggestion) return;
    let active = true;
    const stamp = capturedAt && new Date(capturedAt);
    const iso = stamp && Number.isFinite(stamp.getTime()) ? stamp.toISOString() : undefined;
    void Promise.resolve().then(() => loadSuggestion(iso)).then(({ market_session_date }) => {
      if (active && typeof market_session_date === "string") {
        setSuggestion({ day: market_session_date, capture: capturedAt });
      }
    }).catch(() => {});
    return () => { active = false; };
  }, [capturedAt, loadSuggestion]);

  const suggested = suggestion?.capture === capturedAt ? suggestion?.day : undefined;
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-xs font-semibold text-slate-700">US trading session</label>
      <div className="flex flex-wrap items-center gap-2">
        <input
          id={id}
          type="date"
          aria-describedby={id + "-help"}
          value={value}
          max={suggested}
          disabled={disabled}
          onChange={event => onChange(event.target.value)}
          className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
        />
        {suggested && value !== suggested && (
          <button type="button" disabled={disabled} onClick={() => onChange(suggested)}
            className="text-xs font-medium text-blue-700 underline underline-offset-2">
            Confirm source shows {formatSession(suggested)}
          </button>
        )}
      </div>
      <p id={id + "-help"} className="text-xs text-slate-600">
        Confirm the date from the broker’s price/session evidence, not the paste time. The suggested exchange date is not proof of the source session. For a past date, use that session’s closing figures.
      </p>
      {!value && <p role="status" className="text-xs font-medium text-amber-800">No verified session: you may save for analysis, but the anti-churning data safeguard prevents trades.</p>}
    </div>
  );
}
