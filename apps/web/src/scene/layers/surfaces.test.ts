import { afterEach, expect, test, vi } from "vitest";
import { type Mesh, MeshBasicMaterial, Vector3 } from "three";
import { encode } from "@twin/live";
import { roomSurfaces } from "./surfaces";

const depth = (ms: number) =>
  encode({ kind: "depth", width: 80, height: 60, ms, indices: Array<number>(4800).fill(2000) });
const photo = (ms: number, x = 1) =>
  new TextEncoder().encode(
    JSON.stringify({ ms, pose: [x, 0, 0, 0, 0, 0, 1], k: [1, 1, 0.5, 0.5], jpeg: "/9j/2Q==" }),
  );
const image = () => ({ width: 320, height: 240, close: vi.fn() });
afterEach(() => vi.unstubAllGlobals());

test("only exact pairs from the same sensor and connection triangulate, in either order", async () => {
  const decode = vi.fn().mockResolvedValue(image());
  vi.stubGlobal("createImageBitmap", decode);
  const layer = roomSurfaces(vi.fn());
  const send = layer.receive;
  await send("sensor:a", "one", "depth", depth(1));
  await send("sensor:b", "two", "still", photo(1));
  await send("sensor:a", "one", "surface.v1", photo(2));
  await send("viewer:a", "one", "depth", depth(1));
  await send("viewer:a", "one", "surface.v1", photo(1));
  expect(decode).not.toHaveBeenCalled();
  await send("sensor:b", "two", "depth", depth(1));
  await send("sensor:a", "one", "still", photo(1));
  await send("sensor:a", "one", "depth", depth(2));
  await send("sensor:a", "one", "surface.v1", photo(2));
  expect(decode).toHaveBeenCalledTimes(3);
  const mesh = layer.group.children[0]?.children[0] as Mesh;
  expect(mesh.material).toBeInstanceOf(MeshBasicMaterial);
  expect(mesh.geometry.index?.count).toBe(79 * 59 * 6);
  expect(mesh.geometry.getAttribute("position").getZ(0)).toBe(-2);
  expect(mesh.position.x).toBe(1);
  layer.reset();
  expect(layer.group.children).toHaveLength(0);
});

test("a pending group stays outside the place, moves once, and expires on a correction", async () => {
  const bitmap = image();
  vi.stubGlobal("createImageBitmap", () => Promise.resolve(bitmap));
  const layer = roomSurfaces(vi.fn());
  await layer.receive("preview:a", "one", "depth", depth(2));
  await layer.receive("preview:a", "one", "surface.v1", photo(2));
  expect(layer.group.children).toHaveLength(0);
  const local = layer.holding();
  expect(local?.children).toHaveLength(1);
  const scan = { sensorId: "a", id: "scan", result: "confirmed", pose: [3, 0, 0, 0, 0, 0, 1] };
  layer.place([{ ...scan, result: "pending" }]);
  expect(layer.group.children).toHaveLength(0);
  layer.place([scan]);
  expect(layer.group.children[0]).toBe(local);
  expect(local?.children[0]?.getWorldPosition(new Vector3()).x).toBe(4);
  layer.place([{ ...scan, pose: [5, 0, 0, 0, 0, 0, 1] }]);
  expect(layer.group.children).toHaveLength(0);
  expect(bitmap.close).toHaveBeenCalledOnce();
});

test("rejoining invalidates unmatched halves and in-flight decodes, and one view is kept once", async () => {
  const layer = roomSurfaces(vi.fn());
  const bitmap = image();
  let finish!: () => void;
  const decode = vi
    .fn()
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = () => resolve(bitmap);
        }),
    )
    .mockImplementation(() => Promise.resolve(image()));
  vi.stubGlobal("createImageBitmap", decode);
  await layer.receive("preview:a", "old", "depth", depth(1));
  const decoding = layer.receive("preview:a", "old", "surface.v1", photo(1));
  await layer.receive("preview:a", "old", "depth", depth(2));
  await layer.receive("preview:a", "new", "surface.v1", photo(2));
  finish();
  await decoding;
  expect(bitmap.close).toHaveBeenCalledOnce();
  expect(layer.holding()).toBeUndefined();
  for (let i = 3; i < 23; i++) {
    await layer.receive("sensor:a", "new", "depth", depth(i));
    await layer.receive("sensor:a", "new", "surface.v1", photo(i));
  }
  expect(layer.group.children[0]?.children).toHaveLength(1);
  layer.reset();
});

test("a stopped or removed pending visit cannot leave a local inset behind", async () => {
  const pose = [0, 0, 0, 0, 0, 0, 1];
  const scan = { id: "visit", sensorId: "a", result: "pending", pose };
  for (const after of [[], [{ ...scan, stoppedAt: "2026-12-26T23:00:00Z" }]]) {
    const layer = roomSurfaces(vi.fn());
    vi.stubGlobal("createImageBitmap", () => Promise.resolve(image()));
    layer.place([scan]);
    await layer.receive("preview:a", "one", "depth", depth(1));
    await layer.receive("preview:a", "one", "surface.v1", photo(1));
    expect(layer.holding()).toBeDefined();
    layer.place(after);
    expect(layer.holding()).toBeUndefined();
  }
});

const walk = async (
  layer: ReturnType<typeof roomSurfaces>,
  from: number,
  to: number,
  sid = "one",
) => {
  for (let i = from; i < to; i++) {
    await layer.receive("sensor:a", sid, "depth", depth(i));
    await layer.receive("sensor:a", sid, "surface.v1", photo(i, i));
  }
};
const visit = { sensorId: "a", id: "scan", result: "confirmed", pose: [0, 0, 0, 0, 0, 0, 1] };

test("a live scan keeps every place it showed, through Stop and a dropped connection", async () => {
  vi.stubGlobal("createImageBitmap", () => Promise.resolve(image()));
  const layer = roomSurfaces(vi.fn());
  const count = () => layer.group.children.reduce((n, g) => n + g.children.length, 0);
  layer.place([visit]);
  await walk(layer, 1, 41);
  layer.place([visit]);
  expect(count()).toBe(40);
  layer.leave("a");
  await walk(layer, 41, 51, "two");
  layer.place([visit]);
  expect(count()).toBe(50);
  layer.place([{ ...visit, stoppedAt: "2026-12-27T16:28:46Z" }]);
  layer.leave("a");
  expect(count()).toBe(50);
  // Deleting the scan takes its picture away.
  layer.place([]);
  expect(count()).toBe(0);
});

test("the surfaces held are bounded", async () => {
  vi.stubGlobal("createImageBitmap", () => Promise.resolve(image()));
  const layer = roomSurfaces(vi.fn());
  await walk(layer, 1, 156);
  expect(layer.group.children[0]?.children).toHaveLength(150);
}, 20_000);

test("a surface leaves once saved data shows its view, and only that one", async () => {
  vi.stubGlobal("createImageBitmap", () => Promise.resolve(image()));
  const layer = roomSurfaces(vi.fn(), undefined, () => 7);
  layer.place([visit]);
  await walk(layer, 1, 2);
  await layer.receive("sensor:a", "one", "depth", depth(20));
  await layer.receive("sensor:a", "one", "surface.v1", photo(20, 20));
  const shown = vi.fn(([a]: readonly Vector3[]) => a!.x < 10);
  for (let i = 0; i < 4; i++) layer.settle(shown);
  expect(shown).toHaveBeenCalledWith(expect.anything(), "a", 7);
  const left = layer.group.children[0]?.children;
  expect(left).toHaveLength(1);
  expect(left?.[0]?.position.x).toBe(20);
});

test("while the server fuses a phone's surface, only its pictures are used", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("createImageBitmap", () => Promise.resolve(image()));
  const looks = vi.fn();
  const layer = roomSurfaces(vi.fn(), undefined, undefined, looks);
  layer.place([{ sensorId: "a", id: "scan", result: "confirmed", pose: [0, 0, 0, 0, 0, 0, 1] }]);
  const count = () => layer.group.children.flatMap((c) => c.children).length;
  await walk(layer, 1, 2);
  const before = count();
  expect(before).toBeGreaterThan(0);
  const looked = looks.mock.calls.length;
  layer.fuse("a", true);
  await walk(layer, 10, 14);
  expect(count()).toBe(before);
  expect(looks.mock.calls.length).toBeGreaterThan(looked);
  // The rough surface from before goes once the fused one had its time to come.
  vi.advanceTimersByTime(3000);
  expect(count()).toBe(0);
  layer.fuse("a", false);
  await walk(layer, 20, 21);
  expect(count()).toBeGreaterThan(0);
  layer.reset();
  vi.useRealTimers();
});
