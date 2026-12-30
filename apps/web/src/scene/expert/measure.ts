import type { Raycaster, Object3D, Camera, Vector2, Vector3 } from "three";
import { hidden, type Room } from "../cutaway";

export const modes = ["Distance", "Height", "Area"] as const;
export type Mode = (typeof modes)[number];

/** The same visible triangles as orbit, without its fallback plane in empty space. */
export function surface(
  ray: Raycaster,
  scene: Object3D,
  camera: Camera,
  ndc: Vector2,
  cut: Room | null,
) {
  ray.setFromCamera(ndc, camera);
  const meshes: Object3D[] = [];
  scene.traverseVisible((node) => {
    if (node.userData.pick && "isMesh" in node) meshes.push(node);
  });
  return ray
    .intersectObjects(meshes, false)
    .find(({ point }) => !cut || !hidden(point, camera.position, cut))?.point;
}

/** World units are metres with Y up. Area is the footprint on the floor. */
export function measure(points: readonly Vector3[], mode: Mode) {
  const [a, b] = points;
  if (!a || !b) return;
  if (mode === "Height") return Math.abs(b.y - a.y);
  if (mode === "Distance") return a.distanceTo(b);
  if (points.length < 3) return;
  let twice = 0,
    prev = a;
  for (const p of points) {
    twice += (prev.x - a.x) * (p.z - a.z) - (prev.z - a.z) * (p.x - a.x);
    prev = p;
  }
  return Math.abs(twice) / 2;
}

export function reading(points: readonly Vector3[], mode: Mode, unit: "m" | "ft") {
  const value = measure(points, mode);
  if (value === undefined) return "";
  const square = mode === "Area";
  const length = unit === "m" ? 1 : 0.3048;
  return (
    (value / (square ? length * length : length)).toFixed(2) + " " + unit + (square ? "²" : "")
  );
}
