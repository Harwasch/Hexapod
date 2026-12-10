import { describe, expect, it } from "vitest";

import { Follower } from "./follower";
import { CAP, LAG, Runway } from "./runway";

const DT = 1 / 60;

describe("follower", () => {
  it("trails a steady scroll by about the lag", () => {
    const f = new Follower({ lag: LAG, vmax: CAP });
    let target = 0;
    // A scroll that asks for authored speed (1 story s per s), well under the cap.
    for (let i = 0; i < 300; i++) {
      target += DT;
      f.step(DT, target);
    }
    // Within one 60 Hz frame of the lag.
    expect(Math.abs(target - f.x - LAG)).toBeLessThan(DT);
    expect(f.v).toBeCloseTo(1, 2);
  });

  it("never exceeds the cap, however far the target jumps", () => {
    const f = new Follower({ lag: LAG, vmax: CAP });
    let peak = 0;
    for (let i = 0; i < 60 * 20; i++) {
      const before = f.x;
      f.step(DT, 25);
      peak = Math.max(peak, (f.x - before) / DT);
    }
    expect(peak).toBeLessThanOrEqual(CAP + 1e-9);
    expect(peak).toBeGreaterThan(CAP * 0.99);
    expect(f.x).toBe(25);
  });

  it("settles on the target without overshoot, from a capped run", () => {
    const f = new Follower({ lag: LAG, vmax: CAP });
    let max = 0;
    for (let i = 0; i < 60 * 10; i++) {
      f.step(DT, 6);
      max = Math.max(max, f.x);
    }
    expect(max).toBeLessThanOrEqual(6);
    expect(f.step(DT, 6)).toBe(false);
  });

  it("stops when the scroll stops: no pace of its own", () => {
    const f = new Follower({ lag: LAG, vmax: CAP }, 3);
    expect(f.step(DT, 3)).toBe(false);
    expect(f.x).toBe(3);
  });

  it("plays every chapter in order on a fling, none faster than the cap", () => {
    const runway = new Runway(
      [
        { id: "opening", start: 0, frames: 1, hold: true },
        { id: "descent", start: 1, frames: 108, hold: false },
        { id: "chase", start: 109, frames: 216, hold: false },
        { id: "overview", start: 325, frames: 216, hold: false },
        { id: "map", start: 541, frames: 1, hold: true },
        { id: "end", start: 542, frames: 12, hold: false },
      ],
      24,
    );
    const f = new Follower({ lag: LAG, vmax: CAP });
    // One flick: the page lands past the stage within half a second.
    const order: string[] = [];
    const time = new Map<string, number>();
    for (let i = 0; i < 60 * 30; i++) {
      const u = Math.min(runway.length, (i * DT * runway.length) / 0.5);
      f.step(DT, runway.target(u));
      const id = runway.slice(f.x).id;
      if (order[order.length - 1] !== id) order.push(id);
      time.set(id, (time.get(id) ?? 0) + DT);
    }
    expect(order).toEqual(runway.slices.map((s) => s.id));
    for (const s of runway.slices.slice(0, -1)) {
      // On screen for at least its authored time over the cap (one frame of slack).
      expect(time.get(s.id) ?? 0).toBeGreaterThanOrEqual((s.t1 - s.t0) / CAP - DT);
    }
  });

  it("rewinds at the same cap when the scroll goes back", () => {
    const f = new Follower({ lag: LAG, vmax: CAP }, 20);
    let low = 0;
    for (let i = 0; i < 120; i++) {
      const before = f.x;
      f.step(DT, 0);
      low = Math.min(low, (f.x - before) / DT);
    }
    expect(low).toBeGreaterThanOrEqual(-CAP - 1e-9);
  });
});
