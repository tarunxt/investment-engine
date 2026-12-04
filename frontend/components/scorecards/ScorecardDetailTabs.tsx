import Link from "next/link";
import { scorecardTabs, type ScorecardTab } from "@/lib/scorecardNavigation";
import { scorecardTab } from "./ScorecardPresentation";

export function ScorecardDetailTabs({ current, account, href }: {
  current: ScorecardTab;
  account?: string;
  href: (tab: ScorecardTab) => string;
}) {
  return <nav aria-label="Scorecard sections" className="flex flex-wrap gap-2">
    {(Object.keys(scorecardTabs) as ScorecardTab[]).map(tab =>
      <Link key={tab} href={href(tab)} scroll={false} aria-current={tab === current ? "page" : undefined}
        className={scorecardTab(tab === current)}>
        {tab === "account" && account ? account : scorecardTabs[tab]}
      </Link>)}
  </nav>;
}
