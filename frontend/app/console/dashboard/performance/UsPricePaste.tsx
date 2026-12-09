"use client";

import { useId, useState, type FormEvent } from "react";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";

export function UsPricePaste({ snapshotId, onSaved }: {
  snapshotId: number;
  onSaved: () => void;
}) {
  const inputId = useId();
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    setMessage("");
    let prices: unknown;
    try {
      prices = JSON.parse(text);
    } catch {
      setMessage("Paste the US quotes as a JSON array.");
      return;
    }
    if (!Array.isArray(prices) || !prices.length) {
      setMessage("Paste a JSON array with at least one US quote.");
      return;
    }
    setSaving(true);
    try {
      await apiService.post(URLs.dashboard.usPortfolioPrices(), {snapshot_id: snapshotId, prices});
      setText("");
      setMessage("Saved US prices.");
      onSaved();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not save US prices.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <details>
      <summary className="w-fit cursor-pointer font-medium text-sky-800 underline">Paste existing US prices</summary>
      <form className="mt-2 space-y-2" onSubmit={save}>
        <label className="block" htmlFor={inputId}>US quotes JSON</label>
        <textarea
          id={inputId}
          rows={4}
          required
          value={text}
          disabled={saving}
          onChange={event => setText(event.target.value)}
          className="w-full rounded-lg border border-slate-300 bg-white p-2 font-mono text-slate-900"
        />
        <p>Each quote needs symbol, last_price, previous_close, and traded_at with its timezone.</p>
        <button type="submit" disabled={saving} className="rounded-md bg-sky-800 px-2.5 py-1.5 font-medium text-white disabled:opacity-50">
          {saving ? "Saving…" : "Save US prices"}
        </button>
        {message && <p role="status">{message}</p>}
      </form>
    </details>
  );
}
