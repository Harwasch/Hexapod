/**
 * California oaks: valley oaks (broad, spreading), blue oaks (smaller, rounder, grey-green) and a
 * lopsided wide one. Short trunks fork into crooked limbs, each carrying its own leaf mass: a
 * crown of separate, uneven masses with gaps that show the wood and the sky, not one dome.
 * Each species is grown from a couple of seeds, and every tree is stretched, leaned and tinted
 * on its own, so no two neighbours match.
 *
 * They grow outside the swath, gathered along the gullies and the creek where the ground holds
 * water, with a few small ones along the swath's lower edge for the ground-level views.
 */
import {
  BufferGeometry,
  Color,
  DataTexture,
  DoubleSide,
  Euler,
  Float32BufferAttribute,
  Group,
  IcosahedronGeometry,
  InstancedMesh,
  LinearFilter,
  LinearMipmapLinearFilter,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Quaternion,
  RGBAFormat,
  UnsignedByteType,
  Vector3,
  type WebGLProgramParametersWithUniforms,
} from "three";
import { LAB_GLSL, SUN_DIR } from "./atmosphere";
import type { Tier } from "./contracts";
import type { Ground, Oakish, Slicer } from "./ground";
import { contactDisc, GeometryBuilder, labPixel, limb, swayShader } from "./kit";
import { clamp, fbm, noise, random, smooth } from "./noise";
import { SWATH, wetness } from "./terrain";

interface Shape {
  /** Crown half-width, crown height, height of the crown's lowest edge, trunk radius, fork height. */
  radius: number;
  height: number;
  base: number;
  trunk: number;
  fork: number;
  /** Leaf masses around the rim (a range), and over the middle. */
  masses: readonly [number, number];
  crown: number;
  /** A rim mass's distance out and its radius, in crown half-widths. */
  reach: number;
  size: number;
  /** A mass's height over its width (oak masses are flat-bottomed domes). */
  flat: number;
  /** How much one side of the crown outgrows the other (0 symmetric). */
  lopsided: number;
  /** How far the rim masses hang below the middle ones, in crown heights. */
  droop: number;
  leaf: string;
  bark: string;
}

export const SHAPES: Shape[] = [
  // Valley oak: broad, heavy limbs reaching out to separate drooping masses.
  {
    radius: 7.6,
    height: 7.2,
    base: 2.1,
    trunk: 0.68,
    fork: 1.9,
    masses: [7, 9],
    crown: 1,
    reach: 0.7,
    size: 0.22,
    flat: 0.52,
    lopsided: 0.22,
    droop: 0.16,
    leaf: "#6c7a42",
    bark: "#857e74",
  },
  // Blue oak: smaller, more compact, blue-grey, a few crooked limbs.
  {
    radius: 4.7,
    height: 5.8,
    base: 1.8,
    trunk: 0.44,
    fork: 1.5,
    masses: [5, 6],
    crown: 1,
    reach: 0.6,
    size: 0.29,
    flat: 0.64,
    lopsided: 0.18,
    droop: 0.05,
    leaf: "#7d8664",
    bark: "#918c83",
  },
  // A wide, lopsided valley oak, grown out toward open ground.
  {
    radius: 8.8,
    height: 6.4,
    base: 2.0,
    trunk: 0.72,
    fork: 1.7,
    masses: [8, 10],
    crown: 1,
    reach: 0.72,
    size: 0.2,
    flat: 0.5,
    lopsided: 0.42,
    droop: 0.2,
    leaf: "#717d47",
    bark: "#7d766b",
  },
];

/** Different trees grown per species (seeds), by tier: each one more draw call pair. */
export const FORMS: Record<Tier | "far", number> = { high: 2, mid: 2, low: 1, far: 1 };

interface Detail {
  /** Leaf clumps over all the masses' shells (0: each mass is its core and sprays). */
  shell: number;
  /** Icosahedron subdivision per clump (the sprays draw the outline, so 0 does). */
  detail: number;
  radial: number;
  /** Bends per limb. */
  bends: number;
  twigs: number;
  /** Leaf-cluster cards around each shell clump: the crown's soft, leafy outline. */
  cards: number;
}

export const DETAIL: Record<Tier | "far", Detail> = {
  high: { shell: 140, detail: 0, radial: 9, bends: 3, twigs: 2, cards: 7 },
  mid: { shell: 96, detail: 0, radial: 7, bends: 2, twigs: 1, cards: 5 },
  low: { shell: 56, detail: 0, radial: 6, bends: 2, twigs: 1, cards: 4 },
  // Hundreds of metres out a tree is a few pixels: each mass is one core under a few sprays.
  far: { shell: 0, detail: 0, radial: 4, bends: 1, twigs: 0, cards: 4 },
};

/** Oaks farther than this from the swath's centre use the far geometry. */
const FAR = 230;

/** A leaf mass: an ellipsoid, flatter underneath, at the end of a limb. */
interface Mass {
  c: Vector3;
  /** Half-width across, and along the way it grows out (ax, az: that way, level). */
  r: number;
  long: number;
  ax: number;
  az: number;
  /** Half-height over and under the centre. */
  up: number;
  down: number;
  tint: number;
}

/** Where p sits in a mass: below 1 inside, 1 on its surface. */
function massDepth(m: Mass, p: Vector3): number {
  const dx = p.x - m.c.x;
  const dz = p.z - m.c.z;
  const dy = p.y - m.c.y;
  const h = dy >= 0 ? m.up : m.down;
  return Math.hypot((dx * m.ax + dz * m.az) / m.long, dy / h, (dz * m.ax - dx * m.az) / m.r);
}

/** The outward normal of a mass's surface near p. */
function massNormalAt(m: Mass, p: Vector3, out: Vector3): Vector3 {
  const dx = p.x - m.c.x;
  const dz = p.z - m.c.z;
  const dy = p.y - m.c.y;
  const h = dy >= 0 ? m.up : m.down;
  const a = (dx * m.ax + dz * m.az) / (m.long * m.long);
  const t = (dz * m.ax - dx * m.az) / (m.r * m.r);
  return out.set(m.ax * a - m.az * t, dy / (h * h), m.az * a + m.ax * t).normalize();
}

/** A point on a mass's surface: (cos a · s, u, sin a · s) on the unit sphere, scaled by k. */
function massPoint(m: Mass, a: number, s: number, u: number, k: number, out: Vector3): Vector3 {
  const along = Math.cos(a) * s * m.long * k;
  const across = Math.sin(a) * s * m.r * k;
  return out.set(
    m.c.x + m.ax * along - m.az * across,
    m.c.y + u * (u >= 0 ? m.up : m.down) * k,
    m.c.z + m.az * along + m.ax * across,
  );
}

/**
 * The crown as a handful of leaf masses: a ring of them at the ends of the heavy limbs, spaced
 * unevenly and grown bigger on one side, and one or two over the middle. Gaps between them show
 * the limbs and the sky, and from above each mass shades as its own dome.
 */
function crownMasses(shape: Shape, next: () => number): Mass[] {
  const { radius: R, height: H, base } = shape;
  const [lo, hi] = shape.masses;
  const count = lo + Math.floor(next() * (hi - lo + 1));
  const bias = next() * Math.PI * 2;
  const lop = shape.lopsided * (0.6 + next() * 0.8);
  const start = next() * Math.PI * 2;
  const masses: Mass[] = [];
  const add = (x: number, y: number, z: number, r: number, stretch: number) => {
    const up = r * shape.flat * (0.9 + next() * 0.25);
    // Longer the way its branch grows out, narrower across: masses, not puffballs.
    const e = Math.sqrt(stretch);
    const d = Math.hypot(x, z);
    const a = d > 0.05 * R ? Math.atan2(z, x) : next() * Math.PI * 2;
    masses.push({
      c: new Vector3(x, y, z),
      r: r / e,
      long: r * e,
      ax: Math.cos(a),
      az: Math.sin(a),
      up,
      down: up * 0.55,
      tint: 0.9 + next() * 0.2,
    });
  };
  // Two rings: the rim, low and far out, and an inner one higher up, in the rim's gaps.
  const inner = Math.round(count * 0.5);
  for (let i = 0; i < count + inner; i++) {
    const rim = i < count;
    const slot = rim ? i : i - count + 0.5;
    const n = rim ? count : inner;
    const a = start + ((slot + (next() - 0.5) * 0.8) / n) * Math.PI * 2;
    const side = 1 + lop * Math.cos(a - bias);
    const out = rim ? 0.8 + next() * 0.35 : 0.4 + next() * 0.2;
    const d = R * shape.reach * out * side;
    const r = R * shape.size * 1.18 * (0.7 + next() * 0.6) * (0.8 + 0.2 * side) * (rim ? 1 : 1.15);
    // Rim masses sit lower than the middle; long low limbs hang lower still.
    const y =
      base + H * (0.5 - shape.droop * (d / R) - (rim ? 0.08 : 0)) + (next() - 0.5) * H * 0.2;
    add(Math.cos(a) * d, y, Math.sin(a) * d, r, rim ? 1.25 + next() * 0.4 : 1 + next() * 0.3);
  }
  for (let i = 0; i < shape.crown; i++) {
    const a = bias + (next() - 0.5) * 2.4;
    const d = R * (0.08 + next() * 0.22);
    const r = R * shape.size * (0.95 + next() * 0.35);
    add(Math.cos(a) * d, base + H * (0.62 + next() * 0.1), Math.sin(a) * d, r, 1 + next() * 0.3);
  }
  // Fit the outline to the shape's radius and height (placement, shade and shadows use them).
  let reach = 0;
  let top = 0;
  for (const m of masses) {
    reach = Math.max(reach, Math.hypot(m.c.x, m.c.z) + m.long);
    top = Math.max(top, m.c.y + m.up);
  }
  const k = R / Math.max(reach, 1e-3);
  const v = H / Math.max(top - base, 1e-3);
  for (const m of masses) {
    m.c.x *= k;
    m.c.z *= k;
    m.r *= k;
    m.long *= k;
    m.c.y = base + (m.c.y - base) * v;
    m.up *= v;
    m.down *= v;
  }
  return masses;
}

interface OakGeometry {
  solid: BufferGeometry;
  cards: BufferGeometry | null;
}

/** Synchronous geometry for measurements and callers that do not run on the page. */
export function oakGeometry(shape: Shape, seed: number, level: Detail): OakGeometry {
  const build = growOak(shape, seed, level);
  let chunk = build.next();
  while (!chunk.done) chunk = build.next();
  return chunk.value;
}

/** Same seeded operations and vertex order, with a task budget between limbs and clumps. */
export async function oakGeometrySliced(
  shape: Shape,
  seed: number,
  level: Detail,
  slicer: Slicer,
): Promise<OakGeometry> {
  const build = growOak(shape, seed, level);
  let chunk = build.next();
  while (!chunk.done) {
    await slicer.step();
    chunk = build.next();
  }
  return chunk.value;
}

function* growOak(shape: Shape, seed: number, level: Detail): Generator<void, OakGeometry> {
  const next = random(seed);
  const { shell, detail, radial, bends, twigs, cards } = level;
  const builder = new GeometryBuilder();
  const { radius: R, height: H, base } = shape;
  const masses = crownMasses(shape, next);
  const center = new Vector3(0, base + H * 0.42, 0);
  const half = new Vector3(R, H * 0.55, R);
  const leaf = new Color(shape.leaf);
  // Shade toward a warm olive-black, not blue: a crown in shade against dry grass.
  const leafTop = new Color(shape.leaf).lerp(new Color("#c4c592"), 0.38);
  const leafDeep = new Color(shape.leaf).lerp(new Color("#2f301e"), 0.4);
  const bark = new Color(shape.bark);
  const tmp = new Vector3();
  const rel = new Vector3();
  const crownNormal = new Vector3();
  const massNormal = new Vector3();

  // Wood: a short thick trunk with a flared foot, leaning toward the bigger side, splitting into
  // crooked limbs, one out to each leaf mass, with twigs into it.
  const shadeBark: (p: Vector3, n: Vector3, c: Color) => void = (p, _n, c) => {
    c.copy(bark).multiplyScalar(0.62 + 0.38 * smooth(-0.2, 2.5, p.y));
  };
  let mx = 0;
  let mz = 0;
  for (const m of masses) {
    mx += m.c.x * m.r * m.r;
    mz += m.c.z * m.r * m.r;
  }
  const lean = new Vector3(mx, 0, mz).normalize().multiplyScalar(R * 0.07);
  const forkPoint = new Vector3(
    lean.x + (next() - 0.5) * 0.4,
    shape.fork * (0.9 + next() * 0.25),
    lean.z + (next() - 0.5) * 0.4,
  );
  {
    const knee = new Vector3(forkPoint.x * 0.4, forkPoint.y * 0.45, forkPoint.z * 0.4);
    const [g0, m0] = limb(new Vector3(0, -0.7, 0), knee, shape.trunk * 1.1, shape.trunk, radial);
    builder.add(g0, m0, shadeBark);
    const [g1, m1] = limb(knee, forkPoint, shape.trunk, shape.trunk * 0.86, radial);
    builder.add(g1, m1, shadeBark);
    // Root flare, narrowing into the trunk rather than ending in a collar.
    const [g2, m2] = limb(
      new Vector3(0, -0.4, 0),
      new Vector3(knee.x * 0.5, 0.75, knee.z * 0.5),
      shape.trunk * 1.42,
      shape.trunk * 0.98,
      radial,
    );
    builder.add(g2, m2, shadeBark);
  }
  // A crooked limb in a few straight pieces, tapering; a long one sags below the straight line
  // (leaves level, then climbs). Returns its last radius.
  const to = new Vector3();
  const from = new Vector3();
  const crooked = (a: Vector3, b: Vector3, r0: number, r1: number, sag: number, wiggle: number) => {
    from.copy(a);
    let ra = r0;
    for (let k = 1; k <= bends; k++) {
      const f = k / bends;
      to.lerpVectors(a, b, f);
      if (k < bends) {
        to.y -= sag * Math.sin(Math.PI * f);
        to.x += (next() - 0.5) * wiggle;
        to.z += (next() - 0.5) * wiggle;
      }
      const rb = r0 + (r1 - r0) * f;
      const [g, m] = limb(from, to, ra, rb, Math.max(radial - 2, 4));
      builder.add(g, m, shadeBark);
      from.copy(to);
      ra = rb;
    }
  };
  // Two to four heavy limbs, each to a run of neighbouring masses around the crown, splitting
  // there into a branch per mass: the wood reads as a tree's, not a bundle of sticks.
  const ring = masses
    .map((m) => ({ m, a: Math.atan2(m.c.z - forkPoint.z, m.c.x - forkPoint.x) }))
    .sort((p, q) => p.a - q.a);
  const heavy = Math.min(ring.length, Math.max(2, Math.round(ring.length / 3.2)));
  const shift = Math.floor(next() * ring.length);
  const joint = new Vector3();
  const end = new Vector3();
  for (let h = 0; h < heavy; h++) {
    const group: Mass[] = [];
    for (let i = 0; i < ring.length; i++) {
      const at = ring[(i + shift) % ring.length];
      if (at && Math.floor((i * heavy) / ring.length) === h) group.push(at.m);
    }
    if (group.length === 0) continue;
    let gx = 0;
    let gy = 0;
    let gz = 0;
    for (const m of group) {
      gx += m.c.x / group.length;
      gy += m.c.y / group.length;
      gz += m.c.z / group.length;
    }
    // Where the heavy limb splits: partway out and up toward its masses, under their bellies.
    const split = 0.42 + next() * 0.2;
    joint.set(
      forkPoint.x + (gx - forkPoint.x) * split,
      forkPoint.y + (gy - forkPoint.y) * (split * 0.75),
      forkPoint.z + (gz - forkPoint.z) * split,
    );
    const outH = Math.hypot(joint.x - forkPoint.x, joint.z - forkPoint.z) / R;
    const rHeavy = shape.trunk * (0.55 + (0.1 * group.length) / 3);
    const rJoint = rHeavy * 0.66;
    crooked(forkPoint, joint, rHeavy, rJoint, H * 0.05 * outH, R * 0.08);
    yield;
    const rSplit = joint.clone();
    for (const m of group) {
      // Into the mass's lower middle: the branch shows below and between the masses.
      end.set(m.c.x * 0.9, m.c.y - m.down * 0.3, m.c.z * 0.9);
      const out = Math.hypot(end.x - rSplit.x, end.z - rSplit.z) / R;
      const rb = rJoint * (0.62 + 0.18 * next()) * Math.min(1, 1.4 / Math.sqrt(group.length));
      crooked(rSplit, end, rb, rb * 0.4 + 0.03, H * 0.06 * out, R * 0.1);
      for (let k = 0; k < twigs; k++) {
        const a = next() * Math.PI * 2;
        const tip = new Vector3(
          m.c.x + Math.cos(a) * m.r * 0.8,
          m.c.y + (next() - 0.6) * m.up * 0.8,
          m.c.z + Math.sin(a) * m.r * 0.8,
        );
        const [tg, tm] = limb(end, tip, rb * 0.25 + 0.02, 0.025, 4);
        builder.add(tg, tm, shadeBark);
      }
    }
  }

  // Leaves: clumps over each mass's shell, a dark core inside it. A clump keeps a little of its
  // own roundness, but its shading is mostly its mass's (a lit dome, a dark belly) and a little
  // the crown's, and the seams where masses meet are dark.
  const lump = seed * 7.13;
  const shadeLeaf =
    (blobCenter: Vector3, r: number, mass: Mass, tint: number) =>
    (p: Vector3, n: Vector3, c: Color) => {
      tmp.copy(p).sub(blobCenter).normalize();
      const bump =
        noise(tmp.x * 2.1 + tmp.z * 1.3 + lump, tmp.y * 2.3 + tmp.z * 1.7) * 0.2 +
        noise(tmp.x * 5.3 + lump, tmp.y * 4.9 - tmp.z * 5.1) * 0.1;
      p.addScaledVector(tmp, bump * r);
      massNormalAt(mass, p, massNormal);
      crownNormal.copy(p).sub(center).divide(half).divide(half).normalize();
      n.copy(tmp)
        .multiplyScalar(0.32)
        .addScaledVector(massNormal, 0.5)
        .addScaledVector(crownNormal, 0.18)
        .normalize();
      rel.copy(p).sub(center).divide(half);
      // Seams: how close another mass's surface comes.
      let seam = 0;
      for (const o of masses) {
        if (o !== mass) seam = Math.max(seam, 1 - smooth(0.95, 1.45, massDepth(o, p)));
      }
      const depth = massDepth(mass, p);
      const under = 0.35 + 0.65 * smooth(-0.8, 0.5, massNormal.y * 0.7 + rel.y * 0.3);
      const inner = 0.4 + 0.6 * smooth(0.55, 0.98, depth);
      // Up-facing, not sun-facing: every tree is turned (yaw) after this bake, so a baked sun
      // side would point anywhere. The light itself picks out the sun side.
      const lit = smooth(0.1, 0.85, n.y * 0.67);
      c.copy(leafDeep).lerp(leaf, under * inner * (1 - 0.55 * seam));
      c.lerp(leafTop, lit * 0.55 * smooth(0.75, 1.0, depth) * (1 - seam));
      c.multiplyScalar(mass.tint * tint);
    };
  const card = {
    positions: [] as number[],
    normals: [] as number[],
    colors: [] as number[],
    uvs: [] as number[],
    leaf: [] as number[],
  };
  const cardIndex: number[] = [];
  const corner = new Vector3();
  const cn = new Vector3();
  const cc = new Color();
  const dir = new Vector3();
  const tu = new Vector3();
  const tv = new Vector3();
  const out = new Vector3();
  // Subdivision is identical for every clump; clone its buffers instead of rebuilding it.
  const clumps = new Map<number, IcosahedronGeometry>();
  const addClump = (
    mass: Mass,
    at: Vector3,
    r: number,
    flat: number,
    d: number,
    sprays: number,
  ) => {
    let template = clumps.get(d);
    if (!template) {
      template = new IcosahedronGeometry(1, d);
      clumps.set(d, template);
    }
    const g = new BufferGeometry().copy(template);
    const q = new Quaternion().setFromEuler(new Euler(next() * 3, next() * 3, next() * 3));
    // The solid core sits a little inside the cards, which draw the outline.
    const core = sprays > 0 ? 0.74 : 1;
    const m = new Matrix4().compose(at, q, new Vector3(r * core, r * flat * core, r * core));
    const tint = 0.92 + next() * 0.16;
    // Under leaf sprays the core is the shade between them: darker, so the sprays stand out.
    builder.add(g, m, shadeLeaf(at.clone(), r, mass, tint * (sprays > 0 ? 0.52 : 0.45)), 1);
    if (sprays === 0) return;
    // Cards on the clump's outer side (out of its mass), each turned at random: up close they
    // are sprays of leaves, from afar a soft, broken edge with light through it.
    out.copy(at).sub(mass.c);
    // (A far tree's core is the mass itself: its sprays face up and out from the trunk.)
    if (massDepth(mass, at) < 0.5) out.set(mass.ax, 1, mass.az).normalize();
    else massNormalAt(mass, at, out);
    const shade = shadeLeaf(at.clone(), r, mass, tint);
    // Sprays on the crown's open sides reach further out: a ragged edge with sky through it.
    const rimward = smooth(0.2, 0.8, Math.hypot(out.x, out.z)) * (sprays > 0 ? 1 : 0);
    for (let k = 0; k < sprays; k++) {
      do {
        dir.set(next() * 2 - 1, next() * 2 - 1, next() * 2 - 1);
      } while (dir.lengthSq() > 1 || dir.lengthSq() < 0.05);
      dir.normalize();
      if (dir.dot(out) < 0) dir.addScaledVector(out, -2 * dir.dot(out));
      const mid = at.clone().addScaledVector(dir, r * (0.8 + next() * (0.4 + 0.4 * rimward)));
      const size = r * (1.1 + next() * 0.6);
      tu.set(-dir.z, 0, dir.x);
      if (tu.lengthSq() < 1e-4) tu.set(1, 0, 0);
      tu.normalize();
      tv.crossVectors(dir, tu).normalize();
      const roll = next() * Math.PI * 2;
      const cu = tu.clone().multiplyScalar(Math.cos(roll)).addScaledVector(tv, Math.sin(roll));
      const cv = new Vector3().crossVectors(dir, cu);
      const base0 = card.positions.length / 3;
      for (const [su, sv] of [
        [0, 0],
        [1, 0],
        [1, 1],
        [0, 1],
      ] as const) {
        corner
          .copy(mid)
          .addScaledVector(cu, (su - 0.5) * size)
          .addScaledVector(cv, (sv - 0.5) * size);
        cn.copy(dir);
        shade(corner, cn, cc);
        card.positions.push(corner.x, corner.y, corner.z);
        card.normals.push(cn.x, cn.y, cn.z);
        card.colors.push(cc.r, cc.g, cc.b);
        card.uvs.push(su, sv);
        card.leaf.push(1);
      }
      cardIndex.push(base0, base0 + 1, base0 + 2, base0, base0 + 2, base0 + 3);
    }
  };
  // Shell clumps shared out by each mass's surface, on a jittered spiral over its dome and the
  // edge of its flat belly; any that would sit inside a neighbour are left out.
  const area = masses.map(
    (m) => Math.sqrt(m.r * m.long) * (Math.sqrt(m.r * m.long) + m.up + m.down * 0.5),
  );
  const total = area.reduce((s, a) => s + a, 0);
  const golden = Math.PI * (3 - Math.sqrt(5));
  const at = new Vector3();
  for (const [mi, mass] of masses.entries()) {
    const n = shell > 0 ? Math.max(4, Math.round((shell * (area[mi] ?? 0)) / total)) : 0;
    // Clumps sized to close the shell: about the spacing between them, a bit over.
    const flat = Math.sqrt(mass.r * mass.long);
    const spacing = Math.sqrt((4 * Math.PI * flat * (flat + mass.up) * 0.5) / Math.max(n, 1));
    const turn = next() * Math.PI * 2;
    for (let i = 0; i < n; i++) {
      const f = (i + 0.5) / n;
      const u = clamp(1 - f * 1.7 + (next() - 0.5) * 0.1, -0.7, 1);
      const s = Math.sqrt(Math.max(0, 1 - u * u));
      const a = turn + i * golden + (next() - 0.5) * 0.5;
      const k = 0.86 + next() * 0.12;
      massPoint(mass, a, s, u, k, at);
      if (masses.some((o) => o !== mass && massDepth(o, at) < 0.8)) continue;
      // A few left out over the top and sides: notches in the outline, holes into the shade.
      if (u > -0.25 && next() < 0.26) continue;
      const size = spacing * (0.55 + next() * 0.2) * (u < -0.2 ? 0.85 : 1);
      addClump(mass, at.clone(), size, 0.85, detail, cards);
      yield;
    }
    // The mass's dark heart: never see-through, the gaps are between masses. It carries a few
    // sprays of its own (seen through the shell's gaps it is leaves in shade, not a dark
    // polyhedron). With no shell (far trees) it is the whole mass, under its own sprays.
    addClump(
      mass,
      mass.c.clone().setY(mass.c.y - mass.down * 0.1),
      flat * (n > 0 ? 0.6 : 1),
      (mass.up + mass.down) / (2 * flat),
      // Rounder than the shell's cores: the notches look straight down onto it.
      n > 0 ? 1 : 0,
      n > 0 ? Math.ceil(cards / 2) : cards,
    );
    yield;
  }
  for (const template of clumps.values()) template.dispose();
  const solid = builder.build();
  yield;
  if (cardIndex.length === 0) return { solid, cards: null };
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute(card.positions, 3));
  geometry.setAttribute("normal", new Float32BufferAttribute(card.normals, 3));
  geometry.setAttribute("color", new Float32BufferAttribute(card.colors, 3));
  geometry.setAttribute("uv", new Float32BufferAttribute(card.uvs, 2));
  geometry.setAttribute("aLeaf", new Float32BufferAttribute(card.leaf, 1));
  geometry.setIndex(cardIndex);
  geometry.computeBoundingSphere();
  return { solid, cards: geometry };
}

/**
 * A spray of small oak leaves, 128 px, white on a mid grey (vertex colours tint it): RGB is
 * set everywhere, under the leaves and between them, so mipmaps never pull in a dark fringe.
 * Mipmapped: far off the spray averages to its coverage instead of sparkling.
 */
function leafTexture(): DataTexture {
  const S = 128;
  const next = random(404);
  const data = new Uint8Array(S * S * 4);
  const alpha = new Float32Array(S * S);
  const tone = new Float32Array(S * S).fill(0.85);
  for (let l = 0; l < 46; l++) {
    // Leaves inside a soft disc, denser toward its middle.
    const rr = 0.42 * Math.sqrt(next());
    const ra = next() * Math.PI * 2;
    const cx = 0.5 + Math.cos(ra) * rr;
    const cy = 0.5 + Math.sin(ra) * rr;
    const len = 0.07 + next() * 0.07;
    const wid = len * (0.42 + next() * 0.16);
    const ang = next() * Math.PI;
    const ca = Math.cos(ang);
    const sa = Math.sin(ang);
    const t = 0.55 + next() * 0.75;
    const x0 = Math.max(0, Math.floor((cx - len) * S));
    const x1 = Math.min(S - 1, Math.ceil((cx + len) * S));
    const y0 = Math.max(0, Math.floor((cy - len) * S));
    const y1 = Math.min(S - 1, Math.ceil((cy + len) * S));
    for (let y = y0; y <= y1; y++) {
      for (let x = x0; x <= x1; x++) {
        const px = (x + 0.5) / S - cx;
        const py = (y + 0.5) / S - cy;
        const u = (px * ca + py * sa) / len;
        const v = (-px * sa + py * ca) / wid;
        // Lobed edge (oak), antialiased over about a texel.
        const lobe = 1 + 0.12 * Math.cos(u * 9);
        const d = Math.sqrt(u * u + v * v * lobe) - 1;
        const a = clamp(0.5 - (d * len * S) / 1.2);
        const k = y * S + x;
        if (a > (alpha[k] ?? 0) * 0.6) tone[k] = t * (0.85 + 0.15 * (1 - Math.abs(v)));
        alpha[k] = Math.max(alpha[k] ?? 0, a);
      }
    }
  }
  for (let k = 0; k < S * S; k++) {
    const g = Math.round(clamp(tone[k] ?? 0.85) * 255);
    data[k * 4] = g;
    data[k * 4 + 1] = g;
    data[k * 4 + 2] = g;
    data[k * 4 + 3] = Math.round((alpha[k] ?? 0) * 255);
  }
  const texture = new DataTexture(data, S, S, RGBAFormat, UnsignedByteType);
  texture.generateMipmaps = true;
  texture.minFilter = LinearMipmapLinearFilter;
  texture.magFilter = LinearFilter;
  texture.anisotropy = 4;
  texture.needsUpdate = true;
  return texture;
}

/**
 * A solid core of clumps, no noise-cut holes (they crawl as the camera moves), and around it
 * leaf-spray cards: a mipmapped texture whose alpha edge is sharpened to a pixel and resolved
 * by MSAA (alpha-to-coverage), its coverage kept up in the small mips so a far crown doesn't
 * thin or sparkle. Every procedural detail is band-limited: an octave fades out before it gets
 * finer than about two pixels. The thin outer leaves glow with the light through them.
 *
 * `cards` is the leaf texture for the card material, or null for the core; `msaa` says whether
 * alpha-to-coverage is available (without it the cards fall back to a plain alpha test).
 */
function oakMaterial(cards: DataTexture | null, msaa: boolean): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    name: cards ? "lab-oak-cards" : "lab-oak",
    vertexColors: true,
    roughness: 0.88,
    metalness: 0,
    ...(cards ? { map: cards, alphaTest: 0.5, alphaToCoverage: msaa, side: DoubleSide } : {}),
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    swayShader(shader, "max(transformed.y - 2.5, 0.0) * 0.012 * aLeaf");
    shader.uniforms.uLabPixel = labPixel;
    shader.fragmentShader = shader.fragmentShader
      .replace(
        "#include <common>",
        `#include <common>
        ${LAB_GLSL}
        uniform float uLabPixel;
        /** 1 for an octave of frequency f (per metre) well above the pixel footprint, 0 near it. */
        float labBand(float f, float footprint) {
          return 1.0 - smoothstep(0.18, 0.42, f * footprint);
        }`,
      )
      .replace(
        "#include <map_fragment>",
        `#include <map_fragment>
        #ifdef USE_MAP
        {
          // Mipmaps average the alpha down, so a far card would thin away: scale it back up
          // with the mip level the texture is read at.
          vec2 labDx = dFdx(vMapUv * 128.0);
          vec2 labDy = dFdy(vMapUv * 128.0);
          float labMip = max(0.0, 0.5 * log2(max(dot(labDx, labDx), dot(labDy, labDy))));
          diffuseColor.a *= 1.0 + labMip * 0.3;
          // A spray seen edge-on is a dark streak (a spike off the crown): fade it out. The
          // face's own normal, from derivatives, is flat over the card, so this can't crawl.
          vec3 labFace = normalize(cross(dFdx(vViewPosition), dFdy(vViewPosition)));
          diffuseColor.a *= smoothstep(0.06, 0.32, abs(dot(labFace, normalize(vViewPosition))));
        }
        #endif`,
      )
      .replace(
        "#include <normal_fragment_begin>",
        `#include <normal_fragment_begin>
        // Both faces of a leaf card take the crown's normal: a card seen from behind is lit
        // like its neighbours, not a dark sliver.
        normal = normalize(vNormal);
        nonPerturbedNormal = normal;`,
      )
      .replace(
        "#include <normal_fragment_maps>",
        `#include <normal_fragment_maps>
        // Metres per pixel here, continuous per pixel (derivatives are constant over 2x2
        // pixel quads, and anything driven by them shows as blocks).
        float labFoot = uLabPixel * length(vViewPosition);
        float labFacing = abs(dot(normal, normalize(vViewPosition)));
        if (vLabLeaf > 0.5) {
          // Leaf clusters a hand or two across catch the light on their own: the normal is
          // tipped by smooth vector noise, each octave leaving before it can alias.
          vec3 p1 = vLabWorld * 2.2;
          vec3 p2 = vLabWorld * 5.7 + 3.1;
          vec3 j = (vec3(labNoise(p1), labNoise(p1 + 17.3), labNoise(p1 + 31.7)) - 0.5) * 0.7 * labBand(2.2, labFoot)
            + (vec3(labNoise(p2), labNoise(p2 + 17.3), labNoise(p2 + 31.7)) - 0.5) * 0.5 * labBand(5.7, labFoot);
          normal = normalize(normal + (mat3(viewMatrix) * j));
        }`,
      )
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>
        {
          // Light and dark leaf clusters, gentle and band-limited (strong ones read as camouflage).
          float labFootC = uLabPixel * length(vViewPosition);
          float n = (labNoise(vLabWorld * 1.3) - 0.5) * 0.5
            + (labNoise(vLabWorld * 4.2 + 5.0) - 0.5) * 0.35 * labBand(4.2, labFootC)
            + (labNoise(vLabWorld * 10.0 + 9.0) - 0.5) * 0.25 * labBand(10.0, labFootC);
          diffuseColor.rgb *= mix(1.0, 1.0 + n * 0.5, vLabLeaf);
        }`,
      )
      .replace(
        "#include <emissivemap_fragment>",
        `#include <emissivemap_fragment>
        if (vLabLeaf > 0.5) {
          // Light through the leaves: strongest looking toward the sun, and at the crown's
          // thin outer edge, where the sun reaches through from the side.
          vec3 labView = normalize(vLabWorld - cameraPosition);
          float labTo = max(dot(labView, LAB_SUN_DIR), 0.0);
          float labEdge = pow(1.0 - labFacing, 2.0);
          float labSide = 0.25 + 0.75 * labTo * labTo;
          totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * (pow(labTo, 6.0) * 0.5 + labEdge * labSide * 0.3);
        }`,
      );
  };
  material.customProgramCacheKey = () => `lab-oak-${cards ? 1 : 0}-${msaa ? 1 : 0}`;
  return material;
}

export interface OakSite extends Oakish {
  y: number;
  scale: number;
  yaw: number;
  /** Species (SHAPES), and which of its grown forms. */
  variant: number;
  form: number;
  /** Width and height over the form's (each tree its own build), lean (radians) and its heading. */
  wide: number;
  tall: number;
  lean: number;
  leanTo: number;
  /** Leaf colour: brightness and warm (+) or cool (-) cast. */
  tone: number;
  warm: number;
}

const COUNT: Record<Tier, number> = { high: 150, mid: 100, low: 60 };
const FAR_COUNT: Record<Tier, number> = { high: 420, mid: 300, low: 160 };

const isFar = (s: { x: number; z: number }) => Math.hypot(s.x, s.z - 20) > FAR;

/** Distance from a point to the swath rectangle (0 inside). */
const toSwath = (x: number, z: number) =>
  Math.hypot(Math.max(SWATH.x0 - x, x - SWATH.x1, 0), Math.max(SWATH.z0 - z, z - SWATH.z1, 0));

export function placeOaks(tier: Tier, ground: Ground): OakSite[] {
  const next = random(31);
  // Each tree's own build from a second stream, so the groves stand where they always have.
  const vary = random(733);
  const sites: OakSite[] = [];
  const fits = (x: number, z: number, radius: number, edge = false) => {
    if (!edge && toSwath(x, z) < radius + 3) return false;
    if (edge && z < SWATH.z1 + radius * 0.85) return false;
    return sites.every((s) => Math.hypot(s.x - x, s.z - z) > (s.radius + radius) * 0.72);
  };
  const add = (x: number, z: number, variant: number, scale: number) => {
    const shape = SHAPES[variant] ?? SHAPES[0];
    if (!shape) return;
    const far = isFar({ x, z });
    const forms = FORMS[far ? "far" : tier];
    // Uphill neighbours and slope push a crown downhill: lean that way, a little.
    const dx = ground.height(x + 2, z) - ground.height(x - 2, z);
    const dz = ground.height(x, z + 2) - ground.height(x, z - 2);
    const slope = Math.hypot(dx, dz) / 4;
    const downhill = Math.atan2(-dz, -dx);
    sites.push({
      x,
      z,
      y: ground.height(x, z) - 0.35,
      radius: shape.radius * scale,
      scale,
      yaw: next() * Math.PI * 2,
      variant,
      form: Math.min(forms - 1, Math.floor(vary() * forms)),
      wide: 0.9 + vary() * 0.22,
      tall: 0.84 + vary() * 0.3,
      lean: (0.02 + vary() * 0.05) * (1 + Math.min(slope * 3, 1)),
      leanTo: downhill + (vary() - 0.5) * 2.2,
      tone: 0.9 + vary() * 0.18,
      warm: vary() * 2 - 1,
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
  // Alpha-to-coverage needs MSAA, which every tier but low has (stage.ts).
  const msaa = tier !== "low";
  const material = oakMaterial(null, msaa);
  await slicer.now();
  const leaves = leafTexture();
  await slicer.now();
  const cardMaterial = oakMaterial(leaves, msaa);
  const matrix = new Matrix4();
  const q = new Quaternion();
  const up = new Vector3(0, 1, 0);
  const tilt = new Quaternion();
  const axis = new Vector3();
  const tone = new Color();
  const warm = new Color(1.04, 1.0, 0.9);
  const cool = new Color(0.94, 0.99, 1.05);
  for (const far of [false, true]) {
    const level = far ? "far" : tier;
    for (let variant = 0; variant < SHAPES.length; variant++) {
      for (let form = 0; form < FORMS[level]; form++) {
        const shape = SHAPES[variant];
        const mine = sites.filter(
          (s) => s.variant === variant && s.form === form && isFar(s) === far,
        );
        if (!shape || mine.length === 0) continue;
        const { solid, cards } = await oakGeometrySliced(
          shape,
          101 + variant * 17 + form * 1009,
          DETAIL[level],
          slicer,
        );
        await slicer.now();
        const mesh = new InstancedMesh(solid, material, mine.length);
        mine.forEach((s, i) => {
          // Turned, stretched, then leaned from the foot.
          axis.set(Math.sin(s.leanTo), 0, -Math.cos(s.leanTo));
          tilt.setFromAxisAngle(axis, s.lean);
          q.setFromAxisAngle(up, s.yaw).premultiply(tilt);
          matrix.compose(
            new Vector3(s.x, s.y, s.z),
            q,
            new Vector3(s.scale * s.wide, s.scale * s.tall, s.scale * s.wide),
          );
          mesh.setMatrixAt(i, matrix);
          tone
            .copy(s.warm > 0 ? warm : cool)
            .lerp(new Color(1, 1, 1), 1 - Math.abs(s.warm))
            .multiplyScalar(s.tone);
          mesh.setColorAt(i, tone);
        });
        mesh.computeBoundingSphere();
        if (cards) {
          // The leafy outline: same trees, no shadow (a card's shadow would be its square).
          const outline = new InstancedMesh(cards, cardMaterial, mine.length);
          outline.instanceMatrix.copy(mesh.instanceMatrix);
          outline.instanceColor = mesh.instanceColor;
          outline.computeBoundingSphere();
          outline.name = `oaks-${variant}-leaves`;
          group.add(outline);
        }
        mesh.castShadow = tier !== "low" && !far;
        // Crowns don't take the shadow map: at its texel size their own clumps' shadows fall as
        // hard-edged blotches (the camouflage look). Their shading is baked: the crown's depth,
        // its underside and its sun side, in the vertex colours.
        mesh.receiveShadow = false;
        mesh.name = `oaks-${variant}${far ? "-far" : ""}`;
        group.add(mesh);
      }
    }
  }

  // Contact shade, every tier: a soft disc draped on the ground under each crown. Without
  // shadow maps (low) it also stretches away from the sun, standing in for the cast shadow.
  const disc = contactDisc(4, 18, tier === "low" ? 0.72 : 0.5);
  const discPos = disc.getAttribute("position");
  const discCol = disc.getAttribute("color");
  const discIndex = disc.index?.array ?? [];
  const positions: number[] = [];
  const colors: number[] = [];
  const index: number[] = [];
  const away = new Vector3(-SUN_DIR.x, 0, -SUN_DIR.z).normalize();
  // The sun's slope: a point h metres up throws its shadow h / tan(elevation) downwind.
  const cot = Math.hypot(SUN_DIR.x, SUN_DIR.z) / Math.max(SUN_DIR.y, 0.05);
  const lobes = random(57);
  for (const s of sites) {
    // Far trees have no shadow map (and are past its reach): the stretched disc is their shadow,
    // so from the air every crown sits on its own dark pool.
    const far = isFar(s);
    const flat = tier === "low" || far;
    const base = positions.length / 3;
    const reach = s.radius * s.wide * (far ? 1.1 : 1.2);
    const shape = SHAPES[s.variant] ?? SHAPES[0];
    const scale = s.scale * s.tall;
    // The crown's shadow, projected: an ellipsoid of half-width r and half-height hh, its
    // middle `lift` up, falls lift·cot downwind and sqrt(r² + (hh·cot)²) long. With shadow
    // maps (near trees) the disc is only the contact shade under the crown.
    const lift = ((shape?.base ?? 2) + (shape?.height ?? 6) * 0.5) * scale;
    const hh = (shape?.height ?? 6) * 0.45 * scale;
    const r = s.radius * s.wide;
    const offset = flat ? lift * cot : s.radius * 0.12;
    const stretch = flat ? Math.hypot(r, hh * cot) / r : 1.1;
    const strength = far ? 1.2 : 1;
    // A crown is masses, not a dome: its pool is lobed, each tree its own way.
    const p1 = lobes() * Math.PI * 2;
    const p2 = lobes() * Math.PI * 2;
    const p3 = lobes() * Math.PI * 2;
    for (let i = 0; i < discPos.count; i++) {
      const dx = discPos.getX(i);
      const dz = discPos.getZ(i);
      const a = Math.atan2(dz, dx);
      const lobe =
        1 + 0.14 * Math.sin(3 * a + p1) + 0.09 * Math.sin(5 * a + p2) + 0.05 * Math.sin(7 * a + p3);
      let lx = dx * reach * lobe;
      let lz = dz * reach * lobe;
      // Stretch along the away-from-sun axis.
      const along = lx * away.x + lz * away.z;
      lx += away.x * along * (stretch - 1) + away.x * offset;
      lz += away.z * along * (stretch - 1) + away.z * offset;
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
      // One pass, not back then front: the decal is flat.
      forceSinglePass: true,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -4,
    }),
  );
  decals.name = "oak-contact";
  decals.renderOrder = 1;
  group.add(decals);
  group.userData.dispose = () => leaves.dispose();
  return group;
}
