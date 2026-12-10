/**
 * Scroll pacing (Harrison, 2026-12-09): while there is scroll input of any kind and any speed,
 * the story runs at one fixed pace, forward or back; when the input stops it eases to a stop,
 * and a stop that lands near a chapter's rest point glides onto it, so it settles on a good
 * frame. Input speed never changes the pace: a slow trackpad drag, a fast flick and a single
 * mouse notch all move the story at the same rate, for as long as the movement lasts.
 *
 * Two hard limits on top (Harrison, 2026-12-10, "the main scroll makes the animation go really
 * fast" and "too much dead scroll at the end"):
 *   - the pace is a cap, in every mode (driving, gliding onto a rest, playing on by itself):
 *     no frame moves the story faster than the pace, so no input pattern can burst it;
 *   - the story never runs ahead of the page: it may lead the scroll position through the
 *     pinned section by half a screen at most (`ceiling`), so the final frame cannot arrive
 *     while there is still a stretch of pinned scroll left to do with nothing moving.
 *
 * Two pure parts, so both are tested without a browser:
 *   MotionGate  decides whether an input event counts as movement, and which way;
 *   Pacer       integrates the story progress q (0..1) frame by frame.
 * The page never prevents scrolling: the gate only listens.
 */
import { clamp } from "../world/noise";

export type Direction = -1 | 1;
export type Source = "wheel" | "touch" | "key" | "scroll";

export interface GateOptions {
  /**
   * An inertial tail (a trackpad's or a phone's momentum after the fingers lift) stops
   * counting once its steps fall below this share of the gesture's biggest step: the page is
   * coasting, not being scrolled. A steady slow scroll has no big step to compare with, so
   * every step of it counts.
   */
  tail: number;
  /** ms without an event that ends a gesture (the next event starts a new one). */
  gap: number;
  /** ms after a wheel event during which scroll events are the wheel's own echo. */
  wheelEcho: number;
}

const GATE: GateOptions = { tail: 0.05, gap: 220, wheelEcho: 300 };

interface Gesture {
  at: number;
  dir: number;
  peak: number;
}

/** Decides, event by event, whether the visitor is scrolling now and which way. */
export class MotionGate {
  private readonly o: GateOptions;
  private readonly wheel: Gesture = { at: -Infinity, dir: 0, peak: 0 };
  private readonly scroll: Gesture = { at: -Infinity, dir: 0, peak: 0 };
  private lastWheel = -Infinity;
  private touching = false;

  constructor(options: Partial<GateOptions> = {}) {
    this.o = { ...GATE, ...options };
  }

  /** A finger is on the screen (touchstart) or has lifted (touchend, touchcancel). */
  touch(down: boolean): void {
    this.touching = down;
  }

  /**
   * One input event: `delta` in CSS pixels, positive toward the end of the page; `now` in ms.
   * Returns the direction it moves the story, or 0 when it does not count.
   */
  feed(source: Source, delta: number, now: number): Direction | 0 {
    if (!Number.isFinite(delta) || delta === 0) return 0;
    const dir: Direction = delta > 0 ? 1 : -1;
    if (source === "key") return dir;
    if (source === "touch") return Math.abs(delta) >= 1 ? dir : 0;
    if (source === "wheel") {
      this.lastWheel = now;
      return this.gated(this.wheel, dir, Math.abs(delta), now);
    }
    // A scroll event: the wheel's own echo is already counted (and gated) as wheel input.
    if (now - this.lastWheel < this.o.wheelEcho) return 0;
    const counted = this.gated(this.scroll, dir, Math.abs(delta), now);
    // While a finger is down the page moves only because the finger does.
    return this.touching ? dir : counted;
  }

  private gated(g: Gesture, dir: Direction, size: number, now: number): Direction | 0 {
    if (now - g.at > this.o.gap || dir !== g.dir) g.peak = 0;
    g.at = now;
    g.dir = dir;
    g.peak = Math.max(g.peak, size);
    return size >= this.o.tail * g.peak ? dir : 0;
  }
}

export interface PacerOptions {
  /** Seconds the whole story takes at the pace (q from 0 to 1). */
  duration: number;
  /** Seconds (time constant) to reach the pace from rest, or to turn around. */
  rise: number;
  /** Seconds the drive lasts after the last counted input: bridges mouse-notch gaps. */
  hold: number;
  /** Ease-out length (s): a stop from full pace travels `pace × glide` further. */
  glide: number;
  /** Chapter rest points (q) a stop glides onto when it would end within `snap` of one. */
  rests: readonly number[];
  snap: number;
}

export const PACER: Omit<PacerOptions, "duration" | "rests"> = {
  rise: 0.12,
  hold: 0.22,
  glide: 0.32,
  snap: 0.045,
};

/**
 * Story progress at a fixed pace. `input(dir)` on every counted event; `step(dt)` every frame.
 * Driving: the velocity follows ±pace with a short first-order rise (so a reversal turns
 * smoothly). Released: a critically damped spring toward the stop point (or the rest point
 * near it) with ω = 2 / glide, which starts at the current velocity with zero deceleration:
 * an ease-out with no overshoot and no jolt.
 */
export class Pacer {
  q: number;
  v = 0;
  /** Set by the page each frame: +1 or -1 drives on its own (outside the pinned stage). */
  auto: Direction | 0 = 0;
  /**
   * Set by the page on scroll: the furthest the story may advance (`ceiling`). Above it the
   * story only stands still or goes back; it is never pulled down to it.
   */
  limit = 1;
  private readonly o: PacerOptions;
  private idle = Infinity;
  private dir: Direction = 1;
  private target: number | null = null;

  constructor(options: Partial<PacerOptions> & Pick<PacerOptions, "duration">, q = 0) {
    this.o = { ...PACER, rests: [], ...options };
    this.q = clamp(q);
  }

  /** Story progress per second while driving. */
  get pace(): number {
    return 1 / this.o.duration;
  }

  /** True while driving or settling: the page keeps drawing frames. */
  get moving(): boolean {
    return this.driving || this.target !== null || this.v !== 0;
  }

  /** Where a release now would come to rest (the rest point it would glide to, if any). */
  get resting(): number | null {
    return this.target;
  }

  private get driving(): boolean {
    return this.auto !== 0 || this.idle < this.o.hold;
  }

  input(dir: Direction): void {
    this.dir = dir;
    this.idle = 0;
    this.target = null;
  }

  /** Jumps without motion (a deep link, a test, a stage scrolled out of sight). */
  jump(q: number): void {
    this.q = clamp(q);
    this.v = 0;
    this.target = null;
    this.idle = Infinity;
    this.auto = 0;
  }

  step(dt: number): number {
    if (!(dt > 0)) return this.q;
    const from = this.q;
    const driving = this.driving;
    this.idle += dt;
    if (driving) {
      const dir = this.auto || this.dir;
      const want = dir * this.pace;
      this.v += (want - this.v) * (1 - Math.exp(-dt / this.o.rise));
      this.q += this.v * dt;
      this.target = null;
      this.bound(from, dt);
      if (this.q <= 0 || this.q >= 1) {
        this.q = clamp(this.q);
        this.v = 0;
        if (this.auto !== 0 && this.q === (this.auto > 0 ? 1 : 0)) this.auto = 0;
      }
      return this.q;
    }
    if (this.v === 0 && this.target === null) return this.q;
    const omega = 2 / this.o.glide;
    this.target ??= this.restNear(this.q, this.q + this.v * this.o.glide);
    // A glide forward stops at the ceiling rather than pressing against it.
    if (this.target > this.q && this.target > this.limit) {
      this.target = Math.max(this.q, this.limit);
    }
    const x = this.q - this.target;
    const k = (this.v + omega * x) * dt;
    const e = Math.exp(-omega * dt);
    this.v = (this.v - omega * k) * e;
    this.q = this.target + (x + k) * e;
    this.bound(from, dt);
    if (Math.abs(this.q - this.target) < 2e-5 && Math.abs(this.v) < this.pace * 0.01) {
      this.q = this.target;
      this.v = 0;
      this.target = null;
    }
    return this.q;
  }

  /**
   * The hard limits on one step from `from`: never past the ceiling going forward, never
   * more than the pace times the step either way. A clipped step leaves the velocity at what
   * the story actually did, so it follows a rising ceiling smoothly instead of stuttering.
   */
  private bound(from: number, dt: number): void {
    const max = this.pace * dt;
    let q = Math.min(from + max, Math.max(from - max, this.q));
    if (q > from && q > this.limit) q = Math.max(from, this.limit);
    if (q !== this.q) {
      this.q = q;
      this.v = (q - from) / dt;
    }
    this.v = Math.min(this.pace, Math.max(-this.pace, this.v));
  }

  /**
   * The rest point nearest a natural stop, when within `snap` of it and still ahead of `from`
   * in the direction of travel; otherwise the stop. Never back: a nudge away from a rest point
   * must not be pulled back onto it.
   */
  restNear(from: number, stop: number): number {
    const at = clamp(stop);
    const dir = Math.sign(at - from);
    let best = at;
    let bestD = this.o.snap;
    for (const rest of this.o.rests) {
      const d = Math.abs(rest - at);
      if (d <= bestD && (rest - from) * dir > 0) {
        best = rest;
        bestD = d;
      }
    }
    return best;
  }
}

/** How far the story may run ahead of the page, in screens of scroll. */
export const LEAD = 0.5;

/**
 * The furthest story progress the page allows (Pacer.limit): the page's progress through the
 * pinned section plus a lead of half a screen. The story therefore reaches its final frame at
 * the earliest half a screen before the pinned section ends, and the next block (the price)
 * follows within half a screen of scroll: there is no stretch of pinned scroll with a
 * finished, static frame. The lead lets a stop glide onto a chapter's rest point near the
 * scroll position and keeps a slow scroll from being held back to exactly the page.
 *
 * `scrolled`: px scrolled into the section (scrollY minus the section's top); `range`: px of
 * pinned scroll (section height minus the pinned frame's); `screen`: the pinned frame's height.
 */
export function ceiling(scrolled: number, range: number, screen: number): number {
  return (scrolled + LEAD * screen) / Math.max(1, range);
}
