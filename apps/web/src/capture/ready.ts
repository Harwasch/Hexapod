/** Whether the server can follow this camera yet.
 *
 * A device that cannot measure its own position has it worked out from the video, on a
 * GPU that sleeps when nobody scans and takes about 20 s to start. Walking before it is up
 * loses the start of the live view, so a press waits for it.
 */

/** An open page keeps the GPU up this long, then only from the next press. */
export const WARM_MS = 180_000;
/** Longest a press waits. The recording is worth having without the live view. */
export const WAIT_MS = 40_000;
/** With no word from the server in this time, nothing there is going to answer. */
export const SILENT_MS = 3000;

export class Readiness {
  /** True once the device is known to need positions worked out for it. */
  wanted = false;
  private until = 0;
  private up: boolean | null = null;
  private changed: (() => void) | null = null;

  /** Ask from now on. */
  want(now = Date.now()) {
    this.wanted = true;
    // An old yes may have gone back to sleep.
    if (now > this.until) this.up = null;
    this.until = now + WARM_MS;
  }

  asking(scanning: boolean, now = Date.now()): boolean {
    return this.wanted && (scanning || now < this.until);
  }

  /** The server's answer: up, starting, or null when it will not start. */
  answer(ready: unknown) {
    this.up = typeof ready === "boolean" ? ready : null;
    this.changed?.();
  }

  /** Resolves when the server can follow the camera, or when waiting is no use. */
  async wait(signal: AbortSignal): Promise<void> {
    const start = Date.now();
    while (this.wanted && this.up !== true && !signal.aborted) {
      const left = start + (this.up === null ? SILENT_MS : WAIT_MS) - Date.now();
      if (left <= 0) return;
      await new Promise<void>((resolve) => {
        const timer = setTimeout(resolve, left);
        const done = () => {
          clearTimeout(timer);
          resolve();
        };
        this.changed = done;
        signal.addEventListener("abort", done, { once: true });
      });
    }
  }
}
