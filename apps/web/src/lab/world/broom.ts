/**
 * Scotch broom, a year-2 plant: a dense upright tuft of many thin, wiry, almost leafless green
 * stems from one crown, with small yellow pea flowers scattered along the upper stems. Airy,
 * not a mass: the light gets through it. 412 of them, instanced, each with a soft contact
 * shadow that goes when the plant leaves the ground.
 *
 * Stems never get thinner than about a pixel (the vertex shader widens them with distance),
 * so a far plant still reads as a green tuft, not as a few flowers in the air.
 *
 * Near and far detail never swap visibly: the far plant is a subset of the near one (the same
 * stems and flowers, fewer of them), and over a band of distance the near plant's extra parts
 * shrink into their roots one by one, so by the band's end it is the far plant exactly. Flowers
 * grow with distance on both, continuously, so the yellow still shows from the air.
 */
import {
  Color,
  DoubleSide,
  Group,
  InstancedMesh,
  Matrix4,
  MeshBasicMaterial,
  MeshStandardMaterial,
  OctahedronGeometry,
  Quaternion,
  TetrahedronGeometry,
  Vector3,
  type BufferGeometry,
  type WebGLProgramParametersWithUniforms,
} from "three";
import type { Broom, Tier } from "./contracts";
import type { Ground, Slicer } from "./ground";
import { LAB_GLSL } from "./atmosphere";
import { contactDisc, GeometryBuilder, labPixel, limb, swayShader, trackPixel } from "./kit";
import { random, smooth } from "./noise";
import type { Plan } from "./plan";
import { normalAt } from "./terrain";

/** Height of a plant at scale 1, metres (plan scales run 0.38 to 0.78: 0.34 to 0.7 m). */
export const BROOM_HEIGHT = 0.9;

interface Detail {
  stems: number;
  /** Side shoots per stem. */
  twigs: number;
  segments: number;
  /** Sides of each stem's tube. */
  radial: number;
  flowers: number;
  /** Flower size multiplier (far plants carry bigger blooms so the yellow still shows). */
  bloom: number;
  /** Octahedron flowers (8 triangles) or tetrahedra (4). */
  fullFlowers: boolean;
}

/**
 * Plants within `near` metres of the camera draw the tier's detail; the rest, the far subset
 * (FAR's stems and flowers of it). Over the last 40 % of `near` the extra parts shrink away.
 */
const DETAIL: Record<Tier, Detail & { near: number }> = {
  high: {
    stems: 120,
    twigs: 1,
    segments: 3,
    radial: 3,
    flowers: 420,
    bloom: 1,
    fullFlowers: true,
    near: 22,
  },
  mid: {
    stems: 70,
    twigs: 1,
    segments: 3,
    radial: 3,
    flowers: 240,
    bloom: 1.1,
    fullFlowers: false,
    near: 19,
  },
  low: {
    stems: 40,
    twigs: 0,
    segments: 2,
    radial: 3,
    flowers: 130,
    bloom: 1.25,
    fullFlowers: false,
    near: 14,
  },
};
/** The far plant, per tier: this many of the near plant's stems and flowers, blooms this much bigger. */
const FARS: Record<Tier, { stems: number; flowers: number; bloom: number }> = {
  high: { stems: 34, flowers: 80, bloom: 1.7 },
  mid: { stems: 22, flowers: 56, bloom: 1.8 },
  low: { stems: 20, flowers: 50, bloom: 1.9 },
};

/**
 * The near plant and the far one built from the same parts: the far plant is the near one's
 * first FAR.stems stems (without their twigs) and first FAR.flowers flowers. Every part carries
 * aAux = (pivot, rank): the point it shrinks into, and -1 for parts the far plant keeps or, for
 * the rest, 0..1, the order they leave in over the band (twigs and the last stems first).
 */
function broomGeometry(d: Detail, FAR: { stems: number; flowers: number }) {
  const next = random(77);
  const near = new GeometryBuilder();
  const far = new GeometryBuilder();
  const H = BROOM_HEIGHT;
  const stemLight = new Color("#7cb836");
  const stemMid = new Color("#579a28");
  const stemDark = new Color("#33591b");
  const yellow = new Color("#ffdc1f");
  const gold = new Color("#f0ae0c");
  /** Points along the upper stems, where the flowers go (the far plant's stems first). */
  const upper: Vector3[] = [];
  const coreUpper: Vector3[] = [];
  const farStems = Math.min(FAR.stems, d.stems);
  const farFlowers = Math.min(FAR.flowers, d.flowers);
  let tone = 0;
  const shadeStem = (p: Vector3, _n: Vector3, c: Color) => {
    // Darker and browner low in the tuft (older wood, shade), bright at the tips.
    c.copy(stemDark).lerp(stemMid, smooth(0, H * 0.45, p.y));
    c.lerp(stemLight, smooth(H * 0.4, H, p.y) * tone);
  };
  const a = new Vector3();
  const b = new Vector3();
  const stemPath = (
    from: Vector3,
    dir: Vector3,
    length: number,
    r0: number,
    r1: number,
    rank: number,
  ) => {
    a.copy(from);
    const out = dir.clone().setY(0);
    const bend = 0.08 + next() * 0.18;
    const wob = new Vector3((next() - 0.5) * 0.05, 0, (next() - 0.5) * 0.05);
    const aux = [from.x, from.y, from.z, rank] as const;
    for (let s = 1; s <= d.segments; s++) {
      const t = s / d.segments;
      b.copy(from)
        .addScaledVector(dir, length * t)
        .addScaledVector(out, length * bend * t * t)
        .addScaledVector(wob, Math.sin(t * Math.PI) * length);
      const ra = r0 + (r1 - r0) * ((s - 1) / d.segments);
      const rb = r0 + (r1 - r0) * t;
      // aLeaf carries the tube's radius: the shader widens tubes thinner than a pixel.
      const [g, m] = limb(a, b, ra, rb, d.radial);
      if (rank < 0) {
        const [g2, m2] = limb(a, b, ra, rb, d.radial);
        far.add(g2, m2, shadeStem, (ra + rb) / 2, aux);
      }
      near.add(g, m, shadeStem, (ra + rb) / 2, aux);
      if (b.y > H * 0.38) {
        for (let k = 0; k < 3; k++) {
          const at = a.clone().lerp(b, (k + 0.5) / 3);
          upper.push(at);
          if (rank < 0) coreUpper.push(at);
        }
      }
      a.copy(b);
    }
  };
  for (let i = 0; i < d.stems; i++) {
    const yaw = next() * Math.PI * 2;
    // Upright sheaf: most stems near vertical, the outer ones splaying.
    const tilt = 0.03 + next() * next() * 0.55;
    const dir = new Vector3(
      Math.sin(tilt) * Math.cos(yaw),
      Math.cos(tilt),
      Math.sin(tilt) * Math.sin(yaw),
    );
    const root = new Vector3((next() - 0.5) * 0.1, -0.04, (next() - 0.5) * 0.1);
    const length = H * (0.45 + next() * 0.6) * (1 - tilt * 0.35);
    tone = 0.5 + next() * 0.5;
    const rank =
      i < farStems ? -1 : 0.35 + (0.65 * (i - farStems)) / Math.max(d.stems - farStems, 1);
    stemPath(root, dir, length, 0.0055, 0.0022, rank);
    for (let k = 0; k < d.twigs; k++) {
      const at = root.clone().addScaledVector(dir, length * (0.4 + next() * 0.35));
      const twigYaw = yaw + (next() - 0.5) * 1.4;
      const twigTilt = tilt + 0.15 + next() * 0.3;
      const twigDir = new Vector3(
        Math.sin(twigTilt) * Math.cos(twigYaw),
        Math.cos(twigTilt),
        Math.sin(twigTilt) * Math.sin(twigYaw),
      );
      stemPath(at, twigDir, length * (0.25 + next() * 0.25), 0.0032, 0.0018, next() * 0.35);
    }
  }
  // Pea flowers, singly and in twos along the upper stems; the far plant's on its own stems.
  const axis = new Vector3();
  for (let i = 0; i < d.flowers; i++) {
    const core = i < farFlowers;
    const pool = core && coreUpper.length > 0 ? coreUpper : upper;
    const at = (pool[Math.floor(next() * pool.length)] ?? new Vector3(0, H, 0)).clone();
    at.x += (next() - 0.5) * 0.025;
    at.y += (next() - 0.5) * 0.03;
    at.z += (next() - 0.5) * 0.025;
    const size = (0.013 + next() * 0.009) * d.bloom;
    const make = () =>
      d.fullFlowers ? new OctahedronGeometry(size, 0) : new TetrahedronGeometry(size * 1.3, 0);
    const m = new Matrix4().compose(
      at,
      new Quaternion().setFromAxisAngle(
        axis.set(next() - 0.5, next() - 0.5, next() - 0.5).normalize(),
        next() * 3,
      ),
      new Vector3(1, 0.8, 1.15),
    );
    const t = next();
    const shade = (_p: Vector3, n: Vector3, c: Color) => {
      n.y = Math.abs(n.y) + 0.6;
      n.normalize();
      c.copy(yellow).lerp(gold, t * 0.8);
    };
    const rank = core ? -1 : (i - farFlowers) / Math.max(d.flowers - farFlowers, 1);
    const aux = [at.x, at.y, at.z, rank] as const;
    near.add(make(), m, shade, 0, aux);
    if (core) far.add(make(), m, shade, 0, aux);
  }
  return { near: near.build(), far: far.build() };
}

/**
 * The band (m) over which the near plant's extra parts shrink away, and the distance by which
 * flowers have grown to the far plant's size.
 */
const lodBand = { value: new Vector3(18, 26, 60) };

/** Near (`far` false) and far plants share one shader: the far plant has no shrinking parts. */
function broomMaterial(far: boolean, bloom: number): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    name: far ? "lab-broom-far" : "lab-broom",
    vertexColors: true,
    roughness: 0.62,
    metalness: 0,
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    const h = BROOM_HEIGHT.toFixed(2);
    shader.uniforms.uLabPixel = labPixel;
    shader.uniforms.uLabBand = lodBand;
    shader.vertexShader = shader.vertexShader
      .replace(
        "#include <common>",
        `#include <common>
        uniform float uLabPixel;
        uniform vec3 uLabBand;
        attribute vec4 aAux;`,
      )
      .replace(
        "#include <begin_vertex>",
        `#include <begin_vertex>
        {
          float labDist = distance(instanceMatrix[3].xyz, cameraPosition);
          float labScale = length(instanceMatrix[0].xyz);
          // Parts the far plant lacks leave one by one over the band, into their roots.
          float labT = smoothstep(uLabBand.x, uLabBand.y, labDist);
          float labKeep = aAux.w < 0.0 ? 1.0 : clamp((1.1 - 1.2 * labT - aAux.w) / 0.1, 0.0, 1.0);
          // Flowers grow with distance, the same on both plants, so the yellow still shows.
          float labBloom = aLeaf > 0.0 ? 1.0 : mix(1.0, ${bloom.toFixed(3)}, smoothstep(uLabBand.x, uLabBand.z, labDist));
          transformed = aAux.xyz + (transformed - aAux.xyz) * labKeep * labBloom;
          // Never thinner than ~1.6 px: far plants (0.34 to 0.7 m) stay green specks from the
          // air instead of vanishing.
          float labGrow = max(0.0, 0.8 * labDist * uLabPixel / labScale - aLeaf);
          if (aLeaf > 0.0) transformed += objectNormal * labGrow * labKeep;
        }`,
      );
    swayShader(shader, `pow(max(transformed.y, 0.0) / ${h}, 2.0) * 0.32`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\n${LAB_GLSL}`)
      .replace(
        "#include <emissivemap_fragment>",
        `#include <emissivemap_fragment>
        {
          // Thin stems and petals glow with the sun behind them: the tuft sparkles backlit.
          vec3 labView = normalize(vLabWorld - cameraPosition);
          float labBack = pow(max(dot(labView, LAB_SUN_DIR), 0.0), 5.0);
          totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * labBack * 0.9;
        }`,
      );
  };
  material.customProgramCacheKey = () => "lab-broom";
  return material;
}

export interface LabBroom extends Broom {
  /** The contact shadows, so a page can hide them with the plants. */
  contacts: InstancedMesh;
  /**
   * Picks near or far detail per plant for a camera at `eye`. World.update calls it with the
   * stage camera; it does work only after the camera has moved a metre, or after a commit.
   */
  lod(eye: Vector3): void;
}

export async function buildBroom(
  tier: Tier,
  plan: Plan,
  ground: Ground,
  slicer: Slicer,
): Promise<LabBroom> {
  const detail = DETAIL[tier];
  lodBand.value.set(detail.near * 0.6, detail.near, detail.near * 2.5);
  const count = plan.targets.length;
  const FAR = FARS[tier];
  const geometries = broomGeometry(detail, FAR);
  const bloom = FAR.bloom / detail.bloom;
  const makeMesh = (geometry: BufferGeometry, name: string, isFar: boolean) => {
    const m = new InstancedMesh(geometry, broomMaterial(isFar, bloom), count);
    m.onBeforeRender = (renderer, _scene, camera) => trackPixel(renderer, camera);
    m.name = name;
    m.receiveShadow = tier !== "low";
    // Both or neither, so a plant handed from near to far keeps its shadow: only on high
    // (412 plants in the shadow pass cost a phone too much; the contact discs ground them).
    m.castShadow = tier === "high";
    // Plants travel with the rover: one bounding volume would go stale.
    m.frustumCulled = false;
    return m;
  };
  const near = makeMesh(geometries.near, "broom-near", false);
  await slicer.now();
  const far = makeMesh(geometries.far, "broom-far", true);
  await slicer.now();
  const tint = random(91);
  const tints = plan.targets.map(() => {
    const v = 0.88 + tint() * 0.24;
    return new Color(v, v * (0.96 + tint() * 0.08), v);
  });
  near.setColorAt(0, tints[0] ?? new Color());
  far.setColorAt(0, tints[0] ?? new Color());

  const contacts = new InstancedMesh(
    contactDisc(3, 16, 0.62),
    new MeshBasicMaterial({
      name: "lab-broom-contact",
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
    count,
  );
  contacts.name = "broom-contact";
  contacts.frustumCulled = false;
  contacts.renderOrder = 1;

  const group = new Group();
  group.name = "broom";
  group.add(near, far, contacts);

  /** Each plant's transform, or null while hidden. */
  const transforms: (Matrix4 | null)[] = plan.targets.map(() => new Matrix4());
  const eyeAt = new Vector3(Infinity, 0, 0);
  const white = new Color(1, 1, 1);
  let stale = true;

  const matrix = new Matrix4();
  const zero = new Matrix4().makeScale(0, 0, 0);
  const q = new Quaternion();
  const yaw = new Quaternion();
  const tilt = new Quaternion();
  const scale = new Vector3();
  const at = new Vector3();
  const up = new Vector3(0, 1, 0);
  const zAxis = new Vector3(0, 0, 1);
  const normal = new Vector3();

  const setContact = (i: number, position: Vector3, s: number) => {
    const ground_ = ground.height(position.x, position.z);
    // A lifted plant's shade on the ground narrows as it rises (it went off in one frame at
    // 12 cm): gone by the time the gripper has it at the body.
    const fade = 1 - smooth(0.04, 0.5, position.y - ground_);
    if (fade <= 0) {
      contacts.setMatrixAt(i, zero);
      return;
    }
    normalAt(position.x, position.z, normal);
    q.setFromUnitVectors(up, normal);
    at.set(position.x, ground_ + 0.05, position.z);
    const r = 0.5 * s * fade;
    contacts.setMatrixAt(i, matrix.compose(at, q, scale.set(r, 1, r)));
  };

  const place = (i: number, position: Vector3, s: number, lean: number) => {
    const target = plan.targets[i];
    if (!target) return;
    yaw.setFromAxisAngle(up, target.turn);
    tilt.setFromAxisAngle(zAxis, lean);
    q.copy(tilt).multiply(yaw);
    (transforms[i] ??= new Matrix4()).compose(position, q, scale.set(s, s, s));
    stale = true;
    setContact(i, position, s);
  };

  const reset = () => {
    plan.targets.forEach((t, i) => {
      at.set(t.x, ground.height(t.x, t.z) - 0.04, t.z);
      place(i, at.clone(), t.scale, 0);
    });
  };

  const lod = (eye: Vector3) => {
    if (!stale && eye.distanceToSquared(eyeAt) < 1) return;
    eyeAt.copy(eye);
    stale = false;
    // Packed, not zero-scaled: a hidden instance still costs its vertices, so each mesh draws
    // only the plants it has (count), in slots 0..count-1.
    // Each plant is in exactly one mesh. Past the band's end the near plant is the far one
    // part for part, so handing it over there, with the camera up to a metre off since, shows
    // nothing.
    const split = detail.near ** 2;
    let n = 0;
    let f = 0;
    transforms.forEach((m, i) => {
      if (!m) return;
      const e = m.elements;
      const dx = (e[12] ?? 0) - eye.x;
      const dy = (e[13] ?? 0) - eye.y;
      const dz = (e[14] ?? 0) - eye.z;
      const d2 = dx * dx + dy * dy + dz * dz;
      const color = tints[i] ?? white;
      if (d2 < split) {
        near.setMatrixAt(n, m);
        near.setColorAt(n++, color);
      } else {
        far.setMatrixAt(f, m);
        far.setColorAt(f++, color);
      }
    });
    near.count = n;
    far.count = f;
    near.instanceMatrix.needsUpdate = true;
    far.instanceMatrix.needsUpdate = true;
    if (near.instanceColor) near.instanceColor.needsUpdate = true;
    if (far.instanceColor) far.instanceColor.needsUpdate = true;
  };

  reset();
  lod(new Vector3(0, 40, 200));
  contacts.instanceMatrix.needsUpdate = true;

  return {
    object: group,
    contacts,
    reset,
    place,
    lod,
    hide(i) {
      transforms[i] = null;
      stale = true;
      contacts.setMatrixAt(i, zero);
    },
    commit() {
      lod(eyeAt.clone());
      contacts.instanceMatrix.needsUpdate = true;
    },
  };
}
