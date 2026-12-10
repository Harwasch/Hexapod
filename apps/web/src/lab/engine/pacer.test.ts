import { describe, expect, it } from "vitest";
import { capAt, ceiling, FINISH, LEAD, MotionGate, Pacer, pageAt, type Source } from "./pacer";

const DURATION = 24;
const PACE = 1 / DURATION;
const RESTS = [0, 0.25, 0.47, 0.92, 1];
const FRAME = 1 / 60;

interface Event {
  at: number; // seconds
  source: Source;
  delta: number;
}

/** A page scrolling through a pinned section: px scrolled at time t, the runway, the screen. */
interface Scroll {
  at: (t: number) => number;
  range: number;
  screen: number;
}

/**
 * Runs a stream of input events through the gate and the pacer, frame by frame. `limit` is a
 * bare ceiling; `scroll` sets the ceiling and the page's pull the way story.ts does.
 */
function play(
  events: Event[],
  seconds: number,
  q0 = 0,
  dt = FRAME,
  limit: (t: number) => number = () => 1,
  scroll?: Scroll,
) {
  const gate = new MotionGate();
  const pacer = new Pacer({ duration: DURATION, rests: RESTS }, q0);
  const sorted = [...events].sort((a, b) => a.at - b.at);
  const trace: { t: number; q: number; v: number; cap: number }[] = [];
  let i = 0;
  for (let t = 0; t <= seconds + 1e-9; t += dt) {
    while (i < sorted.length && (sorted[i]?.at ?? Infinity) <= t) {
      const e = sorted[i++];
      if (!e) break;
      const dir = gate.feed(e.source, e.delta, e.at * 1000);
      if (dir) pacer.input(dir);
    }
    pacer.limit = limit(t);
    if (scroll) {
      const y = scroll.at(t);
      pacer.limit = ceiling(y, scroll.range, scroll.screen);
      pacer.page = pageAt(y, scroll.range, scroll.screen);
      pacer.screens = scroll.range / scroll.screen;
    }
    // The cap that holds for this step: the one at its start.
    const cap = pacer.cap;
    pacer.step(dt);
    trace.push({ t, q: pacer.q, v: pacer.v, cap });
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
    // Two seconds of movement at 1/24 per second, less the rise, plus the hold: about 0.09.
    for (const q of [slow, fast, mouse]) {
      expect(q).toBeGreaterThan(0.075);
      expect(q).toBeLessThan(0.1);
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
    expect(pacer.q - lastInput).toBeGreaterThan(0.005);
    expect(pacer.q - lastInput).toBeLessThan(0.025);
  });

  it("glides onto a chapter's rest point when it stops near one", () => {
    // Driven to stop a little short of the 0.47 rest: it settles exactly on it.
    const { pacer } = play(wheel(0, 0.9, 1 / 60, 20), 4, 0.4);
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
    expect(pacer.q - 0.6).toBeGreaterThan(0.008);
    expect(pacer.q - 0.6).toBeLessThan(0.03);
    expect(pacer.moving).toBe(false);
  });

  it("plays on by itself outside the pinned stage, at the same pace, and stops at the end", () => {
    const pacer = new Pacer({ duration: DURATION, rests: RESTS }, 0.5);
    pacer.auto = 1;
    for (let t = 0; t < 1; t += FRAME) pacer.step(FRAME);
    expect(pacer.v).toBeCloseTo(1 / DURATION, 3);
    for (let t = 0; t < 14; t += FRAME) pacer.step(FRAME);
    expect(pacer.q).toBe(1);
    expect(pacer.auto).toBe(0);
  });
});

/** The most the story moves in any one-second window of a trace (either way). */
function perSecond(trace: { t: number; q: number }[]): number {
  let worst = 0;
  let j = 0;
  for (let i = 0; i < trace.length; i++) {
    const a = trace[i];
    if (!a) continue;
    while (j < trace.length && (trace[j]?.t ?? Infinity) <= a.t + 1 + 1e-9) j++;
    for (let k = i; k < j; k++) worst = Math.max(worst, Math.abs((trace[k]?.q ?? 0) - a.q));
  }
  return worst;
}

/** A trackpad flick: a quick rise, then the momentum tail decaying over about a second. */
const flick = (at: number, peak: number): Event[] =>
  Array.from({ length: 70 }, (_, k) => ({
    at: at + k / 60,
    source: "wheel" as const,
    delta: Math.max(1, Math.round(k < 4 ? (peak * (k + 1)) / 4 : peak * Math.exp(-(k - 4) / 12))),
  }));

describe("scroll pacing: the pace is a hard cap", () => {
  const cases: [string, Event[], number][] = [
    // Five flicks back to back, each with its momentum tail, from mid-story.
    ["trackpad flicks with momentum", [0, 0.5, 1, 1.5, 2].flatMap((at) => flick(at, 160)), 0.3],
    // A spun wheel: 40 notches of 100 px, 15 ms apart.
    ["a mouse-wheel notch burst", wheel(0, 0.6, 0.015, 100), 0.3],
    // One enormous delta (a page-sized wheel event or a programmatic jump of the wheel).
    ["one huge wheel delta", [{ at: 0, source: "wheel", delta: 20000 }], 0.3],
    // Space or PageDown held down: key repeat at 30 Hz for 3 s.
    [
      "held PageDown",
      Array.from({ length: 90 }, (_, k) => ({ at: k / 30, source: "key" as const, delta: 800 })),
      0.3,
    ],
    // A phone fling: the finger moves 600 px in 120 ms, lifts, and the page coasts.
    [
      "a touch fling and its momentum",
      [
        ...Array.from({ length: 8 }, (_, k) => ({
          at: k / 60,
          source: "touch" as const,
          delta: 75,
        })),
        ...Array.from({ length: 90 }, (_, k) => ({
          at: 0.14 + k / 60,
          source: "scroll" as const,
          delta: Math.max(1, Math.round(80 * Math.exp(-k / 20))),
        })),
      ],
      0.3,
    ],
    // A stop just short of a rest point, so the glide onto it is the longest one there is.
    ["a long glide onto a rest point", wheel(0, 0.3, 1 / 60, 20), 0.418],
  ];

  for (const [name, events, q0] of cases) {
    it(`never moves faster than the pace: ${name}`, () => {
      for (const dt of [1 / 120, 1 / 60, 1 / 24, 0.25]) {
        const { trace } = play(events, 6, q0, dt);
        expect(perSecond(trace)).toBeLessThanOrEqual(PACE + 1e-9);
        for (let k = 1; k < trace.length; k++) {
          const a = trace[k - 1];
          const b = trace[k];
          if (!a || !b) continue;
          expect(Math.abs(b.q - a.q)).toBeLessThanOrEqual(PACE * dt + 1e-12);
          expect(Math.abs(b.v)).toBeLessThanOrEqual(PACE + 1e-12);
        }
      }
    });
  }

  it("does not let fast input accumulate: a burst moves the story no more than slow input", () => {
    const slow = play(wheel(0, 1, 1 / 60, 2), 5, 0.3).pacer.q;
    const burst = play(wheel(0, 1, 1 / 60, 400), 5, 0.3).pacer.q;
    expect(burst).toBeCloseTo(slow, 3);
  });

  it("plays on by itself at the capped pace too", () => {
    const pacer = new Pacer({ duration: DURATION, rests: RESTS }, 0.1);
    pacer.auto = 1;
    let q = pacer.q;
    for (let t = 0; t < 30; t += 0.25) {
      pacer.step(0.25);
      expect(pacer.q - q).toBeLessThanOrEqual(PACE * 0.25 + 1e-12);
      q = pacer.q;
    }
    expect(pacer.q).toBe(1);
  });
});

// A 1440 x 900 laptop and a 390 x 844 phone, with the restoration runways: 6.5 and 5.5
// screens of pinned scroll.
const LAYOUTS = [
  { name: "wide", screen: 900, range: 6.5 * 900 },
  { name: "tall", screen: 844, range: 5.5 * 844 },
] as const;

/** Trackpad flicks every 1.4 s, sized so the page averages `speed` px/s, with their tails. */
function trackpad(speed: number, seconds: number): { events: Event[]; at: (t: number) => number } {
  const shape = Array.from({ length: 70 }, (_, k) =>
    k < 4 ? (k + 1) / 4 : Math.exp(-(k - 4) / 12),
  );
  const total = shape.reduce((a, b) => a + b, 0);
  const events: Event[] = [];
  for (let start = 0; start < seconds; start += 1.4) {
    shape.forEach((share, k) =>
      events.push({ at: start + k / 60, source: "wheel", delta: (share * speed * 1.4) / total }),
    );
  }
  // The page moves by exactly the deltas sent so far.
  const at = (t: number) => events.reduce((y, e) => (e.at <= t + 1e-9 ? y + e.delta : y), 0);
  return { events, at };
}

/** Screens of scroll past the pinned section's end at which the story reached its final frame. */
function finishedAt(trace: { t: number; q: number }[], scroll: Scroll): number {
  const done = trace.find((f) => f.q >= 1);
  return done ? (scroll.at(done.t) - scroll.range) / scroll.screen : Infinity;
}

describe("scroll pacing: the cap rises with the page's lead", () => {
  it("is the pace near the page, about 1/10 at 1.5 screens, and never above 1/8", () => {
    expect(capAt(-2, PACE)).toBe(PACE);
    expect(capAt(0, PACE)).toBe(PACE);
    expect(capAt(0.5, PACE)).toBe(PACE);
    expect(capAt(1.5, PACE)).toBeGreaterThan(0.095);
    expect(capAt(1.5, PACE)).toBeLessThan(0.11);
    expect(capAt(2, PACE)).toBeCloseTo(1 / 8, 12);
    expect(capAt(50, PACE)).toBeCloseTo(1 / 8, 12);
    // Smooth: rises monotonically, with no corner where it leaves the pace or meets the top.
    let last = PACE;
    for (let lag = 0; lag <= 3; lag += 0.01) {
      const cap = capAt(lag, PACE);
      expect(cap).toBeGreaterThanOrEqual(last - 1e-15);
      expect(cap - last).toBeLessThan(0.0011);
      expect(cap).toBeLessThanOrEqual(1 / 8 + 1e-15);
      last = cap;
    }
    expect(capAt(0.51, PACE) - PACE).toBeLessThan(2e-5);
    expect(1 / 8 - capAt(1.99, PACE)).toBeLessThan(2e-5);
  });

  for (const lead of [0, 0.5, 1, 1.5, 2, 3]) {
    it(`holds the cap hard with the page ${lead} screens ahead, whatever the input`, () => {
      const { screen, range } = LAYOUTS[0];
      // The page's point `lead` screens ahead of the story's 0.3.
      const y0 = (0.3 + (lead * screen) / range) * (range - FINISH * screen);
      const scroll = { at: () => y0, range, screen };
      const bursts: Event[][] = [
        [0, 0.5, 1, 1.5, 2].flatMap((at) => flick(at, 160)),
        wheel(0, 0.6, 0.015, 100),
        [{ at: 0, source: "wheel", delta: 20000 }],
        [],
      ];
      for (const events of bursts) {
        for (const dt of [1 / 120, 1 / 60, 0.25]) {
          const { trace } = play(events, 4, 0.3, dt, undefined, scroll);
          for (let k = 1; k < trace.length; k++) {
            const a = trace[k - 1];
            const b = trace[k];
            if (!a || !b) continue;
            expect(b.q - a.q).toBeLessThanOrEqual(b.cap * dt + 1e-12);
            expect(b.q - a.q).toBeLessThanOrEqual((dt * 1) / 8 + 1e-12);
            expect(b.cap).toBeLessThanOrEqual(capAt(lead + 1e-9, PACE) + 1e-12);
          }
          expect(perSecond(trace)).toBeLessThanOrEqual(1 / 8 + 1e-9);
        }
      }
    });
  }

  it("moves at the calm pace when the page is near", () => {
    const { screen, range } = LAYOUTS[0];
    const y0 = 0.3 * (range - FINISH * screen);
    const { trace } = play(wheel(0, 3, 1 / 60, 10), 3, 0.3, FRAME, undefined, {
      at: () => y0 + 0.2 * screen,
      range,
      screen,
    });
    expect(perSecond(trace)).toBeLessThanOrEqual(PACE + 1e-9);
  });

  it("catches up with a page that ran ahead by itself, easing in and out", () => {
    const { screen, range } = LAYOUTS[0];
    // The page jumped 2 screens ahead and stopped; no input at all.
    const y0 = (0.3 + (2 * screen) / range) * (range - FINISH * screen);
    const { trace, pacer } = play([], 20, 0.3, FRAME, undefined, { at: () => y0, range, screen });
    expect(pacer.moving).toBe(false);
    // It closed in to about half a screen behind the page's point, and no further.
    expect(pacer.lag).toBeGreaterThan(0.45);
    expect(pacer.lag).toBeLessThan(0.75);
    // Smooth: no 60 Hz frame changes the speed by more than 1/100 per s.
    for (let k = 1; k < trace.length; k++) {
      expect(Math.abs((trace[k]?.v ?? 0) - (trace[k - 1]?.v ?? 0))).toBeLessThan(0.01);
    }
  });
});

describe("scroll pacing: the final frame comes while the stage is pinned", () => {
  for (const { name, screen, range } of LAYOUTS) {
    it(`never runs ahead of a slow scroll, and leaves no dead scroll (${name})`, () => {
      // Scrolling slowly, 80 px/s, the whole way: the input never stops, so the pace alone
      // would finish the story long before the page gets to the end.
      const speed = 80;
      const seconds = range / speed + 2;
      const events = wheel(0, seconds, 1 / 30, speed / 30);
      const scroll = { at: (t: number) => Math.min(range, speed * t), range, screen };
      const { trace } = play(events, seconds, 0, FRAME, undefined, scroll);
      const done = trace.find((f) => f.q >= 1);
      expect(done).toBeDefined();
      const left = range - scroll.at(done?.t ?? 0);
      // At most half a screen (plus a frame's scroll) of pinned scroll after the final frame.
      expect(left).toBeGreaterThanOrEqual(-1e-6);
      expect(left).toBeLessThanOrEqual(LEAD * screen + speed * FRAME * 2);
      for (const f of trace) {
        expect(f.q).toBeLessThanOrEqual(ceiling(scroll.at(f.t), range, screen) + 1e-9);
      }
      expect(perSecond(trace)).toBeLessThanOrEqual(PACE + 1e-9);
    });
  }

  it("finishes pinned for a normal laptop trackpad, 300 to 500 px/s, and a mouse wheel", () => {
    const { screen, range } = LAYOUTS[0];
    for (const speed of [300, 400, 500]) {
      const { events, at } = trackpad(speed, 40);
      const scroll = { at, range, screen };
      const { trace } = play(events, 40, 0, FRAME, undefined, scroll);
      expect(finishedAt(trace, scroll)).toBeLessThanOrEqual(0);
      expect(perSecond(trace)).toBeLessThanOrEqual(1 / 8 + 1e-9);
    }
    // 100 px notches, three a second.
    const notches = wheel(0, 40, 1 / 3, 100);
    const scroll = {
      at: (t: number) => notches.filter((e) => e.at <= t + 1e-9).length * 100,
      range,
      screen,
    };
    const { trace } = play(notches, 40, 0, FRAME, undefined, scroll);
    expect(finishedAt(trace, scroll)).toBeLessThanOrEqual(0);
  });

  it("finishes within a quarter screen past the pin on a phone at 400 px/s", () => {
    const { screen, range } = LAYOUTS[1];
    const { events, at } = trackpad(400, 40);
    const scroll = { at, range, screen };
    const { trace } = play(events, 40, 0, FRAME, undefined, scroll);
    expect(finishedAt(trace, scroll)).toBeLessThanOrEqual(0.25);
  });

  it("can only be outrun by a hard fling: the story needs at least 8 s", () => {
    const { screen, range } = LAYOUTS[0];
    const { events, at } = trackpad(2000, 10);
    const scroll = { at, range, screen };
    const { trace } = play(events, 10, 0, FRAME, undefined, scroll);
    // The page leaves the pinned section in about 3 s; the story is still on its way.
    const out = trace.find((f) => at(f.t) >= range + screen);
    expect(out?.q ?? 1).toBeLessThan(1);
    expect(perSecond(trace)).toBeLessThanOrEqual(1 / 8 + 1e-9);
  });

  it("lets the story lead the page by half a screen at most", () => {
    for (const { screen, range } of LAYOUTS) {
      expect(ceiling(0, range, screen)).toBeCloseTo((LEAD * screen) / range, 9);
      expect(ceiling(range - LEAD * screen, range, screen)).toBeCloseTo(1, 9);
      expect(ceiling(range - LEAD * screen - 1, range, screen)).toBeLessThan(1);
    }
  });

  it("is never pulled back by the ceiling, and still goes back on backward input", () => {
    const { pacer } = play(wheel(0, 1, 1 / 60, -20), 3, 0.6, FRAME, () => 0.3);
    expect(pacer.q).toBeLessThan(0.6);
    expect(pacer.q).toBeGreaterThan(0.5);
    const held = play([], 2, 0.6, FRAME, () => 0.3).pacer;
    expect(held.q).toBe(0.6);
    expect(held.moving).toBe(false);
  });

  it("settles when a glide meets the ceiling instead of pressing against it", () => {
    const { pacer } = play(wheel(0, 0.5, 1 / 60, 20), 4, 0.4, FRAME, () => 0.43);
    expect(pacer.q).toBeCloseTo(0.43, 6);
    expect(pacer.moving).toBe(false);
  });

  it("stops drawing when a page far ahead has it held at the ceiling", () => {
    const { screen, range } = LAYOUTS[0];
    // A slow reader parked late in the section: the page's point is well ahead of the story,
    // but the ceiling (half a screen past the page) is where it already is.
    const y = 4 * screen;
    const q = ceiling(y, range, screen);
    const { pacer } = play([], 2, q, FRAME, undefined, { at: () => y, range, screen });
    expect(pacer.lag).toBeGreaterThan(0.5);
    expect(pacer.q).toBeCloseTo(q, 9);
    expect(pacer.moving).toBe(false);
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
