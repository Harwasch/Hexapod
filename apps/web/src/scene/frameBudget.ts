/**
 * Keeps orbiting smooth on slow GPUs: while frames come back to back (a drag, a fly-to, a
 * live stream) it lowers the drawing resolution when frames run long, and once the view
 * rests it draws one frame at full resolution again. Pure, so it is tested without WebGL.
 */
export interface Budget {
  /** Pixel ratio to draw the next frame at. */
  ratio: number;
  /** Call after each frame with its start time (ms). Returns true when the ratio changed.
   * `still`: nothing on screen moves, the frames only bring in loaded detail. */
  frame(now: number, still?: boolean): boolean;
  /** Call when the view has rested; returns true when a full-resolution frame is due. */
  rest(): boolean;
  /** Smoothed time between back-to-back frames, ms (0 before any). */
  readonly interval: number;
}

export function frameBudget(full: number, options: { floor?: number; goalMs?: number } = {}) {
  const floor = Math.min(full, options.floor ?? Math.max(0.5, full * 0.5));
  const goal = options.goalMs ?? 1000 / 60;
  let last = -Infinity;
  let ema = 0;
  let changed = -Infinity;
  const budget: Budget = {
    ratio: full,
    get interval() {
      return ema;
    },
    frame(now, still = false) {
      const dt = now - last;
      last = now;
      // A still picture can take its time: loading a large place draws for a minute.
      if (still) return budget.rest();
      // A gap means the view was idle: that interval says nothing about the GPU.
      if (dt > 120) return false;
      ema = ema ? ema * 0.8 + dt * 0.2 : dt;
      if (now - changed < 400) return false;
      let next = budget.ratio;
      if (ema > goal * 1.25 && next > floor) next = Math.max(floor, next * 0.85);
      else if (ema < goal * 0.9 && next < full) next = Math.min(full, next * 1.08);
      if (Math.abs(next - budget.ratio) < 0.01) return false;
      budget.ratio = Math.round(next * 100) / 100;
      changed = now;
      return true;
    },
    rest() {
      ema = 0;
      if (budget.ratio >= full) return false;
      budget.ratio = full;
      return true;
    },
  };
  return budget;
}
