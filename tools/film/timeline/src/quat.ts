/** Minimal quaternion math (x, y, z, w, three.js order), engine frame, no allocation tricks. */
export interface Q {
  x: number;
  y: number;
  z: number;
  w: number;
}
export interface V {
  x: number;
  y: number;
  z: number;
}

export const axisAngle = (ax: number, ay: number, az: number, a: number): Q => {
  const s = Math.sin(a / 2);
  return { x: ax * s, y: ay * s, z: az * s, w: Math.cos(a / 2) };
};

export const mul = (a: Q, b: Q): Q => ({
  x: a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
  y: a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
  z: a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
  w: a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z,
});

export const conj = (q: Q): Q => ({ x: -q.x, y: -q.y, z: -q.z, w: q.w });

export function rotate(q: Q, v: V): V {
  const p = mul(mul(q, { x: v.x, y: v.y, z: v.z, w: 0 }), conj(q));
  return { x: p.x, y: p.y, z: p.z };
}

/** three.js Euler order "XYZ": R = Rx(a) Ry(b) Rz(c). */
export const eulerXYZ = (a: number, b: number, c: number): Q =>
  mul(mul(axisAngle(1, 0, 0, a), axisAngle(0, 1, 0, b)), axisAngle(0, 0, 1, c));
