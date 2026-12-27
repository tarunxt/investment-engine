import { BrokerPortfolioNavigation } from "@/app/console/_components/BrokerPortfolioNavigation";
import { StrategyPerformance } from "@/components/scorecards/StrategyPerformance";
export default function Page() { return <>
    <BrokerPortfolioNavigation market="zerodha" active="analytics" />
    <StrategyPerformance market="india"/>
  </>; }
