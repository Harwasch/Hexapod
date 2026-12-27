import { expect, test, vi } from "vitest";
import { Group, Vector3 } from "three";
import { cutaway, type Room } from "../cutaway";
import { splatCut } from "./splatCut";

vi.mock("@sparkjsdev/spark", async () => {
  const { Group } = await import("three");
  return {
    SplatEdit: Group,
    SplatEditSdf: Group,
    SplatEditSdfType: { BOX: "box" },
    SplatEditRgbaBlendMode: { MULTIPLY: "multiply" },
  };
});

test("one Spark edit per changed cut, none while disabled or disposed", async () => {
  const group = new Group();
  const cut = cutaway();
  const invalidate = vi.fn();
  const stats = document.createElement("canvas").dataset;
  const splats = splatCut(group, cut, invalidate, stats);
  const room: Room = { floor: 0, ceiling: 3, walls: [{ n: [0, -1], d: -2 }] };
  const eye = new Vector3(1, 4, 6);
  cut.update(true, eye, room);
  splats.start();
  await vi.waitFor(() => expect(stats.cutSplats).toBe("2"));
  expect(group.children).toHaveLength(1);
  for (let i = 0; i < 100; i++) cut.update(true, eye.setX(i / 10), room);
  cut.update(true, eye.setZ(0), room);
  await vi.waitFor(() => expect(stats.cutSplats).toBe("1"));
  expect(invalidate).toHaveBeenCalledTimes(2);
  cut.update(false, eye, room);
  await vi.waitFor(() => expect(stats.cutSplats).toBe("0"));
  expect(group.children).toHaveLength(0);
  cut.update(true, eye, room);
  await vi.waitFor(() => expect(stats.cutSplats).toBe("1"));
  splats.dispose();
  expect(group.children).toHaveLength(0);
  cut.update(true, eye.setY(0), room);
  expect(invalidate).toHaveBeenCalledTimes(4);
});
