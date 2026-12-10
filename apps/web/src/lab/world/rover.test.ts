import { Vector3 } from "three";
import { beforeAll, describe, expect, it } from "vitest";

import { makePlan, PULL_SECONDS, roverAt, type RoverState } from "./plan";
import { pinScale } from "./pins";
import { Slicer } from "./ground";
import {
  ARM,
  type ArmAngles,
  buildRover,
  buildRoverSliced,
  GRASP_HEIGHT,
  solveArm,
  triangleCount,
  wristOf,
} from "./rover";

beforeAll(() => {
  // jsdom has no 2D canvas; the rover skips its decals without one.
  HTMLCanvasElement.prototype.getContext = (() =>
    null) as typeof HTMLCanvasElement.prototype.getContext;
});

describe("solveArm", () => {
  it("round-trips through forward kinematics over the reach", () => {
    const a: ArmAngles = { yaw: 0, shoulder: 0, bend: 0 };
    for (let r = -0.6; r <= 1.5; r += 0.07) {
      for (let h = -0.7; h <= 0.8; h += 0.07) {
        const d = Math.hypot(r, h);
        if (d < Math.abs(ARM.L1 - ARM.L2) + 0.01 || d > ARM.L1 + ARM.L2 - 0.01) continue;
        solveArm(r, h, a);
        const w = wristOf(a);
        expect(Math.hypot(w.x - r, w.y - h)).toBeLessThan(1e-6);
        // Elbow up: the elbow is never below the line from shoulder to wrist.
        expect(a.bend).toBeGreaterThanOrEqual(0);
      }
    }
  });

  it("stays finite out of reach and at the shoulder", () => {
    const a: ArmAngles = { yaw: 0, shoulder: 0, bend: 0 };
    for (const [r, h] of [
      [0, 0],
      [5, -3],
      [-4, 0],
      [0.01, 0],
    ] as const) {
      solveArm(r, h, a);
      expect(Number.isFinite(a.shoulder) && Number.isFinite(a.bend)).toBe(true);
    }
  });
});

describe("rover", () => {
  const plan = makePlan();
  const rowPulls = plan.segments.filter((s) => s.kind === "pull" && s.row === 0);
  const rowEnd = plan.segments.find((s) => s.kind === "turn" && s.row === 0)?.t0 ?? 0;

  it("grips every row-0 plant within 2 cm", () => {
    const rover = buildRover("high");
    const state = {} as RoverState;
    const grasp = rover.object.getObjectByName("grasp");
    expect(grasp).toBeDefined();
    expect(rowPulls.length).toBeGreaterThan(20);
    const p = new Vector3();
    for (const seg of rowPulls) {
      if (seg.kind !== "pull") continue;
      const t = seg.t0 + PULL_SECONDS * 0.4;
      roverAt(plan, t, state);
      rover.update(state, plan, t, 0);
      rover.settle();
      grasp?.getWorldPosition(p);
      const target = plan.targets[seg.target];
      expect(target).toBeDefined();
      if (!target) continue;
      const miss = p.distanceTo(new Vector3(target.x, target.y + GRASP_HEIGHT, target.z));
      expect(miss, `target ${seg.target}`).toBeLessThan(0.02);
    }
  });

  it("stays finite over a scrub of row 0, and carries each plant out", () => {
    for (const tier of ["high", "low"] as const) {
      const rover = buildRover(tier);
      const state = {} as RoverState;
      const carried = new Set<number>();
      const dt = 1 / 30;
      for (let t = 0; t <= rowEnd + 3; t += dt) {
        roverAt(plan, t, state);
        const c = rover.update(state, plan, t, dt);
        if (c) {
          carried.add(c.target);
          expect(Number.isFinite(c.root.x + c.root.y + c.root.z + c.lean + c.scale)).toBe(true);
        }
      }
      rover.object.updateMatrixWorld(true);
      rover.object.traverse((o) => {
        expect(o.matrixWorld.elements.every(Number.isFinite), o.name).toBe(true);
      });
      expect(carried.size).toBe(rowPulls.length);
    }
  });

  it("builds the same rover a section at a time, yielding between sections", async () => {
    const slicer = new Slicer(0);
    let yields = 0;
    const now = slicer.step.bind(slicer);
    slicer.step = () => {
      yields++;
      return now();
    };
    for (const tier of ["high", "low"] as const) {
      const sliced = await buildRoverSliced(tier, slicer);
      const whole = buildRover(tier);
      expect(triangleCount(sliced.object)).toBe(triangleCount(whole.object));
      const names = (r: typeof whole) => {
        const out: string[] = [];
        r.object.traverse((o) => out.push(o.name));
        return out;
      };
      expect(names(sliced)).toEqual(names(whole));
    }
    expect(yields).toBeGreaterThanOrEqual(10);
  });

  it("pops pins with a short ease-out", () => {
    expect(pinScale(-0.1)).toBe(0);
    expect(pinScale(0)).toBe(0);
    expect(pinScale(0.4)).toBe(1);
    expect(pinScale(0.2)).toBeGreaterThan(0.8);
  });
});
