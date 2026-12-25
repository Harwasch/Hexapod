import { afterEach, expect, test, vi } from "vitest";
import type { Snapshot } from "./store";

vi.mock("livekit-client", () => {
  class Room {
    remoteParticipants = new Map();
    localParticipant = { publishData: () => Promise.resolve() };
    on() {
      return this;
    }
    connect() {
      return Promise.resolve();
    }
    disconnect() {
      return Promise.resolve();
    }
  }
  return {
    Room,
    RoomEvent: new Proxy({}, { get: (_, key) => key }),
    Track: { Kind: { Video: "video" } },
  };
});
vi.mock("./stage", () => ({
  stage: () => ({
    packet: () => undefined,
    leave: () => undefined,
    join: () => undefined,
    cancelWake: () => undefined,
    video: () => undefined,
    seek: () => undefined,
    dispose: () => undefined,
  }),
}));

const { join } = await import("./room");
const { forgetPrefetched, prefetchLod } = await import("./prefetch");

const scene = { id: "one", name: "Studio", createdAt: "2026-12-19T13:00:00Z", version: 7 };
const snapshot = { scene, sensors: [], elements: [], events: [] } as unknown as Snapshot;

function serve(head: object, sensors: object[] = []) {
  const request = vi.fn((url: string) => {
    const path = new URL(url, "http://x").pathname.replace("/api/v1/scenes/one", "");
    if (path === "/token") return Promise.resolve(Response.json({ url: "wss://room", token: "t" }));
    if (path === "/snapshot") return Promise.resolve(Response.json(snapshot));
    if (path === "/lod") return Promise.resolve(new Response(null, { status: 404 }));
    if (path === "") return Promise.resolve(Response.json(head));
    if (path === "/sensors") return Promise.resolve(Response.json(sensors));
    return Promise.resolve(Response.json({}));
  });
  vi.stubGlobal("fetch", request);
  return request;
}
const reads = (request: ReturnType<typeof serve>, path: string) =>
  request.mock.calls.filter(([url]) => new URL(url, "http://x").pathname.endsWith(path)).length;

afterEach(() => {
  forgetPrefetched();
  vi.unstubAllGlobals();
});

test("joining does not read the snapshot the view opened with again", async () => {
  const request = serve(scene);
  const status: string[] = [];
  const session = join(
    document.createElement("div"),
    snapshot,
    (_name, _sensors, value) => status.push(value),
    () => undefined,
  );
  await vi.waitFor(() => expect(status).toContain("Online"));
  // Only the head, to see whether anything committed since the snapshot.
  await vi.waitFor(() => expect(reads(request, "/scenes/one")).toBe(1));
  expect(reads(request, "/snapshot")).toBe(0);
  session.dispose();
});

test("a phone registered since the opening snapshot shows on join", async () => {
  const phone = { id: "p1", name: "iPhone", kind: "phone", simulated: false, calibration: null };
  const request = serve(scene, [phone]);
  const names: string[][] = [];
  const session = join(
    document.createElement("div"),
    snapshot,
    (_name, sensors) => names.push(sensors.map((s) => s.name)),
    () => undefined,
  );
  await vi.waitFor(() => expect(names.at(-1)).toEqual(["iPhone"]));
  expect(reads(request, "/snapshot")).toBe(0);
  session.dispose();
});

test("a commit since the opening snapshot is read on join", async () => {
  const request = serve({ ...scene, version: 8 });
  const session = join(
    document.createElement("div"),
    snapshot,
    () => undefined,
    () => undefined,
  );
  await vi.waitFor(() => expect(reads(request, "/snapshot")).toBe(1));
  session.dispose();
});

test("a manifest read beside the snapshot is not read again by the view", async () => {
  const request = serve(scene);
  prefetchLod("one");
  const session = join(
    document.createElement("div"),
    snapshot,
    () => undefined,
    () => undefined,
  );
  await vi.waitFor(() => expect(reads(request, "/scenes/one")).toBe(1));
  expect(reads(request, "/lod")).toBe(1);
  session.dispose();
});
