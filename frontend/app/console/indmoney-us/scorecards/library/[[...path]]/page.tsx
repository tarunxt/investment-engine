import { notFound } from "next/navigation";
import { ScorecardLibrary } from "@/components/scorecards/ScorecardLibrary";
import { isCsvScorecard } from "@/lib/scorecardBoard";

export default async function Page({params, searchParams}: {
  params: Promise<{path?: string[]}>;
  searchParams: Promise<{tab?: string; attempt?: string; sequence?: string}>;
}) {
  const [{path = []}, {tab, attempt, sequence}] = await Promise.all([params, searchParams]);
  const id = attempt && /^[1-9]\d*$/.test(attempt) ? Number(attempt) : undefined;
  const sequenceId = sequence && /^[1-9]\d*$/.test(sequence) ? Number(sequence) : undefined;
  if (path.length > 1 || (path[0] && !isCsvScorecard(path[0]) && !/^(bottom|rebalance|technical|threats|pairwise)$/.test(path[0]))) notFound();
  return <ScorecardLibrary market="indmoney_us" screen={path[0] ?? "explore"} section={tab} attempt={Number.isSafeInteger(id) ? id : undefined}
    sequence={Number.isSafeInteger(sequenceId) ? sequenceId : undefined}/>;
}
