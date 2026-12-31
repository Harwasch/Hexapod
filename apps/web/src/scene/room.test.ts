import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, test, vi } from "vitest";
import { SensorPanel } from "./SensorPanel";
import type { Sensor } from "./room";
import type { Context } from "./layers/layer";
import type { Snapshot } from "./store";

const publishData = vi.fn().mockResolvedValue(undefined);
const refreshProjection = vi.fn();
const previewMesh = vi.fn();
const receive = vi.fn();
const reset = vi.fn();
const fuse = vi.fn();
const packets = vi.fn();
const listeners = new Map<string, (...args: unknown[]) => void>();
const remoteParticipants = new Map<string, { identity: string; sid: string }>();
vi.mock("livekit-client", () => {
  class Room {
    remoteParticipants = remoteParticipants;
    localParticipant = { publishData };
    on(name: string, listener: (...args: unknown[]) => void) {
      listeners.set(name, listener);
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
  stage: (_host: unknown, _state: unknown, _preview: unknown, _api: unknown, options: Context) => ({
    cameraSource: options.cameraSource,
    lod: options.lod,
    bytes: options.bytes,
    surfaces: { receive, reset, disconnected: vi.fn(), place: vi.fn(), fuse },
    previewMesh,
    refreshProjection,
    packet: packets,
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
const recording = { ...scene, scanId: "scan" };
const snapshot = { scene, sensors: [], elements: [], events: [] } as unknown as Snapshot;

function serve(
  head: object,
  sensors: object[] = [],
  offer?: boolean | ((signal?: AbortSignal | null) => Promise<Response>),
) {
  const request = vi.fn((url: string, init?: RequestInit) => {
    const path = new URL(url, "http://x").pathname.replace("/api/v1/scenes/one", "");
    if (path.endsWith("/browser-camera")) {
      if (typeof offer === "function") return offer(init?.signal);
      return Promise.resolve(
        offer === undefined ? new Response(null, { status: 404 }) : Response.json({ test: offer }),
      );
    }
    if (path === "/token") return Promise.resolve(Response.json({ url: "wss://room", token: "t" }));
    if (path === "/snapshot") return Promise.resolve(Response.json(snapshot));
    if (path === "/lod") return Promise.resolve(new Response(null, { status: 404 }));
    if (path === "/lod/mesh/0") return Promise.resolve(new Response(new Uint8Array([17])));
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

test("draw wake uses only an empty room notice, with no HTTP request", async () => {
  const request = serve(scene);
  const status: string[] = [];
  const session = join(
    document.createElement("div"),
    snapshot,
    (_, __, value) => status.push(value),
    vi.fn(),
  );
  await vi.waitFor(() => expect(status).toContain("Online"));
  const before = request.mock.calls.length;
  session.wakeDraw();
  for (const open of [true, false]) {
    session.drawPresence(open);
    expect(publishData).toHaveBeenLastCalledWith(new TextEncoder().encode("{}"), {
      topic: open ? "draw-open" : "draw-close",
      reliable: true,
      destinationIdentities: undefined,
    });
  }
  expect(publishData).toHaveBeenCalledWith(new TextEncoder().encode("{}"), {
    topic: "draw-ready",
    reliable: true,
    destinationIdentities: undefined,
  });
  expect(request).toHaveBeenCalledTimes(before);
  session.dispose();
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

test("a manual scene pose retains the sensor lens and checks the calibration version", async () => {
  const request = serve(scene);
  const session = join(
    document.createElement("div"),
    snapshot,
    () => undefined,
    () => undefined,
  );
  const prior = {
    version: 4,
    intrinsics: [450, 450, 320, 180],
    resolution: [640, 360],
    distortion: [-0.1, 0, 0, 0, 0],
  };
  const pose = [1, 2, 3, 0, 0, 0, 1];
  await session.placeCamera(
    { id: "desk", calibration: prior } as unknown as Parameters<typeof session.placeCamera>[0],
    pose,
  );
  expect(request).toHaveBeenCalledWith(
    "/api/v1/scenes/one/sensors/desk/calibration?expectedVersion=4",
    expect.objectContaining({
      method: "PUT",
      body: JSON.stringify({
        pose,
        method: "manual",
        registration: "registered",
        quality: 0,
        intrinsics: prior.intrinsics,
        resolution: prior.resolution,
        distortion: prior.distortion,
      }),
    }),
  );
  session.dispose();
});

test("room routing admits only current phone pairs, clears on reconnect and isolates preview mesh", () => {
  serve(scene);
  const session = join(document.createElement("div"), snapshot, vi.fn(), vi.fn());
  try {
    const person = { identity: "preview:a", sid: "fresh" };
    remoteParticipants.set(person.identity, person);
    const data = listeners.get("DataReceived")!;
    const packet = new Uint8Array([1, 2, 3]);
    data(packet, person, null, "mesh");
    data(packet, { ...person, sid: "old" }, null, "depth");
    data(packet, { identity: "viewer:a", sid: "fresh" }, null, "surface.v1");
    expect(receive).not.toHaveBeenCalled();
    data(packet, person, null, "surface.v1");
    expect(receive).toHaveBeenCalledExactlyOnceWith("preview:a", "fresh", "surface.v1", packet);
    listeners.get("Reconnecting")?.();
    expect(reset).toHaveBeenCalledOnce();
  } finally {
    remoteParticipants.clear();
    session.dispose();
  }
});

test("only the connected sensor may supply bundled preview geometry", async () => {
  const { encode } = await import("@twin/live");
  serve(scene);
  const session = join(document.createElement("div"), snapshot, vi.fn(), vi.fn());
  try {
    const person = { identity: "sensor:a", sid: "fresh" };
    remoteParticipants.set(person.identity, person);
    const data = listeners.get("DataReceived")!;
    const face = encode({
      kind: "add",
      ms: 1,
      anchor: 1,
      color: 0,
      values: [0, 0, 0, 0, 1, 0, 1, 0, 0],
      indices: [0, 1, 2],
    });
    for (const source of [
      { ...person, sid: "old" },
      { ...person, identity: "worker:vision" },
    ]) {
      data(face, source, null, "mesh.preview.v1");
    }
    expect(previewMesh).not.toHaveBeenCalled();
    data(new Uint8Array([...face, ...face]), person, null, "mesh.preview.v1");
    expect(previewMesh).toHaveBeenCalledTimes(2);
  } finally {
    remoteParticipants.clear();
    session.dispose();
  }
});

test("the server's fused surface takes over from the phone's own batches", async () => {
  const { encode } = await import("@twin/live");
  const phone = { id: "p1", name: "iPhone", kind: "phone", simulated: false, calibration: null };
  serve(scene, [phone]);
  const names: number[] = [];
  const session = join(
    document.createElement("div"),
    snapshot,
    (_name, sensors) => names.push(sensors.length),
    vi.fn(),
  );
  await vi.waitFor(() => expect(names.at(-1)).toBe(1));
  vi.useFakeTimers();
  try {
    packets.mockClear();
    previewMesh.mockClear();
    const person = { identity: "sensor:p1", sid: "fresh" };
    remoteParticipants.set(person.identity, person);
    const data = listeners.get("DataReceived")!;
    const face = (anchor: number) =>
      encode({
        kind: "add",
        ms: 1,
        anchor,
        color: 0,
        values: [0, 0, 0, 0, 1, 0, 1, 0, 0],
        indices: [0, 1, 2],
      });
    const shape = (id: string, anchor: number) => {
      const name = new TextEncoder().encode(id);
      return new Uint8Array([name.length, ...name, ...face(anchor)]);
    };
    const seen = () =>
      packets.mock.calls.map((call): unknown[] => {
        const [id, p] = call as [string, { kind: string; anchor: number }];
        return [id, p.kind, p.anchor];
      });
    const block = 2 ** 31;
    data(face(7), person, null, "mesh");
    expect(seen()).toEqual([["p1", "add", 7]]);
    // From a worker only, for a phone of this place, and never with a phone's own number.
    data(shape("p1", block), person, null, "shape.v1");
    data(shape("other", block), { identity: "worker:buildup" }, null, "shape.v1");
    data(shape("p1", 7), { identity: "worker:buildup" }, null, "shape.v1");
    expect(seen()).toHaveLength(1);
    data(shape("p1", block), { identity: "worker:buildup" }, null, "shape.v1");
    expect(seen().slice(1)).toEqual([
      ["p1", "add", block],
      ["p1", "remove", 7],
    ]);
    expect(fuse).toHaveBeenLastCalledWith("p1", true);
    data(face(8), person, null, "mesh");
    data(face(9), person, null, "mesh.preview.v1");
    expect(seen()).toHaveLength(3);
    expect(previewMesh).not.toHaveBeenCalled();
    // The server's surface stopped coming: the phone's own is better than nothing.
    vi.setSystemTime(Date.now() + 21_000);
    data(face(8), person, null, "mesh");
    expect(seen()).toHaveLength(4);
    expect(fuse).toHaveBeenLastCalledWith("p1", false);
  } finally {
    vi.useRealTimers();
    remoteParticipants.clear();
    session.dispose();
  }
});

const browser = {
  id: "b",
  name: "Simulated",
  kind: "browser",
  simulated: true,
  calibration: {
    version: 1,
    method: "manual",
    createdAt: scene.createdAt,
    pose: [0, 0, 0, 0, 0, 0, 1],
  },
};

test("browser thumbnails replay independently of projection access and hide without a frame", async () => {
  serve(scene, [
    browser,
    { id: "t", name: "Simulated bridge", simulated: true, kind: "tapo", bridge: true },
  ]);
  let roster: Sensor[] = [];
  const session = join(
    document.createElement("div"),
    snapshot,
    (_, sensors) => {
      roster = sensors;
    },
    vi.fn(),
  );
  try {
    await vi.waitFor(() => expect(roster).toHaveLength(2));
    for (const sensor of roster) {
      const bridge = sensor.id === "t";
      expect.soft(sensor.replayable).toBe(!bridge);
      // Neither kind may claim a picture before one has arrived.
      const panel = renderToStaticMarkup(
        createElement(SensorPanel, {
          spots: false,
          expanded: true,
          enlarge: vi.fn(),
          dismiss: vi.fn(),
          sensor: { ...sensor, replayable: undefined },
          members: [sensor],
          cursor: Date.now(),
          session,
          editing: false,
          edit: vi.fn(),
          hidden: false,
          tint: "--phone-1",
        }),
      );
      expect.soft(panel).toMatch(/<article[^>]*hidden/);
      expect.soft(panel).not.toContain(bridge ? "Live only" : "Replay");
    }
  } finally {
    session.dispose();
  }
});

test("a hidden page stops reading the place, and catches up when it shows", async () => {
  vi.useFakeTimers();
  const request = serve(scene, [browser]);
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  const session = join(document.createElement("div"), snapshot, vi.fn(), vi.fn());
  try {
    await vi.advanceTimersByTimeAsync(0);
    const before = reads(request, "/sensors");
    await vi.advanceTimersByTimeAsync(10_000);
    expect(reads(request, "/sensors")).toBe(before);
    hidden.mockReturnValue(false);
    await vi.advanceTimersByTimeAsync(2000);
    expect(reads(request, "/sensors")).toBe(before + 1);
  } finally {
    session.dispose();
    hidden.mockRestore();
    vi.useRealTimers();
  }
});

test.each([
  ["at rest", {}, 5],
  ["recording", { scanId: "scan" }, 15],
  ["just stopped", { scanId: "scan", stoppedAt: "2026-12-29T12:00:00Z" }, 15],
  ["stopped yesterday", { scanId: "scan", stoppedAt: "2026-12-28T12:00:00Z" }, 5],
])("a place %s is read as often as it needs", async (_, state, times) => {
  vi.useFakeTimers({ now: Date.parse("2026-12-29T12:01:00Z") });
  const now = { ...scene, ...state };
  const request = serve(now, [browser]);
  const start = { ...snapshot, scene: now };
  const session = join(document.createElement("div"), start, vi.fn(), vi.fn());
  try {
    await vi.advanceTimersByTimeAsync(0);
    const before = reads(request, "/sensors");
    await vi.advanceTimersByTimeAsync(30_000);
    expect(reads(request, "/sensors") - before).toBe(times);
  } finally {
    session.dispose();
    vi.useRealTimers();
  }
});

test("browser access is checked once per minute across roster polls, including denials and errors", async () => {
  vi.useFakeTimers();
  const offer = vi
    .fn<() => Promise<Response>>()
    .mockResolvedValueOnce(Response.json({ test: false }))
    .mockResolvedValueOnce(new Response(null, { status: 404 }))
    .mockRejectedValueOnce(new Error("offline"));
  const request = serve(recording, [browser], offer);
  const session = join(
    document.createElement("div"),
    { ...snapshot, scene: recording },
    vi.fn(),
    vi.fn(),
  );
  try {
    await vi.advanceTimersByTimeAsync(0);
    const source = (session.view as unknown as Context).cameraSource!;
    const person = { identity: "sensor:b", sid: "first" };
    listeners.get("TrackSubscribed")?.({ kind: "video", getRTCStatsReport: vi.fn() }, null, person);
    const data = new TextEncoder().encode(
      JSON.stringify({ fixed: true, level: "Watch", simulated: true }),
    );
    listeners.get("DataReceived")?.(data, person, null, "budget");
    expect(source("b")).toBeDefined();
    await vi.advanceTimersByTimeAsync(59_999);
    expect(reads(request, "/sensors")).toBe(30);
    expect(offer).toHaveBeenCalledOnce();
    expect(source("b")).toBeDefined();
    await vi.advanceTimersByTimeAsync(1);
    expect(offer).toHaveBeenCalledTimes(2);
    expect(source("b")).toBeUndefined();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(offer).toHaveBeenCalledTimes(3);
    expect(source("b")).toBeUndefined();
  } finally {
    session.dispose();
    vi.useRealTimers();
  }
});

test("browser membership changes supersede pending checks, and closing cancels the last one", async () => {
  vi.useFakeTimers();
  const sensors = [browser, { ...browser, id: "c" }];
  const signals: (AbortSignal | null | undefined)[] = [];
  serve(recording, sensors, (signal) => {
    signals.push(signal);
    return new Promise<Response>((_, reject) => {
      signal?.addEventListener("abort", () => reject(new Error("cancelled")), { once: true });
    });
  });
  const session = join(
    document.createElement("div"),
    { ...snapshot, scene: recording },
    vi.fn(),
    vi.fn(),
  );
  try {
    await vi.advanceTimersByTimeAsync(0);
    sensors.reverse();
    await vi.advanceTimersByTimeAsync(2000);
    expect(signals).toHaveLength(1);
    sensors.pop();
    await vi.advanceTimersByTimeAsync(2000);
    expect(signals).toHaveLength(2);
    expect(signals[0]?.aborted).toBe(true);
    expect(signals[1]?.aborted).toBe(false);
  } finally {
    session.dispose();
    vi.useRealTimers();
  }
  expect(signals[1]?.aborted).toBe(true);
});

test.each([undefined, true, false])(
  "browser projection follows the place offer (%s) and requires a stationary publisher",
  async (offer) => {
    const reads = serve(scene, [browser], offer);
    const session = join(document.createElement("div"), snapshot, vi.fn(), vi.fn());
    try {
      await vi.waitFor(() =>
        expect(reads).toHaveBeenCalledWith(
          expect.stringMatching(/\/places\/one\/browser-camera$/),
          expect.anything(),
        ),
      );
      const source = (session.view as unknown as Context).cameraSource!;
      const person = { identity: "sensor:b", sid: "first" };
      const subscribe = () => listeners.get("TrackSubscribed")?.({ kind: "video" }, null, person);
      refreshProjection.mockClear();
      subscribe();
      expect(refreshProjection).toHaveBeenCalledOnce();
      expect(source("b")).toBeUndefined();
      const data = new TextEncoder().encode(
        JSON.stringify({ fixed: true, level: "Watch", simulated: true }),
      );
      listeners.get("DataReceived")?.(data, person, null, "budget");
      expect(!!source("b")).toBe(offer !== undefined);
      listeners.get("ParticipantDisconnected")?.(person);
      subscribe();
      expect(source("b")).toBeUndefined();
    } finally {
      session.dispose();
    }
  },
);

test("only an empty worker settlement reaches the job poll", () => {
  serve(scene);
  const session = join(document.createElement("div"), snapshot, vi.fn(), vi.fn());
  try {
    const data = listeners.get("DataReceived")!;
    const settled = vi.spyOn(session.drawPoll, "settled");
    const send = (identity: string, payload: string, topic = "draw-settled") =>
      data(new TextEncoder().encode(payload), { identity }, null, topic);
    send("viewer:x", "{}");
    send("sensor:x", "{}");
    send("worker:x", '{"job":"other"}');
    send("worker:x", "bad");
    send("worker:x", "{}", "draw-ready");
    expect(settled).not.toHaveBeenCalled();
    send("worker:x", "{}");
    expect(settled).toHaveBeenCalledOnce();
  } finally {
    session.dispose();
  }
});

test.each(["before", "after"])(
  "a manifest arriving %s mount shares one coarse read across both views",
  async (when) => {
    const request = serve(scene);
    const mesh = [1, 0].map((level) => ({
      level,
      triangles: 1,
      path: "/lod/mesh/" + String(level),
    }));
    request.mockResolvedValueOnce(Response.json({ version: 7, mesh }));
    prefetchLod("one", new AbortController().signal);
    if (when === "before") await vi.waitFor(() => expect(reads(request, "/lod/mesh/0")).toBe(1));
    expect(reads(request, "/lod/mesh/1")).toBe(0);
    const session = join(
      document.createElement("div"),
      snapshot,
      () => undefined,
      () => undefined,
    );
    const context = session.view as unknown as Context;
    await context.lod;
    expect(reads(request, "/lod/mesh/1")).toBe(0);
    const read = () => context.bytes!("/lod/mesh/0", new AbortController().signal);
    const [shape, photo] = await Promise.all([read(), read()]);
    expect(new Uint8Array(shape)[0]).toBe(17);
    expect(photo).toBe(shape);
    expect(reads(request, "/lod/mesh/0")).toBe(1);
    session.dispose();
  },
);

test("a disabled place ignores a cached flight and makes exactly the original room requests", async () => {
  const phone = { id: "p", name: "iPhone", kind: "phone", simulated: true, calibration: null };
  const drone = { ...phone, id: "d", name: "Neo 2", kind: "drone" };
  async function open(cached: boolean) {
    const sensors = cached ? [phone, drone] : [phone];
    const request = serve(scene, sensors);
    const initial = {
      ...snapshot,
      sensors,
      elements: cached ? [{ class: "keyframe", id: "kf:d:d1", drone: { sequence: 1 } }] : [],
    } as Snapshot;
    let rows: Sensor[] = [];
    const session = join(
      document.createElement("div"),
      initial,
      (_, next) => {
        rows = next;
      },
      vi.fn(),
    );
    try {
      await vi.waitFor(() => expect(reads(request, "/sensors")).toBe(1));
      return {
        names: rows.map((s) => s.name),
        elements: session.state.store.getState().elements,
        paths: request.mock.calls.map(([url]) => url).sort(),
      };
    } finally {
      session.dispose();
    }
  }
  const baseline = await open(false);
  expect(baseline.names).toEqual(["iPhone"]);
  expect(baseline.paths.join(",")).not.toMatch(/drone|mission|previews/);
  expect(await open(true)).toEqual(baseline);
});

test("cached timeline frames cannot reintroduce a disabled drone", async () => {
  const request = serve(scene);
  const session = join(document.createElement("div"), snapshot, vi.fn(), vi.fn());
  try {
    await vi.waitFor(() => expect(reads(request, "/sensors")).toBe(1));
    const at = Date.parse(scene.createdAt);
    request.mockResolvedValueOnce(
      Response.json({
        start: null,
        end: scene.createdAt,
        elements: [{ id: "kf:d:d1", drone: { sequence: 1 } }],
        sensors: [{ id: "d", kind: "drone", registeredAt: scene.createdAt, calibrations: [] }],
      }),
    );
    const { snapshot: review } = await session.instant(at, new AbortController().signal);
    expect(review.elements).toEqual([]);
    expect(review.sensors).toEqual([]);
  } finally {
    session.dispose();
  }
});
