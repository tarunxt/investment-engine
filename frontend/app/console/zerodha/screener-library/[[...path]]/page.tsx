import { notFound } from "next/navigation";
import { ScreenerLibrary } from "@/components/screeners/ScreenerLibrary";
import { isPlaybookScan, screenerRecordId } from "@/lib/screenerLibrary";

export default async function Page({ params, searchParams }: {
  params: Promise<{ path?: string[] }>;
  searchParams: Promise<{ strategy?: string; sequence?: string | string[]; record?: string | string[];
    view?: string | string[]; chart_revision?: string | string[] }>;
}) {
  const [{ path = [] }, { strategy = "og", sequence, record, view, chart_revision }] = await Promise.all([params, searchParams]);
  if (strategy !== "og" && strategy !== "bfs") notFound();
  if (path.length > 1 || (path[0] && !isPlaybookScan(path[0]) && !/^(create|swing|bottom|bottom-bulk|csv|custom-[a-f0-9]{32})$/.test(path[0]))) notFound();
  return <ScreenerLibrary screen={path[0] ?? "explore"} strategy={strategy}
    sequence={screenerRecordId(sequence)} record={screenerRecordId(record)} view={typeof view === "string" ? view : undefined}
    chartRevision={isPlaybookScan(path[0] ?? "") ? chart_revision === "0" ? 0 : screenerRecordId(chart_revision) : undefined}/>;
}
