import { describe, expect, it } from "vitest";
import { MotionGate, Pacer, type Source } from "./pacer";

const DURATION = 12;
const RESTS = [0, 0.25, 0.47, 0.92, 1];
const FRAME = 1 / 60;

interface Event {
  at: number; // seconds
  source: Source;
  delta: number;
}

/** Runs a stream of input events through the gate and the pacer, frame by frame. */
function play(events: Event[], seconds: number, q0 = 0, dt = FRAME) {
  const gate = new MotionGate();
  const pacer = new Pacer({ duration: DURATION, rests: RESTS }, q0);
  const sorted = [...events].sort((a, b) => a.at - b.at);
  const trace: { t: number; q: number; v: number }[] = [];
  let i = 0;
  for (let t = 0; t <= seconds + 1e-9; t += dt) {
    while (i < sorted.length && (sorted[i]?.at ?? Infinity) <= t) {
      const e = sorted[i++];
      if (!e) break;
      const dir = gate.feed(e.source, e.delta, e.at * 1000);
      if (dir) pacer.input(dir);
    }
    pacer.step(dt);
    trace.push({ t, q: pacer.q, v: pacer.v });
  }
  return { pacer, trace };
}

/** Wheel events every `every` seconds of `delta` px, for `seconds`. */
const wheel = (from: number, seconds: number, every: number, delta: number): Event[] =>
  Array.from({ length: Math.floor(seconds / every) + 1 }, (_, k) => ({
    at: from + k * every,
    source: "wheel" as const,
    delta,
  }));

describe("scroll pacing: the pace does not depend on input speed", () => {
  it("advances a slow trackpad, a fast flick stream and a spun mouse wheel at the same rate", () => {
    const slow = play(wheel(0, 2, 1 / 60, 2), 2.0).pacer.q; // ~120 px/s
    const fast = play(wheel(0, 2, 1 / 60, 60), 2.0).pacer.q; // ~3600 px/s
    const mouse = play(wheel(0, 2, 0.08, 120), 2.0).pacer.q; // notches every 80 ms
    // Two seconds of movement at 1/12 per second, less the rise, plus the hold: about 0.17.
    for (const q of [slow, fast, mouse]) {
      expect(q).toBeGreaterThan(0.15);
      expect(q).toBeLessThan(0.2);
    }
    expect(Math.abs(fast - slow)).toBeLessThan(0.002);
    expect(Math.abs(mouse - slow)).toBeLessThan(0.01);
  });

  it("moves at exactly the pace while input lasts, whatever the step size", () => {
    for (const delta of [1, 8, 40, 400]) {
      const { trace } = play(wheel(0, 3, 1 / 60, delta), 3);
      const a = trace.find((f) => f.t >= 1);
      const b = trace.find((f) => f.t >= 2);
      expect(((b?.q ?? 0) - (a?.q ?? 0)) * DURATION).toBeCloseTo(1, 1);
    }
  });

  it("gives touch drags, keys and scrollbar drags the same pace", () => {
    const touch = play(
      Array.from({ length: 121 }, (_, k) => ({ at: k / 60, source: "touch" as const, delta: 3 })),
      2,
    ).pacer.q;
    const keys = play(
      Array.from({ length: 61 }, (_, k) => ({ at: k / 30, source: "key" as const, delta: 40 })),
      2,
    ).pacer.q;
    const bar = play(
      Array.from({ length: 121 }, (_, k) => ({ at: k / 60, source: "scroll" as const, delta: 25 })),
      2,
    ).pacer.q;
    expect(Math.abs(touch - keys)).toBeLessThan(0.01);
    expect(Math.abs(touch - bar)).toBeLessThan(0.002);
  });

  it("is frame-rate independent", () => {
    const at60 = play(wheel(0, 1.5, 1 / 60, 10), 3, 0, 1 / 60).pacer.q;
    const at120 = play(wheel(0, 1.5, 1 / 60, 10), 3, 0, 1 / 120).pacer.q;
    const at24 = play(wheel(0, 1.5, 1 / 60, 10), 3, 0, 1 / 24).pacer.q;
    expect(Math.abs(at60 - at120)).toBeLessThan(0.004);
    expect(Math.abs(at60 - at24)).toBeLessThan(0.01);
  });
});

describe("scroll pacing: direction, ease-out and rests", () => {
  it("reverses at the same pace when the input turns back", () => {
    const events = [...wheel(0, 2, 1 / 60, 10), ...wheel(2.05, 1.5, 1 / 60, -10)];
    const { trace } = play(events, 3.6, 0.5);
    const top = Math.max(...trace.map((f) => f.q));
    const reversing = trace.find((f) => f.t >= 3.2);
    expect(reversing?.v).toBeCloseTo(-1 / DURATION, 3);
    expect(trace.at(-1)?.q ?? 1).toBeLessThan(top);
    // The turn is smooth: no 60 Hz frame changes the velocity by more than a third of the pace.
    for (let k = 1; k < trace.length; k++) {
      const dv = Math.abs((trace[k]?.v ?? 0) - (trace[k - 1]?.v ?? 0));
      expect(dv).toBeLessThan(1 / DURATION / 3);
    }
  });

  it("eases out to a stop with no overshoot or jolt once input stops", () => {
    // Starts well clear of every rest point.
    const { trace, pacer } = play(wheel(0, 1, 1 / 60, 20), 4, 0.6);
    const released = trace.filter((f) => f.t > 1.3);
    for (let k = 1; k < released.length; k++) {
      const a = released[k - 1];
      const b = released[k];
      if (!a || !b) continue;
      expect(b.v).toBeLessThanOrEqual(a.v + 1e-9); // only slows down
      expect(b.v).toBeGreaterThanOrEqual(0); // never runs back
    }
    expect(pacer.v).toBe(0);
    expect(pacer.moving).toBe(false);
    // It carried on past the last input by about pace x glide, then stopped.
    const lastInput = trace.find((f) => f.t >= 1.22)?.q ?? 0;
    expect(pacer.q - lastInput).toBeGreaterThan(0.01);
    expect(pacer.q - lastInput).toBeLessThan(0.05);
  });

  it("glides onto a chapter's rest point when it stops near one", () => {
    // Driven to stop a little short of the 0.47 rest: it settles exactly on it.
    const { pacer } = play(wheel(0, 0.9, 1 / 60, 20), 4, 0.36);
    expect(pacer.q).toBe(0.47);
    // Overshooting a rest slightly lands back on it, the same glide from the other side.
    const over = play(wheel(0, 0.6, 1 / 60, 20), 4, 0.845).pacer;
    expect(over.q).toBe(0.92);
    // But a nudge away from a rest is never pulled back onto it.
    const nudge = play([{ at: 0, source: "wheel", delta: 100 }], 3, 0.25).pacer;
    expect(nudge.q).toBeGreaterThan(0.26);
  });

  it("stops where it is when no rest point is near", () => {
    const { pacer } = play(wheel(0, 0.6, 1 / 60, 20), 4, 0.62);
    expect(RESTS.every((r) => Math.abs(r - pacer.q) > 0.045)).toBe(true);
    expect(pacer.moving).toBe(false);
  });

  it("one mouse notch nudges the story a little and settles", () => {
    const { pacer } = play([{ at: 0, source: "wheel", delta: 100 }], 3, 0.6);
    expect(pacer.q - 0.6).toBeGreaterThan(0.015);
    expect(pacer.q - 0.6).toBeLessThan(0.05);
    expect(pacer.moving).toBe(false);
  });

  it("plays on by itself outside the pinned stage, at the same pace, and stops at the end", () => {
    const pacer = new Pacer({ duration: DURATION, rests: RESTS }, 0.5);
    pacer.auto = 1;
    for (let t = 0; t < 1; t += FRAME) pacer.step(FRAME);
    expect(pacer.v).toBeCloseTo(1 / DURATION, 3);
    for (let t = 0; t < 10; t += FRAME) pacer.step(FRAME);
    expect(pacer.q).toBe(1);
    expect(pacer.auto).toBe(0);
  });
});

describe("motion gate", () => {
  it("counts a trackpad flick but not its inertial tail", () => {
    const gate = new MotionGate();
    const flick = [4, 20, 60, 90, 70, 50, 35, 24, 16, 11, 8, 6, 4, 3, 2, 1, 1];
    const counted = flick.map((d, k) => gate.feed("wheel", d, k * 16));
    expect(counted.slice(0, 10).every((d) => d === 1)).toBe(true);
    expect(counted.slice(-5).every((d) => d === 0)).toBe(true);
  });

  it("counts every step of a steady slow scroll, and a new gesture after a pause", () => {
    const gate = new MotionGate();
    for (let k = 0; k < 30; k++) expect(gate.feed("wheel", 1 + (k % 3), k * 16)).toBe(1);
    gate.feed("wheel", 120, 1000);
    expect(gate.feed("wheel", 2, 1400)).toBe(1); // a gap: a fresh gesture
  });

  it("reads direction from the sign and lets the wheel govern its own scroll echo", () => {
    const gate = new MotionGate();
    expect(gate.feed("wheel", -30, 0)).toBe(-1);
    expect(gate.feed("scroll", -30, 50)).toBe(0);
    expect(gate.feed("scroll", -30, 600)).toBe(-1);
    expect(gate.feed("key", 40, 700)).toBe(1);
  });

  it("counts every scroll while a finger is down, and gates the momentum after it lifts", () => {
    const gate = new MotionGate();
    gate.touch(true);
    for (let k = 0; k < 10; k++) expect(gate.feed("scroll", 30 + k, k * 16)).toBe(1);
    gate.touch(false);
    expect(gate.feed("scroll", 25, 176)).toBe(1);
    expect(gate.feed("scroll", 1, 300)).toBe(0);
  });
});
