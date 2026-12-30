import { Vector3 } from "three";
import type { Framing } from "./framing";

export const TURN = 0.55;
export const TILT = 0.5;
const FILL = 0.8;
const SLOPE = FILL * Math.tan((22 * Math.PI) / 180);

/** Ignore isolated fragments beyond the main spread of the surface, even if they
 * share a single mesh and hence a bounding box with the rest of the scan. */
function extent(points: readonly Vector3[], axis: "x" | "y" | "z") {
  const a = points.map((p) => p[axis]).sort((a, b) => a - b);
  const low = a[Math.floor(a.length * 0.1)] ?? 0;
  const high = a[Math.floor(a.length * 0.9)] ?? 0;
  const padding = Math.max(1, (high - low) * 1.5);
  return { min: low - padding, max: high + padding };
}

/** Fit in camera space. Each point sets a minimum eye distance on each of
 * the four sides of the perspective frustum. Balance opposite sides, then
 * centre the shorter dimension at the resulting distance. */
export function surfaceFrame(
  points: readonly Vector3[],
  aspect: number,
  horizontalFill = FILL,
): Framing | null {
  if (!points.length || aspect <= 0) return null;
  const x = extent(points, "x"),
    y = extent(points, "y"),
    z = extent(points, "z");
  const back = new Vector3(
    Math.sin(TURN) * Math.cos(TILT),
    Math.sin(TILT),
    Math.cos(TURN) * Math.cos(TILT),
  );
  const right = new Vector3(Math.cos(TURN), 0, -Math.sin(TURN));
  const up = back.clone().cross(right);
  const local: Vector3[] = [];
  let near = -Infinity,
    far = Infinity;
  for (const p of points) {
    if (p.x < x.min || p.x > x.max || p.y < y.min || p.y > y.max || p.z < z.min || p.z > z.max)
      continue;
    const depth = back.dot(p);
    near = Math.max(near, depth);
    far = Math.min(far, depth);
    local.push(new Vector3(right.dot(p), up.dot(p), depth));
  }
  // A single triangle can be the first patch of a much larger live
  // scan. Keep the existing orbit until there is a surface to frame.
  if (local.length < 4) return null;
  function edges(axis: "x" | "y", slope: number) {
    let low = Infinity,
      high = -Infinity;
    for (const p of local) {
      low = Math.min(low, p[axis] - slope * p.z);
      high = Math.max(high, p[axis] + slope * p.z);
    }
    return { centre: (low + high) / 2, reach: (high - low) / 2 };
  }
  const horizontal = (SLOPE * aspect * horizontalFill) / FILL;
  const distance = Math.max(
    near + 0.3,
    edges("x", horizontal).reach / horizontal,
    edges("y", SLOPE).reach / SLOPE,
  );
  function centre(axis: "x" | "y", limit: number) {
    let min = 0,
      max = limit;
    for (let i = 0; i < 12; i++) {
      const slope = (min + max) / 2;
      if (edges(axis, slope).reach > slope * distance) min = slope;
      else max = slope;
    }
    return edges(axis, max).centre;
  }
  const middle = (near + far) / 2;
  const target = back
    .multiplyScalar(middle)
    .addScaledVector(right, centre("x", horizontal))
    .addScaledVector(up, centre("y", SLOPE));
  return { target: target.toArray(), distance: distance - middle, azimuth: 0 };
}
