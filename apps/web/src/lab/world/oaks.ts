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
import { contactDisc, GeometryBuilder, leafyEdges, limb, swayShader } from "./kit";
import { clamp, fbm, noise, random, smooth } from "./noise";
import { SWATH, wetness } from "./terrain";

interface Shape {
  /** Canopy half-width and height, crown base height, trunk radius and height. */
  radius: number;
  height: number;
  base: number;
  trunk: number;
  fork: number;
  /** Canopy centre offset along x (lopsided crowns). */
  shift: number;
  leaf: string;
  bark: string;
}

const SHAPES: Shape[] = [
  // Valley oak.
  {
    radius: 7.5,
    height: 6.6,
    base: 2.0,
    trunk: 0.6,
    fork: 2.0,
    shift: 0,
    leaf: "#4e6230",
    bark: "#5d554c",
  },
  // Blue oak.
  {
    radius: 4.6,
    height: 5.0,
    base: 1.5,
    trunk: 0.4,
    fork: 1.5,
    shift: 0,
    leaf: "#627055",
    bark: "#5f5953",
  },
  // A wide, lopsided valley oak.
  {
    radius: 8.6,
    height: 5.6,
    base: 1.9,
    trunk: 0.65,
    fork: 1.8,
    shift: 1.4,
    leaf: "#536532",
    bark: "#5b5249",
  },
];

interface Detail {
  blobs: number;
  fringe: number;
  detail: number;
  fringeDetail: number;
  radial: number;
  twigs: number;
}

const DETAIL: Record<Tier | "far", Detail> = {
  high: { blobs: 14, fringe: 20, detail: 2, fringeDetail: 1, radial: 8, twigs: 2 },
  mid: { blobs: 14, fringe: 18, detail: 1, fringeDetail: 0, radial: 6, twigs: 2 },
  low: { blobs: 10, fringe: 8, detail: 1, fringeDetail: 0, radial: 5, twigs: 1 },
  // Hundreds of metres out a tree is a few pixels: a handful of low blobs and a trunk.
  far: { blobs: 7, fringe: 5, detail: 0, fringeDetail: 0, radial: 4, twigs: 0 },
};

/** Oaks farther than this from the swath's centre use the far geometry. */
const FAR = 230;

function oakGeometry(shape: Shape, seed: number, level: Detail): BufferGeometry {
  const next = random(seed);
  const { blobs, fringe, detail, fringeDetail, radial, twigs } = level;
  const builder = new GeometryBuilder();
  const { radius: R, height: H, base, shift } = shape;
  const center = new Vector3(shift, base + H * 0.5, 0);
  const half = new Vector3(R, H * 0.5, R);
  const leaf = new Color(shape.leaf);
  const bark = new Color(shape.bark);
  const tmp = new Vector3();
  const crownNormal = new Vector3();

  // Wood: trunk to the fork, limbs out toward the crown, twigs toward its shell.
  const forkPoint = new Vector3(shift * 0.25 + (next() - 0.5) * 0.4, shape.fork, 0);
  const shadeBark: (p: Vector3, n: Vector3, c: Color) => void = (p, _n, c) => {
    c.copy(bark).multiplyScalar(0.55 + 0.45 * smooth(-0.2, 2.5, p.y));
  };
  {
    const [g, m] = limb(new Vector3(0, -0.6, 0), forkPoint, shape.trunk, shape.trunk * 0.8, radial);
    builder.add(g, m, shadeBark);
  }
  const limbs = 4 + Math.floor(next() * 2);
  for (let i = 0; i < limbs; i++) {
    const a = (i / limbs) * Math.PI * 2 + next() * 0.8;
    const reach = R * (0.45 + next() * 0.25);
    const end = new Vector3(
      center.x + Math.cos(a) * reach,
      base + H * (0.25 + next() * 0.3),
      Math.sin(a) * reach,
    );
    const [g, m] = limb(forkPoint, end, shape.trunk * 0.55, shape.trunk * 0.22, radial - 2);
    builder.add(g, m, shadeBark);
    for (let k = 0; k < twigs; k++) {
      const b = a + (next() - 0.5) * 1.4;
      const tip = new Vector3(
        center.x + Math.cos(b) * R * (0.75 + next() * 0.2),
        base + H * (0.35 + next() * 0.45),
        Math.sin(b) * R * (0.75 + next() * 0.2),
      );
      const [tg, tm] = limb(end, tip, shape.trunk * 0.2, 0.03, 4);
      builder.add(tg, tm, shadeBark);
    }
  }

  // Canopy.
  const lump = seed * 7.13;
  const shadeLeaf =
    (blobCenter: Vector3, r: number, tint: number) => (p: Vector3, n: Vector3, c: Color) => {
      // Lumps on the lumps: push each vertex out along its blob normal by noise.
      tmp.copy(p).sub(blobCenter).normalize();
      const bump =
        noise(tmp.x * 1.7 + tmp.z * 0.9 + lump, tmp.y * 1.9 + tmp.z * 1.3) * 0.22 +
        noise(tmp.x * 4.1 + lump, tmp.y * 3.7 - tmp.z * 4.3) * 0.08;
      p.addScaledVector(tmp, bump * r);
      // Bend the normal toward the crown's ellipsoid normal.
      crownNormal.copy(p).sub(center).divide(half).divide(half).normalize();
      n.copy(tmp).multiplyScalar(0.2).addScaledVector(crownNormal, 0.8).normalize();
      // Occlusion: dark underneath and deep inside the crown.
      const rel = tmp.copy(p).sub(center).divide(half);
      const depth = rel.length();
      const under = 0.32 + 0.68 * smooth(-0.95, 0.75, rel.y);
      const inner = 0.5 + 0.5 * smooth(0.35, 1.0, depth);
      c.copy(leaf).multiplyScalar(under * inner * tint);
    };
  const addBlob = (at: Vector3, r: number, squash: number, d: number) => {
    const g = new IcosahedronGeometry(1, d);
    const m = new Matrix4().compose(at, new Quaternion(), new Vector3(r, r * squash, r));
    builder.add(g, m, shadeLeaf(at, r, 0.88 + next() * 0.24), 1);
  };
  // Main masses fill the crown's ellipsoid (upper part favoured), fringe clumps break its
  // outline.
  for (let i = 0; i < blobs; i++) {
    let x: number;
    let y: number;
    let z: number;
    do {
      x = next() * 2 - 1;
      y = next() * 2 - 1;
      z = next() * 2 - 1;
    } while (x * x + y * y + z * z > 1);
    y = y * 0.95;
    const at = new Vector3(center.x + x * R * 0.62, center.y + y * half.y * 0.55, z * R * 0.62);
    addBlob(at, R * (0.3 + next() * 0.14), 0.9, detail);
  }
  for (let i = 0; i < fringe; i++) {
    const a = next() * Math.PI * 2;
    const u = -0.55 + next() * 1.4;
    const s = Math.sqrt(1 - clamp(u * u, 0, 1));
    const k = 0.82 + next() * 0.16;
    const at = new Vector3(
      center.x + Math.cos(a) * s * R * k,
      center.y + u * half.y * k,
      Math.sin(a) * s * R * k,
    );
    addBlob(at, R * (0.13 + next() * 0.1), 0.8, fringeDetail);
  }
  return builder.build();
}

function oakMaterial(): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    name: "lab-oak",
    vertexColors: true,
    roughness: 0.86,
    metalness: 0,
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    swayShader(shader, "max(transformed.y - 2.5, 0.0) * 0.014 * aLeaf");
    shader.fragmentShader = leafyEdges(shader.fragmentShader, 1.6, 1.05)
      .replace("#include <common>", `#include <common>\n${LAB_GLSL}`)
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>
        {
          // Leaf clusters: light and dark speckle in world space, on the canopy only.
          float n = labNoise(vLabWorld * 2.3) * 0.5 + labNoise(vLabWorld * 6.1) * 0.5;
          diffuseColor.rgb *= mix(1.0, 0.4 + 1.0 * n * n + 0.2 * n, vLabLeaf);
        }`,
      )
      .replace(
        "#include <emissivemap_fragment>",
        `#include <emissivemap_fragment>
        {
          vec3 labView = normalize(vLabWorld - cameraPosition);
          float labBack = pow(max(dot(labView, LAB_SUN_DIR), 0.0), 6.0);
          totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * labBack * 0.45 * vLabLeaf;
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
    if (isFar(s)) continue;
    const base = positions.length / 3;
    const reach = s.radius * 1.2;
    const cast = tier === "low" ? 0.55 : 0.12;
    const stretch = tier === "low" ? 1.6 : 1.1;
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
      colors.push(0, 0, 0, discCol.getW(i));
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
