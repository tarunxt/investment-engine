import { PortfolioSwingTradeConsole } from '@/app/console/_components/PortfolioSwingTradeConsole';
import { screenerRecordId } from '@/lib/screenerLibrary';

export default async function ZerodhaSwingTradePage({searchParams}: {searchParams: Promise<{tab?: string; sequence?: string; execution?: string; strategy?: string}>}) {
  const {tab,sequence,execution,strategy} = await searchParams;
  return <PortfolioSwingTradeConsole portfolio="zerodha" market="india" section={tab}
    sequence={screenerRecordId(sequence)} execution={screenerRecordId(execution)} strategy={strategy}/>;
}
