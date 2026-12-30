import { read, sceneBase, sceneHeaders } from "./api";
import { isManifest, LOD_FALLBACK_MS } from "./lod";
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
interface LodRead {
  at: number;
  promise: Promise<unknown>;
  coarse?: { path: string; data: Promise<ArrayBuffer | null> };
}
const lods = new Map<string, LodRead>();

function manifest(id: string): LodRead {
  const hit = lods.get(id);
  if (hit && Date.now() - hit.at < PREFETCH_FRESH_MS) return hit;
  const promise = fetch(sceneBase(id) + "/lod", { cache: "no-store", headers: sceneHeaders() })
    .then((response) => (response.ok ? (response.json() as Promise<unknown>) : null))
    .catch(() => null);
  const entry = { at: Date.now(), promise };
  lods.set(id, entry);
  return entry;
}

/** A hover reads the manifest only. Once the place opens, use the time spent
 * loading the viewer and creating its GL context to fetch the first level. */
export function prefetchLod(id: string, opening?: AbortSignal) {
  const entry = manifest(id);
  if (!opening) return;
  opening.addEventListener(
    "abort",
    () => {
      if (lods.get(id) === entry) lods.delete(id);
    },
    { once: true },
  );
  // takeLod may already have handed this entry to the viewer. The opening
  // signal owns the read even after the entry has left the map.
  const signal = AbortSignal.any([opening, AbortSignal.timeout(LOD_FALLBACK_MS)]);
  void entry.promise.then((value) => {
    if (signal.aborted || entry.coarse || !isManifest(value)) return;
    const first = [...value.mesh].sort((a, b) => a.level - b.level)[0];
    if (!first) return;
    const data = fetch(sceneBase(id) + first.path, { signal, headers: sceneHeaders() })
      .then((response) => (response.ok ? response.arrayBuffer() : null))
      .catch(() => null);
    entry.coarse = { path: first.path, data };
  });
}

/** Hand off the manifest and any pending read exactly once. */
export function takeLod(id: string) {
  const hit = lods.get(id);
  lods.delete(id);
  return hit && Date.now() - hit.at < PREFETCH_FRESH_MS ? hit : undefined;
}

/** Start loading a place the person is about to open: its code and its snapshot. */
export function prefetchPlace(id: string) {
  void loadRoomView().catch(() => undefined);
  prefetchLod(id);
  const hit = early.get(id);
  if (hit && Date.now() - hit.at < PREFETCH_FRESH_MS) return;
  const promise = read<Snapshot>(sceneBase(id) + "/snapshot", new AbortController().signal);
  promise.catch(() => undefined);
  early.set(id, { at: Date.now(), promise });
}

/** The place's snapshot: the prefetched one while fresh, else a new read. Used once. */
export async function openSnapshot(id: string, signal: AbortSignal): Promise<Snapshot> {
  const hit = early.get(id);
  early.delete(id);
  if (hit && Date.now() - hit.at < PREFETCH_FRESH_MS) {
    try {
      const data = await hit.promise;
      signal.throwIfAborted();
      return data;
    } catch (error) {
      if (signal.aborted) throw error;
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
