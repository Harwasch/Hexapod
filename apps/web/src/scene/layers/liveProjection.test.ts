import { expect, test, vi } from "vitest";
import * as T from "three";
import type { Context } from "./layer";
import { liveProjection } from "./liveProjection";
import type { Source } from "./liveLens";

test("camera depth follows the scan and calibration, never video ticks, and releases borrowed surfaces", () => {
  vi.useFakeTimers();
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
  const layer = liveProjection({
    renderer,
    invalidate,
    cameraSource: () => source,
  } as unknown as Context);
  const surface = new T.Group();
  const wall = new T.Mesh(new T.PlaneGeometry(2, 2));
  wall.userData.pick = true;
  surface.add(wall, new T.Mesh());
  const disposed = vi.spyOn(wall.geometry, "dispose");
  const callbacks = new Map<string, VideoFrameRequestCallback>();
  try {
    for (const id of ["a", "b", "c", "d"]) {
      const video = document.createElement("video");
      Object.defineProperties(video, {
        videoWidth: { value: 640 },
        videoHeight: { value: 360 },
        readyState: { value: 3 },
      });
      if (id === "d") {
        video.requestVideoFrameCallback = (fn) => {
          callbacks.set(id, fn);
          return 1;
        };
        video.cancelVideoFrameCallback = () => {
          callbacks.delete(id);
        };
      }
      layer.video(id, video);
    }
    layer.project(surface);
    vi.advanceTimersByTime(500);
    layer.project(surface);
    expect(render).toHaveBeenCalledTimes(3);
    invalidate.mockClear();
    callbacks.get("d")?.(0, {} as VideoFrameCallbackMetadata);
    expect(invalidate).not.toHaveBeenCalled();
    surface.position.x++;
    layer.project(surface);
    expect(render).toHaveBeenCalledTimes(6);
    source.calibration!.version++;
    layer.project(surface);
    expect(render).toHaveBeenCalledTimes(9);
    vi.advanceTimersByTime(500);
    layer.project(surface);
    source.calibration!.registration = "lost";
    layer.project(surface);
    expect(layer.group.children).toHaveLength(1);
    vi.advanceTimersByTime(250);
    layer.project(surface);
    expect(layer.group.children).toHaveLength(0);
    source.calibration!.registration = "registered";
    layer.project(surface);
    expect(render).toHaveBeenCalledTimes(12);
    layer.project(undefined);
    expect(layer.group.children).toHaveLength(0);
    vi.advanceTimersByTime(750);
    layer.project(surface);
    expect(layer.group.children).toHaveLength(0);
  } finally {
    layer.dispose();
    vi.useRealTimers();
  }
  expect(callbacks.size).toBe(0);
  expect(disposed).not.toHaveBeenCalled();
});
