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
    leaf: "#64753f",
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
    leaf: "#728068",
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
    leaf: "#687845",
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
  /** Leaf-cluster cards around each shell clump: the crown's soft, leafy outline. */
  cards: number;
}

const DETAIL: Record<Tier | "far", Detail> = {
  high: { shell: 70, fill: 10, detail: 1, radial: 9, bends: 3, twigs: 2, cards: 9 },
  mid: { shell: 52, fill: 7, detail: 1, radial: 7, bends: 2, twigs: 1, cards: 7 },
  low: { shell: 36, fill: 5, detail: 0, radial: 6, bends: 2, twigs: 1, cards: 4 },
  // Hundreds of metres out a tree is a few pixels: a dozen low clumps and a trunk.
  far: { shell: 14, fill: 3, detail: 0, radial: 4, bends: 1, twigs: 0, cards: 3 },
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

function oakGeometry(
  shape: Shape,
  seed: number,
  level: Detail,
): { solid: BufferGeometry; cards: BufferGeometry | null } {
  const next = random(seed);
  const { shell, fill, detail, radial, bends, twigs, cards } = level;
  const builder = new GeometryBuilder();
  const { radius: R, height: H, base, shift } = shape;
  const center = new Vector3(shift, base + H * 0.42, 0);
  const half = new Vector3(R, H * 0.55, R);
  const leaf = new Color(shape.leaf);
  const leafTop = new Color(shape.leaf).lerp(new Color("#b9bf95"), 0.32);
  const leafDeep = new Color(shape.leaf).lerp(new Color("#1d2a22"), 0.36);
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
        noise(tmp.x * 2.1 + tmp.z * 1.3 + lump, tmp.y * 2.3 + tmp.z * 1.7) * 0.2 +
        noise(tmp.x * 5.3 + lump, tmp.y * 4.9 - tmp.z * 5.1) * 0.1;
      p.addScaledVector(tmp, bump * r);
      crownNormal.copy(p).sub(center).divide(half).divide(half).normalize();
      n.copy(tmp).multiplyScalar(0.2).addScaledVector(crownNormal, 0.8).normalize();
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
  const card = {
    positions: [] as number[],
    normals: [] as number[],
    colors: [] as number[],
    uvs: [] as number[],
    leaf: [] as number[],
  };
  const corner = new Vector3();
  const cn = new Vector3();
  const cc = new Color();
  const dir = new Vector3();
  const tu = new Vector3();
  const tv = new Vector3();
  const out = new Vector3();
  const addClump = (at: Vector3, r: number, d: number, withCards: boolean) => {
    const g = new IcosahedronGeometry(1, d);
    const q = new Quaternion().setFromEuler(new Euler(next() * 3, next() * 3, next() * 3));
    // The solid core sits a little inside the cards, which draw the outline.
    const core = withCards && cards > 0 ? 0.82 : 1;
    const m = new Matrix4().compose(at, q, new Vector3(r * core, r * 0.82 * core, r * core));
    const tint = 0.9 + next() * 0.2;
    // Under leaf sprays the core is the shade between them: darker, so the sprays stand out.
    builder.add(g, m, shadeLeaf(at.clone(), r, tint * (withCards && cards > 0 ? 0.72 : 1)), 1);
    if (!withCards) return;
    // Cards on the clump's outer side, facing out along it, each turned at random: up close
    // they are sprays of leaves, from afar a soft, broken edge with light through it.
    out.copy(at).sub(center).divide(half).normalize();
    const shade = shadeLeaf(at.clone(), r, tint);
    for (let k = 0; k < cards; k++) {
      do {
        dir.set(next() * 2 - 1, next() * 2 - 1, next() * 2 - 1);
      } while (dir.lengthSq() > 1 || dir.lengthSq() < 0.05);
      dir.normalize();
      if (dir.dot(out) < 0) dir.addScaledVector(out, -2 * dir.dot(out));
      const mid = at.clone().addScaledVector(dir, r * (0.8 + next() * 0.3));
      const size = r * (1.0 + next() * 0.5);
      tu.set(-dir.z, 0, dir.x);
      if (tu.lengthSq() < 1e-4) tu.set(1, 0, 0);
      tu.normalize();
      tv.crossVectors(dir, tu).normalize();
      const roll = next() * Math.PI * 2;
      const cu = tu.clone().multiplyScalar(Math.cos(roll)).addScaledVector(tv, Math.sin(roll));
      const cv = new Vector3().crossVectors(dir, cu);
      const base = card.positions.length / 3;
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
      cardIndex.push(base, base + 1, base + 2, base, base + 2, base + 3);
    }
  };
  const cardIndex: number[] = [];
  // Shell clumps on a jittered spiral (even cover, no bald patches), the top favoured.
  const golden = Math.PI * (3 - Math.sqrt(5));
  const at = new Vector3();
  for (let i = 0; i < shell; i++) {
    const f = (i + 0.5) / shell;
    const u = clamp(1 - f * 1.55 + (next() - 0.5) * 0.08, -0.85, 1);
    const a = i * golden + (next() - 0.5) * 0.5;
    crownPoint(shape, a, u, 0.84 + next() * 0.12, at);
    // Smaller clumps when there are more of them: the same cover, a finer, richer outline.
    const size = R * (0.17 + next() * 0.09) * (u < -0.2 ? 0.85 : 1) * Math.sqrt(58 / shell);
    addClump(at, size, detail, true);
  }
  for (let i = 0; i < fill; i++) {
    crownPoint(shape, next() * Math.PI * 2, -0.2 + next() * 0.9, 0.45 + next() * 0.2, at);
    addClump(at, R * (0.26 + next() * 0.08), Math.max(detail - 1, 0), false);
  }
  const solid = builder.build();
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
          totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * (pow(labTo, 6.0) * 0.3 + labEdge * labSide * 0.18);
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
  // Alpha-to-coverage needs MSAA, which every tier but low has (stage.ts).
  const msaa = tier !== "low";
  const material = oakMaterial(null, msaa);
  const leaves = leafTexture();
  const cardMaterial = oakMaterial(leaves, msaa);
  const matrix = new Matrix4();
  const q = new Quaternion();
  const up = new Vector3(0, 1, 0);
  for (const far of [false, true]) {
    for (let variant = 0; variant < SHAPES.length; variant++) {
      const shape = SHAPES[variant];
      const mine = sites.filter((s) => s.variant === variant && isFar(s) === far);
      if (!shape || mine.length === 0) continue;
      const { solid, cards } = oakGeometry(shape, 101 + variant * 17, DETAIL[far ? "far" : tier]);
      await slicer.now();
      const mesh = new InstancedMesh(solid, material, mine.length);
      mine.forEach((s, i) => {
        q.setFromAxisAngle(up, s.yaw);
        matrix.compose(new Vector3(s.x, s.y, s.z), q, new Vector3(s.scale, s.scale, s.scale));
        mesh.setMatrixAt(i, matrix);
      });
      mesh.computeBoundingSphere();
      if (cards) {
        // The leafy outline: same trees, no shadow (a card's shadow would be its square).
        const outline = new InstancedMesh(cards, cardMaterial, mine.length);
        outline.instanceMatrix.copy(mesh.instanceMatrix);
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
