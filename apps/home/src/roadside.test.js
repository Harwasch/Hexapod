import { beforeAll, afterAll, expect, test, vi } from "vitest";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { decode } from "./mesh.js";

const mesh = (date) =>
  decode(new Uint8Array(gunzipSync(readFileSync("models/roadside/" + date + ".mesh"))).buffer);
let P, W, parts;
beforeAll(async () => {
  vi.stubGlobal("window", {});
  await import("./place.js");
  await import("./twin.js");
  await import("./places/roadside.js");
  P = window.Place;
  W = P.use(P.PLACES.roadside);
  parts = mesh("sim").meta.parts.map((p) => ({ ...p, off: [0, 0, 0] }));
  W.sim.restore(parts, new Set());
});
afterAll(() => vi.unstubAllGlobals());

test.each(["look", "clean", "tidy", "carry"])(
  "%s finishes from the shoulder without entering the road",
  (j) => {
    const bot = new P.Sim({ E: { states: { sim: { parts } } } }, "sim");
    bot.pick(j);
    for (let i = 0; i < 15000 && bot.phase !== "done"; i++) {
      bot.step(1 / 30);
      if (W.sim.blocked(bot.m.p[0], bot.m.p[1], 0.001)) throw Error("closed cell " + bot.m.p);
    }
    expect(bot.phase).toBe("done");
    if (j === "tidy") expect(bot.n).toBe(3);
    if (j === "look") expect(bot.n).toBe(4);
  },
);

test("the shoulder is closed, the rising verge is traversable and the work is reversible", () => {
  const { k, sim } = W;
  const { step, width, height, closed, heights } = sim.ground;
  expect([width, height]).toEqual([130, 120]);
  expect(step / k).toBeCloseTo(0.1);
  expect(heights.length).toBe(width * height);
  expect(closed.slice(0, 47 * width).every(Boolean)).toBe(true);
  expect(heights.filter((z, i) => !closed[i] && z > 0.075 * k).length).toBeGreaterThan(100);
  const get = (n) => parts.find((p) => p.name === n);
  expect(sim.work.length).toBeGreaterThanOrEqual(20);
  expect(sim.work.length).toBeLessThanOrEqual(60);
  expect(sim.work.filter((q) => q.at[1] < k * 5.1).length).toBeGreaterThanOrEqual(3);
  const done = new Set([1, 5, 14]);
  sim.restore(parts, done);
  for (const [i, q] of sim.work.entries()) {
    expect(get(q.before).hidden).toBe(done.has(i + 1));
    expect(get(q.after).hidden).toBe(!done.has(i + 1));
    expect(sim.blocked(...q.at.slice(0, 2), 0.001), q.before).toBe(false);
  }
  sim.restore(parts, new Set());
  expect(
    parts
      .filter((p) => !sim.fixed.includes(p.name))
      .map((p) => p.name)
      .sort(),
  ).toEqual([...sim.obstacles].sort());
  for (const n of sim.keep) expect(get(n)).toBeDefined();
  for (const n of sim.obstacles) {
    const p = get(n);
    expect(sim.canPlace(p, 0, 0, parts), n).toBe(true);
    expect(sim.canPlace(p, 0, -4 * k, parts)).toBe(false);
  }
});

test("both crew members stay planted, clear of the start and drop, with their tools in hand", () => {
  const { k, sim } = W,
    kit = mesh("gear").meta.parts;
  for (const date of ["dec", "jul"]) {
    for (let i = 0; i < 120; i++) {
      const t = i * 0.1,
        cast = W.cast(t, false, date),
        loop = W.cast(t + cast.all, false, date);
      for (const [j, [name, m]] of cast.L.entries()) {
        if (!kit[name] || !m.every((n, l) => Math.abs(n - loop.L[j][1][l]) < 1e-6))
          throw Error("broken loop " + name);
        if (name.endsWith("boot")) {
          if (m[13] < 4.7 * k || m[14] !== 0) throw Error("ground " + name);
          for (const p of [sim.pickup, sim.collection])
            if (Math.hypot(m[12] - p[0], m[13] - p[1]) < 1.2 * k) throw Error("crew conflict");
        }
        if (name === "grabber" || name === "liner") {
          const glove = cast.L[j + 1];
          if (!glove[0].startsWith("glove") || !m.every((n, l) => n === glove[1][l]))
            throw Error("lost grip");
        }
      }
    }
  }
  expect(W.cast(0, false, "jul").L).not.toEqual(W.cast(0).L);
});

test("shifting the log towards the rail diverts a small machine to the wide side", () => {
  const { k, sim } = W;
  const copy = parts.map((p) => ({ ...p, off: p.off.slice() }));
  const log = copy.find((q) => q.name === "barrier");
  const crossing = (radius) => {
    const map = new P.Map2(copy, radius * k);
    const route = map.route([4.3 * k, 5.1 * k], [7.43 * k, 5.1 * k]);
    return route.find(([x]) => Math.abs(x / k - 6.1) < 0.1)[1] / k;
  };
  expect(crossing(0.315)).toBeLessThan(5.49);
  expect(crossing(0.47)).toBeGreaterThan(5.87);
  expect(sim.canPlace(log, 0, -0.27 * k, copy)).toBe(true);
  log.off[1] = -0.27 * k;
  expect(crossing(0.315)).toBeGreaterThan(5.6);
});
