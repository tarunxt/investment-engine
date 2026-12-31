"use client";
import { basketSizingColumns } from "@/lib/basketOrderColumns";
import {usableIndiaBasketScore} from "@/lib/scorecardBasket";
import { scorecardMean } from "@/lib/independentScorecards";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { TradingViewSymbolLink } from "@/components/shared/TradingViewSymbolLink";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { renderBasketAllocation } from "./BasketAllocationTable";
import { AllocationScoreContext } from "./AllocationScoreContext";
import { WorkflowMeanCalculation, WorkflowScoreDetail, workflowStamp } from "./WorkflowScoreHistory";
import { IndiaWeightCalculation } from "./BasketAllocationBreakdown";
import { BasketMetricPopup } from "./BasketMetricPopup";
import { BasketActionSizingPopup } from "./BasketActionSizingPopup";
import { basketActionSizing } from "@/lib/basketActionSizing";
import type { UsVendorDisplayQuote, ZerodhaBasketReference } from "@/types/api";
import { apiService } from "@/services/api";
import { stockStrategyMatches, strategySelectionReason, type StrategyAllocation } from "@/lib/basketStrategyAllocation";
import type { CashPlan } from "@/lib/zerodhaCashAllocation";
import { ALLOCATION_SCORE_POLICY, BASKET_QUOTE_MAX_AGE_MS, allocationScoreContract, allocationDisclosure, allocationValuationBridge, indmoneyActionSizing, indmoneyPositionSizing, allocateIndiaEquities, allocateUsWorkflowBasket, allocateDisplayScores, sellHoldingDisplay, weightComparison, displaySizingPrice, formatBasketIntegerCurrency, formatBasketDisplayCurrency, brokerDisplayAllocation, defaultDisplayParameters, historicalMean, workflowFinalMean, scoreSourceIssues, stockIdentity, type BasketScoreHistory, type WorkflowFinalObservation, type CurrentScoreCalculation } from "@/lib/basketDisplayCalculations";

function historyCoverage(rows: readonly { source_run_ids?: unknown; covered_at: string }[], timezone: string) {
  const current = rows.filter(row => Array.isArray(row.source_run_ids)).length;
  const format = new Intl.DateTimeFormat("en-CA", { timeZone: timezone });
  const dates = new Set(rows.map(row => format.format(new Date(row.covered_at))));
  const coverage = current === 1 && rows.length === 1 ? "Current run only" : `${current} current + ${rows.length - current} prior`;
  return `${coverage} · ${rows.length} run(s) · ${dates.size} distinct date(s) · equal weight per eligible run`;
}

import type {FinalRow} from "@/lib/independentScorecards";

type Stock = { savedComparison?: {score: number; divisor?: number; currentDivisor: number}; modelUnits?: number | null; isin?: string | null; verifiedUsIdentity?: {securityId:string;exchangeAliases:readonly string[]}; identityIssue?: string | null; investedValue?: number | null; vendorReady?: boolean; vendorLtp?: number | null; vendorAsOf?: string; vendorSource?: string; holdingQuantity?: number | null; holdingAsOf?: string; holdingSource?: string; upstoxLtp?: number | null; upstoxAsOf?: string; upstoxSource?: string; referencePrice?: {price: number; asOf: string; source: string}; currentValue?: number | null; symbol: string; exchange: string; score: number | null; action?: string | null; ltp: number | null; limitPrice?: number | null; ltpAsOf?: string; ltpSource?: string; quoteLoading?: boolean; scoreSources?: CurrentScoreCalculation['sources']; screeners?: readonly string[] };
type TimedUsPrice = { quote: UsVendorDisplayQuote; expiresAt: number };

export function useBasketDisplayQuotes(
  open: boolean,
  market: "india" | "us",
  instruments: string[],
  scope: string | null = null,
  { upstoxOnly = false, marketOpen }: { upstoxOnly?: boolean; marketOpen?: () => boolean } = {},
) {
  const keys = [...new Set(instruments)].sort().join(",");
  const [attempt, setAttempt] = useState(0);
  const request = useMemo(() => ({ open, market, keys, scope, upstoxOnly }), [open, market, keys, scope, upstoxOnly]);
  const [capabilities, setCapabilities] = useState<{ request: object | null; enabled: boolean | null }>({ request: null, enabled: null });
  const [reference, setReference] = useState<{ request: object; listings: ZerodhaBasketReference[] }>();
  const [state, setState] = useState<{ request: object | null; attempt: number; quotes: { instrument: string; isin?: string; price: number; as_of: string; source: string }[]; vendorPrices?: TimedUsPrice[]; upstoxQuotes?: { instrument: string; isin?: string; price: number; as_of: string; source: string }[]; error?: string; checkedAt?: string }>({ request: null, attempt: 0, quotes: [] });
  const [, expireQuotes] = useState(0);
  useEffect(() => {
    if (!open || !keys) return;
    let active = true;
    const controller = new AbortController();
    const requested = keys.split(",");
    let timer: ReturnType<typeof setTimeout> | undefined;
    let running = false;
    let failures = 0;
    let nextRefresh = 0;
    const visible = () => document.visibilityState !== "hidden";
    // Completion-based scheduling prevents overlapping batches. Keep the request
    // identity stable during polling so quote updates never reset draft edits.
    const refresh = async () => {
      if (!active || running || !visible()) return;
      if (timer) clearTimeout(timer);
      running = true;
      try {
        const result = await load();
        if (active && result) {
          const { failed, missingUpstox, quotes, upstoxQuotes, ...data } = result;
          const now = Date.now();
          const pricedUsListings = new Set(data.vendorPrices.map(({ quote }) => quote.instrument));
          setState(previous => {
            const retain = (missing: Set<string>, rows: typeof quotes = []) => previous.request === request ? rows.filter(row => {
              const age = now - Date.parse(row.as_of);
              return missing.has(row.instrument) && age >= 0 && age <= BASKET_QUOTE_MAX_AGE_MS;
            }) : [];
            const lastKnownUsPrices = previous.request === request
              ? (previous.vendorPrices ?? []).filter(({ quote }) => !pricedUsListings.has(quote.instrument))
              : [];
            return { request, attempt, ...data, checkedAt: new Date(now).toISOString(), quotes: [...quotes, ...retain(failed, previous.quotes)],
              vendorPrices: [...data.vendorPrices, ...lastKnownUsPrices],
              upstoxQuotes: [...upstoxQuotes, ...retain(missingUpstox, previous.upstoxQuotes)] };
          });
        }
        failures = result?.failed.size ? failures + 1 : 0;
      } catch (error: unknown) {
        failures += 1;
        if (active) setState({ request, attempt, quotes: [], error: error instanceof Error ? error.message : "Live display quotes are unavailable." });
      } finally {
        running = false;
        // Back off failed reads and check less often outside regular trading hours.
        const delay = marketOpen?.() === false ? 300_000 : Math.min(300_000, 30_000 * 2 ** Math.min(failures, 4));
        nextRefresh = Date.now() + delay;
        if (active && requested.length <= 500 && visible()) timer = setTimeout(refresh, delay);
      }
    };
    const load = async () => {
      const quotes: { instrument: string; isin?: string; price: number; as_of: string; source: string }[] = [];
      const upstoxQuotes: typeof quotes = [];
      const vendorPrices: TimedUsPrice[] = [];
      const warnings: string[] = [];
      const failed = new Set<string>();
      const missingUpstox = new Set<string>();
      if (requested.length > 500) throw new Error("Display quote batch exceeds 500 instruments.");
      for (let offset = 0; offset < requested.length; offset += 50) {
        if (!active || !visible()) return null;
        const batch = requested.slice(offset, offset + 50);
        try {
          if (market === "us") {
            const supported = batch.filter(key => /^(NASDAQ|NYSE|NYSEARCA|NYSEAMERICAN):[A-Z0-9.-]{1,24}$/.test(key));
            if (supported.length !== batch.length) warnings.push("Some US listing identities are unsupported or ambiguous; verified listing mapping is required.");
            if (!supported.length) continue;
            const requestedAt = Date.now();
            const data = await apiService.indmoneyDisplayQuotes(supported, controller.signal);
            const estimates = data.quote_estimates ?? [];
            if (data.provider !== "Alpaca" || data.feed !== "iex" || !Array.isArray(data.quotes) || !Array.isArray(data.missing)
              || !Array.isArray(estimates) || data.quotes.some(quote => quote.price_kind !== undefined)
              || estimates.some(quote => quote.price_kind !== "bid_ask_midpoint")
              || [data.quotes, estimates].some(rows => new Set(rows.map(row => row.instrument)).size !== rows.length)) {
              throw new Error("US vendor quote response scope is invalid.");
            }
            const checkedAt = Date.parse(data.checked_at ?? "");
            const batchPrices = [...data.quotes, ...estimates].map(quote => {
              const observed = Date.parse(quote.as_of), received = Date.parse(quote.received_at);
              if (!supported.includes(quote.instrument) || quote.provider !== "Alpaca" || quote.feed !== "iex" || quote.currency !== "USD" || !quote.security_id || ({NASDAQ:"XNAS",NYSE:"XNYS",NYSEARCA:"ARCX",NYSEAMERICAN:"XASE"} as Record<string,string>)[quote.instrument.split(":")[0]] !== quote.listing_mic || !quote.share_class || !Number.isFinite(observed) || !Number.isFinite(received) || observed > received || !Number.isFinite(quote.price) || quote.price <= 0 || !quote.source?.startsWith("US vendor Alpaca")) throw new Error("US vendor quote identity, time or price is invalid.");
              // Anchor lifetime to the server's check, allowing for request travel time.
              const sourceDeadline = observed + BASKET_QUOTE_MAX_AGE_MS;
              const expiresAt = checkedAt >= received ? requestedAt + sourceDeadline - checkedAt : sourceDeadline;
              return { quote, expiresAt };
            });
            vendorPrices.push(...batchPrices);
            const estimated = new Set(estimates.map(row => row.instrument));
            warnings.push(...data.missing.filter(row => !estimated.has(row.instrument)).map(row => row.reason));
            if (marketOpen && !batchPrices.length) for (const key of supported) failed.add(key);
            continue;
          }
          const data = await apiService.zerodhaDisplayQuotes(batch, controller.signal, upstoxOnly);
          if (!Array.isArray(data.quotes) || !Array.isArray(data.missing) || data.quotes.some(quote => !batch.includes(quote.instrument))) throw new Error("Quote response does not match this basket.");
          if (data.upstox_quotes !== undefined && (!Array.isArray(data.upstox_quotes) || data.upstox_quotes.some(quote => !batch.includes(quote.instrument) || !quote.source?.startsWith("Upstox ")))) throw new Error("Upstox response does not match this basket.");
          quotes.push(...data.quotes);
          const batchUpstox = data.upstox_quotes ?? [];
          upstoxQuotes.push(...batchUpstox);
          const availableUpstox = new Set(batchUpstox.map(quote => quote.instrument));
          const unavailable = new Set(data.missing);
          for (const key of batch) {
            if (!availableUpstox.has(key) && (upstoxOnly || !unavailable.has(key))) missingUpstox.add(key);
            if (upstoxOnly && !batchUpstox.length) failed.add(key);
          }
        } catch (error) {
          if (!active || controller.signal.aborted) return null;
          for (const key of batch) {
            failed.add(key);
            missingUpstox.add(key);
          }
          warnings.push(error instanceof Error ? error.message : 'Quote request failed.');
        }
      }
      return { quotes, upstoxQuotes, vendorPrices, failed, missingUpstox, ...(warnings.length ? { error: [...new Set(warnings)].join("; ") } : {}) };
    };
    const visibilityChanged = () => {
      if (timer) clearTimeout(timer);
      if (visible() && !running && requested.length <= 500) {
        // Returning to a visible tab refreshes when due. Repeated tab switches
        // cannot bypass the normal interval or an error cooldown.
        if (Date.now() < nextRefresh) timer = setTimeout(refresh, nextRefresh - Date.now());
        else void refresh();
      }
    };
    document.addEventListener("visibilitychange", visibilityChanged);
    void refresh();
    return () => {
      active = false;
      controller.abort();
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, [open, market, keys, request, attempt, upstoxOnly, marketOpen]);
  useEffect(() => {
    if (!open || market !== "india") return;
    let active = true;
    void apiService.zerodhaQuoteCapabilities?.().then(result => {
      if (active) setCapabilities({ request, enabled: result.upstox_ltp_enabled === true });
    }).catch(() => { if (active) setCapabilities({ request, enabled: false }); });
    return () => { active = false; };
  }, [open, market, request]);
  useEffect(() => {
    if (!open || market !== "india" || !upstoxOnly || !keys) return;
    const requested = new Set(keys.split(","));
    if (requested.size > 500) return;
    const controller = new AbortController();
    void apiService.zerodhaBasketReferencePrices?.([...requested], controller.signal).then(({listings}) => {
      if (controller.signal.aborted || !Array.isArray(listings)
          || new Set(listings.map(row => row.instrument)).size !== listings.length) return;
      const verified = listings.filter(row => requested.has(row.instrument) && /^IN[A-Z0-9]{9}[0-9]$/.test(row.isin));
      setReference({request, listings: verified});
    }).catch(() => {
      // A reference-price outage does not interrupt live quotes or erase a usable reference.
    });
    return () => controller.abort();
  }, [open, market, upstoxOnly, keys, request, attempt]);
  const current = open && state.request === request;
  const pending = Boolean(open && keys && (!current || state.attempt !== attempt));
  const byInstrument = new Map<string, UsVendorDisplayQuote>();
  let nextExpiry = Infinity;
  const now = Date.now();
  for (const { quote, expiresAt } of current ? state.vendorPrices ?? [] : []) {
    const stale = quote.stale || now >= expiresAt;
    if (!stale) nextExpiry = Math.min(nextExpiry, expiresAt);
    const previous = byInstrument.get(quote.instrument);
    // A current trade takes precedence. A current midpoint can replace an old trade.
    if (previous && (!previous.stale || stale)) continue;
    byInstrument.set(quote.instrument, {
      ...quote, stale,
      delay_reason: stale ? (quote.price_kind ? "older IEX bid/ask quote" : "older IEX last trade") : null,
    });
  }
  useEffect(() => {
    if (!Number.isFinite(nextExpiry)) return;
    const timer = setTimeout(() => expireQuotes(version => version + 1), Math.max(1, nextExpiry - Date.now()));
    return () => clearTimeout(timer);
  }, [nextExpiry]);
  const vendorQuotes = Array.from(byInstrument.values());
  const usPrices = vendorQuotes.map(quote => ({
    instrument: quote.instrument, price: quote.price, as_of: quote.as_of,
    source: `${quote.source} · received ${quote.received_at} · ${quote.delay_reason ?? (quote.price_kind ? "IEX quote time" : "IEX trade time")} · ${quote.session}`,
  }));
  const hasPrices = current && Boolean(usPrices.length || state.quotes.length || state.upstoxQuotes?.length);
  return { retry: () => setAttempt(value => value + 1), quotes: market === "us" ? usPrices : current ? state.quotes : [], upstoxQuotes: current ? state.upstoxQuotes ?? [] : [], referenceListings: open && reference?.request === request ? reference.listings : [], vendorQuotes, upstoxEnabled: open ? capabilities.request === request ? capabilities.enabled : false : null, checkedAt: current ? state.checkedAt : undefined, error: current ? state.error : undefined, loading: pending && !hasPrices, refreshing: pending && hasPrices };
}

export function CalculationPopup({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => { const opener = document.activeElement as HTMLElement | null; panel.current?.focus(); return () => opener?.focus(); }, []);
  return createPortal(<div role="dialog" aria-modal="true" aria-label={title} ref={panel} tabIndex={-1} className="fixed inset-0 z-[100] flex items-center justify-center overflow-auto bg-slate-950/60 p-4" onClick={event => { event.stopPropagation(); onClose(); }} onKeyDown={event => {
    event.stopPropagation();
    if (event.key === "Escape") { event.preventDefault(); onClose(); }
    if (event.key === "Tab") { const nodes = Array.from(panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not(:disabled)') ?? []), first = nodes[0], last = nodes[nodes.length - 1]; if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { event.preventDefault(); last?.focus(); } else if (!event.shiftKey && (document.activeElement === last || document.activeElement === panel.current)) { event.preventDefault(); first?.focus(); } }
  }}><section className="max-h-[85vh] w-full max-w-4xl overflow-auto rounded-2xl bg-white p-5 shadow-2xl" onClick={event => event.stopPropagation()}><div className="flex items-start justify-between gap-4"><h2 className="text-lg font-bold">{title}</h2><button type="button" onClick={onClose} className="rounded border px-3 py-2">Close</button></div>{children}</section></div>, document.body);
}
const number = (value: number | null | undefined) => value === null || value === undefined ? "Unavailable" : value.toLocaleString("en-IN", { maximumFractionDigits: 12 });

function ZerodhaDeliveryFeeDetails({ breakdown, selectedFees }: {
  breakdown: CashPlan["feeBreakdown"];
  selectedFees: number | null;
}) {
  const { buyTurnover, sellTurnover, saleListings, components, rounding } = breakdown;
  const fees: Array<[string, number]> = [
    ["Securities transaction tax (STT)", components.stt],
    ["Exchange transaction charges", components.exchange],
    ["SEBI charges", components.sebi],
    ["GST on exchange and SEBI charges", components.gst],
    ["Stamp duty on buys", components.stamp],
    [`Depository participant (DP) charges incl. GST · ${saleListings} sale listing(s)`, components.dp],
  ];
  if (rounding !== 0) fees.push(["Rounding adjustment", rounding]);
  const rupees = (paise: number) => formatBasketDisplayCurrency(paise / 100, "INR");
  return <div className="mt-2 space-y-2 rounded-lg border border-slate-200 p-3">
    <p>Estimated charges on all recommended trades at preview prices. Recommended buys {rupees(buyTurnover)} · recommended sells {rupees(sellTurnover)}.</p>
    <dl className="space-y-1">
      {fees.map(([label, amount]) => <div key={label} className="flex justify-between gap-3">
        <dt>{label}</dt><dd className="shrink-0 tabular-nums">{rupees(amount)}</dd>
      </div>)}
    </dl>
    {selectedFees != null && <p className="font-semibold">Selected delivery charges {formatBasketDisplayCurrency(selectedFees, "INR")}</p>}
    <p className="text-slate-600">The estimate budgets ₹15.34 in DP charges per sale listing. Final charges depend on fills and the <a className="underline" href="https://zerodha.com/charges" target="_blank" rel="noreferrer">Zerodha tariff</a>.</p>
  </div>;
}

type HistoryStock = Pick<Stock, "symbol" | "exchange">;
type HistoryWorkflow = { sequence: number; at: string | null; policyKey?: string };
type VerifiedHistory = { scope: string; data: BasketScoreHistory; finalRows?: Map<string, FinalRow>; workflow: HistoryWorkflow };

function historyListing(stock: HistoryStock, finalRows?: Map<string, FinalRow>) {
  const listing = finalRows?.get(stockIdentity(stock.symbol, stock.exchange))?.research_listing;
  if (!listing) return stock;
  const [exchange, symbol] = listing.split(":");
  return exchange && symbol ? { exchange, symbol } : stock;
}

function meanWithBasketScores(data: BasketScoreHistory, stock: HistoryStock, finalRows?: Map<string, FinalRow>, workflow?: HistoryWorkflow) {
  const { symbol, exchange } = historyListing(stock, finalRows);
  const current = workflow?.at ? finalRows?.get(stockIdentity(stock.symbol, stock.exchange)) : undefined;
  const covered = Object.entries(current?.scores ?? {}).filter(([, score]) => score != null);
  return workflowFinalMean(data, symbol, exchange, current && workflow?.at ? {
    symbol, exchange, sequence: workflow.sequence, covered_at: workflow.at, score: current.final,
    calculation: current.score_details ? {
      kind: "coverage", investor_profile: current.investor_profile ?? undefined, formula_version: current.formula_version,
      divisor: current.available_weight, terms: Object.entries(current.score_details).map(([name, detail]) => ({
        name, score: detail.used, weight: detail.effective, ...detail,
      })),
    } : current.aggregation === scorecardMean ? {
      kind: "mean", divisor: covered.length,
      terms: covered.map(([name, score]) => ({name, score, weight: 100 / covered.length})),
    } : undefined,
  } : undefined);
}

export function useBasketDisplayCalculations(open: boolean, market: "india" | "us", stocks: Stock[], totalAssets: number | null, snapshot: string | null, broker: string, assetInputs?: { portfolioValue: number | null; availableMargin: number | null }, policy: "listing-v1" | "issuer-v2" | "listing-final" = "listing-v1", finalId?: number, finalRows?: Map<string, FinalRow>, workflow?: HistoryWorkflow, historyAt?: string | null, setupAllocation?: StrategyAllocation, indiaQuotesLoading = false, includeEntry = false) {
  const [parameters, setParameters] = useState(defaultDisplayParameters);
  const [result, setResult] = useState<{ request: object | null; data?: BasketScoreHistory; error?: string; lastVerified?: VerifiedHistory }>({ request: null });
  const [retry, setRetry] = useState(0);
  const [popup, setPopup] = useState<{ stock: Stock; kind: string; request: object; draftUnits?: number; selectedScore?: WorkflowFinalObservation } | null>(null);
  const useFinals = policy !== "listing-v1";
  const usFinals = market === "us" && useFinals;
  const meanLabel = `${parameters.days}-day mean of Workflow final score`;
  const lower = -3, upper = 3, showAll = true;
  const researchListing = (stock: HistoryStock) => historyListing(stock, finalRows);
  const symbols = [...new Set(stocks.flatMap(s => [s.symbol,researchListing(s).symbol]))].sort().join(",");
  const currentSignature = JSON.stringify(stocks.map(stock => [stock.symbol, stock.exchange, stock.score, stock.action, stock.scoreSources, stock.verifiedUsIdentity]));
  const latestSourceTime = market === "us" && !useFinals ? stocks.reduce((latest, stock) =>
    (stock.scoreSources ?? []).reduce((time, source) => {
      const timestamp = Date.parse(source.createdAt);
      return source.market === market && (source.completed || source.status === "partial") && Number.isFinite(timestamp)
        ? Math.max(time, timestamp) : time;
    }, latest), 0) : 0;
  // Anchor the rolling window to the saved scorecard inputs when previewing a basket.
  const workflowSequence = workflow?.sequence;
  const workflowAt = workflow?.at ?? null;
  const scanAsOf = historyAt ?? workflowAt ?? (latestSourceTime ? new Date(latestSourceTime).toISOString() : undefined);
  const asOfTime = scanAsOf ? Date.parse(scanAsOf) : undefined;
  const signature = `${market}:${policy}:${finalId ?? ""}:${scanAsOf ?? ""}:${workflowSequence ?? ""}:${workflow?.policyKey ?? ""}:${symbols}:${parameters.days}:${retry}:${snapshot ?? "missing"}:${currentSignature}`;
  const retainedScope = policy === "issuer-v2" && workflowSequence
    ? JSON.stringify([market, workflowSequence, scanAsOf, snapshot, parameters.days, stocks.map(stock => {
        const research = researchListing(stock);
        return `${stockIdentity(stock.symbol, stock.exchange)}>${stockIdentity(research.symbol, research.exchange)}`;
      }).sort()])
    : undefined;
  const retainedRows = retainedScope ? finalRows : undefined;
  // A scope may return to the same signature after close/empty preparation.
  // Bind results to this request cycle, not just its reusable scope string.
  const request = useMemo(() => ({ open, signature, valid: parameters.valid }), [open, signature, parameters.valid]);
  useEffect(() => {
    if (!open || !symbols || !parameters.valid) return;
    const controller = new AbortController();
    void apiService.getBasketScoreHistory({ market, symbols: symbols.split(","), days: parameters.days, ...(useFinals ? { basis: "workflow_final" as const } : {}), ...(scanAsOf ? { as_of: scanAsOf } : {}) }, controller.signal).then(data => {
      if (useFinals && (data.basis !== "workflow_final" || !Array.isArray(data.workflow_finals))) throw new Error("Workflow final score history is unavailable.");
      if ((scanAsOf && Date.parse(data.as_of) !== asOfTime) || data.market !== market || data.days !== parameters.days || !Array.isArray(data.symbols) || data.symbols.slice().sort().join(",") !== symbols || !Array.isArray(data.observations) || typeof data.truncated !== "boolean" || !Number.isFinite(Date.parse(data.as_of)) || !Number.isFinite(Date.parse(data.window_start)) || Date.parse(data.as_of) - Date.parse(data.window_start) !== parameters.days * 86400000) throw new Error("Historical score response scope does not match this basket.");
      if (controller.signal.aborted) return;
      setResult(previous => ({ request, data, lastVerified: retainedScope && workflowSequence && !data.truncated
        ? { scope: retainedScope, data, finalRows: retainedRows, workflow: { sequence: workflowSequence, at: workflowAt } }
        : previous.lastVerified }));
    }).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      setResult(previous => ({ request, lastVerified: previous.lastVerified, error: error instanceof Error ? error.message : "Historical scores could not be loaded." }));
    });
    return () => controller.abort();
  }, [open, market, symbols, parameters.days, parameters.valid, request, scanAsOf, asOfTime, useFinals,
    retainedScope, retainedRows, workflowSequence, workflowAt]);
  const data = open && result.request === request && parameters.valid ? result.data : undefined;
  const error = open && result.request === request ? result.error : undefined;
  // Previous averages are display only. Allocation continues to use the active request.
  const previousHistory = open && parameters.valid && (!data || data.truncated) && result.lastVerified?.scope === retainedScope
    ? result.lastVerified : undefined;
  const runMeans = useMemo(() => new Map(stocks.map(stock => [stockIdentity(stock.symbol, stock.exchange), data && !useFinals ? historicalMean(data, stock.symbol, stock.exchange, { symbol: stock.symbol, exchange: stock.exchange, market, score: stock.score, ...allocationScoreContract(stock.score), action: stock.action, calculatedAt: data.as_of, sources: stock.identityIssue ? [] : stock.scoreSources ?? [] }, stock.verifiedUsIdentity) : { rows: [], sum: 0, score: null, excludedRows: [] }])), [stocks, data, market, useFinals]);
  const finalMeans = useMemo(() => new Map(useFinals && data ? stocks.map(stock => [
    stockIdentity(stock.symbol, stock.exchange), meanWithBasketScores(data, stock, finalRows, workflow),
  ]) : []), [stocks, data, useFinals, finalRows, workflow]);
  const means = useFinals ? finalMeans : runMeans;
  const stocksByKey = new Map(stocks.map(stock => [stockIdentity(stock.symbol, stock.exchange), stock]));
  const listingEligible = (stock: Stock) => market === "india" || !stock.identityIssue && ['NASDAQ', 'NYSE', 'NYSEARCA', 'NYSEAMERICAN'].includes(stock.exchange.toUpperCase()) && new Set(stocks.filter(row => row.symbol.toUpperCase() === stock.symbol.toUpperCase()).map(row => row.exchange.toUpperCase())).size === 1;
  const coreEligible = (key:string) => {
    const row=finalRows?.get(key);
    return !row || usableIndiaBasketScore(row);
  };
  const listingScores = stocks.map(stock => {
    const key = stockIdentity(stock.symbol, stock.exchange);
    return { key, score: listingEligible(stock) && coreEligible(key) ? means.get(key)?.score ?? null : null };
  });
  const indiaStocks = policy === "issuer-v2" ? stocks.map((stock, index) => {
    const {key, score} = listingScores[index];
    const saved = finalRows?.get(key);
    return {
      key, isin: stock.isin ?? null, holding: stock.holdingQuantity ?? null, score,
      livePrice: stock.upstoxLtp ?? null, referencePrice: stock.referencePrice?.price ?? null,
      matches: setupAllocation ? stockStrategyMatches(stock.screeners ?? saved?.screeners ?? [], saved?.scores) : undefined,
    };
  }) : null;
  const priceable = indiaStocks?.filter(row => row.score != null && row.isin && row.holding != null
    && Number.isSafeInteger(row.holding) && row.holding >= 0);
  // Reference estimates are calculated separately from executable drafts.
  const indiaBasis = !indiaStocks ? undefined : priceable?.some(row => row.livePrice != null && row.livePrice > 0)
    ? "upstox" : priceable?.some(row => row.referencePrice != null && row.referencePrice > 0) ? "reference" : "scores";
  const indiaInputs = indiaStocks ? JSON.stringify(indiaStocks.map(({livePrice, referencePrice, ...row}) => ({
    ...row, price: indiaBasis === "upstox" ? livePrice : indiaBasis === "reference" ? referencePrice : null,
  }))) : null;
  const margin = assetInputs?.availableMargin ?? null;
  const india = useMemo(() => indiaInputs === null ? null :
    allocateIndiaEquities(JSON.parse(indiaInputs), parameters, totalAssets, indiaBasis === "scores" ? undefined : margin, setupAllocation),
    [indiaInputs, parameters, totalAssets, margin, setupAllocation, indiaBasis]);
  const validUsPosition = (stock: Stock) => stock.currentValue != null && Number.isFinite(stock.currentValue) && stock.currentValue >= 0
    && stock.holdingQuantity != null && Number.isFinite(stock.holdingQuantity) && stock.holdingQuantity >= 0;
  const us = usFinals && data && !data.truncated
    ? allocateUsWorkflowBasket(stocks.flatMap((stock, index) => {
      const { key, score } = listingScores[index];
      const saved = finalRows?.get(key);
      return score != null && validUsPosition(stock) ? [{key, score, currentValue: stock.currentValue!,
        matches: setupAllocation ? stockStrategyMatches(stock.screeners ?? saved?.screeners ?? [], saved?.scores) : undefined}] : [];
    }), parameters, totalAssets, assetInputs?.portfolioValue ?? null, setupAllocation)
    : null;
  const allocation = india ? {
    denominator: india.denominator,
    weights: new Map(Array.from(india.venues, ([key, venue]) => [key, venue.weight])),
    selected: Array.from(india.venues, ([key, venue]) => ({key, score: venue.issuerScore})).filter(row => india.venues.get(row.key)!.weight > 0),
  } : us?.allocation ?? allocateDisplayScores(usFinals ? [] : listingScores, parameters);
  const loading = Boolean(open && symbols && parameters.valid && !data && !error);
  const historyIncomplete = Boolean(data?.truncated);
  const allocationPending = Boolean(india && (loading || indiaBasis !== "reference" && indiaQuotesLoading && !error && !historyIncomplete));
  const missingAllocation = allocationPending ? "Calculating…" : "Unavailable";
  const metrics = (stock: Stock) => {
    const key = stockIdentity(stock.symbol, stock.exchange), mean = means.get(key), weight = allocation.weights.get(key);
    const sourceStock = stocksByKey.get(key) ?? stock;
    const reference = indiaBasis === "reference" ? sourceStock.referencePrice : undefined;
    const vendorVerified = sourceStock.vendorSource?.startsWith("US vendor ") && Number.isFinite(Date.parse(sourceStock.vendorAsOf ?? ""));
    const pricing = displaySizingPrice(market === "india" ? reference?.price ?? stock.ltp : vendorVerified ? sourceStock.vendorLtp : null, market === "india" ? stock.limitPrice : null), amount = brokerDisplayAllocation(weight, totalAssets, pricing.price, market);
    const venue = india?.venues.get(key);
    const target = coreEligible(key) && (!india || venue?.issuerScore != null
      && (venue.shares != null || indiaBasis === "scores" && totalAssets != null
        && (venue.issuerWeight === 0 || venue.weight > 0) && (!india.strategies || india.strategies.selected.size > 0))) && listingEligible(sourceStock)
      && (!usFinals || us && validUsPosition(sourceStock)) && !loading && !error && data && !data.truncated
      && parameters.valid && mean?.score != null ? weight ?? 0 : null;
    const comparison = weightComparison(sourceStock.currentValue, totalAssets, target);
    const held = market === "india" ? sellHoldingDisplay(sourceStock) : null;
    // Target columns always use target sizing; current holdings are separate popup evidence.
    const targetShares = target != null && indiaBasis !== "scores" ? venue?.shares ?? null : null;
    const shown = india ? {stocks: targetShares, amount: targetShares === null ? null : targetShares === 0 ? 0 : targetShares * venue!.price!} : market === "india" && target === 0 ? {stocks: 0, amount: 0} : amount;
    const priceEvidence = indiaBasis !== "reference" && sourceStock.upstoxSource?.startsWith("Upstox ") && Number.isFinite(Date.parse(sourceStock.upstoxAsOf ?? ""));
    const actionSizing = market === "india" ? basketActionSizing({ totalAssets, currentWeight: comparison.current,
      targetWeight: indiaBasis === "scores" ? null : target, holdingQuantity: sourceStock.holdingQuantity ?? null,
      targetShares: india ? targetShares : undefined, upstoxLtp: priceEvidence ? sourceStock.upstoxLtp ?? null : null,
      referencePrice: reference?.price }) : usFinals
      ? indmoneyPositionSizing(target, totalAssets, sourceStock.holdingQuantity ?? null, pricing.price, comparison.difference, sourceStock.currentValue ?? null)
      : indmoneyActionSizing(target, totalAssets, sourceStock.investedValue ?? null, pricing.price);
    const usTarget = market === "us" && "targetStocks" in actionSizing
      ? { stocks: actionSizing.targetStocks, amount: actionSizing.targetAmount } : null;

    return { key, mean, weight, pricing, amount, sourceStock, target, comparison, held, shown, actionSizing, usTarget, venue, reference };
  };
  const aggregateWeights = india ? new Map([...allocation.weights].filter(([key]) => metrics(stocksByKey.get(key)!).target != null)) : allocation.weights;
  const aggregate = allocationDisclosure(aggregateWeights, Array.from(aggregateWeights.keys(), key => {
    const stock = stocksByKey.get(key)!;
    if (india) return metrics(stock).shown?.amount ?? null;
    const price = metrics(stock).pricing;
    return stock.quoteLoading && price.basis !== "limit_estimate" ? null : brokerDisplayAllocation(allocation.weights.get(key), totalAssets, price.price, market)?.amount ?? null;
  }), totalAssets, Boolean(us || open && data && !data.truncated && !loading && !error && parameters.valid && stocks.length > 0 && Number.isSafeInteger(parameters.maximumStocks) && parameters.maximumStocks > 0 && Number.isFinite(parameters.cash) && parameters.cash >= 0 && parameters.cash <= 100 && Number.isFinite(parameters.normalised) && parameters.normalised >= 0 && parameters.normalised <= 100 && (india ? aggregateWeights.size > 0 : [...stocksByKey.keys()].every(key => means.get(key)?.score != null))));
  const percentAggregate = (value: number | null) => value === null ? "Unavailable" : `${number(value * 100)}%`;
  const unavailableScores = data && !loading && !error && !data.truncated
    ? stocks.filter(stock => {
      const key = stockIdentity(stock.symbol, stock.exchange);
      return !coreEligible(key) || means.get(key)?.score == null;
    }) : [];
  const comparing = Boolean(india && data && !data.truncated && stocks.some(stock => stock.savedComparison));
  const displayScore = (score: number | null) => score == null ? "Unavailable" : ((Math.max(-3, Math.min(3, score)) + 3) * 100 / 6).toFixed(2);
  // Carry the entire snapshot forward, including holdings outside the eligible order set.
  const noEligibleTargets = Boolean(india && indiaBasis !== "scores" && !loading && !error && data && !data.truncated && parameters.valid
    && totalAssets != null && margin != null && stocks.length
    && (india.strategies?.selected.size === 0 || [...india.venues.values()].every(v=>v.issuerScore == null)));
  const recommendedCash = india?.cashPlan?.cash ?? (noEligibleTargets ? margin : null);
  const recommendedInvestments = india
    ? india.cashPlan && totalAssets != null ? totalAssets - india.cashPlan.cash - india.cashPlan.fees : noEligibleTargets ? assetInputs?.portfolioValue : null
    : usFinals ? us?.investments : aggregate.roundedAmount;
  const strategyTrades = india?.strategies && recommendedInvestments != null ? stocks.flatMap(stock => {
    const key = stockIdentity(stock.symbol, stock.exchange);
    const target = india.cashPlan?.quantities.get(key);
    const price = india.venues.get(key)?.price;
    if (target == null || price == null || stock.holdingQuantity == null) return [];
    return [{ setup: india.strategies!.listingTags.get(key), amount: (target - stock.holdingQuantity) * Math.round(price * 100) / 100 }];
  }) : us?.strategies && totalAssets != null ? stocks.flatMap(stock => {
    const key = stockIdentity(stock.symbol, stock.exchange);
    if (means.get(key)?.score == null || !validUsPosition(stock)) return [];
    return [{ setup: us.strategies!.listingTags.get(key), amount: (us.allocation.weights.get(key) ?? 0) * totalAssets - stock.currentValue! }];
  }) : null;
  const renderDisclosure = (netPurchases: number | null = 0, selectedFees: number | null = 0, presentation: "v1" | "v2" = "v1") => {
    const cashPlan = india?.cashPlan;
    const valuation = allocationValuationBridge(recommendedInvestments, aggregate.roundedAmount);
    return <section aria-label="Allocation disclosure" className="my-3 text-sm">
      {renderBasketAllocation(
        { investments: assetInputs?.portfolioValue, cash: assetInputs?.availableMargin },
        { investments: recommendedInvestments, cash: india ? recommendedCash : usFinals ? us?.cash : aggregate.roundedResidual },
        {
          investments: assetInputs?.portfolioValue != null && netPurchases != null ? assetInputs.portfolioValue + netPurchases : null,
          cash: assetInputs?.availableMargin != null && netPurchases != null && selectedFees != null ? assetInputs.availableMargin - netPurchases - selectedFees : null,
        }, totalAssets, market === "india" ? "INR" : "USD", allocationPending, presentation,
      )}
    <div className="contents" data-basket-v2-section="portfolio audit">
    {india && open && data && !allocationPending && <section className="mb-3 text-sm" aria-label="Whole-share cash allocation">
      {cashPlan && recommendedInvestments != null ? <>
        <p>Preferred cash {parameters.cash}%–{Math.min(100, parameters.cash + 0.25)}% after estimated delivery charges. {cashPlan.reason}</p>
        {valuation && Math.abs(valuation.difference) >= 0.01 && <p aria-label="Model target valuation bridge" className="mt-1 text-xs text-slate-600">
          Recommended investments on the saved portfolio and net-trade accounting basis: {formatBasketDisplayCurrency(valuation.snapshotBasis, "INR")}.
          Model target rows on the preview price basis: {formatBasketDisplayCurrency(valuation.markedTargets, "INR")}.
          Difference (saved-basis amount minus model row total): {formatBasketDisplayCurrency(valuation.difference, "INR")}.
          This can reflect price-basis differences or holdings carried outside the model rows; cash and executable quantities are unchanged.
        </p>}
        <details className="mt-1 max-w-2xl">
          <summary className="cursor-pointer font-semibold text-indigo-800 underline">
            Recommended delivery charges {formatBasketDisplayCurrency(cashPlan.fees, "INR")}
          </summary>
          <ZerodhaDeliveryFeeDetails breakdown={cashPlan.feeBreakdown} selectedFees={selectedFees} />
        </details>
      </> : <p>{indiaBasis === "scores" ? "A verified price is needed to calculate whole-share targets and cash after trades."
        : noEligibleTargets ? "No listings qualify for a funded order in this basket. Holdings and cash carry forward at their current values."
        : "Cash allocation unavailable. Check score coverage, holdings, prices and whether available funds can cover the reserve and estimated charges."}</p>}
    </section>}
    {us && us.carried > 0 && <p className="mb-3" aria-label="Unchanged US holdings">
      Recommended investments include {formatBasketDisplayCurrency(us.carried, "USD")} in holdings carried at their saved values.
    </p>}
    </div>
    {unavailableScores.length > 0 && data ? <section aria-label="Unavailable score reasons" className="mb-3 rounded border border-amber-500 p-3 text-amber-900 dark:text-amber-200">
      <h3 className="font-semibold">{unavailableScores.length} stock(s) need eligible score evidence</h3>
      <p>Selected score window: ({data.window_start}, {data.as_of}] · {data.timezone}. {usFinals ? "Existing holdings without eligible evidence carry forward at their saved value." : "Missing scores are not zero or a recommendation to sell."}</p>
      {usFinals ? <details><summary>Details by listing</summary><ul>{unavailableScores.map(stock => (
        <li key={stockIdentity(stock.symbol, stock.exchange)}><TradingViewSymbolLink symbol={stock.symbol} exchange={stock.exchange} market={market}>{stockIdentity(stock.symbol, stock.exchange)}</TradingViewSymbolLink>
          {" · "}{finalRows?.get(stockIdentity(stock.symbol,stock.exchange))?.sizing_reason || "No eligible saved workflow final in this window."}</li>
      ))}</ul></details> : <ul>{unavailableScores.map(stock => {
        const key = stockIdentity(stock.symbol, stock.exchange);
        const row = finalRows?.get(key);
        const alias = key === "NSE:MDL" && /^mazagon dock shipbuilders(?: limited| ltd\.?)?$/i.test(row?.name?.trim() ?? "");
        const reasons = useFinals ? [alias
          ? "Swing reported MDL for Mazagon Dock Shipbuilders. The NSE symbol is MAZDOCK. This saved row is excluded. A new workflow can verify the listing and collect fresh evidence."
          : row && row.status === "Unassessed" && means.get(key)?.score != null
            ? "The current workflow score is unassessed. Excluded from allocation."
          : "No usable saved workflow final score for this listing in the selected window. Excluded from allocation."] : scoreSourceIssues(data, stock.scoreSources ?? []);
        return <li key={stockIdentity(stock.symbol, stock.exchange)}><strong><TradingViewSymbolLink symbol={stock.symbol} exchange={stock.exchange} market={market}>{stockIdentity(stock.symbol, stock.exchange)}</TradingViewSymbolLink></strong>: {reasons.length ? reasons.join(' ') : 'No eligible saved observation or usable current calculation exists for this exact listing.'}</li>;
      })}</ul>}
      {usFinals ? <p>See Saved evidence and configuration for scorecard coverage by workflow.</p>
        : <p>Next: review the source runs in Saved evidence and configuration. Current recommendations need eligible analysis in this window; a new scan requires separate review and may incur LLM costs. Opening this basket does not run a scan or refresh old evidence.</p>}
    </section> : null}
    <div className="contents" data-basket-v2-section="portfolio audit">
    {comparing && <details open><summary>Saved and current settings compared at the same holdings and prices</summary>
      <SortableDataTable><thead><tr><th>Listing</th><th>Score /100 (saved → current)</th><th>Divisor (saved → current)</th><th>Target shares from workflow history</th></tr></thead>
        <tbody>{stocks.map(stock => {
          const row = metrics(stock), saved = stock.savedComparison;
          return <tr key={row.key}><th><TradingViewSymbolLink symbol={stock.symbol} exchange={stock.exchange} market={market}>{row.key}</TradingViewSymbolLink></th><td>{displayScore(saved?.score ?? null)} → {displayScore(stock.score)}</td>
            <td>{saved?.divisor ?? "Unavailable"} → {saved?.currentDivisor ?? "Unavailable"}</td>
            <td>{row.shown?.stocks ?? "Unavailable"}</td></tr>;
        })}</tbody></SortableDataTable></details>}
    </div>
  </section>;
  };
  const units = (stock: Stock, label = market === 'india' ? 'Action Zerodha Stocks' : 'Action Indmoney Stocks', draftUnits?: number | null) => {
    const suggested = metrics(stock).actionSizing.stocks;
    const quantity = draftUnits !== undefined ? draftUnits : suggested;
    return <button type="button" className={draftUnits !== undefined ? "min-w-10 px-2 py-2 text-inherit transition-colors hover:brightness-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 rounded" : "whitespace-nowrap text-blue-700 transition-colors hover:text-blue-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 rounded"} aria-label={`${stock.symbol} ${label} calculation`} onClick={() => setPopup({ stock, kind: market === "india" ? "Action Zerodha Stocks" : "Action Indmoney Stocks", request, ...(draftUnits !== undefined && draftUnits !== null ? { draftUnits } : {}) })}>{quantity === null ? missingAllocation : `${draftUnits === undefined && quantity > 0 ? "+" : ""}${number(quantity)}`}</button>;
  };
  const issuerPeers = (stock: Stock) => stock.isin ? stocks.filter(other => other.isin === stock.isin && other.exchange !== stock.exchange) : [];
  const historyCell = (stock: Stock, { mean, target, sourceStock }: Pick<ReturnType<typeof metrics>, "mean" | "target" | "sourceStock"> = metrics(stock)) => {
    const previousScore = previousHistory
      ? meanWithBasketScores(previousHistory.data, stock, previousHistory.finalRows, previousHistory.workflow).score
      : null;
    const precision = useFinals ? 5 : 1;
    const formatMean = (score: number) => score.toLocaleString("en-IN", { minimumFractionDigits: precision, maximumFractionDigits: precision });
    const missingMean = india && error ? "History unavailable"
      : india && historyIncomplete ? "History incomplete"
      : (india || usFinals) && data && !data.truncated && !mean?.rows.length ? "No eligible score"
      : "Unavailable";
    return <td className="whitespace-nowrap px-4 py-3" data-sort-value={mean?.score ?? previousScore ?? ""}>
        {previousScore == null ? <button type="button" className="text-blue-700 transition-colors hover:text-blue-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 rounded"
            aria-label={`${stock.symbol} Historical Weighted Score calculation`}
            onClick={() => setPopup({ stock, kind: "Historical Weighted Score", request })}>
            {loading ? <span role="status">Loading…</span> : mean?.score == null ? missingMean : formatMean(mean.score)}
          </button>
          : <span className="text-slate-700">{formatMean(previousScore)}<small className="block">Previous calculation</small></span>}
        {previousScore == null && useFinals && data && !loading && !error && (!india || !historyIncomplete) && <small className="block text-slate-600">
          {historyIncomplete ? "Incomplete history" : mean?.score != null ? `${mean.rows.length} workflow final(s) · out of 100` : "Coverage unavailable"}
        </small>}
        {india && target===0 && sourceStock.holdingQuantity===0 && issuerPeers(sourceStock).filter(peer=>(peer.holdingQuantity??0)>0).map(peer=>{
          const listing = stockIdentity(peer.symbol,peer.exchange), shares = india.venues.get(listing)?.shares;
          return <small key={listing} className="block text-slate-600">Same ISIN · {listing}: {peer.holdingQuantity} held{shares!=null && (" → "+shares+" target")}</small>;
        })}
      </td>;
  };
  const cells = (stock: Stock, entryCell?: ReactNode, churnCells?: ReactNode, finalTrade?: {units:number; amount:number; side:"BUY"|"SELL"|null}) => {
    const { mean, weight, pricing, target, comparison, shown, actionSizing, sourceStock, usTarget } = metrics(stock);
    const pct = (value: number | null) => value === null ? "Unavailable" : `${(value * 100).toFixed(2)}%`;
    const button = (kind: string, value: number | null | undefined, text?: string) => <button type="button" className="text-blue-700 transition-colors hover:text-blue-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 rounded" title={kind === "Target Zerodha Stocks" || kind === "Target Zerodha Amount" ? pricing.label : undefined} aria-label={`${stock.symbol} ${kind} calculation`} onClick={() => setPopup({ stock, kind, request })}>{(loading || stock.quoteLoading && pricing.basis !== "limit_estimate" && (kind === "Target Zerodha Stocks" || kind === "Target Zerodha Amount")) ? <span role="status">Loading…</span> : text ?? number(value)}</button>;
    const labels = { actionStocks: `Action ${sizingBroker} Stocks`, actionAmount: `Action ${sizingBroker} Amount`, targetStocks: `Target ${sizingBroker} Stocks`, targetAmount: `Target ${sizingBroker} Amount` };
    const targetShown = market === "india" ? shown : usTarget;
    const actionAmount = actionSizing.amount === null ? missingAllocation : market === "india"
      ? formatBasketIntegerCurrency(actionSizing.amount, true)
      : `${actionSizing.amount > 0 ? "+" : ""}${formatBasketDisplayCurrency(actionSizing.amount, "USD")}`;
    const targetAmount = market === "india" ? formatBasketIntegerCurrency(targetShown?.amount) : formatBasketDisplayCurrency(targetShown?.amount, "USD");
    return <>
      {historyCell(stock, { mean, target, sourceStock })}
      {entryCell}
      <td className="whitespace-nowrap px-4 py-3" title={market === "india" ? "Stock current value (settled + T1 units) ÷ (portfolio exposure (settled + T1) + available margin)" : "Stock current holdings value ÷ (Current Portfolio Holdings Value + Available Margin)"}>{pct(comparison.current)}</td>
      <td className="whitespace-nowrap px-4 py-3">{target === null ? missingAllocation : button("Target Weight", target, pct(target))}</td>
      <td className={`whitespace-nowrap px-4 py-3 ${comparison.difference !== null && comparison.difference > 0 ? "text-emerald-600" : comparison.difference !== null && comparison.difference < 0 ? "text-red-600" : ""}`} title="Target Weight minus Current Weight (percentage points)">{comparison.difference !== null && comparison.difference > 0 ? "+" : ""}{comparison.difference === null ? missingAllocation : pct(comparison.difference)}</td>
      <td className="whitespace-nowrap px-4 py-3"><span className={`rounded-full px-3 py-1 text-xs font-bold ${comparison.action === "Buy New" || comparison.action === "Add More" ? "bg-emerald-100 text-emerald-700" : comparison.action === "Sell All" || comparison.action === "Trim" ? "bg-red-100 text-red-700" : "bg-slate-100 text-slate-700"}`}>{indiaBasis === "scores" && target != null ? "Awaiting price" : comparison.action ?? missingAllocation}</span>
        {india && !allocationPending && <small className="block text-slate-600">
          Model mean change {sourceStock.modelUnits ?? "—"} shares<br />
          Target {pct(target)} · {actionSizing.stocks == null ? "Quantity unavailable" : actionSizing.stocks === 0 ? "Hold" : `${actionSizing.stocks < 0 ? "Sell" : "Buy"} ${Math.abs(actionSizing.stocks)} shares`}
        </small>}
      </td>
      {churnCells}
      <td className="px-4 py-3">{finalTrade ? (finalTrade.side === "SELL" ? -finalTrade.units : finalTrade.units) : units(stock)}</td>
      <td className="whitespace-nowrap px-4 py-3">{finalTrade ? formatBasketDisplayCurrency(finalTrade.side === "SELL" ? -finalTrade.amount : finalTrade.amount, market === "india" ? "INR" : "USD") : <button type="button" className="whitespace-nowrap text-blue-700 transition-colors hover:text-blue-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 rounded" aria-label={`${stock.symbol} ${labels.actionAmount} calculation`} onClick={() => setPopup({ stock, kind: labels.actionAmount, request })}>{actionAmount}</button>}</td>
      <td className="whitespace-nowrap px-4 py-3">{targetShown?.stocks == null && allocationPending ? missingAllocation : weight !== undefined || target === 0 ? button(labels.targetStocks, targetShown?.stocks) : "—"}</td>
      <td className="whitespace-nowrap px-4 py-3">{targetShown?.amount == null && allocationPending ? missingAllocation : weight !== undefined || target === 0 ? button(labels.targetAmount, targetShown?.amount, targetShown?.amount == null ? "Unavailable" : targetAmount) : "—"}</td>
    </>;
  };

  const sizingBroker = market === "india" ? "Zerodha" : "Indmoney";
  const headersWithChurn = (extra?: ReactNode) => <>{basketSizingColumns(market, includeEntry).flatMap(label => [<th key={label} data-column-label={label} className="px-4 py-3">{useFinals && label === "Historical Weighted Score" ? meanLabel : label}</th>, ...(label === "Action New" && extra ? [extra] : [])])}</>;
  const headers = headersWithChurn();

  const activePopup = open && popup?.request === request ? popup : null;
  const renderPopup = (netPurchases: number | null = 0, selectedFees: number | null = 0) => {
  let popupContent: ReactNode = null;
  if (activePopup) {
    const popup = activePopup;
    const stock = stocks.find(row => stockIdentity(row.symbol, row.exchange) === stockIdentity(popup.stock.symbol, popup.stock.exchange)) ?? popup.stock, key = stockIdentity(stock.symbol, stock.exchange), mean = runMeans.get(key), values = metrics(stock), weight = values.target ?? undefined, pricing = values.pricing;
    const derived = india ? { stocks: values.shown?.stocks ?? null, amount: values.shown?.amount ?? null, unroundedAmount: weight != null && totalAssets != null ? weight * totalAssets : null, unroundedStocks: weight != null && totalAssets != null && values.venue?.price ? weight * totalAssets / values.venue.price : null } : market === "india" && weight === 0 ? {stocks: 0, amount: 0, unroundedAmount: 0, unroundedStocks: 0} : brokerDisplayAllocation(weight, totalAssets, pricing.price, market);
    const history = popup.kind === "Historical Weighted Score";
    const percent = (value: number | null | undefined) => value == null ? "Unavailable" : `${(value * 100).toLocaleString("en-IN", { maximumFractionDigits: 2 })}%`;
    const concise = (value: number | null | undefined) => value == null ? "Unavailable" : value.toLocaleString("en-IN", { maximumFractionDigits: 6 });
    const currency = (value: number | null | undefined) => value == null ? "Unavailable" : formatBasketDisplayCurrency(value, market === "india" ? "INR" : "USD");
    const isWeight = popup.kind === "Target Weight", isShares = popup.kind.includes("Stocks");
    const count = mean?.rows.length ?? 0;
    if (useFinals && history) {
      const final = finalMeans.get(key);
      const rows = final?.rows ?? [];
      const select = (selectedScore: WorkflowFinalObservation) => setPopup({...popup, selectedScore});
      return <><BasketMetricPopup key={key} covered={Boolean(popup.selectedScore)} title={meanLabel} eyebrow={`${key} / ${broker}`} onClose={() => setPopup(null)} wide
        calculation={data && final && <WorkflowMeanCalculation key={key+data.as_of} history={data} mean={final} symbol={researchListing(stock).symbol} exchange={researchListing(stock).exchange} peers={issuerPeers(values.sourceStock).map(p=>stockIdentity(p.symbol,p.exchange)).join(",")} onSelect={select} />}
        summary={{label: "Mean Workflow final score", value: loading ? "Loading…" : concise(final?.score),
          subtitle: "Out of 100 · equal weight per workflow",
          metrics: [{label: "Lookback", value: `${parameters.days} days`}, {label: "Workflows", value: String(rows.length)}],
          notice: error || (data?.truncated ? "History limit reached." : rows.length ? "Each workflow contributes one score. The current basket score is included when available." : "No score could be calculated from the saved evidence in this window."),
          warning: Boolean(error || data?.truncated || !rows.length)}}>
        {data && <p>Window ({data.window_start}, {data.as_of}]</p>}
        <SortableDataTable className="my-3 w-full text-left"><thead><tr><th>Workflow</th><th>Recorded at</th><th>Final score /100</th></tr></thead>
          <tbody>{rows.slice().sort((a,b)=>Date.parse(b.covered_at)-Date.parse(a.covered_at)||b.sequence-a.sequence).map(row => <tr key={row.sequence}><td>#{row.sequence}</td><td data-sort-value={Date.parse(row.covered_at)}>{workflowStamp(row.covered_at)}</td><td><button type="button" className="underline" onClick={()=>select(row)}>{number(row.score)}</button></td></tr>)}</tbody></SortableDataTable>
        {final?.score != null && <p>({rows.map(row => number(row.score)).join(" + ")}) ÷ {rows.length} = {number(final.score)} / 100</p>}
      </BasketMetricPopup>{popup.selectedScore && <WorkflowScoreDetail row={popup.selectedScore} onClose={()=>setPopup({...popup, selectedScore:undefined})}/>}</>;
    }
    const currentObservation = mean?.rows.find(row => row.source_run_ids && row.scorePolicy === ALLOCATION_SCORE_POLICY);
    const strategyPlan = india?.strategies ?? us?.strategies;
    const selectionKey = india ? values.venue?.issuer ?? key : key;
    const listingRanking = "ranked" in allocation ? allocation.ranked ?? [] : [];
    const rank = india ? india.ranks.get(selectionKey) : listingRanking.findIndex(row => row.key === key) + 1;
    const isSelected = strategyPlan ? strategyPlan.selected.has(selectionKey)
      : india ? rank != null && rank > 0 && rank <= parameters.maximumStocks
      : allocation.selected.some(row => row.key === key);
    const selectionReason = strategyPlan ? strategySelectionReason(strategyPlan, selectionKey)
      : isSelected ? "Selected among the highest positive scores."
      : rank ? `Not selected: positive-score rank #${rank} is outside the top ${parameters.maximumStocks}.`
      : "Not selected: no eligible positive score.";
    const investableWeight = Math.max(0, 1 - parameters.cash / 100 - (us && totalAssets ? us.carried / totalAssets : 0));
    const proportionalWeight = isSelected && allocation.denominator > 0 && values.mean?.score != null
      ? values.mean.score * investableWeight / allocation.denominator : null;
    const capped = isSelected && weight !== undefined && weight >= parameters.normalised / 100;
    const summary = {
      label: history ? "Historical weighted score" : isWeight ? "Portfolio allocation" : isShares ? "Calculated shares" : "Calculated allocation amount",
      value: loading ? "Loading…" : history ? concise(mean?.score) : isWeight ? percent(weight) : isShares ? concise(derived?.stocks) : market === "india" ? formatBasketIntegerCurrency(derived?.amount) : currency(derived?.amount),
      subtitle: history ? historyCoverage(mean?.rows ?? [], data?.timezone ?? "UTC") : isWeight ? weight === undefined ? "Allocation unavailable" : !isSelected ? "Excluded from selected portfolio" : capped ? "Capped at the maximum weight" : strategyPlan?.redistributed.has(selectionKey) ? "Redistributed slot · score-based allocation" : "Score-based allocation" : isShares ? `At ${currency(pricing.price)} per share` : market === "india" ? `${concise(derived?.stocks)} shares × ${currency(pricing.price)}` : "Portfolio allocation in USD; full calculation precision",
      metrics: history ? [{ label: "Lookback", value: scanAsOf ? `${parameters.days} days ending ${new Date(scanAsOf).toLocaleDateString("en-IN", { timeZone: data?.timezone ?? "UTC" })}` : `${parameters.days} days` }, { label: "Observations", value: String(count) }, { label: "Action", value: stock.action ?? "Unavailable" }, { label: "Raw formula score", value: concise(currentObservation?.rawScore) }, { label: "Effective allocation score", value: concise(currentObservation?.effectiveScore) }] : isWeight ? [{ label: useFinals ? meanLabel + " (/100)" : "Score", value: concise(values.mean?.score) }, { label: "Weight cap", value: `${parameters.normalised}%` }, { label: "Min. cash", value: `${parameters.cash}%` }, { label: "Residual cash before rounding", value: percentAggregate(us && totalAssets ? us.cash / totalAssets : aggregate.residualWeight) }, { label: "Rounded aggregate target amount", value: formatBasketDisplayCurrency(aggregate.roundedAmount, market === "india" ? "INR" : "USD") }] : [{ label: isShares ? "Target weight" : "Shares", value: isShares ? percent(weight) : concise(derived?.stocks) }, { label: "Used price", value: currency(pricing.price) }, { label: isShares ? "Amount" : "Target weight", value: isShares ? currency(derived?.amount) : percent(weight) }],
      notice: loading ? "Loading saved history…" : error ? error : data?.truncated ? "History limit reached. Incomplete scores and allocations are unavailable." : !data ? "Valid portfolio inputs and saved history are required." : weight === 0 && !history && !isWeight && market === "india" ? "Zero Target Weight gives zero Target Stocks and Target Amount, independently of current holdings or price availability." : history ? count === 0 ? "No eligible observations are available in this window." : count === 1 ? "Only one eligible observation contributes in this view." : `${count} eligible observations contribute; overlapping runs count once.` : isWeight ? weight === undefined ? (india ? values.venue?.reason ?? "Verified issuer identity unavailable." : "This stock's allocation is unavailable.") : `${selectionReason}${capped ? " The allocation has reached its configured cap." : ""}` : values.reference ? `Uses the ${values.reference.source} from ${workflowStamp(values.reference.asOf)} for this estimate.` : pricing.basis === "limit_estimate" ? "Uses the limit price. Live LTP is unavailable." : pricing.basis === "unavailable" ? "No valid price is available. See calculation details." : "Uses the quoted LTP shown in this row. See details for its timestamp.",
      warning: Boolean(error || data?.truncated || history && count <= 1 || !history && !isWeight && pricing.basis !== "quoted_ltp"),
      status: loading ? "loading" as const : error || data?.truncated ? "error" as const : undefined,
    };
    const held = market === "india" && (popup.kind === "Target Zerodha Stocks" || popup.kind === "Target Zerodha Amount") ? sellHoldingDisplay(stock) : null;
    if (market === "us" && "targetAmount" in values.actionSizing && /^(Action|Target) Indmoney/.test(popup.kind)) {
      const source = values.sourceStock;
      const usd = values.actionSizing;
      const action = popup.kind.startsWith("Action"), shares = popup.kind.endsWith("Stocks");
      const value = action ? shares ? usd.stocks : usd.amount : shares ? usd.targetStocks : usd.targetAmount;
      popupContent = <BasketMetricPopup title={india && history ? meanLabel : popup.kind} eyebrow={`${stock.exchange}:${stock.symbol} / ${broker}`} summary={{ label: popup.kind, value: shares ? concise(value) : currency(value), subtitle: "USD allocation estimate · fractional shares", metrics: [{ label: "Target Weight", value: percent(values.target) }, { label: usFinals ? "Shares held" : "Current invested amount", value: usFinals ? concise(source.holdingQuantity) : currency(source.investedValue) }, { label: "Alpaca IEX LTP", value: currency(usd.price) }], notice: "Display estimate only. Vendor quote time and source must be verified before execution.", warning: value === null }} onClose={() => setPopup(null)}>
        <p>Target Indmoney Amount ($) = Target Weight × (Current Portfolio Holdings Value + Available Margin) = {number(values.target)} × ({number(assetInputs?.portfolioValue)} + {number(assetInputs?.availableMargin)}) = {currency(usd.targetAmount)}.</p>
        <p>Target Indmoney Stocks = Target Indmoney Amount / Alpaca IEX LTP = {number(usd.targetStocks)}.</p>
        {usFinals ? <>
          <p>Action IndMoney Stocks = Target fractional shares − Shares held = {number(usd.targetStocks)} − {number(source.holdingQuantity)} = {number(usd.stocks)}.</p>
          {usd.price === null && usd.amount !== null
            ? <p>Estimated action amount = target amount − saved holding value = {currency(usd.targetAmount)} − {currency(source.currentValue)} = {currency(usd.amount)}.</p>
            : <p>Action IndMoney Amount = Action IndMoney Stocks × Alpaca IEX LTP = {currency(usd.amount)}.</p>}
          {"directionConflict" in usd && usd.directionConflict && <p role="alert">The snapshot weights and quote-based sizing disagree on trade direction. Review the holding and the quote.</p>}
          {popup.draftUnits != null && <p>Selected draft · {number(popup.draftUnits)} shares · {currency(usd.price == null ? null : popup.draftUnits * usd.price)}</p>}
        </> : <><p>Action Indmoney Amount ($) = Target Indmoney Amount − Current invested amount in this stock = {currency(usd.targetAmount)} − {currency(source.investedValue)} = {currency(usd.amount)}.</p>
        <p>Action Indmoney Stocks = Action Indmoney Amount / Alpaca IEX LTP = {number(usd.stocks)}.</p></>}
        <p>Source: {source.vendorSource ?? "Unavailable"}. Observed at: {source.vendorAsOf ?? "Unavailable"}. No whole-share rounding or minimum is applied. Missing inputs stay unavailable. Display currency rounds to cents; calculations retain precision.</p>
      </BasketMetricPopup>;
    } else if (market === "india" && (popup.kind === "Action Zerodha Stocks" || popup.kind === "Action Zerodha Amount")) {
      if ("targetShares" in values.actionSizing) {
        popupContent = <BasketActionSizingPopup title={popup.kind} symbol={stock.symbol} exchange={stock.exchange}
          calculation={values.actionSizing} draftUnits={popup.draftUnits} portfolioValue={assetInputs?.portfolioValue}
          availableMargin={assetInputs?.availableMargin} snapshot={snapshot} referenceEstimate={Boolean(values.reference)}
          priceSource={values.reference?.source ?? values.sourceStock.upstoxSource} priceAsOf={values.reference?.asOf ?? values.sourceStock.upstoxAsOf}
          holdingSource={values.sourceStock.holdingSource} onClose={() => setPopup(null)} />;
      }
    } else {
    popupContent = <BasketMetricPopup key={`${key}:${popup.kind}`} title={india && history ? meanLabel : popup.kind} eyebrow={`${stock.exchange}:${stock.symbol} / ${broker}`} summary={summary} onClose={() => setPopup(null)} wide={Boolean(isWeight && india)}
      calculation={isWeight && india && weight != null && values.venue && <IndiaWeightCalculation allocation={india} venue={values.venue}
        listing={key} members={stocks.filter(item => item.isin === values.venue!.issuer).map(item => {
          const listing = stockIdentity(item.symbol, item.exchange);
          return { listing, mean: finalMeans.get(listing) };
        })} parameters={parameters} assets={totalAssets} />}><>{history ? <AllocationScoreContext rawScore={stock.score} /> : null}{held && <section aria-label="Current holdings"><h3>Current Holdings</h3><p>Original basket action: {stock.action}. Current holding quantity: {number(held.stocks)}. Current holding value: {currency(held.amount)}.</p><p>Holding source: {stock.holdingSource ?? "Unavailable"}. Snapshot as of: {stock.holdingAsOf ?? "Unavailable"}. Settled and T1 holdings are included; this does not assert that T1 units can be sold.</p><p>Current holding value = quantity × genuine price = {number(held.stocks)} × {currency(held.price)} = {currency(held.amount)}. Price source: {held.source}. Price as of: {held.asOf ?? "Unavailable"}. No Limit Price estimate is used for current holdings.</p><p>{held.explanation} Current holdings are separate from Target sizing.</p></section>}<p className="my-3 text-sm">{broker} · {market === "india" ? "INR" : "USD"} · <TradingViewSymbolLink symbol={stock.symbol} exchange={stock.exchange} market={market}>{stock.exchange}:{stock.symbol}</TradingViewSymbolLink> · Portfolio snapshot {snapshot ?? "unavailable"} · LTP as of {stock.ltpAsOf ?? "unavailable"} · Quote source {stock.ltpSource ?? "No verified exact-venue quote"}</p>{loading ? <p role="status">Loading saved history…</p> : error ? <p role="alert">{error}</p> : !data ? <p>Valid portfolio inputs and saved history are required.</p> : <><p className="my-2 text-sm">{scanAsOf ? "Saved basket score window" : "Window"}: ({data.window_start}, {data.as_of}] · {data.timezone} · rolling {parameters.days} × 24 hours.</p>{history ? <><div className="overflow-x-auto"><SortableDataTable className="w-full text-left text-sm"><thead><tr><th>Run</th><th>Recorded / server-observed at</th><th>Action</th>{market === "us" ? <th>Original listing</th> : null}<th>Raw / original score</th><th>Score used in mean</th><th>Saved context</th></tr></thead><tbody>{mean?.rows.map(row => <tr key={row.id}><td>{row.source_run_ids ? `Current calculation · source runs ${row.source_run_ids.map(id => `#${id}`).join(", ")}` : `#${row.run_id}`}</td><td>{new Date(row.covered_at).toLocaleString("en-IN", { timeZone: data.timezone })}</td><td>{row.action ?? "Unavailable"}</td>{market === "us" ? <td><TradingViewSymbolLink symbol={row.symbol} exchange={row.exchange} market={market}>{row.exchange}:{row.symbol}</TradingViewSymbolLink></td> : null}<td>{number(row.source_run_ids && row.scorePolicy === ALLOCATION_SCORE_POLICY ? row.rawScore : row.score)}</td><td>{number(row.score)}</td><td>{row.formula_version}</td></tr>)}</tbody></SortableDataTable></div>{mean?.excludedRows.length ? <section aria-label="Excluded original scores" className="mt-3 text-sm"><h3>Excluded original scores</h3><ul>{mean.excludedRows.map(({ row, reason }, index) => <li key={`${row.id}:${index}`}>Run #{row.run_id} · {market === "us" && <><TradingViewSymbolLink symbol={row.symbol} exchange={row.exchange}>{row.exchange}:{row.symbol}</TradingViewSymbolLink> · </>}original score {number(row.score)} · {reason}</li>)}</ul></section> : null}<p className="mt-3 text-xs text-slate-600">Current calculation is observed at the server response as-of timestamp shown above. The browser clock is not used for eligibility. Original saved scores retain their original timestamps.</p><p className="mt-4">{india ? `${parameters.days}-day mean score` : "Historical Weighted Score"} = (effective score of the new current calculation, counted once + eligible original saved scores from other completed or partial runs) ÷ number of observations. Overlapping source runs are counted only in the current calculation.</p><p className="mt-2 break-words">({mean?.rows.map(row => number(row.score)).join(" + ") || "No observations"}) ÷ {mean?.rows.length ?? 0} = {number(mean?.score)}.</p></> : <div className="space-y-3">{renderDisclosure(netPurchases, selectedFees)}{india ? <section><p>{values.venue?.reason ?? "Verified ISIN unavailable"}. ISIN {values.venue?.issuer ?? "unavailable"}. Issuer mean Workflow final score {concise(values.venue?.issuerScore)} / 100. Positive issuer denominator {concise(allocation.denominator)}.</p>
      {weight == null ? <p>Target allocation is unavailable.</p> : <>
        <p>{selectionReason}</p>
        {isSelected ? <p>Issuer target weight = issuer mean ÷ sum of selected positive issuer means × (1 − cash reserve), capped at {parameters.normalised}%.</p>
          : <p>Issuer excluded before proportional allocation. Issuer target weight = 0%.</p>}
      </>}
      <p>Issuer target {percent(values.venue?.issuerWeight)} · venue allocation {percent(weight)} · maximum {parameters.normalised}% · cash reserve {parameters.cash}%.</p>
      <p>Keep existing shares first. Route additions to one venue. {values.reference ? `Estimate based on the ${values.reference.source} from ${workflowStamp(values.reference.asOf)}.` : "Whole-share sizing requires a verified price and respects the cash floor, estimated delivery charges and issuer cap."} Final target {concise(values.shown?.stocks)} shares at {currency(values.venue?.price)} = {currency(values.shown?.amount)}.</p></section> : <><section aria-label="Target weight calculation">
        <p>{strategyPlan
          ? `Up to ${parameters.maximumStocks} positive-score stocks: fill reserved strategy slots first, then redistribute unused slots to the highest-scoring remaining eligible stocks, irrespective of screener.`
          : `Top ${parameters.maximumStocks} strictly positive scores.`} Ties use canonical exchange:symbol order. Weight left by the cap is not redistributed.</p>
        <p>Overall positive-score rank: {rank || "Unranked"} of {listingRanking.length}. Selected stocks: {allocation.selected.length}. Sum of selected scores (denominator) = {number(allocation.denominator)}.</p>
        {weight === undefined ? <p>Target weight unavailable: valid score and portfolio inputs are required.</p> : <>
          <p><strong>{selectionReason}</strong></p>
          {isSelected && proportionalWeight != null ? <>
            <p>Investable weight = max(0, 100% − {number(parameters.cash)}% minimum cash − {number(us && totalAssets ? us.carried / totalAssets * 100 : 0)}% carried holdings) = {number(investableWeight * 100)}%.</p>
            <p>Proportional weight = {number(values.mean?.score)} ÷ {number(allocation.denominator)} × {number(investableWeight * 100)}% = {number(proportionalWeight * 100)}%.</p>
            <p>Target Weight = min({number(proportionalWeight * 100)}%, {number(parameters.normalised)}% effective cap) = <strong>{number(weight * 100)}%</strong> (displayed as {percent(weight)}).</p>
          </> : <p>Excluded before proportional allocation. Target weight = <strong>0%</strong>; the score is not included in the denominator.</p>}
        </>}
      </section>{market === "india" ? <p className={pricing.basis === "limit_estimate" ? "font-semibold text-amber-800" : ""}>{pricing.label}. Used price = {number(pricing.price)}. Quoted LTP = {number(stock.ltp)}; row Limit Price = {number(stock.limitPrice)}. Neither quoted price field is replaced by this display estimate.</p> : null}<p>Total Assets = {number(totalAssets)} {market === "india" ? "INR" : "USD"}; LTP = {number(market === "india" ? stock.ltp : pricing.price)}. Unrounded weight × assets = {number(derived?.unroundedAmount)}.</p>{market === "india" ? <><p>Target Zerodha Stocks = ROUND((Target Weight × Total Assets) / Used price, 0) = ROUND({number(derived?.unroundedStocks)}, 0) = {number(derived?.stocks)}.</p><p>Target Zerodha Amount = Target Zerodha Stocks × Used price = {number(derived?.stocks)} × {number(pricing.price)} = {formatBasketDisplayCurrency(derived?.amount, "INR")}.</p></> : <><p>Target Indmoney Amount (USD) = Target Weight × Total Assets = {number(derived?.unroundedAmount)} = {formatBasketDisplayCurrency(derived?.amount, "USD")}.</p><p>Target Indmoney Stocks = Amount / Alpaca IEX LTP = {number(derived?.amount)} / {number(pricing.price)} = {number(derived?.stocks)} (fractional).</p></>}<p>{weight === 0 && market === "india" ? "Zero Target Weight makes Target Zerodha Stocks and Target Zerodha Amount zero, independently of holdings or price availability. Current holdings and sell-all action quantities remain separate. " : ""}{market === "india" ? "Amount display rounds to nearest integer; intermediate values retain full precision." : "USD display rounds to cents; intermediate values and fractional shares retain full precision."}</p><p>{market === "india" ? "ROUND uses nearest whole number, with halves away from zero. " : "Fractional shares have no one-share minimum. "}Missing assets or a usable price remain unavailable; zero is shown only when actually calculated.</p></>}</div>}{data.notes.map(note => <p key={note} className="mt-3 text-xs text-slate-600">{note}</p>)}{data.truncated ? <p role="alert">History limit reached; incomplete averages and allocations are unavailable.</p> : null}</>}<p className="mt-4 font-semibold">Display calculation only. No order quantity or amount is changed.</p></></BasketMetricPopup>;
  }
  }
  return popupContent;
  };
  return { historyReady: Boolean(data && !historyIncomplete), historyIncomplete, historyIssue: error || (historyIncomplete ? "Basket history is incomplete." : !parameters.valid ? "Review the basket parameters." : undefined), parameters, setParameters, cells, historyCell, metrics, units, headers, headersWithChurn, renderDisclosure, renderPopup, popupOpen: Boolean(activePopup), lower, upper, showAll, loading, error, indiaBasis, strategies: india?.strategies ?? us?.strategies, strategyTrades, retry: () => setRetry(value => value + 1) };
}
