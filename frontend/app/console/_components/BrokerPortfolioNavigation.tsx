'use client';

import { type ReactNode, useEffect, useRef } from 'react';

export type BrokerMarket = 'zerodha' | 'indmoneyUs';
export type BrokerPortfolioDestination = 'rebalance' | 'portfolio' | 'trades' | 'analytics' | 'exit' | 'others';

/**
 * The same market-specific navigation shell is used on the portfolio's hash
 * views and its two standalone pages. Keep the native fragment links on the
 * landing page (including any query string) and use explicit market URLs from
 * the standalone pages. No workflow state or strategy preferences live here.
 */
export function BrokerPortfolioNavigation({ market, active, strategyMenu }: {
  market: BrokerMarket;
  active: BrokerPortfolioDestination;
  strategyMenu?: ReactNode;
}) {
  const broker = market === 'zerodha' ? 'Zerodha' : 'IndMoney';
  const base = market === 'zerodha' ? '/console/zerodha' : '/console/indmoney-us';
  const fragmentBase = active === 'trades' || active === 'analytics' ? base : '';
  const tabs: { id: BrokerPortfolioDestination; label: string; href: string }[] = [
    { id: 'rebalance', label: 'Rebalance', href: fragmentBase + (market === 'zerodha' ? '#india-workflow' : '#us-workflow') },
    { id: 'portfolio', label: `My ${broker} Portfolio`, href: fragmentBase + '#broker-portfolio' },
    { id: 'trades', label: 'Executed trades', href: base + '/trades' },
    { id: 'analytics', label: 'Strategy Analytics', href: base + '/strategy-analytics' },
    { id: 'exit', label: 'Exit Scans', href: fragmentBase + '#exit-scans' },
    { id: 'others', label: 'Others', href: fragmentBase + '#gpt-screener-output' },
  ];
  const strip = useRef<HTMLDivElement>(null);
  const selected = useRef<HTMLAnchorElement>(null);
  const hasStrategyMenu = active === 'rebalance' && Boolean(strategyMenu);

  // The existing narrow-screen strip scrolls horizontally. Reveal its active
  // link on direct entry, history navigation and resize without scrolling
  // the document or moving focus. A wrapping strip (mobile PR) needs no scroll.
  useEffect(() => {
    const row = strip.current;
    const link = selected.current;
    if (!row || !link) return;
    const reveal = () => {
      if (row.scrollWidth <= row.clientWidth) return;
      const bounds = row.getBoundingClientRect();
      const current = link.getBoundingClientRect();
      if (current.left < bounds.left) row.scrollLeft += current.left - bounds.left;
      else if (current.right > bounds.right) row.scrollLeft += current.right - bounds.right;
    };
    reveal();
    const observer = new ResizeObserver(reveal);
    observer.observe(row);
    window.addEventListener("hashchange", reveal);
    window.addEventListener("popstate", reveal);
    return () => {
      observer.disconnect();
      window.removeEventListener("hashchange", reveal);
      window.removeEventListener("popstate", reveal);
    };
  }, [active, market, hasStrategyMenu]);

  return <>
    <nav aria-label={`${broker} views`} className="fixed inset-x-0 top-0 z-[9] flex h-14 items-stretch border-b border-gray-200 bg-background pl-16 pr-4 max-[359px]:pr-0 lg:left-[var(--console-sidebar-width)] lg:px-6">
      <div ref={strip} className="flex min-w-0 items-stretch overflow-x-auto">
        {tabs.map(({ id, label, href }) => (
          <a key={id} ref={id === active ? selected : undefined} href={href} aria-current={id === active ? 'page' : undefined}
            className={`inline-flex items-center border-b-[3px] px-3 max-[359px]:px-2 py-3 text-sm font-medium whitespace-nowrap focus-visible:outline-offset-2 ${id === active ? 'border-emerald-600 text-gray-950' : 'border-transparent text-gray-600 hover:text-gray-950'}`}>
            {label}
          </a>
        ))}
      </div>
      {hasStrategyMenu && strategyMenu}
    </nav>
    <div aria-hidden="true" className="h-12" />
  </>;
}
