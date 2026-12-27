/**
 * The physics scene as tools/sim/worldops_sim/scene.py writes it (manifest version 1, Z up,
 * metres), and the same MJCF that its `to_mjcf` makes. Keep the two in step: the test in
 * manifest.test.ts compares against an XML the Python side wrote.
 */
import { modelPrefix } from "../../store";
import { conflicts } from "./planner";
import type { SimObject } from "../objects";
import { at, quatToPhysics, toPhysics } from "./frame";

export interface BoxGeom {
  type: "box";
  pos: number[];
  quat: number[];
  size: number[];
}
export interface MeshGeom {
  type: "mesh";
  vertices: number[];
  /** Seen from all around (a desk foot), not one surface with padding behind it. */
  solid?: boolean;
}
export interface HfieldGeom {
  type: "hfield";
  nrow: number;
  ncol: number;
  pos: number[];
  size: number[];
  elevation: number[];
}
export type ShellGeom = BoxGeom | MeshGeom | HfieldGeom;

export interface ManifestObject {
  id: string;
  movable: boolean;
  mass: number;
  friction: number;
  /** Convex parts, each a flat xyz vertex list in the physics frame. */
  parts: number[][];
  /** The Simulator object version these parts were built from. */
  version?: number;
  /** True when the parts were made in the browser, not by the converter. */
  approximate?: boolean;
}

export interface Manifest {
  version: 1;
  up: "z";
  units: "m";
  shell: ShellGeom[];
  objects: ManifestObject[];
}

/** Pose on top of the as-built object, in the physics frame. */
export interface PhysicsPose {
  pos: [number, number, number];
  quat: [number, number, number, number]; // wxyz
}

/** 4 decimals, trailing zeros cut, never "-0": the same text as scene.py `_num`. */
const num = (x: number) => {
  const s = x.toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
  return s === "-0" ? "0" : s;
};
const v = (xs: ArrayLike<number>) => Array.from(xs, num).join(" ");

export function safe(name: string) {
  return name.replace(/[^A-Za-z0-9_-]/g, "_");
}

export function toMjcf(
  manifest: Manifest,
  opts: {
    extraBodies?: string;
    extraActuators?: string;
    extraSensors?: string;
    extraAssets?: string;
    /** Whole MJCF sections (tendons, equalities), and option attributes and flags. */
    extraRest?: string;
    option?: { attributes: string; flags: string };
    poses?: Map<string, PhysicsPose>;
    hidden?: Set<string>;
  } = {},
) {
  const assets: string[] = [];
  const world: string[] = [];
  manifest.shell.forEach((g, k) => {
    if (g.type === "box")
      world.push(
        `<geom class="shell" type="box" pos="${v(g.pos)}" quat="${v(g.quat)}" size="${v(g.size)}"/>`,
      );
    else if (g.type === "mesh") {
      assets.push(`<mesh name="s${k}" vertex="${v(g.vertices)}"/>`);
      world.push(`<geom class="shell" type="mesh" mesh="s${k}"/>`);
    } else {
      assets.push(
        `<hfield name="h${k}" nrow="${g.nrow}" ncol="${g.ncol}" size="${v(g.size)}" elevation="${v(g.elevation)}"/>`,
      );
      world.push(`<geom class="shell" type="hfield" hfield="h${k}" pos="${v(g.pos)}"/>`);
    }
  });
  for (const o of manifest.objects) {
    if (opts.hidden?.has(o.id)) continue;
    const name = safe(o.id);
    const pose = opts.poses?.get(o.id) ?? { pos: [0, 0, 0], quat: [1, 0, 0, 0] };
    const each = o.mass / Math.max(o.parts.length, 1);
    const geoms = o.parts.map((part, p) => {
      assets.push(`<mesh name="${name}_${p}" vertex="${v(part)}"/>`);
      return `<geom type="mesh" mesh="${name}_${p}" mass="${each.toFixed(4)}" friction="${o.friction} .005 .0001"/>`;
    });
    // MuJoCo refuses a loose body with nothing solid in it.
    const joint = o.movable && o.parts.length ? "<freejoint/>" : "";
    world.push(
      `<body name="obj:${name}" pos="${v(pose.pos)}" quat="${v(pose.quat)}">${joint}${geoms.join("")}</body>`,
    );
  }
  return (
    '<mujoco model="worldops place"><compiler angle="radian"/>' +
    (opts.option
      ? `<option timestep="0.002" integrator="implicitfast" ${opts.option.attributes}>${opts.option.flags}</option>`
      : '<option timestep="0.002" integrator="implicitfast"/>') +
    '<default><default class="shell"><geom friction="0.8 .005 .0001" rgba=".7 .7 .7 1"/>' +
    "</default></default>" +
    `<asset>${assets.join("")}${opts.extraAssets ?? ""}</asset><worldbody>${world.join("")}${opts.extraBodies ?? ""}</worldbody>` +
    `<actuator>${opts.extraActuators ?? ""}</actuator>` +
    (opts.extraRest ?? "") +
    (opts.extraSensors ? `<sensor>${opts.extraSensors}</sensor>` : "") +
    "</mujoco>"
  );
}

/** Sandbox offset (scene frame, three.js) as a MuJoCo body pose. The offset turns about the
 * scene origin, which is the physics origin too, so only the frame changes. */
export function physicsPose(offset: SimObject["offset"]): PhysicsPose {
  if (!offset) return { pos: [0, 0, 0], quat: [1, 0, 0, 0] };
  return {
    pos: toPhysics(offset),
    quat: quatToPhysics([offset[3], offset[4], offset[5], offset[6]]),
  };
}

/**
 * Pieces of an object that share no vertex, each one convex part. The modeling agent builds
 * objects from separate parts (a table's top and legs), so this keeps the space under a table
 * open when an object changed since the converter last ran. Approximate: a part that is
 * itself concave collides as its hull. Vertices are welded at 1 mm first.
 */
export function partsFromTriangles(
  positions: Float32Array,
  indices: Uint32Array,
  maxParts = 64,
): number[][] {
  const n = positions.length / 3;
  const weld = new Map<string, number>();
  const rep = new Int32Array(n);
  for (let i = 0; i < n; i++) {
    const key = `${Math.round(at(positions, 3 * i) * 1000)},${Math.round(at(positions, 3 * i + 1) * 1000)},${Math.round(at(positions, 3 * i + 2) * 1000)}`;
    const k = weld.get(key);
    if (k === undefined) weld.set(key, i);
    rep[i] = k ?? i;
  }
  const parent = Int32Array.from({ length: n }, (_, i) => i);
  const find = (i: number): number => {
    while (at(parent, i) !== i) i = parent[i] = at(parent, at(parent, i));
    return i;
  };
  for (let t = 0; t + 2 < indices.length; t += 3) {
    const a = find(at(rep, at(indices, t)));
    for (const j of [at(indices, t + 1), at(indices, t + 2)]) {
      const b = find(at(rep, j));
      if (a !== b) parent[b] = a;
    }
  }
  const groups = new Map<number, number[]>();
  const used = new Uint8Array(n);
  for (const i of indices) used[i] = 1;
  for (let i = 0; i < n; i++) {
    if (!used[i]) continue;
    const r = find(at(rep, i));
    let g = groups.get(r);
    if (!g) groups.set(r, (g = []));
    g.push(
      ...toPhysics([at(positions, 3 * i), at(positions, 3 * i + 1), at(positions, 3 * i + 2)]),
    );
  }
  let parts = [...groups.values()].filter((p) => p.length >= 12 && !flat(p));
  if (parts.length > maxParts) {
    // Too many loose pieces (a noisy mesh): one hull is better than a model that won't load.
    parts = [parts.flat()];
  }
  return parts;
}

/** MuJoCo refuses a hull with no volume. */
function flat(p: number[]) {
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  p.forEach((x, i) => {
    lo[i % 3] = Math.min(at(lo, i % 3), x);
    hi[i % 3] = Math.max(at(hi, i % 3), x);
  });
  return hi.some((h, k) => h - at(lo, k) < 1e-3);
}

/**
 * The manifest with the Simulator sandbox on top: hidden objects drop out, offsets become
 * body poses, and objects that are new or changed since the converter ran get parts made
 * here (marked approximate). Objects the sandbox doesn't list keep their as-built place.
 */
export function withSandbox(manifest: Manifest, sandbox: SimObject[]) {
  const baseline = new Map<string, PhysicsPose>();
  const live = new Set<string>();
  const hidden = new Set<string>();
  const rebuilt = new Set<string>();
  const byId = new Map(manifest.objects.map((o) => [o.id, o]));
  const objects: ManifestObject[] = [...manifest.objects];
  for (const s of sandbox) {
    if (s.hidden) hidden.add(s.id);
    const built = byId.get(s.id);
    baseline.set(s.id, physicsPose(s.offset));
    if (
      built &&
      built.version !== 0 &&
      (built.version === undefined || built.version === s.version)
    )
      continue;
    const parts = partsFromTriangles(s.positions, s.indices);
    if (!parts.length) continue;
    const fresh: ManifestObject = {
      id: s.id,
      // Only the server says what is loose: a floor newer than the scene must not slide about.
      movable: built?.movable ?? false,
      mass: built?.mass ?? 5,
      friction: built?.friction ?? 0.6,
      parts,
      version: s.version,
      approximate: true,
    };
    const at = objects.findIndex((o) => o.id === s.id);
    if (at >= 0) objects[at] = fresh;
    else objects.push(fresh);
    rebuilt.add(s.id);
  }

  const poses = new Map(baseline);
  // Version zero invalidates the converter's parts. Only use a live transform
  // after successfully rebuilding those parts from this element's own mesh.
  for (const s of sandbox) {
    if (!s.liveOffset || s.hidden || !s.id.startsWith(modelPrefix) || s.id === modelPrefix)
      continue;
    const built = byId.get(s.id);
    if (!built || (built.version === 0 ? !rebuilt.has(s.id) : built.version !== s.version))
      continue;
    poses.set(s.id, physicsPose(s.liveOffset));
    live.add(s.id);
  }
  const resolved = { ...manifest, objects };
  // Reject both participants together. Returning one object to its model
  // position can invalidate another live start. Each pass removes at least one.
  while (live.size) {
    const rejected = conflicts(resolved, poses, hidden, live);
    if (!rejected.size) break;
    for (const id of rejected) {
      live.delete(id);
      const model = baseline.get(id);
      if (model) poses.set(id, model);
    }
  }
  return { manifest: resolved, poses, hidden, live };
}
