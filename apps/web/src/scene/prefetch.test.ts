import { afterEach, expect, test, vi } from "vitest";
import {
  forgetPrefetched,
  openSnapshot,
  PREFETCH_FRESH_MS,
  prefetchPlace,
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
  expect(request).toHaveBeenCalledOnce();
  expect(request.mock.calls[0]![0]).toBe("/api/v1/scenes/one/snapshot");
  // Used once: the next open reads the head again.
  await openSnapshot("one", new AbortController().signal);
  expect(request).toHaveBeenCalledTimes(2);
});

test("an old or failed early read is replaced by a fresh one", async () => {
  vi.useFakeTimers();
  const request = serve();
  prefetchPlace("one");
  vi.advanceTimersByTime(PREFETCH_FRESH_MS + 1);
  await openSnapshot("one", new AbortController().signal);
  expect(request).toHaveBeenCalledTimes(2);

  request.mockRejectedValueOnce(new TypeError("offline"));
  prefetchPlace("one");
  expect(await openSnapshot("one", new AbortController().signal)).toEqual(snapshot);
  expect(request).toHaveBeenCalledTimes(4);
});

test("an aborted open does not fall back to another request", async () => {
  const request = serve();
  prefetchPlace("one");
  const controller = new AbortController();
  controller.abort();
  await expect(openSnapshot("one", controller.signal)).rejects.toThrow();
  expect(request).toHaveBeenCalledOnce();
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
