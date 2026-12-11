import { BufferAttribute, BufferGeometry, Color, Mesh, MeshLambertMaterial, Vector3 } from "three";
import { fbm, smooth } from "./noise";

/** The work: 120 m along the contour by 108 m up the slope, 3.2 acres. Rows run along x. */
export const SWATH = { x0: -60, x1: 60, z0: -54, z1: 54 } as const;
export const SWATH_ACRES = ((SWATH.x1 - SWATH.x0) * (SWATH.z1 - SWATH.z0)) / 4046.86;

/** 0 outside the swath, 1 inside, soft over `margin` metres. */
export function inSwath(x: number, z: number, margin = 18): number {
  const dx = Math.max(SWATH.x0 - x, x - SWATH.x1, 0);
  const dz = Math.max(SWATH.z0 - z, z - SWATH.z1, 0);
  return 1 - smooth(0, margin, Math.hypot(dx, dz));
}

/**
 * 1 over the work, fading out over a wide, noise-warped oval: for anything that must not draw
 * the swath's rectangle on the hillside (seen from the air every straight edge shows).
 */
export function aroundWork(x: number, z: number): number {
  const warp = fbm(x * 0.011 + 7, z * 0.011 - 3) * 0.32;
  return 1 - smooth(0.75, 1.55, Math.hypot(x / 92, (z - 2) / 84) + warp);
}

export type HeightSource = (x: number, z: number) => number;
let source: HeightSource | null = null;

/**
 * Swap the hillside's heights for another source, or null for the procedural hill. Only the
 * film's timeline exporter calls it (tools/film/timeline: the real place's lidar terrain), so
 * the plan, the gait and the camera rig all stand on the ground the film renders.
 */
export function setHeightSource(fn: HeightSource | null): void {
  source = fn;
}

export function heightAt(x: number, z: number): number {
  return source ? source(x, z) : proceduralHeight(x, z);
}

/**
 * A south-facing California slope: valley floor in front (+z), the hill rising to a ridge at
 * about z = -95, and farther ridges fading into haze behind and to both sides.
 */
export function proceduralHeight(x: number, z: number): number {
  // Calmer ground over the swath, eased in over 90 m: over 18 m the spurs met it in a 15° crease
  // that raking light drew as a hard line, and the swath read as a table. Inside it nothing
  // changes.
  const calm = 1 - 0.8 * inSwath(x, z, 90);
  const slope = 36 * smooth(80, -95, z);
  const far =
    120 * smooth(-160, -520, z) + 80 * smooth(200, 560, Math.abs(x)) + 26 * smooth(150, 420, z);
  const spurs =
    Math.sin(x * 0.026 + 0.6 + fbm(z * 0.004, 3.1) * 2.4) * 6 * smooth(95, 20, z) * calm;
  const big = fbm(x * 0.005, z * 0.005) * 18 * (0.35 + 0.65 * smooth(-40, -220, z)) * calm;
  const mid = fbm(x * 0.022 + 4, z * 0.022) * 2.4;
  return slope + far + spurs + big + mid;
}

/** Concave ground (gullies, the creek) holds water: greener grass and the oaks. */
export function wetness(x: number, z: number): number {
  const gully = -Math.sin(x * 0.026 + 0.6 + fbm(z * 0.004, 3.1) * 2.4) * smooth(95, 20, z);
  const creek = 1 - smooth(4, 26, Math.abs(z - 92 - Math.sin(x * 0.02) * 10));
  // Faded out around the work over a wide oval: a gully runs along the swath's west edge, and
  // a fade that followed the rectangle drew the swath's outline in olive.
  return Math.max(0, gully * 0.9, creek) * (1 - aroundWork(x, z));
}

const v = new Vector3();
export function normalAt(x: number, z: number, out = v): Vector3 {
  const e = 0.6;
  return out
    .set(heightAt(x - e, z) - heightAt(x + e, z), 2 * e, heightAt(x, z - e) - heightAt(x, z + e))
    .normalize();
}

const gold = new Color("#d3ae5e");
const straw = new Color("#ecd394");
const ochre = new Color("#b4863b");
const olive = new Color("#7f8143");
const haze = new Color("#c9b98f");
const pale = new Color("#e6d7ac");
const bronze = new Color("#a07a42");
const sage = new Color("#a6a37e");
const tmp = new Color();

export function groundColor(x: number, z: number, out: Color): Color {
  const patch = fbm(x * 0.018, z * 0.018 + 40);
  const fine = fbm(x * 0.09 + 11, z * 0.09);
  out.copy(gold).lerp(straw, smooth(-0.1, 0.55, patch + fine * 0.35));
  out.lerp(ochre, smooth(0.15, 0.7, -patch + fine * 0.2) * 0.7);
  out.lerp(olive, smooth(0.25, 0.9, wetness(x, z)) * 0.8);
  // A dry field is never one colour: bleached straw where it cured first, bronze where it is
  // thicker, and some grey-green (late filaree, clover) in broad drifts, tens of metres across.
  const drift = fbm(x * 0.03 + 21, z * 0.034 - 8);
  const broad = fbm(x * 0.009 - 5, z * 0.011 + 17);
  out.lerp(pale, smooth(0.12, 0.5, drift + broad * 0.3) * 0.5);
  out.lerp(bronze, smooth(0.18, 0.55, -drift + broad * 0.25) * 0.42);
  out.lerp(sage, smooth(0.22, 0.6, broad - drift * 0.4) * 0.4);
  const distance = Math.hypot(x, z * 1.2);
  return out.lerp(tmp.copy(haze), smooth(260, 900, distance) * 0.5);
}

/**
 * One grid, dense where the work happens and coarse toward the horizon: a cubic warp gives
 * about 0.7 m cells over the swath and tens of metres at the edge, so 1 mesh covers 2.6 km.
 */
export function buildTerrain(segments: number): Mesh {
  const R = 1300;
  const a = 0.1;
  const warp = (u: number) => R * (a * u + (1 - a) * u * u * u);
  const n = segments + 1;
  const positions = new Float32Array(n * n * 3);
  const colors = new Float32Array(n * n * 3);
  const c = new Color();
  for (let j = 0; j < n; j++) {
    const z = warp((j / segments) * 2 - 1);
    for (let i = 0; i < n; i++) {
      const x = warp((i / segments) * 2 - 1);
      const k = (j * n + i) * 3;
      positions[k] = x;
      positions[k + 1] = heightAt(x, z);
      positions[k + 2] = z;
      groundColor(x, z, c);
      colors[k] = c.r;
      colors[k + 1] = c.g;
      colors[k + 2] = c.b;
    }
  }
  const index = new Uint32Array(segments * segments * 6);
  let p = 0;
  for (let j = 0; j < segments; j++) {
    for (let i = 0; i < segments; i++) {
      const a0 = j * n + i;
      const b0 = a0 + 1;
      const c0 = a0 + n;
      const d0 = c0 + 1;
      index.set([a0, c0, b0, b0, c0, d0], p);
      p += 6;
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(positions, 3));
  geometry.setAttribute("color", new BufferAttribute(colors, 3));
  geometry.setIndex(new BufferAttribute(index, 1));
  geometry.computeVertexNormals();
  const mesh = new Mesh(geometry, new MeshLambertMaterial({ vertexColors: true }));
  mesh.receiveShadow = true;
  mesh.name = "terrain";
  return mesh;
}
