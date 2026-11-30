import { notFound } from "next/navigation";
import { ScreenerLibrary } from "@/components/screeners/ScreenerLibrary";

export default async function Page({ params }: { params: Promise<{path?: string[]}> }) {
  const { path = [] } = await params;
  if (path.length > 1 || (path[0] && path[0] !== "swing")) notFound();
  return <ScreenerLibrary market="us" strategy="og" screen={path[0] ?? "explore"}/>;
}
