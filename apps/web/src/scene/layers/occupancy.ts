import * as T from "three";

/**
 * Where surface is drawn now, as counts of pieces per small cube of the place. A piece of
 * surface may leave only where another one stands: this answers where that is.
 */
const SIZE = 0.05;
/** A revised surface may move this far along its own normal and still be the same surface. */
const DRIFT = 2;
/** Long triangles are sampled this many times along an edge at most. */
const SPLITS = 24;

export type Keys = readonly number[];
export type Occupancy = ReturnType<typeof occupancy>;

export function occupancy(size = SIZE) {
  const cells = new Map<number, number>();
  // 17 bits an axis: 6.5 km at 5 cm. Numbers hash far faster than strings here.
  const key = (x: number, y: number, z: number) =>
    ((x & 0x1ffff) * 0x20000 + (y & 0x1ffff)) * 0x20000 + (z & 0x1ffff);
  const near = (x: number, y: number, z: number) => {
    for (let i = -1; i <= 1; i++)
      for (let j = -1; j <= 1; j++)
        for (let k = -1; k <= 1; k++) if (cells.has(key(x + i, y + j, z + k))) return true;
    return false;
  };
  const at = (v: number) => Math.floor(v / size);
  const api = {
    /** Changes whenever surface was added or taken away. */
    revision: 0,
    add(root: T.Object3D): Keys {
      const keys = new Set<number>();
      const p = new T.Vector3();
      eachTriangle(root, (a, b, c) => {
        const long = Math.max(a.distanceTo(b), b.distanceTo(c), c.distanceTo(a));
        middle.copy(a).add(b).add(c).divideScalar(3);
        const n = Math.min(SPLITS, Math.max(1, Math.ceil((2 * long) / size)));
        for (let i = 0; i <= n; i++)
          for (let j = 0; j <= n - i; j++) {
            p.set(0, 0, 0)
              .addScaledVector(a, i / n)
              .addScaledVector(b, j / n)
              .addScaledVector(c, (n - i - j) / n)
              // An edge on the border of a cube must not fill the next one.
              .lerp(middle, 0.02);
            keys.add(key(at(p.x), at(p.y), at(p.z)));
          }
      });
      for (const k of keys) cells.set(k, (cells.get(k) ?? 0) + 1);
      api.revision++;
      return [...keys];
    },
    remove(keys: Keys | undefined) {
      if (!keys?.length) return;
      for (const k of keys) {
        const left = (cells.get(k) ?? 0) - 1;
        if (left > 0) cells.set(k, left);
        else cells.delete(k);
      }
      api.revision++;
    },
    /** Whether surface is within about a cube of this point. */
    near: (p: T.Vector3) => near(at(p.x), at(p.y), at(p.z)),
    /**
     * Whether surface stands in for all of this triangle: right there, looser along its normal,
     * and reaches `margin` metres past it.
     */
    covers: (a: T.Vector3, b: T.Vector3, c: T.Vector3, margin = 0): boolean => {
      normal
        .subVectors(b, a)
        .cross(edge.subVectors(c, a))
        .normalize()
        .multiplyScalar(size / 2);
      middle.copy(a).add(b).add(c).divideScalar(3);
      const stands = (p: T.Vector3) => {
        for (let s = -2 * DRIFT; s <= 2 * DRIFT; s++)
          if (
            cells.has(key(at(p.x + s * normal.x), at(p.y + s * normal.y), at(p.z + s * normal.z)))
          )
            return true;
        return false;
      };
      if (!stands(middle)) return false;
      return [a, b, c].every((corner) => {
        if (!margin) return stands(probe.copy(corner).lerp(middle, 0.3));
        probe.subVectors(corner, middle);
        return stands(probe.setLength(probe.length() + margin).add(middle));
      });
    },
  };
  return api;
}
const normal = new T.Vector3(),
  edge = new T.Vector3(),
  middle = new T.Vector3(),
  probe = new T.Vector3();

type Visit = (a: T.Vector3, b: T.Vector3, c: T.Vector3) => unknown;

/** Every distinct geometry drawn under `root` with its place in the world. */
function drawn(root: T.Object3D) {
  const found = new Map<T.BufferGeometry, T.Mesh>();
  root.updateWorldMatrix(true, true);
  root.traverse((node) => {
    if (node instanceof T.Mesh && !found.has(node.geometry as T.BufferGeometry))
      found.set(node.geometry as T.BufferGeometry, node as T.Mesh);
  });
  return found;
}

function eachTriangle(root: T.Object3D, visit: Visit) {
  const a = new T.Vector3(),
    b = new T.Vector3(),
    c = new T.Vector3();
  for (const [geometry, node] of drawn(root)) {
    const position = geometry.getAttribute("position");
    const index = geometry.index;
    const count = index ? index.count : position.count;
    for (let i = 0; i + 2 < count; i += 3) {
      const [x, y, z] = index
        ? [index.getX(i), index.getX(i + 1), index.getX(i + 2)]
        : [i, i + 1, i + 2];
      if (x === y) continue; // Already taken out by `trim`.
      a.fromBufferAttribute(position, x).applyMatrix4(node.matrixWorld);
      b.fromBufferAttribute(position, y).applyMatrix4(node.matrixWorld);
      c.fromBufferAttribute(position, z).applyMatrix4(node.matrixWorld);
      visit(a, b, c);
    }
  }
}

/** Take the triangles `gone` names out of what `root` draws, in place. How many are left. */
export function trim(root: T.Object3D, gone: Visit) {
  let left = 0;
  const a = new T.Vector3(),
    b = new T.Vector3(),
    c = new T.Vector3();
  for (const [geometry, node] of drawn(root)) {
    const position = geometry.getAttribute("position");
    const index = geometry.index;
    if (!index) continue;
    let cut = 0;
    for (let i = 0; i + 2 < index.count; i += 3) {
      const x = index.getX(i),
        y = index.getX(i + 1),
        z = index.getX(i + 2);
      if (x === y) continue;
      a.fromBufferAttribute(position, x).applyMatrix4(node.matrixWorld);
      b.fromBufferAttribute(position, y).applyMatrix4(node.matrixWorld);
      c.fromBufferAttribute(position, z).applyMatrix4(node.matrixWorld);
      if (gone(a, b, c)) {
        // A triangle with no area draws nothing, and the buffer keeps its size.
        index.setX(i, x);
        index.setX(i + 1, x);
        index.setX(i + 2, x);
        cut++;
      } else left++;
    }
    if (!cut) continue;
    index.needsUpdate = true;
    for (const child of node.children)
      if (child instanceof T.LineSegments) {
        (child.geometry as T.BufferGeometry).dispose();
        child.geometry = new T.WireframeGeometry(geometry);
      }
  }
  return left;
}

/** One look of a phone: where it was, its lens, and how far everything in view was. */
export interface Look {
  sensor: string;
  ms: number;
  /** Position and turn in the place, camera looking down -Z. */
  pose: number[];
  /** Normalized intrinsics, as `Photo.k`. */
  k: readonly [number, number, number, number];
  depth: { w: number; h: number; data: Float32Array };
}

/**
 * Whether this look saw past a point: everything around it in the picture is clearly further
 * away. What was there has gone.
 */
export function seesPast(look: Look) {
  const view = new T.Matrix4()
    .compose(
      new T.Vector3().fromArray(look.pose),
      new T.Quaternion().fromArray(look.pose, 3).normalize(),
      new T.Vector3(1, 1, 1),
    )
    .invert();
  const { w, h, data } = look.depth;
  const [fx, fy, cx, cy] = look.k;
  const c = new T.Vector3();
  return (p: T.Vector3) => {
    c.copy(p).applyMatrix4(view);
    const z = -c.z;
    if (z < 0.2 || z > 5) return false;
    const x = Math.floor(((fx * c.x) / z + cx) * w),
      y = Math.floor((cy - (fy * c.y) / z) * h);
    if (x < 1 || y < 1 || x >= w - 1 || y >= h - 1) return false;
    const clear = z + Math.max(0.15, 0.08 * z);
    for (let j = -1; j <= 1; j++)
      for (let i = -1; i <= 1; i++) if (!((data[(y + j) * w + x + i] ?? 0) > clear)) return false;
    return true;
  };
}
