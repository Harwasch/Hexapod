/**
 * The film's per-frame camera, in Blender coordinates (Z up), as the timeline exports it: the
 * overlay is projected with it, so pins and rows sit on the rendered ground at every frame.
 * Also the cover-fit crop: a frame that does not match the screen's shape is cropped, and the
 * crop slides to keep the robot in view.
 */
export type Crop = "wide" | "tall";

/** film.json, written by tools/film/encode (film-data.mjs). */
export interface FilmData {
  version: 1;
  fps: number;
  frames: number;
  placeholder?: boolean;
  chapters: { id: string; start: number; frames: number; hold: boolean }[];
  cameras: Record<Crop, { pos: number[]; look: number[]; fov: number[] }>;
  robot: number[];
  pulled: number[];
  acres: number[];
  /** Rows mapped at each frame: completed rows plus the fraction of the current one. */
  reveal: number[];
  /** x, y, z and the global frame the plant comes out, per pin. */
  pins: number[];
  /** One polyline (x, y, z, ...) per row, in the order they are walked. */
  rows: number[][];
}

/** Aspect ratio of the screen at which the wide crop takes over. */
export const pickCrop = (width: number, height: number): Crop =>
  width >= height ? "wide" : "tall";

/** A view basis for one frame: projects a world point to image coordinates. */
export class View {
  private px = 0;
  private py = 0;
  private pz = 0;
  private f = [0, 0, 1];
  private r = [1, 0, 0];
  private u = [0, 1, 0];
  private k = 1;
  aspect = 16 / 9;

  set(data: FilmData, crop: Crop, frame: number, aspect: number): this {
    const cam = data.cameras[crop];
    const i = Math.max(0, Math.min(data.frames - 1, frame));
    const p = cam.pos;
    const l = cam.look;
    this.px = p[i * 3] ?? 0;
    this.py = p[i * 3 + 1] ?? 0;
    this.pz = p[i * 3 + 2] ?? 0;
    let fx = (l[i * 3] ?? 0) - this.px;
    let fy = (l[i * 3 + 1] ?? 0) - this.py;
    let fz = (l[i * 3 + 2] ?? 0) - this.pz;
    const fl = Math.hypot(fx, fy, fz) || 1;
    fx /= fl;
    fy /= fl;
    fz /= fl;
    // right = forward × up (Z), up' = right × forward
    let rx = fy;
    let ry = -fx;
    const rl = Math.hypot(rx, ry) || 1;
    rx /= rl;
    ry /= rl;
    this.f = [fx, fy, fz];
    this.r = [rx, ry, 0];
    this.u = [ry * fz, -rx * fz, rx * fy - ry * fx];
    this.k = 1 / Math.tan((((cam.fov[i] ?? 30) * Math.PI) / 180) * 0.5);
    this.aspect = aspect;
    return this;
  }

  /**
   * Image coordinates of a world point: x right and y down, 0..1 across the rendered frame;
   * `depth` is the distance along the view axis (negative: behind the camera).
   */
  project(x: number, y: number, z: number, out: { x: number; y: number; depth: number }): boolean {
    const dx = x - this.px;
    const dy = y - this.py;
    const dz = z - this.pz;
    const [fx = 0, fy = 0, fz = 0] = this.f;
    const [rx = 0, ry = 0, rz = 0] = this.r;
    const [ux = 0, uy = 0, uz = 0] = this.u;
    const depth = dx * fx + dy * fy + dz * fz;
    out.depth = depth;
    if (depth <= 0.05) return false;
    const sx = (dx * rx + dy * ry + dz * rz) / depth;
    const sy = (dx * ux + dy * uy + dz * uz) / depth;
    out.x = 0.5 + 0.5 * ((sx * this.k) / this.aspect);
    out.y = 0.5 - 0.5 * sy * this.k;
    return true;
  }
}

/** The part of the frame a screen shows: offset and size, 0..1 of the frame. */
export interface CropRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * Cover-fit: the largest centred part of a frame (aspect `image`) with the screen's shape
 * (aspect `view`), slid along the cropped axis so `focus` (the robot, image coordinates) stays
 * at least `margin` of the visible span from the edge where the frame allows.
 */
export function coverCrop(
  image: number,
  view: number,
  focus: { x: number; y: number } | null,
  margin = 0.18,
  out: CropRect = { x: 0, y: 0, w: 1, h: 1 },
): CropRect {
  const w = view < image ? view / image : 1;
  const h = view < image ? 1 : image / view;
  const fit = (span: number, at: number | undefined) => {
    const centred = (1 - span) / 2;
    if (at === undefined || !Number.isFinite(at) || span >= 1) return centred;
    const m = margin * span;
    const lo = at - span + m;
    const hi = at - m;
    const want = Math.min(Math.max(centred, lo), hi);
    return Math.min(1 - span, Math.max(0, want));
  };
  out.w = w;
  out.h = h;
  out.x = fit(w, focus?.x);
  out.y = fit(h, focus?.y);
  return out;
}
