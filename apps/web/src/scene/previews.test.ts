import { expect, test, vi } from "vitest";
import { previewCache } from "./previews";

function deferred() {
  let resolve!: (b: ArrayBuffer) => void;
  const promise = new Promise<ArrayBuffer>((r) => (resolve = r));
  return { promise, resolve };
}

test("Photo and Mesh share one read per revision and size", async () => {
  const fetcher = vi.fn(() => Promise.resolve(new ArrayBuffer(4)));
  const get = previewCache(fetcher);
  const a = new AbortController().signal;
  await Promise.all([get(1, a), get(1, a), get(1, a, 256)]);
  await get(1, a);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

test("a read is cancelled only when every reader gives up", async () => {
  const pending = deferred();
  let inner: AbortSignal | undefined;
  const get = previewCache((_, signal) => {
    inner = signal;
    return pending.promise;
  });
  const one = new AbortController();
  const two = new AbortController();
  const first = get(7, one.signal);
  const second = get(7, two.signal);
  one.abort();
  await expect(first).rejects.toThrow();
  expect(inner?.aborted).toBe(false);
  pending.resolve(new ArrayBuffer(2));
  await expect(second).resolves.toHaveProperty("byteLength", 2);
});

test("failures are retried and the byte budget evicts old revisions", async () => {
  let fail = true;
  const fetcher = vi.fn(() =>
    fail ? Promise.reject(Error("x")) : Promise.resolve(new ArrayBuffer(8)),
  );
  const get = previewCache(fetcher, 10);
  const s = new AbortController().signal;
  await expect(get(1, s)).rejects.toThrow();
  fail = false;
  await get(1, s);
  await get(2, s);
  await get(1, s);
  expect(fetcher).toHaveBeenCalledTimes(4);
});
