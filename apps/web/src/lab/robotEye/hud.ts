/**
 * The perception overlay, drawn on two 2D canvases over the camera feed: thin corner brackets
 * on each broom plant in range ("Broom", confidence, range), the current target locked in
 * flag pink and resolved with a check once it is out of the ground; and a small heading-up
 * minimap of the swath (the swept path, the plants seen, the pins). Everything is drawn from
 * the simulation time, so a frame is the same however it was reached. No allocation per frame.
 */
import { type PerspectiveCamera, Vector3 } from "three";
import type { Carried, Tier } from "../world/contracts";
import { BROOM_HEIGHT } from "../world/broom";
import { clamp, smooth } from "../world/noise";
import { type Plan, ROW_SPACING, type RoverState, rowZ } from "../world/plan";

const FLAG = "#ff3d8b";
const INK = "rgba(255, 252, 244, 0.92)";
const SHADE = "rgba(20, 14, 6, 0.55)";
/** Plants farther than this are not tracked; the label shows within LABEL_RANGE. */
const RANGE = 13;
const LABEL_RANGE = 8.5;
const MAX_TRACKED = 9;
/** Seconds the lock leads a pull, and the resolve after the plant is out. */
export const LOCK_LEAD = 2.6;
const RESOLVE = 1.25;

export interface Lock {
  target: number;
  /** Sim time the lock began (the bracket closes in from here). */
  t0: number;
}

export interface HudFrame {
  t: number;
  camera: PerspectiveCamera;
  rover: RoverState;
  carried: Carried | null;
  lock: Lock | null;
  /** Whether the camera has seen the plant at (x, z) yet (the scan front has passed it). */
  seenX: (x: number, z: number) => boolean;
  /** Row x where the loop starts (the swept path on the map runs from here). */
  startX: number;
  rowEnd: number;
}

const EDGE = 8;
/** The header bar and the counters' band, kept clear of labels (CSS px). */
const TOP = 64;
const BOTTOM = 96;
const DASH = [2, 3];
const NO_DASH: number[] = [];
/** Label strings, made once: "0.50".."0.99" and "0.0 m".."13.0 m". */
const CONF = Array.from({ length: 101 }, (_, i) => (i / 100).toFixed(2));
const RANGE_TEXT = Array.from({ length: RANGE * 10 + 1 }, (_, i) => `${(i / 10).toFixed(1)} m`);

const hash = (a: number, b: number) => {
  const s = Math.sin(a * 127.1 + b * 311.7) * 43758.5453;
  return s - Math.floor(s);
};

export function createHud(hud: HTMLCanvasElement, map: HTMLCanvasElement, tier: Tier, plan: Plan) {
  const ctx = hud.getContext("2d");
  const mtx = map.getContext("2d");
  const dprCap = tier === "high" ? 2 : 1.5;
  let w = 0;
  let h = 0;
  let mw = 0;
  let dpr = 1;

  const mapRect = { x0: Infinity, y1: -Infinity };
  const headRect = { x1: 0, y1: 0 };
  let headline = false;
  const resize = () => {
    dpr = Math.min(window.devicePixelRatio || 1, dprCap);
    const a = hud.getBoundingClientRect();
    const b = map.getBoundingClientRect();
    mapRect.x0 = b.left - a.left - 10;
    mapRect.y1 = b.bottom - a.top;
    // The headline's text, not its box (the box spans the stage).
    const h1 = hud.parentElement?.querySelector(".lab-h1");
    const textRange = document.createRange();
    if (h1) textRange.selectNodeContents(h1);
    const head = h1 ? textRange.getBoundingClientRect() : null;
    headRect.x1 = head ? head.right - a.left + 8 : 0;
    headRect.y1 = head ? head.bottom - a.top + 8 : 0;
    w = hud.clientWidth;
    h = hud.clientHeight;
    hud.width = Math.round(w * dpr);
    hud.height = Math.round(h * dpr);
    mw = map.clientWidth;
    map.width = Math.round(mw * dpr);
    map.height = Math.round(mw * dpr);
  };

  // Candidates, sorted by range each frame (indices into plan.targets).
  const order = new Int32Array(plan.targets.length);
  const range = new Float32Array(plan.targets.length);
  const corner = new Vector3();
  const camPos = new Vector3();
  const box = { x0: 0, y0: 0, x1: 0, y1: 0 };

  /** Screen box of a plant standing at (x, y, z) with scale s; false if not in front. */
  const project = (cam: PerspectiveCamera, x: number, y: number, z: number, s: number) => {
    const r = 0.36 * s;
    const top = BROOM_HEIGHT * s * 0.88;
    box.x0 = box.y0 = Infinity;
    box.x1 = box.y1 = -Infinity;
    for (let k = 0; k < 8; k++) {
      corner.set(x + (k & 1 ? r : -r), y + (k & 2 ? top : 0), z + (k & 4 ? r : -r));
      corner.project(cam);
      if (corner.z > 1 || corner.z < -1) return false;
      const sx = (corner.x * 0.5 + 0.5) * w;
      const sy = (-corner.y * 0.5 + 0.5) * h;
      box.x0 = Math.min(box.x0, sx);
      box.x1 = Math.max(box.x1, sx);
      box.y0 = Math.min(box.y0, sy);
      box.y1 = Math.max(box.y1, sy);
    }
    // Brackets sit a touch inside the hull of the box: plants are rounder than boxes.
    const ix = (box.x1 - box.x0) * 0.08;
    const iy = (box.y1 - box.y0) * 0.04;
    box.x0 += ix;
    box.x1 -= ix;
    box.y0 += iy;
    return box.x1 > 0 && box.x0 < w && box.y1 > 0 && box.y0 < h;
  };

  const brackets = (
    c: CanvasRenderingContext2D,
    x0: number,
    y0: number,
    x1: number,
    y1: number,
    len: number,
  ) => {
    c.beginPath();
    c.moveTo(x0, y0 + len);
    c.lineTo(x0, y0);
    c.lineTo(x0 + len, y0);
    c.moveTo(x1 - len, y0);
    c.lineTo(x1, y0);
    c.lineTo(x1, y0 + len);
    c.moveTo(x1, y1 - len);
    c.lineTo(x1, y1);
    c.lineTo(x1 - len, y1);
    c.moveTo(x0 + len, y1);
    c.lineTo(x0, y1);
    c.lineTo(x0, y1 - len);
    c.stroke();
  };

  const label = (c: CanvasRenderingContext2D, text: string, x: number, y: number) => {
    c.fillStyle = SHADE;
    c.fillText(text, x + 0.5, y + 1);
    c.fillStyle = INK;
    c.fillText(text, x, y);
  };

  const font = (px: number, weight = 600) =>
    `${weight} ${px}px Bricolage, "Bricolage Fallback", system-ui, sans-serif`;

  function drawBrackets(f: HudFrame, visible: boolean) {
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    if (!visible) return;
    const cam = f.camera;
    cam.getWorldPosition(camPos);
    const targets = plan.targets;
    let n = 0;
    for (let i = 0; i < targets.length; i++) {
      const p = targets[i];
      if (!p) continue;
      const resolving = f.t >= p.pulledAt && f.t < p.pulledAt + RESOLVE;
      if (f.t >= p.pulledAt && !resolving) continue;
      const d = Math.hypot(p.x - camPos.x, p.z - camPos.z);
      if (d > RANGE || !f.seenX(p.x, p.z)) continue;
      range[i] = d;
      order[n++] = i;
    }
    // Insertion sort by range (n is small).
    for (let a = 1; a < n; a++) {
      const v = order[a] ?? 0;
      let b = a - 1;
      while (b >= 0 && (range[order[b] ?? 0] ?? 0) > (range[v] ?? 0)) {
        order[b + 1] = order[b] ?? 0;
        b--;
      }
      order[b + 1] = v;
    }
    const small = w < 520;
    const fontPx = small ? 10.5 : 12.5;
    ctx.textBaseline = "alphabetic";
    ctx.lineCap = "square";
    let drawn = 0;
    for (let a = 0; a < n && drawn < MAX_TRACKED; a++) {
      const i = order[a] ?? 0;
      const p = targets[i];
      if (!p) continue;
      const locked = f.lock?.target === i;
      const pulled = f.t >= p.pulledAt;
      const carried = f.carried?.target === i && !pulled ? f.carried : null;
      const ok = carried
        ? project(cam, carried.root.x, carried.root.y, carried.root.z, p.scale)
        : project(cam, p.x, p.y, p.z, p.scale);
      if (!ok) continue;
      const bw = box.x1 - box.x0;
      const bh = box.y1 - box.y0;
      if (bh < 12 && !locked) continue;
      drawn++;
      const d = range[i] ?? 0;
      let alpha = smooth(RANGE, RANGE - 2.5, d);
      let x0 = box.x0;
      let y0 = box.y0;
      let x1 = box.x1;
      let y1 = box.y1;
      let len = clamp(Math.min(bw, bh) * 0.2, 5, small ? 13 : 16);
      if (pulled) {
        const age = f.t - p.pulledAt;
        alpha = 1 - smooth(RESOLVE * 0.45, RESOLVE, age);
        const grow = 1 + 0.08 * smooth(0, RESOLVE, age);
        const cx = (x0 + x1) / 2;
        const cy = (y0 + y1) / 2;
        x0 = cx - (bw / 2) * grow;
        x1 = cx + (bw / 2) * grow;
        y0 = cy - (bh / 2) * grow;
        y1 = cy + (bh / 2) * grow;
      } else if (locked && f.lock) {
        // The lock closes in from a wider frame, ease-out, no overshoot.
        const u = clamp((f.t - f.lock.t0) / 0.45);
        const k = 1 + 0.35 * (1 - u) ** 3;
        const cx = (x0 + x1) / 2;
        const cy = (y0 + y1) / 2;
        x0 = cx - (bw / 2) * k;
        x1 = cx + (bw / 2) * k;
        y0 = cy - (bh / 2) * k;
        y1 = cy + (bh / 2) * k;
        len = clamp(Math.min(bw, bh) * 0.24, 7, small ? 16 : 20);
        alpha = 1;
      }
      if (alpha <= 0.01) continue;
      // Close up a plant overfills the frame: keep every corner on screen.
      // Inside the chrome: below the header bar, above the counters.
      x0 = Math.max(x0, EDGE);
      y0 = Math.max(y0, TOP + fontPx + 8);
      x1 = Math.min(x1, w - EDGE);
      y1 = Math.min(y1, h - BOTTOM - fontPx - 6);
      if (x1 - x0 < 10 || y1 - y0 < 10) continue;
      // Leave the minimap's corner clear for anything but the lock.
      if (!locked && x1 > mapRect.x0 && y0 < mapRect.y1 + 14) continue;
      // ...and the headline's, while it is up.
      if (headline && x0 < headRect.x1 && y0 - fontPx - 8 < headRect.y1) continue;
      const pink = locked || pulled;
      ctx.globalAlpha = alpha;
      // A dark hairline under every stroke keeps it legible on sky and on straw.
      ctx.lineWidth = pink ? 3.4 : 2.6;
      ctx.strokeStyle = "rgba(20, 14, 6, 0.28)";
      brackets(ctx, x0, y0 + 0.5, x1, y1 + 0.5, len);
      ctx.lineWidth = pink ? (small ? 1.75 : 2) : 1;
      ctx.strokeStyle = pink ? FLAG : INK;
      brackets(ctx, x0, y0, x1, y1, len);

      const showLabel = locked || pulled || d < LABEL_RANGE;
      if (!showLabel) continue;
      // Confidence rises as the plant fills more of the sensor; it flickers at the sensor rate.
      const tick = Math.floor(f.t * 4);
      const conf = clamp(
        p.confidence - 0.24 * smooth(1.6, 11, d) + (hash(tick, i) - 0.5) * 0.016,
        0.5,
        0.99,
      );
      ctx.font = font(fontPx, 650);
      const name = "Broom";
      const nameW = ctx.measureText(name).width;
      const ly = y0 - 6;
      const lx = Math.min(x0, w - EDGE - nameW - 34);
      label(ctx, name, lx, ly);
      ctx.font = font(fontPx, 500);
      if (!pulled) label(ctx, CONF[Math.round(conf * 100)] ?? "", lx + nameW + 6, ly);
      if (pulled) {
        // The check: two strokes in flag pink after the name.
        const cx = lx + nameW + 8;
        const cy = ly - fontPx * 0.36;
        const s = fontPx * 0.42;
        const draw = smooth(0, 0.25, f.t - p.pulledAt);
        ctx.lineWidth = 1.75;
        ctx.strokeStyle = FLAG;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(cx + s * 0.7 * Math.min(1, draw * 2), cy + s * 0.7 * Math.min(1, draw * 2));
        if (draw > 0.5) {
          const v = (draw - 0.5) * 2;
          ctx.lineTo(cx + s * 0.7 + s * 1.2 * v, cy + s * 0.7 - s * 1.5 * v);
        }
        ctx.stroke();
      } else {
        const below = y1 + fontPx + 4 < h - EDGE;
        label(ctx, RANGE_TEXT[Math.round(d * 10)] ?? "", lx, below ? y1 + fontPx + 4 : y1 - 5);
      }
    }
    ctx.globalAlpha = 1;
  }

  // Minimap: heading-up, the rover low in the frame, 26 m across.
  const SPAN = 26;
  const m = { k: 1, ox: 0, oy: 0, x: 0, z: 0, fx: 1, fz: 0, px: 0, py: 0 };
  /** World (x, z) to map pixels, into m.px / m.py. Right of heading is (-fz, fx). */
  const toMap = (x: number, z: number) => {
    const dx = x - m.x;
    const dz = z - m.z;
    m.px = m.ox + (dx * -m.fz + dz * m.fx) * m.k;
    m.py = m.oy - (dx * m.fx + dz * m.fz) * m.k;
  };
  const lineTo = (c: CanvasRenderingContext2D, x: number, z: number, move = false) => {
    toMap(x, z);
    if (move) c.moveTo(m.px, m.py);
    else c.lineTo(m.px, m.py);
  };

  function drawMap(f: HudFrame) {
    if (!mtx || mw === 0) return;
    const S = mw;
    const st = f.rover;
    m.k = S / SPAN;
    m.ox = S / 2;
    m.oy = S * 0.64;
    m.x = st.x;
    m.z = st.z;
    m.fx = Math.cos(st.heading);
    m.fz = -Math.sin(st.heading);
    mtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    mtx.clearRect(0, 0, S, S);
    mtx.fillStyle = "rgba(22, 17, 9, 0.5)";
    mtx.fillRect(0, 0, S, S);
    mtx.save();
    mtx.beginPath();
    mtx.rect(0, 0, S, S);
    mtx.clip();
    const z0 = rowZ(0);
    const half = ROW_SPACING / 2;
    // The row ahead, planned: a fine dashed centre line.
    mtx.setLineDash(DASH);
    mtx.lineWidth = 1;
    mtx.strokeStyle = "rgba(255, 250, 238, 0.4)";
    mtx.beginPath();
    lineTo(mtx, st.x, z0, true);
    lineTo(mtx, f.rowEnd, z0);
    mtx.stroke();
    mtx.setLineDash(NO_DASH);
    // The swath swept so far.
    mtx.fillStyle = "rgba(255, 244, 214, 0.3)";
    mtx.beginPath();
    lineTo(mtx, f.startX, z0 - half, true);
    lineTo(mtx, st.x, z0 - half);
    lineTo(mtx, st.x, z0 + half);
    lineTo(mtx, f.startX, z0 + half);
    mtx.closePath();
    mtx.fill();
    // What the camera sees: a wedge ahead.
    const cone = 9 * m.k;
    const spread = Math.tan(0.52) * cone;
    mtx.fillStyle = "rgba(255, 250, 238, 0.12)";
    mtx.beginPath();
    mtx.moveTo(m.ox, m.oy);
    mtx.lineTo(m.ox - spread, m.oy - cone);
    mtx.lineTo(m.ox + spread, m.oy - cone);
    mtx.closePath();
    mtx.fill();
    // Plants seen (rings) and pins (pink dots).
    const targets = plan.targets;
    mtx.lineWidth = 1;
    for (let i = 0; i < targets.length; i++) {
      const p = targets[i];
      if (!p) continue;
      toMap(p.x, p.z);
      if (m.px < -4 || m.px > S + 4 || m.py < -4 || m.py > S + 4) continue;
      mtx.beginPath();
      if (f.t >= p.pulledAt) {
        mtx.fillStyle = FLAG;
        mtx.arc(m.px, m.py, 2.2, 0, Math.PI * 2);
        mtx.fill();
      } else if (f.seenX(p.x, p.z)) {
        mtx.strokeStyle = f.lock?.target === i ? FLAG : "rgba(255, 250, 238, 0.9)";
        mtx.arc(m.px, m.py, 2, 0, Math.PI * 2);
        mtx.stroke();
      }
    }
    // The rover.
    mtx.fillStyle = INK;
    mtx.beginPath();
    mtx.moveTo(m.ox, m.oy - 5.5);
    mtx.lineTo(m.ox + 4, m.oy + 4);
    mtx.lineTo(m.ox, m.oy + 2);
    mtx.lineTo(m.ox - 4, m.oy + 4);
    mtx.closePath();
    mtx.fill();
    mtx.restore();
    mtx.strokeStyle = "rgba(255, 250, 238, 0.75)";
    mtx.lineWidth = 1;
    brackets(mtx, 0.5, 0.5, S - 0.5, S - 0.5, 8);
  }

  return {
    resize,
    draw(f: HudFrame, brackets: boolean, headlineUp: boolean) {
      headline = headlineUp;
      drawBrackets(f, brackets);
      drawMap(f);
    },
  };
}
