import { describe, expect, it, vi } from "vitest";
import type { Tier } from "./contracts";
import { Slicer, type Ground } from "./ground";
import { DETAIL, FORMS, oakGeometry, oakGeometrySliced, placeOaks, SHAPES } from "./oaks";
import { heightAt } from "./terrain";

const TIERS: Tier[] = ["high", "mid", "low"];
const ground = { height: heightAt } as unknown as Ground;
const triangles = (g: {
  index: { count: number } | null;
  getAttribute(n: string): { count: number };
}) => (g.index ? g.index.count : g.getAttribute("position").count) / 3;

describe("oaks", () => {
  // Builds every species at every level (about 1.5 s alone); the full suite runs files in parallel.
  it(
    "yields within every species and tier without changing any geometry bytes",
    { timeout: 30_000 },
    async () => {
      const slicer = new Slicer();
      const step = vi.spyOn(slicer, "step").mockResolvedValue();
      for (const level of ["high", "mid", "low", "far"] as const) {
        for (const [variant, shape] of SHAPES.entries()) {
          const seed = 101 + variant * 17;
          const expected = oakGeometry(shape, seed, DETAIL[level]);
          step.mockClear();
          const actual = await oakGeometrySliced(shape, seed, DETAIL[level], slicer);
          expect(step.mock.calls.length).toBeGreaterThan(5);
          for (const part of ["solid", "cards"] as const) {
            const a = actual[part];
            const b = expected[part];
            expect(a === null).toBe(b === null);
            if (!a || !b) continue;
            expect(a.index?.array).toEqual(b.index?.array);
            for (const name of Object.keys(b.attributes)) {
              expect(a.getAttribute(name).array).toEqual(b.getAttribute(name).array);
            }
            expect(a.boundingBox).toEqual(b.boundingBox);
            expect(a.boundingSphere).toEqual(b.boundingSphere);
            a.dispose();
            b.dispose();
          }
        }
      }
    },
  );

  it("gives every tree its own build, within bounds, from the forms its tier draws", () => {
    for (const tier of TIERS) {
      const sites = placeOaks(tier, ground);
      expect(sites.length).toBeGreaterThan(100);
      for (const s of sites) {
        const far = Math.hypot(s.x, s.z - 20) > 230;
        expect(s.form).toBeLessThan(FORMS[far ? "far" : tier]);
        expect(s.wide).toBeGreaterThanOrEqual(0.9);
        expect(s.wide).toBeLessThanOrEqual(1.12);
        expect(s.tall).toBeGreaterThanOrEqual(0.84);
        expect(s.tall).toBeLessThanOrEqual(1.14);
        expect(s.lean).toBeLessThan(0.15);
      }
      // Neighbours differ: no two trees share a build.
      const builds = new Set(
        sites.map((s) => `${s.variant}:${s.form}:${s.wide.toFixed(4)}:${s.tall.toFixed(4)}`),
      );
      expect(builds.size).toBe(sites.length);
    }
  });

  it("keeps each crown inside its species' radius and height", () => {
    for (const level of ["high", "far"] as const) {
      SHAPES.forEach((shape, variant) => {
        const { solid } = oakGeometry(shape, 101 + variant * 17, DETAIL[level]);
        const box = solid.boundingBox;
        expect(box).not.toBeNull();
        if (!box) return;
        const reach = Math.max(-box.min.x, box.max.x, -box.min.z, box.max.z);
        expect(reach).toBeLessThan(shape.radius * 1.15);
        expect(box.max.y).toBeLessThan(shape.base + shape.height * 1.15);
      });
    }
  });

  it("stays within the triangle budget per tree", () => {
    // Measured 2026-12-10 (solid + sprays, worst form): high 5.9k, mid 3.8k, low 2.8k, far 0.5k.
    // Far trees are most of the oaks, so their budget is the one that guards the frame.
    const budget = { high: 6500, mid: 4500, low: 3200, far: 650 } as const;
    for (const level of ["high", "mid", "low", "far"] as const) {
      SHAPES.forEach((shape, variant) => {
        for (const form of [0, 1]) {
          const { solid, cards } = oakGeometry(
            shape,
            101 + variant * 17 + form * 1009,
            DETAIL[level],
          );
          const total = triangles(solid) + (cards ? triangles(cards) : 0);
          expect(total).toBeLessThan(budget[level]);
        }
      });
    }
  });
});
