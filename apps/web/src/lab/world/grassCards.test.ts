import { describe, expect, it } from "vitest";
import type { Tier } from "./contracts";
import { CARD_COUNTS, CARD_TRIANGLES, cardCount, cardKeepAt, cardLevels } from "./grassCards";

describe("grass cards", () => {
  it("are drawn only where the tier has MSAA (alpha to coverage)", () => {
    expect(CARD_COUNTS.low).toBeNull();
    expect(cardLevels("low")).toEqual([]);
    expect(cardCount("low")).toBe(0);
  });

  it("nest their grids so no grid edge is ever drawn, out to the far fade", () => {
    for (const tier of ["high", "mid"] as Tier[]) {
      const c = CARD_COUNTS[tier];
      if (!c) throw new Error(tier);
      const levels = cardLevels(tier);
      expect(levels[0]?.rank[1]).toBe(1);
      expect(levels[levels.length - 1]?.rank[0]).toBe(0);
      for (let i = 1; i < levels.length; i++) {
        expect(levels[i]?.rank[1]).toBeCloseTo(levels[i - 1]?.rank[0] ?? -1, 12);
      }
      for (const { spacing, n, rank } of levels) {
        const edge = (n / 2 - 1) * spacing;
        // Past the edge, either k is under the grid's lowest rank or the far fade is complete.
        expect(cardKeepAt(c, edge) <= rank[0] + 1e-9 || edge >= c.far[1], tier).toBe(true);
      }
    }
  });

  it("stand on the ground only in low views, and fade in from near the camera", () => {
    for (const tier of ["high", "mid"] as Tier[]) {
      const c = CARD_COUNTS[tier];
      if (!c) throw new Error(tier);
      expect(c.near[0]).toBeGreaterThan(0);
      expect(c.elevation[1]).toBeLessThan(0.5);
    }
  });

  it("cost little vertex work: one draw, under a fixed triangle budget", () => {
    expect(cardCount("high") * CARD_TRIANGLES).toBeLessThan(800_000);
    expect(cardCount("mid") * CARD_TRIANGLES).toBeLessThan(260_000);
  });
});
