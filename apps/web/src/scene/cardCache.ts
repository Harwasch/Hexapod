import type { CardImage } from "./cardModel";
import { forgetPlaces, remembered } from "./remembered";

const STORE = "place-cards.v1";
const address = (id: string) => "/place-cards/" + encodeURIComponent(id);
const requests = new Map<string, AbortController>();

/** A revision owns its downloads and draw. The displayed picture can outlive them. */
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
  version: number,
  turn: boolean,
  render?: () => Promise<(CardImage & { version: number }) | null>,
): Promise<CardImage | null> {
  const url = address(id);
  // 4: pictures drawn before could be white on an iPhone.
  const format = turn ? "turn-4" : "still-4";
  const hit = await stored(async () => {
    if (signal.aborted) return;
    const cache = await caches.open(STORE);
    const response = await cache.match(url);
    if (response?.headers.get("x-format") !== format) return;
    // A snapshot may already be ahead of the poll. During recording use any
    // previous picture for this place, without starting another draw.
    if (render && Number(response.headers.get("x-version")) < version) return;
    return { blob: await response.blob(), weak: response.headers.get("x-weak") === "1" };
  });
  if (signal.aborted) return null;
  if (hit?.blob.size) return hit;
  if (!render) return null;
  const job = drawing
    .then(async () => {
      if (signal.aborted) return null;
      const result = await render();
      if (!result?.blob.size || signal.aborted) return null;
      const { blob, weak } = result;
      await stored(async () => {
        if (signal.aborted) return;
        const cache = await caches.open(STORE);
        const headers = {
          "x-format": format,
          "x-version": String(result.version),
          "x-weak": weak ? "1" : "0",
          "Content-Type": blob.type,
        };
        if (!signal.aborted) await cache.put(url, new Response(blob, { headers }));
      });
      return signal.aborted ? null : result;
    })
    .catch(() => null);
  drawing = job.then(() => undefined);
  return job;
}
