"use client";

import { useMemo, useState, useSyncExternalStore } from "react";
import { CredxPopup } from "@/components/BasketMetricPopup";
import { Button } from "@/components/ui/button";
import { boardApi, csvScorecardId, notifyWeightRefresh, type Board, type BoardMarket } from "@/lib/scorecardBoard";
import { captureWorkflowOwner, onWorkflowOwnerInvalidated, type WorkflowOwner } from "@/lib/workflowOwnerLifetime";
import { workflowOwnedApi } from "@/lib/workflowOwnedApi";
import { apiService } from "@/services/api";
import { InvestorProfile, strategyRiskHorizonLabel } from "./InvestorProfile";
import { useScorecardBoard } from "./useScorecardBoard";
import { WeightDialog } from "./WeightDialog";

export function StrategyRiskHorizon({ market, strategy, board, compact = false }: {
  market: BoardMarket;
  strategy: string;
  board?: Board | null;
  compact?: boolean;
}) {
  const owner = useSyncExternalStore(onWorkflowOwnerInvalidated, captureWorkflowOwner, () => null);
  const [openedBy, setOpenedBy] = useState<WorkflowOwner | null>(null);
  const open = Boolean(owner && owner === openedBy);
  const selection = board?.investor_profile?.replace(/^Custom \/ /, "");
  return <div className="min-w-0">
    <Button type="button" variant="outline" size={compact ? "sm" : "default"}
      aria-label={strategyRiskHorizonLabel} aria-description={compact ? undefined : selection}
      aria-haspopup="dialog" aria-expanded={open} disabled={!owner}
      className="h-auto min-h-9 max-w-full flex-col items-start gap-0 whitespace-normal bg-white py-1.5 text-left"
      onClick={() => setOpenedBy(owner)}>
      {strategyRiskHorizonLabel}
      {!compact && selection && <span className="text-xs font-normal text-slate-600">{selection}</span>}
    </Button>
    {open && owner && <Editor market={market} strategy={strategy} owner={owner} onClose={() => setOpenedBy(null)} />}
  </div>;
}

function Editor({ market, strategy, owner, onClose }: {
  market: BoardMarket; strategy: string; owner: WorkflowOwner; onClose: () => void;
}) {
  const client = useMemo(() => workflowOwnedApi(apiService, owner), [owner]);
  const { board, issue, reload, setBoard } = useScorecardBoard(client, market);
  const [editWeights, setEditWeights] = useState(false);
  const [profileBusy, setProfileBusy] = useState(false);
  const footprint = market === "india" ? "India" : "US";
  const usesEqualScorecardShares = market === "india" && strategy === "OG Strategy";
  const finalScoreNote = "In OG Strategy Final Actionables, every scorecard with an eligible score for a listing has an equal share.";
  if (editWeights && board) return <WeightDialog board={board} onCancel={() => setEditWeights(false)}
    presetNote={usesEqualScorecardShares ? finalScoreNote : undefined}
    onSave={async (weights, version) => {
      try {
        const result = await boardApi(client, market).refresh({version, weights});
        setBoard(result.board);
        notifyWeightRefresh(owner.id, result.board.version, result.final?.sequence, market);
        return {message: usesEqualScorecardShares ? "Preset weights saved."
                  : result.final ? "Stage 4 weights saved and final scores refreshed." : "Stage 4 weights saved.",
                version: result.board.version, finalId: result.final?.id};
      } catch (error) {
        if (error instanceof Error && "status" in error && error.status === 409) {
          setEditWeights(false);
          reload();
        }
        throw error;
      }
    }} />;
  return <CredxPopup wide title={strategyRiskHorizonLabel} eyebrow={`${footprint} / ${strategy}`} onClose={onClose}
    footerNote={usesEqualScorecardShares ? finalScoreNote : strategy === "Bottom Fishing" && market === "india"
      ? "These presets set OG Strategy scorecard weights. Bottom Fishing uses its own factor weights and entry rules."
      : "These presets set OG Strategy scorecard weights."}
    footer={<Button size="sm" className="rounded-md normal-case tracking-normal" disabled={profileBusy} onClick={onClose}>Done</Button>}>
    {board ? <InvestorProfile board={board} finalId={0} saved={board.investor_profile} autoApply={false} showHeading={false} onPending={setProfileBusy}
      weightHeading={usesEqualScorecardShares ? "Saved preset weight" : undefined}
      onApply={async (weights, version, profile, edit) => {
        try {
          const result = await boardApi(client, market).refresh({ version, weights, investor_profile: profile, package_edit: edit });
          setBoard(result.board);
          notifyWeightRefresh(owner.id, result.board.version, result.final?.sequence, market);
        } catch (error) {
          if (error instanceof Error && "status" in error && error.status === 409) reload();
          throw error;
        }
      }} /> : issue ? <p role="alert">Couldn’t load strategy settings. <button type="button" className="underline" onClick={reload}>Retry</button></p>
      : <p role="status">Loading strategy settings…</p>}
    {board?.enabled.includes(csvScorecardId) && <Button type="button" variant="outline" disabled={profileBusy} onClick={() => setEditWeights(true)}>
      {usesEqualScorecardShares ? "Edit preset weights" : "Edit Stage 4 weights"}
    </Button>}
  </CredxPopup>;
}
