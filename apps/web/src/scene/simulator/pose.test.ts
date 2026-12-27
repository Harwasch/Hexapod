import { expect, test } from "vitest";
import * as T from "three";
import { delta, identity, matrix, moved, same, turned, valid } from "./pose";

test("a missing or broken offset is the object as built", () => {
  expect(matrix(null).equals(new T.Matrix4())).toBe(true);
  expect(valid([0, 0, 0, 0, 0, 0, 0])).toBe(false);
  expect(valid([1, 2, 3, 0, 0, 0, 1])).toBe(true);
  expect(valid([NaN, 0, 0, 0, 0, 0, 1])).toBe(false);
});

test("moves compose on top of the last edit", () => {
  const once = moved(null, new T.Vector3(1, 0, 0));
  const twice = moved(once, new T.Vector3(0, 0, 2));
  expect(twice.slice(0, 3)).toEqual([1, 0, 2]);
  expect(twice.slice(3)).toEqual([0, 0, 0, 1]);
});

test("a turn spins the object in place, about its own centre", () => {
  const centre = new T.Vector3(2, 0.5, 0);
  const spun = turned(null, centre, Math.PI);
  // The centre stays where it was; a point 1 m east of it ends 1 m west.
  const m = matrix(spun);
  expect(centre.clone().applyMatrix4(m).distanceTo(centre)).toBeLessThan(1e-5);
  expect(
    new T.Vector3(3, 0.5, 0).applyMatrix4(m).distanceTo(new T.Vector3(1, 0.5, 0)),
  ).toBeLessThan(1e-5);
  // Four quarter turns are back to the start.
  let back = turned(null, centre, Math.PI / 2);
  for (let i = 0; i < 3; i++) back = turned(back, centre, Math.PI / 2);
  expect(same(back, identity)).toBe(true);
});

test("a delta takes the first offset to the second", () => {
  const before = turned(null, new T.Vector3(2, 0, 1), 0.4);
  const after = moved(turned(before, new T.Vector3(1, 0, 3), 1.1), new T.Vector3(0.5, 0, -2));
  const step = matrix(delta(before, after));
  const at = (m: T.Matrix4) => new T.Vector3(3, 1, -2).applyMatrix4(m);
  expect(at(step.multiply(matrix(before))).distanceTo(at(matrix(after)))).toBeLessThan(1e-6);
});
