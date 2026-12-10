/**
 * The far field: grass cards from where the blades thin out to the horizon, so a long, low view
 * reads as grass all the way, with a ragged skyline on every crest, instead of the ground's
 * smooth colour.
 *
 * A card is one upright strip of procedural blades, turned to face the camera about its root,
 * its foot following the ground. Cards use the blades' scheme (grass.ts): nested camera-following
 * grids, each card a hash of its world cell, and a rank that decides at which distance it
 * stands, here k(d) = (D0 / d)^2, each kept card widened by 1/sqrt(k) so the strips stay as
 * dense on screen at every distance. Real height never changes, so the field does not rise.
 *
 * The blades on a card are drawn at no less than about two pixels apart: their spacing is the
 * pixel size at the card's distance, in octaves, the two nearest crossfaded, so nothing pops or
 * shimmers. Edges go to the multisampled coverage (alpha to coverage), so cards need MSAA and
 * the low tier has none.
 *
 * Cards stand only where the view is low over the ground (a strip seen from above is a sliver):
 * from the air the ground carries the field, as it always has.
 */
import {
  BufferAttribute,
  DoubleSide,
  InstancedBufferGeometry,
  Mesh,
  MeshStandardMaterial,
  Sphere,
  Vector3,
  type DataTexture,
  type Object3D,
  type WebGLProgramParametersWithUniforms,
} from "three";
import type { Tier } from "./contracts";
import { labPixel, matteFoliage, trackPixel } from "./kit";
import { LAB_GLSL } from "./atmosphere";
import { wind, WIND_GLSL } from "./wind";
import {
  AREA,
  carpetElevation,
  carpetUniform,
  densityUniform,
  eyeUniform,
  GRID_GLSL,
  HEIGHT_RES,
  LIGHT_GLSL,
} from "./grassShared";

/**
 * Per tier: full-density radius D0 (m), card spacing there (m), card width per unit spacing,
 * card height (m), the near fade-in and far fade-out (m), and the view elevation (sine) over
 * which cards lie down as the camera climbs.
 */
export interface CardCounts {
  d0: number;
  spacing: number;
  width: number;
  height: number;
  near: [number, number];
  far: [number, number];
  elevation: [number, number];
}
export const CARD_COUNTS: Record<Tier, CardCounts | null> = {
  high: {
    d0: 18,
    spacing: 0.5,
    width: 1.25,
    height: 0.48,
    near: [2.5, 7],
    far: [200, 340],
    elevation: [0.2, 0.42],
  },
  mid: {
    d0: 11,
    spacing: 0.6,
    width: 1.25,
    height: 0.44,
    near: [3, 8],
    far: [120, 190],
    elevation: [0.2, 0.42],
  },
  low: null,
};

/** One nested grid of cards: spacing (m), cells per side, the ranks it holds. */
export interface CardLevel {
  spacing: number;
  n: number;
  rank: [number, number];
}

/** Fraction of the full card density at distance d. */
export const cardKeepAt = (c: CardCounts, d: number) =>
  Math.min(1, (c.d0 / Math.max(d, 1e-3)) ** 2);

/** The nested grids, as grassLevels: each reaches past the distance where k drops under its ranks. */
export function cardLevels(tier: Tier): CardLevel[] {
  const c = CARD_COUNTS[tier];
  if (!c) return [];
  const levels: CardLevel[] = [];
  for (let L = 0; ; L++) {
    const lo = 4 ** -(L + 1);
    const hi = 4 ** -L;
    const reach = c.d0 * 2 ** (L + 1);
    const last = reach >= c.far[1];
    const spacing = c.spacing * 2 ** L * (last ? Math.sqrt(0.75) : 1);
    const half = Math.min(reach, c.far[1]) + spacing + 1;
    const n = Math.ceil((2 * half) / spacing / 2) * 2;
    levels.push({ spacing, n, rank: [last ? 0 : lo, hi] });
    if (last) return levels;
  }
}

/** Cards drawn per frame (instances) and triangles per card. */
export const cardCount = (tier: Tier) => cardLevels(tier).reduce((s, l) => s + l.n * l.n, 0);
const COLUMNS = 4;
export const CARD_TRIANGLES = COLUMNS * 2;

const MAX_LEVELS = 8;

const CARD_VERTEX_PARS = /* glsl */ `
${WIND_GLSL}
${LAB_GLSL}
${GRID_GLSL}
uniform float uLabDensity;
uniform float uLabPixel;
uniform vec3 uLabEye;
/** Per level: spacing, cells per side, lowest rank (0 on the last), first instance. */
uniform vec4 uLabLevels[${MAX_LEVELS}];
uniform int uLabCount;
/** D0, width per unit spacing, height, spacing at D0. */
uniform vec4 uLabCard;
/** Near fade in, far fade out. */
uniform vec4 uLabFade;
uniform vec2 uLabElevation;
attribute vec2 aCard;
varying vec2 vLabCard;
varying float vLabPix;
varying float vLabSeed;
varying vec3 vLabTint;
varying vec3 vLabWorld;
varying float vLabDist;
varying float vLabNear;
`;

const CARD_PLACE = /* glsl */ `
int labLevel = 0;
vec4 labLv = uLabLevels[0];
for (int i = 1; i < ${MAX_LEVELS}; i++) {
  if (i >= uLabCount) break;
  if (float(gl_InstanceID) >= uLabLevels[i].w) { labLevel = i; labLv = uLabLevels[i]; }
}
int labId = gl_InstanceID - int(labLv.w);
int labN = int(labLv.y);
float labS = labLv.x;
vec2 labCell = floor(uLabEye.xz / labS) + vec2(float(labId % labN), float(labId / labN)) - floor(labLv.y * 0.5);
uvec3 labH = labPcg(uvec3(ivec3(int(labCell.x) + 65536, int(labCell.y) + 65536, labLevel + 17)));
vec4 labR = vec4(vec3(labH), float(labH.x ^ (labH.y >> 7u))) * (1.0 / 4294967296.0);
vec2 labXZ = (labCell + labR.xy) * labS;
float labRank = labLv.z > 0.0 ? mix(labLv.z, labLv.z * 4.0, labR.z) : labR.z * pow(0.25, float(labLevel));
float labY0 = labHeightAt(labXZ);
float labDist = distance(vec3(labXZ.x, labY0, labXZ.y), cameraPosition);
float labFull = min(1.0, pow(uLabCard.x / max(labDist, 0.001), 2.0));
float labK = labFull * uLabDensity;
float labGrow = clamp((labK - labRank) / (0.35 * labRank + 1e-4), 0.0, 1.0);
labGrow *= 1.0 - smoothstep(uLabFade.z, uLabFade.w, labDist);
// Near the camera cards thin out blade by blade (the fragment's dissolve), never shrink into
// a row of stubs.
vLabNear = smoothstep(uLabFade.x, uLabFade.y, labDist);
labGrow *= step(0.001, vLabNear);
// Lying down as the view steepens: from above a strip is a sliver and the ground reads better.
float labElev = (cameraPosition.y - labY0) / max(labDist, 0.001);
labGrow *= 1.0 - smoothstep(uLabElevation.x, uLabElevation.y, labElev);
vec2 labUv = (labXZ - uLabArea.xy) * uLabArea.z / uLabArea.w;
labGrow *= step(0.0, labUv.x) * step(labUv.x, 1.0) * step(0.0, labUv.y) * step(labUv.y, 1.0);
vec2 labTo = normalize(cameraPosition.xz - labXZ + vec2(1e-4, 0.0));
// Turned a little off the view, each its own way, so rows of cards never line up as strips.
float labTurn = (labR.w - 0.5) * 0.9;
labTo = mat2(cos(labTurn), sin(labTurn), -sin(labTurn), cos(labTurn)) * labTo;
vec2 labRight = vec2(labTo.y, -labTo.x);
float labW = uLabCard.y * uLabCard.w * inversesqrt(max(labFull, 1e-6)) * (0.8 + 0.4 * labR.w);
// Near the camera, a low layer between the blades (shorter than the hexapod's legs); out where
// only the tallest stalks show, full height and a little more (as the far tufts are lifted).
float labTall = uLabCard.z * (0.6 + 0.8 * fract(labR.x * 7.31 + labR.y * 3.17)) * labGrow
  * mix(0.55, 1.0, smoothstep(5.0, 30.0, labDist)) * mix(1.0, 1.15, smoothstep(40.0, 120.0, labDist));
// On a slope facing the camera the view meets the ground steeper than its elevation says,
// and the ground showed between the rows as combing (80 to 200 m out): there, stand the far
// cards taller, by how much steeper the slope makes the view.
{
  vec2 labE = vec2(labS, 0.0);
  vec3 labN = normalize(vec3(labY0 - labHeightAt(labXZ + labE.xy), labS, labY0 - labHeightAt(labXZ + labE.yx)));
  vec3 labToEye = (cameraPosition - vec3(labXZ.x, labY0, labXZ.y)) / max(labDist, 0.001);
  float labFacing = clamp((dot(labToEye, labN) - max(labElev, 0.0)) / 0.12, 0.0, 1.0);
  labTall *= 1.0 + 0.9 * labFacing * smoothstep(50.0, 100.0, labDist);
}
vec2 labP = labXZ + labRight * aCard.x * labW;
// A clump, not a strip: tallest in the middle, low at the ends.
float labProfile = sqrt(max(1.0 - 3.4 * aCard.x * aCard.x, 0.0)) * 0.85 + 0.15;
float labTop = labTall * labProfile;
// The foot follows the ground under each column, a little below it so no seam shows.
float labV = aCard.y * 1.15 - 0.15;
vec3 transformed = vec3(labP.x, labHeightAt(labP) + labV * labTop, labP.y);
transformed.xz += labWind(labP) * max(labV, 0.0) * labTop;
vLabCard = vec2(aCard.x * labW, labV);
vLabPix = labDist * uLabPixel;
vLabSeed = floor(labR.w * 97.0);
vLabDist = labDist;
vec3 labTint = textureLod(uLabTint, labUv, 0.0).rgb;
float labPatch = labNoise(vec3(labXZ * 0.35, 1.7)) * 0.5 + labNoise(vec3(labXZ * 1.1, 4.3)) * 0.25 - 0.375;
vLabTint = labTint * (1.0 + labPatch * 0.5) * (0.92 + 0.16 * fract(labR.z * 9.7 + labR.x * 1.3));
// Shaded as the ground there is (mostly up), a little toward the camera, like a clump.
vec3 objectNormal = normalize(vec3(labTo.x * 0.35, 1.0, labTo.y * 0.35));
#ifdef USE_TANGENT
vec3 objectTangent = vec3(0.0, 1.0, 0.0);
#endif
`;

const CARD_FRAGMENT_PARS = /* glsl */ `
${LAB_GLSL}
${WIND_GLSL}
${LIGHT_GLSL}
varying vec2 vLabCard;
varying float vLabPix;
varying float vLabSeed;
varying vec3 vLabTint;
varying vec3 vLabWorld;
varying float vLabDist;
varying float vLabNear;
/** Coverage and shade of blades c metres apart at x (in units of c), height fraction v. */
vec2 labBlades(float x, float v, float seed, float keep) {
  float i = floor(x);
  float aa = max(fwidth(x), 1e-3);
  float cover = 0.0;
  float shade = 0.5;
  for (int j = -1; j <= 1; j++) {
    float cell = i + float(j);
    float h1 = labHash(vec3(cell, seed, 1.7));
    float h2 = labHash(vec3(cell, seed, 5.3));
    float h3 = labHash(vec3(cell, seed, 9.1));
    // Near the camera blades grow in one by one as the card comes into range (keep 0 to 1).
    float top = (0.25 + 0.75 * sqrt(h1)) * clamp((keep - labHash(vec3(cell, seed, 3.3)) * 0.8) * 5.0, 0.0, 1.0) + 1e-3;
    float vc = max(v, 0.0);
    float cx = cell + 0.5 + (h3 - 0.5) * 0.7 + (h2 - 0.5) * 2.2 * vc * vc;
    float t = clamp(vc / top, 0.0, 1.0);
    float labHw = 0.3 * pow(1.0 - t, 0.6);
    float b = clamp((labHw - abs(x - cx)) / aa + 0.5, 0.0, 1.0) * step(vc, top);

    if (b > cover) shade = h1;
    cover = max(cover, b);
  }
  return vec2(cover, shade);
}
`;

const CARD_COLOR = /* glsl */ `
#include <color_fragment>
{
  // Blades at least about two pixels apart: spacing in octaves of 2 cm, the two nearest mixed.
  float labC = max(0.02, 2.2 * vLabPix);
  float labLc = log2(labC / 0.02);
  float labO = floor(labLc);
  float labF = fract(labLc);
  float labC0 = 0.02 * exp2(labO);
  vec2 labA = labBlades(vLabCard.x / labC0, vLabCard.y, vLabSeed + labO * 13.0, vLabNear);
  vec2 labB = labBlades(vLabCard.x / (2.0 * labC0), vLabCard.y, vLabSeed + (labO + 1.0) * 13.0, vLabNear);
  vec2 labBl = mix(labA, labB, labF);
  diffuseColor.a = labBl.x;
  float labV = clamp(vLabCard.y, 0.0, 1.0);
  // Shaded thatch at the foot, pale dry tips, each blade its own tone.
  vec3 labCol = vLabTint * vec3(0.84, 0.74, 0.56) * mix(0.95, 1.12, smoothstep(0.0, 0.95, labV));
  labCol *= 0.84 + 0.32 * labBl.y;
  labCol *= 0.92 + 0.17 * labGust(vLabWorld.xz);
  diffuseColor.rgb *= labCol;
}
`;

const CARD_EMISSIVE = /* glsl */ `
#include <emissivemap_fragment>
{
  vec3 labView = normalize(vLabWorld - cameraPosition);
  float labV = clamp(vLabCard.y, 0.0, 1.0);
  float labBack = pow(max(dot(labView, LAB_SUN_DIR), 0.0), 4.0);
  totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * (labBack * 0.9 + 0.03) * labV;
  totalEmissiveRadiance += LAB_SUN_COLOR * diffuseColor.rgb * labSheen(vLabWorld.xz, labView) * 0.3 * labV;
}
`;

function cardMaterial(c: CardCounts, levels: CardLevel[], height: DataTexture, tint: DataTexture) {
  const material = new MeshStandardMaterial({
    name: "lab-grass-cards",
    roughness: 0.92,
    envMapIntensity: 0.6,
    metalness: 0,
    side: DoubleSide,
    alphaToCoverage: true,
  });
  const packed: number[] = [];
  let first = 0;
  for (let i = 0; i < MAX_LEVELS; i++) {
    const l = levels[i];
    packed.push(l?.spacing ?? 1, l?.n ?? 0, l?.rank[0] ?? 0, l ? first : 1e9);
    if (l) first += l.n * l.n;
  }
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    shader.uniforms.uTime = wind.uTime;
    shader.uniforms.uLabLevels = {
      value: Array.from({ length: MAX_LEVELS }, (_, i) => packed.slice(i * 4, i * 4 + 4)).flat(),
    };
    shader.uniforms.uLabCount = { value: levels.length };
    shader.uniforms.uLabCard = { value: [c.d0, c.width, c.height, c.spacing] };
    shader.uniforms.uLabFade = { value: [c.near[0], c.near[1], c.far[0], c.far[1]] };
    shader.uniforms.uLabElevation = { value: c.elevation };
    shader.uniforms.uLabDensity = densityUniform;
    shader.uniforms.uLabPixel = labPixel;
    shader.uniforms.uLabEye = eyeUniform;
    shader.uniforms.uLabArea = { value: [AREA.x0, AREA.z0, HEIGHT_RES / AREA.size, HEIGHT_RES] };
    shader.uniforms.uLabHeight = { value: height };
    shader.uniforms.uLabTint = { value: tint };
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>\n${CARD_VERTEX_PARS}`)
      .replace("#include <beginnormal_vertex>", CARD_PLACE)
      .replace("#include <begin_vertex>", "")
      .replace(
        "#include <project_vertex>",
        `vLabWorld = transformed;
        vec4 mvPosition = viewMatrix * vec4(transformed, 1.0);
        gl_Position = projectionMatrix * mvPosition;`,
      );
    shader.fragmentShader = matteFoliage(shader.fragmentShader, 0.4)
      .replace("#include <common>", `#include <common>\n${CARD_FRAGMENT_PARS}`)
      .replace("#include <color_fragment>", CARD_COLOR)
      .replace(
        "#include <normal_fragment_begin>",
        `#include <normal_fragment_begin>
        normal = normalize(vNormal);
        nonPerturbedNormal = normal;`,
      )
      .replace("#include <emissivemap_fragment>", CARD_EMISSIVE);
  };
  material.customProgramCacheKey = () => "lab-grass-cards";
  return material;
}

export interface GrassCards {
  mesh: Mesh;
  /** Hides the draw when no card can stand (the camera too high over all the ground). */
  update(eye: Vector3): void;
}

/** The far field for a tier, or null where the tier has none (no MSAA on low). */
export function buildGrassCards(
  tier: Tier,
  parent: Object3D,
  height: DataTexture,
  tint: DataTexture,
  /** The highest ground a card can stand on (m). */
  highest: number,
): GrassCards | null {
  const c = CARD_COUNTS[tier];
  // The ground darkens from a little past the near layer, where the cards are a carpet.
  carpetUniform.value = c ? [6, 15, c.far[0], c.far[1]] : [0, 0, 0, 0];
  if (!c) return null;
  carpetElevation.value = c.elevation;
  const levels = cardLevels(tier);
  const card = new Float32Array((COLUMNS + 1) * 2 * 2);
  const index: number[] = [];
  for (let i = 0; i <= COLUMNS; i++) {
    const u = i / COLUMNS - 0.5;
    card.set([u, 0, u, 1], i * 4);
    if (i < COLUMNS) {
      const a = i * 2;
      index.push(a, a + 2, a + 1, a + 1, a + 2, a + 3);
    }
  }
  const geometry = new InstancedBufferGeometry();
  geometry.setAttribute("aCard", new BufferAttribute(card, 2));
  // three needs a position (to draw) and a normal (or it shades flat); the shader sets both.
  geometry.setAttribute("position", new BufferAttribute(new Float32Array(card.length * 1.5), 3));
  geometry.setAttribute("normal", new BufferAttribute(new Float32Array(card.length * 1.5), 3));
  geometry.setIndex(index);
  geometry.instanceCount = cardCount(tier);
  geometry.boundingSphere = new Sphere(new Vector3(), 1e5);
  const mesh = new Mesh(geometry, cardMaterial(c, levels, height, tint));
  mesh.name = "grass-cards";
  mesh.frustumCulled = false;
  mesh.receiveShadow = true;
  mesh.castShadow = false;
  mesh.userData.full = geometry.instanceCount;
  mesh.onBeforeRender = (renderer, _scene, camera) => trackPixel(renderer, camera);
  parent.add(mesh);
  return {
    mesh,
    update(eye) {
      // A card stands only within far[1] of the camera and below the steepest elevation, so
      // none can while the camera is higher than that over the highest ground.
      mesh.visible = eye.y - highest < c.far[1] * c.elevation[1] && densityUniform.value > 0;
    },
  };
}
