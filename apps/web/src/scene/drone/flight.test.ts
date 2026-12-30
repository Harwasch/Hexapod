import type { WebGLRenderer } from "three";
import { describe, expect, it } from "vitest";
import { blend, connected, Flight, sample, valid, type Frame } from "./flight";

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
  layer.frame(epoch);
  expect(layer.group.visible).toBe(false);
  surface.visible = false;
  layer.frame(Infinity);
  expect(layer.group.visible).toBe(false);
  layer.dispose();
});
