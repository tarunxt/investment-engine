import { notFound } from "next/navigation";
import { ScreenerLibrary } from "@/components/screeners/ScreenerLibrary";

export default async function Page({ params, searchParams }: {
  params: Promise<{path?: string[]}>;
  searchParams: Promise<{sequence?: string | string[]}>;
}) {
  const { path = [] } = await params;
  if (path.length > 1 || (path[0] && !["swing", "bottom"].includes(path[0]))) notFound();
  const { sequence } = await searchParams;
  const run = typeof sequence === "string" && /^[1-9]\d*$/.test(sequence) ? Number(sequence) : undefined;
  return <ScreenerLibrary market="us" strategy="og" screen={path[0] ?? "explore"} sequence={Number.isSafeInteger(run) ? run : undefined}/>;
}
