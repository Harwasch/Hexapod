import { describe, expect, test } from "vitest";
import { duration, GAP_SHARE, GAP_THRESHOLD_MS, merge, warp } from "./warp";

const MIN = 60000;
// An hour: 10 busy minutes, 40 quiet, 8 busy, 2 quiet up to now.
const T0 = Date.parse("2026-12-25T12:00:00Z");
const spans = [
  { start: T0, end: T0 + 10 * MIN },
  { start: T0 + 50 * MIN, end: T0 + 58 * MIN },
];
const hour = () => warp(T0, T0 + 60 * MIN, spans);

/** A seeded generator, so a failure replays. */
function random(seed: number) {
  return () => {
    seed = (seed * 1664525 + 1013904223) % 2 ** 32;
    return seed / 2 ** 32;
  };
}

describe("warp", () => {
  test("each quiet gap over the threshold collapses to one fixed share", () => {
    const w = hour();
    expect(w.gaps.map((g) => [g.t0 - T0, g.t1 - T0])).toEqual([
      [10 * MIN, 50 * MIN],
      [58 * MIN, 60 * MIN],
    ]);
    for (const gap of w.gaps) expect(gap.x1 - gap.x0).toBeCloseTo(GAP_SHARE, 12);
    // A 40 minute gap and a 2 minute gap are the same width.
    expect(w.gaps[0]!.x1 - w.gaps[0]!.x0).toBeCloseTo(w.gaps[1]!.x1 - w.gaps[1]!.x0, 12);
  });

  test("busy stretches keep their relative width and fill the rest", () => {
    const w = hour();
    const busy = w.segments.filter((s) => !s.gap);
    expect(busy).toHaveLength(2);
    const widths = busy.map((s) => s.x1 - s.x0);
    expect(widths[0]! / widths[1]!).toBeCloseTo(10 / 8, 12);
    expect(widths[0]! + widths[1]!).toBeCloseTo(1 - 2 * GAP_SHARE, 12);
    // Linear inside a busy span: the midpoint maps to the midpoint.
    const first = busy[0]!;
    expect(w.toX((first.t0 + first.t1) / 2)).toBeCloseTo((first.x0 + first.x1) / 2, 12);
  });

  test("segments tile 0..1 with no hole or overlap, ends exact", () => {
    const w = hour();
    expect(w.segments[0]!.x0).toBe(0);
    expect(w.segments.at(-1)!.x1).toBe(1);
    expect(w.segments[0]!.t0).toBe(T0);
    expect(w.segments.at(-1)!.t1).toBe(T0 + 60 * MIN);
    for (let i = 1; i < w.segments.length; i++) {
      expect(w.segments[i]!.x0).toBeCloseTo(w.segments[i - 1]!.x1, 12);
      expect(w.segments[i]!.t0).toBe(w.segments[i - 1]!.t1);
    }
    expect(w.toX(T0)).toBe(0);
    expect(w.toX(T0 + 60 * MIN)).toBe(1);
    expect(w.toT(0)).toBe(T0);
    expect(w.toT(1)).toBe(T0 + 60 * MIN);
  });

  test("round trip: toT(toX(t)) = t and toX(toT(x)) = x, gaps included", () => {
    const w = hour();
    const next = random(7);
    for (let i = 0; i < 2000; i++) {
      const t = T0 + next() * 60 * MIN;
      expect(Math.abs(w.toT(w.toX(t)) - t)).toBeLessThan(1e-3);
      const x = next();
      expect(w.toX(w.toT(x))).toBeCloseTo(x, 9);
    }
  });

  test("strictly monotonic both ways, on random layouts", () => {
    const next = random(42);
    for (let layout = 0; layout < 50; layout++) {
      const end = T0 + (1 + next() * 600) * MIN;
      const random_spans = Array.from({ length: Math.floor(next() * 12) }, () => {
        const a = T0 + next() * (end - T0);
        return { start: a, end: a + next() * 20 * MIN };
      });
      const w = warp(T0, end, random_spans);
      let lastX = -1;
      for (let i = 0; i <= 500; i++) {
        const x = w.toX(T0 + ((end - T0) * i) / 500);
        expect(x).toBeGreaterThan(lastX);
        lastX = x;
      }
      let lastT = -Infinity;
      for (let i = 0; i <= 500; i++) {
        const t = w.toT(i / 500);
        expect(t).toBeGreaterThan(lastT);
        lastT = t;
      }
      // Gaps never take more than the cap, and all are the same width.
      const shares = w.gaps.map((g) => g.x1 - g.x0);
      if (w.segments.some((s) => !s.gap)) {
        expect(shares.reduce((a, b) => a + b, 0)).toBeLessThanOrEqual(0.4 + 1e-9);
        for (const s of shares) expect(s).toBeCloseTo(shares[0]!, 12);
      }
    }
  });

  test("a gap at the threshold stays linear; one just over collapses", () => {
    const at = warp(T0, T0 + 10 * MIN, [
      { start: T0, end: T0 + MIN },
      { start: T0 + MIN + GAP_THRESHOLD_MS, end: T0 + 10 * MIN },
    ]);
    expect(at.gaps).toHaveLength(0);
    expect(at.toX(T0 + 5 * MIN)).toBeCloseTo(0.5, 12);
    const over = warp(T0, T0 + 10 * MIN, [
      { start: T0, end: T0 + MIN },
      { start: T0 + MIN + GAP_THRESHOLD_MS + 1, end: T0 + 10 * MIN },
    ]);
    expect(over.gaps).toHaveLength(1);
  });

  test("no spans: the whole range is one quiet gap filling the track", () => {
    const w = warp(T0, T0 + 60 * MIN, []);
    expect(w.gaps).toHaveLength(1);
    expect(w.toX(T0 + 30 * MIN)).toBeCloseTo(0.5, 12);
  });

  test("many gaps share at most 40% of the track", () => {
    const many = Array.from({ length: 20 }, (_, i) => ({
      start: T0 + i * 10 * MIN,
      end: T0 + i * 10 * MIN + MIN,
    }));
    const w = warp(T0, T0 + 200 * MIN, many);
    expect(w.gaps).toHaveLength(20);
    for (const g of w.gaps) expect(g.x1 - g.x0).toBeCloseTo(0.4 / 20, 12);
  });

  test("skip moves playback over a gap's inside, leaves its ends and busy time", () => {
    const w = hour();
    expect(w.skip(T0 + 20 * MIN)).toBe(T0 + 50 * MIN);
    expect(w.skip(T0 + 10 * MIN)).toBe(T0 + 10 * MIN);
    expect(w.skip(T0 + 5 * MIN)).toBe(T0 + 5 * MIN);
    expect(w.skip(T0 + 50 * MIN)).toBe(T0 + 50 * MIN);
  });

  test("out of range clamps; an empty range does not divide by zero", () => {
    const w = hour();
    expect(w.toX(T0 - MIN)).toBe(0);
    expect(w.toX(T0 + 99 * MIN)).toBe(1);
    expect(w.toT(-1)).toBe(T0);
    expect(w.toT(2)).toBe(T0 + 60 * MIN);
    const flat = warp(T0, T0, spans);
    expect(Number.isFinite(flat.toX(T0))).toBe(true);
    expect(flat.toT(1)).toBeGreaterThan(flat.toT(0));
  });
});

test("merge clips, sorts and joins overlapping spans", () => {
  expect(
    merge(
      [
        { start: 50, end: 70 },
        { start: -10, end: 20 },
        { start: 15, end: 30 },
        { start: 30, end: 40 },
        { start: 90, end: 200 },
      ],
      0,
      100,
    ),
  ).toEqual([
    { start: 0, end: 40 },
    { start: 50, end: 70 },
    { start: 90, end: 100 },
  ]);
});

test("gap lengths read in words", () => {
  expect(duration(45000)).toBe("45 s");
  expect(duration(12 * MIN)).toBe("12 min");
  expect(duration(125 * MIN)).toBe("2 h 5 min");
  expect(duration(120 * MIN)).toBe("2 h");
  expect(duration(3 * 24 * 60 * MIN)).toBe("3 d");
});
