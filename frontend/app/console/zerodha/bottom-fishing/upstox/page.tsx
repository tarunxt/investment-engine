import { UpstoxScreen } from "@/components/scorecards/bottomFishing/UpstoxScreen";
import { screenerRecordId } from "@/lib/screenerLibrary";

export default async function Page({ searchParams }: { searchParams: Promise<{ record?: string | string[] }> }) {
  return <UpstoxScreen record={screenerRecordId((await searchParams).record)}/>;
}
