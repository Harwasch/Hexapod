import { describe, expect, it } from "vitest";
import type { Manifest } from "./manifest";
import { buildGrid, hull2d, plan, polyDistance } from "./planner";
import { FLOOR_CLEANER } from "./robots";

const box = (x: number, y: number, z: number, sx: number, sy: number, sz: number) => ({
  type: "box" as const,
  pos: [x, y, z],
  quat: [1, 0, 0, 0],
  size: [sx, sy, sz],
});

/** A 4 x 4 m floor, walled, with a wall across the middle and a 60 cm gap in it. */
function corridor(gap: number): Manifest {
  const half = gap / 2;
  return {
    version: 1,
    up: "z",
    units: "m",
    shell: [
      box(0, 0, -0.025, 2, 2, 0.025),
      box(-2, 0, 1, 0.05, 2, 1),
      box(2, 0, 1, 0.05, 2, 1),
      box(0, -2, 1, 2, 0.05, 1),
      box(0, 2, 1, 2, 0.05, 1),
      box((-2 - half) / 2, 0, 1, (2 - half) / 2, 0.05, 1),
      box((2 + half) / 2, 0, 1, (2 - half) / 2, 0.05, 1),
      // A shelf at 30 cm the robot passes under.
      box(-1, -1, 0.3, 0.3, 0.3, 0.01),
    ],
    objects: [],
  };
}

const flat = () => 0;

describe("planner", () => {
  it("hulls and measures polygons", () => {
    const h = hull2d([
      [0, 0],
      [1, 0],
      [1, 1],
      [0, 1],
      [0.5, 0.5],
    ]);
    expect(h).toHaveLength(4);
    expect(polyDistance(h, 0.5, 0.5)).toBe(0);
    expect(polyDistance(h, 2, 0.5)).toBeCloseTo(1);
  });

  it("goes through a gap the robot fits and under a shelf", () => {
    const m = corridor(0.6);
    const g = buildGrid(m, new Map(), new Set(), FLOOR_CLEANER, flat);
    const p = plan(g, FLOOR_CLEANER, [-1, -1.2], [1, 1.2]);
    expect(p).not.toBeNull();
    const p2 = plan(g, FLOOR_CLEANER, [-1.5, -1.5], [-1, -1]);
    expect(p2).not.toBeNull();
  });

  it("refuses a gap narrower than the robot plus its margin", () => {
    const g = buildGrid(corridor(0.38), new Map(), new Set(), FLOOR_CLEANER, flat);
    expect(plan(g, FLOOR_CLEANER, [-1, -1.2], [1, 1.2])).toBeNull();
  });

  it("treats missing floor as blocked", () => {
    const g = buildGrid(corridor(0.6), new Map(), new Set(), FLOOR_CLEANER, (x) =>
      x > 1 ? NaN : 0,
    );
    expect(plan(g, FLOOR_CLEANER, [-1, -1.2], [1.5, 1.2])).toBeNull();
  });
});
