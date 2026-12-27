import { expect, test, vi } from "vitest";
import { editor } from "./edits";

function server() {
  let version = 3;
  const calls: [string, unknown][] = [];
  const read = vi.fn(async <T>(path: string, body?: object): Promise<T> => {
    calls.push([path, body]);
    await Promise.resolve();
    if (path === "/agent")
      return { versions: Array.from({ length: version }, (_, i) => ({ version: i + 1 })) } as T;
    const edit = /^\/agent\/versions\/(\d+)\/edits$/.exec(path);
    if (edit) {
      if (Number(edit[1]) !== version) throw Error("409");
      version += 1;
      return { version } as T;
    }
    if (path.startsWith("/agent/rollback/")) {
      version += 1;
      return {} as T;
    }
    throw Error("unexpected " + path);
  });
  return { read, calls, bump: () => (version += 1) };
}

test("edits made during a save merge into one more request", async () => {
  const { read, calls } = server();
  const saved = vi.fn();
  const e = editor(read as never, saved, vi.fn());
  void e.push({ id: "a", offset: [1, 0, 0, 0, 0, 0, 1] });
  void e.push({ id: "a", offset: [2, 0, 0, 0, 0, 0, 1] });
  await e.push({ id: "a", hidden: true });
  const posts = calls.filter(([p]) => p.endsWith("/edits"));
  expect(posts.map(([p]) => p)).toEqual(["/agent/versions/3/edits", "/agent/versions/4/edits"]);
  expect(posts[1]?.[1]).toEqual({
    edits: [{ id: "a", offset: [2, 0, 0, 0, 0, 0, 1], hidden: true }],
  });
  expect(saved).toHaveBeenCalledTimes(2);
});

test("a stale base re-reads the latest version once", async () => {
  const { read, calls, bump } = server();
  const e = editor(read as never, vi.fn(), vi.fn());
  await e.push({ id: "a", hidden: true });
  bump(); // the agent committed v5 meanwhile
  await e.push({ id: "b", hidden: true });
  expect(calls.filter(([p]) => p.endsWith("/edits")).map(([p]) => p)).toEqual([
    "/agent/versions/3/edits",
    "/agent/versions/4/edits",
    "/agent/versions/5/edits",
  ]);
});

test("undo restores the version before the latest", async () => {
  const { read, calls } = server();
  const e = editor(read as never, vi.fn(), vi.fn());
  await e.push({ id: "a", hidden: true });
  expect(await e.undo()).toBe(true);
  expect(calls.at(-1)?.[0]).toBe("/agent/rollback/3");
});
