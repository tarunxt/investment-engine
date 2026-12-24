'use client';

import { type ReactNode, useContext, useEffect, useSyncExternalStore } from 'react';
import { portfolioStrategies } from "@/lib/portfolioStrategies";
import { AuthContext } from '@/hooks/useAuth';
import { SwingPlaybooksBoard } from '@/components/scorecards/swingPlaybooks/SwingPlaybooksBoard';
import { BottomFishingBoard } from '@/components/scorecards/BottomFishingBoard';
import { UsBottomFishingBoard } from '@/components/scorecards/bottomFishing/UsBottomFishingStrategy';
import { PortfolioWorkflowSlot } from './WorkflowSurfaceSlots';
import { GptScreenerOutput } from './GptScreenerOutput';
import { GptCsvScreenerOutput } from './GptCsvScreenerOutput';
import { scorecardTab } from '@/components/scorecards/ScorecardPresentation';
import dynamic from "next/dynamic";
import { PortfolioTradeReconciliation } from '@/components/PortfolioTradeReconciliation';
import { PortfolioStrategyMenu } from './ZerodhaStrategyMenu';
import { PortfolioStrategyTemplate, type ZerodhaTemplateSync } from './ZerodhaStrategyTemplate';
import { usePortfolioStrategyPreferences, zerodhaStrategies, indmoneyStrategies } from './zerodhaStrategyPreferences';

const ExitScans = dynamic(() => import("./broker/ExitScans").then(module => module.ExitScans));
const exitHash = '#exit-scans';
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

type Props = { children: ReactNode; market: 'zerodha' | 'indmoneyUs'; strategySync: ZerodhaTemplateSync };

export function BrokerPortfolioTabs({ market, children, strategySync }: Props) {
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
  const workflowAnchor = hash === workflowHash || hash.startsWith('#strategy-template-') || (market === 'zerodha' &&
    ['#og-screeners', '#swing-playbooks', '#bfs-screeners'].includes(hash)) ||
    (market === 'indmoneyUs' && ['#us-screeners', '#us-bottom-fishing'].includes(hash));
  const showWorkflow = hash ? workflowAnchor : rememberedTab === 'rebalance';
  const showCsvOutput = hash ? hash === csvOutputHash : rememberedTab === 'others-csv';
  const showOthers = showCsvOutput || (hash ? hash === othersHash : rememberedTab === 'others');
  const showExit = hash ? hash === exitHash : rememberedTab === 'exit-scans';
  const strategies = usePortfolioStrategyPreferences(userId, market, showWorkflow);
  const builtIns = market === 'zerodha' ? zerodhaStrategies : indmoneyStrategies;
  const visible = (id: string) => !strategies.hidden.includes(id);

  useEffect(() => {
    if (!hash || !preferenceKey) return;
    try {
      window.localStorage.setItem(preferenceKey, showWorkflow ? 'rebalance' : showCsvOutput ? 'others-csv' : showOthers ? 'others' : showExit ? 'exit-scans' : 'portfolio');
    } catch {
      // Fragment navigation still works when browser storage is unavailable.
    }
  }, [hash, preferenceKey, showWorkflow, showOthers, showCsvOutput, showExit]);
  const tabs = [
    { label: 'Rebalance', href: workflowHash, current: showWorkflow },
    { label: `My ${broker} Portfolio`, href: '#broker-portfolio', current: !showWorkflow && !showOthers && !showExit },
    { label: 'Executed trades', href: market === 'zerodha' ? '/console/zerodha/trades' : '/console/indmoney-us/trades', current: false },
    { label: 'Strategy Analytics', href: market === 'zerodha' ? '/console/zerodha/strategy-analytics' : '/console/indmoney-us/strategy-analytics', current: false },
    { label: 'Exit Scans', href: exitHash, current: showExit },
    { label: 'Others', href: othersHash, current: showOthers },
  ];

  return (
    <>
      <nav aria-label={`${broker} views`} className="fixed inset-x-0 top-0 z-[9] flex h-14 items-stretch border-b border-gray-200 bg-background pl-16 pr-4 lg:left-[var(--console-sidebar-width)] lg:px-6">
        <div className="flex min-w-0 items-stretch overflow-x-auto">
          {tabs.map(({ label, href, current }) => (
            <a key={href} href={href} aria-current={current ? 'page' : undefined}
              className={`inline-flex items-center border-b-[3px] px-3 py-3 text-sm font-medium whitespace-nowrap focus-visible:outline-offset-2 ${current ? 'border-emerald-600 text-gray-950' : 'border-transparent text-gray-600 hover:text-gray-950'}`}>
              {label}
            </a>
          ))}
        </div>
        {showWorkflow && userId && <PortfolioStrategyMenu builtIns={builtIns} hidden={strategies.hidden} templates={strategies.templates}
          saving={strategies.saving} refresh={strategies.refresh} setVisible={strategies.setVisible} onAdd={async () => {
            const id = await strategies.addTemplate();
            if (id && window.location.hash === hash) window.location.hash = id;
          }} />}
      </nav>
      <div aria-hidden="true" className="h-12" />
      {userId && !showOthers && !showExit && <PortfolioTradeReconciliation key={`${userId}:${market}`} market={market === 'zerodha' ? 'india' : 'us'} summaryOnly />}
      <div id="broker-portfolio" className="scroll-mt-16" hidden={showWorkflow || showOthers || showExit}>{children}</div>
      {showExit && userId && <ExitScans key={`${market}:${userId}`} market={market === "zerodha" ? "india" : "us"} />}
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
        {showWorkflow && strategies.error && <p role="alert" className="mb-2 text-sm text-rose-800">{strategies.error}</p>}
        <div hidden={!visible('ogs')}><PortfolioWorkflowSlot market={market} /></div>
        {showWorkflow && market === "zerodha" && userId && <div hidden={!visible('swing')}>
          <SwingPlaybooksBoard key={userId} userId={userId} />
        </div>}
        {portfolioStrategies[market === "zerodha" ? "india" : "us"].includes("bfs") && showWorkflow &&
          (market === "zerodha" ? <div hidden={!visible('bfs')}><BottomFishingBoard /></div> : <div hidden={!visible('bfs')}><UsBottomFishingBoard /></div>)}
        {showWorkflow && strategySync && userId && strategies.templates.filter(({ id }) => visible(id)).map(template =>
          <PortfolioStrategyTemplate key={`${userId}:${template.id}`} template={template} userId={userId} sync={strategySync}
            market={market === 'zerodha' ? 'india' : 'us'}
            onSelect={(stage, choice, checked) => strategies.select(template.id, stage, choice, checked)} />)}
        {showWorkflow && ![...builtIns, ...strategies.templates].some(({ id }) => visible(id)) &&
          <p className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-700">Select a strategy from the Strategies menu to show it here.</p>}
      </div>
    </>
  );
}
