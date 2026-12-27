import { expect, test, vi } from "vitest";
import { BUNDLE, bundled, unbundle } from "./chunks";

const bytes = (text: string) => new TextEncoder().encode(text);
function answer(chunks: [number, string][]) {
  const parts = chunks.flatMap(([version, text]) => {
    const head = new DataView(new ArrayBuffer(8));
    head.setUint32(0, version, true);
    head.setUint32(4, bytes(text).length, true);
    return [new Uint8Array(head.buffer), bytes(text)];
  });
  const out = new Uint8Array(parts.reduce((sum, p) => sum + p.length, 0));
  let at = 0;
  for (const part of parts) {
    out.set(part, at);
    at += part.length;
  }
  return out.buffer;
}
const text = (data: ArrayBuffer) => new TextDecoder().decode(data);
const signal = () => new AbortController().signal;

test("a cut-off answer keeps its whole chunks", () => {
  const data = answer([
    [1, "one"],
    [2, "three"],
  ]);
  expect([...unbundle(data.slice(0, -1)).keys()]).toEqual([1]);
});

test("chunks asked for together share requests, and a missing one is read alone", async () => {
  const bundle = vi.fn((versions: number[]) =>
    Promise.resolve(answer(versions.filter((v) => v !== 7).map((v) => [v, "v" + String(v)]))),
  );
  const single = vi.fn(() => Promise.resolve(bytes("alone").buffer));
  const read = bundled(bundle, single);
  const all = await Promise.all(
    Array.from({ length: BUNDLE + 10 }, (_, v) => read(v, signal()).then(text)),
  );
  expect(all[3]).toBe("v3");
  expect(all[BUNDLE + 9]).toBe("v" + String(BUNDLE + 9));
  expect(all[7]).toBe("alone");
  expect(bundle).toHaveBeenCalledTimes(2);
  expect(single).toHaveBeenCalledTimes(1);
});

test("a server without bundles is asked once, then chunk by chunk", async () => {
  const bundle = vi.fn(() => Promise.resolve(null));
  const read = bundled(bundle, (v) => Promise.resolve(bytes("s" + String(v)).buffer));
  expect(text(await read(1, signal()))).toBe("s1");
  expect(text(await read(2, signal()))).toBe("s2");
  expect(bundle).toHaveBeenCalledTimes(1);
});

test("a failed request rejects its chunks and the next one still goes out", async () => {
  const bundle = vi
    .fn<() => Promise<ArrayBuffer>>()
    .mockRejectedValueOnce(Error("offline"))
    .mockResolvedValue(answer([[1, "back"]]));
  const read = bundled(bundle, () => Promise.reject(Error("single")));
  await expect(read(1, signal())).rejects.toThrow("offline");
  expect(text(await read(1, signal()))).toBe("back");
});
