"use client";

import { RefreshBoard } from "./_components/RefreshBoard";
import { DashboardPreferences, useDashboardPreference } from "./preferences";
import dynamic from "next/dynamic";
import { LazyMount } from "@/components/shared/LazyMount";
import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { Eye, EyeOff, Info, RefreshCw, Star } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAuth } from "@/hooks/useAuth";
import { SidebarPolicyContext } from "@/hooks/useSidebarPolicy";
import { fetchReferenceQuote } from "@/hooks/useRebalanceCostQuote";
import { validDashboardFxRate } from "@/lib/fxPresentation";
import type { BullpenPositionsResponse } from "@/lib/bullpenPositions";
import { URLs } from "@/lib/urls";
import { apiService } from "@/services/api";
import { formatUsd, formatTs } from "./_components/dashboardOverviewUtils";
import { dataAge } from "./_components/TotalDataStatus";
import { usePortfolioSnapshotUpdates } from "./_components/usePortfolioSnapshotUpdates";
import {
  balanceTotal,
  bullpenBalance,
  indiaBalance,
  labels,
  mergeBalances,
  readBalance,
  saveBalance,
  usBalance,
  visibleSources,
  type Amount,
  type Balance,
  type Fx,
  type Source,
} from "./_components/dashboardBalances";

const DashboardDetailDialog = dynamic(() => import("./_components/DashboardDetailDialog"));
const MarketReview = dynamic(() => import("./market-review/MarketReview"));
const ExitNotifications = dynamic(() => import("../_components/broker/ExitScans").then(module => module.ExitNotifications));

const PortfolioDistributions = dynamic(
  () => import("./distributions/PortfolioDistributions"),
);
const PortfolioMarketPerformance = dynamic(
  () => import("./performance/PortfolioMarketPerformance"),
);

async function fetchBullpenPositions(
  forceFresh = false,
): Promise<BullpenPositionsResponse> {
  const params = new URLSearchParams({
    caller_source: forceFresh ? "ui-dashboard-refresh" : "ui-passive-refresh",
    max_age_seconds: forceFresh ? "0" : "20",
    request_id: crypto.randomUUID(),
  });
  params.set(forceFresh ? "force_fresh" : "passive", "true");
  const response = await fetch(`/api/bullpen-ai/positions?${params}`, {
    cache: "no-store",
    credentials: "same-origin",
    headers: { "Cache-Control": "no-cache" },
  });
  if (!response.ok) {
    const message = await response.text();
    throw new Error(message || "Failed to load Bullpen wallet positions.");
  }

  return (await response.json()) as BullpenPositionsResponse;
}

const historyLinks = {
  zerodha: "/console/zerodha#saved-portfolio-snapshots",
  indmoney: "/console/indmoney-us#us-snapshot-panel-saved",
};

const explanations = {
  zerodha:
    "Portfolio is the saved Kite equity holdings value, including T1 shares. Cash is the available margin.",
  indmoney:
    "Portfolio is the saved holdings value. Cash is the wallet balance from the latest import that reports it.",
  bullpen:
    "Portfolio includes active and claimable positions. The wallet total includes cash once.",
};

async function loadBalance(
  source: Source,
  forceFresh: boolean,
): Promise<{ balance: Balance; capturedAt?: string; observedIndmoneyRevision?: number }> {
  switch (source) {
    case "zerodha": {
      const overview = await apiService.zerodhaPortfolioOverview();
      return { balance: indiaBalance(overview), capturedAt: overview.latest?.captured_at };
    }
    case "indmoney": {
      const overview = await apiService.indmoneyUsPortfolioOverview();
      // The initial overview already includes saved revision IDs. Avoid a
      // second identical read when the first revision notification arrives.
      return {
        balance: usBalance(overview),
        observedIndmoneyRevision: Math.max(0, overview.latest?.id ?? 0, ...overview.history.map(row => row.id)),
      };
    }
    case "bullpen":
      return { balance: bullpenBalance(await fetchBullpenPositions(forceFresh)) };
  }
}

type Row = {
  balance: Balance;
  status: "loading" | "saved" | "failed" | "empty";
};
type Rows = Partial<Record<Source, Row>>;
type BalanceRefresh = {
  forceFresh?: boolean;
  kiteCapture?: string;
  indmoneyRevision?: number;
};

function Board({
  userId,
  sources,
  initialFx,
}: {
  userId: number;
  sources: Source[];
  initialFx: Fx | null;
}) {
  const [rows, setRows] = useState<Rows>(() =>
    Object.fromEntries(
      sources.map((source) => [
        source,
        { balance: readBalance(userId, source), status: "loading" },
      ]),
    ),
  );
  const [fx, setFx] = useState(initialFx);
  const [reference, setReference] = useState<Awaited<
    ReturnType<typeof fetchReferenceQuote>
  > | null>(null);
  const [refreshingFx, setRefreshingFx] = useState(false);
  const [distributionRefresh, setDistributionRefresh] = useState(0);
  const [distributionsRequested, setDistributionsRequested] = useState(false);
  const [savedTab, setTab] = useDashboardPreference<string>("tab", "overview", [
    "overview",
    "market-review",
    "notifications",
  ]);
  const [urlTab, setUrlTab] = useState<string | null>(null);
  useEffect(() => {
    const sync = () => {
      const raw = new URLSearchParams(window.location.search).get("tab");
      const selected = (raw === "market-review" || raw === "notifications") ? raw : raw ? "overview" : null;
      setUrlTab(selected);
      if (selected) setTab(selected);
    };
    sync();
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, [setTab]);
  const tab = urlTab ?? savedTab;
  const watchKite = tab === "overview" && sources.includes("zerodha");
  const watchIndmoney = tab === "overview" && sources.includes("indmoney");
  const { kiteSnapshotAt, observeKiteSnapshot, indmoneyRevision } =
    usePortfolioSnapshotUpdates(watchKite, watchIndmoney);
  const changeTab = (value: string) => {
    setUrlTab(value);
    setTab(value);
    const url = new URL(window.location.href);
    if (value === "market-review" || value === "notifications") url.searchParams.set("tab", value);
    else {
      url.searchParams.delete("tab");
      url.searchParams.delete("date");
    }
    window.history.replaceState(window.history.state, "", url);
  };
  const [balanceDetail, setBalanceDetail] = useState<{source: Source; trigger: HTMLElement} | null>(null);
  const hasEquities = sources.includes("zerodha") || sources.includes("indmoney");
  const hasDistributions =
    process.env.NEXT_PUBLIC_DASHBOARD_DISTRIBUTIONS !== "false" &&
    hasEquities;
  const [showNumbers, setShowNumbers] = useDashboardPreference<boolean>(
    "numbers",
    true,
  );
  const [cash, setCash] = useDashboardPreference<boolean>("cash", true);
  const [sourceOpen, setSourceOpen] = useDashboardPreference<boolean>(
    "sourcesOpen",
    false,
  );
  const [mathOpen, setMathOpen] = useDashboardPreference<boolean>(
    "mathOpen",
    false,
  );
  const [sortKey, setSortKey] = useDashboardPreference<string>(
    "sourceSort",
    "",
  );
  const [column, direction] = sortKey.split("-");
  const inFlight = useRef(new Set<Source | "fx">());
  const mounted = useRef(false);
  const kiteBalanceCapturedAt = useRef(-Infinity);
  const indmoneyBalanceRevision = useRef(0);
  const needsFx = sources.some((source) => source !== "zerodha");

  const refreshRow = useCallback(
    async (source: Source, {forceFresh = false, kiteCapture, indmoneyRevision}: BalanceRefresh = {}) => {
      const minimumCapture = kiteCapture ? Date.parse(kiteCapture) : null;
      const background = minimumCapture !== null || indmoneyRevision !== undefined;
      if (minimumCapture !== null && kiteBalanceCapturedAt.current >= minimumCapture) return true;
      if (indmoneyRevision !== undefined && indmoneyBalanceRevision.current >= indmoneyRevision) return true;
      if (inFlight.current.has(source)) return;
      inFlight.current.add(source);
      if (!background) {
        setRows((current) => ({
          ...current,
          [source]: { ...current[source]!, status: "loading" },
        }));
      }
      try {
        const { balance: incoming, capturedAt, observedIndmoneyRevision } = await loadBalance(source, forceFresh);
        if (!mounted.current) return;
        const captured = Date.parse(capturedAt ?? "");
        if (minimumCapture !== null && !(captured >= minimumCapture)) return false;
        if (Number.isFinite(captured)) kiteBalanceCapturedAt.current = captured;
        if (source === "indmoney") indmoneyBalanceRevision.current = Math.max(
          indmoneyBalanceRevision.current, observedIndmoneyRevision ?? 0, indmoneyRevision ?? 0,
        );
        const hasValues = Object.values(incoming).some(Boolean);
        if (hasValues) saveBalance(userId, source, incoming);
        setRows((current) => ({
          ...current,
          [source]: {
            balance: mergeBalances(current[source]!.balance, incoming),
            status: hasValues ? "saved" : "empty",
          },
        }));
        return true;
      } catch {
        if (mounted.current && !background)
          setRows((current) => ({
            ...current,
            [source]: { ...current[source]!, status: "failed" },
          }));
        return false;
      } finally {
        inFlight.current.delete(source);
      }
    },
    [userId],
  );

  const refreshFx = useCallback(
    async (bootstrap?: Fx | null) => {
      if (!needsFx || inFlight.current.has("fx")) return;
      inFlight.current.add("fx");
      setRefreshingFx(true);
      try {
        let quote = bootstrap;
        if (!quote) {
          try {
            quote = await apiService.get<Fx>(URLs.dashboard.fx(), {
              cache: "no-store",
            });
          } catch {
            /* Use the last published reference if the backend is unreachable. */
          }
        }
        if (!mounted.current) return;
        if (quote?.value && quote.as_of) {
          const next = quote;
          setFx((previous) =>
            !previous?.as_of ||
            Date.parse(next.as_of!) >= Date.parse(previous.as_of)
              ? next
              : previous,
          );
        }
        if (!validDashboardFxRate(quote ?? null)) {
          const published = await fetchReferenceQuote();
          if (mounted.current) setReference(published);
        }
      } finally {
        inFlight.current.delete("fx");
        if (mounted.current) setRefreshingFx(false);
      }
    },
    [needsFx],
  );

  // The parent remounts this board when the account or its enabled source list changes.
  const initialSources = useRef(sources);
  useEffect(() => {
    mounted.current = true;
    for (const source of initialSources.current) void refreshRow(source);
    void refreshFx(initialFx);
    return () => {
      mounted.current = false;
    };
  }, [refreshRow, refreshFx, initialFx]);

  const followSavedBalance = useCallback((source: "zerodha" | "indmoney", revision: BalanceRefresh) => {
    let stopped = false;
    let timer: number | undefined;

    async function refreshBalance(attempt = 0) {
      const refreshed = await refreshRow(source, revision);
      if (!stopped && !refreshed) {
        timer = window.setTimeout(
          () => void refreshBalance(attempt + 1),
          1_000 * 2 ** Math.min(attempt, 5),
        );
      }
    }

    void refreshBalance();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [refreshRow]);

  useEffect(() => {
    if (watchKite && kiteSnapshotAt) return followSavedBalance("zerodha", {kiteCapture: kiteSnapshotAt});
  }, [followSavedBalance, kiteSnapshotAt, watchKite]);

  useEffect(() => {
    if (watchIndmoney && indmoneyRevision !== null) return followSavedBalance("indmoney", {indmoneyRevision});
  }, [followSavedBalance, indmoneyRevision, watchIndmoney]);

  const fxRate = validDashboardFxRate(fx);
  const stale =
    fx?.value && fx.value > 0 && fx.as_of
      ? { rate: fx.value, date: fx.as_of, source: fx.source }
      : null;
  const estimate =
    stale &&
    (!reference || Date.parse(stale.date) >= Date.parse(reference.date))
      ? stale
      : reference;
  const rate = fxRate ?? estimate?.rate ?? null;
  const money = (value: number | null, currency: "INR" | "USD") => {
    if (value == null) return "—";
    const formatted =
      currency === "USD"
        ? formatUsd(value)
        : "₹" +
          (value / 100000).toLocaleString("en-IN", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
          }) +
          "L";
    return showNumbers ? formatted : formatted.replace(/\p{N}/gu, "*");
  };
  const currency = (source: Source) => (source === "zerodha" ? "INR" : "USD");
  const busy =
    refreshingFx ||
    sources.some((source) => rows[source]?.status === "loading");
  const shownTotal = (b: Balance) =>
    cash ? balanceTotal(b) : (b.portfolio?.value ?? null);
  const allKnown =
    sources.length > 0 &&
    sources.every((source) => shownTotal(rows[source]!.balance) !== null);
  const sum = (keys: Source[]) =>
    keys.reduce(
      (value, key) => value + (shownTotal(rows[key]!.balance) ?? 0),
      0,
    );
  const domestic = sources.filter((source) => source === "zerodha");
  const foreign = sources.filter((source) => source !== "zerodha");
  const totals = [
    domestic.length ? money(sum(domestic), "INR") : null,
    foreign.length ? money(sum(foreign), "USD") : null,
  ]
    .filter(Boolean)
    .join(" + ");
  const combined =
    allKnown && (!needsFx || rate != null)
      ? sum(domestic) + sum(foreign) * (rate ?? 0)
      : null;
  const fields = (row: Row) =>
    [row.balance.portfolio, row.balance.cash, row.balance.wallet].filter(
      (a): a is Amount => !!a,
    );
  const statusText = (row: Row) => {
    const known = fields(row).length > 0;
    if (row.status === "failed")
      return known
        ? "Refresh failed · Last-known values shown"
        : "Couldn’t load saved balances";
    if (row.status === "loading")
      return known
        ? "Refreshing · Last-known values shown"
        : "Loading saved balances…";
    if (row.status === "empty")
      return known ? "Last-known values shown" : "No saved balances available";
    return "Saved snapshot available";
  };
  const capture = (at: string) => (
    <time dateTime={at} title={formatTs(at)}>
      {formatTs(at)} IST
    </time>
  );
  const breakdown = (source: Source, balance: Balance) => (
    <div className="space-y-1 text-xs text-slate-600">
      {(["portfolio", "cash"] as const)
        .filter((k) => cash || k !== "cash")
        .map((key) => (
          <p key={key}>
            {key === "cash" ? "Cash" : "Portfolio"} ·{" "}
            {money(balance[key]?.value ?? null, currency(source))}
            {balance[key] && <> · {capture(balance[key].at)}</>}
          </p>
        ))}
    </div>
  );
  const tableStyle =
    "w-full min-w-[560px] text-left text-sm [&_th]:px-4 [&_th]:py-2 [&_td]:px-4 [&_td]:py-3 [&_td]:align-top";
  const distributions = (
    <PortfolioDistributions
      india={sources.includes("zerodha")}
      us={sources.includes("indmoney")}
      fx={rate}
      fxAt={fxRate ? (fx?.as_of ?? null) : (estimate?.date ?? null)}
      visible={showNumbers}
      refresh={distributionRefresh}
      kiteSnapshotAt={kiteSnapshotAt}
      indmoneyRevision={indmoneyRevision}
      cash={cash}
      setCash={setCash}
    />
  );

  return (
    <section
      className="rounded-3xl border border-teal-100 bg-[#f3f8f7] p-4 text-slate-950 shadow-sm dark:border-border dark:bg-card dark:text-card-foreground sm:p-5"
      data-performance-usable="dashboard-summary"
    >
      {balanceDetail && <DashboardDetailDialog title={labels[balanceDetail.source]+" balance details"}
        description={explanations[balanceDetail.source]} trigger={balanceDetail.trigger}
        onClose={() => setBalanceDetail(null)} overlay="fixed inset-0 z-50 bg-slate-950/50"
        panel="fixed left-1/2 top-1/2 z-50 w-[calc(100%-2rem)] max-w-sm -translate-x-1/2 -translate-y-1/2 rounded-2xl bg-white p-5 text-slate-950 shadow-xl"
        closeClass="rounded-md border px-3 py-2 text-sm font-semibold" />}
      <div className="mb-3 flex flex-wrap items-start gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">Dashboard</h1>
        {tab === "overview" && <>
          <Button
            type="button"
            variant="outline"
            size="icon"
            aria-label={
              showNumbers
                ? "Hide investment numbers"
                : "Show investment numbers"
            }
            aria-pressed={showNumbers}
            onClick={() => setShowNumbers(!showNumbers)}
          >
            {showNumbers ? <EyeOff /> : <Eye />}
          </Button>
          <RefreshBoard india={sources.includes("zerodha")} us={sources.includes("indmoney")}
            onKiteSnapshotSaved={observeKiteSnapshot}
            disabled={busy || !sources.length} reload={async () => {
              const results = await Promise.all([...sources.map(source => refreshRow(source, {forceFresh: true})), refreshFx()]);
              if (mounted.current) setDistributionRefresh(n => n + 1);
              if (results.includes(false)) throw new Error("Balance reload failed");
            }} />
        </>}
      </div>
      <Tabs value={tab} onValueChange={changeTab} className="gap-3">
        <TabsList
          aria-label="Portfolio overview details"
          className="flex h-auto w-fit max-w-full flex-wrap justify-start gap-1 bg-transparent p-0"
        >
          {[
            ["overview", "Overview"],

            ["market-review", "Today's Market Review"],
            ["notifications", "Notifications 🔔"],
          ].map(([id, label]) => (
            <TabsTrigger
              key={id}
              value={id}
              className="rounded-lg bg-[#deebe8] px-3 py-2 text-xs normal-case tracking-normal text-slate-700 data-active:bg-[#193e48] hover:bg-[#c8dcd8] hover:text-slate-700 data-active:text-white data-active:hover:bg-[#295563] data-active:hover:text-white dark:bg-muted dark:text-muted-foreground dark:hover:bg-accent dark:hover:text-accent-foreground dark:data-active:bg-[#193e48] dark:data-active:text-white dark:data-active:hover:bg-[#295563] dark:data-active:hover:text-white"
            >
              {label}
              {id === "market-review" && (
                <Star
                  aria-hidden="true"
                  className="size-3 self-start fill-amber-300 text-amber-500"
                />
              )}
            </TabsTrigger>
          ))}
        </TabsList>
        {tab === "market-review" && (
          <TabsContent value="market-review">
            <MarketReview />
          </TabsContent>
        )}
        {tab === "notifications" && <TabsContent value="notifications"><ExitNotifications /></TabsContent>}
        <TabsContent value="overview" className="space-y-3">
          {tab === "overview" && hasEquities && (
            <PortfolioMarketPerformance
              india={sources.includes("zerodha")}
              us={sources.includes("indmoney")}
              visible={showNumbers}
              refresh={distributionRefresh}
              kiteSnapshotAt={kiteSnapshotAt}
              indmoneyRevision={indmoneyRevision}
            />
          )}
          {hasDistributions && (distributionsRequested ? distributions : (
            <LazyMount
              rootMargin="160px"
              deferUntilScroll
              fallback={
                <Button type="button" variant="outline" onClick={() => setDistributionsRequested(true)}>
                  Show portfolio distributions
                </Button>
              }
            >
              {distributions}
            </LazyMount>
          ))}
          <details
            open={sourceOpen}
            onToggle={(e) => setSourceOpen(e.currentTarget.open)}
            className="rounded-xl border border-teal-100 bg-white p-4"
          >
            <summary className="cursor-pointer font-semibold">
              Broker balances and snapshot freshness
            </summary>
            <div
              className="overflow-x-auto rounded-xl border border-teal-100 bg-white"
              role="region"
              aria-label="Broker balances and freshness"
              tabIndex={0}
            >
              <SortableDataTable
                className={tableStyle}
                sortState={
                  direction === "asc" || direction === "desc"
                    ? { column, direction }
                    : null
                }
                onSortChange={(v) =>
                  setSortKey(v ? v.column + "-" + v.direction : "")
                }
              >
                <thead className="bg-slate-50 text-xs text-slate-600">
                  <tr>
                    {[
                      "Source",
                      cash ? "Market value + cash" : "Market value",
                      "Snapshot age",
                    ].map((h) => (
                      <th key={h} scope="col">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {sources.map((source) => {
                    const row = rows[source]!;
                    const total = shownTotal(row.balance);
                    const times = fields(row).map((a) => Date.parse(a.at));
                    const latest = times.length ? Math.max(...times) : null;
                    const mixed =
                      times.length > 1 && Math.min(...times) !== latest;
                    return (
                      <tr key={source}>
                        <th scope="row">
                          <div className="flex items-center gap-2">
                            {source === "zerodha" ? "India" : labels[source]}
                            <button type="button" className="rounded p-1" aria-haspopup="dialog"
                              aria-label={`${labels[source]} balance details`}
                              onClick={event => setBalanceDetail({source, trigger:event.currentTarget})}>
                              <Info className="size-4" />
                            </button>
                            <button
                              type="button"
                              aria-label={`Refresh ${labels[source]}`}
                              disabled={row.status === "loading"}
                              onClick={() => void refreshRow(source, {forceFresh: true})}
                              className="rounded p-1 text-slate-600"
                            >
                              <RefreshCw
                                className={
                                  row.status === "loading"
                                    ? "size-4 animate-spin"
                                    : "size-4"
                                }
                              />
                            </button>
                          </div>
                          {source !== "bullpen" && (
                            <a
                              className="text-xs font-normal text-slate-600 underline"
                              href={historyLinks[source]}
                            >
                              Saved history
                            </a>
                          )}
                        </th>
                        <td>
                          <p className="font-semibold">
                            {total === null
                              ? "Total unavailable"
                              : money(total, currency(source))}
                          </p>
                          {source !== "zerodha" && fxRate && total != null ? (
                            <p className="text-xs">
                              {money(total * fxRate, "INR")}
                            </p>
                          ) : null}
                          {breakdown(source, row.balance)}
                          <p
                            className="mt-1 text-xs text-slate-600"
                            role="status"
                          >
                            {statusText(row)}
                          </p>
                        </td>
                        <td className="text-xs text-slate-600">
                          {latest != null ? (
                            <>
                              {dataAge(latest)}
                              <br />
                              {capture(new Date(latest).toISOString())}
                            </>
                          ) : (
                            "—"
                          )}
                          {mixed && (
                            <p>Components have different capture times.</p>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </SortableDataTable>
            </div>
            <p className="mt-3 text-sm text-slate-600">
              Refresh Portfolios reloads balances after the broker snapshot steps.{needsFx && " It also checks the USD/INR rate."}
              {sources.includes("bullpen") &&
                " Bullpen requests a fresh wallet read."}{" "}
              Each amount shows its capture time.
            </p>
          </details>
          {!sources.length && (
            <p className="mt-3 text-sm">
              No portfolio sources are enabled for this account.
            </p>
          )}
          {sources.length > 0 &&
            (sources.includes("bullpen") ||
              !hasDistributions ||
              sourceOpen) && (
              <div className="mt-3 border-t border-teal-100 pt-3">
                <div className="flex flex-wrap items-baseline gap-3">
                  <span className="text-sm font-semibold text-slate-600">
                    Combined broker market value{cash ? " + cash" : ""}
                  </span>
                  <strong>
                    {combined != null
                      ? money(combined, "INR")
                      : allKnown
                        ? totals
                        : "Incomplete total"}
                  </strong>
                  {combined !== null && needsFx && !fxRate && (
                    <span className="text-xs">Estimated INR</span>
                  )}
                </div>
                <p className="mt-1 text-xs text-slate-600">
                  {sources.map((s) => labels[s]).join(" + ")}
                  {allKnown && foreign.length > 0 ? ` · ${totals}` : ""}
                </p>
                <details
                  open={mathOpen}
                  onToggle={(e) => setMathOpen(e.currentTarget.open)}
                  className="mt-2 text-xs text-slate-600"
                >
                  <summary className="cursor-pointer underline">
                    How portfolio totals are calculated
                  </summary>
                  <p className="mt-2">
                    Each total uses the latest saved market value
                    {cash ? " and cash" : ""}. The combined total includes the
                    enabled sources shown above. Each component keeps its
                    original capture time.
                  </p>
                </details>
              </div>
            )}
        </TabsContent>
      </Tabs>
    </section>
  );
}

export function DashboardPageClient({
  initialFx = null,
}: {
  initialFx?: Fx | null;
}) {
  const { user } = useAuth();
  const policy = useContext(SidebarPolicyContext);
  if (!policy || !user)
    return (
      <div role="status">
        {policy === null
          ? "Portfolio visibility settings are unavailable."
          : "Loading dashboard…"}
      </div>
    );
  const sources = visibleSources(policy, user.role);
  return (
    <DashboardPreferences key={user.id} owner={user.id}>
      <Board
        key={`${user.id}:${sources.join(",")}`}
        userId={user.id}
        sources={sources}
        initialFx={initialFx}
      />
    </DashboardPreferences>
  );
}
