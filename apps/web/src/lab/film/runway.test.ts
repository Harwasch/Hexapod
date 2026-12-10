import { describe, expect, it } from "vitest";

import { type FilmChapter, PLAN, pinnedScreens, Runway, sectionHeight, TAIL } from "./runway";

/** The guessed chapter frame counts (tools/film/encode/chapters.mjs) at 24 fps. */
const chapters: FilmChapter[] = [
  { id: "opening", start: 0, frames: 1, hold: true },
  { id: "descent", start: 1, frames: 108, hold: false },
  { id: "chase", start: 109, frames: 216, hold: false },
  { id: "overview", start: 325, frames: 216, hold: false },
  { id: "map", start: 541, frames: 1, hold: true },
  { id: "end", start: 542, frames: 12, hold: false },
];
const runway = new Runway(chapters, 24);

describe("runway to chapter", () => {
  it("gives each chapter its planned screens, in order", () => {
    expect(runway.slices.map((s) => s.id)).toEqual(chapters.map((c) => c.id));
    for (const s of runway.slices) expect(s.u1 - s.u0).toBeCloseTo(PLAN[s.id]?.screens ?? NaN, 9);
    for (const [a, b] of runway.slices.slice(1).map((s, i) => [runway.slices[i], s] as const)) {
      expect(b.u0).toBeCloseTo(a?.u1 ?? NaN, 9);
      expect(b.t0).toBeCloseTo(a?.t1 ?? NaN, 9);
    }
    expect(runway.length).toBeCloseTo(8.8, 9);
    expect(runway.pinned).toBeCloseTo(8.3, 9);
    expect(pinnedScreens()).toBeCloseTo(8.3, 9);
    expect(sectionHeight()).toBe("930svh");
  });

  it("maps a runway position inside a slice to that chapter's story time", () => {
    for (const s of runway.slices) {
      const mid = runway.target((s.u0 + s.u1) / 2);
      expect(mid).toBeCloseTo((s.t0 + s.t1) / 2, 9);
      expect(runway.slice(mid).id).toBe(s.id);
    }
    // Story seconds: holds stand for their hold time, moving chapters run at 24 fps.
    const seconds = Object.fromEntries(runway.slices.map((s) => [s.id, s.t1 - s.t0]));
    expect(seconds).toEqual({
      opening: 1,
      descent: 4.5,
      chase: 9,
      overview: 9,
      map: 2.5,
      end: 0.5,
    });
    expect(runway.target(-1)).toBe(0);
    expect(runway.target(99)).toBe(runway.duration);
  });

  it("takes a hold's seconds from the timeline when it gives them", () => {
    const timed = new Runway(
      chapters.map((c) => (c.id === "map" ? { ...c, seconds: 1.5, source: 540 } : c)),
      24,
    );
    const map = timed.slices.find((s) => s.id === "map");
    expect((map?.t1 ?? 0) - (map?.t0 ?? 0)).toBe(1.5);
    // Screens stay the plan's: the runway is the scroll design, not the film's length.
    expect((map?.u1 ?? 0) - (map?.u0 ?? 0)).toBeCloseTo(0.8, 9);
  });

  it("inverts: runwayAt(target(u)) is u", () => {
    for (let u = 0; u <= runway.length; u += 0.05) {
      expect(runway.runwayAt(runway.target(u))).toBeCloseTo(u, 6);
    }
  });
});

describe("no dead scroll", () => {
  it("moves the story on every stretch of the runway, and finishes only at its end", () => {
    let previous = -1;
    for (let u = 0; u <= runway.length + 1e-9; u += 0.01) {
      const t = runway.target(u);
      expect(t).toBeGreaterThan(previous);
      previous = t;
      if (u < runway.length - 0.01) expect(t).toBeLessThan(runway.duration);
    }
  });

  it("ends the pinned runway on the map hold, so the prices come next", () => {
    const tail = runway.slices.find((s) => s.id === TAIL);
    const map = runway.slices.find((s) => s.id === "map");
    expect(map?.u1).toBeCloseTo(runway.pinned, 9);
    expect(tail?.u0).toBeCloseTo(runway.pinned, 9);
    // The tail plays over the first half screen of the unpin: the stage leaves over one screen.
    expect(runway.length - runway.pinned).toBeLessThan(1);
  });
});

describe("frame index and story position", () => {
  it("round-trips every moving frame", () => {
    for (const s of runway.slices) {
      if (s.hold) continue;
      for (let f = s.start; f < s.start + s.frames; f++) {
        expect(runway.frameAt(runway.timeOf(f))).toBe(f);
      }
    }
  });

  it("holds one frame for a hold chapter's whole time", () => {
    for (const s of runway.slices.filter((c) => c.hold)) {
      for (let t = s.t0; t < s.t1; t += 0.05) expect(runway.frameAt(t)).toBe(s.start);
    }
  });

  it("never goes back a frame as the story moves on, and covers every frame", () => {
    const seen = new Set<number>();
    let previous = 0;
    for (let t = 0; t <= runway.duration; t += 1 / 240) {
      const f = runway.frameAt(t);
      expect(f).toBeGreaterThanOrEqual(previous);
      previous = f;
      seen.add(f);
    }
    expect(seen.size).toBe(runway.frames);
    expect(runway.frameAt(runway.duration)).toBe(runway.frames - 1);
  });
});
