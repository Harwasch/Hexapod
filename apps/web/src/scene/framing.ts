import type { Element } from "./store";

type V3 = [number, number, number];
export interface Framing {
  target: V3;
  /** Metres from the target, far enough to hold everything. */
  distance: number;
  /** Radians about the vertical: the side it was photographed from. */
  azimuth: number;
}

const middle = (values: number[]) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)] ?? 0;
};
/** The value a share `q` of the way up the sorted list. */
const share = (values: number[], q: number) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.round(q * (sorted.length - 1))] ?? 0;
};

/** Where to stand to see a whole new scan, or null while there is nothing to see. Medians and
 * 10th/90th percentiles, so one stray surface doesn't push the rest into the distance. */
export function framing(elements: readonly Element[], aspect: number): Framing | null {
  const seen = elements.filter(
    (e) => (e.layer === "photo" || e.layer === "mesh") && e.bounds?.length === 6 && !e.supersededAt,
  );
  const boxes = seen.map((e) => e.bounds ?? []);
  if (!boxes.length) return null;
  const low = [0, 1, 2].map((axis) =>
    share(
      boxes.map((b) => b[axis] ?? 0),
      0.1,
    ),
  ) as V3;
  const high = [3, 4, 5].map((axis) =>
    share(
      boxes.map((b) => b[axis] ?? 0),
      0.9,
    ),
  ) as V3;
  const target = low.map((v, axis) => (v + (high[axis] ?? v)) / 2) as V3;
  const radius = Math.max(0.5, Math.hypot(...low.map((v, axis) => (high[axis] ?? v) - v)) / 2);
  const poses = seen.flatMap((e) => (e.class === "keyframe" && e.pose ? [e.pose] : []));
  const x = middle(poses.map((p) => p[0] ?? 0)) - target[0];
  const z = middle(poses.map((p) => p[2] ?? 0)) - target[2];
  const azimuth = poses.length && Math.hypot(x, z) > 0.05 ? Math.atan2(x, z) : 0;
  // The view is 44 degrees tall, and a phone held upright is narrower still.
  const half = Math.atan(Math.tan((22 * Math.PI) / 180) * Math.min(1, aspect));
  return { target, distance: (radius / Math.sin(half)) * 0.8, azimuth };
}

/** The eye for a framing, `turn` radians round from where the photos were taken. */
export function eye({ target, distance, azimuth }: Framing, turn = 0, raise = 0.42): V3 {
  const flat = Math.cos(raise) * distance;
  return [
    target[0] + Math.sin(azimuth + turn) * flat,
    target[1] + Math.sin(raise) * distance,
    target[2] + Math.cos(azimuth + turn) * flat,
  ];
}
