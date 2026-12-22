import * as T from "three";
import { provenance } from "../store";
import type { Factory } from "./layer";

function camera(color: number) {
  const corners = [
    [-0.36, 0.203, -0.51],
    [0.36, 0.203, -0.51],
    [0.36, -0.203, -0.51],
    [-0.36, -0.203, -0.51],
  ];
  const points = [0, 0, 0, ...corners.flat()];
  const geo = new T.BufferGeometry();
  geo.setAttribute("position", new T.Float32BufferAttribute(points, 3));
  geo.setIndex([0, 1, 0, 2, 0, 3, 0, 4, 1, 2, 2, 3, 3, 4, 4, 1]);
  const mat = new T.LineBasicMaterial({ color, depthTest: false, transparent: true });
  const frustum = new T.LineSegments(geo, mat);
  const panel = new T.Mesh(
    new T.PlaneGeometry(0.72, 0.406),
    new T.MeshBasicMaterial({
      color,
      opacity: 0.23,
      side: T.DoubleSide,
      transparent: true,
      depthWrite: false,
    }),
  );
  panel.position.z = -0.51;
  const dot = new T.Mesh(new T.SphereGeometry(0.064), new T.MeshBasicMaterial({ color }));
  frustum.add(panel, dot);
  const path: T.Vector3[] = [];
  const trail = new T.Line(new T.BufferGeometry(), mat);
  trail.frustumCulled = false;
  return {
    frustum,
    color,
    trail,
    path,
    dispose() {
      geo.dispose();
      mat.dispose();
      trail.geometry.dispose();
      panel.geometry.dispose();
      panel.material.dispose();
      dot.geometry.dispose();
      dot.material.dispose();
    },
  };
}
// Batch all historical frustums and trails in a single draw. Snapshot rows
// arrive in id order, which is not capture order (e.g. start10 and start2).
export const cameras: Factory = ({ state }) => {
  const group = new T.Group();
  const markers = new T.LineSegments(
    new T.BufferGeometry(),
    new T.LineBasicMaterial({
      color: provenance.observed,
      depthTest: false,
      depthWrite: false,
      transparent: true,
      opacity: 0.82,
    }),
  );
  markers.renderOrder = 5;
  group.add(markers);
  let marked = "";
  return {
    group,
    frame(ms) {
      const frames = state
        .at(ms)
        .elements.filter((e) => e.layer === "photo" && e.class === "keyframe");
      const key = frames.map((e) => e.version).join(",");
      if (key === marked) return;
      marked = key;
      group.userData.keyframes = frames.length;
      const paths = new Map<string, T.Vector3>();
      const points: T.Vector3[] = [];
      frames.sort(
        (a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt) || a.version - b.version,
      );
      for (const e of frames) {
        const origin = new T.Vector3().fromArray(e.pose);
        const rotation = new T.Quaternion().fromArray(e.pose, 3).normalize();
        const corners = (
          [
            [-1, 1],
            [1, 1],
            [1, -1],
            [-1, -1],
          ] as const
        ).map(([x, y]) =>
          new T.Vector3(x * 0.16, y * 0.09, -0.23).applyQuaternion(rotation).add(origin),
        );
        corners.forEach((corner, i) =>
          points.push(origin, corner, corner, corners[(i + 1) % 4] ?? corner),
        );
        const id = e.id.startsWith("kf:") ? e.id.split(":")[1] : e.evidenceRefs[0];
        if (!id) continue;
        const previous = paths.get(id);
        if (previous) points.push(previous, origin);
        paths.set(id, origin);
      }
      markers.geometry.dispose();
      markers.geometry = new T.BufferGeometry().setFromPoints(points);
    },
    dispose() {
      markers.geometry.dispose();
      markers.material.dispose();
    },
  };
};

export const movingCameras: Factory = () => {
  const group = new T.Group();
  const active = new Map<string, ReturnType<typeof camera>>();
  return {
    group,
    frame() {
      group.userData.active = active.size;
    },
    packet(id, p, color) {
      if (p.kind !== "pose") return;
      let item = active.get(id);
      if (item && item.color !== color) {
        group.remove(item.frustum, item.trail);
        item.dispose();
        item = undefined;
      }
      if (!item) {
        item = camera(color);
        item.frustum.name = "live:" + id;
        active.set(id, item);
        group.add(item.frustum, item.trail);
      }
      const { frustum, trail, path } = item;
      frustum.position.fromArray(p.values);
      frustum.quaternion.fromArray(p.values, 3).normalize();
      const last = path.at(-1);
      if (!last || last.distanceTo(frustum.position) > 0.012) {
        path.push(frustum.position.clone());
        if (path.length > 600) path.shift();
        if (!trail.geometry.hasAttribute("position"))
          trail.geometry.setAttribute("position", new T.BufferAttribute(new Float32Array(1800), 3));
        const attr = trail.geometry.getAttribute("position");
        path.forEach((v, i) => attr.setXYZ(i, v.x, v.y, v.z));
        attr.needsUpdate = true;
        trail.geometry.setDrawRange(0, path.length);
      }
      group.userData.trail = Math.max((group.userData.trail as number) || 0, path.length);
    },
    leave(id) {
      const item = active.get(id);
      if (item) {
        group.remove(item.frustum, item.trail);
        item.dispose();
        active.delete(id);
      }
    },
    dispose() {
      active.forEach((item) => item.dispose());
    },
  };
};
