import { notFound } from "next/navigation";
import { ScreenerLibrary } from "@/components/screeners/ScreenerLibrary";

export default async function Page({ params, searchParams }: {
  params: Promise<{path?: string[]}>;
  searchParams: Promise<{sequence?: string | string[]; record?: string | string[]; view?: string | string[]}>;
}) {
  const { path = [] } = await params;
  if (path.length > 1 || (path[0] && !["swing", "bottom"].includes(path[0]))) notFound();
  const { sequence, record, view } = await searchParams;
  function id(value?: string | string[]) {
    const valid = typeof value === "string" && /^[1-9]\d*$/.test(value) ? Number(value) : undefined;
    return Number.isSafeInteger(valid) ? valid : undefined;
  }
  return <ScreenerLibrary market="us" strategy="og" screen={path[0] ?? "explore"}
    sequence={id(sequence)} record={id(record)} view={typeof view === "string" ? view : undefined}/>;
}
