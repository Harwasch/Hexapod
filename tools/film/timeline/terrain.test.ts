import { afterEach, describe, expect, it } from "vitest";
import { heightAt, proceduralHeight } from "../../../apps/web/src/lab/world/terrain";
import { type Grid, gridHeight, type Site, useGrids } from "./src/terrain";
import { siteOaks, siteShrubs } from "./src/world";

const grid = (
  name: string,
  x0: number,
  spacing: number,
  n: number,
  f: (x: number, y: number) => number,
): Grid => {
  const heights: number[] = [];
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++) heights.push(f(x0 + i * spacing, x0 + j * spacing));
  return { name, x0, y0: x0, spacing, nx: n, ny: n, heights };
};
// A fine grid over a coarse one, at different heights so the test sees which one is read.
const fine = grid("near", -10, 1, 21, (x, y) => 0.5 * x + 0.25 * y);
const coarse = grid("far", -100, 10, 21, () => 7);

afterEach(() => useGrids(null));

describe("grid height source", () => {
  it("reads the finest grid that covers a point, bilinear (exact on a plane)", () => {
    expect(gridHeight([coarse, fine], 3.3, -2.6)).toBeCloseTo(0.5 * 3.3 - 0.25 * 2.6, 9);
    // On the grid's far edge, clamped a hair inside it as data.py does.
    expect(gridHeight([coarse, fine], 10, 10)).toBeCloseTo(7.5, 5);
    expect(gridHeight([coarse, fine], 40, 0)).toBe(7);
    // Outside every grid: the coarsest grid's edge value.
    expect(gridHeight([coarse, fine], 500, 0)).toBe(7);
  });
  it("stands the engine on the grids (engine z is Blender -y) and lets go on null", () => {
    useGrids([fine, coarse]);
    expect(heightAt(2, 4)).toBeCloseTo(0.5 * 2 - 0.25 * 4, 9);
    useGrids(null);
    expect(heightAt(2, 4)).toBe(proceduralHeight(2, 4));
  });
});

describe("site vegetation", () => {
  const site = {
    grids: [fine, coarse],
    oaks: [
      {
        x: 4,
        y: 2,
        crown: 12,
        species: "blue",
        scale: 1.2,
        yaw: 1,
        tall: 1,
        lean: 0.03,
        leanTo: 0,
        tone: 1,
        warm: 0,
      },
    ],
    shrubs: [{ x: -2, y: 6, scale: 1.1, yaw: 0.5 }],
  } as unknown as Site;
  it("plants oaks on the terrain, sunk 0.35 m, with the crown the imagery showed", () => {
    const [o] = siteOaks(site);
    expect(o?.pos).toEqual([4, 2, 0.5 * 4 + 0.25 * 2 - 0.35]);
    expect(o?.species).toBe("blue");
    expect(o?.variant).toBe(1);
    expect(o?.radius).toBe(6);
    expect(o?.leanAxis).toEqual([1, 0, 0]);
  });
  it("stands shrubs on the terrain", () => {
    expect(siteShrubs(site)[0]?.pos).toEqual([-2, 6, -1 + 1.5 - 0.05]);
  });
});
