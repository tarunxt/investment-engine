import { BrokerPortfolioNavigation } from "@/app/console/_components/BrokerPortfolioNavigation";
import { StrategyPerformance } from "@/components/scorecards/StrategyPerformance";
export default function Page() { return <>
    <BrokerPortfolioNavigation market="indmoneyUs" active="analytics" />
    <StrategyPerformance market="indmoney_us"/>
  </>; }
