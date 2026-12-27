import * as T from "three";
import { Line2 } from "three/examples/jsm/lines/Line2.js";
import { LineGeometry } from "three/examples/jsm/lines/LineGeometry.js";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";
import type { Factory } from "./layer";

export function camera(color: number) {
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
// The recorded path is one glowing line per phone, brightest at the newest pose
// and fading toward the first, with a single small frustum at the current pose.
// Snapshot rows arrive in id order, which is not capture order (start10, start2).
const GLOW = new T.Color(0x7fd4ff);
// Each segment is drawn twice. Bound both passes when scrubbing long scans.
const MAX_SEGMENTS = 4096;
const SAMPLES = 8; // points per keyframe gap along the smoothed path

function glowMaterial(linewidth: number, opacity: number) {
  return new LineMaterial({
    color: 0xffffff,
    vertexColors: true,
    linewidth,
    transparent: true,
    opacity,
    depthTest: false,
    depthWrite: false,
    blending: T.AdditiveBlending,
  });
}

/** Points along the path and their fade, oldest dim, newest full. */
export function trail(poses: T.Vector3[]) {
  const curve = poses.length > 2 ? new T.CatmullRomCurve3(poses, false, "centripetal") : null;
  const count = curve ? Math.min((poses.length - 1) * SAMPLES, MAX_SEGMENTS) + 1 : poses.length;
  const positions = new Float32Array(count * 3);
  const colors = new Float32Array(count * 3);
  const point = new T.Vector3();
  for (let i = 0; i < count; i++) {
    const t = count > 1 ? i / (count - 1) : 1;
    const v = curve ? curve.getPoint(t, point) : poses[i];
    v?.toArray(positions, 3 * i);
    const fade = 0.06 + 0.94 * t * t;
    colors[3 * i] = GLOW.r * fade;
    colors[3 * i + 1] = GLOW.g * fade;
    colors[3 * i + 2] = GLOW.b * fade;
  }
  return { positions, colors };
}

export const cameras: Factory = ({ state, renderer }) => {
  const group = new T.Group();
  const core = glowMaterial(2.5, 1);
  const halo = glowMaterial(9, 0.28);
  const frustumMaterial = new T.LineBasicMaterial({
    color: GLOW,
    depthTest: false,
    depthWrite: false,
    transparent: true,
    blending: T.AdditiveBlending,
  });
  const frustumGeometry = (() => {
    const corners = [
      [-0.16, 0.09, -0.23],
      [0.16, 0.09, -0.23],
      [0.16, -0.09, -0.23],
      [-0.16, -0.09, -0.23],
    ];
    const geometry = new T.BufferGeometry();
    geometry.setAttribute(
      "position",
      new T.Float32BufferAttribute([0, 0, 0, ...corners.flat()], 3),
    );
    geometry.setIndex([0, 1, 0, 2, 0, 3, 0, 4, 1, 2, 2, 3, 3, 4, 4, 1]);
    return geometry;
  })();
  const drawn: { dispose: () => void }[] = [];
  const size = new T.Vector2();
  function clear() {
    drawn.splice(0).forEach((part) => part.dispose());
  }
  let marked = "";
  return {
    group,
    frame(ms) {
      const canvas = renderer.domElement;
      size.set(
        Math.max(1, canvas.clientWidth || canvas.width),
        Math.max(1, canvas.clientHeight || canvas.height),
      );
      core.resolution.copy(size);
      halo.resolution.copy(size);
      const frames = state
        .at(ms)
        .elements.filter((e) => e.layer === "photo" && e.class === "keyframe");
      const key = frames.map((e) => e.version).join(",");
      if (key === marked) return;
      marked = key;
      group.userData.keyframes = frames.length;
      frames.sort(
        (a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt) || a.version - b.version,
      );
      const paths = new Map<string, { poses: T.Vector3[]; last: number[] }>();
      for (const e of frames) {
        const id = e.id.startsWith("kf:") ? e.id.split(":")[1] : e.evidenceRefs[0];
        if (!id) continue;
        const path = paths.get(id) ?? { poses: [], last: e.pose };
        path.poses.push(new T.Vector3().fromArray(e.pose));
        path.last = e.pose;
        paths.set(id, path);
      }
      clear();
      for (const [id, { poses, last }] of paths) {
        const frustum = new T.LineSegments(frustumGeometry, frustumMaterial);
        frustum.name = "pose:" + id;
        frustum.position.fromArray(last);
        frustum.quaternion.fromArray(last, 3).normalize();
        frustum.renderOrder = 6;
        group.add(frustum);
        drawn.push({ dispose: () => frustum.removeFromParent() });
        if (poses.length < 2) continue;
        const { positions, colors } = trail(poses);
        const geometry = new LineGeometry();
        geometry.setPositions(positions);
        geometry.setColors(colors);
        for (const material of [halo, core]) {
          const line = new Line2(geometry, material);
          line.name = (material === core ? "trail:" : "halo:") + id;
          line.frustumCulled = false;
          line.renderOrder = 5;
          group.add(line);
        }
        drawn.push({
          dispose() {
            group.children
              .filter((child) => child instanceof Line2 && child.geometry === geometry)
              .forEach((child) => child.removeFromParent());
            geometry.dispose();
          },
        });
      }
    },
    dispose() {
      clear();
      core.dispose();
      halo.dispose();
      frustumMaterial.dispose();
      frustumGeometry.dispose();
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
