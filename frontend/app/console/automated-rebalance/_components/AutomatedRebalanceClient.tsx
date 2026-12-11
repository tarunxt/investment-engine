"use client";

import type { WorkflowSurface } from "@/app/console/_components/WorkflowSurfaceHost";
import { RebalanceWorkflowSections } from "@/app/console/dashboard/_components/RebalanceWorkflowSections";
import { DashboardPreferences } from "@/app/console/dashboard/preferences";
import { useAuth } from "@/hooks/useAuth";
import { installAutomatedRebalanceStartRecovery } from "./automatedRebalanceStartRecovery";

installAutomatedRebalanceStartRecovery();

export function AutomatedRebalanceClient({ surface }: { surface?: WorkflowSurface | null }) {
  const { user } = useAuth();
  const workflow = <RebalanceWorkflowSections stageLedger surface={surface} />;
  return user ? <DashboardPreferences key={user.id} owner={user.id}>{workflow}</DashboardPreferences> : workflow;
}
