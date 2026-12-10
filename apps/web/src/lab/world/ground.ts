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
import { carpetElevation, carpetUniform } from "./grassShared";
import { clamp, fbm, smooth } from "./noise";
import { aroundWork, groundColor, heightAt } from "./terrain";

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
    return this.heightIn(i, fx, j, fz);
  }

  /** Height inside grid cell (i, j) at fractions (fx, fz), from locate(): for sampling many points. */
  heightIn(i: number, fx: number, j: number, fz: number): number {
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
    const coverAttr = new Float32Array(n * n);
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
        // Grass cover darkens the ground in the shader, near the camera only: from the air the
        // swath must not show as a shape.
        coverAttr[k] = cover(x, z);
        const o = ao[k] ?? 1;
        // Scrub and oak woodland in patches on the hills around: the darker half of every
        // California summer hillside, which keeps it from reading as sand.
        const scrub =
          smooth(0.0, 0.32, fbm(x * 0.007 + 3, z * 0.009 - 7)) *
          (1 - aroundWork(x * 0.8, z * 0.8)) *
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
    geometry.setAttribute("aCover", new BufferAttribute(coverAttr, 1));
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
 * Relief that the grid is too coarse to carry, in the shading only: erosion gullies running down
 * the fall line (sharp V creases between broad spurs), cattle trails along the contours, and
 * the colour of both (shade and green in the gullies, bare dust on the trails). Faded in with
 * distance: up close the grass owns the ground. Needs the fog chunk's vFogWorld.
 */
const RELIEF_GLSL = /* glsl */ `
varying float vLabCover;
uniform vec4 uLabCarpet;
uniform vec2 uLabCarpetElev;
float labCrease(vec2 q, vec2 k, float seed) {
  float w = labNoise(vec3(q * k, seed)) * 0.65 + labNoise(vec3(q * k * 2.6, seed + 3.1)) * 0.35;
  return abs(2.0 * w - 1.0);
}
/** The terrain's world normal (from the view-space one) and the relief there. */
float labRelief(vec3 p, vec3 wn, out float steep) {
  vec2 q = p.xz;
  // Gullies run down the fall line: along z on slopes that face z, along x on those facing x.
  float az = wn.z * wn.z;
  float ax = wn.x * wn.x;
  float along = az / (az + ax + 1e-4);
  float hz = labCrease(q, vec2(0.034, 0.008), 1.3);
  float hx = labCrease(q, vec2(0.008, 0.034), 5.7);
  // Some slopes are deeply cut, some barely; the work's own slope stays calm.
  float work = 1.0 - smoothstep(0.75, 1.6, length(vec2(p.x / 92.0, (p.z - 2.0) / 84.0)));
  float cut = smoothstep(0.25, 0.75, labNoise(vec3(q * 0.006, 9.1)));
  steep = smoothstep(0.06, 0.32, length(wn.xz)) * (0.25 + 0.75 * cut) * (1.0 - 0.75 * work);
  return mix(hx, hz, along);
}
vec3 labBump(vec3 surfPos, vec3 surfNorm, float h, float faceDir) {
  vec3 sx = dFdx(surfPos);
  vec3 sy = dFdy(surfPos);
  vec3 r1 = cross(sy, surfNorm);
  vec3 r2 = cross(surfNorm, sx);
  float det = dot(sx, r1) * faceDir;
  vec2 dh = vec2(dFdx(h), dFdy(h));
  vec3 grad = sign(det) * (dh.x * r1 + dh.y * r2);
  return normalize(abs(det) * surfNorm - grad);
}
`;

/**
 * Matte PBR ground with world-space detail: two octaves of noise break the vertex colour up
 * into dirt and thatch at every distance, without a texture.
 */
function terrainMaterial(): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    vertexColors: true,
    roughness: 1,
    metalness: 0,
    // The sky's blue fills shaded slopes: less of it keeps backlit hills warm and in contrast.
    envMapIntensity: 0.72,
    name: "lab-terrain",
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    shader.uniforms.uLabCarpet = carpetUniform;
    shader.uniforms.uLabCarpetElev = carpetElevation;
    shader.vertexShader = shader.vertexShader
      .replace(
        "#include <common>",
        `#include <common>
        attribute float aCover;
        varying float vLabCover;`,
      )
      .replace("#include <begin_vertex>", `#include <begin_vertex>\n vLabCover = aCover;`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <fog_pars_fragment>", `#include <fog_pars_fragment>\n${RELIEF_GLSL}`)
      .replace(
        "#include <normal_fragment_maps>",
        /* glsl */ `#include <normal_fragment_maps>
      #ifdef USE_FOG
      {
        vec3 wn = normalize((vec4(normal, 0.0) * viewMatrix).xyz);
        float far = smoothstep(110.0, 380.0, distance(vFogWorld, cameraPosition));
        float steep;
        float crease = labRelief(vFogWorld, wn, steep);
        // Metres of relief: sharp-bottomed gullies a few metres deep between rounded spurs.
        // Grazing views turn derivative bumps into ripples: ease off toward the silhouette.
        float facing = smoothstep(0.08, 0.4, abs(dot(normalize(vViewPosition), normal)));
        float h = (pow(crease, 0.7) - 0.6) * 1.7 * steep * far * facing;
        normal = labBump(-vViewPosition, normal, h, faceDirection);
      }
      #endif`,
      )
      .replace(
        "#include <emissivemap_fragment>",
        /* glsl */ `#include <emissivemap_fragment>
      #ifdef USE_FOG
      {
        // Into a low sun the standing grass glows (grass.ts, grassCards.ts) and what shows
        // between it is more of the same grass, lit through: without this the ground between
        // the far cards went dark against them as combing.
        vec3 labView = normalize(vFogWorld - cameraPosition);
        float labBack = pow(max(dot(labView, LAB_SUN_DIR), 0.0), 4.0);
        totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * labBack * 0.75 * vLabCover;
      }
      #endif`,
      )
      .replace(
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
        // The litter under standing grass: pale straw like the blades, where the grass is
        // drawn (near the camera), so wherever the tufts thin out the ground has their tone.
        float labNear = 1.0 - smoothstep(30.0, 90.0, camDist);
        diffuseColor.rgb *= mix(vec3(1.0), vec3(1.1, 1.05, 0.94), vLabCover * labNear);
        // Where the far grass cards stand (low views, grass.ts), what shows between them is the
        // shade down inside the grass, not bare ground; from above it is the ground as before.
        float labElev = (cameraPosition.y - p.y) / max(camDist, 1e-3);
        float labCarpet = vLabCover * (1.0 - smoothstep(uLabCarpetElev.x, uLabCarpetElev.y, labElev))
          * smoothstep(uLabCarpet.x, uLabCarpet.y, camDist)
          * (1.0 - smoothstep(uLabCarpet.z, uLabCarpet.w, camDist)) * step(0.5, uLabCarpet.w);
        diffuseColor.rgb *= mix(vec3(1.0), vec3(0.83, 0.79, 0.72), labCarpet);
        // Up close, the thatch between the blades: fallen straw in three directions, a few
        // centimetres long, faded out before it is smaller than a couple of pixels.
        float labFw = length(fwidth(p.xz));
        float labThatch = (1.0 - smoothstep(0.006, 0.022, labFw)) * vLabCover;
        if (labThatch > 0.0) {
          vec2 q = p.xz;
          float s1 = labNoise(vec3(q.x * 9.0 + q.y * 3.0, q.y * 55.0 - q.x * 18.0, 1.3));
          float s2 = labNoise(vec3(q.x * 50.0 + q.y * 20.0, q.y * 9.0 - q.x * 4.0, 7.1));
          float s3 = labNoise(vec3((q.x - q.y) * 40.0, (q.x + q.y) * 7.0, 3.7));
          float straw = smoothstep(0.55, 0.85, max(max(s1, s2), s3));
          float gaps = smoothstep(0.35, 0.05, min(min(s1, s2), s3));
          diffuseColor.rgb *= mix(1.0, 0.82 + 0.34 * straw - 0.2 * gaps, labThatch);
        }
        // Relief colour: darker, greener gullies and paler spurs; trails along the contours.
        vec3 wn = normalize((vec4(vNormal, 0.0) * viewMatrix).xyz);
        float far = smoothstep(90.0, 320.0, camDist);
        float steep;
        float crease = labRelief(p, wn, steep);
        float gully = 1.0 - smoothstep(0.0, 0.28, crease);
        diffuseColor.rgb *= mix(vec3(1.0), vec3(0.62, 0.66, 0.52), gully * steep * far);
        diffuseColor.rgb *= 1.0 + 0.1 * smoothstep(0.5, 0.95, crease) * steep * far;
        float ty = p.y * 0.62 + labNoise(p * vec3(0.04, 0.0, 0.04)) * 2.2;
        float tw = fwidth(ty);
        float td = min(fract(ty), 1.0 - fract(ty));
        float trail = (1.0 - smoothstep(0.03, 0.03 + tw * 1.5, td)) * (1.0 - smoothstep(0.06, 0.16, tw));
        trail *= smoothstep(0.45, 0.7, labNoise(p * vec3(0.06, 0.0, 0.06) + 2.0)) * steep;
        diffuseColor.rgb *= 1.0 - trail * smoothstep(40.0, 120.0, camDist) * 0.16;
      }
      #endif`,
      );
  };
  return material;
}
