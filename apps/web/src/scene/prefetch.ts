import { selected } from "../account/selection";
import { opening, placeHeaders, read, sceneBase, SceneError, sceneHeaders } from "./api";
import type { Snapshot } from "./store";

/**
 * Opening a place used to be a waterfall: the snapshot, then the place view's code (three.js,
 * LiveKit, the layers), then Spark once the first splat tile arrived. Each step now starts as
 * soon as it is known to be needed, so they overlap instead of queueing.
 */

/** The place view's code. One request, however many callers. */
export const loadRoomView = () => import("./RoomView");

/** Spark, when the place has splat tiles to draw (the Real view, on by default). */
export function warmSplats(snapshot: Snapshot) {
  if (snapshot.elements.some((e) => e.layer === "photo" && e.class === "spz"))
    void import("../view/liveSpark").catch(() => undefined);
}

/**
 * How long a snapshot read on intent (a hover, a press) stands in for the one the place view
 * would read on open. The view re-reads the head once its room connects, so a slightly older
 * one only draws sooner.
 */
export const PREFETCH_FRESH_MS = 10_000;

const early = new Map<string, { at: number; promise: Promise<Snapshot> }>();
const lods = new Map<string, { at: number; promise: Promise<unknown> }>();

/**
 * Start reading the place's coarse-first manifest (`/lod`). The mesh waits for it before
 * its first draw, so it is read beside the snapshot rather than once the view has mounted.
 * Resolves to the parsed body, or null when there is none.
 */
export function prefetchLod(id: string) {
  const hit = lods.get(id);
  if (hit && Date.now() - hit.at < PREFETCH_FRESH_MS) return;
  const promise = fetch(sceneBase(id) + "/lod", {
    cache: "no-store",
    headers: import.meta.env.VITE_ORGANIZATIONS === "true" ? placeHeaders(id) : sceneHeaders(),
  })
    .then((response) => (response.ok ? (response.json() as Promise<unknown>) : null))
    .catch(() => null);
  lods.set(id, { at: Date.now(), promise });
}

/** The manifest read early for this place, while fresh, or undefined. Used once. */
export function takeLod(id: string) {
  const hit = lods.get(id);
  lods.delete(id);
  return hit && Date.now() - hit.at < PREFETCH_FRESH_MS ? hit.promise : undefined;
}

/** Start loading a place the person is about to open: its code and its snapshot. */
export function prefetchPlace(id: string) {
  void loadRoomView().catch(() => undefined);
  if (import.meta.env.VITE_ORGANIZATIONS !== "true" || !selected()) prefetchLod(id);
  const hit = early.get(id);
  if (hit && Date.now() - hit.at < PREFETCH_FRESH_MS) return;
  const promise = read<Snapshot>(sceneBase(id) + "/snapshot", new AbortController().signal);
  if (import.meta.env.VITE_ORGANIZATIONS === "true" && selected())
    void promise.then(
      () => {
        if (early.get(id)?.promise === promise) prefetchLod(id);
      },
      () => undefined,
    );
  else promise.catch(() => undefined);
  early.set(id, { at: Date.now(), promise });
}

/** The place's snapshot: the prefetched one while fresh, else a new read. Used once. */
export async function openSnapshot(id: string, signal: AbortSignal): Promise<Snapshot> {
  const hit = early.get(id);
  if (import.meta.env.VITE_ORGANIZATIONS === "true") opening(id);
  early.delete(id);
  if (hit && Date.now() - hit.at < PREFETCH_FRESH_MS) {
    try {
      const data = await hit.promise;
      signal.throwIfAborted();
      if (import.meta.env.VITE_ORGANIZATIONS === "true" && selected()) prefetchLod(id);
      return data;
    } catch (error) {
      if (signal.aborted) throw error;
      if (
        import.meta.env.VITE_ORGANIZATIONS === "true" &&
        selected() &&
        error instanceof SceneError &&
        error.status === 404
      )
        throw error;
      // A failed early read says nothing about now: ask again.
    }
  }
  return read<Snapshot>(sceneBase(id) + "/snapshot", signal);
}

/** Test hook: forget prefetched snapshots. */
export function forgetPrefetched() {
  early.clear();
  lods.clear();
}
