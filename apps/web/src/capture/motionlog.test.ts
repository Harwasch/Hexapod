import { expect, it } from "vitest";
import { MOTION_FORMAT, MotionLog } from "./motionlog";

const text = (file: File) =>
  new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.readAsText(file);
  });

it("keeps raw motion, frame times and the camera's settings, timed from the recording", async () => {
  let frame: VideoFrameRequestCallback = () => undefined;
  const video = {
    requestVideoFrameCallback: (f: VideoFrameRequestCallback) => ((frame = f), 1),
    cancelVideoFrameCallback: () => undefined,
  } as unknown as HTMLVideoElement;
  let zoom = 1;
  const track = {
    getSettings: () => ({ width: 1920, zoom, deviceId: "secret", groupId: "secret" }),
  } as unknown as MediaStreamTrack;
  const began = 5000;
  const log = new MotionLog(performance.timeOrigin + began, video, track);
  const motion = Object.assign(new Event("devicemotion"), {
    accelerationIncludingGravity: { x: 0, y: -9.81, z: 0 },
    acceleration: null,
    rotationRate: { alpha: 1, beta: 2, gamma: 3 },
  });
  Object.defineProperty(motion, "timeStamp", { value: began + 16.5 });
  window.dispatchEvent(motion);
  frame(began + 40, { captureTime: began + 20, mediaTime: 0.04 } as VideoFrameCallbackMetadata);
  zoom = 2;
  frame(began + 2000, { mediaTime: 2 } as VideoFrameCallbackMetadata);
  const file = log.stop();
  expect(file?.name).toBe("motion.json");
  const body = JSON.parse(await text(file!)) as Record<string, unknown>;
  expect(body.format).toBe(MOTION_FORMAT);
  expect(body.motion).toEqual([[16.5, 0, -9.81, 0, null, null, null, 1, 2, 3]]);
  expect(body.frames).toEqual([
    [40, 20, 0.04],
    [2000, null, 2],
  ]);
  expect(body.camera).toEqual([
    { ms: 0, settings: { width: 1920, zoom: 1 } },
    { ms: 2000, settings: { width: 1920, zoom: 2 } },
  ]);
});

it("stores nothing for a device that feels nothing", () => {
  expect(new MotionLog(Date.now(), {} as HTMLVideoElement, undefined).stop()).toBeNull();
});
