import { expect, it } from "vitest";
import { offset } from "./reel.js";

it("goes the shorter way round the ring", () => {
  expect(offset(10, 0, 100)).toBe(10);
  expect(offset(90, 0, 100)).toBe(-10);
  expect(offset(5, 95, 100)).toBe(10);
  expect(offset(95, 5, 100)).toBe(-10);
  // However many times round it has gone already.
  expect(offset(5, 395, 100)).toBe(10);
  expect(offset(95, -295, 100)).toBe(-10);
});
