import { beforeAll, afterAll, expect, test, vi } from "vitest";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { decode } from "./mesh.js";

const noop = () => undefined;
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

test("the cut soil is outside camera coverage even when the surface is live", () => {
  const parts = load("dec").meta.parts.map((p) => ({ ...p, off: [0, 0, 0] }));
  const drawn = {};
  let mix;
  const gl = new Proxy(
    {
      uniform1f(name, value) {
        if (name === "live") mix = value;
      },
      drawElements(_mode, _count, _type, offset) {
        drawn[parts.find((p) => p.start * 4 === offset).name] = mix;
      },
    },
    { get: (o, n) => o[n] ?? noop },
  );
  const engine = Object.assign(Object.create(P.Engine.prototype), {
    states: { dec: { parts, mask: true } },
    gl,
    trees: { u: { live: "live" } },
    bind: noop,
    eyes: noop,
    blow: noop,
  });
  engine.draw("dec", { eye: [2.5, -1, 3] }, { live: { mix: 1 } });
  expect(drawn.section).toBe(0);
  expect(drawn.rug).toBe(1);
  expect(drawn.water).toBe(1);
});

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
  expect(load("gear").meta.rimLight).toBe(true);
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

test("moving a prop respects work, closed banks and keep-outs", () => {
  for (const p of parts.filter((p) => W.sim.obstacles.includes(p.name))) {
    expect(W.sim.canPlace(p, 0, 0, parts), p.name).toBe(true);
    expect(W.sim.canPlace(p, 0, 2, parts)).toBe(false);
    const [x, y] = W.sim.work[4].at;
    expect(
      W.sim.canPlace(p, x - (p.min[0] + p.max[0]) / 2, y - (p.min[1] + p.max[1]) / 2, parts),
    ).toBe(false);
  }
});
test("a pick sees through the holes in a shoot and ignores removed work", () => {
  const engine = Object.create(P.Engine.prototype);
  const part = {
    name: "shoot",
    start: 0,
    count: 3,
    min: [0, 0, 0],
    max: [1, 1, 0],
    off: [0, 0, 0],
  };
  const mask = new Uint8Array(512 * 512 * 4);
  const state = {
    mask,
    parts: [part],
    lo: [0, 0, 0],
    sz: [1, 1, 1],
    idxData: [0, 1, 2],
    posData: [0, 0, 0, 65535, 0, 0, 0, 65535, 0],
    uvData: [1, 1825, 7, 1825, 1, 1831].map((x) => (x * 65535) / 2048),
  };
  engine.states = { dec: state };
  const pick = () => engine.hit("dec", [0.25, 0.25, 1], [0, 0, -1]);
  expect(pick()).toBeNull();
  mask[4 * (32 + 512 * 32)] = 255;
  expect(pick()?.part).toBe(part);
  part.hidden = true;
  expect(pick()).toBeNull();
});
test("leaf mipmaps retain the area of a broken silhouette", () => {
  const engine = Object.create(P.Engine.prototype);
  const mask = new Uint8Array(512 * 512 * 4);
  // Every second 2 x 2 cell contains two leaves and a third contains one.
  for (let y = 0; y < 512; y += 2)
    for (let x = 0; x < 512; x += 2) {
      if (x % 4 === 0) mask[(y * 512 + x) * 4] = mask[(y * 512 + x + 1) * 4] = 184;
      else if (y % 4 === 0) mask[(y * 512 + x) * 4] = 179;
    }
  let first;
  engine.tex = () => ({});
  engine.gl = {
    texParameteri: noop,
    texImage2D(_, level, _format, w, h, _b, _f, _t, data) {
      if (level === 1) first = data;
    },
  };
  engine.leafTexture(mask);
  expect(first[0]).toBeGreaterThanOrEqual(73);
  expect(first[4]).toBeLessThan(73);
  expect(first[(256 + 1) * 4]).toBeLessThan(73);
});
test("the small crown groups the blades and leaves adjacent tiles empty", () => {
  const engine = Object.create(P.Engine.prototype);
  const mask = new Uint8Array(512 * 512 * 4);
  // A broken shoot with a gap eight pixels wide across its middle.
  for (let y = 16; y < 112; y++)
    for (let x = 24; x < 104; x++) if (x < 56 || x >= 64) mask[(512 * y + x) * 4] = 192;
  let far;
  engine.tex = noop;
  engine.gl = {
    texParameteri: noop,
    texImage2D(_, level, _format, w, h, _b, _f, _t, data) {
      if (w === 64) far = data;
    },
  };
  engine.leafTexture(mask);
  expect(far[4 * (64 * 7 + 7)]).toBeGreaterThan(0);
  expect(far[4 * (64 * 7 + 16)]).toBe(0);
});

test("scan painting retains a narrow leaf below the resolution of the coverage map", () => {
  const engine = Object.create(P.Engine.prototype);
  const mask = new Uint8Array(512 * 512 * 4);
  for (let y = 40; y < 46; y++) mask[4 * (42 + 512 * y)] = 180;
  let coarse;
  engine.tex = noop;
  engine.gl = {
    texParameteri: noop,
    texImage2D(_, level, _format, w, h, _b, _f, _t, data) {
      if (w === 16) coarse = data;
    },
  };
  engine.leafTexture(mask);
  // Red is the visible silhouette. Green records the footprint of the leaf,
  // even in the 4x4 tile used to paint the scan.
  expect(coarse[4 * (1 + 16) + 1]).toBe(255);
  expect(coarse[4 * (2 + 16) + 1]).toBe(0);
  expect(coarse[4 * (1 + 16)]).toBeLessThan(73);
});

test("both handles stay in the gloves and the planted foot stays still", () => {
  const { meta } = load("gear");
  const bin = ((meta.hi - meta.lo) * W.k) / 65535;
  const poses = (t, name) =>
    W.cast(t)
      .L.filter((q) => q[0] === name)
      .map((q) => q[1]);
  for (let i = 0; i < 16 * 30; i++) {
    const c = W.cast(i / 30);
    const tray = c.L.find((q) => q[0] === "seedflat")[1];
    const hands = c.L.filter((q) => q[0].startsWith("glove")).slice(-2);
    hands.forEach(([, m], j) => {
      const handle = P.at(tray, [0, j ? 0.268 : -0.268, 0.101]);
      if (P.V.len(P.V.sub(handle, P.at(m, [0, 0, 0]))) > bin) throw Error("tray " + i);
    });
    const forearms = c.L.filter(([name]) => name.endsWith("fore"));
    c.L.filter(([name]) => name.startsWith("glove")).forEach(([, hand], j) => {
      const cuff = P.at(forearms[j][1], [0, 0, 0.254]);
      const leather = P.at(hand, [-0.038, j % 2 ? 0.019 : -0.019, 0.019]);
      // The gauntlet at 254 mm and the palm each have a 34 mm radius.
      if (P.V.len(P.V.sub(cuff, leather)) > 0.068 * W.k) throw Error("glove " + j + " at " + i);
    });
    const a = c.L.filter((q) => q[0] === "crew1boot");
    const b = poses((i + 1) / 30, "crew1boot");
    if (!a.some(([, m], j) => m[14] < 1e-6 && m.every((x, k) => Math.abs(x - b[j][k]) < 1e-6)))
      throw Error("sliding feet " + i);
  }
});

test("dates, work mesh and full gear fit the page and share the water datum", () => {
  const dates = ["mar", "jul", "dec", "sim"];
  const meshNames = [...dates, "gear"];
  const meshSizes = meshNames.map((name) => {
    const { meta } = load(name);
    expect(meta.idx / 3).toBeLessThanOrEqual(200000);
    if (name !== "gear") {
      const water = meta.parts.find((p) => p.name === W.water);
      // The complete interval for one 16-bit depth bin.
      const step = (meta.hi[2] - meta.lo[2]) / 65535;
      expect(Math.abs(water.min[2] + 0.44 * W.k)).toBeLessThan(step);
      expect(!!meta.sprigs).toBe(["dec", "sim"].includes(name));
    }
    return readFileSync("models/creek/" + name + ".mesh").length;
  });
  const atlasSizes = [...dates, "eve"].map((name) => {
    const image = readFileSync("models/creek/" + name + "-2048.webp");
    expect(image.length).toBeLessThanOrEqual(700000);
    expect(image.toString("ascii", 8, 12)).toBe("WEBP");
    return image.length;
  });
  expect([...meshSizes, ...atlasSizes].reduce((sum, size) => sum + size, 0)).toBeLessThanOrEqual(
    6000000,
  );
});

test("the crew work in both open reaches and wildlife returns today", () => {
  const names = (date) => W.cast(0, false, date).L.map(([name]) => name);
  expect(names("jul")).toContain("seedling");
  const flat = (date) => W.cast(0, false, date).L.find(([n]) => n === "seedflat")[1];
  expect(flat("jul")[12]).toBeGreaterThan(flat("dec")[12] + W.k);
  expect(names("jul")).not.toContain("wader");
  const today = names("dec");
  expect(today).toContain("wader");
  expect(today.filter((n) => n === "darner")).toHaveLength(4);
  expect(today.filter((n) => n === "wingpair")).toHaveLength(8);
  expect(today.indexOf("wader")).toBe(W.cast(0).shore);
});

test("separate water shadows retain the heron and insects in the colour pass", () => {
  const drawn = [],
    shaded = [];
  let dusk;
  const g = {
    meta: load("gear").meta,
    shade(_cam, list, _q, _sun, _room, plane) {
      shaded.push([plane, list.map(([n]) => n)]);
    },
    draw(_cam, list, { eve }) {
      dusk = eve;
      drawn.push(...list.map(([n]) => n));
    },
  };
  const kit = Object.assign(Object.create(P.Kit.prototype), {
    gear: g,
    meta: { parts: {} },
    blobs: noop,
    shade: noop,
    draw: noop,
  });
  const c = W.cast(0);
  kit.cast({}, c);
  expect(shaded[0][0]).toBe(0);
  expect(shaded[1][0]).toBe(c.waterline);
  expect(shaded[1][1]).toContain("wader");
  expect(drawn).toEqual(c.L.map(([n]) => n));
  kit.cast({}, c, { eve: 1 });
  expect(dusk).toBeGreaterThan(0);
  expect(dusk).toBeLessThan(1);
});

test("the carrier moves over the supporting foot", () => {
  // Halfway through steady outbound and return strides the ankle should
  // line up with the hip in the direction of travel.
  for (const t of [3.25, 4.25, 5.25, 11.25, 12.25, 13.25]) {
    const L = W.cast(t - 5).L;
    const boots = L.filter(([name]) => name === "crew1boot");
    const hip = L.find(([name]) => name === "crew1thigh")[1];
    const ankle = boots.find(([, m]) => m[14] < 0.00001)[1];
    expect(ankle[12]).toBeCloseTo(hip[12]);
  }
});

test("the carrier clears both soles even in the two turns", () => {
  // Sample the centre lines of two conservative 122 mm wide envelopes and check from
  // heel to toe. They never touch, even while crossing the step midpoint.
  let closest = Infinity,
    low = Infinity;
  const sole = Array.from({ length: 11 }, (_, i) => [-0.05 + 0.02 * i, 0, 0.054]);
  for (let i = 0; i < 960; i++) {
    const c = W.cast(i / 60);
    const boots = c.L.filter(([n]) => n === "crew1boot");
    const [left, right] = boots.map(([, m]) => sole.map((p) => P.at(m, p)));
    for (const a of left)
      for (const b of right) closest = Math.min(closest, P.V.len(P.V.sub(a, b)));
    for (const [, m] of boots)
      for (const x of [-0.1, 0.186]) low = Math.min(low, P.at(m, [x, 0, 0])[2]);
  }
  expect(closest).toBeGreaterThan(0.122 * W.k);
  expect(low).toBeGreaterThanOrEqual(0);
});

test("the long view keeps the survey intact and draws fewer triangles for the crowns and props", () => {
  const { meta, geometry } = load("dec");
  const index = new Uint32Array(geometry.slice(meta.verts * 10));
  let full = 0,
    far = meta.full;
  for (const p of meta.parts) {
    expect(p.start).toBe(full);
    full += p.count;
    if (!p.distant) continue;
    const near = new Set(index.subarray(p.start, full));
    const { start, count } = p.distant;
    expect(count).toBeGreaterThan(0);
    expect(count).toBeLessThan(p.count);
    expect(count % 3).toBe(0);
    // Opaque subsets use a prefix. The willows and equipment have
    // dedicated ranges so their original draw order stays intact.
    if (start === p.start) continue;
    expect(start).toBe(far);
    far += count;
    expect(
      index.subarray(start, far).every((i) => near.has(i)),
      p.name,
    ).toBe(true);
  }
  expect(meta.full).toBe(full);
  expect(far).toBe(meta.idx);
  for (const name of ["keep_01", "keep_03", "flat", "log", "stones", "roots", "sedges", "fringe"])
    expect(meta.parts.find((p) => p.name === name).distant, name).toBeDefined();
});

test("both people, the load and the bird have lighter distant and projected shapes", () => {
  const { parts } = load("gear").meta;
  for (const [name] of W.cast(0).L) {
    if (name === "wingpair") continue;
    for (const prefix of ["far_", "far_shadow_"]) {
      const range = parts[prefix + name];
      expect(range?.[1], prefix + name).toBeGreaterThan(0);
      expect(range[1]).toBeLessThan(parts[name][1]);
    }
  }
});

test("plain daylight keeps the creek flow and leaf masks, while near views and scans use the full indices", () => {
  const { meta } = load("dec");
  const parts = meta.parts.map((p) => ({ ...p, off: [0, 0, 0] }));
  let current,
    flow,
    blending,
    min = "mip",
    taps = 4;
  const draws = [];
  const gl = new Proxy(
    {
      BLEND: "blend",
      LINEAR: "linear",
      LINEAR_MIPMAP_LINEAR: "mip",
      enable(mode) {
        if (mode === this.BLEND) blending = true;
      },
      disable(mode) {
        if (mode === this.BLEND) blending = false;
      },
      texParameteri(_target, _key, filter) {
        min = filter;
      },
      texParameterf(_target, _key, n) {
        taps = n;
      },
      uniform2f(name, value) {
        if (name === "flow") flow = value;
      },
      drawElements(_mode, count, _type, offset) {
        draws.push([current, offset / 4, count, flow, taps, min, blending]);
      },
    },
    { get: (o, n) => o[n] ?? noop },
  );
  const shader = (name) => ({ name, u: { flow: "flow" } });
  const engine = Object.assign(Object.create(P.Engine.prototype), {
    states: { dec: { parts, mask: true, meta } },
    gl,
    aniso: {},
    trees: shader("full"),
    bank: shader("bank"),
    day: shader("leaves"),
    solid: shader("solid"),
    bind(_s, p) {
      current = p.name;
    },
    eyes: noop,
    blow: noop,
    coverage: () => ({}),
  });
  const cam = { eye: [2.5, -6, 2], t: 3 };
  const near = parts.map((p) => [p.start, p.count]);
  const far = parts.map((p) => p.distant ?? p).map((p) => [p.start, p.count]);
  const draw = (camera, opts) => {
    draws.length = 0;
    engine.draw("dec", camera, opts);
    expect(taps).toBe(4);
    expect(min).toBe("mip");
    expect(blending).toBe(true);
    return draws.map((d) => d.slice(1, 3));
  };
  expect(draw(cam)).toEqual(far);
  const part = (name) => draws[parts.findIndex((p) => p.name === name)];
  expect(part("water")[0]).toBe("bank");
  expect(part("water")[3]).toBe(1);
  expect(part("stones")[3]).toBe(3);
  expect(part("rug")[3]).toBe(2);
  expect(part("keep_01")[0]).toBe("leaves");
  expect(part("understory")[0]).toBe("leaves");
  expect(part("poppies")[0]).toBe("solid");
  expect(part("keep_01").slice(4)).toEqual([1, "linear", true]);
  expect(part("sedges").slice(4)).toEqual([1, "linear", false]);
  expect(part("poppies").slice(4)).toEqual([4, "mip", false]);
  expect(part("rug").slice(4)).toEqual([4, "mip", false]);
  expect(draw({ ...cam, eye: [2.5, 1, 2] })).toEqual(near);
  expect(draws.every((d) => d[4] === 4 && d[5] === "mip")).toBe(true);
  expect(draw(cam, { pov: 1 })).toEqual(near);
  for (const opts of [{ cov: "scan" }, { live: { mix: 1 } }]) {
    expect(draw(cam, opts)).toEqual(near);
    expect(draws.every(([program]) => program === "full")).toBe(true);
  }
  for (const opts of [{ dir: 1 }, { eve: 1 }]) {
    draw(cam, opts);
    expect(draws.every(([program]) => program === "full")).toBe(true);
  }
});

test("the three shadow layers keep full detail on zoom, including over water", () => {
  const meta = load("gear").meta;
  const log = [];
  const gl = new Proxy(
    {
      drawElements(_mode, count, _type, offset) {
        log.push([offset / 2, count]);
      },
    },
    { get: (o, n) => o[n] ?? noop },
  );
  const kit = Object.assign(Object.create(P.Kit.prototype), {
    E: { gl },
    meta,
    S: { a: {}, u: {} },
    P: { a: {}, u: {} },
  });
  kit.E.eyes = noop;
  for (const [name, m] of W.cast(0).L.filter(([n]) =>
    ["wader", "crew0chest", "seedflat"].includes(n),
  )) {
    for (const close of [true, false]) {
      const cam = { eye: [m[12], m[13], m[14] + (close ? 2 : 9)] };
      kit.shade(cam, [[name, m]], 1, W.sun, W.room, name === "wader" ? W.cast(0).waterline : 0);
      expect(log.splice(0)).toEqual(Array(3).fill(meta.parts[(close ? "" : "far_shadow_") + name]));
      kit.draw(cam, [[name, m]]);
      expect(log.splice(0)).toEqual([meta.parts[(close ? "" : "far_") + name]]);
    }
  }
});

test("depth, paint and CPU picking see only the complete survey", () => {
  const { meta, geometry } = load("dec");
  const counts = [];
  const uploaded = [];
  const gl = new Proxy(
    {
      bufferData(_target, data) {
        if (data instanceof Uint32Array) uploaded.push(data.length);
      },
      drawElements(_mode, count, _type, offset) {
        counts.push([offset, count]);
      },
    },
    { get: (o, n) => o[n] ?? noop },
  );
  const shader = { u: {} };
  const engine = Object.assign(Object.create(P.Engine.prototype), {
    states: {},
    gl,
    tex: noop,
    leafTexture: noop,
    bind: noop,
    coverage: () => ({}),
    cutPaint: shader,
  });
  const ctx = { drawImage: noop, getImageData: () => ({ data: new Uint8Array(512 * 512 * 4) }) };
  vi.stubGlobal("document", { createElement: () => ({ getContext: () => ctx }) });
  const s = engine.addState("dec", meta, geometry);
  expect(uploaded).toEqual([meta.idx]);
  expect(s.idxData.length).toBe(meta.full);
  const kit = Object.assign(Object.create(P.Kit.prototype), { E: engine, cutDepth: shader });
  kit.depthPass(s, {});
  engine.paint("dec", "scan", [0, 0, 0], { rad: [1, 1], amt: [1, 1] });
  expect(counts).toEqual([
    [0, meta.full],
    [0, meta.full],
  ]);
});
