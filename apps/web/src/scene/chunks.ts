/** Reads one mesh chunk's bytes. Rejects when the chunk is gone. */
export type ChunkReader = (version: number, signal: AbortSignal) => Promise<ArrayBuffer>;

/** Chunks per request: the server's limit (scenes.py CHUNKS_MAX). */
export const BUNDLE = 128;
/** Requests in flight at once. */
const REQUESTS = 3;

/** Split a `/chunks` answer: u32 version, u32 length (little endian), then the bytes. */
export function unbundle(data: ArrayBuffer) {
  const view = new DataView(data);
  const out = new Map<number, ArrayBuffer>();
  let at = 0;
  while (at + 8 <= data.byteLength) {
    const end = at + 8 + view.getUint32(at + 4, true);
    if (end > data.byteLength) break;
    out.set(view.getUint32(at, true), data.slice(at + 8, end));
    at = end;
  }
  return out;
}

/**
 * Collects the chunks asked for in one turn into one request. A surface is hundreds of small
 * pieces, and a round trip each is what made it appear piece by piece. `single` reads what a
 * bundle left out, and everything where the server has no bundles.
 */
export function bundled(
  bundle: (versions: number[]) => Promise<ArrayBuffer | null>,
  single: ChunkReader,
): ChunkReader {
  interface Ask {
    version: number;
    signal: AbortSignal;
    resolve: (data: ArrayBuffer | Promise<ArrayBuffer>) => void;
    reject: (error: unknown) => void;
  }
  let queue: Ask[] = [];
  let running = 0;
  let scheduled = false;
  let supported = true;
  const alone = (ask: Ask) => ask.resolve(single(ask.version, ask.signal));
  async function send(asks: Ask[]) {
    running++;
    try {
      const data = await bundle(asks.map((ask) => ask.version));
      if (!data) supported = false;
      const found = data ? unbundle(data) : new Map<number, ArrayBuffer>();
      for (const ask of asks) {
        const bytes = found.get(ask.version);
        if (bytes) ask.resolve(bytes);
        else alone(ask);
      }
    } catch (error) {
      for (const ask of asks) ask.reject(error);
    } finally {
      running--;
      pump();
    }
  }
  function pump() {
    queue = queue.filter((ask) => !ask.signal.aborted);
    if (!supported) return queue.splice(0).forEach(alone);
    while (queue.length && running < REQUESTS) void send(queue.splice(0, BUNDLE));
  }
  return (version, signal) =>
    new Promise((resolve, reject) => {
      queue.push({ version, signal, resolve, reject });
      signal.addEventListener("abort", () => reject(signal.reason as Error), { once: true });
      if (scheduled) return;
      scheduled = true;
      queueMicrotask(() => {
        scheduled = false;
        pump();
      });
    });
}
