import { formatSession, pnlPeriods, type Session } from "./model";

export function PerformanceRangeOptions({ sessions }: { sessions: Session[] }) {
  return (
    <>
      <optgroup label="Periods">
        {Object.entries(pnlPeriods).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </optgroup>
      {!!sessions.length && <optgroup label="Trading days">
        {sessions.map(({ day }) => <option key={day} value={day}>{formatSession(day)}</option>)}
      </optgroup>}
    </>
  );
}
