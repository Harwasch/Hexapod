import { Quaternion, Vector3, type PerspectiveCamera } from "three";

export const kinds = {
  mayFly: { label: "May fly", color: "var(--mute)", dash: "8 5" },
  scan: { label: "To scan", color: "var(--ink)", dash: "" },
  done: { label: "Scanned", color: "var(--live)", dash: "" },
  found: { label: "Found", color: "var(--live)", dash: "3 5" },
  avoid: { label: "Avoid", color: "var(--recording)", dash: "" },
};
export interface Outline {
  id: string;
  name: string;
  outline: number[][];
  error: number;
  floor?: number | null;
  ceiling?: number | null;
}
export interface Zone extends Outline {
  kind: keyof typeof kinds;
}

export function uncertainty(m: number) {
  return (
    "±" + (m < 1 && m > 0 ? String(Number((m * 100).toPrecision(3))) + " cm" : String(m) + " m")
  );
}

type Point = [number, number];
function cross(a: Point, b: Point, c: Point) {
  return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
}
function straddles(a: Point, b: Point, c: Point, d: Point) {
  const x = cross(a, b, c),
    y = cross(a, b, d);
  return Math.abs(x) <= 1e-7 || Math.abs(y) <= 1e-7 || x > 0 !== y > 0;
}
const same = (a: Point, b: Point) => a[0] === b[0] && a[1] === b[1];
const coordinate = (n: number) => Number.isFinite(n) && Math.abs(n) <= 1e6;

/** Reject ambiguous rings before displaying or confirming them. Never repair
 * or simplify a proposal. The final, repeated point is optional on the wire. */
export function validOutline(area: Outline) {
  if (
    !area ||
    typeof area.id !== "string" ||
    !area.id ||
    typeof area.name !== "string" ||
    !Number.isFinite(area.error) ||
    area.error < 0 ||
    (area.floor == null
      ? area.ceiling != null
      : !coordinate(area.floor) ||
        area.ceiling == null ||
        !coordinate(area.ceiling) ||
        area.floor >= area.ceiling)
  )
    return false;
  const p = area.outline;
  if (
    !Array.isArray(p) ||
    p.length < 3 ||
    p.length > 513 ||
    p.some((a) => !Array.isArray(a) || a.length !== 2 || !a.every(coordinate))
  )
    return false;
  const first = p[0] as Point;
  const n = same(first, p[p.length - 1] as Point) ? p.length - 1 : p.length;
  if (n < 3 || n > 512) return false;
  const point = (i: number) => p[i % n] as Point;
  let twice = 0;
  for (let i = 0; i < n; i++) {
    const a = point(i),
      b = point(i + 1),
      c = point(i + 2);
    if (
      Math.hypot(a[0] - b[0], a[1] - b[1]) <= 1e-7 ||
      (Math.abs(cross(a, b, c)) <= 1e-7 &&
        (a[0] - b[0]) * (c[0] - b[0]) + (a[1] - b[1]) * (c[1] - b[1]) >= 0)
    )
      return false;
    twice += cross(point(0), a, b);
    for (let j = i + 2; j < n; j++) {
      if (i === 0 && j === n - 1) continue;
      const d = point(j),
        e = point(j + 1);
      if (
        ([0, 1] as const).some(
          (k) =>
            Math.max(a[k], b[k]) < Math.min(d[k], e[k]) ||
            Math.max(d[k], e[k]) < Math.min(a[k], b[k]),
        )
      )
        continue;
      if (straddles(a, b, d, e) && straddles(d, e, a, b)) return false;
    }
  }
  return Math.abs(twice) > 1e-7;
}

export function place(zones: Zone[], pose: number[]) {
  if (
    pose.length !== 7 ||
    !pose.every(coordinate) ||
    Math.abs(Math.hypot(...pose.slice(3)) - 1) > 0.001
  )
    return [];
  const rotation = new Quaternion().fromArray(pose, 3).normalize();
  const origin = new Vector3().fromArray(pose);
  return zones.map((zone) => ({
    zone,
    points: zone.outline.map((p) =>
      new Vector3(p[0], zone.floor ?? 0, p[1]).applyQuaternion(rotation).add(origin),
    ),
  }));
}

/** Clip in camera space before dividing by depth. A point behind the eye
 * must never wrap round into a second outline in front of the pilot. */
export function project(points: Vector3[], camera: PerspectiveCamera, w: number, h: number) {
  const local = points.map((v) => v.clone().applyMatrix4(camera.matrixWorldInverse));
  const output: Vector3[] = [];
  let prior = local.at(-1);
  for (const p of local) {
    if (prior && p.z <= -camera.near !== prior.z <= -camera.near) {
      output.push(
        prior
          .clone()
          .lerp(p, (-camera.near - prior.z) / (p.z - prior.z))
          .setZ(-camera.near),
      );
    }
    if (p.z <= -camera.near) output.push(p.clone());
    prior = p;
  }
  return output.map((v) => {
    const clipped = v.z >= -camera.near || v.z <= -camera.far;
    v.applyMatrix4(camera.projectionMatrix);
    return { clipped, x: ((v.x + 1) * w) / 2, y: ((1 - v.y) * h) / 2 };
  });
}
