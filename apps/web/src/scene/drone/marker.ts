import * as T from "three";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";
import type { Context } from "../layers/layer";
import { blend, connected, sample, type Flight, type Pose, type Sample } from "./flight";

const teal = 0x3fd0c9;
const ink = 0xf5f4f0;
const dark = 0x0e0f0f;
const mute = 0xa7aca8;

// The marker is an instrument, kept legible through walls, never a scale model.
export function marker(
  { camera, renderer, invalidate }: Context,
  surfaces: () => T.Object3D[],
  flight: Flight,
) {
  const group = new T.Group();
  const craft = new T.Group();
  const optics = new T.Group();
  const overlay = { depthTest: false, depthWrite: false, transparent: true };
  const rim = new T.MeshBasicMaterial({ ...overlay, color: dark });
  const shell = new T.MeshBasicMaterial({ ...overlay, color: ink });
  const signal = new T.MeshBasicMaterial({ ...overlay, color: teal, side: T.DoubleSide });
  const guard = new T.TorusGeometry(0.078, 0.012, 8, 32);
  const outline = new T.TorusGeometry(0.078, 0.021, 8, 32);
  const disk = new T.CircleGeometry(0.07, 32);
  const spindle = new T.CapsuleGeometry(0.056, 0.09, 5, 16);
  const housing = new T.CapsuleGeometry(0.068, 0.095, 5, 16);
  function part(
    geometry: T.BufferGeometry,
    material: T.Material,
    x: number,
    z: number,
    order: number,
  ) {
    const mesh = new T.Mesh(geometry, material);
    mesh.position.set(x, 0, z);
    mesh.rotation.x = -Math.PI / 2;
    mesh.renderOrder = order;
    craft.add(mesh);
    return mesh;
  }
  const pad = part(disk, rim, 0, 0, 42);
  pad.name = "pad";
  pad.position.y = -0.06;
  pad.scale.setScalar(4.5);
  const ring = new T.RingGeometry(0.06, 0.064, 48);
  const edgeMark = new T.Mesh(ring, signal);
  edgeMark.renderOrder = 43;
  pad.add(edgeMark);
  for (const x of [-0.103, 0.103])
    for (const z of [-0.094, 0.094]) {
      part(outline, rim, x, z, 44);
      part(disk, rim, x, z, 44);
      part(guard, shell, x, z, 45);
      const hub = part(disk, signal, x, z, 46);
      hub.scale.setScalar(0.28);
    }
  part(housing, rim, 0, 0, 47);
  part(spindle, shell, 0, 0, 48);
  const nose = new T.Shape();
  nose.moveTo(0, 0.247);
  nose.lineTo(0.091, 0.135);
  nose.lineTo(0, 0.161);
  nose.lineTo(-0.091, 0.135);
  nose.closePath();
  const arrow = new T.ShapeGeometry(nose);
  part(arrow, rim, 0, 0, 49).scale.set(1.32, 1.09, 1);
  part(arrow, signal, 0, 0, 50);

  const cone = new T.BufferGeometry();
  cone.setIndex([0, 1, 2, 0, 2, 3, 0, 3, 4, 0, 4, 1]);
  const wash = new T.MeshBasicMaterial({
    ...overlay,
    color: teal,
    side: T.DoubleSide,
    opacity: 0.105,
  });
  wash.forceSinglePass = true;
  const fill = new T.Mesh(cone, wash);
  fill.renderOrder = 40;
  const edge = new T.BufferGeometry();
  edge.setIndex([0, 1, 0, 2, 0, 3, 0, 4, 1, 2, 2, 3, 3, 4, 4, 1]);
  const wires = new T.LineSegments(
    edge,
    new T.LineBasicMaterial({ ...overlay, color: teal, opacity: 0.72 }),
  );
  wires.renderOrder = 41;
  optics.add(fill, wires);

  const trail = new LineSegmentsGeometry();
  const core = new LineMaterial({ ...overlay, linewidth: 2.5, color: teal });
  const border = new LineMaterial({ ...overlay, linewidth: 5, color: dark, opacity: 0.55 });
  const path = new T.Group();
  path.visible = false;
  for (const material of [core, border]) {
    const line = new LineSegments2(trail, material);
    line.renderOrder = material === core ? 43 : 42;
    line.frustumCulled = false;
    path.add(line);
  }
  group.add(path, optics, craft);
  let version = -1;
  let from: Sample | undefined, to: Sample | undefined;
  let end: T.InterleavedBufferAttribute | undefined;
  let start = 0;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  function locate(object: T.Object3D, p: Pose) {
    object.position.copy(p.position);
    object.quaternion.copy(p.rotation);
  }
  function refresh(now: number) {
    const rows = flight.frames;
    const last = flight.latest;
    if (!last || version === last.version) return;
    // A grounded observation must never inherit the last airborne pose.
    pad.visible = last.drone.flight === "grounded";
    if (pad.visible) {
      version = last.version;
      from = undefined;
      to = sample(last);
      path.visible = false;
      return;
    }
    const previous = rows.at(-2);
    const animate =
      previous?.version === version && connected(previous, last) && flight.age(now) < 1500;
    version = last.version;
    start = now;
    from = animate ? sample(previous) : undefined;
    const points: number[] = [];
    let prior: Sample | undefined;
    for (const [index, row] of rows.entries()) {
      const value = sample(row);
      const prev = rows[index - 1];
      if (value && prior && prev && connected(prev, row)) {
        points.push(...prior.body.position.toArray(), ...value.body.position.toArray());
      }
      if (value) to = value;
      prior = value;
    }
    path.visible = points.length > 0;
    trail.dispose();
    if (points.length) {
      trail.setPositions(points);
      end = trail.getAttribute("instanceEnd") as T.InterleavedBufferAttribute;
    }
    const lens = last.drone.intrinsics;
    if (lens) {
      const [fx = 1, fy = 1, cx = 0.5, cy = 0.5] = lens;
      const positions = [0, 0, 0];
      const length = 1.05;
      for (const [x, y] of [
        [0, 0],
        [1, 0],
        [1, 1],
        [0, 1],
      ] as const)
        positions.push((length * (x - cx)) / fx, (length * (cy - y)) / fy, -length);
      cone.dispose();
      edge.dispose();
      const vertices = new T.Float32BufferAttribute(positions, 3);
      for (const g of [cone, edge]) {
        g.setAttribute("position", vertices);
        g.computeBoundingSphere();
      }
    }
  }
  return {
    group,
    position: craft.position,
    frame(head: number) {
      group.visible = !flight.stopped && head === Infinity && surfaces().some((o) => o.visible);
      if (!group.visible) return;
      const now = performance.now();
      refresh(now);
      craft.visible = !!to;
      optics.visible = false;
      if (!to) return;
      const live = flight.signal(now) === "live" && flight.latest?.drone.tracking === "locked";
      for (const m of [signal, core]) m.color.setHex(live ? teal : mute);
      shell.color.setHex(live ? ink : mute);
      const el = renderer.domElement;
      core.resolution.set(Math.max(1, el.clientWidth), Math.max(1, el.clientHeight));
      border.resolution.copy(core.resolution);
      const t = from && live && !reduced.matches ? Math.min(1, (now - start) / 950) : 1;
      const at = from && t < 1 ? blend(from, to, t) : to;
      locate(craft, at.body);
      locate(optics, at.camera);
      optics.visible = live && !pad.visible;
      if (from && end) {
        end.setXYZ(end.count - 1, ...at.body.position.toArray());
        end.needsUpdate = true;
      }
      const metresPerPixel =
        (2 *
          camera.position.distanceTo(at.body.position) *
          Math.tan(T.MathUtils.degToRad(camera.fov / 2))) /
        Math.max(1, el.clientHeight);
      craft.scale.setScalar(Math.max(0.6, 108 * metresPerPixel));
      if (t < 1) invalidate();
    },
    dispose() {
      for (const resource of [
        rim,
        shell,
        signal,
        guard,
        outline,
        disk,
        ring,
        spindle,
        housing,
        arrow,
        cone,
        edge,
        wash,
        wires.material,
        trail,
        core,
        border,
      ])
        resource.dispose();
    },
    invalidate,
  };
}
