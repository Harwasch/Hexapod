/**
 * The player's overlay data, `film.json`: per-frame cameras for both crops, the robot's root, the
 * counters, the pins and the lawnmower rows, all in Blender coordinates (Z up), rounded and
 * flattened so the page fetches tens of kB, not the whole timeline.
 *
 *   fromTimeline(timeline, world)  the real thing, from tools/film/timeline/out/*.json
 *   placeholder(chapters)          a synthetic stand-in with the same shape, until those land
 *
 * Schema (version 1), N = total frames:
 *   { version, fps, frames: N, chapters: [{ id, start, frames, hold }],
 *     cameras: { wide|tall: { pos: [3N], look: [3N], fov: [N] } },   fov vertical, degrees
 *     robot: [3N], pulled: [N], acres: [N], reveal: [N],               reveal = rows mapped (k + fraction)
 *     pins: [4M] (x, y, z, global frame the plant comes out), rows: [[3K] polyline per row] }
 */
import { CROPS, FPS, withStarts } from "./chapters.mjs";

const r3 = (v) => Math.round(v * 1000) / 1000;

/** First present key of `object` among `names`. */
function pick(object, names, what) {
  for (const name of names) if (object && object[name] !== undefined) return object[name];
  throw new Error(
    `timeline: no ${what} (tried ${names.join(", ")}; have ${Object.keys(object ?? {}).join(", ")})`,
  );
}

const vec = (v) => (Array.isArray(v) ? v : [v.x, v.y, v.z]);

/** Height of the terrain at (x, y): the finest world.json grid that covers it, bilinear. */
export function heightAt(world, x, y) {
  const grids = [...(world.terrain?.grids ?? [])].sort((a, b) => a.spacing - b.spacing);
  for (const g of grids) {
    const fi = (x - g.x0) / g.spacing;
    const fj = (y - g.y0) / g.spacing;
    if (fi < 0 || fj < 0 || fi > g.nx - 1 || fj > g.ny - 1) continue;
    const i = Math.min(g.nx - 2, Math.floor(fi));
    const j = Math.min(g.ny - 2, Math.floor(fj));
    const u = fi - i;
    const v = fj - j;
    const h = (ii, jj) => g.heights[jj * g.nx + ii];
    return (
      h(i, j) * (1 - u) * (1 - v) +
      h(i + 1, j) * u * (1 - v) +
      h(i, j + 1) * (1 - u) * v +
      h(i + 1, j + 1) * u * v
    );
  }
  return 0;
}

/** A row from `from` to `to`, draped on the terrain every ~3 m (the overlay is projected, not painted). */
function drape(world, from, to) {
  const [ax, ay] = from;
  const [bx, by] = to;
  const steps = Math.max(1, Math.ceil(Math.hypot(bx - ax, by - ay) / 3));
  const out = [];
  for (let s = 0; s <= steps; s++) {
    const x = ax + ((bx - ax) * s) / steps;
    const y = ay + ((by - ay) * s) / steps;
    // A hand's width above the ground, so grass tops do not swallow the line.
    out.push(r3(x), r3(y), r3(heightAt(world, x, y) + 0.08));
  }
  return out;
}

/** From the timeline exporter's output (tools/film/timeline/README.md). */
export function fromTimeline(timeline, world) {
  const fps = timeline.fps ?? FPS;
  const chapters = withStarts(
    pick(timeline, ["chapters"], "chapters").map((c) => ({
      id: c.id ?? c.name,
      frames: c.frames,
      hold: c.hold,
      seconds: c.seconds,
      source: c.source,
    })),
  );
  const n = chapters.reduce((sum, c) => sum + c.frames, 0);
  const frames = pick(timeline, ["frames"], "per-frame list");
  if (frames.length !== n) throw new Error(`timeline: ${frames.length} frames, chapters say ${n}`);
  const cameras = {};
  for (const crop of Object.keys(CROPS)) {
    const pos = [];
    const look = [];
    const fov = [];
    for (const f of frames) {
      const cam = pick(pick(f, ["camera", "cameras"], "camera"), [crop], `${crop} camera`);
      pos.push(...vec(pick(cam, ["pos", "position"], "camera position")).map(r3));
      look.push(...vec(pick(cam, ["look", "lookAt", "target"], "camera look-at")).map(r3));
      fov.push(r3(pick(cam, ["fov", "fovDeg"], "camera fov")));
    }
    cameras[crop] = { pos, look, fov };
  }
  const robot = frames.flatMap((f) => vec(f.robot?.root ?? f.robot?.pos ?? f.root).map(r3));
  const pulled = frames.map((f) => pick(f, ["pulled"], "pulled count"));
  const acres = frames.map((f) => r3(pick(f, ["acres"], "acres")));
  const rows = pick(world, ["rows"], "rows").map((row) => drape(world, row.from, row.to));
  const reveal = frames.map((_, i) => r3(revealAt(rows, robot.slice(i * 3, i * 3 + 3))));
  const byId = new Map(pick(world, ["broom"], "broom targets").map((t) => [t.id, t.pos]));
  const pins = pick(timeline, ["pulls"], "pull events").flatMap((e) => {
    const at = byId.get(e.plant);
    // A pin goes in once the plant is out of the ground.
    return at ? [...at.map(r3), Math.ceil(e.lift ?? e.grip)] : [];
  });
  return {
    version: 1,
    fps,
    frames: n,
    chapters,
    cameras,
    robot,
    pulled,
    acres,
    reveal,
    pins,
    rows,
  };
}

/** Rows mapped when the robot stands at `p`: index of its row plus the fraction walked along it. */
export function revealAt(rows, p) {
  let best = 0;
  let bestD = Infinity;
  let along = 0;
  rows.forEach((row, k) => {
    const n = row.length / 3;
    const ax = row[0];
    const ay = row[1];
    const bx = row[(n - 1) * 3];
    const by = row[(n - 1) * 3 + 1];
    const dx = bx - ax;
    const dy = by - ay;
    const len2 = dx * dx + dy * dy || 1;
    const t = Math.min(1, Math.max(0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / len2));
    const d = Math.hypot(ax + dx * t - p[0], ay + dy * t - p[1]);
    if (d < bestD) {
      bestD = d;
      best = k;
      along = t;
    }
  });
  return best + along;
}

/* ---------- Placeholder ---------- */

const SWATH = { x0: -60, x1: 60, y0: -54, y1: 54 };
const ROW_SPACING = 2.7;
const ROWS = Math.floor((SWATH.y1 - SWATH.y0) / ROW_SPACING);
const ACRES = ((SWATH.x1 - SWATH.x0) * (SWATH.y1 - SWATH.y0)) / 4046.86;
const lerp = (a, b, t) => a + (b - a) * t;
const ease = (t) => t * t * (3 - 2 * t);

function random(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Row k, Blender y (row 0 at the bottom of the slope, -y), walked +x on even rows. */
const rowY = (k) => SWATH.y0 + ROW_SPACING / 2 + ROW_SPACING * k;
function robotAt(reveal) {
  const k = Math.min(ROWS - 1, Math.floor(reveal));
  const f = Math.min(1, reveal - k);
  const x0 = SWATH.x0 + 1.5;
  const x1 = SWATH.x1 - 1.5;
  return [k % 2 === 0 ? lerp(x0, x1, f) : lerp(x1, x0, f), rowY(k), 0];
}

/**
 * A synthetic film with the real one's shape: an aerial that descends to the robot, rides along
 * row 0, climbs back to a map view while the whole pass runs, and holds. Flat ground (z = 0).
 */
export function placeholder(chapterList) {
  const chapters = withStarts(chapterList);
  const n = chapters.reduce((sum, c) => sum + c.frames, 0);
  const byId = Object.fromEntries(chapters.map((c) => [c.id, c]));
  const local = (id, f) => {
    const c = byId[id];
    return c ? Math.min(1, Math.max(0, (f - c.start) / Math.max(1, c.frames - 1))) : 0;
  };
  const chaseEnd = (-42 - (SWATH.x0 + 1.5)) / (SWATH.x1 - SWATH.x0 - 3);
  const revealOf = (f) => {
    const c = chapters.find((ch) => f >= ch.start && f < ch.start + ch.frames)?.id;
    if (c === "opening" || c === "descent") return 0;
    if (c === "chase") return chaseEnd * local("chase", f);
    if (c === "overview") return lerp(chaseEnd, ROWS, ease(local("overview", f)));
    return ROWS;
  };
  const reveal = [];
  const robot = [];
  for (let f = 0; f < n; f++) {
    const r = revealOf(f);
    reveal.push(r3(r));
    robot.push(...robotAt(r).map(r3));
  }
  const aerial = { pos: [-52, -392, 84], look: [-4, 40, 30], fov: 21 };
  const map = { pos: [-46, -168, 150], look: [7, 0, 12], fov: 34 };
  const cameras = {};
  for (const crop of Object.keys(CROPS)) {
    const tall = crop === "tall";
    const pos = [];
    const look = [];
    const fov = [];
    for (let f = 0; f < n; f++) {
      const rb = robot.slice(f * 3, f * 3 + 3);
      const near = {
        pos: [rb[0] + 3, rb[1] - 7, 2.2],
        look: [rb[0], rb[1], 0.5],
        fov: tall ? 46 : 32,
      };
      const c = chapters.find((ch) => f >= ch.start && f < ch.start + ch.frames)?.id;
      let shot = aerial;
      let blend = 0;
      let to = near;
      if (c === "descent") blend = ease(local("descent", f));
      else if (c === "chase") blend = 1;
      else if (c === "overview") {
        shot = near;
        to = map;
        blend = ease(Math.min(1, local("overview", f) / 0.7));
      } else if (c === "map" || c === "end") {
        shot = map;
        to = { ...map, look: [7, 0, 30] };
        blend = c === "end" ? ease(local("end", f)) : 0;
      }
      for (let i = 0; i < 3; i++) {
        pos.push(r3(lerp(shot.pos[i], to.pos[i], blend)));
        look.push(r3(lerp(shot.look[i], to.look[i], blend)));
      }
      fov.push(r3(lerp(shot.fov, to.fov, blend)));
    }
    cameras[crop] = { pos, look, fov };
  }
  const rows = Array.from({ length: ROWS }, (_, k) => {
    const [x0, x1] =
      k % 2 === 0 ? [SWATH.x0 + 1.5, SWATH.x1 - 1.5] : [SWATH.x1 - 1.5, SWATH.x0 + 1.5];
    return [x0, rowY(k), 0, x1, rowY(k), 0];
  });
  const next = random(11);
  const pins = [];
  for (let i = 0; i < 412; i++) {
    const x = lerp(SWATH.x0 + 1, SWATH.x1 - 1, next());
    const k = Math.floor(next() * ROWS);
    const y = rowY(k) + (next() - 0.5) * 2;
    const along = (x - (SWATH.x0 + 1.5)) / (SWATH.x1 - SWATH.x0 - 3);
    const at = k + (k % 2 === 0 ? along : 1 - along);
    const lift = reveal.findIndex((r) => r >= at);
    pins.push(r3(x), r3(y), 0, lift < 0 ? n - 1 : lift);
  }
  const pinFrames = [];
  for (let i = 3; i < pins.length; i += 4) pinFrames.push(pins[i]);
  const pulled = reveal.map((_, f) => pinFrames.filter((l) => l <= f).length);
  const acres = reveal.map((r) => r3((r / ROWS) * ACRES));
  return {
    version: 1,
    fps: FPS,
    frames: n,
    placeholder: true,
    chapters,
    cameras,
    robot,
    pulled,
    acres,
    reveal,
    pins,
    rows,
  };
}
