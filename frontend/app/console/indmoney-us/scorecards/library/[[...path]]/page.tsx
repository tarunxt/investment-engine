import { notFound } from "next/navigation";
import { ScorecardLibrary } from "@/components/scorecards/ScorecardLibrary";

export default async function Page({ params }: { params: Promise<{path?: string[]}> }) {
  const { path = [] } = await params;
  if (path.length > 1 || (path[0] && !/^(bottom|rebalance|technical|threats|pairwise)$/.test(path[0]))) notFound();
  return <ScorecardLibrary market="indmoney_us" screen={path[0] ?? "explore"}/>;
}
