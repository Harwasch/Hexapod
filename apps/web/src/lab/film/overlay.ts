/**
 * What the film does not bake in, drawn live over each frame so it stays sharp at any size: the
 * pins (pink, the only pink), the lawnmower rows (the map's warm-white ink) and the counters.
 * Everything is projected with the frame's own camera (camera.ts), so it sits on the rendered
 * ground. Visibility by chapter is a function of story time, so it scrubs both ways.
 */
import { type Crop, type CropRect, type FilmData, View } from "./camera";
import type { Runway } from "./runway";

/** The engine's map ink and pin glow (usecases/restoration.ts `map`). */
const INK = "255 245 224";
const PIN = "255 77 107";
/** Pins pop over this many frames (engine pins.ts: 0.35 s). */
const POP = 8;

const smooth = (a: number, b: number, x: number) => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};

/** Progress 0..1 through the named chapter at story time `t` (0 before it, 1 after). */
function through(runway: Runway, id: string, t: number): number {
  const s = runway.slices.find((c) => c.id === id);
  if (!s) return 0;
  return Math.min(1, Math.max(0, (t - s.t0) / Math.max(1e-6, s.t1 - s.t0)));
}

/** Headline opacity: over the opening, gone in the first 40% of the descent. */
export const headlineAt = (runway: Runway, t: number) =>
  1 - smooth(0, 0.4, through(runway, "descent", t));
/** Counters and their scrim: in over the end of the descent, as the camera reaches the ground. */
export const hudAt = (runway: Runway, t: number) => smooth(0.55, 1, through(runway, "descent", t));
/** Pins: from the ground (end of the descent) on. */
export const pinsAt = (runway: Runway, t: number) => smooth(0.8, 1, through(runway, "descent", t));
/** Rows: drawn in as the camera pulls back over the overview. */
export const rowsAt = (runway: Runway, t: number) =>
  smooth(0.05, 0.3, through(runway, "overview", t));

/** From the robot to the whole work: where the crop centres, over the overview's climb. */
export const mapAt = (runway: Runway, t: number) =>
  smooth(0.1, 0.7, through(runway, "overview", t));

/** As the engine shows them: two decimals until the first tenth of an acre. */
export const formatAcres = (acres: number) => (acres < 0.095 ? acres.toFixed(2) : acres.toFixed(1));

/** Pin scale `age` frames after its plant came out: ease-out with a slight overshoot (pins.ts). */
export function pinPop(age: number): number {
  if (!(age >= 0)) return 0;
  const u = Math.min(1, age / POP);
  const c = 1.9;
  return 1 + (c + 1) * (u - 1) ** 3 + c * (u - 1) ** 2;
}

export interface Placement {
  /** Canvas size, device pixels. */
  width: number;
  height: number;
  /** Device pixels per CSS pixel. */
  dpr: number;
  /** The part of the frame on the canvas. */
  crop: CropRect;
  /** Rendered frame aspect (16:9 or 9:16). */
  aspect: number;
}

const view = new View();
const p = { x: 0, y: 0, depth: 0 };

/** Draws the overlay for film frame `frame` at story time `t`. */
export function drawOverlay(
  ctx: CanvasRenderingContext2D,
  data: FilmData,
  crop: Crop,
  runway: Runway,
  frame: number,
  t: number,
  at: Placement,
): void {
  view.set(data, crop, frame, at.aspect);
  const sx = at.width / at.crop.w;
  const sy = at.height / at.crop.h;
  const toX = (x: number) => (x - at.crop.x) * sx;
  const toY = (y: number) => (y - at.crop.y) * sy;

  const rows = rowsAt(runway, t);
  const reveal = data.reveal[frame] ?? 0;
  if (rows > 0.01) {
    ctx.save();
    ctx.lineWidth = 1.3 * at.dpr;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.strokeStyle = `rgb(${INK} / ${(0.85 * rows).toFixed(3)})`;
    ctx.beginPath();
    const full = Math.floor(reveal);
    for (let k = 0; k <= full && k < data.rows.length; k++) {
      const line = data.rows[k];
      if (!line) continue;
      const fraction = k < full ? 1 : reveal - full;
      if (fraction <= 0) continue;
      strokeRow(ctx, line, fraction, toX, toY);
    }
    ctx.stroke();
    ctx.restore();
  }

  const pins = pinsAt(runway, t);
  if (pins > 0.01) {
    const pinData = data.pins;
    const sprite = pinSprite();
    ctx.save();
    ctx.globalAlpha = pins;
    for (let i = 0; i + 3 < pinData.length; i += 4) {
      const born = pinData[i + 3] ?? Infinity;
      if (born > frame) continue;
      if (!view.project(pinData[i] ?? 0, pinData[i + 1] ?? 0, pinData[i + 2] ?? 0, p)) continue;
      const x = toX(p.x);
      const y = toY(p.y);
      if (x < -20 || y < -20 || x > at.width + 20 || y > at.height + 20) continue;
      // A pin head up close, a point of light from the air: a few pixels, never less.
      const r = Math.max(2.2, Math.min(7, 60 / p.depth + 2)) * at.dpr * pinPop(frame - born);
      if (!(r > 0)) continue;
      if (sprite) ctx.drawImage(sprite, x - r * 2.4, y - r * 2.4, r * 4.8, r * 4.8);
    }
    ctx.restore();
  }
}

let sprite: HTMLCanvasElement | null | undefined;
/**
 * One pin, drawn once and stamped per pin: a soft pink glow around a solid pink head. A
 * gradient per pin per frame cost more than the frame itself with hundreds of pins on the map.
 */
function pinSprite(): HTMLCanvasElement | null {
  if (sprite !== undefined) return sprite;
  const size = 96;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const c = canvas.getContext("2d");
  if (!c) return (sprite = null);
  const mid = size / 2;
  const glow = c.createRadialGradient(mid, mid, 0, mid, mid, mid);
  glow.addColorStop(0, `rgb(${PIN} / 0.55)`);
  glow.addColorStop(1, `rgb(${PIN} / 0)`);
  c.fillStyle = glow;
  c.fillRect(0, 0, size, size);
  c.fillStyle = `rgb(${PIN})`;
  c.beginPath();
  // Head radius 0.55 r of a sprite 4.8 r across.
  c.arc(mid, mid, (size * 0.55) / 4.8, 0, Math.PI * 2);
  c.fill();
  return (sprite = canvas);
}

function strokeRow(
  ctx: CanvasRenderingContext2D,
  line: number[],
  fraction: number,
  toX: (x: number) => number,
  toY: (y: number) => number,
): void {
  const n = line.length / 3;
  // Lengths along the polyline, to stop part way at the robot.
  let total = 0;
  for (let i = 1; i < n; i++) {
    total += Math.hypot(
      (line[i * 3] ?? 0) - (line[i * 3 - 3] ?? 0),
      (line[i * 3 + 1] ?? 0) - (line[i * 3 - 2] ?? 0),
    );
  }
  let left = total * fraction;
  let started = false;
  const point = (x: number, y: number, z: number) => {
    if (!view.project(x, y, z, p)) {
      started = false;
      return;
    }
    if (started) ctx.lineTo(toX(p.x), toY(p.y));
    else ctx.moveTo(toX(p.x), toY(p.y));
    started = true;
  };
  point(line[0] ?? 0, line[1] ?? 0, line[2] ?? 0);
  for (let i = 1; i < n && left > 0; i++) {
    const ax = line[i * 3 - 3] ?? 0;
    const ay = line[i * 3 - 2] ?? 0;
    const az = line[i * 3 - 1] ?? 0;
    const bx = line[i * 3] ?? 0;
    const by = line[i * 3 + 1] ?? 0;
    const bz = line[i * 3 + 2] ?? 0;
    const seg = Math.hypot(bx - ax, by - ay);
    const u = seg > left ? left / seg : 1;
    // Long straight rows are split so the projection follows the ground's perspective.
    const steps = Math.max(1, Math.ceil((seg * u) / 6));
    for (let s = 1; s <= steps; s++) {
      const v = (u * s) / steps;
      point(ax + (bx - ax) * v, ay + (by - ay) * v, az + (bz - az) * v);
    }
    left -= seg;
  }
}
