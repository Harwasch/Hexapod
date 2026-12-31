import { PerspectiveCamera, Vector3 } from "three";
import { afterEach, expect, test, vi } from "vitest";
import { orbit } from "../orbit";
import { capture, drawCamera, project } from "./camera";

const sizes = [
  [390, 560],
  [820, 780],
  [1440, 810],
  [1600, 600],
] as const;
test.each(sizes)("a 1280×720 pixel sees the same ray as the stage at %i × %i", (w, h) => {
  const camera = new PerspectiveCamera(44, w / h);
  camera.position.set(1, 2, 3);
  camera.lookAt(-1, 1, 0);
  camera.updateMatrixWorld();
  const frame = capture(camera, w, h);
  expect(frame.pose).toEqual([1, 2, 3, ...camera.quaternion.toArray()]);
  const scale = Math.min(w / frame.width, h / frame.height);
  for (const [u, v] of [
    [0.5, 0.5],
    [640, 360],
    [1279.5, 719.5],
  ] as const) {
    const point = new Vector3((u - frame.cx) / frame.fx, (frame.cy - v) / frame.fy, -1);
    const world = camera.localToWorld(point);
    const p = world.clone().project(camera);
    expect((p.x * w) / 2).toBeCloseTo((u - 640) * scale, 8);
    expect((-p.y * h) / 2).toBeCloseTo((v - 360) * scale, 8);
    for (const [width, height] of sizes) {
      const replay = camera.clone();
      project(replay, width, height, frame);
      const s = Math.min(width / 1280, height / 720);
      const q = world.clone().project(replay);
      expect((q.x * width) / 2).toBeCloseTo((u - 640) * s, 8);
      expect((-q.y * height) / 2).toBeCloseTo((v - 360) * s, 8);
    }
  }
});

test.each(sizes)("off-axis camera and inverse at %i × %i", (w, h) => {
  const camera = new PerspectiveCamera();
  const frame = { ...capture(camera, w, h), fx: 820, fy: 790, cx: 620, cy: 355 };
  project(camera, w, h, frame);
  const world = new Vector3(0.2, 0.3, -2);
  const p = world.clone().project(camera);
  const s = Math.min(w / 1280, h / 720);
  expect((p.x * w) / 2).toBeCloseTo((620 + 82 - 640) * s, 8);
  expect((-p.y * h) / 2).toBeCloseTo((355 - 790 * 0.15 - 360) * s, 8);
  expect(p.unproject(camera).distanceTo(world)).toBeCloseTo(0, 8);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test.each([true, false])(
  "holding cancels momentum, fly to the returned pose, then dismiss on orbit (reduced motion %s)",
  (reduced) => {
    vi.useFakeTimers();
    vi.spyOn(window, "matchMedia").mockReturnValue({ matches: reduced } as MediaQueryList);
    const host = document.createElement("div");
    Object.defineProperties(host, { clientWidth: { value: 800 }, clientHeight: { value: 600 } });
    const canvas = document.createElement("canvas");
    const camera = new PerspectiveCamera(44, 4 / 3);
    camera.position.z = 5;
    const controls = orbit(
      camera,
      canvas,
      () => null,
      () => draw.moved(),
    );
    const draw = drawCamera(camera, controls, host, canvas, vi.fn());
    canvas.dispatchEvent(new WheelEvent("wheel", { deltaY: 120 }));
    const frame = draw.capture();
    const release = draw.show(frame);
    expect(canvas.inert).toBe(true);
    vi.advanceTimersByTime(500);
    expect(camera.position.toArray()).toEqual([0, 0, 5]);
    release();
    const moved = vi.fn(),
      painted = vi.fn();
    const target = { ...frame, pose: [1, 2, 3, 0, 1, 0, 0] };
    const back = draw.show(target, moved, painted);
    expect(camera.position.x).toBe(reduced ? 1 : 0);
    if (!reduced) {
      vi.advanceTimersByTime(150);
      draw.painted();
      expect(painted).not.toHaveBeenCalled();
      expect(camera.position.x).toBeGreaterThan(0);
      expect(camera.position.x).toBeLessThan(1);
      vi.advanceTimersByTime(200);
    }
    expect([...camera.position.toArray(), ...camera.quaternion.toArray()]).toEqual(target.pose);
    expect(painted).not.toHaveBeenCalled();
    draw.painted();
    expect(painted).toHaveBeenCalledOnce();
    expect(canvas.inert).toBe(false);
    controls.turn(0.2, 0);
    expect(moved).toHaveBeenCalledOnce();
    back();
    expect(camera.fov).toBe(44);
    controls.dispose();
  },
);

test.each([
  [390, 844],
  [820, 1106],
  [1440, 900],
])("a known point lands on the same stage and picture pixel at %i × %i", (width, height) => {
  const stage = new PerspectiveCamera(44, width / height);
  stage.position.set(2, 3, 5);
  stage.lookAt(0, 1, 0);
  stage.updateMatrixWorld();
  const point = new Vector3(0.25, 0.9, -0.4);
  const screen = point.clone().project(stage);
  const request = capture(stage, width, height);
  const picture = new PerspectiveCamera();
  picture.position.fromArray(request.pose);
  picture.quaternion.fromArray(request.pose, 3);
  picture.updateMatrixWorld();
  const { cx, cy, fx, fy, width: w, height: h } = request;
  const near = picture.near;
  picture.projectionMatrix.makePerspective(
    (-cx * near) / fx,
    ((w - cx) * near) / fx,
    (cy * near) / fy,
    ((cy - h) * near) / fy,
    near,
    picture.far,
  );
  const pixel = point.clone().project(picture);
  const scale = Math.min(width / w, height / h);
  expect(Math.abs(pixel.x)).toBeLessThan(1);
  expect(Math.abs(pixel.y)).toBeLessThan(1);
  expect((width + pixel.x * w * scale) / 2).toBeCloseTo(((1 + screen.x) * width) / 2, 8);
  expect((height - pixel.y * h * scale) / 2).toBeCloseTo(((1 - screen.y) * height) / 2, 8);
});

test("watching a view leaves orbit and the canvas live", () => {
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  const camera = new PerspectiveCamera(44, 4 / 3);
  camera.position.z = 5;
  const controls = orbit(
    camera,
    canvas,
    () => null,
    () => draw.moved(),
  );
  const draw = drawCamera(camera, controls, host, canvas, vi.fn());
  const moved = vi.fn(),
    touch = vi.fn();
  const release = draw.watch(moved, touch);
  canvas.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft" }));
  controls.turn(0.2, 0);
  expect(moved).toHaveBeenCalledOnce();
  expect(touch).toHaveBeenCalledOnce();
  expect(canvas.inert).toBeFalsy();
  release();
  controls.turn(0.2, 0);
  expect(moved).toHaveBeenCalledOnce();
  controls.dispose();
});
