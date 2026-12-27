import * as T from "three";
import { expect, it } from "vitest";
import { roomModel } from "./roomModel";

const bounds = (mesh: T.Mesh) => new T.Box3().setFromObject(mesh);

it("draws the top of a floor box where the physics has it, Y up", () => {
  const box = bounds(
    roomModel([{ type: "box", pos: [1, 2, -0.05], quat: [1, 0, 0, 0], size: [3, 0.5, 0.05] }]),
  );
  // Physics +Y is the scene's -Z.
  expect(box.min.toArray().map((v) => +v.toFixed(3))).toEqual([-2, 0, -2.5]);
  expect(box.max.toArray().map((v) => +v.toFixed(3))).toEqual([4, 0, -1.5]);
});

it("shows a wall only from inside the room", () => {
  const h = Math.SQRT1_2; // turned a quarter about physics y: its scanned side faces +x
  const wall = roomModel([
    { type: "box", pos: [-0.025, 0, 1], quat: [h, 0, h, 0], size: [1, 2, 0.025] },
  ]);
  wall.updateMatrixWorld(true);
  const look = (from: number, to: number) =>
    new T.Raycaster(new T.Vector3(from, 1, 0), new T.Vector3(to, 0, 0)).intersectObject(wall);
  expect(look(3, -1)[0]?.point.x).toBeCloseTo(0);
  expect(look(-3, 1)).toHaveLength(0);
});

it("keeps only the scanned side of a rough patch", () => {
  const top = [0, 0, 1, 1, 0, 1, 0, 1, 1];
  const back = [0, 0, 0.95, 1, 0, 0.95, 0, 1, 0.95];
  const box = bounds(roomModel([{ type: "mesh", vertices: [...top, ...back] }]));
  expect(box.min.y).toBeCloseTo(1);
  expect(box.max.y).toBeCloseTo(1);
});

it("draws a desk foot from every side", () => {
  const foot = [0, 0, 0, 0.1, 0, 0, 0, 0.1, 0, 0.1, 0.1, 0, 0, 0, 0.7, 0.1, 0.1, 0.7, 0.1, 0, 0.7];
  const box = bounds(roomModel([{ type: "mesh", solid: true, vertices: [...foot, 0, 0.1, 0.7] }]));
  expect(
    box
      .getSize(new T.Vector3())
      .toArray()
      .map((v) => +v.toFixed(3)),
  ).toEqual([0.1, 0.7, 0.1]);
});

it("puts each ground height at its own corner", () => {
  const ground = roomModel([
    {
      type: "hfield",
      nrow: 2,
      ncol: 2,
      pos: [0, 0, 0],
      size: [1, 1, 2, 0.3],
      elevation: [0, 0, 0, 1], // row 1 (+y), column 1 (+x)
    },
  ]);
  const p = ground.geometry.getAttribute("position");
  const high = Array.from({ length: p.count }, (_, i) =>
    new T.Vector3().fromBufferAttribute(p, i),
  ).filter((v) => v.y > 1);
  expect(high.length).toBeGreaterThan(0);
  for (const v of high) expect([v.x, v.y, v.z].map((x) => +x.toFixed(3))).toEqual([1, 2, -1]);
});
