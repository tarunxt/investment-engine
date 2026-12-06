'use client';

import { type ReactNode, useContext, useEffect, useSyncExternalStore } from 'react';
import { portfolioStrategies } from "@/lib/portfolioStrategies";
import { AuthContext } from '@/hooks/useAuth';
import { SwingPlaybooksBoard } from '@/components/scorecards/swingPlaybooks/SwingPlaybooksBoard';
import { BottomFishingBoard } from '@/components/scorecards/BottomFishingBoard';
import { UsBottomFishingBoard } from '@/components/scorecards/bottomFishing/UsBottomFishingStrategy';
import { PortfolioWorkflowSlot, type WorkflowMarket } from './WorkflowSurfaceSlots';
import { GptScreenerOutput } from './GptScreenerOutput';
import { GptCsvScreenerOutput } from './GptCsvScreenerOutput';
import { scorecardTab } from '@/components/scorecards/ScorecardPresentation';

const othersHash = '#gpt-screener-output';
const csvOutputHash = '#gpt-screener-output-2';

function subscribe(onChange: () => void) {
  window.addEventListener('storage', onChange);
  window.addEventListener('hashchange', onChange);
  window.addEventListener('popstate', onChange);
  return () => {
    window.removeEventListener('storage', onChange);
    window.removeEventListener('hashchange', onChange);
    window.removeEventListener('popstate', onChange);
  };
}

export function BrokerPortfolioTabs({ market, children }: { market: WorkflowMarket; children: ReactNode }) {
  const broker = market === 'zerodha' ? 'Zerodha' : 'IndMoney';
  const workflowHash = market === 'zerodha' ? '#india-workflow' : '#us-workflow';
  const userId = useContext(AuthContext)?.user?.id;
  const preferenceKey = userId ? `credx:broker-tab:${userId}:${market}` : null;
  const hash = useSyncExternalStore(subscribe, () => window.location.hash, () => '');
  const rememberedTab = useSyncExternalStore(subscribe, () => {
    try {
      return preferenceKey && window.localStorage.getItem(preferenceKey);
    } catch {
      return null;
    }
  }, () => null);
  const workflowAnchor = hash === workflowHash || (market === 'zerodha' && ['#og-screeners', '#swing-playbooks', '#bfs-screeners'].includes(hash)) ||
    (market === 'indmoneyUs' && ['#us-screeners', '#us-bottom-fishing'].includes(hash));
  const showWorkflow = hash ? workflowAnchor : rememberedTab === 'rebalance';
  const showCsvOutput = hash ? hash === csvOutputHash : rememberedTab === 'others-csv';
  const showOthers = showCsvOutput || (hash ? hash === othersHash : rememberedTab === 'others');

  useEffect(() => {
    if (!hash || !preferenceKey) return;
    try {
      window.localStorage.setItem(preferenceKey, showWorkflow ? 'rebalance' : showCsvOutput ? 'others-csv' : showOthers ? 'others' : 'portfolio');
    } catch {
      // Fragment navigation still works when browser storage is unavailable.
    }
  }, [hash, preferenceKey, showWorkflow, showOthers, showCsvOutput]);
  const tabs = [
    { label: 'Rebalance', href: workflowHash, current: showWorkflow },
    { label: `My ${broker} Portfolio`, href: '#broker-portfolio', current: !showWorkflow && !showOthers },
    { label: 'Others', href: othersHash, current: showOthers },
  ];

  return (
    <>
      <nav aria-label={`${broker} views`} className="fixed inset-x-0 top-0 z-[9] flex h-14 items-stretch overflow-x-auto border-b border-gray-200 bg-background pl-16 pr-4 lg:left-[var(--console-sidebar-width)] lg:px-6">
        {tabs.map(({ label, href, current }) => (
          <a key={href} href={href} aria-current={current ? 'page' : undefined}
            className={`inline-flex items-center border-b-[3px] px-3 py-3 text-sm font-medium whitespace-nowrap focus-visible:outline-offset-2 ${current ? 'border-emerald-600 text-gray-950' : 'border-transparent text-gray-600 hover:text-gray-950'}`}>
            {label}
          </a>
        ))}
      </nav>
      <div aria-hidden="true" className="h-12" />
      <div id="broker-portfolio" className="scroll-mt-16" hidden={showWorkflow || showOthers}>{children}</div>
      <div className="min-w-0 space-y-3" hidden={!showOthers}>
        {showOthers && <nav aria-label="Screener outputs" className="flex flex-wrap gap-2">
          <a href={othersHash} aria-current={!showCsvOutput ? 'page' : undefined} className={scorecardTab(!showCsvOutput)}>
            GPT inject Screener output
          </a>
          <a href={csvOutputHash} aria-current={showCsvOutput ? 'page' : undefined} className={scorecardTab(showCsvOutput)}>
            GPT inject Screener output 2
          </a>
        </nav>}
        <div id={othersHash.slice(1)} className="scroll-mt-16" hidden={showCsvOutput}>
          {showOthers && !showCsvOutput && <GptScreenerOutput key={`${market}:${userId}`} market={market === 'zerodha' ? 'india' : 'us'} />}
        </div>
        <div id={csvOutputHash.slice(1)} className="scroll-mt-16" hidden={!showCsvOutput}>
          {showCsvOutput && userId && <GptCsvScreenerOutput key={`${market}:${userId}`} market={market === 'zerodha' ? 'india' : 'us'} />}
        </div>
      </div>
      <div hidden={!showWorkflow}>
        <PortfolioWorkflowSlot market={market} />
        {showWorkflow && market === "zerodha" && userId && <SwingPlaybooksBoard key={userId} userId={userId} />}
        {portfolioStrategies[market === "zerodha" ? "india" : "us"].includes("bfs") && showWorkflow &&
          (market === "zerodha" ? <BottomFishingBoard /> : <UsBottomFishingBoard />)}
      </div>
    </>
  );
}
