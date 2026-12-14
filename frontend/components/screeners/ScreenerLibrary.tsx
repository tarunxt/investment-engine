"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useSyncExternalStore } from "react";
import { Check, Plus } from "lucide-react";
import { useAuth } from "@/hooks/useAuth";
import { WorkflowDetailTile } from "@/components/shared/WorkflowDetailTile";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { bulkScreenerHref, bulkScreenerId, csvScreenerId, isPlaybookScan, isUsOgScreener, nativeScreen, screenerApi, screenerHref, screenerOnBoard, strategies, upstoxScreenerId, upstoxScreenerRoute, usBottomFishingPath, usRuleCaptureHref, type Library, type Screener, type Strategy } from "@/lib/screenerLibrary";
import { useScreenerLibrary } from "./useScreenerLibrary";
import { UsBottomFishingStage } from "./UsBottomFishingStage";
import { ScreenerResults } from "./ScreenerResults";
import { BulkScreenerStage } from "./BulkScreenerStage";
import { CsvScreenerStage } from "./CsvScreenerStage";
import { ScreenerQueryEditor } from "./ScreenerQueryEditor";
import { PlaybookScanResults } from "./PlaybookScanResults";
import { UsRuleScanStage } from "./UsRuleScanStage";
import { chartFitScan } from "./ChartFitPanel";

const button = "inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-white px-3 py-2 text-sm font-medium text-indigo-800 hover:bg-indigo-50 disabled:opacity-50";
const active = "inline-flex items-center rounded-lg bg-indigo-700 px-3 py-2 text-sm font-semibold text-white";
const field = "mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2";
const exploreCard = "flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-5";
type Draft = Required<Pick<Screener, "name" | "summary" | "query" | "latest_results">>;
type Props = { screen: string; strategy: Strategy; market?: "india" | "us"; sequence?: number; record?: number;
  view?: string; capture?: boolean; chartRevision?: number };

export function ScreenerLibrary(props: Props) {
  const { user } = useAuth();
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  if (!owner || owner.id !== user?.id) return <p role="status">Loading your screeners…</p>;
  return <LibraryPage key={owner.generation} {...props} owner={owner}/>;
}

function LibraryPage({ screen, strategy, owner, market="india", sequence, record, view, capture, chartRevision }: Props & { owner: WorkflowOwner }) {
  const router = useRouter();
  const { library, setLibrary, client, error, reload, remove, removing, removeError } = useScreenerLibrary(owner, market);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [notice, setNotice] = useState("");
  const [queryOpen, setQueryOpen] = useState(false);
  const card = library?.screeners.find(item => item.id === screen);
  const boardName = market === "us" ? strategy === "bfs" ? "US Bottom Fishing" : "IndMoney US" : strategies[strategy];
  const back = market === "us" ? "/console/indmoney-us#" + (strategy === "bfs" ? "us-bottom-fishing" : "us-screeners")
    : "/console/zerodha#" + (strategy === "bfs" ? "bfs-screeners" : "og-screeners");
  async function save(change: { existing: string } | { definition: Draft }) {
    if (!library || busy || removing) return;
    setBusy(true);
    setProblem(""); setNotice("");
    try {
      const updated = await client.post<Library>(screenerApi(market), { version: library.version, strategy, ...change });
      setLibrary(updated);
      window.dispatchEvent(new Event("screener-library-changed"));
      if ("definition" in change) router.push(screenerHref(strategy, updated.assigned[strategy].at(-1)));
      else setNotice("Screener added to " + boardName + ".");
    } catch (reason) {
      setProblem(String(reason));
      if ((reason as {status?: number})?.status === 409) reload();
    } finally { setBusy(false); }
  }
  const assigned = (id: string) => library?.assigned[strategy].includes(id);
  function assign(item: Screener, canAssign = true, onBoard = assigned(item.id)) {
    return onBoard
      ? <span className="inline-flex items-center gap-1 text-sm font-medium text-emerald-800"><Check size={16}/>Added to {boardName}</span>
      : <button type="button" disabled={busy || removing || !canAssign} className={button}
        onClick={() => void save({ existing: item.id })}><Plus size={15}/>Add Screener</button>;
  }

  async function removeCard(item: Screener) {
    if (busy || removing) return;
    setProblem("");
    setNotice("");
    if (await remove(item.id, strategy)) setNotice(item.name + " removed from " + boardName + ".");
  }

  if (market === "us" && strategy === "og" && (isPlaybookScan(screen) || screen === csvScreenerId && capture)) {
    return <UsRuleScanStage key={screen + "/" + record} client={client} scan={screen} record={record} view={view}
    assignment={<>{card && assign(card)}{(error || problem || removeError) && <p role="alert">{error || problem || removeError}</p>}
      {notice && <p role="status">{notice}</p>}</>}/>;
  }

  if (screen === csvScreenerId) return <CsvScreenerStage key={`${market}/${strategy}`} client={client} scope={{ market, strategy }}
    back={back} boardName={boardName} assigned={library?.assigned[strategy].includes(csvScreenerId) ?? false}
    assignment={<>{card && assign(card)}{market === "us" && strategy === "og" && <Link className={button} href={usRuleCaptureHref(csvScreenerId)}>US market scan</Link>}
      {(error || problem || removeError) && <p role="alert" className="text-sm text-rose-800">{error || problem || removeError}</p>}
      {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}</>}
    onRemove={() => { if (card) void removeCard(card); }} view={view} record={record}/>;

  if (screen === bulkScreenerId) return <BulkScreenerStage client={client} market={market} strategy={strategy} view={view}
    sequence={sequence} record={record} back={back} boardName={boardName}
    assignment={(strategy === "og" || market === "india") && card ? canAssign => assign(card, canAssign) : undefined}
    problem={error || problem} notice={notice}/>;

  if (market === "us" && screen === "bottom") return <UsBottomFishingStage client={client} card={card}
    sequence={sequence} record={record} view={view} ownerId={owner.id} assigned={library?.assigned.og.includes("bottom") ?? false}
    assignment={card && assign(card)} issue={error || problem} notice={notice} reload={reload}/>;

  return <main className="mx-auto max-w-5xl space-y-5 p-4 text-slate-900 sm:p-7">
    <Link href={back} className="text-sm font-medium text-indigo-700 hover:underline">Back to {boardName} · Stage 2</Link>
    <div className="flex flex-wrap items-end justify-between gap-4">
      <h1 className="text-3xl font-semibold tracking-tight">{card?.name ?? "Add Screener"}</h1>
      {(market === "india" || screen === "explore") && <label className="text-sm font-medium">Stage 2 board
        <select className={field} value={strategy} disabled={busy} onChange={e => router.push(screenerHref(e.target.value as Strategy, screen === "explore" ? "" : screen, market))}>
          {Object.entries(strategies).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>}
    </div>
    <nav className="flex flex-wrap gap-2 border-b pb-3" aria-label="Screener library">
      {([["explore", "Explore Screeners"], ["create", "Create New Screener"]] as const).filter(([id])=>market==="india" || id==="explore").map(([id, name]) =>
        <Link key={id} href={screenerHref(strategy, id === "explore" ? "" : id, market)} aria-current={screen === id ? "page" : undefined}
          className={screen === id ? active : button}>{name}</Link>)}
    </nav>
    {(error || problem || removeError) && <p role="alert" className="text-sm text-rose-800">{error || problem || removeError} {error && <button onClick={reload} className="underline">Retry</button>}</p>}
    {notice && <p role="status" className="rounded-lg bg-emerald-50 p-3 text-emerald-900">{notice}</p>}
    {!library && !error && <p role="status">Loading your screeners…</p>}
    {library && screen === "explore" && <div className="grid gap-4 sm:grid-cols-2">{library.screeners.filter(item =>
      market === "india" ? strategy === "og" || !isPlaybookScan(item.id)
        : strategy === "og" ? isUsOgScreener(item.id) : ["bottom", csvScreenerId, bulkScreenerId].includes(item.id)).map(item => {
      const onBoard = screenerOnBoard(library, market, strategy, item.id);
      const usBulk = market === "us" && item.id === bulkScreenerId;
      const href = market === "us" && strategy === "og" && item.id === csvScreenerId ? usRuleCaptureHref(csvScreenerId)
        : market === "us" && strategy === "bfs" && item.id === "bottom"
        ? usBottomFishingPath + "?view=screen" : item.id === upstoxScreenerId ? upstoxScreenerRoute : screenerHref(strategy, item.id, market);
      return <WorkflowDetailTile key={strategy + "/" + item.id} className={exploreCard} title={item.name}
        initiallyExpanded openStage={{ href }} actions={[]}
        remove={onBoard ? { onSelect: () => void removeCard(item), disabled: busy || removing } : undefined}
        details={<p className="text-sm leading-6 text-slate-600">{item.summary}</p>}>
        <div className="flex flex-wrap items-center gap-3">
          {item.id === bulkScreenerId && <Link className={button} href={bulkScreenerHref(market, strategy)}>Open Screener 2</Link>}
          {item.id === upstoxScreenerId && <Link className={button} href={upstoxScreenerRoute}>Open Upstox screener</Link>}
          {(!usBulk || !onBoard || assigned(item.id)) && assign(item, true, onBoard)}
        </div>
      </WorkflowDetailTile>;
    })}
    </div>}
    {library && screen === "create" && <CreateForm fields={library.fields} boardName={boardName} busy={busy} onSave={definition => void save({ definition })}/>}
    {card && <section className="space-y-4 rounded-xl border bg-white p-5">
      <p className="text-slate-700">{card.summary}</p>
      {card.methodology && <p className="text-sm text-slate-700">{card.methodology}</p>}
      {card.query && !card.id.startsWith("custom-") && <div><h2 className="font-semibold">Screening query</h2>
        <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-4 text-sm">{card.query}</pre>
        {card.latest_results && <p className="mt-2 text-sm">Requires the latest completed quarter’s results.</p>}</div>}
      {isPlaybookScan(card.id) && <>
        <button type="button" className={button} onClick={() => setQueryOpen(true)}>Query</button>
        <ScreenerQueryEditor scan={card.id} client={client} open={queryOpen} onOpenChange={setQueryOpen}/>
        {market === "india" && strategy === "og" && chartFitScan(card.id) && <nav aria-label="Scan sections" className="flex flex-wrap gap-2">
          {([["rules", "Rules & Filters"], ["output", "Results"]] as const).map(([key, label]) => {
            const isCurrent = key === (view === "rules" ? "rules" : "output");
            return <Link key={key} href={screenerHref(strategy, card.id, market) + (record ? "&record=" + record : "") +
              (chartRevision == null ? "" : "&chart_revision=" + chartRevision) + "&view=" + key}
              aria-current={isCurrent ? "page" : undefined} className={isCurrent ? active : button}>{label}</Link>;
          })}
        </nav>}
        <PlaybookScanResults key={`${card.id}/${record}/${chartRevision}`} client={client} scan={card.id} record={record} chartRevision={chartRevision}
          showResults={!(market === "india" && strategy === "og" && chartFitScan(card.id) && view === "rules")}/>
      </>}
      <div className="flex flex-wrap items-center gap-4">{(!isPlaybookScan(card.id) || strategy === "og") && assign(card)}
        {nativeScreen(card.id, market) && <Link href={nativeScreen(card.id, market)!} className={button}>Open {card.name}</Link>}
      </div>
      {card.query && <ScreenerResults key={card.id} id={card.id} client={client} market={market} strategy={strategy}
        card={card} record={record} section={view}/>}
    </section>}
    {library && !card && screen !== "explore" && screen !== "create" && <p role="alert">This screener is unavailable in your account.</p>}
  </main>;
}

function CreateForm({ fields, boardName, busy, onSave }: { fields: string[]; boardName: string; busy: boolean; onSave: (draft: Draft) => void }) {
  return <form className="max-w-3xl space-y-5 rounded-xl border bg-white p-5" onSubmit={e => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    onSave({ name: String(data.get("name")).trim(), summary: String(data.get("summary")).trim(),
      query: String(data.get("query")).trim(), latest_results: data.has("latest") });
  }}>
    <label className="block text-sm font-medium">Screener name<input required maxLength={80} name="name" className={field}/></label>
    <label className="block text-sm font-medium">Short description<input required maxLength={320} name="summary" className={field}/></label>
    <label className="block text-sm font-medium">Screening query<textarea required name="query" maxLength={4000} rows={6} spellCheck={false}
      className={field+" font-mono"} placeholder="Current price > 100 AND Return on capital employed > 15"/></label>
    <details className="text-sm"><summary className="cursor-pointer font-medium text-indigo-700">Supported fields and syntax</summary>
      <p className="mt-2">{fields.join(" · ")}</p><p className="mt-2">Combine numeric comparisons with AND, OR and parentheses. Enter market capitalization in ₹ crore and percentages as whole numbers.</p>
    </details>
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="latest"/>Require results for the latest completed quarter</label>
    <button disabled={busy} className={active+" disabled:opacity-50"}>{busy ? "Saving…" : "Save and add to " + boardName}</button>
  </form>;
}
