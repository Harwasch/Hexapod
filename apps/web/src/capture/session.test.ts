import { afterEach, beforeEach, expect, it, vi } from "vitest";

const local = vi.hoisted(() => ({
  publishData: vi.fn(() => Promise.resolve()),
  publishTrack: vi.fn(() => Promise.resolve()),
  unpublishTrack: vi.fn(() => Promise.resolve()),
}));
const heard = vi.hoisted(() => ({ data: null as null | ((...a: unknown[]) => void) }));
vi.mock("livekit-client", () => ({
  ConnectionState: { Connected: "connected" },
  RoomEvent: { DataReceived: "data" },
  Track: { Source: { Camera: "camera" } },
  LocalVideoTrack: class {
    stop = () => undefined;
  },
  Room: class {
    state = "connected";
    localParticipant = local;
    on(_event: string, f: (...a: unknown[]) => void) {
      heard.data = f;
    }
    connect = () => Promise.resolve();
    disconnect = () => Promise.resolve();
  },
}));

import { brightness, type Joined, LOST_MS, Session } from "./session";

const joined = { grant: { url: "", token: "" } } as Joined;
const reading = (x: number, y: number, z: number) =>
  ({ accelerationIncludingGravity: { x, y, z }, rotationRate: null }) as DeviceMotionEvent;
const sent = (topic: string) =>
  (local.publishData.mock.calls as unknown as [Uint8Array, { topic: string }][])
    .filter(([, options]) => options.topic === topic)
    .map(([body]) => JSON.parse(new TextDecoder().decode(body)) as Record<string, unknown>);

beforeEach(() => {
  HTMLCanvasElement.prototype.captureStream = () =>
    ({ getVideoTracks: () => [{}] }) as unknown as MediaStream;
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

it("tells the place which way is up, on an iPhone too", () => {
  const s = new Session(joined);
  s.orient({ alpha: 10, beta: 80, gamma: 2 });
  s.motion(reading(0.3, -9.6, -1.7)); // Safari, phone held up
  expect(sent("motion")[0]?.g).toEqual([-0.3, 9.6, 1.7]);
});

it("follows how the walk goes", () => {
  const s = new Session(joined);
  void s.connect();
  const say = (body: object) =>
    heard.data?.(
      new TextEncoder().encode(JSON.stringify(body)),
      { identity: "worker:vision" },
      0,
      "vision",
    );
  say({ ready: true });
  expect(s.walk).toEqual({ placed: 0, track: "starting" });
  say({ ready: true, placed: 5, track: "good" });
  expect(s.walk).toEqual({ placed: 5, track: "good" });
  say({ ready: true, placed: 5, track: "lost" });
  expect(s.goBack).toBe(true);
  // Not for ever: the recording goes on, and a person who can't find it is left in peace.
  vi.spyOn(Date, "now").mockReturnValue(Date.now() + LOST_MS);
  say({ ready: true, placed: 5, track: "lost" });
  expect(s.goBack).toBe(false);
});

it("takes a stopped camera off the place's screens and keeps the room", async () => {
  const s = new Session(joined);
  await s.connect();
  await s.hide();
  expect(local.unpublishTrack).toHaveBeenCalledOnce();
  await s.close();
});

it("measures how dark the picture is", () => {
  const dim = new Uint8ClampedArray(64 * 40).fill(12);
  expect(brightness(dim)).toBe(12);
});

it("boosts only the addressed idle camera for at most 15 seconds and leaves Scan alone", async () => {
  let now = 0;
  vi.spyOn(performance, "now").mockImplementation(() => now);
  const s = new Session({ ...joined, sensorId: "a" });
  await s.connect();
  s.setLevel("Idle");
  function boost(identity: string, sensorId: string) {
    heard.data?.(
      new TextEncoder().encode(JSON.stringify({ sensorId, ms: 20000 })),
      { identity },
      0,
      "boost",
    );
  }
  boost("viewer:x", "a");
  boost("worker:x", "b");
  s.setLevel("Idle");
  expect(sent("budget").at(-1)?.level).toBe("Idle");
  boost("worker:x", "a");
  expect(sent("budget").at(-1)?.level).toBe("Watch");
  s.setLevel("Scan");
  boost("worker:x", "a");
  expect(sent("budget").at(-1)?.level).toBe("Scan");
  now = 15000;
  s.setLevel("Idle");
  expect(sent("budget").at(-1)?.level).toBe("Idle");
  await s.close();
});
