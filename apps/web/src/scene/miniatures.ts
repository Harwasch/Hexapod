import { useEffect, useSyncExternalStore } from "react";
import { remembered } from "./remembered";
import { has3D } from "./webgl";

/**
 * A place's miniature: its scan as a small cut-open model, drawn here from the coarse level
 * and kept as a picture. Drawn once per change to a place, one at a time, after the page has
 * settled. A place with no surface yet has none, and shows its photo.
 */
const STORE = "miniatures.v1";
const address = (id: string) => "/miniatures/" + encodeURIComponent(id);

async function saved(id: string) {
  try {
    const hit = await (await caches.open(STORE)).match(address(id));
    return hit && { version: hit.headers.get("x-version") ?? "", blob: await hit.blob() };
  } catch {
    // No Cache storage (private browsing, plain http): draw it again.
    return undefined;
  }
}
async function save(id: string, version: string, blob: Blob) {
  try {
    const headers = { "x-version": version, "Content-Type": blob.type };
    await (await caches.open(STORE)).put(address(id), new Response(blob, { headers }));
  } catch {
    // Kept for this tab only.
  }
}

/** Signing out leaves no picture of anyone's rooms on this device. */
export async function forgetMiniatures() {
  remembered.miniatures.forEach(({ url }) => url && URL.revokeObjectURL(url));
  remembered.miniatures.clear();
  await globalThis.caches?.delete(STORE).catch(() => false);
}

const watchers = new Set<() => void>();
function subscribe(change: () => void) {
  watchers.add(change);
  return () => {
    watchers.delete(change);
  };
}
function remember(id: string, version: string, blob: Blob | null) {
  const old = remembered.miniatures.get(id);
  const url = blob ? URL.createObjectURL(blob) : null;
  remembered.miniatures.set(id, { version, url });
  // The old picture may still be on screen until the new one has decoded.
  const stale = old?.url;
  if (stale) setTimeout(() => URL.revokeObjectURL(stale), 5000);
  watchers.forEach((change) => change());
}

let queue: Promise<unknown> = Promise.resolve();

/** The picture's object URL, null when the place has none, undefined until known. */
export function useMiniature(id: string) {
  return useSyncExternalStore(subscribe, () => remembered.miniatures.get(id)?.url);
}

/**
 * Draw the place's picture unless it is `empty` or this version of it is already here. A place
 * being scanned changes every second: any picture of it will do until the scan stops.
 */
export function useDrawMiniature(id: string, updated: string, live: boolean, empty: boolean) {
  const version = live ? "live" : updated;
  useEffect(() => {
    if (empty) return;
    const known = remembered.miniatures.get(id);
    if (known?.version === version || (live && known?.url)) return;
    const request = new AbortController();
    const { signal } = request;
    async function draw() {
      const old = await saved(id);
      if (signal.aborted) return;
      if (old) remember(id, old.version, old.blob);
      if (old && (live || old.version === version)) return;
      const next = queue.then(async () => {
        if (signal.aborted) return;
        const { drawMiniature } = await import("./miniature");
        const blob = has3D() ? await drawMiniature(id, signal) : null;
        if (signal.aborted || (!blob && old)) return;
        if (blob) void save(id, version, blob);
        remember(id, version, blob);
      });
      queue = next.catch(() => undefined);
      await next;
    }
    void draw().catch(() => {
      // Keep an older picture; without one, the photo stands in until the next visit.
      if (!signal.aborted && !remembered.miniatures.has(id)) remember(id, "", null);
    });
    return () => request.abort();
  }, [id, version, live, empty]);
}
