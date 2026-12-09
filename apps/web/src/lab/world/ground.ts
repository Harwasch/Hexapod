/**
 * The ground: terrain.ts's warped grid, built in time slices so no task blocks a phone for
 * long, then baked with ambient occlusion (concave ground and the shade under oaks) in its
 * vertex colours. It also answers "how high is the rendered surface here", which grass and
 * decals need: at the grid's edge cells are tens of metres wide, and the analytic height can
 * sit a metre off the triangles there.
 */
import {
  BufferAttribute,
  BufferGeometry,
  Color,
  Mesh,
  MeshStandardMaterial,
  type WebGLProgramParametersWithUniforms,
} from "three";
import { clamp, fbm, smooth } from "./noise";
import { groundColor, heightAt, inSwath } from "./terrain";

/** Yields to the event loop whenever the current task has run for `budget` ms. */
export class Slicer {
  private start = performance.now();
  private n = 0;
  constructor(private readonly budget = 10) {}
  /** Call between chunks of work of up to about a millisecond. */
  async step(): Promise<void> {
    if (performance.now() - this.start < this.budget) return;
    await yieldTask();
    this.start = performance.now();
  }
  /** Cheap to call in a hot loop: only every 64th call looks at the clock. */
  async tick(): Promise<void> {
    if ((++this.n & 63) !== 0) return;
    if (performance.now() - this.start < this.budget) return;
    await yieldTask();
    this.start = performance.now();
  }
  async now(): Promise<void> {
    await yieldTask();
    this.start = performance.now();
  }
}

function yieldTask(): Promise<void> {
  const scheduler = (globalThis as { scheduler?: { yield?: () => Promise<void> } }).scheduler;
  if (scheduler?.yield) return scheduler.yield();
  return new Promise((resolve) => {
    const channel = new MessageChannel();
    channel.port1.onmessage = () => resolve();
    channel.port2.postMessage(0);
  });
}

/** terrain.ts's grid: R = 1300, a = 0.1 (kept in step with buildTerrain). */
const R = 1300;
const A = 0.1;
const warp = (u: number) => R * (A * u + (1 - A) * u * u * u);

export interface Oakish {
  x: number;
  z: number;
  /** Canopy radius, metres. */
  radius: number;
}

export class Ground {
  readonly n: number;
  readonly coords: Float64Array;
  readonly heights: Float32Array;
  /** groundColor per vertex, linear. */
  readonly colors: Float32Array;
  readonly ao: Float32Array;
  mesh: Mesh | null = null;

  constructor(readonly segments: number) {
    this.n = segments + 1;
    this.coords = new Float64Array(this.n);
    for (let i = 0; i < this.n; i++) this.coords[i] = warp((i / segments) * 2 - 1);
    this.heights = new Float32Array(this.n * this.n);
    this.colors = new Float32Array(this.n * this.n * 3);
    this.ao = new Float32Array(this.n * this.n).fill(1);
  }

  async fill(slicer: Slicer): Promise<void> {
    const c = new Color();
    const { n, coords } = this;
    for (let j = 0; j < n; j++) {
      const z = coords[j] ?? 0;
      for (let i = 0; i < n; i++) {
        const x = coords[i] ?? 0;
        const k = j * n + i;
        this.heights[k] = heightAt(x, z);
        groundColor(x, z, c);
        this.colors[k * 3] = c.r;
        this.colors[k * 3 + 1] = c.g;
        this.colors[k * 3 + 2] = c.b;
      }
      await slicer.step();
    }
  }

  /** Grid cell containing v along one axis, and the fraction across it. */
  locate(v: number): [number, number] {
    const c = this.coords;
    let lo = 0;
    let hi = this.n - 2;
    if (v <= (c[0] ?? 0)) return [0, 0];
    if (v >= (c[this.n - 1] ?? 0)) return [this.n - 2, 1];
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if ((c[mid] ?? 0) <= v) lo = mid;
      else hi = mid - 1;
    }
    const a = c[lo] ?? 0;
    const b = c[lo + 1] ?? 1;
    return [lo, (v - a) / (b - a)];
  }

  /** Height of the rendered triangles at (x, z). */
  height(x: number, z: number): number {
    const [i, fx] = this.locate(x);
    const [j, fz] = this.locate(z);
    const h = this.heights;
    const n = this.n;
    const a = h[j * n + i] ?? 0;
    const b = h[j * n + i + 1] ?? 0;
    const c = h[(j + 1) * n + i] ?? 0;
    const d = h[(j + 1) * n + i + 1] ?? 0;
    // Quads are split along b-c, as buildTerrain indexes them.
    if (fx + fz <= 1) return a + (b - a) * fx + (c - a) * fz;
    return d + (c - d) * (1 - fx) + (b - d) * (1 - fz);
  }

  /** Ground colour times baked AO, bilinear. */
  color(x: number, z: number, out: Color): Color {
    const [i, fx] = this.locate(x);
    const [j, fz] = this.locate(z);
    const n = this.n;
    const k00 = j * n + i;
    const k10 = k00 + 1;
    const k01 = k00 + n;
    const k11 = k01 + 1;
    const w00 = (1 - fx) * (1 - fz);
    const w10 = fx * (1 - fz);
    const w01 = (1 - fx) * fz;
    const w11 = fx * fz;
    const col = this.colors;
    const ao = this.ao;
    const s00 = w00 * (ao[k00] ?? 1);
    const s10 = w10 * (ao[k10] ?? 1);
    const s01 = w01 * (ao[k01] ?? 1);
    const s11 = w11 * (ao[k11] ?? 1);
    const ch = (o: number) =>
      (col[k00 * 3 + o] ?? 0) * s00 +
      (col[k10 * 3 + o] ?? 0) * s10 +
      (col[k01 * 3 + o] ?? 0) * s01 +
      (col[k11 * 3 + o] ?? 0) * s11;
    return out.setRGB(ch(0), ch(1), ch(2));
  }

  /**
   * Bakes ambient occlusion: concave ground at two scales (6 m and 24 m) and the shade under
   * each oak's canopy.
   */
  async bakeOcclusion(oaks: readonly Oakish[], slicer: Slicer): Promise<void> {
    const { n, coords, heights, ao } = this;
    const at = (i: number, j: number) => heights[clamp(j, 0, n - 1) * n + clamp(i, 0, n - 1)] ?? 0;
    const spacing = (i: number) =>
      Math.max(
        0.05,
        ((coords[Math.min(i + 1, n - 1)] ?? 0) - (coords[Math.max(i - 1, 0)] ?? 0)) / 2,
      );
    for (let j = 0; j < n; j++) {
      const sz = spacing(j);
      for (let i = 0; i < n; i++) {
        const sx = spacing(i);
        const h = at(i, j);
        let occlusion = 0;
        for (const reach of [6, 24]) {
          const di = Math.max(1, Math.round(reach / sx));
          const dj = Math.max(1, Math.round(reach / sz));
          const around = (at(i - di, j) + at(i + di, j) + at(i, j - dj) + at(i, j + dj)) / 4;
          // Metres the surroundings rise above this point, per metre of reach.
          occlusion += clamp(((around - h) / reach) * 2.2, -0.15, 0.4);
        }
        ao[j * n + i] = clamp(1 - occlusion * 0.55, 0.62, 1.06);
      }
      await slicer.step();
    }
    for (const oak of oaks) {
      const reach = oak.radius * 1.35;
      const [i0] = this.locate(oak.x - reach);
      const [i1] = this.locate(oak.x + reach);
      const [j0] = this.locate(oak.z - reach);
      const [j1] = this.locate(oak.z + reach);
      for (let j = j0; j <= j1 + 1; j++) {
        for (let i = i0; i <= i1 + 1; i++) {
          const d = Math.hypot((coords[i] ?? 0) - oak.x, (coords[j] ?? 0) - oak.z) / oak.radius;
          const shade = 1 - 0.62 * (1 - smooth(0.15, 1.3, d));
          const k = j * n + i;
          ao[k] = (ao[k] ?? 1) * shade;
        }
      }
      await slicer.step();
    }
  }

  /**
   * The terrain mesh. `cover(x, z)` is how much grass stands on a point (0..1): the ground
   * under dense grass is darker, the shaded thatch between blades.
   */
  async build(cover: (x: number, z: number) => number, slicer: Slicer): Promise<Mesh> {
    const { n, coords, heights, colors, ao, segments } = this;
    const positions = new Float32Array(n * n * 3);
    const normals = new Float32Array(n * n * 3);
    const vertexColors = new Float32Array(n * n * 3);
    // Normals from central differences over at least 6 m: the swath's calmer ground meets the
    // spurs around it in a crease that per-triangle normals turn into a hard line in raking light.
    const reachIndex = (i: number, sign: number) => {
      const from = coords[i] ?? 0;
      let k = i;
      while (k + sign >= 0 && k + sign < n && Math.abs((coords[k] ?? 0) - from) < 6) k += sign;
      return k;
    };
    const lo = new Int32Array(n);
    const hi = new Int32Array(n);
    for (let i = 0; i < n; i++) {
      lo[i] = reachIndex(i, -1);
      hi[i] = reachIndex(i, 1);
    }
    for (let j = 0; j < n; j++) {
      const z = coords[j] ?? 0;
      for (let i = 0; i < n; i++) {
        const x = coords[i] ?? 0;
        const k = j * n + i;
        positions[k * 3] = x;
        positions[k * 3 + 1] = heights[k] ?? 0;
        positions[k * 3 + 2] = z;
        const i0 = lo[i] ?? i;
        const i1 = hi[i] ?? i;
        const j0 = lo[j] ?? j;
        const j1 = hi[j] ?? j;
        const dx =
          ((heights[j * n + i1] ?? 0) - (heights[j * n + i0] ?? 0)) /
          Math.max((coords[i1] ?? 0) - (coords[i0] ?? 0), 1e-3);
        const dz =
          ((heights[j1 * n + i] ?? 0) - (heights[j0 * n + i] ?? 0)) /
          Math.max((coords[j1] ?? 0) - (coords[j0] ?? 0), 1e-3);
        const inv = 1 / Math.hypot(dx, 1, dz);
        normals[k * 3] = -dx * inv;
        normals[k * 3 + 1] = inv;
        normals[k * 3 + 2] = -dz * inv;
        const under = 1 - 0.38 * cover(x, z);
        const o = (ao[k] ?? 1) * under;
        // Scrub and oak woodland in patches on the hills around: the darker half of every
        // California summer hillside, which keeps it from reading as sand.
        const scrub =
          smooth(0.0, 0.32, fbm(x * 0.007 + 3, z * 0.009 - 7)) *
          (1 - inSwath(x, z, 60)) *
          smooth(90, 200, Math.hypot(x, z));
        const r = (colors[k * 3] ?? 0) * o * 0.84;
        const g = (colors[k * 3 + 1] ?? 0) * o * 0.74;
        const b = (colors[k * 3 + 2] ?? 0) * o * 0.56;
        vertexColors[k * 3] = r + (0.06 - r) * scrub * 0.72;
        vertexColors[k * 3 + 1] = g + (0.062 - g) * scrub * 0.72;
        vertexColors[k * 3 + 2] = b + (0.025 - b) * scrub * 0.72;
      }
      await slicer.step();
    }
    const index = new Uint32Array(segments * segments * 6);
    let p = 0;
    for (let j = 0; j < segments; j++) {
      for (let i = 0; i < segments; i++) {
        const a0 = j * n + i;
        const b0 = a0 + 1;
        const c0 = a0 + n;
        const d0 = c0 + 1;
        index[p++] = a0;
        index[p++] = c0;
        index[p++] = b0;
        index[p++] = b0;
        index[p++] = c0;
        index[p++] = d0;
      }
    }
    await slicer.now();
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(positions, 3));
    geometry.setAttribute("color", new BufferAttribute(vertexColors, 3));
    geometry.setIndex(new BufferAttribute(index, 1));
    geometry.setAttribute("normal", new BufferAttribute(normals, 3));
    await slicer.now();
    const mesh = new Mesh(geometry, terrainMaterial());
    mesh.name = "terrain";
    mesh.receiveShadow = true;
    // Not a caster: at these slopes NdotL already darkens the lee sides, and a self-shadowing
    // grid only adds acne and stair-steps.
    mesh.castShadow = false;
    this.mesh = mesh;
    return mesh;
  }
}

/**
 * Matte PBR ground with world-space detail: two octaves of noise break the vertex colour up
 * into dirt and thatch at every distance, without a texture.
 */
function terrainMaterial(): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    vertexColors: true,
    roughness: 1,
    metalness: 0,
    name: "lab-terrain",
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    shader.fragmentShader = shader.fragmentShader.replace(
      "#include <color_fragment>",
      /* glsl */ `#include <color_fragment>
      #ifdef USE_FOG
      {
        vec3 p = vFogWorld;
        float camDist = distance(p, cameraPosition);
        float fine = labNoise(p * vec3(1.7, 0.0, 1.7)) * 0.6 + labNoise(p * vec3(5.3, 0.0, 5.3)) * 0.4;
        float broad = labNoise(p * vec3(0.11, 0.0, 0.11) + 4.0);
        float fineFade = 1.0 - smoothstep(20.0, 120.0, camDist);
        float mid = labNoise(p * vec3(0.045, 0.0, 0.09) + 9.0);
        float detail = mix(1.0, 0.55 + 0.75 * fine, fineFade) * (0.88 + 0.22 * broad) * (0.92 + 0.14 * mid);
        // Clumps a metre or two across that hold up at aerial range, where the fine detail has
        // faded: without them distant grassland reads as sand.
        float clumps = labNoise(p * vec3(0.55, 0.0, 0.55)) * 0.6 + labNoise(p * vec3(1.3, 0.0, 1.3) + 2.0) * 0.4;
        float clumpFade = smoothstep(15.0, 60.0, camDist) * (1.0 - smoothstep(350.0, 700.0, camDist));
        detail *= mix(1.0, 0.74 + 0.5 * clumps, clumpFade);
        diffuseColor.rgb *= detail;
      }
      #endif`,
    );
  };
  return material;
}
