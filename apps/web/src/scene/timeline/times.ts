const dates = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" });
const older = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" });
export function date(t: number, now = Date.now()) {
  return (new Date(t).getFullYear() === new Date(now).getFullYear() ? dates : older).format(t);
}
export function day(t: number, now = Date.now()) {
  return new Date(t).toDateString() === new Date(now).toDateString() ? "Today" : date(t, now);
}
const pad = (value: number) => String(value).padStart(2, "0");
export function clock(t: number, seconds = false) {
  const d = new Date(t);
  return pad(d.getHours()) + ":" + pad(d.getMinutes()) + (seconds ? ":" + pad(d.getSeconds()) : "");
}
export const stamp = (t: number, seconds = false) => date(t) + ", " + clock(t, seconds);
