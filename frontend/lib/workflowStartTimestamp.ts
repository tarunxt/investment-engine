// A run reservation and its history row are both server-owned timestamps.
// Never borrow a different sequence or market's start time or use the client clock.
export function validWorkflowTimestamp(value: unknown): value is string {
  return typeof value === "string" && Number.isFinite(Date.parse(value));
}
type History = { sequence: number; portfolio: string; created_at?: string | null };
type Reservation = { auto_rebalance_sequence: number; auto_rebalance_portfolio: string; reservationStartedAt?: string };
export function workflowStartTimestamp(
  market: string, sequence: number | null, history: History | null | undefined,
  reservation: Reservation | null | undefined,
): string | null {
  if (sequence === null) return null;
  if (history?.sequence === sequence && history.portfolio === market && validWorkflowTimestamp(history.created_at))
    return history.created_at;
  if (reservation?.auto_rebalance_sequence === sequence && reservation.auto_rebalance_portfolio === market &&
      validWorkflowTimestamp(reservation.reservationStartedAt))
    return reservation.reservationStartedAt;
  return null;
}
