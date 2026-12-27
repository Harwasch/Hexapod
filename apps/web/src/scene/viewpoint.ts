import * as T from "three";
import { hidden, type Room, type Surface } from "./cutaway";

/** How far the camera looks down, radians: the classic isometric angle. */
const TILT = Math.atan(Math.SQRT1_2);
/** Points read from the surfaces: enough to frame a room, few enough for one frame. */
const POINTS = 20_000;

/** The model fills this share of the clear view. */
const MARGIN = 0.94;

/** A spread of points on the surfaces, in the world. */
export function sample(surfaces: readonly Surface[]) {
  const total = surfaces.reduce((n, s) => n + s.position.length / 3, 0);
  const step = Math.max(1, Math.ceil(total / POINTS));
  const points: T.Vector3[] = [];
  for (const { position, matrix } of surfaces)
    for (let i = 0; i < position.length / 3; i += step) {
      const p = new T.Vector3(position[3 * i], position[3 * i + 1], position[3 * i + 2]);
      points.push(matrix ? p.applyMatrix4(matrix) : p);
    }
  return points;
}

/**
 * Which corner to look from: the one that shows the most of the room once the walls facing
 * the camera are cut, in line with those walls. The list's miniature and the opened place
 * both use it, so a place opens as it looked on the list.
 */
export function corner(points: readonly T.Vector3[], room: Room) {
  const centre = new T.Box3().setFromPoints([...points]).getCenter(new T.Vector3());
  const wall = room.walls[0]?.n ?? [0, 1];
  const turn = Math.atan2(wall[0], wall[1]) + Math.PI / 4;
  let best = { direction: new T.Vector3(1, 1, 1).normalize(), shown: [] as T.Vector3[] };
  for (let quarter = 0; quarter < 4; quarter++) {
    const angle = turn + (quarter * Math.PI) / 2;
    const direction = new T.Vector3(
      Math.sin(angle) * Math.cos(TILT),
      Math.sin(TILT),
      Math.cos(angle) * Math.cos(TILT),
    );
    const eye = direction.clone().multiplyScalar(100).add(centre);
    const shown = points.filter((p) => !hidden(p, eye, room));
    // A clear win only: near ties must not depend on which copy of the scan was read.
    if (shown.length > best.shown.length * 1.02) best = { direction, shown };
  }
  return best;
}

/** Move a perspective camera back along `direction` until the points fill its frame. */
export function frame(
  points: readonly T.Vector3[],
  direction: T.Vector3,
  camera: T.PerspectiveCamera,
  /** Pixels the page's own controls cover, and the view's height. */
  { top = 0, bottom = 0, height = 1 } = {},
) {
  const basis = new T.Matrix4().lookAt(direction, new T.Vector3(), new T.Vector3(0, 1, 0));
  const inverse = basis.clone().invert();
  const local = points.map((p) => p.clone().applyMatrix4(inverse));
  // Stray specks far from the room must not shrink it.
  const range = (axis: "x" | "y" | "z") => {
    const sorted = local.map((p) => p[axis]).sort((a, b) => a - b);
    const at = (q: number) => sorted[Math.round(q * (sorted.length - 1))] ?? 0;
    return [at(0.004), at(0.996)] as const;
  };
  const [x, y, z] = [range("x"), range("y"), range("z")];
  const target = new T.Vector3((x[0] + x[1]) / 2, (y[0] + y[1]) / 2, (z[0] + z[1]) / 2);
  const half = Math.tan(T.MathUtils.degToRad(camera.getEffectiveFOV()) / 2);
  const up = half * (1 - (top + bottom) / height) * MARGIN;
  const across = half * camera.aspect * MARGIN;
  let distance = 0.5;
  for (const p of local) {
    if (p.x < x[0] || p.x > x[1] || p.y < y[0] || p.y > y[1]) continue;
    const near = Math.min(p.z, z[1]) - target.z;
    distance = Math.max(
      distance,
      near + Math.abs(p.x - target.x) / across,
      near + Math.abs(p.y - target.y) / up,
    );
  }
  // Centre it in the clear part of the view.
  target.y -= ((bottom - top) / height) * half * distance;
  const world = target.applyMatrix4(basis);
  return { target: world, eye: direction.clone().multiplyScalar(distance).add(world) };
}
