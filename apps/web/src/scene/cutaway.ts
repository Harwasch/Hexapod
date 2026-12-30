import * as T from "three";

/** Height above the floor that cut walls keep, like a dollhouse skirting. */
export const SKIRT = 0.12;
/** Geometry this close below the ceiling counts as ceiling. */
export const CEILING_BAND = 0.35;
/** Geometry this close inside a cut wall's plane, or beyond it, counts as that wall. */
export const WALL_BAND = 0.3;
/** Walls the shader holds. */
export const MAX_WALLS = 6;

/** A vertical plane. `n` is its unit inward normal in (x, z); inside is n · p > d. */
export interface Wall {
  n: [number, number];
  d: number;
}
/** The room the reconstruction shows, from plane fits of the stored mesh. */
export interface Room {
  floor: number;
  ceiling: number | null;
  walls: Wall[];
}

export interface Surface {
  position: ArrayLike<number> | T.BufferAttribute | T.InterleavedBufferAttribute;
  index?: ArrayLike<number> | null;
  matrix?: T.Matrix4;
}

// Published meshes may pack quantized positions and UVs in a shared buffer.
// Read only the vertices needed, in metres, without unpacking the whole mesh.
export function vertexCount({ position }: Surface) {
  return "count" in position ? position.count : position.length / 3;
}
export function worldVertex({ position, matrix }: Surface, index: number, out: T.Vector3) {
  if ("getX" in position) out.fromBufferAttribute(position, index);
  else out.fromArray(position, index * 3);
  return matrix ? out.applyMatrix4(matrix) : out;
}
const BIN = 0.05;
/** Least area, m², for a floor, ceiling or wall plane. */
const PLANE_AREA = 0.5;
/** Least height, m, a wall's triangles must span, so desk fronts are not walls. */
const WALL_SPAN = 1;
/** Least floor-to-ceiling height, m. */
const ROOM_HEIGHT = 1.8;
const TRIANGLES = 200_000;

interface Triangle {
  n: T.Vector3;
  c: T.Vector3;
  area: number;
  low: number;
  high: number;
}

/** Area-weighted 10 cm windows over 5 cm bins of `value`, low to high. */
function windows(items: Triangle[], value: (t: Triangle) => number) {
  const bins = new Map<number, { area: number; sum: number; members: Triangle[] }>();
  for (const t of items) {
    const v = value(t);
    const k = Math.floor(v / BIN);
    const bin = bins.get(k) ?? { area: 0, sum: 0, members: [] };
    bin.area += t.area;
    bin.sum += t.area * v;
    bin.members.push(t);
    bins.set(k, bin);
  }
  return Array.from(bins, ([k, a]) => {
    const b = bins.get(k + 1);
    const area = a.area + (b?.area ?? 0);
    return {
      area,
      at: (a.sum + (b?.sum ?? 0)) / area,
      members: b ? a.members.concat(b.members) : a.members,
    };
  }).sort((x, y) => x.at - y.at);
}

function triangles(surfaces: Surface[]) {
  const out: Triangle[] = [];
  const corners = [new T.Vector3(), new T.Vector3(), new T.Vector3()] as const;
  const [a, b, c] = corners;
  const count = (s: Surface) => Math.floor((s.index?.length ?? vertexCount(s)) / 3);
  const stride = Math.max(1, Math.ceil(surfaces.reduce((n, s) => n + count(s), 0) / TRIANGLES));
  for (const s of surfaces) {
    for (let t = 0; t < count(s); t += stride) {
      corners.forEach((v, j) => {
        worldVertex(s, s.index?.[3 * t + j] ?? 3 * t + j, v);
      });
      const n = new T.Vector3().crossVectors(b.clone().sub(a), c.clone().sub(a));
      const area = n.length() / 2;
      if (!(area > 1e-7)) continue;
      out.push({
        n: n.divideScalar(2 * area),
        c: a.clone().add(b).add(c).divideScalar(3),
        area: area * stride,
        low: Math.min(a.y, b.y, c.y),
        high: Math.max(a.y, b.y, c.y),
      });
    }
  }
  return out;
}

/**
 * Floor, ceiling and walls from the mesh's triangles. Walls are the dominant
 * vertical planes on the room's two horizontal axes. A plane with
 * too little support is not reported, so a partial scan (one corner) gives just
 * the walls it saw, and `box` stands in for an unseen floor.
 */
export function fit(surfaces: Surface[], box: T.Box3): Room {
  const all = triangles(surfaces);
  // Ceiling first: the highest downward plane. A floor must be a room's height
  // below it, so a desk or shelf top in a scan with no floor is never the floor.
  const ceilingPlane = windows(
    all.filter((t) => t.n.y < -0.9),
    (t) => t.c.y,
  )
    .filter((w) => w.area >= PLANE_AREA)
    .pop();
  const floorPlane = windows(
    all.filter((t) => t.n.y > 0.9),
    (t) => t.c.y,
  ).find((w) => w.area >= PLANE_AREA && (!ceilingPlane || ceilingPlane.at - w.at >= ROOM_HEIGHT));
  const floor = floorPlane?.at ?? box.min.y;
  const ceiling = ceilingPlane && ceilingPlane.at > floor ? ceilingPlane.at : null;

  const vertical = all.filter((t) => Math.abs(t.n.y) < 0.3);
  let re = 0,
    im = 0;
  for (const t of vertical) {
    const angle = 4 * Math.atan2(t.n.x, t.n.z);
    re += t.area * Math.cos(angle);
    im += t.area * Math.sin(angle);
  }
  const yaw = Math.atan2(im, re) / 4;
  const total = vertical.reduce((sum, t) => sum + t.area, 0);
  const walls: (Wall & { area: number })[] = [];
  for (const axis of [yaw, yaw + Math.PI / 2]) {
    const u: [number, number] = [Math.sin(axis), Math.cos(axis)];
    const along = (v: T.Vector3) => v.x * u[0] + v.z * u[1];
    // Some LODs reorder indices. Use the scanned extent to orient boundary
    // walls, keeping winding for isolated planes and interior partitions.
    let low = Infinity,
      high = -Infinity;
    for (const t of all) {
      const d = along(t.c);
      low = Math.min(low, d);
      high = Math.max(high, d);
    }
    const peaks = windows(
      vertical.filter((t) => Math.abs(along(t.n)) > 0.85),
      (t) => along(t.c),
    )
      .filter((w) => w.area >= Math.max(PLANE_AREA, 0.05 * total))
      .sort((x, y) => y.area - x.area);
    const kept: typeof peaks = [];
    for (const peak of peaks) {
      if (kept.some((k) => Math.abs(k.at - peak.at) < 0.5)) continue;
      const span =
        peak.members.reduce((x, t) => Math.max(x, t.high), -Infinity) -
        peak.members.reduce((x, t) => Math.min(x, t.low), Infinity);
      if (span < WALL_SPAN) continue;
      kept.push(peak);
      const facing = peak.members.reduce((sum, t) => sum + t.area * along(t.n), 0);
      let sign = facing < 0 ? -1 : 1;
      if (high - low > 2 * WALL_BAND) {
        if (peak.at - low < WALL_BAND) sign = 1;
        else if (high - peak.at < WALL_BAND) sign = -1;
      }
      walls.push({ n: [sign * u[0], sign * u[1]], d: sign * peak.at, area: peak.area });
    }
  }
  walls.sort((x, y) => y.area - x.area);
  return { floor, ceiling, walls: walls.slice(0, MAX_WALLS).map(({ n, d }) => ({ n, d })) };
}

/** Walls the camera stands outside of. Those face it and are cut. */
export function facing(room: Room, eye: T.Vector3) {
  return room.walls.filter((w) => w.n[0] * eye.x + w.n[1] * eye.z < w.d);
}

/** The ceiling is cut when the camera is above it, looking down into the room. */
export function above(room: Room, eye: T.Vector3) {
  return room.ceiling !== null && eye.y > room.ceiling;
}

/** The rule the shader applies, in plain code for picking and tests. */
export function hidden(point: T.Vector3, eye: T.Vector3, room: Room) {
  if (point.y <= room.floor + SKIRT) return false;
  if (room.ceiling !== null && above(room, eye) && point.y > room.ceiling - CEILING_BAND)
    return true;
  return facing(room, eye).some((w) => w.n[0] * point.x + w.n[1] * point.z < w.d + WALL_BAND);
}

/**
 * The same cut as boxes, for Spark's splat edits (which take signed distance
 * shapes, not shaders): one half-space slab per cut wall above the skirting,
 * and one above the ceiling band when the camera is above it. `half` is each
 * box's half size.
 */
export function regions(room: Room, eye: T.Vector3, half = 60) {
  const base = room.floor + SKIRT;
  const out = facing(room, eye).map((w) => {
    const along = w.d + WALL_BAND - half;
    return {
      center: new T.Vector3(w.n[0] * along, base + half, w.n[1] * along),
      yaw: Math.atan2(-w.n[1], w.n[0]),
      half,
    };
  });
  if (room.ceiling !== null && above(room, eye))
    out.push({
      center: new T.Vector3(0, Math.max(base, room.ceiling - CEILING_BAND) + half, 0),
      yaw: 0,
      half,
    });
  return out;
}

const fragment = `
uniform float cutOn;
uniform float cutFloor;
uniform float cutCeiling;
uniform vec4 cutWalls[${MAX_WALLS}];
varying vec3 vCutWorld;
void main() {
  if (cutOn > 0.5 && vCutWorld.y > cutFloor + ${SKIRT.toFixed(3)}) {
    if (vCutWorld.y > cutCeiling - ${CEILING_BAND.toFixed(3)}) discard;
    for (int i = 0; i < ${MAX_WALLS}; i++) {
      vec4 cutWall = cutWalls[i];
      if (cutWall.w > 0.5 && dot(cutWall.xy, vCutWorld.xz) < cutWall.z + ${WALL_BAND.toFixed(3)}) discard;
    }
  }
`;

/** One set of uniforms shared by every reconstruction material. */
export function cutaway() {
  const uniforms = {
    cutOn: { value: 0 },
    cutFloor: { value: -1e6 },
    cutCeiling: { value: 1e6 },
    cutWalls: { value: Array.from({ length: MAX_WALLS }, () => new T.Vector4()) },
  };
  const listeners = new Set<(room: Room | null, eye: T.Vector3) => void>();
  let key = "";
  let room: Room | null = null;
  return {
    uniforms,
    get on() {
      return uniforms.cutOn.value > 0.5;
    },
    get room() {
      return room;
    },
    /** Lines and surfaces share one rule; `lines` stays for existing callers. */
    apply(material: T.Material, lines = false) {
      material.onBeforeCompile = (shader) => {
        Object.assign(shader.uniforms, uniforms);
        shader.vertexShader = shader.vertexShader
          .replace("void main() {", "varying vec3 vCutWorld;\nvoid main() {")
          .replace(
            "#include <project_vertex>",
            `#include <project_vertex>
            vec4 cutPosition = vec4(transformed, 1.0);
            #ifdef USE_BATCHING
              cutPosition = batchingMatrix * cutPosition;
            #endif
            #ifdef USE_INSTANCING
              cutPosition = instanceMatrix * cutPosition;
            #endif
            vCutWorld = (modelMatrix * cutPosition).xyz;`,
          );
        shader.fragmentShader = shader.fragmentShader.replace("void main() {", fragment);
      };
      material.customProgramCacheKey = () => (lines ? "cutaway-lines" : "cutaway");
    },
    /** Called with the room to cut (null: nothing) whenever the cut changes. */
    listen(fn: (room: Room | null, eye: T.Vector3) => void) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    update(on: boolean, eye: T.Vector3, next: Room | null) {
      room = next;
      const cut = on && next ? facing(next, eye) : [];
      uniforms.cutFloor.value = next?.floor ?? -1e6;
      const roof = on && next ? above(next, eye) : false;
      uniforms.cutOn.value = cut.length || roof ? 1 : 0;
      uniforms.cutCeiling.value = next && roof ? (next.ceiling ?? 1e6) : 1e6;
      uniforms.cutWalls.value.forEach((v, i) => {
        const w = cut[i];
        v.set(w?.n[0] ?? 0, w?.n[1] ?? 0, w?.d ?? 0, w ? 1 : 0);
      });
      const state = JSON.stringify([on && next ? next.floor : null, next?.ceiling, roof, cut]);
      if (state === key) return;
      key = state;
      listeners.forEach((fn) => fn(on ? next : null, eye));
    },
  };
}
export type Cutaway = ReturnType<typeof cutaway>;
