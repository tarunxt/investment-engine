'use client';

import {
  DashboardProvider,
  type DashboardPromptPreset,
} from '@/app/console/dashboard/_context';
import { DashboardHeader } from '@/app/console/dashboard/_components/DashboardHeader';
import { PortfolioAnalysisNav } from '@/components/shared/PortfolioAnalysisNav';
import {
  buildSwingTradePrompt,
  getSwingTradeDefaultInvestmentAmount,
  getSwingTradeDefaultExportSheetName,
  syncSwingTradePrompt,
  type SwingTradeMarket,
} from '@/lib/swingTrade';
import { SwingStageViews } from './SwingStageViews';

type PortfolioKey = 'zerodha' | 'indmoneyUs';

const PAGE_COPY: Record<
  PortfolioKey,
  {
    title: string;
    description: string;
    consoleDescription: string;
  }
> = {
  zerodha: {
    title: 'Zerodha',
    description: 'Queue aggressive India swing-trade research runs alongside your Zerodha workflow.',
    consoleDescription:
      'Queue India swing-trade research jobs and monitor worker execution.',
  },
  indmoneyUs: {
    title: 'IndMoney US',
    description: 'Queue aggressive US swing-trade research runs alongside your INDmoney US workflow.',
    consoleDescription:
      'Queue US swing-trade research jobs and monitor worker execution.',
  },
};

export function PortfolioSwingTradeConsole({
  portfolio,
  market,
  section,
  sequence,
  execution,
  strategy,
}: {
  portfolio: PortfolioKey;
  market: SwingTradeMarket;
  section?: string;
  sequence?: number;
  execution?: number;
  strategy?: string;
}) {
  const copy = PAGE_COPY[portfolio];
  const promptPreset: DashboardPromptPreset = {
    initialInvestmentAmount: getSwingTradeDefaultInvestmentAmount(market),
    buildPrompt: (investmentAmount) => buildSwingTradePrompt(market, investmentAmount),
    syncPrompt: (currentPrompt, previousInvestmentAmount, nextInvestmentAmount) =>
      syncSwingTradePrompt(market, currentPrompt, previousInvestmentAmount, nextInvestmentAmount),
  };

  return (
    <DashboardProvider
      defaultTemplateName={null}
      promptPreset={promptPreset}
      defaultExportSheetName={getSwingTradeDefaultExportSheetName(market)}
      runScopeMarket={market}
      runScopeLabel={market === 'us' ? 'IndMoney Swing' : 'Zerodha Swing'}
    >
      <div className="mx-auto flex flex-col gap-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h1 className="text-lg font-semibold tracking-tight text-gray-950">{copy.title}</h1>
            <p className="text-sm text-gray-500">{copy.description}</p>
          </div>
          <PortfolioAnalysisNav portfolio={portfolio} active="swingTrade" />
        </div>

        <DashboardHeader
          title="Swing Trade Console"
          description={copy.consoleDescription}
        />

        <div className="grid gap-6">
          <SwingStageViews market={market} section={section} sequence={sequence} execution={execution} strategy={strategy}/>
        </div>
      </div>
    </DashboardProvider>
  );
}
