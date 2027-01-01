import { expect, test } from "vitest";
import { frameBudget } from "./frameBudget";

function run(budget: ReturnType<typeof frameBudget>, ms: number, frames: number, from = 0) {
  let t = from;
  for (let i = 0; i < frames; i++) budget.frame((t += ms));
  return t;
}

test("slow back-to-back frames lower the resolution, never below the floor", () => {
  const b = frameBudget(2);
  run(b, 40, 400);
  expect(b.ratio).toBe(1);
});

test("fast frames keep full resolution, and recover after a slow patch", () => {
  const b = frameBudget(2);
  const t = run(b, 30, 60);
  expect(b.ratio).toBeLessThan(2);
  run(b, 8, 800, t);
  expect(b.ratio).toBe(2);
});

test("idle gaps are not slow frames, and a rest restores full resolution", () => {
  const b = frameBudget(1);
  let t = 0;
  for (let i = 0; i < 50; i++) b.frame((t += 500));
  expect(b.ratio).toBe(1);
  run(b, 50, 100, t);
  expect(b.ratio).toBeLessThan(1);
  expect(b.rest()).toBe(true);
  expect(b.ratio).toBe(1);
  expect(b.rest()).toBe(false);
});

test("a still view is drawn in full however slowly its detail arrives", () => {
  const b = frameBudget(2);
  let t = run(b, 40, 400);
  expect(b.ratio).toBe(1);
  for (let i = 0; i < 100; i++) b.frame((t += 40), true);
  expect(b.ratio).toBe(2);
});
