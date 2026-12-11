/**
 * The film's chapters and its clock: for every rendered frame, which chapter it is in, how far
 * through it (u, 0..1, the chapter's last frame at u = 1) and the simulation time it shows.
 *
 * Authored for the scroll design in offers/v3/research/scroll-ux.md: each chapter has its own
 * duration at 1x, and the overview sweeps the pass at a rows-per-second budget instead of the
 * engine's smoothstep over the whole pass.
 */
import { type Plan, ROWS } from "../../../../apps/web/src/lab/world/plan";
import { clamp, smooth } from "../../../../apps/web/src/lab/world/noise";

export const FPS = 24;

export type ChapterName = "opening" | "descent" | "chase" | "overview" | "map" | "end";

export interface ChapterSpec {
  name: ChapterName;
  /** Frames rendered for the chapter (a hold renders one). */
  frames: number;
  hold: boolean;
  /** Seconds the player gives the chapter at 1x (holds: how long it rests). */
  seconds: number;
}

/**
 * Frame counts: 1 + 84 + 204 + 216 + 1 + 24 = 530 per crop. The map hold is the overview's
 * last frame again (`source` in the JSON), so 529 distinct renders per crop, 1,058 for both.
 */
export const CHAPTERS: readonly ChapterSpec[] = [
  { name: "opening", frames: 1, hold: true, seconds: 1 },
  { name: "descent", frames: 84, hold: false, seconds: 84 / FPS },
  { name: "chase", frames: 204, hold: false, seconds: 204 / FPS },
  { name: "overview", frames: 216, hold: false, seconds: 216 / FPS },
  { name: "map", frames: 1, hold: true, seconds: 1.5 },
  { name: "end", frames: 24, hold: false, seconds: 24 / FPS },
];

// ---------------------------------------------------------------------------------------------
// Chase: two pulls at close to real speed (each 3.8 s pull plays in 3 s, about 1.27x) so the
// reach, grip and lift read; the walking between them runs faster (about 3.1x; a tripod swing
// still spans several frames), easing in from a standstill and down into each pull. Same 204
// frames as the old three pulls at 3.7x, so the render cost does not change.

/** Sim seconds per screen second, before the chase is scaled to its frame count. */
export const CHASE_WALK_RATE = 2.8;
export const CHASE_PULL_RATE = 1.15;
/** The chase shows this many whole pulls and hands over walking toward the next. */
export const CHASE_PULLS = 2;

const pullSegments = (plan: Plan) => plan.segments.filter((s) => s.kind === "pull");

/** Sim time at which the chase hands over to the overview. */
export function chaseEnd(plan: Plan): number {
  const pulls = pullSegments(plan);
  const last = pulls[CHASE_PULLS - 1];
  const next = pulls[CHASE_PULLS];
  if (!last || !next) throw new Error("plan has too few pulls for the chase");
  return last.t1 + 0.65 * (next.t0 - last.t1);
}

/**
 * Sim seconds of slow-down before a pull and of speed-up after it. The plan stops the robot dead
 * for a pull (1 m/s to 0), so the clock eases down to the pull rate first: at the walking rate
 * the stop jolted the chase camera, which follows the robot, by about 2.4 m/s in a frame.
 */
export const CHASE_RAMP = 0.5;
/** The chase also eases its clock to this fraction over its last sim seconds, so the camera
 * is nearly still when the overview's climb takes over. */
const END_EASE = { seconds: 0.6, to: 0.35 } as const;

function chaseRate(plan: Plan, t: number, end: number): number {
  let pulling = 0;
  for (const s of pullSegments(plan)) {
    if (s.t0 - CHASE_RAMP > t) break;
    pulling = Math.max(
      pulling,
      smooth(s.t0 - CHASE_RAMP, s.t0, t) * (1 - smooth(s.t1, s.t1 + CHASE_RAMP, t)),
    );
  }
  const base = CHASE_WALK_RATE + (CHASE_PULL_RATE - CHASE_WALK_RATE) * pulling;
  const out = 1 - (1 - END_EASE.to) * smooth(end - END_EASE.seconds, end, t);
  return base * (0.3 + 0.7 * smooth(0, 0.8, t)) * out;
}

export interface ChaseClock {
  /** Sim time for each chase frame (frame k at u = (k + 1) / frames). */
  times: number[];
  /** The uniform factor applied to the authored rates to land on the frame count. */
  scale: number;
}

export function chaseClock(plan: Plan, frames: number): ChaseClock {
  const end = chaseEnd(plan);
  const dt = 1e-3;
  const n = Math.ceil(end / dt);
  // Screen seconds elapsed at each sim step (trapezoid rule on 1 / rate).
  const tau = new Float64Array(n + 1);
  for (let i = 1; i <= n; i++) {
    const a = Math.min((i - 1) * dt, end);
    const b = Math.min(i * dt, end);
    tau[i] =
      (tau[i - 1] ?? 0) +
      ((b - a) * (1 / chaseRate(plan, a, end) + 1 / chaseRate(plan, b, end))) / 2;
  }
  const total = tau[n] ?? 1;
  const scale = total / (frames / FPS);
  const times: number[] = [];
  let i = 0;
  for (let k = 0; k < frames; k++) {
    const want = ((k + 1) / frames) * total;
    while (i < n && (tau[i + 1] ?? Infinity) < want) i++;
    const a = tau[i] ?? 0;
    const b = tau[i + 1] ?? a;
    const f = b > a ? clamp((want - a) / (b - a)) : 0;
    times.push(k === frames - 1 ? end : Math.min(end, (i + f) * dt));
  }
  return { times, scale };
}

// ---------------------------------------------------------------------------------------------
// Overview: the rest of the pass on a rows-per-second budget. The first rows at about 1 row/s
// so the turns read, then up to the peak and an ease-out onto the last row's end.

/** Row position (row index + fraction through its sim time) of a sim time, and back. */
export function rowStarts(plan: Plan): number[] {
  const starts: number[] = [];
  for (const s of plan.segments) starts[s.row] ??= s.t0;
  starts[ROWS] = plan.duration;
  return starts;
}

export function rowPosAt(starts: readonly number[], t: number): number {
  for (let k = 0; k < ROWS; k++) {
    const a = starts[k] ?? 0;
    const b = starts[k + 1] ?? a;
    if (t < b || k === ROWS - 1) return k + clamp((t - a) / Math.max(b - a, 1e-9));
  }
  return ROWS;
}

export function timeAtRowPos(starts: readonly number[], r: number): number {
  const k = clamp(Math.floor(r), 0, ROWS - 1);
  const a = starts[k] ?? 0;
  const b = starts[k + 1] ?? a;
  return a + (b - a) * clamp(r - k);
}

/** The shape of the rows-per-second budget: slow, then up to the peak, then a stop. */
export const OVERVIEW_RATE = {
  slow: 1,
  /** Seconds: reach the slow rate, leave it, reach the peak, start the ease-out. */
  slowIn: 0.8,
  slowOut: 3.6,
  peakIn: 4.8,
  easeOut: 8.5,
} as const;

/** Rows per second at screen time s, as slow part + peak * peak part. */
function rateParts(s: number, T: number): [number, number] {
  const R = OVERVIEW_RATE;
  const up = smooth(0, R.slowIn, s);
  const toPeak = smooth(R.slowOut, R.peakIn, s);
  const stop = 1 - smooth(R.easeOut, T, s);
  return [R.slow * up * (1 - toPeak) * stop, toPeak * stop];
}

export interface OverviewClock {
  times: number[];
  /** Row position per frame. */
  rows: number[];
  /** Rows per second per frame, and the peak rate the budget settled on. */
  rates: number[];
  peak: number;
}

export function overviewClock(plan: Plan, frames: number, startT: number): OverviewClock {
  const starts = rowStarts(plan);
  const r0 = rowPosAt(starts, startT);
  const T = frames / FPS;
  const sub = 400;
  const h = 1 / FPS / sub;
  // Integrate both parts once to find the peak that ends the sweep on the last row.
  const slow: number[] = [0];
  const fast: number[] = [0];
  let a = 0;
  let b = 0;
  for (let k = 0; k < frames; k++) {
    for (let j = 0; j < sub; j++) {
      const s0 = (k * sub + j) * h;
      const p = rateParts(s0, T);
      const q = rateParts(s0 + h, T);
      a += ((p[0] + q[0]) * h) / 2;
      b += ((p[1] + q[1]) * h) / 2;
    }
    slow.push(a);
    fast.push(b);
  }
  const peak = (ROWS - r0 - a) / b;
  const rows: number[] = [];
  const rates: number[] = [];
  const times: number[] = [];
  for (let k = 0; k < frames; k++) {
    const r = k === frames - 1 ? ROWS : r0 + (slow[k + 1] ?? 0) + peak * (fast[k + 1] ?? 0);
    const [ps, pf] = rateParts((k + 1) / FPS, T);
    rows.push(r);
    rates.push(ps + peak * pf);
    times.push(k === frames - 1 ? plan.duration : Math.max(startT, timeAtRowPos(starts, r)));
  }
  return { times, rows, rates, peak };
}
