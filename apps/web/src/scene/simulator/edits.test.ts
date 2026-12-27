import { expect, test, vi } from "vitest";
import { SceneError } from "../api";
import { editor, type Edit } from "./edits";
import type { Offset } from "./pose";

const at = (x: number): Offset => [x, 0, 0, 0, 0, 0, 1];
const row = (version = 1, offset: Offset | null = null, hidden = false) => ({
  version,
  offset,
  hidden,
});
const edit = (key: string, change: Partial<Edit>): Edit => ({
  id: "agent:model:" + key,
  offset: null,
  hidden: false,
  server: row(),
  ...change,
});

interface Row {
  version: number;
  provenance: string;
  restored: number | null;
}
function server(provenance: string[] = ["inferred"]) {
  const versions: Row[] = provenance.map((p, i) => ({
    version: i + 1,
    provenance: p,
    restored: null,
  }));
  const posts: [string, unknown][] = [];
  const add = (p: string, restored: number | null = null) =>
    versions.push({ version: versions.length + 1, provenance: p, restored });
  let before: (() => void) | undefined;
  const read = vi.fn(async (path: string, body?: object) => {
    await Promise.resolve();
    if (path === "/agent") return { versions: structuredClone(versions) };
    posts.push([path, body]);
    const first = before;
    before = undefined;
    first?.();
    const base = /^\/agent\/versions\/(\d+)\/edits$/.exec(path);
    if (base) {
      if (Number(base[1]) !== versions.length) throw new SceneError(409);
      add("edited");
    } else add("inferred", Number(path.split("/").at(-1)));
    return {};
  });
  return { read: read as never, posts, add, once: (f: () => void) => (before = f) };
}

test("one save is one version, with bare keys and the pose as a step from the server's", async () => {
  const { read, posts } = server();
  await editor(read).save([
    edit("chair", { offset: at(3), server: row(1, at(1)) }),
    edit("lamp", { hidden: true }),
    edit("untouched", {}),
  ]);
  expect(posts).toEqual([
    [
      "/agent/versions/1/edits",
      {
        edits: [
          { id: "chair", pose: at(2) },
          { id: "lamp", hidden: true },
        ],
      },
    ],
  ]);
});

test("a second save before the row catches up steps from what the first one wrote", async () => {
  const { read, posts } = server();
  const e = editor(read);
  void e.save([edit("chair", { offset: at(1) })]);
  await e.save([edit("chair", { offset: at(1.5) })]);
  expect(posts.map(([, body]) => body)).toEqual([
    { edits: [{ id: "chair", pose: at(1) }] },
    { edits: [{ id: "chair", pose: at(0.5) }] },
  ]);
  // The row has it now, so the row counts again.
  await e.save([edit("chair", { offset: at(4), server: row(3, at(1.5)) })]);
  expect(posts.at(-1)?.[1]).toEqual({ edits: [{ id: "chair", pose: at(2.5) }] });
});

test("a stale base is retried once; any other failure is not, as it may have been applied", async () => {
  const stale = server();
  stale.once(() => stale.add("inferred"));
  await editor(stale.read).save([edit("lamp", { hidden: true })]);
  expect(stale.posts.map(([p]) => p)).toEqual([
    "/agent/versions/1/edits",
    "/agent/versions/2/edits",
  ]);
  const down = server();
  down.once(() => {
    throw new SceneError(502);
  });
  const e = editor(down.read);
  await expect(e.save([edit("lamp", { hidden: true })])).rejects.toThrow();
  expect(down.posts).toHaveLength(1);
  // The queue goes on after a failure.
  await e.save([edit("lamp", { hidden: true })]);
  expect(down.posts).toHaveLength(2);
});

test("undo walks back over the person's edits and stops at the agent's build", async () => {
  const { read, posts } = server(["inferred", "inferred", "edited", "edited"]);
  const e = editor(read);
  expect([await e.undo(), await e.undo(), await e.undo()]).toEqual([true, true, false]);
  expect(posts.map(([p]) => p)).toEqual(["/agent/rollback/3", "/agent/rollback/2"]);
});
