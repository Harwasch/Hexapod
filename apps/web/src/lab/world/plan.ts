import { heightAt, SWATH } from "./terrain";
import { clamp, random } from "./noise";

/** A simulated pass: 412 broom plants on 3.2 acres, swept row by row along the contour. */
export const ROW_SPACING = 2.7;
export const ROWS = Math.floor((SWATH.z1 - SWATH.z0) / ROW_SPACING);
export const TARGET_COUNT = 412;
export const DRIVE_SPEED = 1;
/** Lean in, reach, grip, strain, pull, stow in the tray, fold: about 4 s of a hexapod's work. */
export const PULL_SECONDS = 3.8;
/** Pulled at this fraction of a pull: the gripper has the plant out of the ground. */
export const PULLED_AT = 0.53;
/** The arm's yaw axis, metres ahead of the body's centre (FA-2 mount_x). */
export const TURRET_AHEAD = 0.26;
/**
 * Where the hexapod stands for a pull: the plant this far ahead of its centre and this far to
 * the side, in reach of the arm once the body leans in, and clear of the front feet.
 */
export const PLANT_AHEAD = 0.78;
export const PLANT_SIDE = 0.25;

export const rowZ = (k: number) => SWATH.z1 - ROW_SPACING / 2 - ROW_SPACING * k;
export const rowDir = (k: number) => (k % 2 === 0 ? 1 : -1);
const X_START = SWATH.x0 + 1.5;
const X_END = SWATH.x1 - 1.5;

export interface Target {
  x: number;
  y: number;
  z: number;
  scale: number;
  turn: number;
  confidence: number;
  row: number;
  /** Simulation time at which the gripper has it out of the ground. */
  pulledAt: number;
}

function makeTargets(): Target[] {
  const next = random(11);
  const gauss = () => (next() + next() + next() - 1.5) * 1.15;
  const points: { x: number; z: number }[] = [];
  const far = (x: number, z: number) => points.every((p) => Math.hypot(p.x - x, p.z - z) > 0.75);
  const add = (x: number, z: number) => {
    const cx = clamp(x, SWATH.x0 + 1, SWATH.x1 - 1);
    let cz = clamp(z, SWATH.z0 + 0.4, SWATH.z1 - 0.4);
    // Keep plants off the row line, where the hexapod walks between them: at least 0.7 m
    // either side of it.
    const line = rowZ(clamp(Math.floor((SWATH.z1 - cz) / ROW_SPACING), 0, ROWS - 1));
    if (Math.abs(cz - line) < 0.7) cz = line + (cz >= line ? 0.7 : -0.7);
    if (far(cx, cz)) points.push({ x: cx, z: cz });
  };
  // Row 0, the one the camera rides along: four clusters, so the first minute is busy.
  for (const [cx, n] of [
    [-52, 6],
    [-41, 5],
    [-27, 7],
    [-12, 5],
    [6, 4],
    [24, 5],
  ] as const) {
    for (let i = 0; i < n; i++) add(cx + next() * 6 - 2, rowZ(0) + (next() * 2 - 1) * 1.1);
  }
  // The rest spread the way broom does: patches seeded from older plants.
  const patches = Array.from({ length: 30 }, () => ({
    x: SWATH.x0 + next() * (SWATH.x1 - SWATH.x0),
    z: SWATH.z0 + next() * (SWATH.z1 - SWATH.z0 - 4),
    r: 3 + next() * 8,
    w: 0.4 + next(),
  }));
  let guard = 0;
  while (points.length < TARGET_COUNT && guard++ < 20000) {
    const roll = next() * patches.reduce((s, p) => s + p.w, 0);
    let acc = 0;
    const patch = patches.find((p) => (acc += p.w) >= roll) ?? patches[0];
    if (!patch) break;
    add(patch.x + gauss() * patch.r, patch.z + gauss() * patch.r);
  }
  return points.slice(0, TARGET_COUNT).map(({ x, z }) => ({
    x,
    z,
    y: heightAt(x, z),
    // Year-2 regrowth: 0.35–0.7 m plants, shorter than the robot's mast.
    scale: 0.38 + next() * 0.4,
    turn: next() * Math.PI * 2,
    confidence: 0.84 + next() * 0.15,
    row: clamp(Math.floor((SWATH.z1 - z) / ROW_SPACING), 0, ROWS - 1),
    pulledAt: Infinity,
  }));
}

export type Segment =
  /** Walking in a straight line; z0/z1 let the hexapod crab sideways toward a plant. */
  | {
      kind: "drive";
      t0: number;
      t1: number;
      row: number;
      x0: number;
      x1: number;
      z0: number;
      z1: number;
    }
  | { kind: "pull"; t0: number; t1: number; row: number; x: number; z: number; target: number }
  | { kind: "turn"; t0: number; t1: number; row: number; x: number };

export interface Plan {
  targets: Target[];
  segments: Segment[];
  duration: number;
  /** Pull times, ascending, for counting. */
  pulls: number[];
}

export function makePlan(): Plan {
  const targets = makeTargets();
  const segments: Segment[] = [];
  let t = 0;
  const drive = (k: number, x0: number, x1: number, z0: number, z1: number) => {
    const d = Math.hypot(x1 - x0, z1 - z0) / DRIVE_SPEED;
    segments.push({ kind: "drive", t0: t, t1: t + d, row: k, x0, x1, z0, z1 });
    t += d;
  };
  for (let k = 0; k < ROWS; k++) {
    const dir = rowDir(k);
    const line = rowZ(k);
    let x = dir > 0 ? X_START : X_END;
    let z = line;
    const order = targets
      .map((target, i) => ({ target, i }))
      .filter(({ target }) => target.row === k)
      .sort((a, b) => (a.target.x - b.target.x) * dir);
    for (const { target, i } of order) {
      const want = target.x - dir * PLANT_AHEAD;
      const stop =
        dir > 0 ? Math.max(x, Math.min(want, X_END)) : Math.min(x, Math.max(want, X_START));
      // Crab toward the plant's side of the row, so it stands PLANT_SIDE off the body's line.
      const side = target.z >= line ? 1 : -1;
      const zStop = target.z - side * PLANT_SIDE;
      if (Math.abs(stop - x) > 0.01 || Math.abs(zStop - z) > 0.01) {
        drive(k, x, stop, z, zStop);
        x = stop;
        z = zStop;
      }
      segments.push({ kind: "pull", t0: t, t1: t + PULL_SECONDS, row: k, x, z, target: i });
      target.pulledAt = t + PULL_SECONDS * PULLED_AT;
      t += PULL_SECONDS;
    }
    drive(k, x, dir > 0 ? X_END : X_START, z, line);
    if (k < ROWS - 1) {
      segments.push({ kind: "turn", t0: t, t1: t + 5, row: k, x: dir > 0 ? X_END : X_START });
      t += 5;
    }
  }
  const pulls = targets.map((target) => target.pulledAt).sort((a, b) => a - b);
  return { targets, segments, duration: t, pulls };
}

export interface RoverState {
  x: number;
  z: number;
  /** Rotation about y; 0 faces +x. */
  heading: number;
  row: number;
  pull: { target: number; phase: number } | null;
  /** Square metres swept so far. */
  covered: number;
}

export function segmentAt(plan: Plan, t: number): Segment {
  const s = plan.segments;
  let lo = 0;
  let hi = s.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if ((s[mid]?.t0 ?? 0) <= t) lo = mid;
    else hi = mid - 1;
  }
  const found = s[lo];
  if (!found) throw new Error("empty plan");
  return found;
}

export function roverAt(plan: Plan, time: number, out: RoverState): RoverState {
  const t = clamp(time, 0, plan.duration);
  const seg = segmentAt(plan, t);
  const f = seg.t1 > seg.t0 ? clamp((t - seg.t0) / (seg.t1 - seg.t0)) : 1;
  const dir = rowDir(seg.row);
  const rowLength = X_END - X_START;
  out.row = seg.row;
  out.pull = null;
  out.heading = dir > 0 ? 0 : Math.PI;
  out.z = rowZ(seg.row);
  let along: number;
  if (seg.kind === "drive") {
    out.x = seg.x0 + (seg.x1 - seg.x0) * f;
    out.z = seg.z0 + (seg.z1 - seg.z0) * f;
    along = Math.abs(out.x - (dir > 0 ? X_START : X_END));
  } else if (seg.kind === "pull") {
    out.x = seg.x;
    out.z = seg.z;
    out.pull = { target: seg.target, phase: f };
    along = Math.abs(out.x - (dir > 0 ? X_START : X_END));
  } else {
    // A U-turn uphill to the next row, bulging past the row end: a left turn at the east end,
    // a right turn at the west end, so the body always faces the way it walks.
    const r = ROW_SPACING / 2;
    const a = f * Math.PI;
    out.x = seg.x + dir * Math.sin(a) * r;
    out.z = rowZ(seg.row) - r + Math.cos(a) * r;
    out.heading = dir > 0 ? a : Math.PI - a;
    along = rowLength;
  }
  out.covered = (seg.row * rowLength + along) * ROW_SPACING;
  return out;
}

/** Plants out of the ground by time t. */
export function pulledBy(plan: Plan, t: number): number {
  const p = plan.pulls;
  let lo = 0;
  let hi = p.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if ((p[mid] ?? Infinity) <= t) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}
