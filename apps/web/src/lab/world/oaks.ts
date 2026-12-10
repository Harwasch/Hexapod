/**
 * California oaks: valley oaks (broad, spreading), blue oaks (smaller, rounder, grey-green) and a
 * lopsided wide one. Short trunks forking into heavy limbs under a lumpy canopy built from
 * noise-displaced blobs whose normals are bent toward the whole crown's, so it shades as one
 * soft mass with clumps rather than as a pile of balls.
 *
 * They grow outside the swath, gathered along the gullies and the creek where the ground holds
 * water, with a few small ones along the swath's lower edge for the ground-level views.
 */
import {
  BufferGeometry,
  Color,
  DoubleSide,
  Euler,
  Float32BufferAttribute,
  Group,
  IcosahedronGeometry,
  InstancedMesh,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Quaternion,
  Vector3,
  type WebGLProgramParametersWithUniforms,
} from "three";
import { LAB_GLSL, SUN_DIR } from "./atmosphere";
import type { Tier } from "./contracts";
import type { Ground, Oakish, Slicer } from "./ground";
import { contactDisc, GeometryBuilder, limb, swayShader } from "./kit";
import { clamp, fbm, noise, random, smooth } from "./noise";
import { SWATH, wetness } from "./terrain";

interface Shape {
  /** Crown half-width, crown height, height of the crown's lowest edge, trunk radius, fork height. */
  radius: number;
  height: number;
  base: number;
  trunk: number;
  fork: number;
  /** Canopy centre offset along x (lopsided crowns). */
  shift: number;
  /** How far the outer crown hangs below its middle (valley oaks droop), in crown heights. */
  skirt: number;
  /** Heavy limbs from the fork. */
  limbs: number;
  leaf: string;
  bark: string;
}

const SHAPES: Shape[] = [
  // Valley oak: broad, heavy, drooping outer crown.
  {
    radius: 7.6,
    height: 7.2,
    base: 2.1,
    trunk: 0.68,
    fork: 1.9,
    shift: 0,
    skirt: 0.11,
    limbs: 4,
    leaf: "#56653f",
    bark: "#5a544d",
  },
  // Blue oak: smaller, rounder, blue-grey leaves.
  {
    radius: 4.7,
    height: 5.8,
    base: 1.8,
    trunk: 0.44,
    fork: 1.5,
    shift: 0,
    skirt: 0.04,
    limbs: 3,
    leaf: "#66745f",
    bark: "#66625c",
  },
  // A wide, lopsided valley oak.
  {
    radius: 8.8,
    height: 6.4,
    base: 2.0,
    trunk: 0.72,
    fork: 1.7,
    shift: 1.5,
    skirt: 0.14,
    limbs: 5,
    leaf: "#5a6842",
    bark: "#57514a",
  },
];

interface Detail {
  /** Leaf clumps on the crown's shell, and inside it (so it is never see-through). */
  shell: number;
  fill: number;
  /** Icosahedron subdivision per clump. */
  detail: number;
  radial: number;
  /** Bends per limb. */
  bends: number;
  twigs: number;
}

const DETAIL: Record<Tier | "far", Detail> = {
  high: { shell: 58, fill: 10, detail: 1, radial: 9, bends: 3, twigs: 2 },
  mid: { shell: 44, fill: 7, detail: 1, radial: 7, bends: 2, twigs: 1 },
  low: { shell: 30, fill: 5, detail: 0, radial: 6, bends: 2, twigs: 1 },
  // Hundreds of metres out a tree is a few pixels: a dozen low clumps and a trunk.
  far: { shell: 14, fill: 3, detail: 0, radial: 4, bends: 1, twigs: 0 },
};

/** Oaks farther than this from the swath's centre use the far geometry. */
const FAR = 230;

/**
 * The crown's outline: a dome over a flatter underside, with the outer edge hanging lower on
 * valley oaks. `u` runs from -1 (underneath) to 1 (top), `a` around; returns a point on it.
 */
function crownPoint(shape: Shape, a: number, u: number, k: number, out: Vector3): Vector3 {
  const { radius: R, height: H, base, shift, skirt } = shape;
  const s = Math.sqrt(Math.max(0, 1 - u * u));
  const up = u >= 0 ? u * H * 0.62 : u * H * 0.3;
  // Droop: the rim (u near 0) hangs lower than the middle.
  const droop = -skirt * H * Math.exp(-u * u * 6);
  const mid = base + H * 0.38;
  return out.set(
    shift + Math.cos(a) * s * R * k,
    mid + (up + droop) * k + (1 - k) * H * 0.05,
    Math.sin(a) * s * R * k,
  );
}

function oakGeometry(shape: Shape, seed: number, level: Detail): BufferGeometry {
  const next = random(seed);
  const { shell, fill, detail, radial, bends, twigs } = level;
  const builder = new GeometryBuilder();
  const { radius: R, height: H, base, shift } = shape;
  const center = new Vector3(shift, base + H * 0.42, 0);
  const half = new Vector3(R, H * 0.55, R);
  const leaf = new Color(shape.leaf);
  const leafTop = new Color(shape.leaf).lerp(new Color("#b9bf95"), 0.32);
  const leafDeep = new Color(shape.leaf).lerp(new Color("#1d2a22"), 0.45);
  const bark = new Color(shape.bark);
  const tmp = new Vector3();
  const rel = new Vector3();
  const crownNormal = new Vector3();
  const sun = SUN_DIR.clone();

  // Wood: a short thick trunk with a flared foot, splitting into a few heavy crooked limbs that
  // climb and spread toward the crown's rim, with twigs toward its shell.
  const shadeBark: (p: Vector3, n: Vector3, c: Color) => void = (p, _n, c) => {
    c.copy(bark).multiplyScalar(0.5 + 0.5 * smooth(-0.2, 2.5, p.y));
  };
  const forkPoint = new Vector3(
    shift * 0.3 + (next() - 0.5) * 0.5,
    shape.fork,
    (next() - 0.5) * 0.4,
  );
  {
    const lean = new Vector3(forkPoint.x * 0.4, 0, forkPoint.z * 0.4);
    const knee = new Vector3(lean.x, shape.fork * 0.45, lean.z);
    const [g0, m0] = limb(new Vector3(0, -0.7, 0), knee, shape.trunk * 1.18, shape.trunk, radial);
    builder.add(g0, m0, shadeBark);
    const [g1, m1] = limb(knee, forkPoint, shape.trunk, shape.trunk * 0.86, radial);
    builder.add(g1, m1, shadeBark);
    // Root flare.
    const [g2, m2] = limb(
      new Vector3(0, -0.4, 0),
      new Vector3(0, 0.55, 0),
      shape.trunk * 1.55,
      shape.trunk * 1.02,
      radial,
    );
    builder.add(g2, m2, shadeBark);
  }
  const limbs = shape.limbs;
  const start = next() * Math.PI * 2;
  const end = new Vector3();
  const from = new Vector3();
  const to = new Vector3();
  for (let i = 0; i < limbs; i++) {
    const a = start + (i / limbs) * Math.PI * 2 + (next() - 0.5) * 0.7;
    // Low, near-horizontal limbs reach far; high ones climb.
    const climb = next();
    const reach = R * (0.5 + (1 - climb) * 0.3);
    crownPoint(shape, a, -0.15 + climb * 0.55, 0.8, end);
    end.x = shift + Math.cos(a) * reach;
    end.z = Math.sin(a) * reach;
    from.copy(forkPoint);
    let r0 = shape.trunk * (0.62 - climb * 0.1);
    for (let b = 1; b <= bends; b++) {
      const f = b / bends;
      to.lerpVectors(forkPoint, end, f);
      // Crooked: each joint pushed off the straight line, more in the middle.
      if (b < bends) {
        to.x += (next() - 0.5) * R * 0.18;
        to.z += (next() - 0.5) * R * 0.18;
        to.y += (next() - 0.3) * H * 0.12;
      }
      const r1 = shape.trunk * (0.62 - climb * 0.1) * (1 - 0.62 * f) + 0.04;
      const [g, m] = limb(from, to, r0, r1, Math.max(radial - 2, 4));
      builder.add(g, m, shadeBark);
      from.copy(to);
      r0 = r1;
    }
    for (let k = 0; k < twigs; k++) {
      const b = a + (next() - 0.5) * 1.2;
      const tip = crownPoint(shape, b, -0.1 + next() * 0.6, 0.78, new Vector3());
      const [tg, tm] = limb(end, tip, r0 * 0.5, 0.03, 4);
      builder.add(tg, tm, shadeBark);
    }
  }

  // Canopy: many dense leaf clumps over the crown's shell, a few inside. Each clump keeps a bit
  // of its own roundness (lit top, dark belly), bent toward the whole crown's shading.
  const lump = seed * 7.13;
  const shadeLeaf =
    (blobCenter: Vector3, r: number, tint: number) => (p: Vector3, n: Vector3, c: Color) => {
      tmp.copy(p).sub(blobCenter).normalize();
      const bump =
        noise(tmp.x * 2.1 + tmp.z * 1.3 + lump, tmp.y * 2.3 + tmp.z * 1.7) * 0.26 +
        noise(tmp.x * 5.3 + lump, tmp.y * 4.9 - tmp.z * 5.1) * 0.1;
      p.addScaledVector(tmp, bump * r);
      crownNormal.copy(p).sub(center).divide(half).divide(half).normalize();
      n.copy(tmp).multiplyScalar(0.27).addScaledVector(crownNormal, 0.73).normalize();
      rel.copy(p).sub(center).divide(half);
      const depth = rel.length();
      // Undersides and the crown's heart are dark; the sunlit top pales toward grey-green.
      const under = 0.3 + 0.7 * smooth(-0.9, 0.55, rel.y);
      const inner = 0.45 + 0.55 * smooth(0.3, 0.95, depth);
      const belly = 0.5 + 0.5 * smooth(-0.75, 0.55, tmp.y);
      const lit = smooth(0.1, 0.85, crownNormal.dot(sun) * 0.6 + crownNormal.y * 0.5);
      c.copy(leafDeep).lerp(leaf, under * inner);
      c.lerp(leafTop, lit * 0.6 * smooth(0.6, 0.95, depth));
      c.multiplyScalar(belly * tint);
    };
  const addClump = (at: Vector3, r: number, d: number) => {
    const g = new IcosahedronGeometry(1, d);
    const q = new Quaternion().setFromEuler(new Euler(next() * 3, next() * 3, next() * 3));
    const m = new Matrix4().compose(at, q, new Vector3(r, r * 0.82, r));
    builder.add(g, m, shadeLeaf(at.clone(), r, 0.9 + next() * 0.2), 1);
  };
  // Shell clumps on a jittered spiral (even cover, no bald patches), the top favoured.
  const golden = Math.PI * (3 - Math.sqrt(5));
  const at = new Vector3();
  for (let i = 0; i < shell; i++) {
    const f = (i + 0.5) / shell;
    const u = clamp(1 - f * 1.55 + (next() - 0.5) * 0.08, -0.85, 1);
    const a = i * golden + (next() - 0.5) * 0.5;
    crownPoint(shape, a, u, 0.84 + next() * 0.12, at);
    const size = R * (0.17 + next() * 0.09) * (u < -0.2 ? 0.85 : 1);
    addClump(at, size, detail);
  }
  for (let i = 0; i < fill; i++) {
    crownPoint(shape, next() * Math.PI * 2, -0.2 + next() * 0.9, 0.45 + next() * 0.2, at);
    addClump(at, R * (0.26 + next() * 0.08), Math.max(detail - 1, 0));
  }
  return builder.build();
}

const LEAF_BUMP = /* glsl */ `
vec3 labLeafBump(vec3 surfPos, vec3 surfNorm, float h, float faceDir) {
  vec3 sx = dFdx(surfPos);
  vec3 sy = dFdy(surfPos);
  vec3 r1 = cross(sy, surfNorm);
  vec3 r2 = cross(surfNorm, sx);
  float det = dot(sx, r1) * faceDir;
  vec3 grad = sign(det) * (dFdx(h) * r1 + dFdy(h) * r2);
  return normalize(abs(det) * surfNorm - grad);
}
`;

function oakMaterial(): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    name: "lab-oak",
    vertexColors: true,
    roughness: 0.9,
    metalness: 0,
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    swayShader(shader, "max(transformed.y - 2.5, 0.0) * 0.012 * aLeaf");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\n${LAB_GLSL}\n${LEAF_BUMP}`)
      .replace(
        "#include <clipping_planes_fragment>",
        `#include <clipping_planes_fragment>
        if (vLabLeaf > 0.5) {
          // Ragged leafy outline where a clump turns away from the view. The holes are a fixed
          // size on screen, not in the world: up close they become single leaves, not flakes.
          float labFacing = abs(dot(normalize(vNormal), normalize(vViewPosition)));
          float labD = length(vViewPosition);
          float labScale = mix(9.0, 3.4, smoothstep(6.0, 40.0, labD));
          float labHole = labNoise(vLabWorld * labScale) * 0.65 + labNoise(vLabWorld * labScale * 2.7) * 0.35;
          if (labHole < (1.0 - labFacing) * 0.9 - 0.12) discard;
        }`,
      )
      .replace(
        "#include <normal_fragment_maps>",
        `#include <normal_fragment_maps>
        if (vLabLeaf > 0.5) {
          // Leaf clusters a hand or two across: each catches the light on its own, so a clump
          // reads as foliage, not as a smooth ball.
          // Up close the coarse octave would draw camouflage blotches: it hands over to leaf-size
          // ones under ~15 m.
          float d = length(vViewPosition);
          float near = 1.0 - smoothstep(40.0, 140.0, d);
          float close = 1.0 - smoothstep(5.0, 18.0, d);
          float coarse = labNoise(vLabWorld * 2.6) * 0.5 + labNoise(vLabWorld * 6.3) * 0.32;
          float fine = labNoise(vLabWorld * 11.0) * 0.6 + labNoise(vLabWorld * 19.0) * 0.4;
          float h = mix(coarse + fine * 0.18, fine * 0.22, close);
          normal = labLeafBump(-vViewPosition, normal, h * 0.55 * near, faceDirection);
        }`,
      )
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>
        {
          // Leaves: fine light and dark speckle in world space, on the canopy only.
          float close = 1.0 - smoothstep(5.0, 18.0, length(vViewPosition));
          float n = labNoise(vLabWorld * 1.6) * 0.3 + labNoise(vLabWorld * 4.7) * 0.4 * (1.0 - close * 0.6) + labNoise(vLabWorld * 12.0) * 0.3;
          diffuseColor.rgb *= mix(1.0, 0.6 + 0.75 * n * n + 0.1 * n, vLabLeaf);
        }`,
      )
      .replace(
        "#include <emissivemap_fragment>",
        `#include <emissivemap_fragment>
        {
          vec3 labView = normalize(vLabWorld - cameraPosition);
          float labBack = pow(max(dot(labView, LAB_SUN_DIR), 0.0), 6.0);
          totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * labBack * 0.35 * vLabLeaf;
        }`,
      );
  };
  return material;
}

export interface OakSite extends Oakish {
  y: number;
  scale: number;
  yaw: number;
  variant: number;
}

const COUNT: Record<Tier, number> = { high: 150, mid: 100, low: 60 };
const FAR_COUNT: Record<Tier, number> = { high: 420, mid: 300, low: 160 };

const isFar = (s: { x: number; z: number }) => Math.hypot(s.x, s.z - 20) > FAR;

/** Distance from a point to the swath rectangle (0 inside). */
const toSwath = (x: number, z: number) =>
  Math.hypot(Math.max(SWATH.x0 - x, x - SWATH.x1, 0), Math.max(SWATH.z0 - z, z - SWATH.z1, 0));

export function placeOaks(tier: Tier, ground: Ground): OakSite[] {
  const next = random(31);
  const sites: OakSite[] = [];
  const fits = (x: number, z: number, radius: number, edge = false) => {
    if (!edge && toSwath(x, z) < radius + 3) return false;
    if (edge && z < SWATH.z1 + radius * 0.85) return false;
    return sites.every((s) => Math.hypot(s.x - x, s.z - z) > (s.radius + radius) * 0.72);
  };
  const add = (x: number, z: number, variant: number, scale: number) => {
    const shape = SHAPES[variant] ?? SHAPES[0];
    if (!shape) return;
    sites.push({
      x,
      z,
      y: ground.height(x, z) - 0.35,
      radius: shape.radius * scale,
      scale,
      yaw: next() * Math.PI * 2,
      variant,
    });
  };
  // Along the swath's lower edge, small blue oaks the row-0 views see.
  for (const ex of [-82, -57, -31, 2, 27, 51, 76]) {
    const scale = 0.72 + next() * 0.22;
    const x = ex + (next() - 0.5) * 8;
    const z = 59 + next() * 9;
    if (fits(x, z, (SHAPES[1]?.radius ?? 4.6) * scale, true)) add(x, z, 1, scale);
  }
  const total = COUNT[tier];
  let guard = 0;
  while (sites.length < total && guard++ < 40_000) {
    const x = -460 + next() * 920;
    const z = -340 + next() * 600;
    const near = 0.5 + 0.5 * (1 - smooth(140, 520, Math.hypot(x, z - 20)));
    const weight = (0.06 + 1.6 * wetness(x, z)) * near;
    if (next() * 1.7 > weight) continue;
    // A grove: one to four trees around the seed.
    const grove = 1 + Math.floor(next() * 4);
    for (let i = 0; i < grove && sites.length < total; i++) {
      const roll = next();
      const variant = roll < 0.45 ? 0 : roll < 0.82 ? 1 : 2;
      const scale = 0.75 + next() * 0.45;
      const radius = (SHAPES[variant]?.radius ?? 6) * scale;
      const a = next() * Math.PI * 2;
      const d = i === 0 ? 0 : 6 + next() * 14;
      const tx = x + Math.cos(a) * d;
      const tz = z + Math.sin(a) * d;
      if (fits(tx, tz, radius)) add(tx, tz, variant, scale);
    }
  }
  // The far hills: scattered trees and groves to the ridgelines, thicker in the draws.
  const nearCount = sites.length;
  guard = 0;
  while (sites.length < nearCount + FAR_COUNT[tier] && guard++ < 60_000) {
    const x = -900 + next() * 1800;
    const z = -900 + next() * 1050;
    if (Math.hypot(x, z - 20) < FAR + 10) continue;
    const draw = smooth(-0.2, 0.5, fbm(x * 0.006 - 2, z * 0.006 + 5));
    if (next() > 0.12 + 0.88 * draw) continue;
    const grove = 1 + Math.floor(next() * 5);
    for (let i = 0; i < grove; i++) {
      const roll = next();
      const variant = roll < 0.5 ? 0 : roll < 0.85 ? 1 : 2;
      const scale = 0.8 + next() * 0.5;
      const radius = (SHAPES[variant]?.radius ?? 6) * scale;
      const a = next() * Math.PI * 2;
      const d = i === 0 ? 0 : 7 + next() * 16;
      const tx = x + Math.cos(a) * d;
      const tz = z + Math.sin(a) * d;
      if (fits(tx, tz, radius)) add(tx, tz, variant, scale);
    }
  }
  return sites;
}

export async function buildOaks(
  tier: Tier,
  sites: readonly OakSite[],
  ground: Ground,
  slicer: Slicer,
): Promise<Group> {
  const group = new Group();
  group.name = "oaks";
  const material = oakMaterial();
  const matrix = new Matrix4();
  const q = new Quaternion();
  const up = new Vector3(0, 1, 0);
  for (const far of [false, true]) {
    for (let variant = 0; variant < SHAPES.length; variant++) {
      const shape = SHAPES[variant];
      const mine = sites.filter((s) => s.variant === variant && isFar(s) === far);
      if (!shape || mine.length === 0) continue;
      const geometry = oakGeometry(shape, 101 + variant * 17, DETAIL[far ? "far" : tier]);
      await slicer.now();
      const mesh = new InstancedMesh(geometry, material, mine.length);
      mine.forEach((s, i) => {
        q.setFromAxisAngle(up, s.yaw);
        matrix.compose(new Vector3(s.x, s.y, s.z), q, new Vector3(s.scale, s.scale, s.scale));
        mesh.setMatrixAt(i, matrix);
      });
      mesh.computeBoundingSphere();
      mesh.castShadow = tier !== "low" && !far;
      mesh.receiveShadow = tier !== "low" && !far;
      mesh.name = `oaks-${variant}${far ? "-far" : ""}`;
      group.add(mesh);
    }
  }

  // Contact shade, every tier: a soft disc draped on the ground under each crown. Without
  // shadow maps (low) it also stretches away from the sun, standing in for the cast shadow.
  const disc = contactDisc(5, 22, tier === "low" ? 0.72 : 0.5);
  const discPos = disc.getAttribute("position");
  const discCol = disc.getAttribute("color");
  const discIndex = disc.index?.array ?? [];
  const positions: number[] = [];
  const colors: number[] = [];
  const index: number[] = [];
  const away = new Vector3(-SUN_DIR.x, 0, -SUN_DIR.z).normalize();
  for (const s of sites) {
    // Far trees have no shadow map (and are past its reach): the stretched disc is their shadow,
    // so from the air every crown sits on its own dark pool.
    const far = isFar(s);
    const flat = tier === "low" || far;
    const base = positions.length / 3;
    const reach = s.radius * (far ? 1.1 : 1.2);
    // A morning sun 24 degrees up throws a crown's shadow about twice its width.
    const cast = flat ? 1.0 : 0.12;
    const stretch = flat ? 2.0 : 1.1;
    const strength = far ? 1.2 : 1;
    for (let i = 0; i < discPos.count; i++) {
      let lx = discPos.getX(i) * reach;
      let lz = discPos.getZ(i) * reach;
      // Stretch along the away-from-sun axis.
      const along = lx * away.x + lz * away.z;
      lx += away.x * along * (stretch - 1) + away.x * s.radius * cast;
      lz += away.z * along * (stretch - 1) + away.z * s.radius * cast;
      const x = s.x + lx;
      const z = s.z + lz;
      positions.push(x, ground.height(x, z) + 0.06, z);
      colors.push(0, 0, 0, Math.min(discCol.getW(i) * strength, 0.9));
    }
    for (const k of discIndex) index.push(base + k);
    await slicer.step();
  }
  disc.dispose();
  const decalGeometry = new BufferGeometry();
  decalGeometry.setAttribute("position", new Float32BufferAttribute(positions, 3));
  decalGeometry.setAttribute("color", new Float32BufferAttribute(colors, 4));
  decalGeometry.setIndex(index);
  decalGeometry.computeBoundingSphere();
  const decals = new Mesh(
    decalGeometry,
    new MeshBasicMaterial({
      name: "lab-oak-contact",
      color: 0x000000,
      vertexColors: true,
      transparent: true,
      depthWrite: false,
      side: DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -4,
    }),
  );
  decals.name = "oak-contact";
  decals.renderOrder = 1;
  group.add(decals);
  return group;
}
