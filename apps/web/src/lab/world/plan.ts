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

/**
 * The film's chase opens on these three row-0 plants (the first two pulls and the walk toward
 * the third), so they keep the positions, sizes and turns the chase was framed on.
 */
const CHASE_PLANTS = [
  { x: -53.9958, z: 51.9285, scale: 0.4428, turn: 2.8303 },
  { x: -53.5731, z: 53.6, scale: 0.4358, turn: 5.885 },
  { x: -52.7476, z: 53.35, scale: 0.5356, turn: 0.0648 },
] as const;
/** No other row-0 plant west of this, so the chase's first pulls stay the ones above. */
const CHASE_CLEAR_X = -51.4;

/**
 * Broom spreads the way a seed shrub does: patches round older plants (seed falls within a few
 * metres; ants and runoff carry some further), seedlings and small plants round the bigger ones,
 * and open grass between patches. A Thomas cluster process: patch centres, then plants scattered
 * round each with its own spread, the bigger ones nearer the centre. The plants do not follow
 * the rows: the robot crabs toward each one wherever it stands in the row's band.
 */
function makeTargets(): Target[] {
  const next = random(11);
  const gauss = () => (next() + next() + next() - 1.5) * 1.15;
  const points: { x: number; z: number; scale: number; turn: number }[] = CHASE_PLANTS.map((p) => ({
    ...p,
  }));
  const room = (x: number, z: number, r: number) =>
    points.every((p) => Math.hypot(p.x - x, p.z - z) > r);
  const add = (x: number, z: number, core: number) => {
    if (x < SWATH.x0 + 1 || x > SWATH.x1 - 1 || z < SWATH.z0 + 0.4 || z > SWATH.z1 - 0.4) return;
    const row = Math.floor((SWATH.z1 - z) / ROW_SPACING);
    if (row === 0 && x < CHASE_CLEAR_X) return;
    // Older (taller) near the patch centre, seedlings on its fringe; skewed young.
    const age = clamp(next() ** 1.6 * (0.35 + 0.9 * core));
    const scale = 0.24 + 0.74 * age;
    // Small plants tuck in close to big ones; big ones need more room.
    if (room(x, z, 0.35 + 0.45 * age)) points.push({ x, z, scale, turn: next() * Math.PI * 2 });
  };
  const patches: { x: number; z: number; r: number; w: number }[] = [];
  // Row 0, the one the camera rides along: patches straddling it, so the first minute is busy.
  for (const cx of [-48, -36, -22, -6, 12, 31]) {
    patches.push({
      x: cx + next() * 6 - 3,
      z: rowZ(0) + gauss() * 1.2,
      r: 1.6 + next() * 2.2,
      w: 1.4,
    });
  }
  // The rest of the swath: patches of every size, with open ground between them.
  for (let i = 0; i < 34; i++) {
    patches.push({
      x: SWATH.x0 + next() * (SWATH.x1 - SWATH.x0),
      z: SWATH.z0 + next() * (SWATH.z1 - SWATH.z0 - 4),
      r: 1.5 + next() ** 1.5 * 7,
      w: 0.3 + next() ** 2 * 1.6,
    });
  }
  const total = patches.reduce((s, p) => s + p.w, 0);
  let guard = 0;
  while (points.length < TARGET_COUNT && guard++ < 40000) {
    if (next() < 0.06) {
      // A stray: seed carried off by ants or water, a lone plant in the open.
      add(SWATH.x0 + next() * (SWATH.x1 - SWATH.x0), SWATH.z0 + next() * (SWATH.z1 - SWATH.z0), 0);
      continue;
    }
    const roll = next() * total;
    let acc = 0;
    const patch = patches.find((p) => (acc += p.w) >= roll) ?? patches[0];
    if (!patch) break;
    const dx = gauss() * patch.r;
    const dz = gauss() * patch.r;
    const core = Math.exp(-(dx * dx + dz * dz) / (2 * patch.r * patch.r));
    add(patch.x + dx, patch.z + dz, core);
  }
  return points.slice(0, TARGET_COUNT).map(({ x, z, scale, turn }) => ({
    x,
    z,
    y: heightAt(x, z),
    // Year-2 regrowth and the seedlings round it: 0.2-0.9 m plants, shorter than the mast.
    scale,
    turn,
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
