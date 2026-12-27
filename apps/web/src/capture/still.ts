/** Whether this camera is standing still, so the place treats it as a fixed camera
 * (placed once, then watched for change) instead of a moving scan. */
export const STILL_MS = 10_000;
const TURN_DEG_S = 3;
const SHAKE_MS2 = 0.3;
const NO_MOTION_MS = 3_000;

export class Stillness {
  private since: number | null = null;
  private g: number[] | null = null;
  private heard = false;

  constructor(
    private readonly opened: number,
    /** No touch screen: a laptop or desktop, whose camera stays where it is put. */
    private readonly desk: boolean,
  ) {}

  observe(ms: number, g: readonly number[], r: readonly number[] | null) {
    this.heard = true;
    const turn = r ? Math.hypot(...r) : 0;
    const shake = this.g ? Math.hypot(...g.map((v, i) => v - (this.g?.[i] ?? 0))) : 0;
    this.g = [...g];
    if (turn > TURN_DEG_S || shake > SHAKE_MS2) this.since = null;
    else this.since ??= ms;
  }

  fixed(now: number): boolean {
    if (!this.heard) return this.desk && now - this.opened >= NO_MOTION_MS;
    return this.since !== null && now - this.since >= STILL_MS;
  }
}
