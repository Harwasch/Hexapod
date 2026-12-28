import * as T from "three";

/**
 * Photo selection for the Real view: the LiDAR mesh textured by projecting the
 * phone's keyframe photos onto it. Pure maths, so it is tested without WebGL.
 *
 * A photo's worth at a surface point is the image detail it puts there: pixels
 * per metre along the sensor's u axis (fx × pixels / depth), times the cosine of
 * the view angle, times a sharpness weight, faded near the image border so
 * neighbouring photos blend instead of seaming. Occluded points (behind the
 * photo's own LiDAR depth) score zero.
 */
export interface Photo {
  id: string;
  version: number;
  /** World to camera (camera looks down -Z, +Y up). */
  view: T.Matrix4;
  eye: T.Vector3;
  /** Normalized intrinsics: u = fx · x / z + cx, v = cy − fy · y / z, both 0..1, v down. */
  k: readonly [number, number, number, number];
  /** Sensor pixels along u of the photo this score is for. */
  pixels: number;
  /** Depth at pixel centres, metres; 0 is unknown. */
  depth: { w: number; h: number; data: Float32Array };
  /** 0..1; 1 for a sharp photo. */
  sharp: number;
}

/** Sample points of one surface cell with their unit normals, world frame. */
export interface Samples {
  points: Float32Array;
  normals: Float32Array;
}

export const NEAR = 0.1;
export const FAR = 8;
/** Image border share faded out, so photos blend at their edges. */
export const EDGE = 0.04;
/** Points this far behind the photo's own depth (plus a share of it) are occluded. */
export const OCCLUDED = 0.05;
export const OCCLUDED_SHARE = 0.04;

export function viewOf(pose: number[]) {
  const world = new T.Matrix4().compose(
    new T.Vector3().fromArray(pose),
    new T.Quaternion().fromArray(pose, 3).normalize(),
    new T.Vector3(1, 1, 1),
  );
  return { view: world.clone().invert(), eye: new T.Vector3().fromArray(pose) };
}

const c = new T.Vector3();
const n = new T.Vector3();
/** Image detail, px/m, the photo puts at point `p` with normal `normal`; 0 if unseen. */
export function density(photo: Photo, p: T.Vector3, normal: T.Vector3) {
  c.copy(p).applyMatrix4(photo.view);
  const z = -c.z;
  if (z < NEAR || z > FAR) return 0;
  const [fx, fy, cx, cy] = photo.k;
  const u = (fx * c.x) / z + cx,
    v = cy - (fy * c.y) / z;
  const border = Math.min(u, 1 - u, v, 1 - v);
  if (border <= 0) return 0;
  const { w, h, data } = photo.depth;
  const d = data[Math.min(h - 1, Math.floor(v * h)) * w + Math.min(w - 1, Math.floor(u * w))] ?? 0;
  if (d > 0 && z > d * (1 + OCCLUDED_SHARE) + OCCLUDED) return 0;
  n.copy(normal).transformDirection(photo.view);
  const cos = Math.abs(n.dot(c.normalize()));
  const edge = Math.min(1, border / EDGE);
  return ((fx * photo.pixels) / z) * cos * photo.sharp * edge * edge * (3 - 2 * edge);
}

/** Up to `max` triangle centroids and face normals of a geometry, in world frame. */
export function samples(geometry: T.BufferGeometry, matrix?: T.Matrix4, max = 48): Samples {
  const position = geometry.getAttribute("position");
  const index = geometry.index;
  const count = Math.floor((index ? index.count : position.count) / 3);
  const stride = Math.max(1, count / max);
  const taken = Math.min(count, max);
  const points = new Float32Array(taken * 3),
    normals = new Float32Array(taken * 3);
  const a = new T.Vector3(),
    b = new T.Vector3(),
    d = new T.Vector3();
  const corner = (t: number, j: number, out: T.Vector3) => {
    const i = index ? index.getX(3 * t + j) : 3 * t + j;
    out.fromBufferAttribute(position, i);
    if (matrix) out.applyMatrix4(matrix);
  };
  for (let s = 0; s < taken; s++) {
    const t = Math.floor(s * stride);
    corner(t, 0, a);
    corner(t, 1, b);
    corner(t, 2, d);
    const centre = a.clone().add(b).add(d).divideScalar(3);
    const normal = b.sub(a).cross(d.sub(a)).normalize();
    centre.toArray(points, s * 3);
    normal.toArray(normals, s * 3);
  }
  return { points, normals };
}

/**
 * Whether the photo's view can reach a ball at all. Most cells of a place are nowhere near
 * most photos, and this answers those without scoring a single sample.
 */
export function reaches(photo: Pick<Photo, "view" | "k">, centre: T.Vector3, radius: number) {
  c.copy(centre).applyMatrix4(photo.view);
  const z = -c.z;
  if (z + radius < NEAR || z - radius > FAR) return false;
  const [fx, fy, cx, cy] = photo.k;
  // The image borders u = 0, u = 1, v = 0 and v = 1 as planes through the camera.
  return (
    fx * c.x + cx * z > -radius * Math.hypot(fx, cx) &&
    (1 - cx) * z - fx * c.x > -radius * Math.hypot(fx, 1 - cx) &&
    cy * z - fy * c.y > -radius * Math.hypot(fy, cy) &&
    (1 - cy) * z + fy * c.y > -radius * Math.hypot(fy, 1 - cy)
  );
}

/** Each photo's density at every sample, or undefined when it sees none of them. */
export function column(photo: Photo, s: Samples) {
  const count = s.points.length / 3;
  let out: Float32Array | undefined;
  const p = new T.Vector3(),
    q = new T.Vector3();
  for (let i = 0; i < count; i++) {
    const value = density(photo, p.fromArray(s.points, i * 3), q.fromArray(s.normals, i * 3));
    if (value > 0) (out ??= new Float32Array(count))[i] = value;
  }
  return out;
}

/** A photo must put this much more detail on a point to take it from one shown there. */
export const BETTER = 1.4;
/** Least gain worth a change, in doublings of detail averaged over the samples. */
const WORTH = 0.02;

/**
 * Pick at most `k` photos for one cell, greedily: each pick adds the most
 * log-detail over the samples, beyond what earlier picks already give there.
 * A coarser photo of a point some pick already shows sharper adds nothing, so
 * it can never displace that pick: detail at a point only goes up.
 *
 * `held` are the photos the cell shows now. Two photos of one place never match
 * exactly (light, exposure, a centimetre of tracking), so each change is seen.
 * One that is only slightly sharper does not get to make it.
 */
export function choose(
  columns: Map<string, Float32Array>,
  k: number,
  held: ReadonlySet<string> = new Set(),
) {
  const first = columns.values().next().value;
  if (!first) return [];
  const best = new Float32Array(first.length);
  const picked: string[] = [];
  const left = new Map(columns);
  while (picked.length < k && left.size) {
    let top = held.size ? WORTH * first.length : 1e-3;
    let pick: string | undefined;
    for (const [id, values] of left) {
      const worth = held.has(id) ? BETTER : 1;
      let gain = 0;
      for (let i = 0; i < values.length; i++) {
        const v = (values[i] ?? 0) * worth;
        const b = best[i] ?? 0;
        if (v > b) gain += Math.log2(1 + v) - Math.log2(1 + b);
      }
      if (gain > top) {
        top = gain;
        pick = id;
      }
    }
    if (pick === undefined) break;
    const values = left.get(pick) ?? new Float32Array(0);
    const worth = held.has(pick) ? BETTER : 1;
    for (let i = 0; i < values.length; i++)
      best[i] = Math.max(best[i] ?? 0, (values[i] ?? 0) * worth);
    left.delete(pick);
    picked.push(pick);
  }
  return picked;
}

/** Variance of the 4-neighbour Laplacian of a grey image (0..255): high when sharp. */
export function laplacian(gray: ArrayLike<number>, w: number, h: number) {
  let sum = 0,
    squares = 0,
    count = 0;
  for (let y = 1; y < h - 1; y++)
    for (let x = 1; x < w - 1; x++) {
      const i = y * w + x;
      const value =
        (gray[i - 1] ?? 0) +
        (gray[i + 1] ?? 0) +
        (gray[i - w] ?? 0) +
        (gray[i + w] ?? 0) -
        4 * (gray[i] ?? 0);
      sum += value;
      squares += value * value;
      count++;
    }
  if (!count) return 0;
  const mean = sum / count;
  return squares / count - mean * mean;
}

/**
 * Sharpness weight from a Laplacian variance. The buildup worker already drops
 * keyframes under 12 (geometry.py Selector); detail scales with the square root
 * of the variance, so a photo at a quarter of `reference` weighs half.
 */
export function sharpWeight(variance: number, reference = 400) {
  return Math.min(1, Math.max(0.3, Math.sqrt(Math.max(0, variance) / reference)));
}

/** Split a geometry into cells about `size` metres across, by triangle centroid. */
export function split(geometry: T.BufferGeometry, size = 1.2): T.BufferGeometry[] {
  geometry.computeBoundingBox();
  const box = geometry.boundingBox;
  if (!box || box.isEmpty()) return [geometry];
  const extent = box.getSize(new T.Vector3());
  if (Math.max(extent.x, extent.y, extent.z) <= size * 1.25) return [geometry];
  const position = geometry.getAttribute("position");
  const index = geometry.index;
  const count = Math.floor((index ? index.count : position.count) / 3);
  const cells = new Map<string, number[]>();
  const a = new T.Vector3();
  for (let t = 0; t < count; t++) {
    let x = 0,
      y = 0,
      z = 0;
    for (let j = 0; j < 3; j++) {
      a.fromBufferAttribute(position, index ? index.getX(3 * t + j) : 3 * t + j);
      x += a.x;
      y += a.y;
      z += a.z;
    }
    const key = [x, y, z].map((v) => Math.floor(v / 3 / size)).join(",");
    let list = cells.get(key);
    if (!list) cells.set(key, (list = []));
    list.push(t);
  }
  if (cells.size < 2) return [geometry];
  return [...cells.values()].map((triangles) => {
    const remap = new Map<number, number>();
    const values: number[] = [];
    const indices: number[] = [];
    for (const t of triangles)
      for (let j = 0; j < 3; j++) {
        const i = index ? index.getX(3 * t + j) : 3 * t + j;
        let at = remap.get(i);
        if (at === undefined) {
          at = remap.size;
          remap.set(i, at);
          values.push(position.getX(i), position.getY(i), position.getZ(i));
        }
        indices.push(at);
      }
    const part = new T.BufferGeometry();
    part.setAttribute("position", new T.Float32BufferAttribute(values, 3));
    part.setIndex(indices);
    return part;
  });
}
