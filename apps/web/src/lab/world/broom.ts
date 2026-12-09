/**
 * Scotch broom: a sheaf of whippy green stems rising from one crown, a darker mass of foliage
 * through the middle, and yellow pea flowers along the upper stems. 412 of them, instanced,
 * each with a soft contact shadow that goes when the plant leaves the ground.
 */
import {
  Color,
  DoubleSide,
  Group,
  IcosahedronGeometry,
  InstancedMesh,
  Matrix4,
  MeshBasicMaterial,
  MeshStandardMaterial,
  OctahedronGeometry,
  Quaternion,
  TetrahedronGeometry,
  Vector3,
  type WebGLProgramParametersWithUniforms,
} from "three";
import type { Broom, Tier } from "./contracts";
import type { Ground, Slicer } from "./ground";
import { LAB_GLSL } from "./atmosphere";
import { contactDisc, GeometryBuilder, leafyEdges, limb, swayShader } from "./kit";
import { random, smooth } from "./noise";
import type { Plan } from "./plan";
import { normalAt } from "./terrain";

/** Height of a plant at scale 1, metres. */
export const BROOM_HEIGHT = 1.45;

interface Detail {
  stems: number;
  twigs: number;
  segments: number;
  blobs: number;
  flowers: number;
  detail: number;
  /** Octahedron flowers (8 triangles) or tetrahedra (4). */
  fullFlowers: boolean;
}

/** Plants within `near` metres of the camera draw the tier's detail; the rest, FAR. */
const DETAIL: Record<Tier, Detail & { near: number }> = {
  high: {
    stems: 44,
    twigs: 2,
    segments: 4,
    blobs: 7,
    flowers: 260,
    detail: 1,
    fullFlowers: true,
    near: 45,
  },
  mid: {
    stems: 24,
    twigs: 1,
    segments: 3,
    blobs: 5,
    flowers: 120,
    detail: 0,
    fullFlowers: false,
    near: 28,
  },
  low: {
    stems: 14,
    twigs: 0,
    segments: 2,
    blobs: 4,
    flowers: 60,
    detail: 0,
    fullFlowers: false,
    near: 20,
  },
};
const FAR: Detail = {
  stems: 12,
  twigs: 0,
  segments: 2,
  blobs: 2,
  flowers: 40,
  detail: 0,
  fullFlowers: false,
};

function broomGeometry(d: Detail) {
  const next = random(77);
  const builder = new GeometryBuilder();
  const stem = new Color("#4f7f27");
  const stemDark = new Color("#28461a");
  const body = new Color("#2c4f1a");
  const yellow = new Color("#f7c614");
  const gold = new Color("#e8a90c");
  const bodyCenter = new Vector3(0, BROOM_HEIGHT * 0.55, 0);
  const bodyHalf = new Vector3(0.4, BROOM_HEIGHT * 0.45, 0.4);
  /** Points along the upper stems, where the flowers go. */
  const upper: Vector3[] = [];
  const shadeStem = (p: Vector3, _n: Vector3, c: Color) => {
    c.copy(stemDark).lerp(stem, smooth(0, BROOM_HEIGHT * 0.75, p.y));
  };
  const stemPath = (from: Vector3, dir: Vector3, length: number, r0: number, r1: number) => {
    let a = from.clone();
    const out = dir.clone().setY(0);
    for (let s = 1; s <= d.segments; s++) {
      const t = s / d.segments;
      const b = from
        .clone()
        .addScaledVector(dir, length * t)
        .addScaledVector(out, length * 0.16 * t * t);
      const [g, m] = limb(a, b, r0 + (r1 - r0) * ((s - 1) / d.segments), r0 + (r1 - r0) * t, 3);
      builder.add(g, m, shadeStem);
      if (b.y > BROOM_HEIGHT * 0.35) {
        upper.push(b.clone());
        upper.push(a.clone().lerp(b, 0.5));
      }
      a = b;
    }
  };
  for (let i = 0; i < d.stems; i++) {
    const yaw = next() * Math.PI * 2;
    const tilt = 0.04 + next() * next() * 0.5;
    const dir = new Vector3(
      Math.sin(tilt) * Math.cos(yaw),
      Math.cos(tilt),
      Math.sin(tilt) * Math.sin(yaw),
    );
    const root = new Vector3((next() - 0.5) * 0.12, -0.05, (next() - 0.5) * 0.12);
    const length = BROOM_HEIGHT * (0.55 + next() * 0.5);
    stemPath(root, dir, length, 0.016, 0.005);
    for (let k = 0; k < d.twigs; k++) {
      const at = root.clone().addScaledVector(dir, length * (0.3 + next() * 0.35));
      const twigYaw = yaw + (next() - 0.5) * 1.6;
      const twigTilt = tilt + 0.1 + next() * 0.25;
      const twigDir = new Vector3(
        Math.sin(twigTilt) * Math.cos(twigYaw),
        Math.cos(twigTilt),
        Math.sin(twigTilt) * Math.sin(twigYaw),
      );
      stemPath(at, twigDir, length * (0.35 + next() * 0.3), 0.008, 0.003);
    }
  }
  // A loose core of foliage, smaller than the sheaf, so stems still make the silhouette.
  const crown = new Vector3();
  for (let i = 0; i < d.blobs; i++) {
    const a = next() * Math.PI * 2;
    const r = 0.05 + next() * 0.16;
    const at = new Vector3(Math.cos(a) * r, BROOM_HEIGHT * (0.22 + next() * 0.4), Math.sin(a) * r);
    const size = new Vector3(0.1 + next() * 0.06, 0.22 + next() * 0.14, 0.1 + next() * 0.06);
    const g = new IcosahedronGeometry(1, d.detail);
    const m = new Matrix4().compose(at, new Quaternion(), size);
    const tint = 0.85 + next() * 0.3;
    builder.add(
      g,
      m,
      (p, n, c) => {
        crown.copy(p).sub(bodyCenter).divide(bodyHalf);
        const depth = crown.length();
        n.multiplyScalar(0.4).addScaledVector(crown.normalize(), 0.6).normalize();
        c.copy(body).multiplyScalar(
          tint *
            (0.55 + 0.45 * smooth(0.1, 0.9, depth)) *
            (0.65 + 0.35 * smooth(0.1, BROOM_HEIGHT, p.y)),
        );
      },
      1,
    );
  }
  // Pea flowers in clusters along the upper stems.
  for (let i = 0; i < d.flowers; i++) {
    const at = (upper[Math.floor(next() * upper.length)] ?? bodyCenter).clone();
    at.x += (next() - 0.5) * 0.06;
    at.y += (next() - 0.5) * 0.08;
    at.z += (next() - 0.5) * 0.06;
    const size = 0.026 + next() * 0.016;
    const g = d.fullFlowers
      ? new OctahedronGeometry(size, 0)
      : new TetrahedronGeometry(size * 1.3, 0);
    const m = new Matrix4().compose(
      at,
      new Quaternion().setFromAxisAngle(
        new Vector3(next(), next(), next()).normalize(),
        next() * 3,
      ),
      new Vector3(1, 0.75, 1),
    );
    const tone = next();
    builder.add(g, m, (_p, n, c) => {
      n.y = Math.abs(n.y) + 0.5;
      n.normalize();
      c.copy(yellow).lerp(gold, tone);
    });
  }
  return builder.build();
}

function broomMaterial(): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    name: "lab-broom",
    vertexColors: true,
    roughness: 0.7,
    metalness: 0,
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    const h = BROOM_HEIGHT.toFixed(2);
    swayShader(shader, `pow(max(transformed.y, 0.0) / ${h}, 2.0) * 0.45`);
    shader.fragmentShader = leafyEdges(shader.fragmentShader, 9, 1.2).replace(
      "#include <common>",
      `#include <common>\n${LAB_GLSL}`,
    );
  };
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
  const material = broomMaterial();
  const count = plan.targets.length;
  const makeMesh = (d: Detail, name: string) => {
    const m = new InstancedMesh(broomGeometry(d), material, count);
    m.name = name;
    m.receiveShadow = tier !== "low";
    // Plants travel with the rover: one bounding volume would go stale.
    m.frustumCulled = false;
    return m;
  };
  const near = makeMesh(detail, "broom-near");
  near.castShadow = tier !== "low";
  await slicer.now();
  const far = makeMesh(FAR, "broom-far");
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
    const r = 0.75 * s;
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
    const reach = detail.near * detail.near;
    let n = 0;
    let f = 0;
    transforms.forEach((m, i) => {
      if (!m) return;
      const e = m.elements;
      const dx = (e[12] ?? 0) - eye.x;
      const dy = (e[13] ?? 0) - eye.y;
      const dz = (e[14] ?? 0) - eye.z;
      const color = tints[i] ?? white;
      if (dx * dx + dy * dy + dz * dz < reach) {
        near.setMatrixAt(n, m);
        near.setColorAt(n++, color);
      } else {
        far.setMatrixAt(f, m);
        far.setColorAt(f++, color);
      }
    });
    near.count = n;
    far.count = f;
    for (const mesh of [near, far]) {
      mesh.instanceMatrix.needsUpdate = true;
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    }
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
