import { afterEach, beforeEach, expect, test, vi } from "vitest";
import * as T from "three";
import type { Context } from "./layer";
import { liveProjection } from "./liveProjection";
import { FADE_MS, STALE_MS, type Source } from "./liveLens";

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function fixture() {
  const now = Date.now();
  const source: Source = {
    calibration: {
      pose: [1, 2, 3, 0, 0, 0, 1],
      resolution: [640, 360],
      intrinsics: [320, 320, 319.5, 179.5],
      registration: "registered",
      quality: 1,
      method: "manual",
      version: 1,
      createdAt: "",
    },
    lastFrame: now,
    lastDecoded: now,
  };
  const render = vi.fn((scene: T.Scene) => {
    expect(scene.overrideMaterial).toBeInstanceOf(T.MeshDepthMaterial);
    expect(scene.children).toHaveLength(1);
  });
  const renderer = {
    domElement: document.createElement("canvas"),
    render,
    getRenderTarget: () => null,
    setRenderTarget: vi.fn(),
  };
  const invalidate = vi.fn();
  const over = vi.fn(() => false);
  const cameraSource = vi.fn((): Source | undefined => source);
  const layer = liveProjection({
    renderer,
    invalidate,
    cameraSource,
    gpu: { over },
  } as unknown as Context);
  const surface = new T.Group();
  const wall = new T.Mesh(new T.PlaneGeometry(2, 2));
  wall.userData.pick = true;
  surface.add(wall, new T.Mesh());
  const disposed = vi.spyOn(wall.geometry, "dispose");

  function attach(id = "a", withCallback = true) {
    const video = document.createElement("video");
    Object.defineProperties(video, {
      videoWidth: { value: 640 },
      videoHeight: { value: 360 },
      readyState: { value: 3 },
    });
    const callbacks = new Map<number, VideoFrameRequestCallback>();
    let serial = 0;
    const request = vi.fn((fn: VideoFrameRequestCallback) => {
      callbacks.set(++serial, fn);
      return serial;
    });
    if (withCallback) {
      video.requestVideoFrameCallback = request;
      video.cancelVideoFrameCallback = (i) => {
        callbacks.delete(i);
      };
    }
    layer.video(id, video);
    function present() {
      for (const [key, cb] of [...callbacks]) {
        callbacks.delete(key);
        cb(performance.now(), {
          presentationTime: performance.now(),
        } as VideoFrameCallbackMetadata);
      }
    }
    return { callbacks, request, present };
  }
  const draw = () => layer.project(surface);
  const material = () =>
    (layer.group.children[0] as T.Mesh<T.BufferGeometry, T.ShaderMaterial>).material;
  const maps = () =>
    (material().uniforms.photoMap!.value as T.Texture[]).filter((t) => t instanceof T.VideoTexture);
  return {
    source,
    cameraSource,
    render,
    invalidate,
    over,
    layer,
    surface,
    disposed,
    attach,
    draw,
    material,
    maps,
  };
}

test("camera depth follows the scan and calibration, never video ticks, and releases borrowed surfaces", () => {
  const { layer, attach, draw, render, invalidate, surface, source, disposed } = fixture();
  for (const id of ["a", "b", "c"]) attach(id, false);
  const fourth = attach("d");
  draw();
  vi.advanceTimersByTime(500);
  draw();
  expect(render).toHaveBeenCalledTimes(3);
  invalidate.mockClear();
  fourth.present();
  expect(invalidate).not.toHaveBeenCalled();
  surface.position.x++;
  draw();
  expect(render).toHaveBeenCalledTimes(6);
  source.calibration!.version++;
  draw();
  expect(render).toHaveBeenCalledTimes(9);
  layer.dispose();
  expect(fourth.callbacks.size).toBe(0);
  expect(disposed).not.toHaveBeenCalled();
});

test("hidden and unplaced tracks never start frame work, even if they remain attached", () => {
  const { layer, cameraSource, source, attach, draw, render, invalidate, maps } = fixture();
  const feed = attach();
  layer.project(undefined);
  expect(feed.request).not.toHaveBeenCalled();
  cameraSource.mockReturnValue(undefined);
  draw();
  feed.present();
  expect(feed.request).not.toHaveBeenCalled();
  expect(render).not.toHaveBeenCalled();
  expect(invalidate).not.toHaveBeenCalled();
  cameraSource.mockReturnValue(source);
  draw();
  feed.present();
  draw();
  const map = maps()[0]!;
  const version = map.version;
  invalidate.mockClear();
  layer.project(undefined);
  expect(feed.callbacks.size).toBe(0);
  feed.present();
  vi.advanceTimersByTime(STALE_MS);
  expect(invalidate).not.toHaveBeenCalled();
  expect(map.version).toBe(version);
  expect(layer.group.children).toHaveLength(0);
  layer.dispose();
});

test("over budget drops the pass, then waits for a newly presented frame on resume", () => {
  const { layer, over, attach, draw, render, invalidate } = fixture();
  const feed = attach();
  draw();
  feed.present();
  draw();
  expect(render).toHaveBeenCalledOnce();
  over.mockReturnValue(true);
  invalidate.mockClear();
  draw();
  expect(feed.callbacks.size).toBe(0);
  expect(layer.group.children).toHaveLength(0);
  expect(vi.getTimerCount()).toBe(0);
  expect(invalidate).not.toHaveBeenCalled();
  over.mockReturnValue(false);
  draw();
  expect(render).toHaveBeenCalledOnce();
  feed.present();
  draw();
  expect(render).toHaveBeenCalledTimes(2);
  layer.dispose();
});

test("dispose releases all owned resources and late callbacks cannot schedule more work", () => {
  const { layer, attach, draw, material, maps, invalidate, disposed } = fixture();
  const depth = vi.spyOn(T.MeshDepthMaterial.prototype, "dispose");
  const targets = vi.spyOn(T.WebGLRenderTarget.prototype, "dispose");
  const feeds = [attach("a"), attach("b"), attach("c")];
  draw();
  feeds.forEach((f) => f.present());
  draw();
  vi.advanceTimersByTime(FADE_MS);
  draw();
  const shader = vi.spyOn(material(), "dispose");
  const textures = maps().map((t) => vi.spyOn(t, "dispose"));
  expect(textures).toHaveLength(3);
  expect(vi.getTimerCount()).toBeGreaterThan(0);
  const late = feeds.flatMap((f) => [...f.callbacks.values()]);
  invalidate.mockClear();
  layer.dispose();
  expect(vi.getTimerCount()).toBe(0);
  expect(targets).toHaveBeenCalledTimes(3);
  textures.forEach((release) => expect(release).toHaveBeenCalledOnce());
  expect(shader).toHaveBeenCalledOnce();
  expect(depth).toHaveBeenCalledOnce();
  expect(disposed).not.toHaveBeenCalled();
  late.forEach((cb) => cb(0, {} as VideoFrameCallbackMetadata));
  feeds.forEach((f) => expect(f.callbacks.size).toBe(0));
  vi.runAllTimers();
  expect(invalidate).not.toHaveBeenCalled();
});

test("manual lens scales with the stream but cannot project a different crop", () => {
  const { layer, attach, source, draw, render } = fixture();
  attach("a", false);
  source.calibration!.resolution = [480, 640];
  draw();
  expect(render).not.toHaveBeenCalled();
  source.calibration!.resolution = [1280, 720];
  draw();
  expect(render).toHaveBeenCalledOnce();
  layer.dispose();
});

test.each(["lost", "drift", "uncalibrated", "stale"] as const)(
  "a %s feed cannot contribute pixels to another camera's pass",
  (reason) => {
    const { layer, attach, draw, source, cameraSource, maps, surface } = fixture();
    const good = { ...source, calibration: { ...source.calibration! } };
    cameraSource.mockImplementation((id?: string) => (id === "b" ? good : source));
    attach("a", false);
    attach("b", false);
    draw();
    vi.advanceTimersByTime(FADE_MS);
    draw();
    const [bad, remaining] = maps();
    expect(bad).toBeDefined();
    if (reason === "uncalibrated") source.calibration = null;
    else if (reason === "stale") source.lastDecoded = Date.now() - STALE_MS;
    else source.calibration!.registration = reason;
    layer.project(surface, true);
    expect(maps()).toHaveLength(1);
    expect(maps()[0]).toBe(remaining);
    layer.dispose();
  },
);

test("room updates wake only eligible feeds and never draw or upload between stage frames", () => {
  const { layer, attach, source, cameraSource, surface, invalidate, render, draw, maps } =
    fixture();
  cameraSource.mockReturnValue(undefined);
  attach("a", false);
  const refresh = () => layer.project(surface, true);
  refresh();
  expect(invalidate).not.toHaveBeenCalled();
  cameraSource.mockReturnValue(source);
  refresh();
  expect(invalidate).toHaveBeenCalledOnce();
  expect(render).not.toHaveBeenCalled();
  draw();
  const map = maps()[0]!;
  const version = map.version;
  invalidate.mockClear();
  refresh();
  draw();
  expect(map.version).toBe(version);
  invalidate.mockClear();
  vi.advanceTimersByTime(100);
  source.lastDecoded = Date.now();
  refresh();
  expect(invalidate).toHaveBeenCalledOnce();
  expect(map.version).toBe(version);
  draw();
  expect(map.version).toBe(version + 1);
  cameraSource.mockReturnValue(undefined);
  refresh();
  invalidate.mockClear();
  refresh();
  vi.advanceTimersByTime(STALE_MS);
  expect(invalidate).not.toHaveBeenCalled();
  layer.dispose();
});
