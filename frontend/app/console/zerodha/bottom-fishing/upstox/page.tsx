import { UpstoxScreen } from "@/components/scorecards/bottomFishing/UpstoxScreen";
import { screenerRecordId } from "@/lib/screenerLibrary";

export default async function Page({ searchParams }: { searchParams: Promise<{ record?: string | string[]; view?: string; strategy?: string }> }) {
  const { record, view, strategy } = await searchParams;
  return <UpstoxScreen record={screenerRecordId(record)} view={view} strategy={strategy}/>;
}
