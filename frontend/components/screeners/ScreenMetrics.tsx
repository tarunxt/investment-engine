import {date} from "@/components/scorecards/bottomFishing/model";

export function ScreenMetrics({marketAt,runAt,count}:{marketAt?:string;runAt?:string;count?:number|null}) {
  return <>{[["Market data (IST)",date(marketAt)],["Last run (IST)",date(runAt)],["Query matches",count ?? "—"]].map(([label,value])=>
    <div key={label} className="flex justify-between gap-2"><dt>{label}</dt><dd>{value}</dd></div>)}</>;
}
