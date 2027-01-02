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
  expect(closed.slice(0, 39 * width).every(Boolean)).toBe(true);
  expect(heights.filter((z, i) => !closed[i] && z > 0.075 * k).length).toBeGreaterThan(100);
  const get = (n) => parts.find((p) => p.name === n);
  expect(sim.work.length).toBeGreaterThanOrEqual(20);
  expect(sim.work.length).toBeLessThanOrEqual(60);
  expect(sim.work.filter((q) => q.at[1] < k * 4.3).length).toBeGreaterThanOrEqual(3);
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
        // Distance between the centres of the joints is fixed even as the
        // loaded shoulder turns and the knee straightens. Check at 1 µm.
        const shape = {
          sleeve: [0.318, 0.318],
          fore: [0.294, 0.294],
          thigh: [0.448, 0.437],
          calf: [0.426, 0.408],
        }[name.slice(5)];
        if (shape) {
          const [pattern, bone] = shape;
          if (Math.abs((Math.hypot(m[8], m[9], m[10]) * pattern) / k - bone) > 1e-6)
            throw Error("overextended " + name);
        }
        if (name.endsWith("boot")) {
          if (m[13] < 3.9 * k || m[14] !== 0) throw Error("ground " + name);
          for (const p of [sim.pickup, sim.collection])
            if (Math.hypot(m[12] - p[0], m[13] - p[1]) < 1.2 * k) throw Error("crew conflict");
        }
        if (name === "grabber" || name.startsWith("liner")) {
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
    const route = map.route([4.3 * k, 4.3 * k], [7.43 * k, 4.3 * k]);
    return route.find(([x]) => Math.abs(x / k - 6.1) < 0.1)[1] / k;
  };
  expect(crossing(0.315)).toBeLessThan(4.69);
  expect(crossing(0.47)).toBeGreaterThan(5.07);
  expect(sim.canPlace(log, 0, -0.27 * k, copy)).toBe(true);
  log.off[1] = -0.27 * k;
  expect(crossing(0.315)).toBeGreaterThan(4.8);
});

test("the crew and truck follow the clean-up dates, with light patrol today", () => {
  const names = (d) => mesh(d).meta.parts.map((p) => p.name);
  for (const d of ["mar", "jul", "dec", "sim"]) {
    expect(names(d).includes("service")).toBe(d === "jul");
    expect(names(d).includes("water")).toBe(d === "mar");
  }
  const count = (day, what) => W.cast(1.2, false, day).L.filter(([name]) => name === what).length;
  expect(count("jul", "grabber")).toBe(2);
  expect(count("dec", "grabber")).toBe(1);
  expect(count("dec", "swallowtail")).toBeGreaterThan(0);
});

test("the moving grabbers and bags clear the rail, grade and equipment", () => {
  const { meta, geometry } = mesh("gear");
  const positions = new Uint16Array(geometry, 0, 4 * meta.verts);
  const indices = new Uint16Array(geometry, 16 * meta.verts);
  const points = {};
  for (const name of ["grabber", "liner0", "liner1"]) {
    const [at, n] = meta.parts[name];
    points[name] = [...new Set(indices.slice(at, at + n))].map((i) =>
      [0, 1, 2].map((j) => meta.lo + ((meta.hi - meta.lo) * positions[i * 4 + j]) / 65535),
    );
  }
  for (const day of ["jul", "dec"]) {
    const obstacles = mesh(day).meta.parts.filter((p) => W.sim.obstacles.includes(p.name));
    for (let step = 0; step < 120; step++) {
      for (const [name, m] of W.cast(step / 10, false, day).L) {
        if (!points[name]) continue;
        for (const p of points[name]) {
          const v = P.at(m, p);
          if (v[1] < 3.9 * W.k || v[2] < W.sim.heightAt(v[0], v[1]))
            throw Error(name + " crosses shoulder or grade");
          for (const o of obstacles)
            if (v.every((u, j) => u > o.min[j] && u < o.max[j]))
              throw Error(name + " crosses " + o.name);
        }
      }
    }
  }
});

test("the long view reuses its own part's vertices and scan paint covers the full mesh once", () => {
  for (const date of ["mar", "jul", "dec", "sim"]) {
    const { meta, geometry } = mesh(date);
    const index = new Uint32Array(geometry.slice(meta.verts * 10));
    let full = 0,
      far = meta.full,
      shown = 0;
    for (const p of meta.parts) {
      expect(p.start).toBe(full);
      full += p.count;
      shown += p.distant?.count ?? p.count;
      if (!p.distant) continue;
      const near = new Set(index.slice(p.start, full));
      expect(p.distant.start).toBe(far);
      far += p.distant.count;
      expect(
        index.subarray(p.distant.start, far).every((i) => near.has(i)),
        p.name,
      ).toBe(true);
    }
    expect(full).toBe(meta.full);
    expect(far).toBe(meta.idx);
    expect(meta.idx / 3).toBeLessThanOrEqual(200000);
    expect(shown).toBeLessThan(full);
  }
  const gear = mesh("gear").meta;
  for (const [name] of W.cast(1, false, "jul").L) {
    const distant = gear.parts["far_" + name];
    expect(distant, name).toBeDefined();
    expect(distant[1]).toBeLessThan(gear.parts[name][1]);
    if (name.startsWith("crew"))
      expect(gear.parts["shadow_" + name][1]).toBeLessThan(gear.parts[name][1]);
  }
});

test("the height interpolator reproduces the grid centres on the sloping bank", () => {
  const { width, step, heights, closed } = W.sim.ground;
  let maxError = 0,
    highest = 0;
  for (const [j, h] of heights.entries()) {
    if (closed[j]) continue;
    const u = (0.5 + (j % width)) * step,
      v = (0.5 + Math.floor(j / width)) * step;
    maxError = Math.max(maxError, Math.abs(h - W.sim.heightAt(u, v)));
    highest = Math.max(highest, h);
  }
  expect(maxError).toBeLessThan(W.k * 0.0005);
  expect(highest).toBeGreaterThan(0.1 * W.k);
});

test("the patrol walk leaves both service spots clear", () => {
  const { k, sim, walk } = W;
  for (const p of [sim.pickup, sim.collection]) {
    let clearance = Infinity;
    for (let i = 0; i <= 1000; i++) {
      const [u, v] = walk.eye(i / 1000);
      clearance = Math.min(clearance, Math.hypot(u - p[0], v - p[1]) / k);
    }
    expect(clearance).toBeGreaterThanOrEqual(1.2);
  }
});

test("the meadowlark remains on the same post on the patrol loop", () => {
  const { k } = W,
    rail = mesh("dec").meta.parts.find((p) => p.name === "rail");
  const perch = W.cast(0).L.find(([name]) => name === "lark")[1];
  for (const t of [2, 6, 11])
    expect(W.cast(t).L.find(([name]) => name === "lark")[1]).toEqual(perch);
  expect(perch[12] / k).toBeCloseTo(0.785 + 5 * 1.905);
  expect(perch[13] / k).toBeCloseTo(3.607);
  expect(perch[14] / k).toBeCloseTo(0.775);
  expect(perch[13]).toBeLessThan(rail.max[1]);
  expect(W.cast(0, false, "jul").L.some(([name]) => name === "lark")).toBe(false);
});

test("zoom and scan use the full plants, and the long view uses one lower-detail range per part", () => {
  const { meta } = mesh("dec");
  const parts = meta.parts.map((p) => ({ ...p, off: [0, 0, 0] }));
  const noop = vi.fn();
  const log = [];
  const gl = new Proxy(
    {
      drawElements(_mode, count, _type, offset) {
        log.push([offset / 4, count]);
      },
    },
    { get: (o, key) => o[key] ?? noop },
  );
  const shader = { u: {} };
  const engine = Object.assign(Object.create(P.Engine.prototype), {
    states: { dec: { parts, meta, mask: true } },
    day: shader,
    dryTrees: shader,
    cutPaint: shader,
    gl,
    bind: noop,
    eyes: noop,
    blow: noop,
    back: noop,
    coverage: () => ({ size: 1024 }),
  });
  const survey = parts.map((p) => [p.start, p.count]);
  const near = parts.filter((p) => p.name !== "drifts").map((p) => [p.start, p.count]);
  expect(near.length).toBe(survey.length - 1);
  const far = parts.map((p) => p.distant ?? p).map((p) => [p.start, p.count]);
  expect(near).not.toEqual(far);
  const cam = { eye: [2.5, -6, 2], t: 3 };
  engine.draw("dec", cam);
  expect(log.splice(0)).toEqual(far);
  engine.draw("dec", { ...cam, eye: [2.5, 1, 2] });
  expect(log.splice(0)).toEqual(near);
  engine.draw("dec", cam, { cov: "scan" });
  expect(log.splice(0)).toEqual(survey);
  engine.draw("dec", { ...cam, eye: [2.5, 1, 2] }, { cov: "scan" });
  expect(log.splice(0)).toEqual(near);
  engine.draw("dec", cam, { pov: 1 });
  expect(log.splice(0)).toEqual(near);
  engine.paint("dec", "scan", [0, 0, 0], { rad: [1, 1], amt: [1, 1] });
  expect(log).toEqual([[0, meta.full]]);
});

test.each([true, false])(
  "hand scan has a continuous round on level ground, reverse %s",
  async (back) => {
    await import("./drone.js");
    const p = mesh("dec").meta.parts.map((p) => ({ ...p, off: [0, 0, 0] }));
    const path = P.Drone.walk({ states: { dec: { parts: p } } }, W, back);
    expect(path.spots.length).toBeGreaterThan(1);
    let last,
      nearest = Infinity;
    for (let tick = 0; tick <= Math.ceil(path.pl.all * 30); tick++) {
      const [x, y] = path.pl.at(tick / 30).p;
      if (last && Math.hypot(x - last[0], y - last[1]) > 0.08 * W.k)
        throw Error("walk has a discontinuity");
      if (W.sim.blocked(x, y, 0.24 * W.k) || W.sim.heightAt(x, y) !== 0)
        throw Error("scan crossed closed or uneven ground");
      for (const at of [W.sim.pickup, W.sim.collection])
        nearest = Math.min(nearest, Math.hypot(x - at[0], y - at[1]) / W.k);
      last = [x, y];
    }
    expect(nearest).toBeGreaterThanOrEqual(1.2);
  },
);

test("a machine on the gentle grade carries its eye, marker and grips with it", () => {
  let body, eye;
  const noop = vi.fn();
  const kit = {
    E: { states: { sim: { parts } }, draw: noop },
    split: (list) => [list, []],
    blobs: noop,
    shade: noop,
    ring: noop,
    draw: (_, list) => {
      body = list[0][1][14];
    },
    cone: (_, p) => {
      eye = p[2];
    },
  };
  const bot = new P.Sim(kit, "sim");
  bot.pick("look");
  const measure = (p) => {
    bot.m.p = p;
    bot.draw({});
    const wrist = bot.near([p[0], p[1], 0.6]);
    expect(bot.own(wrist)[2]).toBeCloseTo(0.6);
    const crate = bot.heldBox(P.T(p[0], p[1], 0.6));
    return [body, eye, bot.top[2], wrist[2], crate[14]];
  };
  const level = measure(W.sim.pickup);
  const slope = [6 * W.k, 7.26 * W.k];
  expect(W.sim.blocked(...slope, 0.25 * W.k)).toBe(false);
  const rise = W.sim.heightAt(...slope);
  expect(rise).toBeGreaterThan(0);
  measure(slope).forEach((z, i) => expect(z - level[i]).toBeCloseTo(rise, 6));
});

test("the route ribbon samples both edges of a sloping track", () => {
  let track;
  const E = {
    gl: {},
    lines: (_, points) => {
      track = points;
    },
  };
  const path = [
    [6 * W.k, 7 * W.k],
    [6.25 * W.k, 7.4 * W.k],
  ];
  P.Kit.prototype.band.call({ E }, {}, path, 0.02, [1, 1, 1], 1);
  expect(track.length).toBe(24);
  for (let i = 0; i < track.length; i += 4) {
    const [x, y, z] = track.slice(i, i + 3);
    expect(z).toBeCloseTo(W.sim.heightAt(x, y) + 0.0225, 6);
  }
});

test.each(["dec", "sim"])("only the wide view of %s adds flat flower groups", (date) => {
  const { meta, geometry } = mesh(date);
  const triangles = new Uint32Array(geometry.slice(meta.verts * 10));
  const uv = new Uint16Array(geometry, meta.verts * 6, meta.verts * 2);
  let cards = 0;
  for (const p of meta.parts) {
    const head = triangles.subarray(p.start, p.start + p.count);
    const sheet = (v) => {
      const u = (uv[2 * v] * 2048) / 65535;
      return (uv[2 * v + 1] * 2048) / 65535 >= 1824 && u < 1408 && Math.floor(u / 8) % 16 >= 14;
    };
    if (p.name === "drifts") {
      expect(head.every(sheet)).toBe(true);
      expect(p.distant.count).toBeGreaterThan(0);
      cards += p.count;
    } else expect(head.some(sheet), p.name).toBe(false);
  }
  expect(cards).toBeGreaterThan(0);
  expect(meta.parts.find((p) => p.name === "flowers").count).toBeGreaterThan(cards);
});

test("the GPU keeps both detail levels while depth and area sampling use the main surface once", () => {
  const { meta, geometry } = mesh("dec");
  const noop = vi.fn(),
    bufferData = vi.fn();
  const gl = new Proxy({ bufferData }, { get: (o, key) => o[key] ?? noop });
  const engine = Object.assign(Object.create(P.Engine.prototype), { states: {}, gl, tex: noop });
  const state = engine.addState("dec", { ...meta, sprigs: false }, geometry, null, 2048);
  expect(bufferData.mock.calls.at(-1)[1].length).toBe(meta.idx);
  expect(state.meta.idx).toBe(meta.full);
  expect(state.idxData.length).toBe(meta.full);
  expect(state.idxData.byteLength).toBeLessThan(state.idxData.buffer.byteLength);
});
