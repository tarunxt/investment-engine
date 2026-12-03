import { notFound } from "next/navigation";
import { ScreenerLibrary } from "@/components/screeners/ScreenerLibrary";
import { bulkScreenerId, screenerRecordId } from "@/lib/screenerLibrary";

export default async function Page({ params, searchParams }: {
  params: Promise<{path?: string[]}>;
  searchParams: Promise<{sequence?: string | string[]; record?: string | string[]; view?: string | string[]; strategy?: string | string[]}>;
}) {
  const { path = [] } = await params;
  if (path.length > 1 || (path[0] && !["swing", "bottom", bulkScreenerId].includes(path[0]))) notFound();
  const { sequence, record, view, strategy } = await searchParams;
  return <ScreenerLibrary market="us" strategy={path[0] === bulkScreenerId && strategy === "bfs" ? "bfs" : "og"}
    screen={path[0] ?? "explore"} sequence={screenerRecordId(sequence)} record={screenerRecordId(record)}
    view={typeof view === "string" ? view : undefined}/>;
}
