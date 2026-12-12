export function OutputReadStatus({error, hasOutput}: {
  error: "rate-limited" | "unavailable" | null;
  hasOutput: boolean;
}) {
  if (!error) return null;

  return <p className="rounded-xl bg-amber-50 p-4 text-amber-950" role="alert">
    {error === "rate-limited"
      ? "Too many requests to load Bottom Fishing data."
      : "Bottom Fishing data could not be refreshed."}
    {hasOutput ? " Showing the last loaded output." : " Output is temporarily unavailable."}
    {" This page will retry automatically."}
  </p>;
}
