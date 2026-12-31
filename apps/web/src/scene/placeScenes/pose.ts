import * as T from "three";
import type { components } from "@twin/contracts";

/**
 * Place-frame pose math for scenes, matching app/services/place_graph.py: +Y is up, a
 * pose is [x, y, z, qx, qy, qz, qw], and yaw turns about +Y so that yaw 0 looks down +Z
 * and yaw t sends (0, 0, 1) to (sin t, 0, cos t).
 */
export type Pose = number[];
export type Scan = components["schemas"]["ScanRead"];
export type ScenePose = components["schemas"]["ScenePose"];
export type PlaceScene = components["schemas"]["PlaceSceneRead"];

/** Where a scene stands on the ground: its anchor scan's origin and heading. */
export interface Ground {
  x: number;
  y: number;
  z: number;
  /** Radians about +Y. */
  yaw: number;
}

/** A hand placement is judged by eye: about a hand's width and a few degrees. */
export const HAND_SIGMA_M = 0.25;
export const HAND_SIGMA_DEG = 5;
export const SLIDE_MS = 600;

/** Rotation about +Y, as place_graph.yaw: atan2(R[0][2], R[2][2]). */
export function yawOf(pose: Pose) {
  const [, , , x = 0, y = 0, z = 0, w = 1] = pose;
  return Math.atan2(2 * (x * z + w * y), 1 - 2 * (x * x + y * y));
}

/** The scan a scene's pose is about, as place_graph.nudge picks it: the first started. */
export function anchorScan(scans: readonly Scan[]) {
  let first: Scan | undefined;
  for (const scan of scans) {
    if (
      !first ||
      scan.startedAt < first.startedAt ||
      (scan.startedAt === first.startedAt && scan.id < first.id)
    )
      first = scan;
  }
  return first;
}

export function groundOf(pose: Pose): Ground {
  return { x: pose[0] ?? 0, y: pose[1] ?? 0, z: pose[2] ?? 0, yaw: yawOf(pose) };
}

export function matrixOf(pose: Pose) {
  return new T.Matrix4().compose(
    new T.Vector3().fromArray(pose),
    new T.Quaternion().fromArray(pose, 3).normalize(),
    new T.Vector3(1, 1, 1),
  );
}

/** place_graph.planar: a turn about +Y, then a shift. */
export function planar(g: Ground) {
  return new T.Matrix4().makeRotationY(g.yaw).setPosition(g.x, g.y, g.z);
}

/**
 * The place-frame move that takes the scene's anchor origin to `target`, flattened to a
 * shift and a turn about +Y, as the server applies a `set` to every scan of the scene.
 */
export function moveTo(origin: Pose, target: Ground) {
  return planar(target).multiply(planar(groundOf(origin)).invert());
}

/** Drag on the ground: the scene follows the pointer's shift, at its own height. */
export function dragged(
  start: Ground,
  from: { x: number; z: number },
  to: { x: number; z: number },
) {
  return { ...start, x: start.x + to.x - from.x, z: start.z + to.z - from.z };
}

/** Turn with the yaw handle: by the angle the pointer swept about the scene's origin. */
export function turned(
  start: Ground,
  from: { x: number; z: number },
  to: { x: number; z: number },
) {
  const angle = (p: { x: number; z: number }) => Math.atan2(p.x - start.x, p.z - start.z);
  return { ...start, yaw: wrap(start.yaw + angle(to) - angle(from)) };
}

/** Into (-pi, pi]. */
export function wrap(angle: number) {
  const turn = 2 * Math.PI;
  const out = angle - turn * Math.floor((angle + Math.PI) / turn);
  return out === -Math.PI ? Math.PI : out;
}

const round = (value: number, places: number) => {
  const out = Math.round(value * 10 ** places) / 10 ** places;
  return Object.is(out, -0) ? 0 : out;
};

/** POST /places/{id}/scenes/{group}/pose: the anchor origin's new place-frame pose. */
export function poseBody(g: Ground): ScenePose {
  return {
    mode: "set",
    x: round(g.x, 4),
    y: round(g.y, 4),
    z: round(g.z, 4),
    yawDeg: round((wrap(g.yaw) * 180) / Math.PI, 3),
    uncertaintyM: HAND_SIGMA_M,
    uncertaintyDeg: HAND_SIGMA_DEG,
  };
}

/** Ease in and out, so a slide starts and lands gently. */
export function ease(t: number) {
  const k = Math.min(1, Math.max(0, t));
  return k < 0.5 ? 4 * k * k * k : 1 - (-2 * k + 2) ** 3 / 2;
}

const scratch = {
  pa: new T.Vector3(),
  pb: new T.Vector3(),
  qa: new T.Quaternion(),
  qb: new T.Quaternion(),
  s: new T.Vector3(),
};
/** Rigid poses between a and b: positions lerp, rotations slerp. */
export function between(a: T.Matrix4, b: T.Matrix4, t: number, out = new T.Matrix4()) {
  const { pa, pb, qa, qb, s } = scratch;
  a.decompose(pa, qa, s);
  b.decompose(pb, qb, s);
  return out.compose(pa.lerp(pb, t), qa.slerp(qb, t), s.set(1, 1, 1));
}

/** One identity per drawn pose, to tell which element row (and so which scan) a node shows. */
export function poseKey(position: ArrayLike<number>, quaternion: ArrayLike<number>) {
  const q = new T.Quaternion(
    quaternion[0] ?? 0,
    quaternion[1] ?? 0,
    quaternion[2] ?? 0,
    quaternion[3] ?? 1,
  ).normalize();
  // q and -q are the same turn.
  const sign = q.w < 0 ? -1 : 1;
  const parts = [position[0] ?? 0, position[1] ?? 0, position[2] ?? 0];
  return [...parts, q.x * sign, q.y * sign, q.z * sign, q.w * sign]
    .map((v) => round(v, 4).toFixed(4))
    .join(",");
}

/** The sensor in an element id: `mesh:<sensor>:<anchor>`, `kf:<sensor>:<ms>` or `real:<sensor>:…`. */
export function sensorOf(id: string) {
  const [kind, sensor] = id.split(":");
  return (kind === "mesh" || kind === "kf" || kind === "real") && sensor ? sensor : undefined;
}

export interface Move {
  scanId: string;
  from: { pose: Pose };
  to: { pose: Pose };
}
/** The moves of a placement batch (a reply or a `scene-placed` event), checked. */
export function movesOf(payload: unknown): Move[] {
  const moves = (payload as { moves?: unknown } | null)?.moves;
  if (!Array.isArray(moves)) return [];
  const pose = (value: unknown): value is Pose =>
    Array.isArray(value) && value.length === 7 && value.every(Number.isFinite);
  return moves.filter(
    (m): m is Move =>
      !!m &&
      typeof (m as Move).scanId === "string" &&
      pose((m as Move).from?.pose) &&
      pose((m as Move).to?.pose),
  );
}
