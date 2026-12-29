import { expect, it } from "vitest";
import { LASTS, pose } from "./hint.js";

it("comes in, drags only while pressed, and leaves the place where it was", () => {
  expect(pose(0)).toEqual({ seen: 0, press: 0, drag: 0 });
  expect(pose(2.2).drag).toBe(-1);
  for (let t = 0; t < LASTS; t += 0.02) {
    const now = pose(t);
    const moves = Math.abs(pose(t + 0.02).drag - now.drag) > 1e-9;
    if (moves) expect(now.press).toBe(1);
    if (now.press > 0) expect(now.seen).toBeGreaterThan(0.99);
  }
  expect(pose(LASTS)).toEqual({ seen: 0, press: 0, drag: 0 });
});
