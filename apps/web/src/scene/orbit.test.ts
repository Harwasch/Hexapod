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

/** Controls in Blender's style over a point at the origin, seen from (0, 0, 10). */
function blender(hit: Vector3 | null = null) {
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal("requestAnimationFrame", (run: FrameRequestCallback) => frames.push(run));
  vi.stubGlobal("cancelAnimationFrame", () => undefined);
  const camera = new PerspectiveCamera(44, 1, 0.01, 100);
  camera.position.set(0, 0, 10);
  const element = document.createElement("div");
  Object.defineProperty(element, "clientHeight", { value: 600 });
  element.getBoundingClientRect = () => new DOMRect(0, 0, 600, 600);
  const pick = vi.fn(() => hit?.clone() ?? null);
  const controls = orbit(camera, element, pick, () => undefined);
  controls.update();
  controls.navigation("blender");
  const settle = () => {
    for (let t = performance.now(); frames.length;) frames.shift()!((t += 50));
  };
  const drag = (dx: number, dy: number, init: MouseEventInit = {}) => {
    const send = (type: string, x: number, y: number) =>
      element.dispatchEvent(
        Object.assign(
          new MouseEvent(type, { button: 1, clientX: x, clientY: y, bubbles: true, ...init }),
          { pointerId: 1, pointerType: "mouse" },
        ),
      );
    send("pointerdown", 100, 100);
    send("pointermove", 100 + dx, 100 + dy);
    send("pointerup", 100 + dx, 100 + dy);
    settle();
  };
  const wheel = (init: WheelEventInit & { notch?: number }) => {
    const event = new WheelEvent("wheel", {
      cancelable: true,
      clientX: 300,
      clientY: 300,
      ...init,
    });
    if (init.notch) Object.defineProperty(event, "wheelDelta", { value: init.notch });
    element.dispatchEvent(event);
    settle();
  };
  const key = (code: string, init: KeyboardEventInit = {}) => {
    const done = controls.key(new KeyboardEvent("keydown", { code, ...init }));
    settle();
    return done;
  };
  return { camera, controls, drag, wheel, key, pick };
}

test("Blender: the middle button turns about the centre of the view, not the point pressed", () => {
  const { camera, controls, drag } = blender();
  drag(90, 0);
  // 0.4 degrees a pixel, and no coasting after release.
  expect(camera.position.x).toBeCloseTo(-10 * Math.sin((36 * Math.PI) / 180), 5);
  expect(controls.target.length()).toBeCloseTo(0, 6);
  vi.unstubAllGlobals();
});

test("Blender: Shift pans, Ctrl zooms toward the centre, both together move through it", () => {
  const { camera, controls, drag } = blender();
  drag(0, 30, { shiftKey: true });
  expect(controls.target.y).toBeGreaterThan(0.1);
  expect(camera.position.distanceTo(controls.target)).toBeCloseTo(10, 5);
  const centre = controls.target.clone();
  drag(0, -50, { ctrlKey: true });
  expect(camera.position.distanceTo(controls.target)).toBeCloseTo(10 * Math.exp(-0.5), 5);
  expect(controls.target.distanceTo(centre)).toBeCloseTo(0, 6);
  const reach = camera.position.distanceTo(controls.target);
  drag(0, -50, { ctrlKey: true, shiftKey: true });
  expect(controls.target.z).toBeLessThan(centre.z - 1);
  expect(camera.position.distanceTo(controls.target)).toBeCloseTo(reach, 5);
  vi.unstubAllGlobals();
});

test("Blender: a trackpad swipe orbits, with Shift pans, and a pinch or a wheel zooms", () => {
  const swipe = blender();
  swipe.wheel({ deltaX: -7, deltaY: 3 });
  expect(swipe.camera.position.distanceTo(swipe.controls.target)).toBeCloseTo(10, 5);
  expect(swipe.camera.position.x).toBeLessThan(-0.3);
  swipe.controls.dispose();

  const pan = blender();
  pan.wheel({ deltaX: -7, deltaY: 3, shiftKey: true });
  expect(pan.controls.target.x).toBeLessThan(0);
  expect(pan.camera.position.z).toBeCloseTo(10, 5);

  const pinch = blender();
  pinch.wheel({ deltaX: 0, deltaY: -4.5, ctrlKey: true });
  expect(pinch.camera.position.distanceTo(pinch.controls.target)).toBeLessThan(9.7);
  expect(pinch.camera.position.x).toBeCloseTo(0, 5);

  const notch = blender();
  notch.wheel({ deltaY: 100, notch: -120 });
  expect(notch.camera.position.distanceTo(notch.controls.target)).toBeCloseTo(12, 4);
  vi.unstubAllGlobals();
});

test("Blender: the number keys give the standard views and centre the point under the cursor", () => {
  const point = new Vector3(1, 0.5, -1);
  const { camera, controls, key, drag } = blender(point);
  // Switching styles puts the centre on what the view is looking at.
  expect(controls.target.distanceTo(point)).toBeCloseTo(0, 6);
  const offset = () => camera.position.clone().sub(controls.target).normalize();
  expect(key("Numpad3")).toBe(true);
  expect(offset().x).toBeCloseTo(1, 5);
  key("Digit1", { ctrlKey: true });
  expect(offset().z).toBeCloseTo(-1, 5);
  key("Numpad7");
  expect(offset().y).toBeGreaterThan(0.99);
  key("Numpad1");
  key("Numpad6");
  expect(offset().x).toBeCloseTo(Math.sin(Math.PI / 12), 5);
  controls.target.set(0, 0, 0);
  drag(1, 0);
  key("Period");
  expect(controls.target.distanceTo(point)).toBeCloseTo(0, 6);
  expect(key("KeyR")).toBe(false);
  controls.navigation("map");
  expect(key("Numpad1")).toBe(false);
  vi.unstubAllGlobals();
});

test("Map: one wheel gesture looks up the point under the cursor once", () => {
  const { controls, wheel, pick } = blender(new Vector3());
  controls.navigation("map");
  pick.mockClear();
  for (let i = 0; i < 10; i++) wheel({ deltaY: 20, clientX: 50 + (i % 2) });
  expect(pick).toHaveBeenCalledTimes(1);
  wheel({ deltaY: 20, clientX: 200 });
  expect(pick).toHaveBeenCalledTimes(2);
  vi.unstubAllGlobals();
});

test("a press takes the keys without the focus ring, which tabbing in brings back", () => {
  const element = document.createElement("canvas");
  element.tabIndex = 0;
  document.body.append(element);
  const camera = new PerspectiveCamera(44, 1, 0.01, 100);
  camera.position.set(0, 4, 8);
  const controls = orbit(camera, element, () => new Vector3(), vi.fn());
  element.dispatchEvent(touch("pointerdown", 1, 10, 10));
  expect(document.activeElement).toBe(element);
  expect(element.dataset.pressed).toBe("");
  // Leaving the browser blurs the page, not this element: coming back is no Tab either.
  element.dispatchEvent(new FocusEvent("blur"));
  expect(element.dataset.pressed).toBe("");
  element.blur();
  expect(element.dataset.pressed).toBeUndefined();
  controls.dispose();
  element.remove();
});

test("a registered viewpoint uses the mount direction, then restores the orbit", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const camera = new PerspectiveCamera();
  camera.position.set(3, 5, 8);
  const controls = orbit(camera, document.createElement("canvas"), () => null, vi.fn());
  try {
    controls.target.set(1, 2, 0);
    controls.update();
    const restore = controls.visit([2, 1, 0, 0, Math.SQRT1_2, 0, Math.SQRT1_2]);
    expect(camera.position.distanceTo(new Vector3(2, 1, 0))).toBeCloseTo(0);
    expect(camera.getWorldDirection(new Vector3()).x).toBeCloseTo(-1);
    restore();
    expect(camera.position.distanceTo(new Vector3(3, 5, 8))).toBeCloseTo(0);
    expect(controls.target.toArray()).toEqual([1, 2, 0]);
  } finally {
    controls.dispose();
    vi.unstubAllGlobals();
  }
});
