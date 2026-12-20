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
export const cameras: Factory = ({ state }) => {
  const group = new T.Group();
  const markers = new T.Points(
    new T.BufferGeometry(),
    new T.PointsMaterial({
      color: provenance.observed,
      size: 6,
      sizeAttenuation: false,
      depthTest: false,
      transparent: true,
    }),
  );
  markers.renderOrder = 5;
  group.add(markers);
  let marked = "";
  const active = new Map<string, ReturnType<typeof camera>>();
  return {
    group,
    frame(ms) {
      const frames = state
        .at(ms)
        .elements.filter((e) => e.layer === "photo" && e.class === "keyframe");
      const key = frames.map((e) => e.version).join(",");
      group.userData.active = active.size;
      if (key === marked) return;
      marked = key;
      group.userData.keyframes = frames.length;
      markers.geometry.dispose();
      markers.geometry = new T.BufferGeometry();
      markers.geometry.setAttribute(
        "position",
        new T.Float32BufferAttribute(
          frames.flatMap((e) => e.pose.slice(0, 3)),
          3,
        ),
      );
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
      markers.geometry.dispose();
      markers.material.dispose();
      active.forEach((item) => item.dispose());
    },
  };
};
