import { Blob as NodeBlob } from "node:buffer";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { signOut } from "./account";
import { cardRequest, drawOnce, removeCard } from "./cardCache";
import { remembered } from "./remembered";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => (resolve = done));
  return { promise, resolve };
}

const entries = new Map<string, Response>();
const drop = vi.fn(() => Promise.resolve(entries.clear()));
const put = vi.fn((url: string, res: Response) => {
  entries.set(url, res);
  return Promise.resolve();
});
beforeEach(() => {
  vi.stubGlobal("Blob", NodeBlob);
  vi.stubGlobal("caches", {
    delete: drop,
    open: () =>
      Promise.resolve({
        match: (url: string) => Promise.resolve(entries.get(url)?.clone()),
        delete: (url: string) => Promise.resolve(entries.delete(url)),
        put,
      }),
  });
});
afterEach(async () => {
  await signOut();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const draw = vi.fn(() =>
  Promise.resolve({ blob: new Blob(["model"], { type: "image/webp" }), version: 1 }),
);

test("a remount reuses the picture, but a new revision replaces it", async () => {
  for (const version of [1, 1, 2]) {
    const request = cardRequest("studio");
    const blob = await drawOnce(request, version, false, async () => ({
      ...(await draw()),
      version,
    }));
    expect(blob?.blob.size).toBe(5);
    request.abort();
  }
  expect(draw).toHaveBeenCalledTimes(2);
  expect(entries.size).toBe(1);
  await removeCard("studio");
  expect(entries.size).toBe(0);
});

test.each(["delete", "update", "sign out"])(
  "%s cancels even a draw that finishes late",
  async (action) => {
    const started = deferred<undefined>();
    const late = deferred<Blob>();
    const first = cardRequest("studio");
    const job = drawOnce(first, 1, false, () => {
      started.resolve(undefined);
      return late.promise.then((blob) => ({ blob, version: 1 }));
    });
    await started.promise;
    if (action === "delete") await removeCard("studio");
    if (action === "sign out") await signOut();
    const next = action === "update" ? drawOnce(cardRequest("studio"), 2, false, draw) : null;
    expect(first.signal.aborted).toBe(true);
    late.resolve(new Blob(["old"]));
    expect(await job).toBeNull();
    await next;
    expect(put).toHaveBeenCalledTimes(next ? 1 : 0);
  },
);

test("sign out clears list and pictures after any in-flight storage write", async () => {
  const writing = deferred<undefined>();
  const finish = deferred<undefined>();
  put.mockImplementationOnce(async (key, res) => {
    writing.resolve(undefined);
    await finish.promise;
    entries.set(key, res);
  });
  remembered.scenes = [{ id: "private" }];
  const job = drawOnce(cardRequest("private"), 1, false, draw);
  await writing.promise;
  const leaving = signOut();
  finish.resolve(undefined);
  await leaving;
  expect(await job).toBeNull();
  expect(drop).toHaveBeenCalled();
  expect(entries.size).toBe(0);
  expect(remembered.scenes).toBeUndefined();
});

test("uncached draws are serial and storage is optional", async () => {
  vi.stubGlobal("caches", undefined);
  const started = deferred<undefined>();
  const late = deferred<Blob>();
  const first = drawOnce(cardRequest("a"), 1, false, () => {
    started.resolve(undefined);
    return late.promise.then((blob) => ({ blob, version: 1 }));
  });
  await started.promise;
  const second = drawOnce(cardRequest("b"), 1, false, draw);
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(draw).not.toHaveBeenCalled();
  late.resolve(new Blob(["a"]));
  expect(await first).toBeTruthy();
  expect(await second).toBeTruthy();
});

test("stores the snapshot version even when the list trails it, and reads without drawing while live", async () => {
  const render = vi.fn(() => Promise.resolve({ blob: new Blob(["scan"]), version: 9, weak: true }));
  for (const version of [7, 9])
    expect(await drawOnce(cardRequest("loft"), version, false, render)).toMatchObject({
      weak: true,
    });
  expect(entries.get("/place-cards/loft")?.headers.get("x-version")).toBe("9");
  expect(await drawOnce(cardRequest("loft"), 20, false)).toBeTruthy();
  expect(render).toHaveBeenCalledOnce();
});
