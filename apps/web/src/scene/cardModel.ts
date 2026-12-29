import { read, sceneBase, sceneHeaders } from "./api";
import { isManifest } from "./lod";
import { modelPrefix, type Element, type Snapshot } from "./store";

export type SurfaceSource =
  { kind: "agent" | "scan"; rows: Element[] } | { kind: "mesh"; path: string };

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
  version: number,
  signal: AbortSignal,
  draw: (source: SurfaceSource) => Promise<Blob | null>,
) {
  const base = sceneBase(id);
  const snapshot = await read<Snapshot>(base + "/snapshot", signal);
  if (snapshot.scene.id !== id || snapshot.scene.version !== version) return null;
  const active = snapshot.elements.filter((e) => !e.supersededAt);
  const candidates = [
    { kind: "agent", rows: active.filter(committed) },
    { kind: "scan", rows: active.filter((e) => e.layer === "real" && e.class === "mesh-lod") },
  ] satisfies SurfaceSource[];
  for (const source of candidates) {
    if (!source.rows.length) continue;
    signal.throwIfAborted();
    const picture = await draw(source).catch(() => null);
    if (picture?.size) return picture;
  }
  signal.throwIfAborted();
  const manifest = await read<unknown>(base + "/lod", signal);
  if (!isManifest(manifest) || manifest.version !== version) return null;
  const level = manifest.mesh.toSorted((a, b) => a.level - b.level)[0];
  return level ? draw({ kind: "mesh", path: level.path }) : null;
}

/** Termination stops any pending downloads and drops textures on cancellation. */
async function offscreen(job: CardJob, signal: AbortSignal) {
  const worker = new Worker(new URL("./card.worker.ts", import.meta.url), { type: "module" });
  try {
    return await new Promise<Blob | null | "page">((resolve) => {
      const stop = () => resolve(null);
      signal.addEventListener("abort", stop, { once: true });
      worker.onerror = worker.onmessageerror = () => resolve("page");
      worker.onmessage = (event: MessageEvent<Blob | null | "page">) => {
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

export async function renderCard(id: string, version: number, turn: boolean, signal: AbortSignal) {
  // An unresponsive endpoint must not hold up every later card.
  const deadline = AbortSignal.any([signal, AbortSignal.timeout(30000)]);
  return cardModel(id, version, deadline, async (source) => {
    deadline.throwIfAborted();
    const job = { source, base: sceneBase(id), headers: sceneHeaders(), turn };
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
