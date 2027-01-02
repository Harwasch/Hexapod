import { placeHeaders, read, sceneBase, sceneHeaders } from "./api";
import { isManifest } from "./lod";
import { liveCamera, publisher, shownScenes } from "./placeScenes/shown";
import { modelPrefix, type Element, type Snapshot } from "./store";

export type SurfaceSource =
  | { kind: "agent" | "scan"; rows: Element[] }
  | {
      kind: "mesh";
      path: string;
      photos: Pick<Element, "id" | "pose" | "version">[];
      max?: number | null;
    };

export interface CardImage {
  blob: Blob;
  weak?: boolean;
}

export interface CardJob {
  source: SurfaceSource;
  base: string;
  headers: Record<string, string>;
  turn: boolean;
}

const stages = new Set(["agent/shell", "agent/big", "agent/small", "agent/movers"]);

/** Match the reviewed publication in layers/agent, including saved hides. */
function committed(e: Element) {
  return (
    e.id.startsWith(modelPrefix) &&
    e.id.length > modelPrefix.length &&
    stages.has(e.layer) &&
    (e.provenance === "inferred" || e.provenance === "edited") &&
    !!e.parts?.length &&
    !e.hidden
  );
}

/** Check the inexpensive metadata before loading three.js. A broken publication can
 * still have a good textured scan, and an older scan can have just a mesh bundle. */
export async function cardModel(
  id: string,
  signal: AbortSignal,
  draw: (source: SurfaceSource) => Promise<CardImage | null>,
) {
  const base = sceneBase(id);
  const snapshot = await read<Snapshot>(base + "/snapshot", signal);
  if (snapshot.scene.id !== id) return null;
  const { version } = snapshot.scene;
  const current = snapshot.elements.filter((e) => !e.supersededAt);
  // One room on the card: a scan that has not been lined up is not drawn over the others.
  const { hidden } = shownScenes(snapshot.scans ?? [], current, null, liveCamera(snapshot));
  const active = current.filter((e) => !hidden.has(publisher(e.id) ?? ""));
  const candidates = [
    { kind: "agent", rows: active.filter(committed) },
    { kind: "scan", rows: active.filter((e) => e.layer === "real" && e.class === "mesh-lod") },
  ] satisfies SurfaceSource[];
  for (const source of candidates) {
    if (!source.rows.length) continue;
    signal.throwIfAborted();
    const picture = await draw(source).catch(() => null);
    if (picture?.blob.size) return { ...picture, version };
  }
  signal.throwIfAborted();
  // The bundle is the whole place, hidden scenes included.
  if (hidden.size) return null;
  const manifest = await read<unknown>(base + "/lod", signal);
  if (!isManifest(manifest) || manifest.version !== version) return null;
  const level = manifest.mesh.toSorted((a, b) => a.level - b.level)[0];
  if (!level) return null;
  const photos = active
    .filter((e) => e.layer === "photo" && e.class === "keyframe")
    .map(({ id, pose, version }) => ({ id, pose, version }));
  const picture = await draw({ kind: "mesh", path: level.path, photos, max: manifest.photoMax });
  return picture ? { ...picture, version } : null;
}

/** Termination stops any pending downloads and drops textures on cancellation. */
async function offscreen(job: CardJob, signal: AbortSignal) {
  const worker = new Worker(new URL("./card.worker.ts", import.meta.url), { type: "module" });
  try {
    return await new Promise<CardImage | null | "page">((resolve) => {
      const stop = () => resolve(null);
      signal.addEventListener("abort", stop, { once: true });
      worker.onerror = worker.onmessageerror = () => resolve("page");
      worker.onmessage = (event: MessageEvent<CardImage | null | "page">) => {
        signal.removeEventListener("abort", stop);
        resolve(event.data);
      };
      worker.postMessage(job);
    });
  } finally {
    worker.terminate();
  }
}

let useWorker = typeof OffscreenCanvas !== "undefined" && typeof Worker !== "undefined";

export async function renderCard(id: string, turn: boolean, signal: AbortSignal) {
  // An unresponsive endpoint must not hold up every later card.
  const deadline = AbortSignal.any([signal, AbortSignal.timeout(30000)]);
  return cardModel(id, deadline, async (source) => {
    deadline.throwIfAborted();
    const job = {
      source,
      base: sceneBase(id),
      headers: import.meta.env.VITE_ORGANIZATIONS === "true" ? placeHeaders(id) : sceneHeaders(),
      turn,
    };
    if (useWorker) {
      const result = await offscreen(job, deadline).catch(() => "page" as const);
      if (result !== "page") return result;
      useWorker = false;
    }
    const { draw, frameCanvas } = await import("./cardRender");
    deadline.throwIfAborted();
    return draw(job, frameCanvas(turn), deadline);
  });
}
