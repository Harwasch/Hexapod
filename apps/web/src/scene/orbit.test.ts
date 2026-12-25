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

function mouse(type: string, x: number, time: number) {
  const event = new MouseEvent(type, { clientX: x, clientY: 300, bubbles: true, button: 0 });
  Object.defineProperty(event, "timeStamp", { value: time });
  return Object.assign(event, { pointerId: 1, pointerType: "mouse" });
}

/**
 * A drag of `steps` moves `dx` px apart every `every` ms (the final one `last` px), released
 * `hold` ms after it, then frames at `hz` until the coast stops.
 */
interface Fling {
  hold?: number;
  every?: number;
  steps?: number;
  dx?: number;
  last?: number;
}
function fling(hz: number, options: Fling = {}) {
  const { hold = 0, every = 1000 / 60, steps = 6, dx = 12 } = options;
  const last = options.last ?? dx;
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal("requestAnimationFrame", (run: FrameRequestCallback) => frames.push(run));
  vi.stubGlobal("cancelAnimationFrame", () => undefined);
  const camera = new PerspectiveCamera(44, 1, 0.01, 100);
  camera.position.set(0, 4, 8);
  const element = document.createElement("div");
  Object.defineProperty(element, "clientHeight", { value: 600 });
  const controls = orbit(
    camera,
    element,
    () => new Vector3(0, 0, 0),
    () => undefined,
  );
  controls.target.set(0, 0, 0);
  controls.update();
  let time = 1000;
  element.dispatchEvent(mouse("pointerdown", 100, time));
  let x = 100;
  for (let i = 1; i <= steps; i++)
    element.dispatchEvent(mouse("pointermove", (x += i < steps ? dx : last), (time += every)));
  const released = camera.position.clone();
  element.dispatchEvent(mouse("pointerup", x, time + hold));
  let count = 0;
  for (let t = time + hold; frames.length && count < 2000; count++)
    frames.shift()!((t += 1000 / hz));
  controls.dispose();
  vi.unstubAllGlobals();
  return { released, rest: camera.position.clone(), frames: count };
}

test("a fling coasts the same way at 60 Hz and 120 Hz", () => {
  const slow = fling(60);
  const fast = fling(120);
  expect(slow.rest.distanceTo(slow.released)).toBeGreaterThan(0.5);
  expect(fast.rest.distanceTo(slow.rest)).toBeLessThan(0.02 * slow.rest.distanceTo(slow.released));
  // Pointer events twice as dense, at the same hand speed, coast the same too.
  const dense = fling(60, { every: 1000 / 120, steps: 12, dx: 6 });
  expect(dense.rest.distanceTo(slow.rest)).toBeLessThan(0.02 * slow.rest.distanceTo(slow.released));
});

test("letting go after holding still does not drift", () => {
  const held = fling(60, { hold: 300 });
  expect(held.rest.distanceTo(held.released)).toBeLessThan(1e-9);
});

test("a last move that goes nowhere ends the drag without coasting", () => {
  const stopped = fling(60, { steps: 7, dx: 12, last: 0 });
  expect(stopped.rest.distanceTo(stopped.released)).toBeLessThan(1e-9);
});
