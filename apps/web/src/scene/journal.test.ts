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

test("a failed calibration hides both the placeholder and any earlier pose", () => {
  const history = journal();
  history.record("camera", { kind: "pose", ms: 100, values: [1, 2, 3, 0, 0, 0, 1] }, 0);
  const calibration = {
    registration: "lost",
    pose: [0, 0, 0, 0, 0, 0, 1],
    createdAt: new Date(110).toISOString(),
  };
  expect(
    history.replay(120, [{ id: "camera", calibration }] as unknown as Parameters<
      typeof history.replay
    >[1]),
  ).toEqual([]);
});
