// Published NYSE equity holidays and early closes.
// https://www.nyse.com/trade/hours-calendars
const calendar: Record<string, { holidays: string[]; earlyCloses: string[] }> = {
  "2026": {
    holidays: ["01-01", "01-19", "02-16", "04-03", "05-25", "06-19", "07-03", "09-07", "11-26", "12-25"],
    earlyCloses: ["11-27", "12-24"],
  },
  "2027": {
    holidays: ["01-01", "01-18", "02-15", "03-26", "05-31", "06-18", "07-05", "09-06", "11-25", "12-24"],
    earlyCloses: ["11-26"],
  },
  "2028": {
    holidays: ["01-17", "02-21", "04-14", "05-29", "06-19", "07-04", "09-04", "11-23", "12-25"],
    earlyCloses: ["07-03", "11-24"],
  },
};

const eastern = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit",
  weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

export function usEquitySession(now = new Date()) {
  const { year, month, day, weekday, hour, minute } = Object.fromEntries(
    eastern.formatToParts(now).map(part => [part.type, part.value]),
  );
  const schedule = calendar[year];
  if (!schedule) return "unknown";
  const date = month + "-" + day;
  if (weekday === "Sat" || weekday === "Sun" || schedule.holidays.includes(date)) return "closed";
  const elapsed = Number(hour) * 60 + Number(minute);
  return elapsed >= 570 && elapsed < (schedule.earlyCloses.includes(date) ? 780 : 960) ? "open" : "closed";
}
