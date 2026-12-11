import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { makePlan, ROWS } from "../../../apps/web/src/lab/world/plan";
import { FOOT_R } from "../../../apps/web/src/lab/world/rover";
import { heightAt } from "../../../apps/web/src/lab/world/terrain";
import { fromBlender, quatToBlender, toBlender } from "./src/coords";
import { axisAngle, rotate } from "./src/quat";
import { CHAPTERS, chaseEnd, FPS, overviewClock } from "./src/schedule";
import { type Grid, useGrids } from "./src/terrain";
import { buildTimeline } from "./src/timeline";

// The film stands on the real terrain the exporter wrote into world.json (the site's cache is
// not needed: world.json carries its heights, exactly as Blender reads them).
const OUT = join(import.meta.dirname, "out");
const world = JSON.parse(readFileSync(join(OUT, "world.json"), "utf8")) as {
  terrain: { grids: Grid[] };
  oaks: { pos: number[]; radius: number }[];
  shrubs: { pos: number[]; scale: number }[];
  swath: { x0: number; x1: number; y0: number; y1: number };
};
useGrids(world.terrain.grids);
const plan = makePlan();
const tl = buildTimeline(plan);
const ground = (p: readonly number[]) => {
  const [x, , z] = fromBlender(p[0] ?? 0, p[1] ?? 0, p[2] ?? 0);
  return heightAt(x, z);
};

describe("coordinate transform", () => {
  it("maps engine (x, y, z) to Blender (x, -z, y) and back", () => {
    expect(toBlender(1, 2, 3)).toEqual([1, -3, 2]);
    expect(fromBlender(...toBlender(1, 2, 3))).toEqual([1, 2, 3]);
  });
  it("keeps the engine's heading as Blender's rotation about +z", () => {
    // Heading h faces engine (cos h, 0, -sin h): in Blender (cos h, sin h, 0).
    const h = 0.7;
    const q = axisAngle(0, 1, 0, h);
    const f = rotate(q, { x: 1, y: 0, z: 0 });
    const b = toBlender(f.x, f.y, f.z);
    expect(b[0]).toBeCloseTo(Math.cos(h), 12);
    expect(b[1]).toBeCloseTo(Math.sin(h), 12);
    const [w, , , z] = quatToBlender(q.x, q.y, q.z, q.w);
    expect(2 * Math.atan2(z, w)).toBeCloseTo(h, 12);
  });
  it("puts the sun low in the west-north-west", () => {
    expect(tl.sun.elevationDeg).toBeGreaterThan(15.5);
    expect(tl.sun.elevationDeg).toBeLessThan(17.5);
    // Compass bearing from north: WNW is 292.5 degrees.
    expect(tl.sun.azimuthDeg).toBeGreaterThan(270);
    expect(tl.sun.azimuthDeg).toBeLessThan(300);
  });
});

describe("chapters", () => {
  it("has the authored frame counts, in order, holds rendered once", () => {
    expect(tl.chapters.map((c) => [c.name, c.frames])).toEqual([
      ["opening", 1],
      ["descent", 84],
      ["chase", 204],
      ["overview", 216],
      ["map", 1],
      ["end", 24],
    ]);
    let start = 0;
    for (const c of tl.chapters) {
      expect(c.start).toBe(start);
      start += c.frames;
    }
    expect(tl.frames).toHaveLength(530);
    expect(tl.totals.renderedPerCrop).toBe(529);
    // Within the render budget of about 1,300 frames for both crops.
    expect(tl.totals.renderedPerCrop * 2).toBeLessThanOrEqual(1300);
  });
  it("keeps the durations the scroll design asks for", () => {
    const secs = Object.fromEntries(CHAPTERS.map((c) => [c.name, c.frames / FPS]));
    expect(secs.descent).toBeGreaterThanOrEqual(3);
    expect(secs.descent).toBeLessThanOrEqual(4);
    expect(secs.chase).toBeGreaterThanOrEqual(7);
    expect(secs.chase).toBeLessThanOrEqual(9);
    expect(secs.overview).toBe(9);
  });
  it("holds the map on the overview's last frame", () => {
    const map = tl.chapters.find((c) => c.name === "map");
    const last = tl.frames[(map?.start ?? 0) - 1];
    expect(map?.source).toBe(last?.f);
    expect(tl.frames[map?.start ?? 0]?.camera).toEqual(last?.camera);
  });
  it("shows two whole pulls in the chase, each at close to real speed", () => {
    const chase = tl.chapters.find((c) => c.name === "chase");
    const a = chase?.start ?? 0;
    const b = a + (chase?.frames ?? 0);
    const inChase = tl.pulls.filter((p) => p.reachStart >= a - 1 && p.end <= b);
    expect(inChase).toHaveLength(2);
    // A pull is 3.8 sim seconds: played at 1x to 1.3x so the reach, grip and lift read.
    for (const p of inChase) {
      const speed = tl.robot.pullSeconds / ((p.end - p.reachStart) / FPS);
      expect(speed).toBeGreaterThanOrEqual(1);
      expect(speed).toBeLessThanOrEqual(1.3);
    }
    expect(tl.clock.chase.pullRate).toBeLessThanOrEqual(1.3);
    // Walking between pulls may run faster, never slower than the pulls.
    expect(tl.clock.chase.walkRate).toBeGreaterThan(tl.clock.chase.pullRate);
  });
});

describe("robot", () => {
  it("keeps the root on the terrain in every frame", () => {
    for (const f of tl.frames) {
      const r = f.robot.root;
      expect(Math.abs((r[2] ?? 0) - ground(r))).toBeLessThan(1e-3);
      // Body centre over it at standing height, give or take the lean and the gait.
      const b = f.robot.body.pos;
      const h = (b[2] ?? 0) - ground(b);
      expect(h).toBeGreaterThan(0.12);
      expect(h).toBeLessThan(0.36);
    }
  });
  it("never slides a planted foot (world position constant through a stance)", () => {
    // Tolerance: 1e-4 m, the JSON's rounding; positions are computed exactly equal.
    const TOL = 1e-4;
    let stances = 0;
    for (let i = 1; i < tl.frames.length; i++) {
      const a = tl.frames[i - 1]?.robot.feet ?? [];
      const b = tl.frames[i]?.robot.feet ?? [];
      b.forEach((fb, k) => {
        const fa = a[k];
        if (!fa || !fa.planted || !fb.planted || fa.hold !== fb.hold) return;
        stances++;
        for (let c = 0; c < 3; c++)
          expect(Math.abs((fb.pos[c] ?? 0) - (fa.pos[c] ?? 0))).toBeLessThanOrEqual(TOL);
      });
    }
    expect(stances).toBeGreaterThan(1000);
  });
  it("plants feet on the ground", () => {
    for (const f of tl.frames)
      for (const foot of f.robot.feet)
        if (foot.planted)
          expect(Math.abs((foot.pos[2] ?? 0) - ground(foot.pos) - FOOT_R)).toBeLessThan(1e-3);
  });
  it("walks the chase in a tripod gait the eye can follow (at least 3 frames a swing)", () => {
    const chase = tl.frames.filter((f) => f.chapter === "chase");
    let swings = 0;
    for (let i = 1; i < chase.length; i++) {
      const a = chase[i - 1]?.robot.gait;
      const b = chase[i]?.robot.gait;
      if (a && b && a.standing !== b.standing) swings++;
    }
    const walking = chase.filter((f) => f.robot.gait.walking).length;
    expect(swings).toBeGreaterThan(10);
    expect(walking / swings).toBeGreaterThanOrEqual(3);
  });
});

describe("overview sweep", () => {
  const ov = overviewClock(plan, 216, chaseEnd(plan));
  it("plays the first rows at about 1 row/s, then eases up to 6-8 rows/s", () => {
    const first = ov.rows.findIndex((r) => r >= 3);
    // Three rows take about three seconds.
    expect(first / FPS).toBeGreaterThan(2.6);
    expect(first / FPS).toBeLessThan(4.2);
    expect(ov.peak).toBeGreaterThanOrEqual(6);
    expect(ov.peak).toBeLessThanOrEqual(8);
    // Rate rises (never dips) until the ease-out, and the sweep never runs backwards.
    const top = ov.rates.indexOf(Math.max(...ov.rates));
    for (let k = 1; k <= top; k++)
      expect(ov.rates[k] ?? 0).toBeGreaterThanOrEqual((ov.rates[k - 1] ?? 0) - 1e-9);
    for (let k = 1; k < ov.rows.length; k++)
      expect(ov.rows[k] ?? 0).toBeGreaterThanOrEqual(ov.rows[k - 1] ?? 0);
    expect(ov.rows.at(-1)).toBe(ROWS);
  });
  it("does not front-load the climb: the camera is still low after the first second", () => {
    const o = tl.chapters.find((c) => c.name === "overview");
    const at = (s: number) => tl.frames[(o?.start ?? 0) + Math.round(s * FPS) - 1];
    const height = (s: number) => {
      const p = at(s)?.camera.wide.pos ?? [0, 0, 0];
      return (p[2] ?? 0) - ground(p);
    };
    const top = height(9);
    expect(height(1)).toBeLessThan(top * 0.05);
    expect(height(4.5)).toBeGreaterThan(top * 0.2);
    expect(height(6.3)).toBeGreaterThan(top * 0.95);
  });
});

describe("overview camera", () => {
  const o = tl.chapters.find((c) => c.name === "overview");
  const start = o?.start ?? 0;
  const frames = tl.frames.slice(start - 1, start + (o?.frames ?? 0));
  const sub = (a: readonly number[], b: readonly number[]) =>
    [0, 1, 2].map((i) => (a[i] ?? 0) - (b[i] ?? 0));
  const len = (v: number[]) => Math.hypot(...v);
  for (const crop of ["wide", "tall"] as const) {
    it(`${crop}: never whip-pans (aim turns under 1.5 degrees a frame)`, () => {
      // Tracking the robot as it swept the rows turned the aim up to 8.6 degrees a frame.
      for (let i = 1; i < frames.length; i++) {
        const a = frames[i - 1]?.camera[crop];
        const b = frames[i]?.camera[crop];
        if (!a || !b) continue;
        const fa = sub(a.look, a.pos);
        const fb = sub(b.look, b.pos);
        const cos =
          ((fa[0] ?? 0) * (fb[0] ?? 0) +
            (fa[1] ?? 0) * (fb[1] ?? 0) +
            (fa[2] ?? 0) * (fb[2] ?? 0)) /
          (len(fa) * len(fb));
        expect((Math.acos(Math.min(1, cos)) * 180) / Math.PI).toBeLessThan(1.5);
      }
    });
    it(`${crop}: climbs without velocity spikes`, () => {
      const speed: number[] = [];
      for (let i = 1; i < frames.length; i++)
        speed.push(
          len(sub(frames[i]?.camera[crop].pos ?? [], frames[i - 1]?.camera[crop].pos ?? [])) * FPS,
        );
      // Speed changes by at most 5 m/s a frame (the climb peaks near 75 m/s), and rises to
      // one peak and falls (no second bump above 10% of it).
      for (let i = 1; i < speed.length; i++)
        expect(Math.abs((speed[i] ?? 0) - (speed[i - 1] ?? 0))).toBeLessThan(5);
      const peak = speed.indexOf(Math.max(...speed));
      for (let i = 1; i <= peak; i++)
        expect(speed[i] ?? 0).toBeGreaterThan((speed[i - 1] ?? 0) - 0.5);
      for (let i = peak + 1; i < speed.length; i++)
        expect(speed[i] ?? 0).toBeLessThan((speed[i - 1] ?? 0) + 0.5);
    });
  }
});

describe("counters", () => {
  it("end at 412 pulled and 3.2 acres, never counting down", () => {
    const last = tl.frames.at(-1);
    expect(last?.pulled).toBe(412);
    expect(last?.acresLabel).toBe("3.2");
    expect(last?.acres).toBeCloseTo(3.2025, 4);
    for (let i = 1; i < tl.frames.length; i++) {
      expect(tl.frames[i]?.pulled ?? 0).toBeGreaterThanOrEqual(tl.frames[i - 1]?.pulled ?? 0);
      expect(tl.frames[i]?.acres ?? 0).toBeGreaterThanOrEqual(tl.frames[i - 1]?.acres ?? 0);
    }
    const map = tl.frames.find((f) => f.chapter === "map");
    expect(map?.pulled).toBe(412);
    expect(map?.acresLabel).toBe("3.2");
  });
});

describe("the real terrain", () => {
  const near = world.terrain.grids.find((g) => g.name === "near");
  it("puts the swath on a real slope of believable steepness, rows along its contour", () => {
    const { x0, x1, y0, y1 } = world.swath;
    // Least-squares plane over the swath: z = a x + b y + c (2 m samples).
    let n = 0;
    let sx = 0;
    let sy = 0;
    let sz = 0;
    let sxx = 0;
    let syy = 0;
    let sxz = 0;
    let syz = 0;
    let steep = 0;
    for (let x = x0; x <= x1; x += 2)
      for (let y = y0; y <= y1; y += 2) {
        const z = ground([x, y, 0]);
        n++;
        sx += x;
        sy += y;
        sz += z;
        sxx += x * x;
        syy += y * y;
        sxz += x * z;
        syz += y * z;
        const g =
          Math.hypot(
            ground([x + 1, y, 0]) - ground([x - 1, y, 0]),
            ground([x, y + 1, 0]) - ground([x, y - 1, 0]),
          ) / 2;
        if (g > 0.35) steep++;
      }
    // The grid is symmetric about the swath centre, so x and y decouple.
    const a = (sxz - (sx * sz) / n) / (sxx - (sx * sx) / n);
    const b = (syz - (sy * sz) / n) / (syy - (sy * sy) / n);
    expect(b).toBeGreaterThan(0.1);
    expect(b).toBeLessThan(0.25);
    expect(Math.abs(a)).toBeLessThan(0.03);
    // Real ground rolls (a shoulder, a shallow swale): under 1% of it steeper than 35%.
    expect(steep / n).toBeLessThan(0.01);
    expect(near?.spacing).toBe(0.5);
  });
  it("keeps every oak and shrub off the swath", () => {
    const { x0, x1, y0, y1 } = world.swath;
    const gap = (p: readonly number[]) =>
      Math.hypot(
        Math.max(x0 - (p[0] ?? 0), (p[0] ?? 0) - x1, 0),
        Math.max(y0 - (p[1] ?? 0), (p[1] ?? 0) - y1, 0),
      );
    expect(world.oaks.length).toBeGreaterThan(100);
    for (const o of world.oaks) expect(gap(o.pos)).toBeGreaterThan(o.radius);
    for (const s of world.shrubs) expect(gap(s.pos)).toBeGreaterThan(s.scale);
  });
  for (const crop of ["wide", "tall"] as const)
    it(`${crop}: keeps every camera above the ground, and the aerials' view of the swath clear`, () => {
      for (const f of tl.frames) {
        const c = f.camera[crop];
        expect((c.pos[2] ?? 0) - ground(c.pos)).toBeGreaterThan(0.44);
        if (f.chapter !== "opening" && f.chapter !== "map") continue;
        // No ridge between the camera and its aim (the last 15% is the aim's own ground).
        for (let i = 1; i <= 85; i++) {
          const t = i / 100;
          const p = [0, 1, 2].map(
            (k) => (c.pos[k] ?? 0) + ((c.look[k] ?? 0) - (c.pos[k] ?? 0)) * t,
          );
          expect((p[2] ?? 0) - ground(p)).toBeGreaterThan(2);
        }
      }
    });
});

describe("export", () => {
  it("is deterministic and the committed timeline.json is the one this terrain gives", () => {
    const again = JSON.stringify(buildTimeline(makePlan()));
    expect(again).toBe(JSON.stringify(tl));
    const committed = readFileSync(join(OUT, "timeline.json"), "utf8");
    expect(committed).toBe(`${again}\n`);
  });
});
