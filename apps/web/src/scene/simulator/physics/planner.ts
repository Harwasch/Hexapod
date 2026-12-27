/**
 * Where a ground robot can drive, and a path there. Works in the physics frame (Z up) from
 * the same solids MuJoCo collides with: a cell is blocked when anything solid sits in the
 * band between the robot's highest step and its top, or when there is no floor under it.
 * Things above the robot's top (a tabletop) don't block, so it drives under tables.
 */
import { at, rotate, type QuatWXYZ } from "./frame";
import type { Manifest, PhysicsPose } from "./manifest";
import type { RobotSpec } from "./robots";

export const RES = 0.04; // m per cell
const MARGIN = 0.015; // m kept clear beyond the footprint

export interface Grid {
  x0: number;
  y0: number;
  nx: number;
  ny: number;
  res: number;
  /** 1 where a solid is in the band (or no floor). */
  solid: Uint8Array;
  /** Distance to the nearest solid cell, m. */
  clearance: Float32Array;
  /** Floor height per cell, NaN where there is none. */
  floor: Float32Array;
}

type Pt = [number, number];

/** A convex polygon (counter-clockwise or not) of the points' 2D hull. */
export function hull2d(points: Pt[]): Pt[] {
  const p = [...points].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (p.length < 3) return p;
  const cross = (o: Pt, a: Pt, b: Pt) =>
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lower: Pt[] = [];
  for (const q of p) {
    for (let n = lower.length; n >= 2; n = lower.length) {
      const [o, a] = [lower[n - 2], lower[n - 1]];
      if (!o || !a || cross(o, a, q) > 0) break;
      lower.pop();
    }
    lower.push(q);
  }
  const upper: Pt[] = [];
  for (const q of [...p].reverse()) {
    for (let n = upper.length; n >= 2; n = upper.length) {
      const [o, a] = [upper[n - 2], upper[n - 1]];
      if (!o || !a || cross(o, a, q) > 0) break;
      upper.pop();
    }
    upper.push(q);
  }
  return lower.slice(0, -1).concat(upper.slice(0, -1));
}

/** Distance from a point to a convex polygon (0 inside). */
export function polyDistance(poly: Pt[], x: number, y: number) {
  const first = poly[0];
  if (!first) return Infinity;
  if (poly.length === 1) return Math.hypot(x - first[0], y - first[1]);
  let inside = poly.length >= 3;
  let best = Infinity;
  let sign = 0;
  for (let i = 0; i < poly.length; i++) {
    const a = poly[i] ?? first;
    const b = poly[(i + 1) % poly.length] ?? first;
    const ex = b[0] - a[0],
      ey = b[1] - a[1];
    const c = ex * (y - a[1]) - ey * (x - a[0]);
    if (c !== 0) {
      if (sign === 0) sign = Math.sign(c);
      else if (Math.sign(c) !== sign) inside = false;
    }
    const len2 = ex * ex + ey * ey || 1e-12;
    const t = Math.max(0, Math.min(1, ((x - a[0]) * ex + (y - a[1]) * ey) / len2));
    best = Math.min(best, Math.hypot(x - a[0] - t * ex, y - a[1] - t * ey));
  }
  return inside ? 0 : best;
}

interface Footprint {
  id?: string;
  poly: Pt[];
  zlo: number;
  zhi: number;
}

/** Solids as 2D footprints with a height range, physics frame. */
export function footprints(
  manifest: Manifest,
  poses: Map<string, PhysicsPose>,
  hidden: Set<string>,
) {
  const out: Footprint[] = [];
  const add = (pts: [number, number, number][], id?: string) => {
    let zlo = Infinity,
      zhi = -Infinity;
    for (const p of pts) {
      zlo = Math.min(zlo, p[2]);
      zhi = Math.max(zhi, p[2]);
    }
    out.push({ id, poly: hull2d(pts.map((p) => [p[0], p[1]] as Pt)), zlo, zhi });
  };
  for (const g of manifest.shell) {
    if (g.type === "hfield") continue; // ground: `floorAt` reads its height
    if (g.type === "mesh") {
      const pts: [number, number, number][] = [];
      for (let i = 0; i + 2 < g.vertices.length; i += 3)
        pts.push([at(g.vertices, i), at(g.vertices, i + 1), at(g.vertices, i + 2)]);
      add(pts);
      continue;
    }
    const q = g.quat as QuatWXYZ;
    const corners: [number, number, number][] = [];
    for (const sx of [-1, 1])
      for (const sy of [-1, 1])
        for (const sz of [-1, 1]) {
          const r = rotate(q, [
            sx * (g.size[0] ?? 0),
            sy * (g.size[1] ?? 0),
            sz * (g.size[2] ?? 0),
          ]);
          corners.push([r[0] + (g.pos[0] ?? 0), r[1] + (g.pos[1] ?? 0), r[2] + (g.pos[2] ?? 0)]);
        }
    add(corners);
  }
  for (const o of manifest.objects) {
    if (hidden.has(o.id)) continue;
    const pose = poses.get(o.id) ?? { pos: [0, 0, 0], quat: [1, 0, 0, 0] };
    for (const part of o.parts) {
      const pts: [number, number, number][] = [];
      for (let i = 0; i + 2 < part.length; i += 3) {
        const r = rotate(pose.quat, [at(part, i), at(part, i + 1), at(part, i + 2)]);
        pts.push([r[0] + pose.pos[0], r[1] + pose.pos[1], r[2] + pose.pos[2]]);
      }
      add(pts, o.id);
    }
  }
  return out;
}

// Roundoff from the two quaternion products and the projection, scaled to
// the coordinates in metres. This is numerical contact, not a safety margin.
const roundoff = 32 * Number.EPSILON;

// hull2d walks counterclockwise. A separating edge has the other hull entirely
// on its right. Touching is allowed, including contact with the floor.
function separates(a: Pt[], b: Pt[]) {
  return a.some(([x, y], i) => {
    const next = a[(i + 1) % a.length];
    if (!next) return false;
    const dx = next[0] - x,
      dy = next[1] - y;
    if (!dx && !dy) return false;
    const epsilon = roundoff * Math.max(1, Math.abs(x), Math.abs(y)) * Math.hypot(dx, dy);
    return b.every(([u, v]) => dx * (v - y) - dy * (u - x) <= epsilon);
  });
}

/** Conservative for tilted solids. Check each convex piece separately, including
 * fixed furniture, before MuJoCo has a chance to push anything out of the way. */
export function conflicts(
  manifest: Manifest,
  poses: Map<string, PhysicsPose>,
  hidden: Set<string>,
  live: Set<string>,
) {
  const parts = footprints(manifest, poses, hidden);
  const rejected = new Set<string>();
  for (const a of parts) {
    if (!a.id || !live.has(a.id) || rejected.has(a.id)) continue;
    for (const b of parts) {
      const epsilon = roundoff * Math.max(1, Math.abs(a.zlo), Math.abs(b.zlo));
      if (a.id === b.id || a.zlo >= b.zhi - epsilon || b.zlo >= a.zhi - epsilon) continue;
      if (!separates(a.poly, b.poly) && !separates(b.poly, a.poly)) {
        rejected.add(a.id);
        break;
      }
    }
  }
  return rejected;
}

/**
 * Build the grid. `floorAt(x, y)` gives the floor height under a point, as seen from just
 * above the robot's top, or NaN for none (a hole, a stair edge).
 */
export function buildGrid(
  manifest: Manifest,
  poses: Map<string, PhysicsPose>,
  hidden: Set<string>,
  robot: RobotSpec,
  floorAt: (x: number, y: number) => number,
  bounds?: { x0: number; y0: number; x1: number; y1: number },
): Grid {
  const solids = footprints(manifest, poses, hidden);
  let b = bounds;
  if (!b) {
    b = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
    for (const s of solids)
      for (const [x, y] of s.poly) {
        b.x0 = Math.min(b.x0, x);
        b.y0 = Math.min(b.y0, y);
        b.x1 = Math.max(b.x1, x);
        b.y1 = Math.max(b.y1, y);
      }
    for (const g of manifest.shell) {
      if (g.type !== "hfield") continue;
      b.x0 = Math.min(b.x0, at(g.pos, 0) - at(g.size, 0));
      b.y0 = Math.min(b.y0, at(g.pos, 1) - at(g.size, 1));
      b.x1 = Math.max(b.x1, at(g.pos, 0) + at(g.size, 0));
      b.y1 = Math.max(b.y1, at(g.pos, 1) + at(g.size, 1));
    }
  }
  const nx = Math.max(1, Math.ceil((b.x1 - b.x0) / RES));
  const ny = Math.max(1, Math.ceil((b.y1 - b.y0) / RES));
  const solid = new Uint8Array(nx * ny);
  const floor = new Float32Array(nx * ny);
  const cx = (i: number) => b.x0 + (i + 0.5) * RES;
  const cy = (j: number) => b.y0 + (j + 0.5) * RES;
  for (let j = 0; j < ny; j++)
    for (let i = 0; i < nx; i++) floor[j * nx + i] = floorAt(cx(i), cy(j));
  const reach = RES * Math.SQRT1_2; // a solid touching the cell, not only its centre
  for (const s of solids) {
    let x0 = Infinity,
      x1 = -Infinity,
      y0 = Infinity,
      y1 = -Infinity;
    for (const [x, y] of s.poly) {
      x0 = Math.min(x0, x);
      x1 = Math.max(x1, x);
      y0 = Math.min(y0, y);
      y1 = Math.max(y1, y);
    }
    const i0 = Math.max(0, Math.floor((x0 - b.x0) / RES) - 1);
    const i1 = Math.min(nx - 1, Math.ceil((x1 - b.x0) / RES) + 1);
    const j0 = Math.max(0, Math.floor((y0 - b.y0) / RES) - 1);
    const j1 = Math.min(ny - 1, Math.ceil((y1 - b.y0) / RES) + 1);
    for (let j = j0; j <= j1; j++)
      for (let i = i0; i <= i1; i++) {
        const k = j * nx + i;
        if (solid[k]) continue;
        const f = floor[k] ?? NaN;
        const base = Number.isFinite(f) ? f : 0;
        // The band the robot's body sweeps: above its highest step, below its top.
        if (s.zhi <= base + robot.step || s.zlo >= base + robot.height + 0.01) continue;
        if (polyDistance(s.poly, cx(i), cy(j)) <= reach) solid[k] = 1;
      }
  }
  for (let k = 0; k < solid.length; k++) if (!Number.isFinite(floor[k])) solid[k] = 1;
  // A step up the robot can't climb blocks too.
  for (let j = 0; j < ny; j++)
    for (let i = 0; i < nx; i++) {
      const f = at(floor, j * nx + i);
      for (const [di, dj] of [
        [1, 0],
        [0, 1],
      ] as const) {
        if (i + di >= nx || j + dj >= ny) continue;
        const g = at(floor, (j + dj) * nx + i + di);
        if (Math.abs(f - g) > robot.step)
          solid[(f > g ? j : j + dj) * nx + (f > g ? i : i + di)] = 1;
      }
    }
  return {
    x0: b.x0,
    y0: b.y0,
    nx,
    ny,
    res: RES,
    solid,
    floor,
    clearance: distanceField(solid, nx, ny),
  };
}

/** Two-pass chamfer distance to the nearest solid cell, in metres. */
function distanceField(solid: Uint8Array, nx: number, ny: number) {
  const d = new Float32Array(nx * ny).fill(1e9);
  for (let k = 0; k < d.length; k++) if (solid[k]) d[k] = 0;
  const a = RES,
    c = RES * Math.SQRT2;
  for (let j = 0; j < ny; j++)
    for (let i = 0; i < nx; i++) {
      const k = j * nx + i;
      if (i > 0) d[k] = Math.min(d[k] ?? 1e9, (d[k - 1] ?? 1e9) + a);
      if (j > 0) {
        d[k] = Math.min(d[k] ?? 1e9, (d[k - nx] ?? 1e9) + a);
        if (i > 0) d[k] = Math.min(d[k] ?? 1e9, (d[k - nx - 1] ?? 1e9) + c);
        if (i < nx - 1) d[k] = Math.min(d[k] ?? 1e9, (d[k - nx + 1] ?? 1e9) + c);
      }
    }
  for (let j = ny - 1; j >= 0; j--)
    for (let i = nx - 1; i >= 0; i--) {
      const k = j * nx + i;
      if (i < nx - 1) d[k] = Math.min(d[k] ?? 1e9, (d[k + 1] ?? 1e9) + a);
      if (j < ny - 1) {
        d[k] = Math.min(d[k] ?? 1e9, (d[k + nx] ?? 1e9) + a);
        if (i < nx - 1) d[k] = Math.min(d[k] ?? 1e9, (d[k + nx + 1] ?? 1e9) + c);
        if (i > 0) d[k] = Math.min(d[k] ?? 1e9, (d[k + nx - 1] ?? 1e9) + c);
      }
    }
  return d;
}

export function cellOf(g: Grid, x: number, y: number): [number, number] {
  return [Math.floor((x - g.x0) / g.res), Math.floor((y - g.y0) / g.res)];
}

export function free(g: Grid, robot: RobotSpec, i: number, j: number) {
  if (i < 0 || j < 0 || i >= g.nx || j >= g.ny) return false;
  // Cell centres sit up to half a cell from the true edge of a solid.
  return at(g.clearance, j * g.nx + i) >= robot.radius + MARGIN + g.res / 2;
}

/** Mark a spot solid (something the bumper found that the scan missed). */
export function block(g: Grid, x: number, y: number, radius: number) {
  const [ci, cj] = cellOf(g, x, y);
  const r = Math.ceil(radius / g.res);
  for (let j = cj - r; j <= cj + r; j++)
    for (let i = ci - r; i <= ci + r; i++)
      if (i >= 0 && j >= 0 && i < g.nx && j < g.ny && Math.hypot(i - ci, j - cj) * g.res <= radius)
        g.solid[j * g.nx + i] = 1;
  g.clearance = distanceField(g.solid, g.nx, g.ny);
}

/** Cost of driving to every cell from here (Infinity where it can't get to). */
export function reach(g: Grid, robot: RobotSpec, from: Pt) {
  return search(g, robot, from).cost;
}

/**
 * A* over free cells, 8-connected, preferring the middle of corridors; then string-pulled
 * to waypoints in a straight line of sight. Null when the goal can't be reached.
 */
export function plan(g: Grid, robot: RobotSpec, from: Pt, to: Pt): Pt[] | null {
  const [gi, gj] = cellOf(g, to[0], to[1]);
  if (!free(g, robot, gi, gj)) return null;
  const goal = gj * g.nx + gi;
  const { cost, prev } = search(g, robot, from, [gi, gj]);
  if (!Number.isFinite(cost[goal])) return null;
  const cells: number[] = [];
  for (let k = goal; k !== -1; k = at(prev, k)) cells.push(k);
  cells.reverse();
  const centre = (k: number): Pt => [
    g.x0 + ((k % g.nx) + 0.5) * g.res,
    g.y0 + (Math.floor(k / g.nx) + 0.5) * g.res,
  ];
  const path: Pt[] = [from];
  let anchor = from;
  for (let a = 1; a < cells.length; a++) {
    const next = a + 1 < cells.length ? centre(at(cells, a + 1)) : to;
    if (!sight(g, robot, anchor, next)) {
      anchor = centre(at(cells, a));
      path.push(anchor);
    }
  }
  path.push(to);
  return path;
}

function search(g: Grid, robot: RobotSpec, from: Pt, to?: Pt) {
  const [si, sj] = cellOf(g, from[0], from[1]);
  const startFree = free(g, robot, si, sj);
  const n = g.nx * g.ny;
  const cost = new Float64Array(n).fill(Infinity);
  const prev = new Int32Array(n).fill(-1);
  const closed = new Uint8Array(n);
  const s = sj * g.nx + si;
  const goal = to ? to[1] * g.nx + to[0] : -1;
  cost[s] = 0;
  const heap = new MinHeap();
  heap.push(s, 0);
  const want = robot.radius + 0.25;
  while (heap.size) {
    const k = heap.pop();
    if (k === undefined) break;
    if (closed[k]) continue;
    closed[k] = 1;
    if (k === goal) break;
    const i = k % g.nx,
      j = (k - i) / g.nx;
    for (let dj = -1; dj <= 1; dj++)
      for (let di = -1; di <= 1; di++) {
        if (!di && !dj) continue;
        const ni = i + di,
          nj = j + dj;
        // Leaving a start that is too close to something is allowed; entering one is not.
        if (
          !free(g, robot, ni, nj) &&
          !(
            k === s &&
            !startFree &&
            ni >= 0 &&
            nj >= 0 &&
            ni < g.nx &&
            nj < g.ny &&
            !g.solid[nj * g.nx + ni]
          )
        )
          continue;
        const nk = nj * g.nx + ni;
        const step = (di && dj ? Math.SQRT2 : 1) * g.res;
        const tight = Math.max(0, want - (g.clearance[nk] ?? 0));
        const c = at(cost, k) + step * (1 + 4 * tight);
        if (c < (cost[nk] ?? Infinity)) {
          cost[nk] = c;
          prev[nk] = k;
          heap.push(nk, c + (to ? Math.hypot(ni - to[0], nj - to[1]) * g.res : 0));
        }
      }
  }
  return { cost, prev };
}

/** Every cell along the segment is free. */
export function sight(g: Grid, robot: RobotSpec, a: Pt, b: Pt) {
  const steps = Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / (g.res / 2));
  for (let t = 1; t <= steps; t++) {
    const x = a[0] + ((b[0] - a[0]) * t) / steps,
      y = a[1] + ((b[1] - a[1]) * t) / steps;
    const [i, j] = cellOf(g, x, y);
    if (!free(g, robot, i, j)) return false;
  }
  return true;
}

class MinHeap {
  private keys: number[] = [];
  private pri: number[] = [];
  get size() {
    return this.keys.length;
  }
  push(k: number, p: number) {
    this.keys.push(k);
    this.pri.push(p);
    let i = this.keys.length - 1;
    while (i > 0) {
      const up = (i - 1) >> 1;
      if (at(this.pri, up) <= p) break;
      this.swap(i, up);
      i = up;
    }
  }
  pop(): number | undefined {
    const top = this.keys[0];
    const lastK = this.keys.pop();
    const lastP = this.pri.pop();
    if (this.keys.length && lastK !== undefined && lastP !== undefined) {
      this.keys[0] = lastK;
      this.pri[0] = lastP;
      for (let i = 0; ;) {
        const l = 2 * i + 1,
          r = l + 1;
        let m = i;
        if (l < this.keys.length && at(this.pri, l) < at(this.pri, m)) m = l;
        if (r < this.keys.length && at(this.pri, r) < at(this.pri, m)) m = r;
        if (m === i) break;
        this.swap(i, m);
        i = m;
      }
    }
    return top;
  }
  private swap(a: number, b: number) {
    const k = at(this.keys, a),
      p = at(this.pri, a);
    this.keys[a] = at(this.keys, b);
    this.pri[a] = at(this.pri, b);
    this.keys[b] = k;
    this.pri[b] = p;
  }
}
