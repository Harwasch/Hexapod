/** What the phone felt while it recorded, kept beside the recording.
 *
 * Pictures alone say nothing about size. Raw motion with its own timestamps, and the time each
 * picture was taken, let a later build work it out. They can't be had again after the scan.
 * All times are milliseconds after the recording began.
 */
export const MOTION_FILE = "motion.json";
export const MOTION_FORMAT = "worldops-motion-v1";

/** About 10 minutes of 100 samples a second. */
const MOST = 60_000;

const round = (n: number | null | undefined) => (n == null ? null : Math.round(n * 1e4) / 1e4);

export class MotionLog {
  /** [ms, acceleration with gravity xyz, acceleration xyz, turn rate alpha beta gamma], all
   * as the browser gave them: Safari's acceleration has the opposite sign (bearing.ts). */
  readonly motion: (number | null)[][] = [];
  /** [ms, alpha, beta, gamma] */
  readonly tilt: (number | null)[][] = [];
  /** [ms it was shown, ms it was taken or null, seconds into the stream] */
  readonly frames: (number | null)[][] = [];
  /** The camera's settings at the start and whenever they changed (size, zoom). */
  readonly camera: { ms: number; settings: MediaTrackSettings }[] = [];
  private readonly began: number;
  private handle = 0;
  private read = -Infinity;

  constructor(
    startedAt: number,
    private readonly video: HTMLVideoElement,
    private readonly track: MediaStreamTrack | undefined,
  ) {
    // Sensor and frame times count from the page's start, the recording's from 1970.
    this.began = startedAt - performance.timeOrigin;
    this.start();
  }

  private start() {
    window.addEventListener("devicemotion", this.onMotion);
    window.addEventListener("deviceorientation", this.onTilt);
    if (this.video.requestVideoFrameCallback)
      this.handle = this.video.requestVideoFrameCallback(this.onFrame);
    this.look(0);
  }

  private keep(rows: (number | null)[][], row: (number | null | undefined)[]) {
    if (rows.length < MOST) rows.push(row.map(round));
  }

  private readonly onMotion = (e: DeviceMotionEvent) => {
    const g = e.accelerationIncludingGravity,
      a = e.acceleration,
      r = e.rotationRate;
    this.keep(this.motion, [
      e.timeStamp - this.began,
      ...[g?.x, g?.y, g?.z, a?.x, a?.y, a?.z, r?.alpha, r?.beta, r?.gamma],
    ]);
  };

  private readonly onTilt = (e: DeviceOrientationEvent) =>
    this.keep(this.tilt, [e.timeStamp - this.began, e.alpha, e.beta, e.gamma]);

  private readonly onFrame = (now: number, frame: VideoFrameCallbackMetadata) => {
    const taken = frame.captureTime === undefined ? null : frame.captureTime - this.began;
    this.keep(this.frames, [now - this.began, taken, frame.mediaTime]);
    this.look(now - this.began);
    this.handle = this.video.requestVideoFrameCallback(this.onFrame);
  };

  private look(ms: number) {
    if (!this.track || ms - this.read < 1000) return;
    this.read = ms;
    const { deviceId: _d, groupId: _g, ...settings } = this.track.getSettings();
    const last = this.camera.at(-1);
    if (!last || JSON.stringify(last.settings) !== JSON.stringify(settings))
      this.camera.push({ ms: Math.round(ms), settings });
  }

  /** The file to store, or null when this device felt nothing. */
  stop(): File | null {
    window.removeEventListener("devicemotion", this.onMotion);
    window.removeEventListener("deviceorientation", this.onTilt);
    if (this.handle) this.video.cancelVideoFrameCallback(this.handle);
    if (!this.motion.length) return null;
    const { motion, tilt, frames, camera } = this;
    const body = { format: MOTION_FORMAT, browser: navigator.userAgent, camera };
    return new File([JSON.stringify({ ...body, motion, tilt, frames })], MOTION_FILE, {
      type: "application/json",
    });
  }
}
