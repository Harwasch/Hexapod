import { expect, test } from "vitest";
import { journal } from "./journal";

test("rewinding restores each sensor's mesh and excludes future poses", () => {
  const history = journal();
  const anchor = { kind: "add" as const, ms: 10, anchor: 1, color: 1, values: [], indices: [] };
  history.record("a", anchor, 1);
  history.record("b", anchor, 1);
  history.record("b", { ...anchor, kind: "update", ms: 15 }, 1);
  history.record("a", { kind: "remove", anchor: 1, ms: 20 }, 1);
  history.record("b", { kind: "pose", ms: 25, values: [] }, 1);
  expect(history.replay(20, []).map((e) => e.packet.ms)).toEqual([15]);
  expect(history.replay(10, []).map((e) => e.id)).toEqual(["a", "b"]);
  expect(history.replay(9, [])).toEqual([]);
});
