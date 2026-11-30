import Link from "next/link";
import { scorecardBreadcrumbs, scorecardHeader, scorecardTab } from "../ScorecardPresentation";

export function StageHeader({ heading, workflow, home, parent, tabs, currentView, tabHref }: {
  heading: string;
  workflow: { label: string; href: string };
  home: { label: string; href: string };
  parent?: { label: string; href: string };
  tabs?: string[][];
  currentView?: string;
  tabHref?: (id: string) => string;
}) {
  return <>
    <nav aria-label="Bottom Fishing breadcrumbs" className={scorecardBreadcrumbs}>
      <Link href={workflow.href} className="text-indigo-700 underline">{workflow.label}</Link>
      <span aria-hidden="true">›</span>
      {parent && <><Link href={parent.href} className="text-indigo-700 underline">{parent.label}</Link><span aria-hidden="true">›</span></>}
      <span aria-current="page">{heading}</span>
    </nav>
    <header className={scorecardHeader + "border-indigo-200 bg-indigo-50 text-indigo-900"}>
      <Link className="text-sm underline" href={home.href}>{home.label}</Link>
      <h1 className="mt-1 text-2xl font-semibold">{heading}</h1>
    </header>
    {tabs && tabHref && <nav aria-label="Bottom Fishing sections" className="flex flex-wrap gap-2">
      {tabs.map(([id, label]) => <Link key={id} scroll={false} aria-current={id === currentView ? "page" : undefined}
        className={scorecardTab(id === currentView)} href={tabHref(id)}>{label}</Link>)}
    </nav>}
  </>;
}
