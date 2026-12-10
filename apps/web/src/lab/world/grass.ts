/**
 * Golden summer grass, grazed short: California annual grass 0.25 to 0.45 m tall, instanced
 * tufts of tapered, curved blades.
 *
 * The field is the same everywhere. What changes is how much of it is drawn, and that depends
 * only on the distance from the camera, smoothly: every tuft has a rank, and at distance d the
 * tufts ranked below k(d) = (d0 / d)^2 stand, each growing in from its root over a short band
 * of distance, widened as they thin so the cover reads the same; far off k eases to nothing and
 * the ground, which has their colour by then, carries the field.
 *
 * The tufts follow the camera on the GPU: a few nested grids, each twice as coarse and twice
 * as wide as the one inside it, anchored to the world (a tuft is a hash of its world cell, so
 * it never moves as the camera does). Level L holds the ranks k passes between 4^-(L+1) and
 * 4^-L, and reaches beyond the distance where k drops under its lowest rank, so no grid edge
 * is ever drawn. Heights and the ground's colour come from textures baked from the terrain.
 */
import {
  BufferAttribute,
  BufferGeometry,
  ClampToEdgeWrapping,
  Color,
  DataTexture,
  DoubleSide,
  FloatType,
  InstancedBufferGeometry,
  LinearFilter,
  Mesh,
  MeshStandardMaterial,
  NearestFilter,
  RedFormat,
  RGBAFormat,
  Sphere,
  UnsignedByteType,
  Vector3,
  type Object3D,
  type WebGLProgramParametersWithUniforms,
} from "three";
import type { Tier } from "./contracts";
import { type Ground, type Slicer } from "./ground";
import { clamp, random, smooth } from "./noise";
import { labPixel, matteFoliage, trackPixel } from "./kit";
import { wind, WIND_GLSL } from "./wind";
import { LAB_GLSL } from "./atmosphere";
import { buildGrassCards } from "./grassCards";
import {
  AREA,
  densityUniform,
  eyeUniform,
  GRID_GLSL,
  HEIGHT_RES,
  LIGHT_GLSL,
  TINT_RES,
} from "./grassShared";

/**
 * Per tier: full-density radius d0 (m), tufts per m² inside it, blades per tuft, segments per
 * blade, blade width, the camera distances over which the field eases out, and the most a
 * thinned tuft is widened.
 */
interface Counts {
  d0: number;
  rho: number;
  blades: number;
  segments: number;
  blade: number;
  fade: [number, number];
  widen: number;
}
const COUNTS: Record<Tier, Counts> = {
  high: { d0: 9, rho: 22, blades: 10, segments: 3, blade: 1.1, fade: [28, 66], widen: 3.2 },
  // Phones: more, finer blades on two segments (same triangles as 8 blades on three), so close
  // grass reads as blades, not ribbons.
  mid: { d0: 7.5, rho: 16, blades: 10, segments: 2, blade: 0.95, fade: [24, 58], widen: 2.8 },
  low: { d0: 6, rho: 9, blades: 7, segments: 2, blade: 1.6, fade: [20, 48], widen: 3.2 },
};

/** Fraction of the full density drawn at camera distance d (the shader's k(d)). */
export function keepAt(tier: Tier, d: number): number {
  const { d0, fade } = COUNTS[tier];
  return Math.min(1, (d0 / Math.max(d, 1e-3)) ** 2) * (1 - smooth(fade[0], fade[1], d));
}

/**
 * Each grid is drawn as sub x sub blocks, so the camera culls the ones out of view: 4 x 4 for
 * the two inner grids (most of the tufts), 2 x 2 for the coarse outer ones (fewer draw calls).
 */
export const GRASS_SUB = 4;

/** One nested grid: spacing (m), cells per side, the ranks it holds, blocks per side. */
export interface GrassLevel {
  spacing: number;
  n: number;
  rank: [number, number];
  sub: number;
}

/**
 * The nested grids for a tier. Level L's half-width covers the distance where k falls under its
 * lowest rank, plus a cell for the snap, so its edge is never drawn; the last level holds the
 * ranks down to 0 and reaches the end of the fade.
 */
export function grassLevels(tier: Tier): GrassLevel[] {
  const { d0, rho, fade } = COUNTS[tier];
  // Levels of density rho0, rho0/4, rho0/16, ... sum to rho at full density.
  const s0 = 1 / Math.sqrt(rho * 0.75);
  const levels: GrassLevel[] = [];
  for (let L = 0; ; L++) {
    const lo = 4 ** -(L + 1);
    const hi = 4 ** -L;
    // Where k first drops under lo (k = (d0/d)^2 before the fade).
    const reach = d0 * 2 ** (L + 1);
    const last = reach >= fade[1];
    // The last level's tufts are a little denser: they hold all the ranks under hi.
    const spacing = s0 * 2 ** L * (last ? Math.sqrt(0.75) : 1);
    const half = Math.min(reach, fade[1]) + spacing + 1;
    const sub = L < 2 ? GRASS_SUB : 2;
    const n = Math.ceil((2 * half) / spacing / sub) * sub;
    levels.push({ spacing, n, rank: [last ? 0 : lo, hi], sub });
    if (last) return levels;
  }
}

/** How much grass stands at a point, 0..1: the grassland is uniform. */
export function grassDensity(x: number, z: number): number {
  const half = AREA.size / 2;
  const u = Math.max(Math.abs(x - (AREA.x0 + half)), Math.abs(z - (AREA.z0 + half)));
  return 1 - smooth(half - 40, half - 10, u);
}

/** Cover for darkening the ground under grass, 0..1 (uniform, like the grass). */
export const grassCover = (x: number, z: number) => clamp(grassDensity(x, z));

/** Tufts drawn per frame (instances, all levels) for a tier. */
export const grassCount = (tier: Tier) => grassLevels(tier).reduce((sum, l) => sum + l.n * l.n, 0);

/** Triangles in one tuft for a tier. */
export const grassTuftTriangles = (tier: Tier) =>
  COUNTS[tier].blades * (2 * COUNTS[tier].segments - 1);

/**
 * One tuft at scale 1: a low mat of short grazed blades, 0.1 to 0.22 m, under taller stalks
 * to 0.4 m, curving outward from an 8 cm clump.
 * aSide carries each edge vertex's half-width offset, so the shader can widen far blades to a
 * pixel (thinner, they shimmer).
 */
function tuftGeometry(blades: number, segments: number, bladeWidth: number): BufferGeometry {
  const next = random(5);
  const perBlade = segments * 2 + 1;
  const positions = new Float32Array(blades * perBlade * 3);
  const normals = new Float32Array(blades * perBlade * 3);
  const sides = new Float32Array(blades * perBlade * 3);
  const heights = new Float32Array(blades * perBlade);
  const index: number[] = [];
  const out = new Vector3();
  const side = new Vector3();
  const normal = new Vector3();
  let v = 0;
  for (let b = 0; b < blades; b++) {
    const yaw = (b / blades) * Math.PI * 2 + next() * 0.9;
    const dir = new Vector3(Math.cos(yaw), 0, Math.sin(yaw));
    const r = 0.01 + next() * 0.07;
    const base = dir.clone().multiplyScalar(r);
    // Grazed: most blades are short and splayed, a third stand taller.
    const tall = b % 3 === 0;
    const height = tall ? 0.26 + next() * 0.14 : 0.1 + next() * 0.12;
    const lean = (tall ? 0.08 : 0.3) + next() * 0.42 + r * 2;
    const curl = 0.12 + next() * 0.4;
    const width = (0.006 + next() * 0.006) * bladeWidth;
    side.set(-dir.z, 0, dir.x);
    const first = v;
    for (let s = 0; s <= segments; s++) {
      const t = s / segments;
      const tip = s === segments;
      const reach = height * (Math.sin(lean) * t + curl * t * t);
      const rise = height * Math.cos(lean) * t * (1 - 0.18 * curl * t);
      out.copy(base).addScaledVector(dir, reach);
      out.y = rise;
      // Faces outward and up: rounded, so a tuft shades like a soft clump, not cards.
      const tilt = Math.sin(lean) + 2 * curl * t;
      normal
        .copy(dir)
        .multiplyScalar(0.55)
        .add(new Vector3(0, 1 + tilt * 0.3, 0))
        .normalize();
      const w = tip ? 0 : width * (1 - t) ** 0.7;
      for (const sign of tip ? [0] : [-1, 1]) {
        positions[v * 3] = out.x + side.x * w * sign;
        positions[v * 3 + 1] = out.y;
        positions[v * 3 + 2] = out.z + side.z * w * sign;
        normals[v * 3] = normal.x;
        normals[v * 3 + 1] = normal.y;
        normals[v * 3 + 2] = normal.z;
        // The edge's direction and half-width, for the pixel floor.
        const sw = tip ? 0 : Math.max(w, width * 0.35);
        sides[v * 3] = side.x * sw * sign;
        sides[v * 3 + 1] = 0;
        sides[v * 3 + 2] = side.z * sw * sign;
        heights[v] = t;
        v++;
      }
    }
    for (let s = 0; s < segments; s++) {
      const a = first + s * 2;
      if (s === segments - 1) index.push(a, a + 1, a + 2);
      else index.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(positions, 3));
  geometry.setAttribute("normal", new BufferAttribute(normals, 3));
  geometry.setAttribute("aSide", new BufferAttribute(sides, 3));
  geometry.setAttribute("aH", new BufferAttribute(heights, 1));
  geometry.setIndex(index);
  return geometry;
}

const GRASS_VERTEX_PARS = /* glsl */ `
${WIND_GLSL}
${LAB_GLSL}
uniform float uLabDensity;
uniform float uLabPixel;
uniform vec3 uLabEye;
/** Spacing, cells per side, lowest rank (0 on the last level), level index. */
uniform vec4 uLabLevel;
/** This block's first cell (x, z) in the grid and its cells per side. */
uniform vec3 uLabBlock;
/** d0, fade start, fade end, widest widening. */
uniform vec4 uLabShape;
attribute float aH;
attribute vec3 aSide;
varying float vLabH;
varying float vLabFar;
varying float vLabNear;
varying vec3 vLabWorld;
varying vec3 vLabTint;

${GRID_GLSL}
${LIGHT_GLSL}
`;

/** Tuft placement, in beginnormal_vertex (the first chunk that needs the tuft's yaw). */
const GRASS_PLACE = /* glsl */ `
float labS = uLabLevel.x;
int labNi = int(uLabBlock.z);
vec2 labCell = floor(uLabEye.xz / labS) + uLabBlock.xy + vec2(float(gl_InstanceID % labNi), float(gl_InstanceID / labNi)) - floor(uLabLevel.y * 0.5);
uvec3 labH = labPcg(uvec3(ivec3(int(labCell.x) + 65536, int(labCell.y) + 65536, int(uLabLevel.w))));
vec4 labR = vec4(vec3(labH), float(labH.x ^ (labH.y >> 7u))) * (1.0 / 4294967296.0);
vec2 labXZ = (labCell + labR.xy) * labS;
float labRank = uLabLevel.z > 0.0 ? mix(uLabLevel.z, uLabLevel.z * 4.0, labR.z) : labR.z * pow(0.25, uLabLevel.w);
vec3 labRoot = vec3(labXZ.x, labHeightAt(labXZ) - 0.02, labXZ.y);
float labDist = distance(labRoot, cameraPosition);
// The share of the field drawn at this distance, and this tuft's place in it: it grows in
// from its root over a short band of distance as the camera comes closer.
float labFull = min(1.0, pow(uLabShape.x / max(labDist, 0.001), 2.0));
float labK = labFull * uLabDensity * (1.0 - smoothstep(uLabShape.y, uLabShape.z, labDist));
float labGrow = clamp((labK - labRank) / (0.35 * labRank + 1e-4), 0.0, 1.0);
// Off the baked area there is no grass (its edge is far beyond any near camera).
vec2 labUv = (labXZ - uLabArea.xy) * uLabArea.z / uLabArea.w;
labGrow *= step(0.0, labUv.x) * step(labUv.x, 1.0) * step(0.0, labUv.y) * step(labUv.y, 1.0);
float labYaw = labR.w * 6.2831853;
float labCy = cos(labYaw);
float labSy = sin(labYaw);
mat3 labRot = mat3(labCy, 0.0, -labSy, 0.0, 1.0, 0.0, labSy, 0.0, labCy);
float labTall = 0.8 + 0.3 * fract(labR.x * 7.31 + labR.y * 3.17);
float labWide = 0.85 + 0.35 * fract(labR.y * 5.11 + labR.z * 2.73);
// Colour: the ground's, in patches a metre or two across and per tuft, a few pale and dry.
vec3 labTint = textureLod(uLabTint, labUv, 0.0).rgb;
float labPatch = labNoise(vec3(labXZ * 0.35, 1.7)) * 0.5 + labNoise(vec3(labXZ * 1.1, 4.3)) * 0.25 - 0.375;
labTint *= (0.86 + 0.26 * fract(labR.z * 9.7 + labR.x * 1.3)) * (1.0 + labPatch * 0.6);
labTint = mix(labTint, vec3(0.86, 0.7, 0.4), step(fract(labR.w * 13.1 + labR.y * 2.9), 0.14) * 0.35);
// And one in ten greyer, still half green: a field of mixed grasses, not one crop.
labTint = mix(labTint, vec3(dot(labTint, vec3(0.3, 0.5, 0.2))) * vec3(0.9, 1.0, 0.82), step(fract(labR.x * 17.3 + labR.w * 5.1), 0.1) * 0.55);
vLabTint = labTint;
vec3 objectNormal = labRot * vec3(normal);
#ifdef USE_TANGENT
vec3 objectTangent = vec3(tangent.xyz);
#endif
`;

const GRASS_BEGIN = /* glsl */ `
vec3 transformed = vec3(position);
// Thinner, wider: k tufts each widened by 1/sqrt(k) cover the ground as the full field does,
// so the cover reads the same at every distance (a little taller too, as a far field's
// tallest stalks are what shows).
float labWiden = clamp(inversesqrt(max(labFull, 1e-4)), 1.0, uLabShape.w);
float labLift = clamp(pow(max(labFull, 1e-4), -0.12), 1.0, 1.3);
// Blades never thinner than about a pixel: subpixel blades shimmer as the camera moves.
float labHalf = max(length(aSide) * labWide * labWiden, 1e-5);
float labThick = max(labWiden, labWiden * 0.45 * labDist * uLabPixel / labHalf);
transformed.xz *= labWiden;
transformed += aSide * (labThick - labWiden);
transformed *= vec3(labWide, labTall * labLift, labWide) * labGrow;
transformed = labRot * transformed + labRoot;
vLabFar = smoothstep(uLabShape.y * 0.45, uLabShape.z * 0.85, labDist);
vLabNear = 1.0 - smoothstep(4.0, 16.0, labDist);
vec2 labW = labWind(labRoot.xz);
float labBend = aH * (transformed.y - labRoot.y);
vec3 labOffset = vec3(labW.x, -0.5 * dot(labW, labW), labW.y) * labBend;
vLabH = aH;
`;

function grassMaterial(
  tier: Tier,
  level: GrassLevel,
  index: number,
  block: [number, number],
  height: DataTexture,
  tint: DataTexture,
): MeshStandardMaterial {
  const { d0, fade, widen } = COUNTS[tier];
  const material = new MeshStandardMaterial({
    name: "lab-grass",
    roughness: 0.9,
    envMapIntensity: 0.6,
    metalness: 0,
    side: DoubleSide,
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    shader.uniforms.uTime = wind.uTime;
    shader.uniforms.uLabLevel = { value: [level.spacing, level.n, level.rank[0], index] };
    shader.uniforms.uLabBlock = { value: new Vector3(block[0], block[1], level.n / level.sub) };
    shader.uniforms.uLabShape = { value: [d0, fade[0], fade[1], widen] };
    shader.uniforms.uLabDensity = densityUniform;
    shader.uniforms.uLabPixel = labPixel;
    shader.uniforms.uLabEye = eyeUniform;
    shader.uniforms.uLabArea = { value: [AREA.x0, AREA.z0, HEIGHT_RES / AREA.size, HEIGHT_RES] };
    shader.uniforms.uLabHeight = { value: height };
    shader.uniforms.uLabTint = { value: tint };
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>\n${GRASS_VERTEX_PARS}`)
      .replace("#include <beginnormal_vertex>", GRASS_PLACE)
      .replace("#include <begin_vertex>", GRASS_BEGIN)
      .replace(
        "#include <project_vertex>",
        `vec4 mvPosition = vec4(transformed + labOffset, 1.0);
        vLabWorld = mvPosition.xyz;
        mvPosition = modelViewMatrix * mvPosition;
        gl_Position = projectionMatrix * mvPosition;`,
      )
      .replace(
        "#include <worldpos_vertex>",
        `#include <worldpos_vertex>
        #if defined( USE_ENVMAP ) || defined( DISTANCE ) || defined ( USE_SHADOWMAP ) || defined ( USE_TRANSMISSION ) || NUM_SPOT_LIGHT_COORDS > 0
        worldPosition.xyz += labOffset;
        #endif`,
      );
    shader.fragmentShader = matteFoliage(shader.fragmentShader, 0.5)
      .replace(
        "#include <common>",
        `#include <common>
        ${LAB_GLSL}
        ${WIND_GLSL}
        ${LIGHT_GLSL}
        varying float vLabH;
        varying float vLabFar;
        varying float vLabNear;
        varying vec3 vLabWorld;
        varying vec3 vLabTint;`,
      )
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>
        diffuseColor.rgb *= vLabTint;
        // Dark at the root (contact shadow in the tuft) up close, bleached at the tips; past a
        // few metres a tuft is a few pixels and should melt into the ground's colour, not
        // read as a dark spike.
        diffuseColor.rgb *= mix(mix(0.85, 0.42, vLabNear), mix(1.08, 1.0, vLabFar), smoothstep(0.0, 0.8, vLabH));
        diffuseColor.rgb = mix(diffuseColor.rgb, diffuseColor.rgb * vec3(1.1, 1.06, 0.9) + vec3(0.03, 0.025, 0.01), smoothstep(0.75, 1.0, vLabH) * 0.35 * (1.0 - vLabFar));
        // Far off, the colour the terrain has there (its vertex colour is the ground's times this).
        diffuseColor.rgb *= mix(vec3(1.0), vec3(0.84, 0.74, 0.56), vLabFar);
        // The gusts roll across the field as brighter bands (the same wind bends the blades).
        diffuseColor.rgb *= 0.92 + 0.17 * labGust(vLabWorld.xz);`,
      )
      .replace(
        "#include <normal_fragment_begin>",
        `#include <normal_fragment_begin>
        // Both faces of a blade take the same rounded normal.
        normal = normalize(vNormal);
        nonPerturbedNormal = normal;`,
      )
      .replace(
        "#include <emissivemap_fragment>",
        `#include <emissivemap_fragment>
        {
          // Light through the blades when looking toward the sun.
          vec3 labView = normalize(vLabWorld - cameraPosition);
          float labBack = pow(max(dot(labView, LAB_SUN_DIR), 0.0), 4.0);
          totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * (labBack * 1.15 + 0.04) * vLabH * (1.0 - 0.6 * vLabFar);
          // Warm bounce from the sunlit field into the shaded side of the blades.
          totalEmissiveRadiance += diffuseColor.rgb * vec3(0.16, 0.11, 0.05) * (1.0 - vLabFar);
          // Sheen along the stems, strongest on the upper blade.
          totalEmissiveRadiance += LAB_SUN_COLOR * diffuseColor.rgb * labSheen(vLabWorld.xz, labView) * 0.35 * smoothstep(0.2, 0.9, vLabH);
        }`,
      );
  };
  material.customProgramCacheKey = () => "lab-grass";
  return material;
}

export interface Grass {
  object: Object3D;
  /** One mesh per block of each nested grid, then the far cards' one draw (if the tier has them). */
  meshes: Mesh[];
  /** Draws this fraction of the tier's tufts (eased in over about two seconds). */
  setDensity(fraction: number): void;
  /** Centres the grids on the camera at `eye`. Call every frame (World.update does). */
  update(eye: Vector3, clock?: number): void;
  /** Frees the baked textures (geometries and materials go with the scene). */
  dispose(): void;
}

/** Bakes the rendered ground's height (R32F, fetched exactly) and colour (RGBA8, filtered). */
async function bakeGround(ground: Ground, slicer: Slicer) {
  const heights = new Float32Array(HEIGHT_RES * HEIGHT_RES);
  const texel = AREA.size / HEIGHT_RES;
  // The texel columns' grid cells, found once (a binary search per sample would double the bake).
  const columns = Array.from({ length: HEIGHT_RES }, (_, i) =>
    ground.locate(AREA.x0 + (i + 0.5) * texel),
  );
  for (let j = 0; j < HEIGHT_RES; j++) {
    const [cj, fz] = ground.locate(AREA.z0 + (j + 0.5) * texel);
    for (let i = 0; i < HEIGHT_RES; i++) {
      const [ci, fx] = columns[i] ?? [0, 0];
      heights[j * HEIGHT_RES + i] = ground.heightIn(ci, fx, cj, fz);
    }
    await slicer.step();
  }
  const height = new DataTexture(heights, HEIGHT_RES, HEIGHT_RES, RedFormat, FloatType);
  height.minFilter = NearestFilter;
  height.magFilter = NearestFilter;
  height.generateMipmaps = false;
  height.needsUpdate = true;

  const colors = new Uint8Array(TINT_RES * TINT_RES * 4);
  const c = new Color();
  const step = AREA.size / TINT_RES;
  for (let j = 0; j < TINT_RES; j++) {
    const z = AREA.z0 + (j + 0.5) * step;
    for (let i = 0; i < TINT_RES; i++) {
      ground.color(AREA.x0 + (i + 0.5) * step, z, c);
      const k = (j * TINT_RES + i) * 4;
      colors[k] = Math.round(clamp(c.r) * 255);
      colors[k + 1] = Math.round(clamp(c.g) * 255);
      colors[k + 2] = Math.round(clamp(c.b) * 255);
      colors[k + 3] = 255;
    }
    await slicer.step();
  }
  const tint = new DataTexture(colors, TINT_RES, TINT_RES, RGBAFormat, UnsignedByteType);
  tint.minFilter = LinearFilter;
  tint.magFilter = LinearFilter;
  tint.wrapS = ClampToEdgeWrapping;
  tint.wrapT = ClampToEdgeWrapping;
  tint.generateMipmaps = false;
  tint.needsUpdate = true;
  return { height, tint };
}

export async function buildGrass(
  tier: Tier,
  ground: Ground,
  parent: Object3D,
  slicer: Slicer,
): Promise<Grass> {
  const counts = COUNTS[tier];
  const tuft = tuftGeometry(counts.blades, counts.segments, counts.blade);
  const { height, tint } = await bakeGround(ground, slicer);
  const levels = grassLevels(tier);
  const blocks: { mesh: Mesh; level: GrassLevel; bx: number; bz: number }[] = [];
  levels.forEach((level, i) => {
    const m = level.n / level.sub;
    for (let bz = 0; bz < level.sub; bz++) {
      for (let bx = 0; bx < level.sub; bx++) {
        const geometry = new InstancedBufferGeometry();
        for (const [name, attribute] of Object.entries(tuft.attributes)) {
          geometry.setAttribute(name, attribute);
        }
        geometry.setIndex(tuft.index);
        geometry.instanceCount = m * m;
        // Placed on the GPU around the camera; the bounds follow it (update).
        geometry.boundingSphere = new Sphere(new Vector3(), 1);
        const material = grassMaterial(tier, level, i, [bx * m, bz * m], height, tint);
        const mesh = new Mesh(geometry, material);
        mesh.receiveShadow = true;
        mesh.castShadow = false;
        mesh.name = `grass-${i}`;
        mesh.userData.full = geometry.instanceCount;
        mesh.onBeforeRender = (renderer, _scene, camera) => trackPixel(renderer, camera);
        parent.add(mesh);
        blocks.push({ mesh, level, bx, bz });
      }
    }
  });
  await slicer.now();
  const highest = (height.image.data as Float32Array).reduce((m, h) => Math.max(m, h), -Infinity);
  const cards = buildGrassCards(tier, parent, height, tint, highest);
  const meshes = blocks.map((b) => b.mesh);
  if (cards) meshes.push(cards.mesh);
  const place = (eye: Vector3) => {
    for (const { mesh, level, bx, bz } of blocks) {
      const m = level.n / level.sub;
      const s = level.spacing;
      const half = Math.floor(level.n / 2);
      const cx = (Math.floor(eye.x / s) + bx * m - half + m / 2) * s;
      const cz = (Math.floor(eye.z / s) + bz * m - half + m / 2) * s;
      const sphere = mesh.geometry.boundingSphere;
      if (!sphere) continue;
      // The block's ground: its centre height, with room for the slope across it.
      const r = (m * s) / Math.SQRT2 + 1;
      sphere.center.set(cx, ground.height(cx, cz), cz);
      sphere.radius = r * 1.25 + 2;
      // Not drawn at all where none of its tufts can stand: k at its nearest point is under
      // its lowest rank (from the air, that is every block).
      const near = Math.max(0, eye.distanceTo(sphere.center) - sphere.radius);
      const k = keepAt(tier, near) * densityUniform.value;
      mesh.visible = k > level.rank[0] && k > 0;
    }
  };
  place(eyeUniform.value);
  await slicer.now();

  let target = 1;
  let lastClock = -1;
  return {
    object: parent,
    meshes,
    setDensity(fraction) {
      target = clamp(fraction, 0.05, 1);
      if (lastClock < 0) densityUniform.value = target;
    },
    update(eye, clock) {
      if (eye.distanceToSquared(eyeUniform.value) > 0) {
        place(eye);
        cards?.update(eye);
      }
      eyeUniform.value.copy(eye);
      if (densityUniform.value !== target) {
        place(eye);
        // A lower density eases in over about two seconds of wall clock, so it never pops.
        const dt = clock === undefined || lastClock < 0 ? 1 : clamp(clock - lastClock, 0, 0.1);
        const step = dt * 0.5;
        densityUniform.value =
          Math.abs(target - densityUniform.value) <= step
            ? target
            : densityUniform.value + Math.sign(target - densityUniform.value) * step;
      }
      if (clock !== undefined) lastClock = clock;
    },
    dispose() {
      height.dispose();
      tint.dispose();
    },
  };
}
