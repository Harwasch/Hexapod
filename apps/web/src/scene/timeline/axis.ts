/**
 * The line's time axis: only stretches with data, side by side. A stretch is one unbroken
 * recording within one local day; the quiet between two stretches is a hairline break. Positions
 * are 0..1; times are real epoch ms both ways, so a seek still sends the real instant.
 */
export interface Span {
  start: number;
  end: number;
}
export interface Stretch {
  t0: number;
  t1: number;
  x0: number;
  x1: number;
  /** The first stretch of its local day. */
  day: boolean;
}
export interface Axis {
  stretches: Stretch[];
  start: number;
  end: number;
  /** Real time to line position; quiet time goes to the stretch before it. */
  toX: (t: number) => number;
  /** Line position to real time; a break goes to the nearer stretch. */
  toT: (x: number) => number;
  /** The stretch at `t`, or the last one before it. */
  at: (t: number) => Stretch;
  /** Seconds to play the whole line. */
  playSeconds: number;
}

/** Quiet shorter than this is a pause in one stretch, not a break. */
export const PAUSE_MS = 60_000;
/** More stretches than this read as noise: longer pauses then join them. */
const STRETCHES = 40;
const DAY_MS = 86_400_000;
/** A break's share of the line, and the most all breaks together may take. */
export const BREAK_SHARE = 0.005;
const BREAKS_SHARE = 0.15;
/** Playing the whole line takes its real length, within these. */
const PLAY_MIN_S = 4;
const PLAY_MAX_S = 30;

const midnight = (t: number) => new Date(t).setHours(0, 0, 0, 0);
function nextMidnight(t: number) {
  const d = new Date(midnight(t));
  // By date, not 24 h: a day with a clock change is 23 or 25 h long.
  return d.setDate(d.getDate() + 1);
}

/** Sort, and join spans of one day closer than `pause`. */
export function merge(spans: Span[], pause: number): Span[] {
  const out: Span[] = [];
  for (const span of spans
    .filter((s) => Number.isFinite(s.start) && Number.isFinite(s.end) && s.end >= s.start)
    .sort((a, b) => a.start - b.start)) {
    const last = out.at(-1);
    if (
      last &&
      (span.start <= last.end ||
        (span.start - last.end <= pause && midnight(span.start) === midnight(last.end)))
    )
      last.end = Math.max(last.end, span.end);
    else out.push({ ...span });
  }
  return out;
}

function split(spans: Span[]): Span[] {
  return spans.flatMap(({ start, end }) => {
    const parts: Span[] = [];
    for (let at = start; ;) {
      const next = nextMidnight(at);
      if (end <= next) return [...parts, { start: at, end }];
      parts.push({ start: at, end: next });
      at = next;
    }
  });
}

/** A minute-long scan beside a camera's whole day must still be wide enough to touch. */
const weight = (ms: number) => Math.min(4, Math.max(0.4, Math.sqrt(ms / 600_000)));

export function axis(spans: Span[], fallback: Span): Axis {
  let pause = PAUSE_MS;
  let pieces = merge(spans, pause);
  while (pieces.length > STRETCHES && pause < DAY_MS) pieces = merge(spans, (pause *= 2));
  if (!pieces.length) pieces = [fallback];
  pieces = split(pieces).map((p) => ({ start: p.start, end: Math.max(p.end, p.start + 1) }));

  const gap = pieces.length > 1 ? Math.min(BREAK_SHARE, BREAKS_SHARE / (pieces.length - 1)) : 0;
  const total = pieces.reduce((sum, p) => sum + weight(p.end - p.start), 0);
  const room = 1 - gap * (pieces.length - 1);
  let x = 0;
  const stretches = pieces.map((p, i): Stretch => {
    const x0 = x;
    const x1 = i === pieces.length - 1 ? 1 : x0 + (room * weight(p.end - p.start)) / total;
    x = x1 + gap;
    const before = pieces[i - 1];
    const day = !before || midnight(before.start) !== midnight(p.start);
    return { t0: p.start, t1: p.end, x0, x1, day };
  });
  // There is always one: `fallback`.
  const none = { t0: fallback.start, t1: fallback.end, x0: 0, x1: 1, day: true };
  const first = stretches[0] ?? none;
  const last = stretches.at(-1) ?? none;
  const at = (t: number) => stretches.findLast((s) => s.t0 <= t) ?? first;
  const share = (v: number, a: number, b: number) => Math.min(1, Math.max(0, (v - a) / (b - a)));
  const busy = stretches.reduce((sum, s) => sum + s.t1 - s.t0, 0) / 1000;
  return {
    stretches,
    start: first.t0,
    end: last.t1,
    at,
    toX(t) {
      const s = at(t);
      return s.x0 + share(t, s.t0, s.t1) * (s.x1 - s.x0);
    },
    toT(v) {
      const s = stretches.find((k) => v <= k.x1 + gap / 2) ?? last;
      return Math.round(s.t0 + share(v, s.x0, s.x1) * (s.t1 - s.t0));
    },
    playSeconds: Math.min(PLAY_MAX_S, Math.max(PLAY_MIN_S, busy)),
  };
}
