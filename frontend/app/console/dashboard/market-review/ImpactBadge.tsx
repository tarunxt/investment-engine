import styles from "./review.module.css";

export type Impact = "Bullish" | "Bearish" | "Neutral" | "Mixed" | "Unclassified";

export function recordedImpact(value?: string | null): Impact {
  if (value === "Strong Positive" || value === "Positive" || value === "Bullish") return "Bullish";
  if (value === "Negative" || value === "Bearish") return "Bearish";
  if (value === "Neutral") return "Neutral";
  if (value === "Mixed") return "Mixed";
  return "Unclassified";
}

export function ImpactBadge({ value, session = false, basis }: { value?: string | null; session?: boolean; basis?: string }) {
  const impact = recordedImpact(value);
  const style = impact === "Bullish" ? styles.positive
    : impact === "Bearish" ? styles.negative
    : impact === "Mixed" ? styles.caution : styles.neutral;
  return <span className={style} title={session ? "Observed session direction, not a forecast" : basis ?? "Editorial directional inference, not a trade instruction"}>{impact}{session && impact !== "Unclassified" ? " · session" : ""}</span>;
}
