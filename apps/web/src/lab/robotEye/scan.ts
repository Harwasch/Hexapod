/**
 * The scan the rover builds as it drives: a point cloud of the corridor around row 0 (ground,
 * grass tops, broom, the oaks at the edge), each point born when the mast camera's view first
 * sweeps over it. Fresh points flash bright and settle to their colour; a pulled plant's points
 * shrink away as its pin lights. One draw call; the clock is a uniform, so nothing is uploaded
 * per frame.
 */
import {
  BufferAttribute,
  BufferGeometry,
  Color,
  Points,
  ShaderMaterial,
  Vector2,
  Vector3,
  type Camera,
} from "three";
import { SUN_DIR } from "../world/atmosphere";
import type { Tier } from "../world/contracts";
import { clamp, random, smooth } from "../world/noise";
import type { OakSite } from "../world/oaks";
import { type Plan, rowZ } from "../world/plan";
import { BROOM_HEIGHT } from "../world/broom";
import { grassDensity } from "../world/grass";
import { groundColor, normalAt } from "../world/terrain";

/** How far ahead of the rover the camera resolves the ground, and how the front sweeps back. */
const REACH = 9.5;
const SWEEP = 0.55;
/** The corridor, metres either side of row 0's line (uphill is -z). */
const UP = 9;
const DOWN = 7;
/** Contour interval of the scan's ground, metres. */
const CONTOUR = 0.5;

interface Counts {
  /** Ground scan-line spacing along the row (dx) and across it (dz), metres. */
  lines: { dx: number; dz: number };
  grass: number;
  broom: number;
  oak: number;
}
const COUNTS: Record<Tier, Counts> = {
  high: { lines: { dx: 0.25, dz: 0.04 }, grass: 40_000, broom: 520, oak: 2600 },
  mid: { lines: { dx: 0.34, dz: 0.05 }, grass: 24_000, broom: 320, oak: 1600 },
  low: { lines: { dx: 0.5, dz: 0.08 }, grass: 10_000, broom: 160, oak: 800 },
};

export interface Scan {
  points: Points;
  /** Sim time (points born by then are shown) and the drawing buffer's scale. */
  update(t: number): void;
}

const vertex = /* glsl */ `
  attribute vec3 aInfo; // born, gone, size (m)
  uniform float uT;
  uniform float uScale;
  uniform vec3 uBg;
  varying vec3 vColor;
  void main() {
    float age = uT - aInfo.x;
    float gone = uT - aInfo.y;
    if (age < 0.0 || gone > 0.5) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      gl_PointSize = 0.0;
      return;
    }
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    float dist = max(-mv.z, 0.1);
    float fresh = exp(-age * 1.3);
    // Gone when pulled, and thinned right at the lens so nothing looms.
    float shrink = (1.0 - smoothstep(0.0, 0.5, gone)) * smoothstep(4.0, 10.0, dist);
    gl_PointSize = clamp(aInfo.z * uScale / dist * (1.0 + fresh * 1.6), 1.0, 6.0) * shrink;
    vec3 c = mix(color, vec3(1.0, 0.95, 0.84) * 1.5, fresh * 0.8);
    vColor = mix(c, uBg, smoothstep(26.0, 95.0, dist) * 0.85);
    gl_Position = projectionMatrix * mv;
  }
`;

const fragment = /* glsl */ `
  varying vec3 vColor;
  void main() {
    vec2 p = gl_PointCoord * 2.0 - 1.0;
    if (dot(p, p) > 1.0) discard;
    gl_FragColor = vec4(vColor, 1.0);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
  }
`;

/** Sim time at which the rover first reaches x on row 0, from a table (monotonic in row 0). */
function reachTable(plan: Plan, loop: number, roverX: (t: number) => number) {
  const step = 0.1;
  const n = Math.ceil(loop / step) + 1;
  const xs = new Float32Array(n);
  for (let i = 0; i < n; i++) xs[i] = roverX(i * step);
  return (x: number) => {
    if (x <= (xs[0] ?? 0)) return 0;
    if (x > (xs[n - 1] ?? 0)) return Infinity;
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if ((xs[mid] ?? 0) >= x) hi = mid;
      else lo = mid + 1;
    }
    return lo * step;
  };
}

export async function buildScan(opts: {
  tier: Tier;
  plan: Plan;
  loop: number;
  roverX: (t: number) => number;
  oaks: readonly OakSite[];
  ground: (x: number, z: number) => number;
  background: Color;
  yieldNow: () => Promise<void>;
}): Promise<Scan> {
  const { tier, plan, loop, oaks, ground } = opts;
  const counts = COUNTS[tier];
  const row = rowZ(0);
  const reachAt = reachTable(plan, loop, opts.roverX);
  const x0 = opts.roverX(0) - 14;
  const x1 = opts.roverX(loop) + 6;
  const bornAt = (x: number, z: number) => reachAt(x - REACH + SWEEP * Math.abs(z - row));

  const broomTargets = plan.targets
    .map((target, i) => ({ target, i }))
    .filter(({ target }) => target.z > row - UP && target.z < row + DOWN)
    .filter(({ target }) => target.x > x0 && target.x < x1);
  const oakSites = oaks.filter(
    // Uphill of the trail only: downhill oaks would stand between the orbit and the scan.
    (o) => o.x > x0 - 4 && o.x < x1 + 4 && o.z > row - UP - 14 && o.z < row + 1,
  );
  const lines = Math.ceil((x1 - x0) / counts.lines.dx) * Math.ceil((UP + DOWN) / counts.lines.dz);
  const total =
    lines + counts.grass + broomTargets.length * counts.broom + oakSites.length * counts.oak;

  const positions = new Float32Array(total * 3);
  const colors = new Uint8Array(total * 3);
  const info = new Float32Array(total * 3);
  let n = 0;
  const c = new Color();
  const push = (x: number, y: number, z: number, born: number, gone: number, size: number) => {
    positions[n * 3] = x;
    positions[n * 3 + 1] = y;
    positions[n * 3 + 2] = z;
    colors[n * 3] = clamp(c.r) * 255;
    colors[n * 3 + 1] = clamp(c.g) * 255;
    colors[n * 3 + 2] = clamp(c.b) * 255;
    info[n * 3] = born;
    info[n * 3 + 1] = gone;
    info[n * 3 + 2] = size;
    n++;
  };
  const next = random(77);

  // Ground: scan lines across the corridor, shaded by the morning sun so the relief reads.
  const soil = new Color(0.16, 0.11, 0.06);
  const contour = new Color(1.1, 1.0, 0.86);
  const normal = new Vector3();
  const { dx, dz } = counts.lines;
  for (let x = x0; x < x1; x += dx) {
    for (let z = row - UP; z < row + DOWN; z += dz) {
      const px = x + (next() - 0.5) * dx * 0.08;
      const pz = z + (next() - 0.5) * dz * 0.5;
      groundColor(px, pz, c);
      normalAt(px, pz, normal);
      const lit = 0.35 + 1.6 * Math.max(0, normal.dot(SUN_DIR)) ** 1.5;
      c.lerp(soil, 0.15).multiplyScalar(lit * (0.9 + next() * 0.25));
      const y = ground(px, pz);
      // Survey contours every half metre of height: the slope drawn in the scan itself.
      const f = y / CONTOUR - Math.floor(y / CONTOUR);
      const onLine = Math.min(f, 1 - f) < 0.07;
      if (onLine) c.lerp(contour, 0.65);
      push(px, y + 0.02, pz, bornAt(px, pz), Infinity, onLine ? 0.036 : 0.028);
    }
    await opts.yieldNow();
  }

  // Grass: tufts where the grass stands, a few seed heads each, straw to gold.
  const straw = new Color(0.95, 0.78, 0.42);
  const gold = new Color(0.78, 0.55, 0.2);
  let guard = 0;
  for (let k = 0; k < counts.grass && guard < counts.grass * 4; guard++) {
    const x = x0 + next() * (x1 - x0);
    const z = row - UP + next() * (UP + DOWN);
    const d = grassDensity(x, z);
    if (next() > 0.1 + d) continue;
    const y0 = ground(x, z);
    const born = bornAt(x, z);
    const heads = 4 + Math.floor(next() * 4);
    for (let j = 0; j < heads && k < counts.grass; j++, k++) {
      const a = next() * Math.PI * 2;
      const r = 0.03 + next() * 0.12;
      c.copy(gold)
        .lerp(straw, next())
        .multiplyScalar(0.6 + next() * 0.4);
      // Grazed grass: a low mat to 0.2 m, stalks to 0.4 m (world/grass.ts).
      const h = (0.1 + next() * 0.3) * (0.55 + 0.45 * d);
      push(x + Math.cos(a) * r, y0 + h, z + Math.sin(a) * r, born, Infinity, 0.03);
    }
    if ((k & 1023) < 8) await opts.yieldNow();
  }

  // Broom: a sheaf of green stems, flowering yellow along the top; gone when pulled.
  const leaf = new Color(0.2, 0.42, 0.12);
  const bloom = new Color(1.0, 0.82, 0.12);
  for (const { target } of broomTargets) {
    const H = BROOM_HEIGHT * target.scale;
    const born = bornAt(target.x, target.z);
    const y0 = ground(target.x, target.z);
    // Stems fan out from one crown, curving outward; points run along them.
    const stems = 16;
    for (let k = 0; k < counts.broom; k++) {
      const stem = k % stems;
      const a = target.turn + stem * 2.399 + (next() - 0.5) * 0.12;
      const lean = (0.18 + ((stem * 7) % stems) / stems) * 0.42;
      const u = Math.sqrt(next());
      const reach = 0.9 + ((stem * 5) % stems) / stems / 5;
      const h = u * H * reach * (1 - 0.18 * lean);
      const rr = (0.03 + H * lean * u ** 1.4) * (0.92 + next() * 0.16);
      const flower = u > 0.4 && next() < 0.5 * smooth(0.4, 0.85, u);
      if (flower) c.copy(bloom).multiplyScalar(0.85 + next() * 0.3);
      else c.copy(leaf).multiplyScalar(0.7 + next() * 0.6);
      push(
        target.x + Math.cos(a) * rr,
        y0 + h,
        target.z + Math.sin(a) * rr,
        born,
        target.pulledAt,
        flower ? 0.05 : 0.036,
      );
    }
    await opts.yieldNow();
  }

  // Oaks at the edge: a canopy shell over a trunk, dark olive.
  const canopy = new Color(0.17, 0.24, 0.1);
  const bark = new Color(0.2, 0.15, 0.1);
  for (const oak of oakSites) {
    const R = oak.radius;
    const cy = oak.y + R * 0.95;
    const born = bornAt(oak.x, clamp(oak.z, row - UP, row + DOWN));
    for (let k = 0; k < counts.oak; k++) {
      if (k < counts.oak * 0.06) {
        c.copy(bark);
        push(
          oak.x + (next() - 0.5) * 0.4,
          oak.y + next() * R * 0.6,
          oak.z + (next() - 0.5) * 0.4,
          born,
          Infinity,
          0.06,
        );
        continue;
      }
      const a = next() * Math.PI * 2;
      const v = next() * 2 - 1;
      const s = Math.sqrt(1 - v * v);
      const depth = 0.8 + next() * 0.2;
      c.copy(canopy).multiplyScalar(0.7 + next() * 0.7 + Math.max(0, v) * 0.4);
      push(
        oak.x + Math.cos(a) * s * R * depth,
        cy + v * R * 0.62 * depth,
        oak.z + Math.sin(a) * s * R * depth,
        born,
        Infinity,
        0.065,
      );
    }
    await opts.yieldNow();
  }

  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(positions.subarray(0, n * 3), 3));
  geometry.setAttribute("color", new BufferAttribute(colors.subarray(0, n * 3), 3, true));
  geometry.setAttribute("aInfo", new BufferAttribute(info.subarray(0, n * 3), 3));
  geometry.computeBoundingSphere();

  const uniforms = {
    uT: { value: 0 },
    uScale: { value: 500 },
    uBg: { value: opts.background },
  };
  const material = new ShaderMaterial({
    uniforms,
    vertexShader: vertex,
    fragmentShader: fragment,
    vertexColors: true,
  });
  const points = new Points(geometry, material);
  points.name = "scan";
  points.frustumCulled = false;
  const size = new Vector2();
  points.onBeforeRender = (renderer, _scene, camera: Camera) => {
    renderer.getDrawingBufferSize(size);
    uniforms.uScale.value = size.y * 0.5 * (camera.projectionMatrix.elements[5] ?? 1);
  };

  return {
    points,
    update(t) {
      uniforms.uT.value = t;
    },
  };
}
