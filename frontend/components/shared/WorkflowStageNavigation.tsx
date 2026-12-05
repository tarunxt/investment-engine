"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useSyncExternalStore, type ComponentProps, type ReactNode } from "react";
import { scorecardButton, scorecardPanel, scorecardTab } from "@/components/scorecards/ScorecardPresentation";
import {
  readStageSection, stagePreferenceKey, stageSectionHref, stageSectionLabels, stageSections,
  type StageNavigation, type StageSection,
} from "@/lib/workflowStageNavigation";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated } from "@/lib/workflowOwnerLifetime";

export function StageOpenLink({ navigation, onNavigate, ...props }: ComponentProps<typeof Link> & { navigation?: StageNavigation }) {
  const router = useRouter();
  return <Link {...props} prefetch={false} onNavigate={event => {
    onNavigate?.(event);
    const owner = captureWorkflowOwner();
    if (!navigation || !owner) return;
    try {
      const section = readStageSection(navigation.kind, localStorage.getItem(stagePreferenceKey(navigation) + ":" + owner.id));
      const next = stageSectionHref(navigation, section);
      if (next !== props.href) {
        event.preventDefault();
        router.push(next);
      }
    } catch {
      // A disabled storage backend still permits normal navigation.
    }
  }}/>;
}

export function WorkflowStageTabs({ navigation, current }: { navigation: StageNavigation; current: StageSection }) {
  const key = stagePreferenceKey(navigation);
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const isSection = stageSections[navigation.kind].includes(current);
  useEffect(() => {
    if (!isSection || !owner) return;
    try { localStorage.setItem(key + ":" + owner.id, current); } catch { /* optional preference */ }
  }, [current, isSection, key, owner]);
  return <nav aria-label={navigation.kind.endsWith("scorecard") ? "Scorecard sections" : "Screener sections"} className="flex flex-wrap gap-2">
    {stageSections[navigation.kind].map(section => <Link key={section}
      href={stageSectionHref(navigation, section)} prefetch={false} scroll={false}
      aria-current={section === current ? "page" : undefined} className={scorecardTab(section === current)}>
      {stageSectionLabels[section]}
    </Link>)}
  </nav>;
}

export function StageEvidence({ title, rows, children, empty = "This run has no saved evidence for this tab." }: {
  title: string;
  rows?: readonly (readonly [string, ReactNode])[];
  children?: ReactNode;
  empty?: string;
}) {
  const facts = rows?.filter(([, value]) => value != null && value !== "");
  return <section className={scorecardPanel + " space-y-3"}>
    <h2 className="text-lg font-semibold">{title}</h2>
    {facts?.length ? <dl className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
      {facts.map(([label, value]) => <div key={label} className="rounded-lg bg-slate-50 p-3">
        <dt className="text-slate-600">{label}</dt><dd className="mt-1 break-words font-medium">{value}</dd>
      </div>)}
    </dl> : !children && <p className="text-sm text-slate-600">{empty}</p>}
    {children}
  </section>;
}

export function StageRun({ run, disabled = false, children, label = "Run This Stage" }: {
  run: () => Promise<unknown>;
  disabled?: boolean;
  children?: ReactNode;
  label?: string;
}) {
  const starting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  async function start() {
    if (disabled || starting.current) return;
    starting.current = true;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (await run() !== false) setMessage("Stage run requested.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      starting.current = false;
      setBusy(false);
    }
  }
  return <section id={label === "Run This Stage" ? "run-stage" : undefined} className={scorecardPanel + " scroll-mt-24 space-y-2"}>
    {children}
    <button type="button" className={scorecardButton} disabled={disabled || busy} onClick={() => void start()}>
      {busy ? "Starting…" : label}
    </button>
    {message && <p role="status" className="text-sm">{message}</p>}
    {error && <p role="alert" className="text-sm text-rose-800">{error}</p>}
  </section>;
}
