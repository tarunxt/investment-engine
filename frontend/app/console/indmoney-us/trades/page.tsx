import { BrokerPortfolioNavigation } from "@/app/console/_components/BrokerPortfolioNavigation";
import {PortfolioTradeLedger} from "@/components/PortfolioTradeLedger";

export default function IndMoneyTradeLedgerPage() {
  return <>
    <BrokerPortfolioNavigation market="indmoneyUs" active="trades" />
    <PortfolioTradeLedger market="us"/>
  </>;
}
