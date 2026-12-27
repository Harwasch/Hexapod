import * as T from "three";

/** A rigid transform on top of an object as built: [x, y, z, qx, qy, qz, qw]. */
export type Offset = [number, number, number, number, number, number, number];
export const identity: Offset = [0, 0, 0, 0, 0, 0, 1];

export function valid(offset: unknown): offset is Offset {
  if (!Array.isArray(offset) || offset.length !== 7) return false;
  const values = offset as unknown[];
  if (!values.every((v) => typeof v === "number" && Number.isFinite(v) && Math.abs(v) < 1e6))
    return false;
  const [, , , x, y, z, w] = values as number[];
  return Math.hypot(x ?? 0, y ?? 0, z ?? 0, w ?? 0) > 1e-6;
}

export function matrix(offset: Offset | null | undefined, target = new T.Matrix4()) {
  if (!valid(offset)) return target.identity();
  const q = new T.Quaternion(offset[3], offset[4], offset[5], offset[6]).normalize();
  return target.compose(new T.Vector3(offset[0], offset[1], offset[2]), q, new T.Vector3(1, 1, 1));
}

export function fromMatrix(m: T.Matrix4): Offset {
  const p = new T.Vector3(),
    q = new T.Quaternion(),
    s = new T.Vector3();
  m.decompose(p, q, s);
  const r = (v: number) => Math.round(v * 1e9) / 1e9;
  return [r(p.x), r(p.y), r(p.z), r(q.x), r(q.y), r(q.z), r(q.w)];
}

/** Slide the object by `delta` in world space. */
export function moved(offset: Offset | null | undefined, delta: T.Vector3): Offset {
  return fromMatrix(new T.Matrix4().makeTranslation(delta).multiply(matrix(offset)));
}

/** Turn the object about the vertical axis through its current centre `centre`. */
export function turned(
  offset: Offset | null | undefined,
  centre: T.Vector3,
  radians: number,
): Offset {
  const spin = new T.Matrix4()
    .makeTranslation(centre)
    .multiply(new T.Matrix4().makeRotationY(radians))
    .multiply(new T.Matrix4().makeTranslation(centre.clone().negate()));
  return fromMatrix(spin.multiply(matrix(offset)));
}

/** The rigid step that takes `before` to `after`: after = delta * before. */
export function delta(before: Offset | null, after: Offset | null): Offset {
  return fromMatrix(matrix(after).multiply(matrix(before).invert()));
}

export function same(a: Offset | null | undefined, b: Offset | null | undefined) {
  const x = valid(a) ? a : identity,
    y = valid(b) ? b : identity;
  return x.every((v, i) => Math.abs(v - (y[i] ?? 0)) < 1e-5);
}
