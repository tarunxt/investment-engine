import { BrokerPortfolioNavigation } from "@/app/console/_components/BrokerPortfolioNavigation";
import {PortfolioTradeLedger} from "@/components/PortfolioTradeLedger";

export default function ZerodhaTradeLedgerPage() {
  return <>
    <BrokerPortfolioNavigation market="zerodha" active="trades" />
    <PortfolioTradeLedger market="india"/>
  </>;
}
