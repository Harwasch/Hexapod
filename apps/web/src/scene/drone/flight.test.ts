import { Decision } from "./decision";
import type { Vector3 as Point, WebGLRenderer } from "three";
import type { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { describe, expect, it, vi } from "vitest";
import { ahead, blend, connected, Flight, left, sample, valid, way, type Frame } from "./flight";

const epoch = Date.UTC(2026, 11, 30);
function row(n: number): Frame {
  return {
    id: "kf:sim:d" + String(n),
    version: n,
    deviceMs: n * 1000,
    createdAt: new Date(epoch + n * 1000).toISOString(),
    supersededAt: null,
    pose: [n, 1, 0, 0, 0, 0, 1],
    bounds: [0, 0, 0, 1, 1, 1],
    evidenceRefs: ["sim"],
    layer: "photo",
    class: "keyframe",
    provenance: "observed",
    drone: {
      flight: "flying",
      tracking: "locked",
      sequence: n,
      leg: 0,
      batteryPercent: 57,
      capturedMs: epoch + n * 1000,
      bodyFromCamera: [0, 0, 0.1, 0, 0, 0, 1],
      intrinsics: [0.72, 1.28, 0.5, 0.5],
      digest: "",
    },
  };
}
const log = (...frames: Frame[]) => ({
  frames,
  now: new Date(epoch + 2000).toISOString(),
  stopped: false,
});
describe("flight log", () => {
  it("never extrapolates, even after a late reply or a sign flip", () => {
    const a = row(1),
      b = row(2);
    b.pose[6] = -1;
    const start = sample(a),
      end = sample(b);
    if (!start || !end) throw Error("Missing pose");
    expect(connected(a, b)).toBe(true);
    expect(blend(start, end, 0.5).body.position.toArray()).toEqual([1.5, 1, 0.1]);
    expect(blend(start, end, 0.5).camera.rotation.w).toBe(1);
    expect(blend(start, end, NaN).body.position.x).toBe(1);
    expect(blend(start, end, 99).body.position.x).toBe(2);
    expect(start.body.position.x).toBe(1);
    expect(connected(a, row(3))).toBe(false);
    b.drone.leg++;
    expect(connected(a, b)).toBe(false);
    b.drone.tracking = "lost";
    expect(sample(b)).toBeUndefined();
  });
  it("follows measured positions and bridges only what they cover", () => {
    const a = row(1),
      b = row(4);
    // Relative to b's camera at x = 4: a bend through z = -1 that two pictures alone would cut.
    const bend = (ms: number, x: number, z: number) => ({
      deviceMs: ms,
      bodyFromCamera: [x - 4, 0, z, 0, 0, 0, 1],
    });
    expect(connected(a, b)).toBe(false);
    b.drone.path = [1500, 2000, 2500, 3000, 3500].map((ms) => bend(ms, ms / 1000, -1));
    expect(valid(b, "sim")).toBe(true);
    expect(connected(a, b)).toBe(true);
    const points = way(a, b);
    expect(points.map((p) => p.ms)).toEqual([1500, 2000, 2500, 3000, 3500, 4000]);
    expect(points[1]?.body.position.toArray()).toEqual([2, 1, -1]);
    // The camera stays mounted where it is on the body.
    expect(points[1]?.camera.position.z).toBeCloseTo(-1.1);
    b.drone.path = [bend(1500, 1.5, 0), bend(3500, 3.5, 0)];
    expect(connected(a, b)).toBe(false);
    b.drone.path = [bend(3500, 3.5, 0), bend(1500, 1.5, 0)];
    expect(valid(b, "sim")).toBe(false);
  });
  it("shows the way ahead and the time only from a sound flight", () => {
    const a = row(1);
    expect([ahead(a), left(a)]).toEqual([[], undefined]);
    a.drone.ahead = [
      [1, 0, 0],
      [1, 0, -2],
    ];
    a.drone.secondsLeft = 250;
    expect(valid(a, "sim")).toBe(true);
    expect(ahead(a).map((p) => p.toArray())).toEqual([
      [2, 1, 0],
      [2, 1, -2],
    ]);
    expect(left(a)).toBe("4 min left");
    a.drone.secondsLeft = 59;
    expect(left(a)).toBe("<1 min left");
    a.drone.flight = "landing";
    expect([ahead(a), left(a)]).toEqual([[], undefined]);
    a.drone.flight = "flying";
    a.drone.ahead = [[1, NaN, 0]];
    expect(valid(a, "sim")).toBe(false);
  });
  it("requires touchdown after flight on the same battery leg", () => {
    const flight = new Flight("sim");
    const landing = row(1);
    landing.drone.flight = "landing";
    flight.accept(log(landing), 0, 0);
    expect(flight.landed).toBe(false);
    const pad = row(2);
    pad.drone.flight = "grounded";
    flight.accept(log(pad), 0, 0);
    expect(flight.landed).toBe(true);
    const next = row(3);
    next.drone.leg++;
    next.drone.flight = "grounded";
    flight.accept(log(next), 1, 1);
    expect(flight.landed).toBe(false);
  });
  it("ages from capture including transit and ignores repeats and reordering", () => {
    const stream = new Flight("sim");
    expect(stream.signal(0)).toBe("waiting");
    expect(stream.accept(log(row(2), row(1)), 0, 500)).toHaveLength(1);
    expect(stream.signal(2999)).toBe("live");
    expect(stream.accept(log(row(2)), 3000, 4000)).toEqual([]);
    expect(stream.signal(4000)).toBe("stale");
    expect(stream.signal(8000)).toBe("lost");
    stream.accept({ ...log(), stopped: true }, 8000, 8500);
    expect(stream.signal(9000)).toBe("ended");
  });
  it("restores the trail on reload without renewing a cached position", () => {
    const flight = new Flight("sim");
    flight.accept(log(row(2)), 0, 500, [row(3), row(2), row(1)]);
    expect(flight.frames.map((row) => row.version)).toEqual([1, 2]);
    expect(flight.signal(3000)).toBe("stale");
  });
  it("rejects hostile transforms, optics, times and unrelated sensors", () => {
    const broken = row(1);
    broken.pose[0] = NaN;
    const lens = row(1);
    lens.drone.intrinsics = [0, 1, 0.5, 0.5];
    const future = row(99);
    expect(valid(row(1), "other")).toBe(false);
    expect(new Flight("sim").accept(log(broken, lens, future), 0, 1)).toEqual([]);
  });
});

it("loads measured drone depth beside a persisted phone mesh", async () => {
  const { PerspectiveCamera } = await import("three");
  const { memory } = await import("../store");
  const { grey, meshWith } = await import("../layers/mesh");
  const state = memory();
  state.store.setState({
    elements: [
      { ...row(1), layer: "mesh", class: "chunk", id: "mesh:phone:1", drone: null },
      { ...row(2), id: "kf:phone:2", drone: null },
      row(3),
    ],
  });
  const requested: number[] = [];
  const layer = meshWith(
    {
      camera: new PerspectiveCamera(),
      renderer: {} as WebGLRenderer,
      state,
      preview(version) {
        requested.push(version);
        return new Promise<ArrayBuffer>(() => undefined);
      },
      invalidate: () => undefined,
      read: () => Promise.reject(Error("Unexpected request")),
    },
    grey({}),
  );
  layer.frame(Infinity);
  expect(requested.sort()).toEqual([1, 3]);
  await layer.dispose?.();
});

it("keeps the airframe separate from the gimbal and retires the cone on tracking loss", async () => {
  const { Group, PerspectiveCamera, Vector3 } = await import("three");
  const { marker } = await import("./marker");
  const { memory } = await import("../store");
  const flight = new Flight("sim");
  const surface = new Group();
  const renderer = { domElement: document.createElement("canvas") } as WebGLRenderer;
  const layer = marker(
    {
      camera: new PerspectiveCamera(),
      renderer,
      state: memory(),
      invalidate: () => undefined,
      read: () => Promise.reject(Error("Unexpected request")),
      preview: () => Promise.reject(Error("Unexpected request")),
    },
    () => [surface],
    flight,
  );
  const [path, cone, body] = layer.group.children;
  const at = row(2);
  at.drone.bodyFromCamera = [0, 0, 0.1, 0, 1, 0, 0];
  const now = performance.now();
  flight.accept(log(row(1), at), now, now);
  layer.frame(Infinity);
  expect(path?.visible).toBe(true);
  expect(body?.position.toArray()).toEqual([2, 1, 0.1]);
  expect(body?.getWorldDirection(new Vector3()).z).toBe(-1);
  expect(cone?.getWorldDirection(new Vector3()).z).toBe(1);
  expect(cone?.visible).toBe(true);
  const loss = row(3);
  loss.class = "telemetry";
  loss.drone.tracking = "lost";
  loss.drone.bodyFromCamera = null;
  loss.drone.intrinsics = null;
  flight.accept(log(loss), now, now);
  layer.frame(Infinity);
  expect(cone?.visible).toBe(false);
  expect(body?.position.toArray()).toEqual([2, 1, 0.1]);
  const pad = row(4);
  pad.drone.flight = "grounded";
  pad.pose[1] = 0.05;
  flight.accept({ ...log(pad), now: pad.createdAt }, now, now);
  layer.frame(Infinity);
  expect(body?.position.toArray()).toEqual([4, 0.05, 0.1]);
  expect(path?.visible).toBe(false);
  expect(cone?.visible).toBe(false);
  expect(body?.getObjectByName("pad")?.visible).toBe(true);
  const blind = row(5);
  blind.drone = {
    ...loss.drone,
    sequence: 5,
    capturedMs: blind.drone.capturedMs,
    flight: "grounded",
  };
  blind.class = "telemetry";
  flight.accept({ ...log(blind), now: blind.createdAt }, now, now);
  layer.frame(Infinity);
  expect(body?.visible).toBe(false);
  layer.frame(epoch);
  expect(layer.group.visible).toBe(false);
  surface.visible = false;
  layer.frame(Infinity);
  expect(layer.group.visible).toBe(false);
  layer.dispose();
});

describe("owner answer", () => {
  function prompt() {
    const f = new Flight("sim");
    f.accept(log(row(2)), 0, 0);
    const q = new Decision("q", "exact");
    expect(q.observe(0, epoch, epoch + 5000)).toBe(true);
    return { q, f };
  }
  it("charges transport time, ignores reordered reads and never revives expiry", () => {
    const { q, f } = prompt();
    expect(q.observe(1000, epoch - 1000, epoch + 50_000)).toBe(false);
    q.observe(2250, epoch + 1500, epoch + 5000);
    expect(q.view(2250, f, true).seconds).toBe(3);
    expect(q.view(5000, f, true).status).toBe("Expired");
    expect(q.take(5000, f, true)).toBe(false);
  });
  it("locks synchronously, and no late answer can replace a receipt", () => {
    const { q, f } = prompt();
    expect(q.take(1000, f, true)).toBe(true);
    expect(q.take(1000, f, true)).toBe(false);
    q.settle("notNow", true, 1100);
    q.settle("scan", false, 1200);
    expect(q.view(1200, f, true).receipt).toMatchObject({ choice: "notNow", phoneDecided: true });
    expect(q.view(5600, f, true).hidden).toBe(true);
    expect(q.take(1200, f, true)).toBe(false);
  });
  it("sends nothing on disconnect, untrusted telemetry, landing or timeout", () => {
    const { q, f } = prompt();
    expect(q.take(0, f, false)).toBe(false);
    expect(q.take(3001, f, true)).toBe(false);
    f.frames[0]!.drone.flight = "landing";
    expect(q.take(1, f, true)).toBe(false);
    f.frames[0]!.drone.flight = "flying";
    f.frames[0]!.drone.tracking = "weak";
    expect(q.take(2, f, true)).toBe(false);
    expect(q.observe(5, NaN, Infinity)).toBe(false);
    f.frames[0]!.drone.tracking = "locked";
    expect(q.take(10, f, true)).toBe(true);
    q.failed();
    expect(q.take(15, f, true)).toBe(false);
    q.observe(20, epoch + 20, epoch + 5000);
    expect(q.take(25, f, true)).toBe(true);
  });
});

it("moves along the measured way without jumping, and the trail ends at the drone", async () => {
  const { Group, PerspectiveCamera, Vector3 } = await import("three");
  const { marker } = await import("./marker");
  const { memory } = await import("../store");
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  const clock = vi.spyOn(performance, "now").mockReturnValue(0);
  const flight = new Flight("sim");
  const surface = new Group();
  const renderer = { domElement: document.createElement("canvas") } as WebGLRenderer;
  const layer = marker(
    {
      camera: new PerspectiveCamera(),
      renderer,
      state: memory(),
      invalidate: () => undefined,
      read: () => Promise.reject(Error("Unexpected request")),
      preview: () => Promise.reject(Error("Unexpected request")),
    },
    () => [surface],
    flight,
  );
  const [path, , body] = layer.group.children;
  const line = path?.children[0] as LineSegments2;
  const next = layer.group.children[3];
  const dashes = next?.children[0] as LineSegments2;
  // A steady metre a second that turns back and forth, two pictures arriving a little unevenly.
  const arrivals = [0, 1000, 2150, 2950];
  const seen: Point[] = [];
  for (let now = 0; now < 4100; now += 50) {
    clock.mockReturnValue(now);
    const n = arrivals.indexOf(now) + 1;
    if (n) {
      const next = row(n);
      if (n < 4) next.drone.ahead = [[1, 0, -1]];
      if (n > 1)
        next.drone.path = [200, 400, 600, 800].map((ms) => ({
          deviceMs: (n - 1) * 1000 + ms,
          bodyFromCamera: [
            ms / 1000 - 1,
            0,
            0.1 - (ms === 400 || ms === 600 ? 0.3 : 0),
            0,
            0,
            0,
            1,
          ],
        }));
      flight.accept({ ...log(next), now: next.createdAt }, now, now);
    }
    layer.frame(Infinity);
    if (!body) throw Error("Missing drone");
    seen.push(body.position.clone());
    if (now >= 1000) {
      const ends = line.geometry.getAttribute("instanceEnd");
      const tip = new Vector3().fromBufferAttribute(
        ends,
        Math.max(0, line.geometry.instanceCount - 1),
      );
      if (body.position.x > 1) expect(tip.distanceTo(body.position)).toBeLessThan(1e-5);
      // The way ahead starts at the drone too, and goes when the phone no longer says one.
      expect(next?.visible).toBe(now < 2950);
      if (next?.visible) {
        const start = dashes.geometry.getAttribute("instanceEnd");
        const at = new Vector3().fromBufferAttribute(start, start.count - 1);
        expect(at.distanceTo(body.position)).toBeLessThan(1e-5);
      }
    }
  }
  const steps = seen.slice(1).map((p, i) => p.distanceTo(seen[i] ?? p));
  // 5 cm is the true step. Uneven arrival may hurry it, never throw it forward.
  expect(Math.max(...steps)).toBeLessThan(0.14);
  expect(Math.min(...seen.map((p) => p.z))).toBeCloseTo(-0.2);
  expect(seen.at(-1)?.x).toBeCloseTo(4, 1);
  layer.dispose();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
