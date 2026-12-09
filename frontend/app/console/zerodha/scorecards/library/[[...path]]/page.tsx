import { notFound } from "next/navigation";
import { ScorecardLibrary } from "@/components/scorecards/ScorecardLibrary";

export default async function Page({params, searchParams}: {
  params: Promise<{path?: string[]}>;
  searchParams: Promise<{tab?: string; attempt?: string; sequence?: string}>;
}) {
  const [{path = []}, {tab, attempt, sequence}] = await Promise.all([params, searchParams]);
  const id = attempt && /^[1-9]\d*$/.test(attempt) ? Number(attempt) : undefined;
  const sequenceId = sequence && /^[1-9]\d*$/.test(sequence) ? Number(sequence) : undefined;
  if (path.length > 1 || (path[0] && !/^(create|bottom|(?:csv|trend-pullback|tight-base|base-reclaim)-scorecard|rebalance|technical|threats|pairwise|custom-[a-f0-9]{32})$/.test(path[0]))) notFound();
  return <ScorecardLibrary screen={path[0] ?? "explore"} section={tab} attempt={Number.isSafeInteger(id) ? id : undefined}
    sequence={Number.isSafeInteger(sequenceId) ? sequenceId : undefined} />;
}
