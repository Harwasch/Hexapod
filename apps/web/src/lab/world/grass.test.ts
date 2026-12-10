import { describe, expect, it } from "vitest";
import type { Tier } from "./contracts";
import { Ground } from "./ground";
import { grassCount, grassDensity, grassLevels, grassTuftTriangles, keepAt } from "./grass";
import { rowZ } from "./plan";

const TIERS: Tier[] = ["high", "mid", "low"];

describe("grass", () => {
  it("is one uniform grassland: no strip along row 0", () => {
    const z0 = rowZ(0);
    for (const x of [-50, -10, 30]) {
      for (const dz of [0, -6, -20, -45, -80]) expect(grassDensity(x, z0 + dz)).toBe(1);
    }
  });

  it("thins only with distance from the camera, continuously", () => {
    for (const tier of TIERS) {
      let last = 1;
      for (let d = 0; d < 300; d += 0.5) {
        const k = keepAt(tier, d);
        expect(k).toBeLessThanOrEqual(last);
        expect(keepAt(tier, d) - keepAt(tier, d + 0.01)).toBeLessThan(0.005);
        last = k;
      }
      expect(keepAt(tier, 200)).toBe(0);
    }
  });

  it("nests its grids so no grid edge is ever drawn", () => {
    for (const tier of TIERS) {
      const levels = grassLevels(tier);
      // The ranks tile [0, 1] with no gap or overlap.
      expect(levels[0]?.rank[1]).toBe(1);
      expect(levels[levels.length - 1]?.rank[0]).toBe(0);
      for (let i = 1; i < levels.length; i++) {
        expect(levels[i]?.rank[1]).toBeCloseTo(levels[i - 1]?.rank[0] ?? -1, 12);
      }
      for (const { spacing, n, rank, sub } of levels) {
        expect(n % sub).toBe(0);
        // Nearest distance to the grid's edge, with the camera anywhere in its snapped cell.
        const edge = (n / 2 - 1) * spacing;
        // Past it, k is under the grid's lowest rank: its tufts there have all shrunk away.
        expect(keepAt(tier, edge), tier).toBeLessThanOrEqual(rank[0] + 1e-9);
      }
    }
  });

  it("keeps the vertex work of all its blocks (before culling) in budget per tier", () => {
    const tris = (t: Tier) => grassCount(t) * grassTuftTriangles(t);
    expect(tris("high")).toBeLessThan(5_500_000);
    expect(tris("mid")).toBeLessThan(2_200_000);
    expect(tris("low")).toBeLessThan(500_000);
  });
});

describe("ground height lookup", () => {
  it("heightIn at a located cell is the rendered height the grass bake samples", () => {
    const ground = new Ground(16);
    ground.heights.forEach((_, k) => (ground.heights[k] = Math.sin(k * 1.7) * 3));
    for (let t = 0; t < 200; t++) {
      const x = Math.sin(t * 2.3) * 300;
      const z = Math.cos(t * 1.1) * 300;
      const [i, fx] = ground.locate(x);
      const [j, fz] = ground.locate(z);
      expect(ground.heightIn(i, fx, j, fz)).toBe(ground.height(x, z));
    }
  });
});
