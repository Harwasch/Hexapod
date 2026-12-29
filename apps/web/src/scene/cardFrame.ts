import * as T from "three";
import { CEILING_BAND, hidden, type Room, type Surface } from "./cutaway";

/** How far the camera looks down, radians: the classic isometric angle. */
const TILT = Math.atan(Math.SQRT1_2);
/** Points read from the surfaces: enough to frame a room, few enough for one frame. */
const POINTS = 20_000;
// Coarse tiles share seams within a 3 cm cell.
const WELD = 0.03;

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

/** A camera below the topmost downward plane is useful evidence when the
 * floor is missing. Keep more wall on these short scans, cutting just 12 cm
 * below the roof rather than losing a full ceiling band of detail. */
export function openRoof(room: Room, box: T.Box3, cameraHeights: number[]) {
  const roof = room.ceiling;
  if (roof === null) return false;
  if (roof >= box.max.y - CEILING_BAND && roof - room.floor >= 1.8) return false;
  const partial =
    roof >= box.max.y - 0.15 && roof - box.min.y > 0.8 && cameraHeights.some((y) => y < roof - 0.3);
  room.ceiling = partial ? roof + CEILING_BAND - 0.12 : null;
  return partial;
}

/** Without a floor most detail is on vertical surfaces. Look more squarely
 * at the wider wall, keeping enough of the return wall to show depth. */
function partialView(points: readonly T.Vector3[], turn: number) {
  const axis = new T.Vector3(Math.sin(turn), 0, Math.cos(turn));
  const across = new T.Vector3(axis.z, 0, -axis.x);
  function span(direction: T.Vector3) {
    let min = Infinity,
      max = -Infinity;
    for (const p of points) {
      const d = p.dot(direction);
      min = Math.min(min, d);
      max = Math.max(max, d);
    }
    return max - min;
  }
  const width = span(across),
    depth = span(axis);
  return T.MathUtils.degToRad(width > depth * 1.3 ? 26 : depth > width * 1.3 ? 64 : 45);
}

/**
 * Which corner to look from: the one that shows the most of the room once the walls facing
 * the camera are cut, in line with those walls.
 */
export function corner(points: readonly T.Vector3[], room: Room, partial = false) {
  const centre = new T.Box3().setFromPoints([...points]).getCenter(new T.Vector3());
  const wall = room.walls[0]?.n ?? [0, 1];
  const turn = Math.atan2(wall[0], wall[1]);
  const yaw = partial ? partialView(points, turn) : Math.PI / 4;
  const tilt = partial ? T.MathUtils.degToRad(20) : TILT;
  let best = { direction: new T.Vector3(1, 1, 1).normalize(), shown: [] as T.Vector3[] };
  for (let quarter = 0; quarter < 4; quarter++) {
    const angle = turn + Math.ceil(quarter / 2) * Math.PI + (quarter % 2 ? -yaw : yaw);
    const direction = new T.Vector3(
      Math.sin(angle) * Math.cos(tilt),
      Math.sin(tilt),
      Math.cos(angle) * Math.cos(tilt),
    );
    const eye = direction.clone().multiplyScalar(100).add(centre);
    const shown = points.filter((p) => !hidden(p, eye, room));
    // A clear win only: near ties must not depend on which copy of the scan was read.
    if (shown.length > best.shown.length * 1.02) best = { direction, shown };
  }
  return best;
}

export interface Solid {
  /** World-space corners, nine numbers per triangle. */
  corners: Float32Array;
  geometry: T.BufferGeometry;
}

export function solid(mesh: T.Mesh): Solid {
  const { geometry } = mesh;
  const position = geometry.getAttribute("position");
  const { index } = geometry;
  const count = Math.floor((index ? index.count : position.count) / 3) * 3;
  const corners = new Float32Array(count * 3);
  const v = new T.Vector3();
  for (let i = 0; i < count; i++) {
    v.fromBufferAttribute(position, index ? index.getX(i) : i).applyMatrix4(mesh.matrixWorld);
    v.toArray(corners, i * 3);
  }
  return { corners, geometry };
}

/** Which triangles belong to a piece worth showing: the room, not the crumbs around it. */
export function pieces(solids: readonly Pick<Solid, "corners">[]) {
  const parent: number[] = [];
  const up = (i: number) => parent[i] ?? i;
  const find = (i: number) => {
    let root = i;
    while (up(root) !== root) root = up(root);
    for (let at = i; at !== root;) {
      const next = up(at);
      parent[at] = root;
      at = next;
    }
    return root;
  };
  const cells = new Map<string, number>();
  const area: number[] = [];
  const [a, b, c] = [new T.Vector3(), new T.Vector3(), new T.Vector3()];
  const owner = solids.map(({ corners }) => {
    const owners = new Int32Array(corners.length / 9);
    for (let t = 0; t < owners.length; t++) {
      let first = -1;
      for (let j = 0; j < 3; j++) {
        const at = t * 9 + j * 3;
        const key = a.fromArray(corners, at).divideScalar(WELD).round().toArray().join();
        let cell = cells.get(key);
        if (cell === undefined) {
          cell = parent.push(parent.length) - 1;
          area.push(0);
          cells.set(key, cell);
        }
        if (first < 0) first = cell;
        else parent[find(cell)] = find(first);
      }
      owners[t] = first;
      a.fromArray(corners, t * 9);
      b.fromArray(corners, t * 9 + 3).sub(a);
      c.fromArray(corners, t * 9 + 6).sub(a);
      area[first] = (area[first] ?? 0) + b.cross(c).length() / 2;
    }
    return owners;
  });
  const total = new Map<number, number>();
  area.forEach((value, cell) => {
    const root = find(cell);
    total.set(root, (total.get(root) ?? 0) + value);
  });
  let main = -1;
  for (const [root, value] of total) if (value > (total.get(main) ?? 0)) main = root;
  // Use all three corners. A scan can be a single pair of wide triangles, and even
  // a sizeable island several rooms away must never influence the framing.
  const room = new T.Box3();
  const each = (visit: (root: number, at: T.Vector3) => void) => {
    solids.forEach(({ corners }, s) => {
      owner[s]?.forEach((cell, t) => {
        const root = find(cell);
        for (let j = 0; j < 9; j += 3) visit(root, a.fromArray(corners, t * 9 + j));
      });
    });
  };
  each((root, at) => {
    if (root === main) room.expandByPoint(at);
  });
  const size = room.getSize(b).length();
  const near = room.clone().expandByScalar(size * 0.45);
  const outside = new Set<number>();
  const distant = new Set<number>();
  each((root, at) => {
    if (!room.containsPoint(at)) outside.add(root);
    if (!near.containsPoint(at)) distant.add(root);
  });
  const largest = total.get(main) ?? 0;
  const keep = new Set<number>();
  for (const [root, area] of total) {
    const threshold = largest * (outside.has(root) ? 0.015 : 0.0005);
    if (area > 0 && area >= threshold && !distant.has(root)) keep.add(root);
  }
  return owner.map((owners) => Array.from(owners, (cell) => keep.has(find(cell))));
}

/** A scan needs one connected silhouette covering at least two thirds of the
 * visible surface. Work on the centre frame so we see the same holes as the
 * viewer. Ignore translucent shadows and don't join across a row boundary. */
export function coherent(rgba: Uint8ClampedArray, width: number) {
  const mask = new Uint8Array(rgba.length / 4);
  let total = 0;
  for (let i = 0; i < mask.length; i++)
    if ((rgba[4 * i + 3] ?? 0) > 128) {
      mask[i] = 1;
      total++;
    }
  const queue = new Uint32Array(total);
  let end = 0;
  function add(i: number) {
    if (!mask[i]) return;
    mask[i] = 0;
    queue[end++] = i;
  }
  for (let i = 0; i < mask.length; i++) {
    if (!mask[i]) continue;
    end = 0;
    add(i);
    for (let j = 0; j < end; j++) {
      if (end * 3 >= total * 2) return true;
      const p = queue[j] ?? 0;
      if (p % width) add(p - 1);
      if ((p + 1) % width) add(p + 1);
      add(p - width);
      add(p + width);
    }
  }
  return false;
}
