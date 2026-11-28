import {useState} from "react";
import {apiPath, type Snapshot} from "./model";
import type {Model} from "./useBottomFishing";

export function ClosingExport({model, data}:{model: Model; data: Snapshot}) {
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  return <details className="my-3 text-sm"><summary className="cursor-pointer text-indigo-700">Import closing Screener results</summary>
    <form className="mt-3 grid max-w-xl gap-3" onSubmit={async event=>{
      event.preventDefault();
      if (busy) return;
      const fields = new FormData(event.currentTarget);
      setBusy(true);
      setMessage("");
      try {
        const receipt = await model.client.post<{total:number}>(apiPath()+"/screen/closing-export", {
          version:data.version, session:fields.get("session"), total:Number(fields.get("total")),
          query:fields.get("query"), latest:fields.has("latest"), csv_text:fields.get("csv"),
        });
        setMessage(`Saved ${receipt.total} source results. The cloud worker will reconcile this closing screen.`);
        await model.refresh();
      } catch (error) {
        setMessage(error instanceof Error ? error.message : String(error));
      } finally {
        setBusy(false);
      }
    }}>
      <label>Trading date of export <input name="session" type="date" required className="rounded border p-1"/></label>
      <label>Result count shown by Screener <input name="total" type="number" min="0" max="5000" required className="w-24 rounded border p-1"/></label>
      <label>Query used for the export <textarea name="query" required className="block w-full rounded border p-2"/></label>
      <label><input name="latest" type="checkbox"/> Latest-quarter filter was enabled on Screener</label>
      <label>Full closing CSV (NSE Code and Name) <textarea name="csv" rows={4} required className="block w-full rounded border p-2"/></label>
      <button disabled={busy} className="justify-self-start rounded bg-indigo-700 px-3 py-2 font-semibold text-white">
        {busy ? "Saving…" : "Import closing results"}
      </button>
      {message && <p role="status">{message}</p>}
    </form>
  </details>;
}
