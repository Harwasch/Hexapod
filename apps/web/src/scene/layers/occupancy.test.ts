import { expect, test } from "vitest";
import * as T from "three";
import { occupancy, seesPast, trim } from "./occupancy";

/** A wall facing +Z in 5 cm squares, from x0 to x1 and 1 m high, at depth z. */
function wall(x0: number, x1: number, z: number) {
  const geometry = new T.PlaneGeometry(x1 - x0, 1, Math.round((x1 - x0) / 0.05), 20);
  geometry.translate((x0 + x1) / 2, 0, z);
  return new T.Mesh(geometry);
}
const left = (mesh: T.Mesh) => trim(mesh, () => false);

test("old surface leaves only where newer surface stands", () => {
  const filled = occupancy();
  const old = wall(0, 2, -2);
  const all = left(old);
  // The newer one is 4 cm off and covers half.
  const keys = filled.add(wall(0, 1, -2.04));
  const kept = trim(old, filled.covers);
  expect(kept / all).toBeGreaterThan(0.48);
  expect(kept / all).toBeLessThan(0.56);
  // No crack: every piece past the edge is still there.
  const position = old.geometry.getAttribute("position");
  const index = old.geometry.index!;
  let first = Infinity;
  for (let i = 0; i < index.count; i += 3)
    if (index.getX(i) !== index.getX(i + 1)) first = Math.min(first, position.getX(index.getX(i)));
  expect(first).toBeLessThanOrEqual(1);
  // Once the newer one goes, nothing stands there.
  filled.remove(keys);
  expect(trim(old, filled.covers)).toBe(kept);
});

test("a wall across the room does not stand in", () => {
  const filled = occupancy();
  filled.add(wall(0, 1, -3));
  const old = wall(0, 1, -2);
  expect(trim(old, filled.covers)).toBe(left(wall(0, 1, -2)));
});

test("a phone sees past only what is clearly nearer than everything around it", () => {
  const look = (depth: number) =>
    seesPast({
      sensor: "a",
      ms: 0,
      pose: [0, 0, 0, 0, 0, 0, 1],
      k: [1, 1, 0.5, 0.5],
      depth: { w: 8, h: 6, data: new Float32Array(48).fill(depth) },
    });
  const p = new T.Vector3(0, 0, -2);
  expect(look(4)(p)).toBe(true);
  expect(look(2.1)(p)).toBe(false);
  expect(look(1)(p)).toBe(false);
  // Unknown depth, behind the phone and outside its picture say nothing.
  expect(look(0)(p)).toBe(false);
  expect(look(4)(new T.Vector3(0, 0, 2))).toBe(false);
  expect(look(4)(new T.Vector3(3, 0, -2))).toBe(false);
});
