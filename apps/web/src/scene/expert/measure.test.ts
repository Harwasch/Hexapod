import { expect, it } from "vitest";
import {
  Group,
  Mesh,
  MeshBasicMaterial,
  PerspectiveCamera,
  PlaneGeometry,
  Raycaster,
  Vector2,
  Vector3,
} from "three";
import { measure, reading, surface } from "./measure";
import { flatCamera, fade } from "./optics";

it("uses the nearest visible scan triangle in either projection, never a missing wall", () => {
  const scene = new Group(),
    camera = new PerspectiveCamera(60, 1, 0.1, 100);
  const mesh = new Mesh(new PlaneGeometry(2, 2));
  mesh.userData.pick = true;
  mesh.position.set(0, 0, -4);
  scene.add(mesh, new Mesh(new PlaneGeometry(3, 3)));
  scene.updateMatrixWorld();
  for (const eye of [camera, flatCamera(camera, 4)]) {
    const hit = (x: number) => surface(new Raycaster(), scene, eye, new Vector2(x, 0), null);
    expect(hit(0)?.toArray()).toEqual([0, 0, -4]);
    expect(hit(1)).toBeUndefined();
    mesh.visible = false;
    expect(hit(0)).toBeUndefined();
    mesh.visible = true;
  }
});
it("measures slope, vertical rise and translated concave floor polygons in either order", () => {
  const a = new Vector3(10, 1, 12),
    b = new Vector3(13, 5, 12);
  expect(measure([a], "Distance")).toBeUndefined();
  expect(measure([a, b], "Distance")).toBe(5);
  expect(measure([b, a], "Height")).toBe(4);
  expect(reading([a, b], "Distance", "ft")).toBe("16.40 ft");
  const points = [
    a,
    b,
    new Vector3(13, 0, 14),
    new Vector3(11, 1, 14),
    new Vector3(11, 0, 16),
    new Vector3(10, 2, 16),
  ];
  expect(measure([a, b], "Area")).toBeUndefined();
  expect(measure(points, "Area")).toBe(8);
  expect(reading(points.reverse(), "Area", "ft")).toBe("86.11 ft²");
  expect(reading(points, "Area", "m")).toBe("8.00 m²");
});
it("multiplies transient material fades once even for shared geometry, then restores them", () => {
  const layer = new Group(),
    mesh = new Mesh(undefined, new MeshBasicMaterial());
  mesh.material.opacity = 0.6;
  layer.add(mesh, mesh.clone());
  const restore = fade(layer, 0.5);
  expect(mesh.material.opacity).toBe(0.3);
  expect(mesh.material.transparent).toBe(true);
  restore();
  expect(mesh.material.opacity).toBe(0.6);
  expect(mesh.material.transparent).toBe(false);
  expect(mesh.material.depthWrite).toBe(true);
});
