import * as T from "three";
import { ConvexGeometry } from "three/addons/geometries/ConvexGeometry.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { at, toScene } from "./physics/frame";
import type { ShellGeom } from "./physics/manifest";

function facingOnly(hull: T.BufferGeometry, facing: T.Vector3) {
  const p = hull.getAttribute("position");
  const [a, b, c] = [new T.Vector3(), new T.Vector3(), new T.Vector3()];
  const kept: number[] = [];
  for (let i = 0; i + 2 < p.count; i += 3) {
    a.fromBufferAttribute(p, i);
    b.fromBufferAttribute(p, i + 1);
    c.fromBufferAttribute(p, i + 2);
    const n = b.clone().sub(a).cross(c.clone().sub(a)).normalize();
    if (n.dot(facing) > 0.3) kept.push(...a.toArray(), ...b.toArray(), ...c.toArray());
  }
  hull.dispose();
  if (!kept.length) return undefined;
  const out = new T.BufferGeometry();
  out.setAttribute("position", new T.BufferAttribute(new Float32Array(kept), 3));
  return out;
}

function vectors(flat: number[]) {
  const out: T.Vector3[] = [];
  for (let i = 0; i + 2 < flat.length; i += 3)
    out.push(new T.Vector3(...toScene(flat.slice(i, i + 3))));
  return out;
}

/** What the scanner saw of one solid: the side facing into the room, not the padding behind. */
function surface(g: ShellGeom): T.BufferGeometry | undefined {
  if (g.type === "box") {
    // The scanned side is the box's own +z. A plane's front faces +z too, before the turn.
    const [x = 0, y = 0, z = 0] = g.size;
    const [w = 1, i = 0, j = 0, k = 0] = g.quat;
    return new T.PlaneGeometry(2 * x, 2 * y)
      .toNonIndexed()
      .translate(0, 0, z)
      .applyQuaternion(new T.Quaternion(i, j, k, w))
      .translate(at(g.pos, 0), at(g.pos, 1), at(g.pos, 2))
      .rotateX(-Math.PI / 2);
  }
  if (g.type === "mesh") {
    const points = vectors(g.vertices);
    const middle = (from: number, to: number) =>
      points
        .slice(from, to)
        .reduce((sum, p) => sum.add(p), new T.Vector3())
        .divideScalar(to - from);
    // A patch is its scanned points, then the same points pushed back.
    const half = points.length / 2;
    const facing = middle(0, half).sub(middle(half, points.length)).normalize();
    try {
      const hull = new ConvexGeometry(points);
      return g.solid ? hull : facingOnly(hull, facing);
    } catch {
      return undefined; // too thin to have a hull; the physics engine skips it as well
    }
  }
  const [hx = 0, hy = 0, height = 0] = g.size;
  const ground = new T.PlaneGeometry(2 * hx, 2 * hy, g.ncol - 1, g.nrow - 1);
  const p = ground.getAttribute("position");
  // PlaneGeometry runs from +y down; the heights run from -y up.
  for (let j = 0; j < g.nrow; j++)
    for (let i = 0; i < g.ncol; i++)
      p.setZ(j * g.ncol + i, (g.elevation[(g.nrow - 1 - j) * g.ncol + i] ?? 0) * height);
  ground.rotateX(-Math.PI / 2);
  return ground.translate(...toScene(g.pos)).toNonIndexed();
}

/**
 * A scanned building as one clay-coloured mesh. Each surface shows only from the side it was
 * scanned from, so from outside the near walls and the ceiling drop away, like a dollhouse, and
 * a tap reaches the floor.
 */
export function roomModel(shell: ShellGeom[]) {
  const parts = shell.flatMap((g) => {
    const one = surface(g);
    if (!one) return [];
    one.deleteAttribute("uv");
    one.computeVertexNormals();
    return one;
  });
  const geometry = parts.length ? mergeGeometries(parts) : new T.BufferGeometry();
  for (const part of parts) part.dispose();
  const normal = geometry.getAttribute("normal") as T.BufferAttribute | undefined;
  const colors = new Float32Array((normal?.count ?? 0) * 3);
  const light = new T.Vector3(0.35, 0.85, 0.4).normalize();
  const n = new T.Vector3();
  const tint = new T.Color();
  for (let i = 0; normal && i < normal.count; i++) {
    // The Simulator's materials are unlit, so the shading is baked in.
    const lit = 0.3 + 0.16 * (n.fromBufferAttribute(normal, i).dot(light) + 1);
    tint.setRGB(lit * 0.94, lit * 0.97, lit, T.SRGBColorSpace).toArray(colors, 3 * i);
  }
  geometry.setAttribute("color", new T.BufferAttribute(colors, 3));
  const mesh = new T.Mesh(geometry, new T.MeshBasicMaterial({ vertexColors: true }));
  mesh.name = "robot-room";
  return mesh;
}
