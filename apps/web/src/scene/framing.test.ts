import { expect, it } from "vitest";
import { eye, framing } from "./framing";
import type { Element } from "./store";

const patch = (x: number, more: Partial<Element> = {}) =>
  ({
    layer: "photo",
    class: "keyframe",
    // Taken from two metres in front of the wall.
    pose: [x, 1.5, 2, 0, 0, 0, 1],
    bounds: [x - 0.5, 0, -0.1, x + 0.5, 2, 0.1],
    supersededAt: null,
    ...more,
  }) as Element;
const wall = Array.from({ length: 20 }, (_, i) => patch(i * 0.2));

it("has nothing to frame before the first surface", () => {
  expect(framing([], 1)).toBeNull();
  expect(framing([patch(0, { layer: "agent" })], 1)).toBeNull();
});

it("centres the scan, seen from the side it was filmed from", () => {
  const view = framing(wall, 1)!;
  expect(view.target[0]).toBeCloseTo(1.9, 0);
  expect(view.target[1]).toBeCloseTo(1);
  expect(eye(view)[2]).toBeGreaterThan(2);
});

it("isn't thrown off by one stray surface, and steps back for a narrow screen", () => {
  const near = framing(wall, 1)!;
  const stray = framing([...wall, patch(500)], 1)!;
  expect(stray.distance).toBeLessThan(near.distance * 1.3);
  expect(framing(wall, 0.5)!.distance).toBeGreaterThan(near.distance * 1.5);
});
