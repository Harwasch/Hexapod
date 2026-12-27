/** Fetches immutable preview bytes. `max` asks for a downscaled photo (longest edge, px). */
export type Fetcher = (version: number, signal: AbortSignal, max?: number) => Promise<ArrayBuffer>;

interface Entry {
  promise: Promise<ArrayBuffer>;
  controller: AbortController;
  waiters: number;
  bytes: number;
  settled: boolean;
}

function aborted(signal: AbortSignal) {
  return signal.reason instanceof Error ? signal.reason : new DOMException("Aborted", "AbortError");
}

/**
 * Preview revisions are immutable, and Photo and Mesh both read keyframes.
 * Share one request per revision and size. A request is cancelled only once
 * every reader has given up on it. Settled bytes stay under a memory budget.
 */
export function previewCache(fetcher: Fetcher, budget = 96 * 1024 * 1024): Fetcher {
  const entries = new Map<string, Entry>();
  let held = 0;
  function trim() {
    for (const [key, entry] of entries) {
      if (held <= budget) break;
      if (!entry.settled || entry.waiters) continue;
      entries.delete(key);
      held -= entry.bytes;
    }
  }
  return (version, signal, max) => {
    if (signal.aborted) return Promise.reject(aborted(signal));
    const key = String(version) + (max ? "@" + String(max) : "");
    let entry = entries.get(key);
    if (entry) {
      // Refresh recency.
      entries.delete(key);
      entries.set(key, entry);
    } else {
      const controller = new AbortController();
      const created: Entry = {
        controller,
        waiters: 0,
        bytes: 0,
        settled: false,
        promise: fetcher(version, controller.signal, max),
      };
      created.promise.then(
        (data) => {
          created.settled = true;
          created.bytes = data.byteLength;
          held += data.byteLength;
          trim();
        },
        () => {
          // Retry failures on the next read.
          if (entries.get(key) === created) entries.delete(key);
        },
      );
      entries.set(key, created);
      entry = created;
    }
    const shared = entry;
    shared.waiters++;
    return new Promise<ArrayBuffer>((resolve, reject) => {
      let done = false;
      const leave = () => {
        if (done) return;
        done = true;
        shared.waiters--;
        signal.removeEventListener("abort", cancel);
      };
      function cancel() {
        leave();
        if (!shared.waiters && !shared.settled) {
          shared.controller.abort();
          if (entries.get(key) === shared) entries.delete(key);
        }
        reject(aborted(signal));
      }
      signal.addEventListener("abort", cancel, { once: true });
      shared.promise.then(
        (data) => {
          if (done) return;
          leave();
          resolve(data);
        },
        (error: unknown) => {
          if (done) return;
          leave();
          reject(error instanceof Error ? error : Error("Preview unavailable"));
        },
      );
    });
  };
}
