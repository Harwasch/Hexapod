import { forgetPlaces, remembered } from "./remembered";

const STORE = "place-cards.v1";
const address = (id: string) => "/place-cards/" + encodeURIComponent(id);
const requests = new Map<string, AbortController>();

/** A card owns its photo request, drawing and object URL until replaced or unmounted. */
export function cardRequest(id: string) {
  requests.get(id)?.abort();
  const controller = new AbortController();
  requests.set(id, controller);
  controller.signal.addEventListener("abort", () => requests.delete(id), { once: true });
  return { id, signal: controller.signal, abort: () => controller.abort() };
}

// Storage operations cannot be aborted. Order invalidations after any write already
// in progress, without making sign-out wait for a download or a render.
let storage: Promise<unknown> = Promise.resolve();
function stored<T>(operation: () => Promise<T>) {
  const result = storage.then(operation).catch(() => undefined);
  storage = result.then(() => undefined);
  return result;
}

export function removeCard(id: string) {
  requests.get(id)?.abort();
  for (const [key, url] of remembered.covers) {
    if (!key.startsWith(id + ":")) continue;
    URL.revokeObjectURL(url);
    remembered.covers.delete(key);
  }
  remembered.simulated.delete(id);
  return discardPicture(id);
}

export function discardPicture(id: string) {
  return stored(async () => (await caches.open(STORE)).delete(address(id)));
}

export async function forgetCards() {
  for (const request of requests.values()) request.abort();
  forgetPlaces();
  await stored(() => caches.delete(STORE));
}

let drawing: Promise<unknown> = Promise.resolve();

/** A hit never waits behind another place's draw. Cache Storage is optional. */
export async function drawOnce(
  { id, signal }: ReturnType<typeof cardRequest>,
  version: string,
  render: () => Promise<Blob | null>,
): Promise<Blob | null> {
  const url = address(id);
  const hit = await stored(async () => {
    if (signal.aborted) return;
    const cache = await caches.open(STORE);
    const response = await cache.match(url);
    if (response?.headers.get("x-version") === version) return response.blob();
    if (response) await cache.delete(url);
  });
  if (signal.aborted) return null;
  if (hit?.size) return hit;
  const job = drawing
    .then(async () => {
      if (signal.aborted) return null;
      const blob = await render();
      if (!blob?.size || signal.aborted) return null;
      await stored(async () => {
        if (signal.aborted) return;
        const cache = await caches.open(STORE);
        const headers = { "x-version": version, "Content-Type": blob.type };
        if (!signal.aborted) await cache.put(url, new Response(blob, { headers }));
      });
      return signal.aborted ? null : blob;
    })
    .catch(() => null);
  drawing = job.then(() => undefined);
  return job;
}
