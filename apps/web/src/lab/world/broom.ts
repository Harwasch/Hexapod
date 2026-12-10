/**
 * Scotch broom, a year-2 plant: a dense upright tuft of many thin, wiry, almost leafless green
 * stems from one crown, with small yellow pea flowers scattered along the upper stems. Airy,
 * not a mass: the light gets through it. 412 of them, instanced, each with a soft contact
 * shadow that goes when the plant leaves the ground.
 *
 * Stems never get thinner than about a pixel (the vertex shader widens them with distance),
 * so a far plant still reads as a green tuft, not as a few flowers in the air; and near and
 * far detail cross-fade through a dither over a band of distance, so the swap never pops.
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
  type Camera,
  type WebGLProgramParametersWithUniforms,
  type WebGLRenderer,
} from "three";
import type { Broom, Tier } from "./contracts";
import type { Ground, Slicer } from "./ground";
import { LAB_GLSL } from "./atmosphere";
import { contactDisc, GeometryBuilder, limb, swayShader } from "./kit";
import { random, smooth } from "./noise";
import type { Plan } from "./plan";
import { normalAt } from "./terrain";

/** Height of a plant at scale 1, metres (plan scales run 0.65 to 1.25: 0.6 to 1.1 m). */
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
 * Plants within `near` metres of the camera draw the tier's detail; the rest, FAR. Over the
 * last quarter of `near` both draw, dithered against each other.
 */
const DETAIL: Record<Tier, Detail & { near: number }> = {
  high: {
    stems: 120,
    twigs: 1,
    segments: 4,
    radial: 3,
    flowers: 420,
    bloom: 1,
    fullFlowers: true,
    near: 40,
  },
  mid: {
    stems: 70,
    twigs: 1,
    segments: 3,
    radial: 3,
    flowers: 240,
    bloom: 1.1,
    fullFlowers: false,
    near: 26,
  },
  low: {
    stems: 40,
    twigs: 0,
    segments: 2,
    radial: 3,
    flowers: 130,
    bloom: 1.25,
    fullFlowers: false,
    near: 18,
  },
};
const FAR: Detail = {
  stems: 34,
  twigs: 0,
  segments: 2,
  radial: 3,
  flowers: 80,
  bloom: 1.7,
  fullFlowers: false,
};

function broomGeometry(d: Detail) {
  const next = random(77);
  const builder = new GeometryBuilder();
  const H = BROOM_HEIGHT;
  const stemLight = new Color("#7cb836");
  const stemMid = new Color("#579a28");
  const stemDark = new Color("#33591b");
  const yellow = new Color("#ffdc1f");
  const gold = new Color("#f0ae0c");
  /** Points along the upper stems, where the flowers go. */
  const upper: Vector3[] = [];
  let tone = 0;
  const shadeStem = (p: Vector3, _n: Vector3, c: Color) => {
    // Darker and browner low in the tuft (older wood, shade), bright at the tips.
    c.copy(stemDark).lerp(stemMid, smooth(0, H * 0.45, p.y));
    c.lerp(stemLight, smooth(H * 0.4, H, p.y) * tone);
  };
  const a = new Vector3();
  const b = new Vector3();
  const stemPath = (from: Vector3, dir: Vector3, length: number, r0: number, r1: number) => {
    a.copy(from);
    const out = dir.clone().setY(0);
    const bend = 0.08 + next() * 0.18;
    const wob = new Vector3((next() - 0.5) * 0.05, 0, (next() - 0.5) * 0.05);
    for (let s = 1; s <= d.segments; s++) {
      const t = s / d.segments;
      b.copy(from)
        .addScaledVector(dir, length * t)
        .addScaledVector(out, length * bend * t * t)
        .addScaledVector(wob, Math.sin(t * Math.PI) * length);
      const ra = r0 + (r1 - r0) * ((s - 1) / d.segments);
      const rb = r0 + (r1 - r0) * t;
      const [g, m] = limb(a, b, ra, rb, d.radial);
      // aLeaf carries the tube's radius: the shader widens tubes thinner than a pixel.
      builder.add(g, m, shadeStem, (ra + rb) / 2);
      if (b.y > H * 0.38) {
        for (let k = 0; k < 3; k++) upper.push(a.clone().lerp(b, (k + 0.5) / 3));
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
    stemPath(root, dir, length, 0.0055, 0.0022);
    for (let k = 0; k < d.twigs; k++) {
      const at = root.clone().addScaledVector(dir, length * (0.4 + next() * 0.35));
      const twigYaw = yaw + (next() - 0.5) * 1.4;
      const twigTilt = tilt + 0.15 + next() * 0.3;
      const twigDir = new Vector3(
        Math.sin(twigTilt) * Math.cos(twigYaw),
        Math.cos(twigTilt),
        Math.sin(twigTilt) * Math.sin(twigYaw),
      );
      stemPath(at, twigDir, length * (0.25 + next() * 0.25), 0.0032, 0.0018);
    }
  }
  // Pea flowers, singly and in twos along the upper stems, a few pale ones.
  const axis = new Vector3();
  for (let i = 0; i < d.flowers; i++) {
    const at = (upper[Math.floor(next() * upper.length)] ?? new Vector3(0, H, 0)).clone();
    at.x += (next() - 0.5) * 0.025;
    at.y += (next() - 0.5) * 0.03;
    at.z += (next() - 0.5) * 0.025;
    const size = (0.013 + next() * 0.009) * d.bloom;
    const g = d.fullFlowers
      ? new OctahedronGeometry(size, 0)
      : new TetrahedronGeometry(size * 1.3, 0);
    const m = new Matrix4().compose(
      at,
      new Quaternion().setFromAxisAngle(
        axis.set(next() - 0.5, next() - 0.5, next() - 0.5).normalize(),
        next() * 3,
      ),
      new Vector3(1, 0.8, 1.15),
    );
    const t = next();
    builder.add(g, m, (_p, n, c) => {
      n.y = Math.abs(n.y) + 0.6;
      n.normalize();
      c.copy(yellow).lerp(gold, t * 0.8);
    });
  }
  return builder.build();
}

/** World size of one pixel at 1 m from the camera, shared by every broom material. */
const pixel = { value: 0.001 };
/** Where near detail ends: the fade from near to far runs between these distances (m). */
const lodBand = { value: [30, 40] as [number, number] };

/**
 * `side` 1 draws the near detail (kept below the fade), -1 the far (kept above it): the same
 * per-pixel dither threshold decides for both, so each pixel shows exactly one of them.
 */
function broomMaterial(side: 1 | -1): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    name: side > 0 ? "lab-broom" : "lab-broom-far",
    vertexColors: true,
    roughness: 0.62,
    metalness: 0,
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    const h = BROOM_HEIGHT.toFixed(2);
    shader.uniforms.uLabPixel = pixel;
    shader.uniforms.uLabBand = lodBand;
    shader.vertexShader = shader.vertexShader
      .replace(
        "#include <common>",
        `#include <common>
        uniform float uLabPixel;
        uniform vec2 uLabBand;
        varying float vLabFade;`,
      )
      .replace(
        "#include <begin_vertex>",
        `#include <begin_vertex>
        {
          float labDist = distance(instanceMatrix[3].xyz, cameraPosition);
          vLabFade = smoothstep(uLabBand.x, uLabBand.y, labDist);
          // Never thinner than ~1.2 px: far tufts stay a green haze instead of vanishing.
          float labGrow = max(0.0, 0.6 * labDist * uLabPixel - aLeaf);
          if (aLeaf > 0.0) transformed += objectNormal * labGrow / length(instanceMatrix[0].xyz);
        }`,
      );
    swayShader(shader, `pow(max(transformed.y, 0.0) / ${h}, 2.0) * 0.32`);
    shader.fragmentShader = shader.fragmentShader
      .replace(
        "#include <common>",
        `#include <common>
        ${LAB_GLSL}
        varying float vLabFade;`,
      )
      .replace(
        "#include <clipping_planes_fragment>",
        `#include <clipping_planes_fragment>
        {
          float labDither = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
          if (${side > 0 ? "labDither < vLabFade" : "labDither >= vLabFade"}) discard;
        }`,
      )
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
  material.customProgramCacheKey = () => `lab-broom-${side}`;
  return material;
}

/** Keeps `pixel` in step with the camera and canvas the plants are drawn for. */
function trackPixel(renderer: WebGLRenderer, camera: Camera) {
  const p = camera.projectionMatrix.elements[5] ?? 1;
  // Only perspective views (the shadow pass's orthographic camera has p = 2 / height).
  if (camera.projectionMatrix.elements[15] !== 0) return;
  pixel.value = 2 / (p * Math.max(renderer.domElement.height, 1));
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
  lodBand.value = [detail.near * 0.72, detail.near];
  const count = plan.targets.length;
  const makeMesh = (d: Detail, name: string, side: 1 | -1) => {
    const m = new InstancedMesh(broomGeometry(d), broomMaterial(side), count);
    m.onBeforeRender = (renderer, _scene, camera) => trackPixel(renderer, camera);
    m.name = name;
    m.receiveShadow = tier !== "low";
    // Plants travel with the rover: one bounding volume would go stale.
    m.frustumCulled = false;
    return m;
  };
  const near = makeMesh(detail, "broom-near", 1);
  near.castShadow = tier !== "low";
  await slicer.now();
  const far = makeMesh(FAR, "broom-far", -1);
  far.castShadow = tier === "high";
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
    if (position.y - ground_ > 0.12) {
      contacts.setMatrixAt(i, zero);
      return;
    }
    normalAt(position.x, position.z, normal);
    q.setFromUnitVectors(up, normal);
    at.set(position.x, ground_ + 0.05, position.z);
    const r = 0.5 * s;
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
    // Plants in the fade band go into both meshes (the shader dithers between them); the
    // margins cover a camera that has moved up to a metre since.
    const inner = (detail.near * 0.72 - 1.5) ** 2;
    const outer = (detail.near + 1.5) ** 2;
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
      if (d2 < outer) {
        near.setMatrixAt(n, m);
        near.setColorAt(n++, color);
      }
      if (d2 > inner) {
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
