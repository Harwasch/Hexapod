import { expect, it } from "vitest";
import { run, spots, where } from "./futures.js";

const job = (boxes, who = () => []) =>
  run({ from: [0.6, 1, 0], to: [4.4, 3, 0], r: 0.12, v: 0.5, turn: 3, boxes, who, n: 200 });

it("gives the same result for the same place", () => {
  const a = job([]),
    b = job([]);
  expect(a.made).toBe(b.made);
  expect(a.tries[7].p).toEqual(b.tries[7].p);
});

it("gets nearly every try across an open floor", () => {
  const a = job([]);
  expect(a.made).toBeGreaterThan(180);
  expect(a.best.ok).toBe(true);
});

it("loses tries to a narrow gap, and none pass a closed wall", () => {
  const open = job([]).made,
    gap = job([
      [2.4, -0.5, 2.6, 2.0],
      [2.4, 2.24, 2.6, 4.6],
    ]).made;
  expect(gap).toBeLessThan(open);
  expect(job([[2.4, -0.5, 2.6, 4.6]]).made).toBe(0);
});

it("names the place where most of them ended", () => {
  const bad = Array.from({ length: 30 }, (_, i) => ({ ok: false, x: 2 + (i % 3) * 0.02, y: 1 }));
  expect(spots(bad)[0]).toMatchObject({ n: 30 });
});

it("puts the best try at its start and at its end", () => {
  const { best } = job([]);
  expect(Math.hypot(where(best, 0).p[0] - 0.6, where(best, 0).p[1] - 1)).toBeLessThan(0.2);
  expect(Math.hypot(where(best, 99).p[0] - 4.4, where(best, 99).p[1] - 3)).toBeLessThan(0.15);
});
