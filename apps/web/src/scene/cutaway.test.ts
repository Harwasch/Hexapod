import { expect, test } from "vitest";
import { Vector3 } from "three";
import { hidden } from "./cutaway";

const eye = new Vector3(0, 6, 8);
const target = new Vector3(0, 1, 0);
const v = (x: number, y: number, z: number) => new Vector3(x, y, z);

test("the near wall and the ceiling go, the far wall and the floor stay", () => {
  // Near wall at z = 2, facing +Z toward the camera.
  expect(hidden(v(0, 1.2, 2), v(0, 0, 1), eye, target, 0, 2.5)).toBe(true);
  // Winding does not matter.
  expect(hidden(v(0, 1.2, 2), v(0, 0, -1), eye, target, 0, 2.5)).toBe(true);
  // Its skirting stays.
  expect(hidden(v(0, 0.05, 2), v(0, 0, 1), eye, target, 0, 2.5)).toBe(false);
  expect(hidden(v(0, 1.2, -2), v(0, 0, 1), eye, target, 0, 2.5)).toBe(false);
  expect(hidden(v(0, 2.45, -2), v(0, -1, 0), eye, target, 0, 2.5)).toBe(true);
  expect(hidden(v(0, 0, 1), v(0, 1, 0), eye, target, 0, 2.5)).toBe(false);
  // A table top near the camera stays.
  expect(hidden(v(0, 0.75, 1.5), v(0, 1, 0), eye, target, 0, 2.5)).toBe(false);
  // A side wall, parallel to the view, stays.
  expect(hidden(v(2, 1.2, 1), v(1, 0, 0), eye, target, 0, 2.5)).toBe(false);
});
