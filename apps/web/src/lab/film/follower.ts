/**
 * Story position follows the scroll's target through a critically damped spring with a speed
 * limit (research: scroll-ux.md § 3). A steady scroll is followed `lag` seconds behind; a fling
 * is followed at `vmax` and never faster, so every chapter plays in order and none at more than
 * the cap; when the scroll stops, the story settles onto the target without overshoot. There is
 * no input gate, no catch-up multiplier and no pace of its own: no target change, no motion.
 */
export interface FollowerOptions {
  /** Steady-state lag behind a target moving at constant speed, seconds. */
  lag: number;
  /** Speed limit, story units per second. */
  vmax: number;
}

/** Integration step: the spring is stiff (ω ≈ 6.7 /s), so sub-step long frames. */
const H = 1 / 240;
const REST = 1e-4;

export class Follower {
  x: number;
  v = 0;
  readonly omega: number;
  vmax: number;

  constructor(options: FollowerOptions, x = 0) {
    // A critically damped spring trails a ramp by 2/ω.
    this.omega = 2 / options.lag;
    this.vmax = options.vmax;
    this.x = x;
  }

  /** Advances `dt` seconds toward `target`. Returns whether it is still moving. */
  step(dt: number, target: number): boolean {
    const w = this.omega;
    let left = Math.max(0, dt);
    while (left > 0) {
      const h = Math.min(H, left);
      left -= h;
      const a = w * w * (target - this.x) - 2 * w * this.v;
      this.v = Math.max(-this.vmax, Math.min(this.vmax, this.v + a * h));
      this.x += this.v * h;
    }
    if (Math.abs(target - this.x) < REST && Math.abs(this.v) < REST * 10) {
      this.x = target;
      this.v = 0;
      return false;
    }
    return true;
  }

  /** Puts the story at `x`, at rest. */
  jump(x: number): void {
    this.x = x;
    this.v = 0;
  }
}
