import { PerspectiveCamera, Vector3 } from "three";
import { expect, it } from "vitest";
import { place, project, uncertainty, validOutline, type Zone } from "./areas";
const area: Zone = {
  id: "1",
  name: "Room",
  kind: "found",
  error: 0.04,
  outline: [
    [0, 0],
    [0, 3],
    [1, 3],
    [1, 1],
    [2, 1],
    [2, 0],
  ],
};
it("preserves a concave, optionally closed proposal and its uncertainty", () => {
  expect(validOutline(area)).toBe(true);
  expect(validOutline({ ...area, outline: [...area.outline, [0, 0]] })).toBe(true);
  expect(uncertainty(0.035)).toBe("±3.5 cm");
  expect(uncertainty(1.3)).toBe("±1.3 m");
});
it("rejects crossed, doubled back or unbounded proposals", () => {
  for (const change of [
    { error: NaN },
    { floor: 0 },
    { ceiling: Infinity, floor: 0 },
    { floor: 1, ceiling: 1 },
    {
      outline: [
        [0, 0],
        [1, 0],
        [Infinity, 1],
      ],
    },
    {
      outline: [
        [0, 0],
        [2, 0],
        [1, 0],
        [1, 1],
      ],
    },
    {
      outline: [
        [0, 0],
        [2, 2],
        [3, 0],
        [0, 1],
      ],
    },
    { outline: [] },
    { outline: null },
  ]) {
    expect(validOutline({ ...area, ...change } as Zone)).toBe(false);
  }
});
it("uses the scan transform, including the level, without mutating the confirmation", () => {
  const zones = place([{ ...area, floor: 4, ceiling: 6 }], [1, 2, 3, 0, 1, 0, 0]);
  expect(zones[0]?.points[1]?.toArray()).toEqual([1, 6, 0]);
  expect(area.outline[1]).toEqual([0, 3]);
  expect(place([area], [0, 0, 0, 0, 0, 1, 1])).toEqual([]);
});
it("clips edges behind the eye", () => {
  const camera = new PerspectiveCamera(44, 1, 0.025, 150);
  const points = [new Vector3(0, 0, 2), new Vector3(1, 1, 1), new Vector3(1, 0, 0)];
  expect(project(points, camera, 100, 100)).toEqual([]);
  points[0]!.z = -1;
  const pixels = project(points, camera, 100, 100);
  expect(pixels).toHaveLength(3);
  expect(pixels.some((p) => p.clipped)).toBe(true);
  expect(pixels.every(({ x, y }) => Number.isFinite(x + y))).toBe(true);
});
