'use client';

import { SortableDataTable } from "@/components/shared/SortableDataTable";
import { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { ArrowDown, ArrowUp, ChevronsUpDown, X } from 'lucide-react';

import {
  buildConsensusRows,
  buildTechnicalScanMap,
  compareSetupStocksByAction,
  extractRebalanceInputFingerprint,
  fetchAllFullRuns,
  finalActionCategoryDomId,
  getSetupStockActionClasses,
  getSetupStockGroups,
  isCompletedRebalanceRun,
  type ActionCategory,
  type SetupStockGroup,
} from '@/app/console/_components/FinalActionablesConsole';

import {
  BEARISH_SETUPS,
  BULLISH_SETUPS,
  type SetupRow,
  normalizeTechnicalSetupKey,
  technicalSetupDomId,
  type SetupTableProps,
  type SortDirection,
  type SortKey,
  type SortState,
} from '@/lib/technicalSetups';
import type { SwingTradeMarket } from '@/lib/swingTrade';
import { TradingViewSymbolLink } from '@/components/shared/TradingViewSymbolLink';
import { URLs } from '@/lib/urls';
import { apiService } from '@/services/api';
import type {
  IndMoneyUsPortfolioSnapshotDetail,
  RunResponse,
  ZerodhaPortfolioSnapshotDetail,
} from '@/types/api';

const COLUMNS: Array<{ key: SortKey; label: string; align?: 'left' | 'right' }> = [
  { key: 'setup', label: 'Setup' },
  { key: 'confidence', label: 'Confidence', align: 'right' },
  { key: 'bestUse', label: 'Best use' },
  { key: 'trigger', label: 'Entry trigger' },
  { key: 'invalidation', label: 'Invalidation' },
];

function compareRows(a: SetupRow, b: SetupRow, key: SortKey) {
  if (key === 'confidence') {
    return a.confidence - b.confidence;
  }

  return a[key].localeCompare(b[key], undefined, { sensitivity: 'base' });
}

function getPopulatedSetupRowClasses(targetTone?: 'bullish' | 'bearish') {
  if (targetTone === 'bullish') {
    return {
      row: 'bg-emerald-50/80 hover:bg-emerald-100/80',
      cell: 'text-emerald-950',
      mutedCell: 'text-emerald-900',
      scoreCell: 'text-emerald-800',
    };
  }

  if (targetTone === 'bearish') {
    return {
      row: 'bg-red-50/80 hover:bg-red-100/80',
      cell: 'text-red-950',
      mutedCell: 'text-red-900',
      scoreCell: 'text-red-800',
    };
  }

  return {
    row: 'bg-gray-50/80 hover:bg-gray-100/80',
    cell: 'text-gray-950',
    mutedCell: 'text-gray-700',
    scoreCell: 'text-gray-950',
  };
}

function getTargetRowClasses(targetTone?: 'bullish' | 'bearish') {
  if (targetTone === 'bullish') {
    return {
      row: 'bg-emerald-100 outline outline-2 outline-emerald-600 ring-2 ring-emerald-300',
      cell: 'bg-emerald-100 text-emerald-950',
      mutedCell: 'bg-emerald-100 text-emerald-900',
      scoreCell: 'bg-emerald-100 text-emerald-700',
    };
  }

  if (targetTone === 'bearish') {
    return {
      row: 'bg-red-100 outline outline-2 outline-red-600 ring-2 ring-red-300',
      cell: 'bg-red-100 text-red-950',
      mutedCell: 'bg-red-100 text-red-900',
      scoreCell: 'bg-red-100 text-red-700',
    };
  }

  return {
    row: 'bg-indigo-50 outline outline-2 outline-indigo-500 ring-2 ring-indigo-200',
    cell: 'bg-indigo-50 text-indigo-950',
    mutedCell: 'bg-indigo-50 text-indigo-900',
    scoreCell: 'bg-indigo-50 text-indigo-700',
  };
}

function SortIcon({ isActive, direction }: { isActive: boolean; direction: SortDirection }) {
  if (!isActive) {
    return <ChevronsUpDown className="size-3.5 text-gray-400" aria-hidden="true" />;
  }

  return direction === 'desc' ? (
    <ArrowDown className="size-3.5 text-indigo-600" aria-hidden="true" />
  ) : (
    <ArrowUp className="size-3.5 text-indigo-600" aria-hidden="true" />
  );
}

type SetupCountsStatus = 'loading' | 'ready' | 'error';

type SetupTableWithGroupsProps = SetupTableProps & {
  countsStatus: SetupCountsStatus;
  setupGroups: Record<string, SetupStockGroup>;
  onSetupClick: (group: SetupStockGroup) => void;
  defaultSortByStockCount?: boolean;
};

function SetupTable({
  title,
  description,
  accentClassName,
  triggerLabel,
  rows,
  targetSetup,
  targetTone,
  setupGroups,
  countsStatus,
  onSetupClick,
  defaultSortByStockCount = false,
}: SetupTableWithGroupsProps) {
  const [sort, setSort] = useState<SortState>(() => ({
    key: defaultSortByStockCount ? 'setup' : 'confidence',
    direction: 'desc',
  }));
  const targetRowRef = useRef<HTMLTableRowElement | null>(null);
  const normalizedTargetSetup = normalizeTechnicalSetupKey(targetSetup);

  const sortedRows = useMemo(() => {
    return [...rows].sort((a, b) => {
      if (defaultSortByStockCount && sort.key === 'setup') {
        const stockCountComparison =
          (setupGroups[b.setup]?.stocks.length ?? 0) - (setupGroups[a.setup]?.stocks.length ?? 0);
        if (stockCountComparison !== 0) {
          return sort.direction === 'asc' ? -stockCountComparison : stockCountComparison;
        }

        const confidenceComparison = b.confidence - a.confidence;
        if (confidenceComparison !== 0) {
          return sort.direction === 'asc' ? -confidenceComparison : confidenceComparison;
        }

        const setupComparison = a.setup.localeCompare(b.setup, undefined, { sensitivity: 'base' });
        return sort.direction === 'asc' ? -setupComparison : setupComparison;
      }

      const comparison = compareRows(a, b, sort.key);
      return sort.direction === 'asc' ? comparison : -comparison;
    });
  }, [defaultSortByStockCount, rows, setupGroups, sort]);

  useEffect(() => {
    if (!normalizedTargetSetup || !targetRowRef.current) return;

    targetRowRef.current.scrollIntoView({ block: 'center', behavior: 'smooth' });
    targetRowRef.current.focus({ preventScroll: true });
  }, [normalizedTargetSetup, sortedRows]);

  const handleSort = (key: SortKey) => {
    setSort((current) => ({
      key,
      direction: current.key === key && current.direction === 'desc' ? 'asc' : 'desc',
    }));
  };

  return (
    <section className="overflow-hidden border border-gray-200 bg-white shadow-sm">
      <div className={`border-l-4 px-5 py-4 ${accentClassName}`}>
        <h2 className="text-lg font-semibold text-gray-950">{title}</h2>
        <p className="mt-1 text-sm text-gray-600">{description}</p>
      </div>
      <div className="overflow-x-auto">
        <SortableDataTable className="min-w-full text-sm" aria-describedby={countsStatus !== 'ready' ? 'setup-counts-status' : undefined}>
          <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
            <tr>
              {COLUMNS.map((column) => {
                const label = column.key === 'trigger' ? triggerLabel : column.label;
                const isActive = sort.key === column.key;

                return (
                  <th
                    key={column.key}
                    className={`px-4 py-3 ${column.align === 'right' ? 'text-right' : ''}`}
                    aria-sort={isActive ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
                  >
                    <button
                      type="button"
                      onClick={() => handleSort(column.key)}
                      className={`inline-flex items-center gap-1.5 font-semibold hover:text-gray-900 ${
                        column.align === 'right' ? 'justify-end' : 'justify-start'
                      }`}
                    >
                      <span>{label}</span>
                      <SortIcon isActive={isActive} direction={sort.direction} />
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {sortedRows.map((row) => {
              const isTarget =
                Boolean(normalizedTargetSetup) &&
                normalizeTechnicalSetupKey(row.setup) === normalizedTargetSetup;
              const targetClasses = isTarget ? getTargetRowClasses(targetTone) : null;
              const stockCount = setupGroups[row.setup]?.stocks.length ?? 0;
              const populatedToneClasses =
                !targetClasses && stockCount > 0 ? getPopulatedSetupRowClasses(targetTone) : null;
              const baseCellClass = 'px-4 py-3';

              return (
                <tr
                  key={row.setup}
                  id={technicalSetupDomId(row.setup)}
                  ref={isTarget ? targetRowRef : null}
                  tabIndex={isTarget ? -1 : undefined}
                  aria-current={isTarget ? 'true' : undefined}
                  className={`scroll-mt-24 ${targetClasses?.row || populatedToneClasses?.row || 'hover:bg-gray-50/70'}`}
                >
                  <td
                    className={`${baseCellClass} font-semibold ${
                      targetClasses?.cell || populatedToneClasses?.cell || 'text-gray-950'
                    }`}
                  >
                    <SetupNameCell row={row} group={setupGroups[row.setup]} countsStatus={countsStatus} onSetupClick={onSetupClick} />
                  </td>
                  <td
                    className={`${baseCellClass} text-right font-semibold ${
                      targetClasses?.scoreCell || populatedToneClasses?.scoreCell || 'text-gray-950'
                    }`}
                  >
                    {row.confidence.toFixed(1)}/10
                  </td>
                  <td className={`${baseCellClass} ${targetClasses?.mutedCell || populatedToneClasses?.mutedCell || 'text-gray-700'}`}>
                    {row.bestUse}
                  </td>
                  <td className={`${baseCellClass} ${targetClasses?.mutedCell || populatedToneClasses?.mutedCell || 'text-gray-700'}`}>
                    {row.trigger}
                  </td>
                  <td className={`${baseCellClass} ${targetClasses?.mutedCell || populatedToneClasses?.mutedCell || 'text-gray-700'}`}>
                    {row.invalidation}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </SortableDataTable>
      </div>
    </section>
  );
}

function getLatestFinalActionableRuns(runs: RunResponse[], market: SwingTradeMarket) {
  const marketRuns = runs
    .filter((run) => isCompletedRebalanceRun(run, market))
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  const latestRun = marketRuns[0];
  if (!latestRun) return [];

  const latestFingerprint = extractRebalanceInputFingerprint(latestRun.prompt);
  return marketRuns.filter(
    (run) => extractRebalanceInputFingerprint(run.prompt) === latestFingerprint,
  );
}

function mergeSetupGroups(groups: Array<Record<string, SetupStockGroup>>) {
  const merged = new Map<string, Map<string, SetupStockGroup['stocks'][number]>>();

  groups.forEach((setupGroups) => {
    Object.values(setupGroups).forEach((group) => {
      const stocks = merged.get(group.setup) ?? new Map<string, SetupStockGroup['stocks'][number]>();
      group.stocks.forEach((stock) => {
        stocks.set(stock.key, stock);
      });
      merged.set(group.setup, stocks);
    });
  });

  return Array.from(merged.entries()).reduce(
    (acc, [setup, stocks]) => {
      acc[setup] = {
        setup,
        stocks: Array.from(stocks.values()).sort(compareSetupStocksByAction),
      };
      return acc;
    },
    {} as Record<string, SetupStockGroup>,
  );
}

function buildFinalActionablesSetupGroups(
  runs: RunResponse[],
  portfolioSnapshots: {
    india: ZerodhaPortfolioSnapshotDetail | null;
    us: IndMoneyUsPortfolioSnapshotDetail | null;
  },
) {
  const technicalScans = buildTechnicalScanMap(runs);
  const groupsByMarket = (['india', 'us'] as SwingTradeMarket[]).map((market) => {
    const latestRuns = getLatestFinalActionableRuns(runs, market);
    const consensus = buildConsensusRows(
      latestRuns,
      market,
      market === 'india' ? portfolioSnapshots.india : portfolioSnapshots.us,
    );
    return getSetupStockGroups(consensus, technicalScans, market);
  });

  return mergeSetupGroups(groupsByMarket);
}

const SETUP_ACTION_COUNT_ORDER: Array<{
  action: ActionCategory;
  className: string;
  label: string;
}> = [
  { action: 'Sell All', className: 'text-red-700', label: 'SellAll' },
  { action: 'Add more', className: 'text-emerald-700', label: 'Add More' },
  { action: 'Buy New', className: 'text-emerald-400', label: 'Buy New' },
  { action: 'Trim', className: 'text-red-400', label: 'Trim' },
  { action: 'Hold', className: 'text-yellow-700', label: 'Hold' },
];

function getSetupActionCounts(group: SetupStockGroup) {
  return group.stocks.reduce(
    (counts, stock) => {
      counts[stock.action] += 1;
      return counts;
    },
    {
      'Sell All': 0,
      'Add more': 0,
      Trim: 0,
      'Buy New': 0,
      Hold: 0,
    } as Record<ActionCategory, number>,
  );
}

function SetupActionCountBreakdown({ group }: { group: SetupStockGroup }) {
  const counts = getSetupActionCounts(group);
  const total = group.stocks.length;
  const breakdownLabel = SETUP_ACTION_COUNT_ORDER
    .map(({ action, label }) => `${label}: ${counts[action]}`)
    .join(', ');

  return (
    <span
      className="whitespace-nowrap"
      aria-label={`${breakdownLabel}; Total stocks: ${total}`}
      title={`${breakdownLabel}; Total stocks: ${total}`}
    >
      {' ('}
      {SETUP_ACTION_COUNT_ORDER.map(({ action, className }, index) => (
        <span key={action}>
          {index > 0 ? ', ' : ''}
          <span className={className}>{counts[action]}</span>
        </span>
      ))}
      <span> = </span>
      <span>{total}</span>
      <span>)</span>
    </span>
  );
}

function SetupNameCell({
  row,
  group,
  countsStatus,
  onSetupClick,
}: {
  row: SetupRow;
  group?: SetupStockGroup;
  countsStatus: SetupCountsStatus;
  onSetupClick: (group: SetupStockGroup) => void;
}) {
  if (countsStatus === 'loading') {
    return <span>{row.setup}</span>;
  }

  if (countsStatus === 'error') {
    return <span>{row.setup} (Unavailable)</span>;
  }

  if (!group?.stocks.length) {
    return <span>{row.setup} (0)</span>;
  }

  return (
    <button
      type="button"
      className="text-left underline-offset-4 transition hover:text-blue-700 hover:underline focus:outline-none focus:ring-2 focus:ring-blue-500"
      onClick={() => onSetupClick(group)}
    >
      <span>{row.setup}</span>
      <SetupActionCountBreakdown group={group} />
    </button>
  );
}


function getFinalActionablesHref(stock: SetupStockGroup['stocks'][number]) {
  const baseHref = stock.market === 'india'
    ? URLs.routes.console.zerodhaFinalActionables()
    : URLs.routes.console.indmoneyUsFinalActionables();

  return `${baseHref}#${finalActionCategoryDomId(stock.action)}`;
}

function getActionLabel(action: ActionCategory) {
  return action === 'Add more' ? 'Add More' : action;
}

function SetupStocksModal({ group, onClose }: { group: SetupStockGroup | null; onClose: () => void }) {
  if (!group) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="setup-stocks-modal-title"
      onClick={onClose}
    >
      <div
        className="max-h-[85vh] w-full max-w-4xl overflow-hidden rounded-2xl bg-white shadow-xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-gray-200 px-5 py-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-gray-500">Technical setup stocks</p>
            <h2 id="setup-stocks-modal-title" className="mt-1 text-lg font-semibold text-gray-950">
              {group.setup} ({group.stocks.length})
            </h2>
          </div>
          <button
            type="button"
            className="rounded-full p-1 text-gray-500 transition hover:bg-gray-100 hover:text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500"
            onClick={onClose}
            aria-label="Close setup stocks popup"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
        <div className="overflow-auto p-5">
          <SortableDataTable className="min-w-full text-sm">
            <thead>
              <tr className="border-b border-gray-200 bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
                <th className="px-3 py-2 font-semibold">Name</th>
                <th className="px-3 py-2 font-semibold">Current Units</th>
                <th className="px-3 py-2 font-semibold">Current Value</th>
                <th className="px-3 py-2 font-semibold">Action Suggested in Rebalance</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {group.stocks.map((stock) => {
                const actionClasses = getSetupStockActionClasses(stock.action);

                return (
                  <tr key={stock.key} className={actionClasses.row}>
                    <td className={`whitespace-nowrap px-3 py-2 font-medium ${actionClasses.nameCell}`}>
                      <TradingViewSymbolLink
                        symbol={stock.symbol || stock.name}
                        market={stock.market}
                        exchange={stock.exchange}
                        className="underline-offset-4 hover:text-blue-700 hover:underline"
                      >
                        {stock.name}
                      </TradingViewSymbolLink>
                    </td>
                    <td className={`whitespace-nowrap px-3 py-2 ${actionClasses.cell}`}>
                      {stock.currentUnits}
                    </td>
                    <td className={`whitespace-nowrap px-3 py-2 ${actionClasses.cell}`}>
                      {stock.currentValue}
                    </td>
                    <td className={`whitespace-nowrap px-3 py-2 font-medium ${actionClasses.cell}`}>
                      <Link
                        href={getFinalActionablesHref(stock)}
                        className="underline-offset-4 transition hover:text-blue-700 hover:underline focus:outline-none focus:ring-2 focus:ring-blue-500"
                        onClick={onClose}
                      >
                        {getActionLabel(stock.action)}
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </SortableDataTable>
        </div>
      </div>
    </div>
  );
}

function readTargetSetupFromLocation() {
  if (typeof window === 'undefined') return null;
  return new URLSearchParams(window.location.search).get('setup');
}

export default function TechnicalSetupsPage() {
  const [view, setView] = useState<'comparison' | 'guidance'>('comparison');
  const comparisonTabRef = useRef<HTMLButtonElement>(null);
  const guidanceTabRef = useRef<HTMLButtonElement>(null);
  const comparisonFocusRef = useRef<HTMLElement | null>(null);
  const [targetSetup] = useState<string | null>(() => readTargetSetupFromLocation());
  const [countsStatus, setCountsStatus] = useState<SetupCountsStatus>('loading');
  const [countsError, setCountsError] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [setupGroups, setSetupGroups] = useState<Record<string, SetupStockGroup>>({});
  const [selectedSetupGroup, setSelectedSetupGroup] = useState<SetupStockGroup | null>(null);

  useEffect(() => {
    let ignore = false;

    Promise.all([
      fetchAllFullRuns(),
      apiService.zerodhaPortfolioOverview(),
      apiService.indmoneyUsPortfolioOverview(),
    ])
      .then(([runs, zerodhaOverview, indmoneyOverview]) => {
        if (!ignore) {
          setSetupGroups(buildFinalActionablesSetupGroups(runs, {
            india: zerodhaOverview.latest,
            us: indmoneyOverview.latest,
          }));
          setCountsStatus('ready');
          setCountsError(null);
        }
      })
      .catch((error: unknown) => {
        console.warn('Failed to load final actionables setup counts:', error);
        if (!ignore) {
          setCountsStatus('error');
          setCountsError(error instanceof Error ? error.message : 'Unable to load run history or portfolio snapshots.');
        }
      });

    return () => {
      ignore = true;
    };
  }, [loadAttempt]);

  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm font-semibold uppercase tracking-[0.24em] text-indigo-600">Technical setups</p>
        <h1 className="mt-2 text-2xl font-semibold text-gray-950">Technical Setups</h1>
      </div>

      <div className="space-y-4 rounded-xl border border-gray-200 bg-gray-50 p-3 sm:p-4">
        <div role="tablist" aria-label="Technical setup views" className="flex flex-wrap gap-2">
          {(['comparison', 'guidance'] as const).map((tab) => (
            <button
              key={tab}
              ref={tab === 'comparison' ? comparisonTabRef : guidanceTabRef}
              id={`setup-${tab}-tab`}
              role="tab"
              type="button"
              aria-selected={view === tab}
              aria-controls={`setup-${tab}-panel`}
              tabIndex={view === tab ? 0 : -1}
              className={`rounded-lg px-3 py-2 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-violet-600 ${view === tab ? 'bg-violet-600 text-white' : 'bg-violet-100 text-violet-900 hover:bg-violet-200'}`}
              onClick={() => setView(tab)}
              onKeyDown={(event) => {
                if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
                event.preventDefault();
                const next = event.key === 'Home' ? 'comparison' : event.key === 'End' ? 'guidance' : tab === 'comparison' ? 'guidance' : 'comparison';
                setView(next);
                (next === 'comparison' ? comparisonTabRef : guidanceTabRef).current?.focus();
              }}
            >
              {tab === 'comparison' ? 'Setup comparison' : 'Sorting guidance'}
            </button>
          ))}
        </div>

        <div
          id="setup-comparison-panel"
          role="tabpanel"
          aria-labelledby="setup-comparison-tab"
          hidden={view !== 'comparison'}
          className="space-y-4"
          onFocusCapture={(event) => { comparisonFocusRef.current = event.target as HTMLElement; }}
        >
          {countsStatus === 'loading' ? (
            <p id="setup-counts-status" role="status" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-950">Loading setup counts from run history and portfolio snapshots. No count is inferred as zero.</p>
          ) : null}
          {countsStatus === 'error' ? (
            <div id="setup-counts-status" role="alert" className="space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
              <p className="font-semibold">Setup counts are unavailable. They have not been reported as zero.</p>
              <p>{countsError}</p>
              <button
                type="button"
                className="rounded-md border border-amber-500 px-3 py-1.5 font-semibold hover:bg-amber-100"
                onClick={() => {
                  setCountsStatus('loading');
                  setCountsError(null);
                  setLoadAttempt((attempt) => attempt + 1);
                }}
              >
                Retry counts
              </button>
            </div>
          ) : null}

          <SetupTable
            title="Bullish Setups"
            description="Long-entry and continuation structures sorted by stock count, then confidence score."
            accentClassName="border-emerald-500 bg-emerald-50/50"
            triggerLabel="Entry trigger"
            rows={BULLISH_SETUPS}
            targetSetup={targetSetup}
            targetTone="bullish"
            setupGroups={setupGroups}
            countsStatus={countsStatus}
            onSetupClick={setSelectedSetupGroup}
            defaultSortByStockCount
          />

          <SetupTable
            title="Bearish / Sell-Trim Setups"
            description="Exit, trim, and downside-continuation structures sorted by confidence score."
            accentClassName="border-red-500 bg-red-50/50"
            triggerLabel="Sell / trim trigger"
            rows={BEARISH_SETUPS}
            targetSetup={targetSetup}
            targetTone="bearish"
            setupGroups={setupGroups}
            countsStatus={countsStatus}
            onSetupClick={setSelectedSetupGroup}
          />
        </div>

        <div id="setup-guidance-panel" role="tabpanel" aria-labelledby="setup-guidance-tab" hidden={view !== 'guidance'} className="space-y-4">
          <button
            type="button"
            className="rounded-lg border border-violet-200 bg-white px-3 py-2 text-sm font-semibold text-violet-900 hover:bg-violet-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-violet-600"
            onClick={() => {
              setView('comparison');
              requestAnimationFrame(() => {
                const previous = comparisonFocusRef.current;
                (previous?.isConnected ? previous : comparisonTabRef.current)?.focus();
              });
            }}
          >
            Return to Setup comparison
          </button>
          <dl className="divide-y divide-gray-100 overflow-hidden rounded-lg border border-gray-200 bg-white text-sm">
            {[
              ['Bullish defaults', 'Highest stock count, then highest confidence, then alphabetical'],
              ['Bearish defaults', 'Highest confidence first'],
              ['Column headers', 'Toggle descending and ascending order'],
              ['Action context', 'SellAll, Add More, Buy New, Trim, Hold'],
            ].map(([label, value]) => (
              <div key={label} className="grid gap-1 px-4 py-3 sm:grid-cols-[minmax(12rem,1fr)_2fr] sm:gap-4">
                <dt className="font-semibold text-gray-950">{label}</dt>
                <dd className="text-gray-700">{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>

      <SetupStocksModal
        group={selectedSetupGroup}
        onClose={() => setSelectedSetupGroup(null)}
      />
    </div>
  );
}
