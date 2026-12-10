import { describe, expect, it } from "vitest";
import { makePlan, pulledBy, roverAt, type RoverState } from "../world/plan";
import { heightAt } from "../world/terrain";
import { restoration } from "../usecases/restoration";
import * as r from "./rig";
import { fitFov, makeShot } from "./rig";

/** The restoration scenario's chapters and camera: the rig's first consumer. */
const BEATS = restoration.beats;
const timeAt = (q: number, tl: r.Timeline) => r.timeAt(q, tl, BEATS);
const chaseUntil = (p: ReturnType<typeof makePlan>) => r.chaseUntil(p, restoration.chaseUntilX);
const headlineAt = (q: number) => r.headlineAt(q, BEATS);
const hudAt = (q: number) => r.hudAt(q, BEATS);
const surveyAt = (q: number) => r.surveyAt(q, BEATS);
const surveyRadiusAt = (q: number) => r.surveyRadiusAt(q, BEATS);
const beaconAt = (q: number) => r.beaconAt(q, BEATS);
class Rig extends r.Rig {
  constructor(ground: (x: number, z: number) => number, end: RoverState) {
    super(ground, end, restoration.camera, BEATS);
  }
}

const plan = makePlan();
const tl = { chaseT: chaseUntil(plan), duration: plan.duration };

describe("hillside timeline", () => {
  it("holds the pass at rest until the chase, and ends it at the map", () => {
    expect(timeAt(0, tl)).toBe(0);
    expect(timeAt(BEATS.descend, tl)).toBe(0);
    expect(timeAt(BEATS.chase, tl)).toBeCloseTo(tl.chaseT, 6);
    expect(timeAt(BEATS.pull, tl)).toBe(tl.duration);
    expect(timeAt(1, tl)).toBe(tl.duration);
    expect(pulledBy(plan, timeAt(1, tl))).toBe(412);
  });

  it("chases the robot through a handful of pulls on row 0, slow enough to watch each", () => {
    expect(tl.chaseT).toBeGreaterThan(30);
    expect(tl.chaseT).toBeLessThan(60);
    const state = roverAt(plan, tl.chaseT, {} as RoverState);
    expect(state.row).toBe(0);
    const pulls = pulledBy(plan, tl.chaseT);
    expect(pulls).toBeGreaterThanOrEqual(5);
    // Story seconds per pull at the fixed pace: at least about 0.4 s each.
    const chaseSeconds = (BEATS.chase - BEATS.descend) * restoration.duration;
    expect(chaseSeconds / pulls).toBeGreaterThan(0.4);
  });

  it("is monotonic, with no jump in speed where the chase hands over to the pull-back", () => {
    let last = -1;
    for (let q = 0; q <= 1; q += 0.0005) {
      const t = timeAt(q, tl);
      expect(t).toBeGreaterThanOrEqual(last);
      last = t;
    }
    const h = 1e-5;
    const before = (timeAt(BEATS.chase, tl) - timeAt(BEATS.chase - h, tl)) / h;
    const after = (timeAt(BEATS.chase + h, tl) - timeAt(BEATS.chase, tl)) / h;
    expect(after / before).toBeGreaterThan(0.95);
    expect(after / before).toBeLessThan(1.05);
  });

  it("shows only the headline over the aerial and only the counters once on the ground", () => {
    expect(headlineAt(0)).toBe(1);
    expect(hudAt(0)).toBe(0);
    expect(headlineAt(BEATS.descend)).toBe(0);
    expect(hudAt(BEATS.descend + 0.02)).toBe(1);
    expect(surveyAt(BEATS.chase - 0.02)).toBe(0);
    expect(surveyAt(1)).toBeCloseTo(1, 6);
  });
});

describe("hillside quiet hold", () => {
  it("holds the finished map still for the last stretch before the price block", () => {
    expect(1 - BEATS.pull).toBeGreaterThanOrEqual(0.05);
    const end = roverAt(plan, tl.chaseT, {} as RoverState);
    const rig = new Rig(heightAt, end);
    const a = makeShot();
    const b = makeShot();
    const state = {} as RoverState;
    roverAt(plan, timeAt(BEATS.pull, tl), state);
    rig.shot(BEATS.pull, state, 1.6, a);
    roverAt(plan, timeAt(1, tl), state);
    rig.shot(1, state, 1.6, b);
    expect(a.pos.distanceTo(b.pos)).toBe(0);
    expect(a.look.distanceTo(b.look)).toBe(0);
    expect(a.fov).toBe(b.fov);
    expect(surveyAt(BEATS.pull)).toBe(surveyAt(1));
    expect(surveyRadiusAt(BEATS.pull)).toBe(surveyRadiusAt(1));
    expect(beaconAt(BEATS.pull)).toBe(0);
  });

  it("draws the map outward from the rover, starting as the chase ends", () => {
    expect(surveyAt(BEATS.chase)).toBeGreaterThan(0);
    expect(surveyRadiusAt(BEATS.chase)).toBeLessThan(20);
    expect(surveyRadiusAt(BEATS.pull)).toBeGreaterThan(160);
  });

  it("lights the rover's beacon over the descent only", () => {
    expect(beaconAt(0)).toBe(0);
    expect(beaconAt(BEATS.hold + 0.05)).toBe(1);
    expect(beaconAt(BEATS.chase)).toBe(0);
  });
});

describe("hillside camera", () => {
  it("opens the lens for a phone without changing a landscape frame", () => {
    expect(fitFov(30, 1.6, 0.8)).toBe(30);
    expect(fitFov(30, 2.2, 0.8)).toBe(30);
    const phone = fitFov(30, 390 / 844, 0.8);
    expect(phone).toBeGreaterThan(45);
    expect(phone).toBeLessThan(80);
  });

  it("stays above the grass and finite at every progress, on a phone and a desktop", () => {
    const end = roverAt(plan, tl.chaseT, {} as RoverState);
    const rig = new Rig(heightAt, end);
    const shot = makeShot();
    const state = {} as RoverState;
    for (const aspect of [390 / 844, 1440 / 900]) {
      for (let q = 0; q <= 1; q += 0.01) {
        roverAt(plan, timeAt(q, tl), state);
        rig.shot(q, state, aspect, shot);
        expect(Number.isFinite(shot.pos.x + shot.pos.y + shot.pos.z + shot.fov)).toBe(true);
        expect(shot.pos.y).toBeGreaterThanOrEqual(heightAt(shot.pos.x, shot.pos.z) + 0.44);
        expect(shot.fov).toBeGreaterThan(15);
        expect(shot.fov).toBeLessThan(80);
      }
    }
  });

  it("frames the rover in the chase: within a few metres, looking at it", () => {
    const end = roverAt(plan, tl.chaseT, {} as RoverState);
    const rig = new Rig(heightAt, end);
    const shot = makeShot();
    const state = {} as RoverState;
    const q = (BEATS.descend + BEATS.chase) / 2;
    roverAt(plan, timeAt(q, tl), state);
    rig.shot(q, state, 1.6, shot);
    const d = Math.hypot(shot.pos.x - state.x, shot.pos.z - state.z);
    expect(d).toBeGreaterThan(3);
    expect(d).toBeLessThan(8);
    expect(Math.hypot(shot.look.x - state.x, shot.look.z - state.z)).toBeLessThan(1);
  });
});
