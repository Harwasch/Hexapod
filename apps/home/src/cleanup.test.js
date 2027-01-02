import { afterAll, beforeAll, test, expect, vi } from "vitest";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { decode } from "./mesh.js";

const mesh = (name) =>
  decode(new Uint8Array(gunzipSync(readFileSync("models/cleanup/" + name + ".mesh"))).buffer);
let P, W, parts;
beforeAll(async () => {
  vi.stubGlobal("window", {});
  await import("./place.js");
  await import("./twin.js");
  await import("./drone.js");
  await import("./places/cleanup.js");
  P = window.Place;
  W = P.use(P.PLACES.cleanup);
  parts = mesh("sim").meta.parts.map((p) => ({ ...p, off: [0, 0, 0] }));
});
afterAll(() => vi.unstubAllGlobals());

test("the mill loses its equipment, then the work zone, keeping one of four bays", () => {
  expect(W.days).toEqual(["2023", "2025", "Today"]);
  const walls = [];
  for (const date of ["mar", "jul", "dec", "sim"]) {
    const { meta, geometry } = mesh(date);
    const names = meta.parts.map((p) => p.name);
    for (const part of ["vessel", "bund", "gantry"])
      expect(names.includes(part)).toBe(date === "mar");
    for (const part of ["enclosure", "sampler", "sheet", "reclaimed", "salvage", "rubble"])
      expect(names.includes(part)).toBe(date === "jul");
    for (const part of ["well", "grape", "flowers", "drifts"])
      expect(names.includes(part)).toBe(date === "dec" || date === "sim");
    const wall = meta.parts.find((p) => p.name === "brickwork");
    walls.push(wall.max[0] - wall.min[0]);
    const index = new Uint32Array(geometry.slice(meta.verts * 10));
    expect(index.length).toBe(meta.idx);
    expect(meta.idx / 3).toBeLessThanOrEqual(200000);
    expect(meta.sprigs).toBe(true);
    let wide = 0;
    for (const p of meta.parts) {
      wide += (p.distant || p).count;
      if (!p.distant) continue;
      const near = new Set(index.slice(p.start, p.start + p.count));
      const { start, count } = p.distant;
      expect(start).toBeGreaterThanOrEqual(meta.full);
      expect(index.subarray(start, start + count).every((i) => near.has(i))).toBe(true);
    }
    expect(wide).toBeLessThan(meta.full);
  }
  expect(walls[2]).toBeLessThan(walls[0] / 3);
  expect(walls[3]).toBeCloseTo(walls[2]);
});

test("the survey closes the masonry, casing, posts and plantings to machines and dragged gear", () => {
  const { k, sim } = W;
  const { width, height, step, closed } = sim.ground;
  expect([width, height, closed.length]).toEqual([130, 120, 15600]);
  expect(step / k).toBeCloseTo(0.1);
  expect(
    parts
      .filter((p) => !sim.fixed.includes(p.name))
      .map((p) => p.name)
      .sort(),
  ).toEqual([...sim.obstacles].sort());
  const well = parts.find((p) => p.name === "well");
  for (const n of ["well", "brickwork"]) {
    const p = parts.find((q) => q.name === n);
    for (let x = p.min[0]; x < p.max[0]; x += step)
      for (let y = p.min[1]; y < p.max[1]; y += step)
        if (!sim.blocked(x, y, 0.001)) throw Error(n + " open");
  }
  for (const n of sim.obstacles) {
    const p = parts.find((q) => q.name === n);
    expect(sim.canPlace(p, 0, 0, parts), n).toBe(true);
    expect(sim.canPlace(p, well.min[0] - p.min[0], well.min[1] - p.min[1], parts)).toBe(false);
    expect(sim.canPlace(p, 0, k * 3.5, parts)).toBe(false);
  }
  const cooler = parts.find((q) => q.name === "cooler");
  expect(sim.canPlace(cooler, ...sim.block.by, parts)).toBe(true);
  const other = parts.find((q) => q.name === "case");
  expect(
    sim.canPlace(cooler, other.min[0] - cooler.min[0], other.min[1] - cooler.min[1], parts),
  ).toBe(false);
});

test.each(["look", "carry", "tidy", "clean"])("%s finishes on the mown ground", (job) => {
  const robot = new P.Sim({ E: { states: { sim: { parts } } } }, "sim");
  robot.pick(job);
  for (let i = 0; i < 15000 && robot.phase !== "done"; i++) {
    robot.step(1 / 30);
    const [x, y] = robot.m.p;
    if (W.sim.blocked(x, y, 0.001) || W.sim.heightAt(x, y) !== 0)
      throw Error("off path at " + robot.m.p);
  }
  expect(robot.phase).toBe("done");
  if (job === "tidy") expect(robot.n).toBe(W.sim.toys.length);
  if (job === "look") expect(robot.n).toBe(W.sim.stops.length);
});

test("the scan stays on the level approach, clear of the equipment and technician", () => {
  const { k, sim } = W;
  const staticParts = mesh("dec").meta.parts.filter((p) => sim.obstacles.includes(p.name));
  for (const back of [true, false]) {
    const { pl } = P.Drone.walk({}, W, back);
    for (let i = 0; i <= pl.all * 30; i++) {
      const [x, y] = pl.at(i / 30).p;
      if (sim.blocked(x, y, 0.24 * k) || sim.heightAt(x, y) !== 0) throw Error("walk leaves apron");
      for (const p of staticParts) {
        const gap = Math.hypot(
          Math.max(p.min[0] - x, 0, x - p.max[0]),
          Math.max(p.min[1] - y, 0, y - p.max[1]),
        );
        if (gap < 0.24 * k) throw Error("walk at " + [x / k, y / k] + " reaches " + p.name);
      }
      if (Math.hypot(x / k - 7.55, y / k - 5.87) < 0.62) throw Error("walk reaches technician");
    }
  }
});

test.each(["jul", "dec"])(
  "%s boots, wrists and instruments track their sockets throughout a loop",
  (day) => {
    const { k } = W,
      kit = mesh("gear").meta.parts;
    const rest = W.cast(0, false, day);
    const tools = day === "jul" ? ["probe", "meter"] : ["flask", "wand"];
    const boots = rest.L.filter(([name]) => name.endsWith("boot"));
    expect(boots).toHaveLength(2);
    expect(rest.L.some(([name]) => name === "lark")).toBe(day === "dec");
    const lengths = {
      sleeve: [0.318, 0.318],
      fore: [0.294, 0.294],
      thigh: [0.448, 0.437],
      calf: [0.426, 0.408],
    };
    for (let i = 0; i < rest.all * 30; i++) {
      const t = i / 30,
        pose = W.cast(t, false, day),
        loop = W.cast(t + rest.all, false, day);
      let held = 0;
      for (const [j, [name, m]] of pose.L.entries()) {
        if (!kit[name] || !m.every((u, l) => Math.abs(u - loop.L[j][1][l]) < 1e-6))
          throw Error(name + " failed loop");
        const bone = lengths[name.slice(5)];
        if (bone && Math.abs((Math.hypot(m[8], m[9], m[10]) * bone[0]) / k - bone[1]) > 1e-6)
          throw Error("extended " + name);
        if (name.endsWith("boot") && (m[14] !== 0 || m.some((u, l) => u !== rest.L[j][1][l])))
          throw Error("sliding boot");
        if (tools.includes(name)) {
          const [glove, grip] = pose.L[j + 1];
          if (!glove.startsWith("glove") || !grip.every((u, l) => u === m[l]))
            throw Error("grip " + name);
          held++;
        }
      }
      if (held !== 2) throw Error("missing tool");
      if (day === "dec") {
        const hoses = pose.L.filter(([name]) => name === "hose");
        let p = [8.42 * k, 5.86 * k, 0.995 * k];
        for (const [, m] of hoses) {
          if (P.V.len(P.V.sub(p, P.at(m, [0, 0, 0]))) > 1e-6) throw Error("open line");
          p = P.at(m, [0, 0, 1]);
        }
        const wand = pose.L.find(([n]) => n === "wand")[1];
        const flask = pose.L.find(([n]) => n === "flask")[1];
        const tip = P.at(wand, [0.191, 0, 0]);
        if (
          P.V.len(P.V.sub(P.at(wand, [-0.089, 0, 0]), p)) > 1e-6 ||
          Math.hypot(tip[0] - flask[12], tip[1] - flask[13]) > 1e-6 ||
          tip[2] < flask[14] + 0.094 * k
        )
          throw Error("sample line missed bottle");
      }
    }
  },
);
