import type { Span } from "./axis";
import type { Mark } from "./marks";

export const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(max, n));
export const duration = (s: Span) => s.end - s.start;
export const project = (s: Span, t: number) => (t - s.start) / duration(s);
export const instant = (s: Span, x: number) => Math.round(s.start + x * duration(s));

/** Keep a window inside the real recording dates, down to a second. */
export function windowAt(full: Span, left: number, length: number): Span {
  const size = Math.min(duration(full), Math.max(1000, Math.round(length)));
  const start = clamp(Math.round(left), full.start, full.end - size);
  return { start, end: start + size };
}

export function zoom(full: Span, view: Span, factor: number, anchor: number) {
  const size = clamp(duration(view) * factor, Math.min(1000, duration(full)), duration(full));
  return windowAt(full, instant(view, anchor) - anchor * size, size);
}

/** Each event contributes once, including events at the right endpoint. */
export function histogram(events: Mark[], view: Span, width: number) {
  const count = Math.max(1, Math.floor(width / 4));
  const bins = Array<number>(count).fill(0);
  for (const { t } of events) {
    if (t < view.start || t > view.end) continue;
    const i = Math.min(count - 1, Math.floor(project(view, t) * count));
    bins[i] = (bins[i] ?? 0) + 1;
  }
  return bins;
}

export function neighbours(events: Mark[], view: Span, width: number, x: number, radius: number) {
  return events
    .filter(
      (m) =>
        m.t >= view.start && m.t <= view.end && Math.abs(project(view, m.t) * width - x) <= radius,
    )
    .sort(
      (a, b) => Math.abs(project(view, a.t) * width - x) - Math.abs(project(view, b.t) * width - x),
    );
}

const minute = 60000,
  hour = 60 * minute,
  day = 24 * hour;
const steps = [
  1000,
  2000,
  5000,
  10000,
  15000,
  30000,
  minute,
  2 * minute,
  5 * minute,
  10 * minute,
  15 * minute,
  30 * minute,
  hour,
  2 * hour,
  3 * hour,
  6 * hour,
  12 * hour,
  day,
  2 * day,
  7 * day,
  14 * day,
];
const dates = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const month = new Intl.DateTimeFormat(undefined, { month: "short" });
const pad = (v: number) => String(v).padStart(2, "0");
export function time(t: number, seconds = true) {
  const d = new Date(t);
  return pad(d.getHours()) + ":" + pad(d.getMinutes()) + (seconds ? ":" + pad(d.getSeconds()) : "");
}
export function exact(t: number, full: Span) {
  const d = new Date(t);
  const years = new Date(full.start).getFullYear() !== new Date(full.end).getFullYear();
  return dates.format(d) + (years ? " " + String(d.getFullYear()) : "") + "  " + time(t);
}

/** Step through local calendar boundaries. A month is never approximated as 30 days. */
export function ticks(view: Span, width: number) {
  const spacing = width < 450 ? 56 : 80;
  const want = (duration(view) * spacing) / Math.max(1, width);
  const step = steps.find((s) => s >= want);
  const first = new Date(view.start);
  const out: { t: number; label: string; next: number }[] = [];
  if (!step) {
    const stride = [1, 2, 3, 6, 12, 24, 60, 120].find((n) => n * 30 * day >= want) ?? 120;
    const n = first.getFullYear() * 12 + first.getMonth();
    for (let i = Math.floor(n / stride) * stride; ; i += stride) {
      const date = new Date(Math.floor(i / 12), i % 12, 1);
      if (date.getTime() > view.end) break;
      out.push({
        t: date.getTime(),
        label: stride >= 12 || i % 12 === 0 ? String(date.getFullYear()) : month.format(date),
        next: new Date(Math.floor(i / 12), (i % 12) + stride, 1).getTime(),
      });
    }
  } else {
    const midnight = first.setHours(0, 0, 0, 0);
    for (let t = midnight + Math.floor((view.start - midnight) / step) * step; t <= view.end;) {
      const date = new Date(t);
      const label =
        step >= day || (step >= hour && date.getHours() === 0)
          ? dates.format(t)
          : time(t, step < minute);
      const next = step >= day ? date.setDate(date.getDate() + step / day) : t + step;
      out.push({ t, label, next });
      t = next;
    }
  }
  return out;
}
