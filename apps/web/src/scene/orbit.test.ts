import { expect, test, vi } from "vitest";
import { PerspectiveCamera, Vector3 } from "three";
import { orbit, rotateAbout, zoomAbout } from "./orbit";

function project(position: Vector3, target: Vector3, point: Vector3) {
  const camera = new PerspectiveCamera(44, 1, 0.01, 100);
  camera.position.copy(position);
  camera.lookAt(target);
  camera.updateMatrixWorld();
  return point.clone().project(camera);
}

test("turning about a picked point keeps that point fixed on screen", () => {
  const position = new Vector3(6, 6, 8);
  const target = new Vector3(0, 0.9, 0);
  const pivot = new Vector3(1.5, 0.2, 0.5);
  const before = project(position, target, pivot);
  rotateAbout(position, target, pivot, 0.4, 0);
  const after = project(position, target, pivot);
  expect(after.x).toBeCloseTo(before.x, 5);
  expect(after.y).toBeCloseTo(before.y, 5);
});

test("pitch stops short of the pole", () => {
  const position = new Vector3(0, 5, 5);
  const target = new Vector3(0, 0, 0);
  rotateAbout(position, target, target.clone(), 0, -10);
  const forward = target.clone().sub(position).normalize();
  expect(forward.y).toBeGreaterThan(-1);
  expect(forward.y).toBeLessThan(-0.99);
  expect(position.distanceTo(target)).toBeCloseTo(Math.hypot(5, 5), 5);
});

test("zoom moves toward the cursor point without turning, and clamps", () => {
  const position = new Vector3(0, 0, 10);
  const target = new Vector3(0, 0, 0);
  const point = new Vector3(2, 0, 0);
  const direction = target.clone().sub(position).normalize();
  zoomAbout(position, target, point, 0.5, 0.3, 55);
  expect(target.clone().sub(position).normalize().distanceTo(direction)).toBeCloseTo(0, 6);
  expect(position.x).toBeCloseTo(1, 6);
  expect(position.z).toBeCloseTo(5, 6);
  zoomAbout(position, target, point, 0.0001, 0.3, 55);
  expect(position.distanceTo(point)).toBeCloseTo(0.3, 5);
  zoomAbout(position, target, point, 1000, 0.3, 55);
  expect(position.distanceTo(target)).toBeCloseTo(55, 4);
});

function touch(type: string, id: number, x: number, y: number) {
  const event = new MouseEvent(type, { clientX: x, clientY: y, bubbles: true });
  return Object.assign(event, { pointerId: id, pointerType: "touch" });
}

test("touch: one finger orbits, two fingers pinch toward their centre", () => {
  const camera = new PerspectiveCamera(44, 1, 0.01, 100);
  camera.position.set(0, 4, 8);
  const element = document.createElement("div");
  Object.defineProperty(element, "clientHeight", { value: 600 });
  const change = vi.fn();
  const controls = orbit(camera, element, () => new Vector3(0, 0, 0), change);
  controls.target.set(0, 0, 0);
  controls.update();
  element.dispatchEvent(touch("pointerdown", 1, 100, 100));
  element.dispatchEvent(touch("pointermove", 1, 130, 100));
  expect(camera.position.x).not.toBeCloseTo(0, 3);
  const distance = camera.position.distanceTo(controls.target);
  element.dispatchEvent(touch("pointerdown", 2, 200, 100));
  element.dispatchEvent(touch("pointermove", 2, 260, 100));
  expect(camera.position.distanceTo(controls.target)).toBeLessThan(distance);
  element.dispatchEvent(touch("pointerup", 2, 260, 100));
  element.dispatchEvent(touch("pointerup", 1, 130, 100));
  expect(change).toHaveBeenCalled();
  controls.dispose();
});
