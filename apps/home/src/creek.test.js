import { beforeAll, afterAll, expect, test, vi } from "vitest";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { decode } from "./mesh.js";

const load = (n) => {
  const data = readFileSync("models/creek/" + n + ".mesh");
  expect(data.length).toBeLessThanOrEqual(1000000);
  return decode(new Uint8Array(gunzipSync(data)).buffer);
};
let P, W, parts;
beforeAll(async () => {
  vi.stubGlobal("window", {});
  await import("./place.js");
  await import("./twin.js");
  await import("./places/creek.js");
  P = window.Place;
  W = P.use(P.PLACES.creek);
  parts = load("sim").meta.parts.map((p) => ({ ...p, off: [0, 0, 0] }));
  W.sim.restore(parts, new Set());
});
afterAll(() => vi.unstubAllGlobals());

test("the survey keeps water, slopes and the two planted guards off the route", () => {
  const { height, width, step, heights, closed } = W.sim.ground;
  expect(heights.length).toBe(height * width);
  expect(new Set(closed)).toEqual(new Set([0, 1, 2, 3, 4]));
  for (let i = 0; i < closed.length; i++) {
    if (heights[i] < -0.44 * W.k) expect(closed[i]).toBe(1);
    if (
      !closed[i] &&
      W.sim.blocked(((i % width) + 0.5) * step, (Math.floor(i / width) + 0.5) * step, 0.001)
    )
      throw new Error("lost path cell " + i);
  }
  expect(W.sim.blocked(...W.sim.pickup, 0.12)).toBe(false);
});
test("before and after work are independently addressable on the same mesh", () => {
  const { work, obstacles, keep, fixed } = W.sim;
  expect(work.length).toBeGreaterThanOrEqual(20);
  expect(work.length).toBeLessThanOrEqual(60);
  expect(obstacles.length).toBeGreaterThanOrEqual(4);
  expect(obstacles.length).toBeLessThanOrEqual(8);
  expect(
    parts
      .filter((p) => !fixed.includes(p.name))
      .map((p) => p.name)
      .sort(),
  ).toEqual([...obstacles].sort());
  const byName = (n) => parts.find((p) => p.name === n);
  for (const n of keep) expect(byName(n)).toBeDefined();
  W.sim.restore(parts, new Set(work.map((_, i) => i + 1)));
  for (const { at, before, after } of work) {
    expect(byName(before).hidden).toBe(true);
    expect(byName(after).hidden).toBe(false);
    expect(W.sim.blocked(at[0], at[1], 0.002), before).toBe(false);
  }
  W.sim.restore(parts, new Set());
  for (const { before, after } of work) {
    expect(byName(before).hidden).toBe(false);
    expect(byName(after).hidden).toBe(true);
  }
});
test.each(["look", "tidy", "carry", "clean"])("%s can finish on the surveyed path", (j) => {
  const kit = { E: { states: { sim: { parts } } } };
  const bot = new P.Sim(kit, "sim");
  bot.pick(j);
  let crossed = false;
  for (let i = 0; i < 15000 && bot.phase !== "done"; i++) {
    bot.step(1 / 30);
    if (W.sim.blocked(...bot.m.p.slice(0, 2), 0.001)) crossed = true;
  }
  expect(bot.phase).toBe("done");
  expect(crossed).toBe(false);
  if (j === "tidy") expect(bot.n).toBe(3);
  if (j === "look") expect(bot.n).toBe(4);
});
test("a loop closes and both people keep a planted boot", () => {
  const gear = load("gear").meta.parts;
  for (let i = 0; i < 160; i++) {
    const c = W.cast(i / 10),
      d = W.cast(i / 10 + c.all);
    for (let j = 0; j < c.L.length; j++) {
      const [name, m] = c.L[j];
      if (!gear[name] || !m.every(Number.isFinite)) throw new Error(name);
      if (!m.every((v, k) => Math.abs(v - d.L[j][1][k]) < 1e-6))
        throw new Error("loop " + name + " " + i);
    }
    for (const key of ["crew0boot", "crew1boot"]) {
      const boots = c.L.filter((q) => q[0] === key);
      expect(boots).toHaveLength(2);
      expect(Math.min(...boots.map((q) => q[1][14]))).toBeCloseTo(0);
    }
  }
});
