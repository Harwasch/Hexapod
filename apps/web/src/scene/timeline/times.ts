import type { Stretch } from "./axis";

const sameDay = (a: number, b: number) => new Date(a).toDateString() === new Date(b).toDateString();
const MINUTES = { hour: "numeric", minute: "2-digit" } as const;

export function day(t: number, now = Date.now()) {
  return sameDay(t, now)
    ? "Today"
    : new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
export const clock = (t: number, seconds = false) =>
  new Date(t).toLocaleTimeString(undefined, seconds ? { ...MINUTES, second: "2-digit" } : MINUTES);
/** Seconds only where a minute would not tell two instants of the stretch apart. */
export const stamp = (t: number, stretch: Stretch) =>
  day(t) + ", " + clock(t, stretch.t1 - stretch.t0 < 600_000);
