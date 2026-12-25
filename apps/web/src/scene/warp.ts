/**
 * The timeline's time axis: busy stretches keep their full, linear width and every quiet gap
 * longer than `threshold` shrinks to a small fixed share of the track. Positions are 0..1;
 * times are real epoch ms both ways, so a seek still sends the real instant.
 */
export interface Span {
  start: number;
  end: number;
}
export interface Segment {
  t0: number;
  t1: number;
  x0: number;
  x1: number;
  gap: boolean;
}
export interface Warp {
  start: number;
  end: number;
  segments: Segment[];
  gaps: Segment[];
  /** Real time to track position, clamped to [start, end]. */
  toX: (t: number) => number;
  /** Track position to real time, clamped to [0, 1]. */
  toT: (x: number) => number;
  /** Playback: a time inside a collapsed gap moves to the gap's end. */
  skip: (t: number) => number;
}

/** Gaps shorter than this stay linear: a pause, not an idle stretch. */
export const GAP_THRESHOLD_MS = 60000;
/** Each collapsed gap's share of the track, and the most all gaps together may take. */
export const GAP_SHARE = 0.04;
export const GAPS_MAX_SHARE = 0.4;

/** Clip to [start, end], sort and merge overlapping or touching spans. */
export function merge(spans: Span[], start: number, end: number): Span[] {
  const out: Span[] = [];
  for (const span of spans
    .map((s) => ({ start: Math.max(start, s.start), end: Math.min(end, s.end) }))
    .filter((s) => Number.isFinite(s.start) && Number.isFinite(s.end) && s.end >= s.start)
    .sort((a, b) => a.start - b.start)) {
    const last = out.at(-1);
    if (last && span.start <= last.end) last.end = Math.max(last.end, span.end);
    else out.push({ ...span });
  }
  return out;
}

export function warp(
  start: number,
  end: number,
  spans: Span[],
  { threshold = GAP_THRESHOLD_MS, share = GAP_SHARE, maxShare = GAPS_MAX_SHARE } = {},
): Warp {
  if (!(end > start)) end = start + 1;
  // Alternate quiet and busy pieces from start to end; short quiet pieces count as busy.
  const pieces: { t0: number; t1: number; gap: boolean }[] = [];
  let at = start;
  const push = (t0: number, t1: number, gap: boolean) => {
    if (t1 <= t0) return;
    const last = pieces.at(-1);
    if (last && !last.gap && !gap) last.t1 = t1;
    else pieces.push({ t0, t1, gap });
  };
  for (const span of merge(spans, start, end)) {
    push(at, span.start, span.start - at > threshold);
    push(span.start, span.end, false);
    at = span.end;
  }
  push(at, end, end - at > threshold);
  const gapCount = pieces.filter((p) => p.gap).length;
  const linear = pieces.reduce((sum, p) => sum + (p.gap ? 0 : p.t1 - p.t0), 0);
  // All quiet: the gaps share the track equally.
  const gapShare = linear > 0 ? Math.min(share, maxShare / Math.max(1, gapCount)) : 1 / gapCount;
  const linearShare = 1 - gapShare * gapCount;
  let x = 0;
  const segments = pieces.map((p) => {
    const width = p.gap ? gapShare : (linearShare * (p.t1 - p.t0)) / linear;
    const segment = { ...p, x0: x, x1: x + width };
    x += width;
    return segment;
  });
  // Close rounding so the last position is exactly 1.
  const last = segments[segments.length - 1];
  if (last) last.x1 = 1;
  const lerp = (a0: number, a1: number, b0: number, b1: number, v: number) =>
    a1 === a0 ? b0 : b0 + ((v - a0) / (a1 - a0)) * (b1 - b0);
  /** The first segment whose end is at or past `value`. */
  function find(value: number, key: "t" | "x"): Segment {
    const hi = key === "t" ? "t1" : "x1";
    let a = 0;
    let b = segments.length - 1;
    while (a < b) {
      const m = (a + b) >> 1;
      if (value > (segments[m]?.[hi] ?? Infinity)) a = m + 1;
      else b = m;
    }
    // There is always one piece: end > start.
    return segments[a] ?? { t0: start, t1: end, x0: 0, x1: 1, gap: false };
  }
  return {
    start,
    end,
    segments,
    gaps: segments.filter((s) => s.gap),
    toX: (t) => {
      const v = Math.min(end, Math.max(start, t));
      const s = find(v, "t");
      return lerp(s.t0, s.t1, s.x0, s.x1, v);
    },
    toT: (x) => {
      const v = Math.min(1, Math.max(0, x));
      const s = find(v, "x");
      return lerp(s.x0, s.x1, s.t0, s.t1, v);
    },
    skip: (t) => {
      const s = find(Math.min(end, Math.max(start, t)), "t");
      return s.gap && t > s.t0 && t < s.t1 ? s.t1 : t;
    },
  };
}

/** A gap's length in words: "45 s", "12 min", "2 h 5 min", "3 d". */
export function duration(ms: number) {
  const s = Math.round(ms / 1000);
  if (s < 60) return String(s) + " s";
  const min = Math.round(ms / 60000);
  if (min < 60) return String(min) + " min";
  const h = Math.floor(min / 60);
  if (h < 48) return String(h) + " h" + (min % 60 ? " " + String(min % 60) + " min" : "");
  return String(Math.round(h / 24)) + " d";
}
