import { afterEach, expect, test, vi } from "vitest";
import {
  forgetPrefetched,
  openSnapshot,
  PREFETCH_FRESH_MS,
  prefetchLod,
  prefetchPlace,
  takeLod,
  warmSplats,
} from "./prefetch";
import type { Snapshot } from "./store";

const loaded = vi.hoisted(() => ({ spark: 0 }));
vi.mock("./RoomView", () => ({ default: () => null }));
vi.mock("../view/liveSpark", () => {
  loaded.spark++;
  return {};
});

const scene = { id: "one", name: "Studio", createdAt: "2026-12-19T13:00:00Z", version: 3 };
const snapshot = { scene, sensors: [], elements: [], events: [] } as unknown as Snapshot;
function serve() {
  const request = vi.fn((_url: string) => Promise.resolve(Response.json(snapshot)));
  vi.stubGlobal("fetch", request);
  return request;
}
/** Snapshot reads only: intent also reads the place's manifest. */
const reads = (request: ReturnType<typeof serve>) =>
  request.mock.calls.filter(([url]) => url.endsWith("/snapshot"));
afterEach(() => {
  forgetPrefetched();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("a place read on intent opens without a second snapshot request", async () => {
  const request = serve();
  prefetchPlace("one");
  prefetchPlace("one");
  expect(await openSnapshot("one", new AbortController().signal)).toEqual(snapshot);
  expect(reads(request).map(([url]) => url)).toEqual(["/api/v1/scenes/one/snapshot"]);
  // Used once: the next open reads the head again.
  await openSnapshot("one", new AbortController().signal);
  expect(reads(request)).toHaveLength(2);
});

test("an old or failed early read is replaced by a fresh one", async () => {
  vi.useFakeTimers();
  const request = serve();
  prefetchPlace("one");
  vi.advanceTimersByTime(PREFETCH_FRESH_MS + 1);
  await openSnapshot("one", new AbortController().signal);
  expect(reads(request)).toHaveLength(2);

  vi.advanceTimersByTime(PREFETCH_FRESH_MS + 1);
  let failed = false;
  request.mockImplementation((url) => {
    if (url.endsWith("/snapshot") && !failed) {
      failed = true;
      return Promise.reject(new TypeError("offline"));
    }
    return Promise.resolve(Response.json(snapshot));
  });
  prefetchPlace("one");
  expect(await openSnapshot("one", new AbortController().signal)).toEqual(snapshot);
  expect(reads(request)).toHaveLength(4);
});

test("an aborted open does not fall back to another request", async () => {
  const request = serve();
  prefetchPlace("one");
  const controller = new AbortController();
  controller.abort();
  await expect(openSnapshot("one", controller.signal)).rejects.toThrow();
  expect(reads(request)).toHaveLength(1);
});

test("Spark loads early only for a place with splat tiles", async () => {
  warmSplats(snapshot);
  await vi.dynamicImportSettled();
  expect(loaded.spark).toBe(0);
  const element = { id: "t", layer: "photo", class: "spz" };
  warmSplats({ ...snapshot, elements: [element] } as unknown as Snapshot);
  await vi.dynamicImportSettled();
  expect(loaded.spark).toBe(1);
});

test("the coarse-first manifest is read once on intent and handed over once", async () => {
  const manifest = { version: 3, mesh: [{ level: 0, triangles: 10, path: "/lod/0" }] };
  const request = vi.fn((url: string) =>
    Promise.resolve(Response.json(url.endsWith("/lod") ? manifest : snapshot)),
  );
  vi.stubGlobal("fetch", request);
  prefetchPlace("one");
  prefetchLod("one");
  const lods = () => request.mock.calls.filter(([url]) => url.endsWith("/lod")).length;
  expect(lods()).toBe(1);
  expect(await takeLod("one")?.promise).toEqual(manifest);
  expect(request.mock.calls.some(([url]) => url.endsWith("/lod/0"))).toBe(false);
  expect(takeLod("one")).toBeUndefined();
});

test("leaving before the view mounts cancels a coarse read and drops its handoff", async () => {
  const controller = new AbortController();
  const manifest = { version: 3, mesh: [{ level: 0, triangles: 10, path: "/lod/0" }] };
  let coarse: AbortSignal | null | undefined;
  const request = vi.fn((url: string, options: RequestInit) => {
    if (url.endsWith("/lod/0")) coarse = options.signal;
    return Promise.resolve(Response.json(manifest));
  });
  vi.stubGlobal("fetch", request);
  prefetchLod("one");
  prefetchLod("one", controller.signal);
  await vi.waitFor(() => expect(coarse?.aborted).toBe(false));
  expect(request).toHaveBeenCalledTimes(2);
  controller.abort();
  expect(coarse?.aborted).toBe(true);
  expect(takeLod("one")).toBeUndefined();
});
