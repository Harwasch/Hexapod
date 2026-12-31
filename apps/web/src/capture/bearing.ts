/** Which way the phone is held and looks, from the browser's motion sensors. */

export type Vector = readonly [number, number, number];

/** The angles of a deviceorientation event, in degrees. */
export interface Tilt {
  alpha: number | null;
  beta: number | null;
  gamma: number | null;
}

const RAD = Math.PI / 180;

/** Up in the device's own axes (x right, y to the top edge, z out of the screen). */
export function upOf({ beta, gamma }: Tilt): Vector | null {
  if (beta === null || gamma === null) return null;
  const b = beta * RAD,
    g = gamma * RAD;
  return [-Math.cos(b) * Math.sin(g), Math.sin(b), Math.cos(b) * Math.cos(g)];
}

/** Safari on iPhone and iPad: the only browser that asks before it gives motion. */
export function appleMotion(): boolean {
  const event = globalThis.DeviceMotionEvent as unknown as { requestPermission?: unknown };
  return typeof event?.requestPermission === "function";
}

/** `accelerationIncludingGravity` as the spec has it: at rest it points up.
 *
 * Safari reports it the other way round, which built a whole scan upside down. The device's
 * orientation has one meaning everywhere, so it decides; without one, the browser does.
 */
export function upright(reading: Vector, tilt: Tilt | null, apple = appleMotion()): Vector {
  const up = tilt && upOf(tilt);
  const flip = up ? reading[0] * up[0] + reading[1] * up[1] + reading[2] * up[2] < 0 : apple;
  return flip ? [-reading[0], -reading[1], -reading[2]] : reading;
}

/** Where the back camera looks: degrees clockwise from an arbitrary start, and above level. */
export function lookOf(tilt: Tilt): { heading: number; pitch: number } | null {
  if (tilt.alpha === null || tilt.beta === null || tilt.gamma === null) return null;
  const a = tilt.alpha * RAD,
    b = tilt.beta * RAD,
    g = tilt.gamma * RAD;
  // The third column of Rz(alpha) Rx(beta) Ry(gamma), turned round: the camera faces away
  // from the screen.
  const east = -(Math.cos(a) * Math.sin(g) + Math.sin(a) * Math.sin(b) * Math.cos(g)),
    north = -(Math.sin(a) * Math.sin(g) - Math.cos(a) * Math.sin(b) * Math.cos(g)),
    up = -Math.cos(b) * Math.cos(g);
  return {
    heading: (Math.atan2(east, north) / RAD + 360) % 360,
    pitch: Math.asin(Math.max(-1, Math.min(1, up))) / RAD,
  };
}

/** How a phone is being carried, from every motion event: works before the room is up. */
export class Carried {
  private tilt: Tilt | null = null;
  private spin: [number, number, number] = [0, 0, 0];
  private spun = 0;

  orient(event: Tilt) {
    this.tilt = { alpha: event.alpha, beta: event.beta, gamma: event.gamma };
  }

  /** The turn, averaged as a vector so that the shake of a step cancels out. */
  turn(rate: Tilt | null, ms: number) {
    if (!rate) return;
    const now = [rate.alpha ?? 0, rate.beta ?? 0, rate.gamma ?? 0] as const;
    const keep = Math.exp(-(ms - this.spun) / STEP_MS);
    this.spun = ms;
    this.spin = [
      now[0] + (this.spin[0] - now[0]) * keep,
      now[1] + (this.spin[1] - now[1]) * keep,
      now[2] + (this.spin[2] - now[2]) * keep,
    ];
  }

  /** Degrees a second. */
  get turnRate() {
    return Math.hypot(...this.spin);
  }

  look() {
    return this.tilt && lookOf(this.tilt);
  }
}

/** About one step of a walk. */
const STEP_MS = 400;
