const sameDay = (a: number, b: number) => new Date(a).toDateString() === new Date(b).toDateString();
const MINUTES = { hour: "numeric", minute: "2-digit" } as const;

export function day(t: number, now = Date.now()) {
  return sameDay(t, now)
    ? "Today"
    : new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
export const clock = (t: number, seconds = false) =>
  new Date(t).toLocaleTimeString(undefined, seconds ? { ...MINUTES, second: "2-digit" } : MINUTES);
