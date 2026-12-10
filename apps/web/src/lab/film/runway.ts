/**
 * Scroll position to story position, and story position to film frame.
 *
 * The pinned stage's scroll is a runway, split into one slice per chapter (research: scroll-ux.md
 * § 3, approved by Harrison). Inside a slice the target story time moves linearly with scroll;
 * a hold chapter is one frame shown for its hold seconds, so it is a real dwell even on a fling.
 * Story time is authored seconds: the film's own 24 fps time for moving chapters, the hold
 * seconds for holds. The follower (follower.ts) chases the target at up to 1.5× that.
 *
 * The `end` chapter is the tail into the prices: it plays over the first half screen of the
 * unpin, while the next block slides up over the stage. So the pinned runway ends with the map
 * hold, and no stretch of scroll moves the page while the story stands finished.
 */
export interface FilmChapter {
  id: string;
  /** Global frame of the chapter's first frame. */
  start: number;
  frames: number;
  /** One frame, held. */
  hold: boolean;
  /** Authored seconds (the timeline's); a hold without them stands for PLAN's hold seconds. */
  seconds?: number;
  /** A hold that shows another chapter's frame (the map holds the overview's last). */
  source?: number;
}

export interface ChapterPlan {
  /** Runway, in screens of scroll. */
  screens: number;
  /** Seconds a hold chapter stands; moving chapters take frames / fps. */
  hold?: number;
}

export const PLAN: Readonly<Record<string, ChapterPlan>> = {
  opening: { screens: 0.5, hold: 1 },
  descent: { screens: 1.5 },
  chase: { screens: 3 },
  overview: { screens: 2.5 },
  map: { screens: 0.8, hold: 2.5 },
  end: { screens: 0.5 },
};

/** The chapter that plays while the stage unpins, not on pinned scroll. */
export const TAIL = "end";
/** The follower's speed limit, as a multiple of authored speed. */
export const CAP = 1.5;
/** The follower's lag behind a steady scroll, seconds. */
export const LAG = 0.3;

/** Pinned runway in screens: every chapter but the tail. Build-time markup reads this. */
export function pinnedScreens(plan: Readonly<Record<string, ChapterPlan>> = PLAN): number {
  return Object.entries(plan)
    .filter(([id]) => id !== TAIL)
    .reduce((sum, [, c]) => sum + c.screens, 0);
}

/** The stage section's height: the pinned runway plus the screen it scrolls away over. */
export function sectionHeight(plan: Readonly<Record<string, ChapterPlan>> = PLAN): string {
  return `${Math.round((pinnedScreens(plan) + 1) * 100)}svh`;
}

export interface Slice extends FilmChapter {
  index: number;
  /** Runway, screens from the top of the stage section. */
  u0: number;
  u1: number;
  /** Story time, seconds. */
  t0: number;
  t1: number;
}

export class Runway {
  readonly slices: readonly Slice[];
  /** Screens of pinned scroll (the tail plays after). */
  readonly pinned: number;
  /** Runway end, screens: the tail's end. */
  readonly length: number;
  /** Story length, seconds. */
  readonly duration: number;
  readonly frames: number;

  constructor(
    chapters: readonly FilmChapter[],
    readonly fps = 24,
    plan: Readonly<Record<string, ChapterPlan>> = PLAN,
  ) {
    let u = 0;
    let t = 0;
    this.slices = chapters.map((c, index) => {
      const p = plan[c.id] ?? { screens: 0.5, hold: c.hold ? 1 : undefined };
      const seconds = c.hold ? (c.seconds ?? p.hold ?? 1) : c.frames / fps;
      const slice: Slice = { ...c, index, u0: u, u1: u + p.screens, t0: t, t1: t + seconds };
      u = slice.u1;
      t = slice.t1;
      return slice;
    });
    this.length = u;
    this.duration = t;
    this.pinned = this.slices.find((s) => s.id === TAIL)?.u0 ?? u;
    const last = this.slices[this.slices.length - 1];
    this.frames = last ? last.start + last.frames : 0;
  }

  /** Target story time for a runway position (screens). */
  target(u: number): number {
    if (u <= 0) return 0;
    for (const s of this.slices) {
      if (u < s.u1) return s.t0 + ((u - s.u0) / (s.u1 - s.u0)) * (s.t1 - s.t0);
    }
    return this.duration;
  }

  /** Runway position (screens) whose target is story time `t`: the inverse of target(). */
  runwayAt(t: number): number {
    if (t <= 0) return 0;
    for (const s of this.slices) {
      if (t < s.t1) return s.u0 + ((t - s.t0) / (s.t1 - s.t0)) * (s.u1 - s.u0);
    }
    return this.length;
  }

  slice(t: number): Slice {
    const slices = this.slices;
    for (const s of slices) if (t < s.t1) return s;
    const last = slices[slices.length - 1];
    if (!last) throw new Error("A film has at least one chapter");
    return last;
  }

  /** The film frame shown at story time `t` (global index). */
  frameAt(t: number): number {
    const s = this.slice(Math.max(0, t));
    if (s.hold) return s.start;
    // The epsilon keeps frameAt(timeOf(f)) === f through float rounding.
    const local = Math.floor((Math.max(t, s.t0) - s.t0) * this.fps + 1e-6);
    return s.start + Math.min(s.frames - 1, Math.max(0, local));
  }

  /** Story time at which frame `f` comes on screen. */
  timeOf(frame: number): number {
    for (const s of this.slices) {
      if (frame < s.start + s.frames) {
        return s.hold ? s.t0 : s.t0 + Math.max(0, frame - s.start) / this.fps;
      }
    }
    return this.duration;
  }
}
