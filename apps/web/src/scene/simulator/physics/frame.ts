/**
 * Scene frame <-> physics frame. The scene is three.js: Y up, metres. MuJoCo is Z up, metres.
 * The physics frame is the scene frame turned +90 degrees about X: (x, y, z) -> (x, -z, y).
 * Quaternions: three.js is [x, y, z, w], MuJoCo is [w, x, y, z].
 */
export type Vec3 = [number, number, number];
/** three.js order. */
export type QuatXYZW = [number, number, number, number];
/** MuJoCo order. */
export type QuatWXYZ = [number, number, number, number];

const H = Math.SQRT1_2;
/** The turn from scene to physics, as [w, x, y, z]. */
const C: QuatWXYZ = [H, H, 0, 0];
const C_INV: QuatWXYZ = [H, -H, 0, 0];

/** a[i], or 0 past the end: typed-array reads without a non-null assertion. */
export const at = (p: ArrayLike<number>, i: number) => p[i] ?? 0;

export function toPhysics(p: ArrayLike<number>): Vec3 {
  return [at(p, 0), -at(p, 2), at(p, 1)];
}

export function toScene(p: ArrayLike<number>): Vec3 {
  return [at(p, 0), at(p, 2), -at(p, 1)];
}

export function mul(a: QuatWXYZ, b: QuatWXYZ): QuatWXYZ {
  const [aw, ax, ay, az] = a;
  const [bw, bx, by, bz] = b;
  return [
    aw * bw - ax * bx - ay * by - az * bz,
    aw * bx + ax * bw + ay * bz - az * by,
    aw * by - ax * bz + ay * bw + az * bx,
    aw * bz + ax * by - ay * bx + az * bw,
  ];
}

/** A scene rotation (three.js xyzw) as the same rotation in the physics frame (wxyz). */
export function quatToPhysics(q: ArrayLike<number>): QuatWXYZ {
  return mul(mul(C, [at(q, 3), at(q, 0), at(q, 1), at(q, 2)]), C_INV);
}

/** A physics rotation (wxyz) as the same rotation in the scene frame (three.js xyzw). */
export function quatToScene(q: ArrayLike<number>): QuatXYZW {
  const [w, x, y, z] = mul(mul(C_INV, [at(q, 0), at(q, 1), at(q, 2), at(q, 3)]), C);
  return [x, y, z, w];
}

/** Rotate a vector by a wxyz quaternion. */
export function rotate(q: QuatWXYZ, v: Vec3): Vec3 {
  const [, x, y, z] = mul(mul(q, [0, v[0], v[1], v[2]]), [q[0], -q[1], -q[2], -q[3]]);
  return [x, y, z];
}
