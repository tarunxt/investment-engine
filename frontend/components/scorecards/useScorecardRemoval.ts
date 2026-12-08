"use client";

import { useRef, useState } from "react";
import { boardApi, notifyWeightRefresh, playbookScorecardScans, type Board, type BoardMarket } from "@/lib/scorecardBoard";
import type { apiService } from "@/services/api";

export function useScorecardRemoval({ client, board, market, ownerId, setBoard, reload }: {
  client: Pick<typeof apiService, "get" | "post">;
  board: Board | null;
  market: BoardMarket;
  ownerId?: number;
  setBoard: (board: Board) => void;
  reload: () => void;
}) {
  const pending = useRef(false);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState("");
  async function remove(id: string) {
    if (!ownerId || !board?.enabled.includes(id) || pending.current) return false;
    pending.current = true;
    setRemoving(true);
    setRemoveError("");
    try {
      const result = await boardApi(client, market).refresh(
        { version: board.version, remove: id, weights: {} }, undefined,
        Object.hasOwn(playbookScorecardScans, id) || market === "indmoney_us" && id === "bottom",
      );
      setBoard(result.board);
      notifyWeightRefresh(ownerId, result.board.version, result.final?.sequence, market);
      return true;
    } catch (reason) {
      setRemoveError(String(reason));
      if ((reason as { status?: number })?.status === 409) reload();
      return false;
    } finally {
      pending.current = false;
      setRemoving(false);
    }
  }
  return { remove, removing, removeError };
}
