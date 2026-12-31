import { studioReady } from "./studio.js";
// The tile name, original kit, distance, elevation, azimuth, narrow-column
// magnification, [studio asset, scale, optional pose] and pose. A fixed pose needs no animation loop.
const { Orbit, viewProj, chain, T, RZ, RY, RX, SK, four, human, at } = window.Place;
const TAU = Math.PI * 2;
const AQUA = [0.25, 0.82, 0.79];
// Use the original reduced-motion pose for objects whose whole housing
// used to wobble. Keep moving parts and the wall camera's slow pan.
const resting = Math.sin(2 * 0.6);
const tags = [
  ["tagcard", T(-0.02, -0.02, 0.02)],
  ["tagdisc", T(0.05, 0.055, -0.055)],
];
const badge = [
  ["tagcard", T(-0.016, -0.024, 0.013)],
  ["tagdisc", T(0.016, 0.028, -0.025)],
];
const tiles = [
  ["cam", "bots", 0.86, 0.14, -0.65, 1.5, ["camera", 0.81], pan],
  ["phone", "drone", 0.46, 0.16, -0.65, 1.5, ["phone", 1.03]],
  ["robot", "bots", 2, 0.2, -0.75, 1.5, ["robot", 0.985], dog],
  ["any", "drone", 0.66, 0.16, -0.65, 1.15, ["any", 1.455], [["tricam", T(-0.03, 0, 0.035)]]],
  [
    "thermal",
    "sensors",
    0.74,
    0.14,
    -0.7,
    1.42,
    ["thermal", 1.255],
    [["thermal", RZ(0.2 * resting)]],
  ],
  ["lidar", "sensors", 0.78, 0.3, -0.65, 1.15, ["lidar", 1.01], spin, rays],
  ["state", "bots", 3.5, 0.12, -0.7, 1.25, ["state", 1], walker, joints],
  ["tag", "sensors", 0.66, 0.12, -0.55, 1, ["tag", 2.12, badge], tags, rings],
  ["plc", "sensors", 0.86, 0.18, -0.62, 1.24, ["plc", 2.14], [["plc", T(0, 0.01, 0.03)]]],
  ["power", "sensors", 0.92, 0.24, -0.75, 1, ["power", 3.23], [["clamp", RZ(0.5)]]],
  ["vib", "sensors", 0.84, 0.3, -0.7, 1.12, ["vib", 2.58], vibrate],
  ["gauge", "sensors", 0.92, 0.14, -0.5, 1.18, ["gauge", 1.04], dial],
  ["puck", "bots", 0.8, 0.12, -1, 1.5, ["puck", 1.04], [["puck", SK(2.6)]]],
  ["air", "sensors", 0.82, 0.12, -0.6, 1.5, ["air", 1.32]],
  ["motion", "sensors", 0.72, 0.1, -0.45, 1.35, ["motion", 1.37], [["motion", RZ(0.12 * resting)]]],
  ["leak", "sensors", 0.76, 0.42, -0.7, 1.05, ["leak", 1], leak, drip],
  ["weather", "sensors", 0.92, 0.14, -0.8, 1.05, ["weather", 0.95], wind],
  ["scale", "sensors", 0.92, 0.24, -0.6, 1.22, ["scale", 0.97]],
];

export function registerTiles(view, control, source, calm) {
  for (const [id, kit, d, el, az, fit, upgrade, pose = [[id, SK(1)]], overlay] of tiles) {
    const [studio, scale, studioPose] = upgrade ?? [];
    const orbit = new Orbit({
      az,
      el,
      d,
      to: [0, 0, 0],
      lim: { el: [-0.3, 1.2], d: [d * 0.8, d * 1.25], az: [-Infinity, Infinity] },
    });
    const moving = typeof pose === "function";
    const tile = view("s-" + id, [kit], (v, w, h, dt, now) => {
      const { az: a, el: e } = orbit,
        c = Math.cos(e),
        D = (orbit.d * Math.max(1, (1.2 * h) / w)) / (h > w * 0.9 ? fit : 1);
      const cam = viewProj(
        [Math.cos(a) * c * D, Math.sin(a) * c * D, Math.sin(e) * D],
        [0, 0, 0],
        0.5,
        w / h,
        0.02,
        30,
      );
      const model = source(kit);
      const upgraded = studioReady(model, studio);
      const t = calm ? 2 : now,
        parts = moving ? pose(t) : upgraded && studioPose ? studioPose : pose;
      model.draw(cam, parts, options);
      overlay?.(model, cam, t, parts, upgraded);
    });
    const options = {
      tile: true,
      studio,
      scale,
      near: () => tile.on && options.studio,
      settled: () => {
        tile.dirty = true;
      },
    };
    tile.sensor = options;
    tile.dirty = true;
    tile.animated = !calm && !!(moving || overlay);
    control(tile, orbit);
    tile.el.removeAttribute("tabindex");
  }
}

// Test before clearing the shared WebGL surface or resizing the 2D copy.
// Finish the exponential orbit easing once displacement is subpixel.
export function redrawTile(v, r, w, h, dt, width, height) {
  if (r.bottom <= 0 || r.top >= height || r.right <= 0 || r.left >= width) return false;
  const o = v.orbit;
  const turning = o.az !== o.taz || o.el !== o.tel || o.d !== o.td;
  if (!turning && !v.dirty && !v.animated && v.el.width === w && v.el.height === h) return false;
  if (turning) {
    o.step(dt);
    if (
      Math.max(Math.abs(o.taz - o.az), Math.abs(o.tel - o.el), Math.abs(o.td / o.d - 1)) *
        Math.max(w, h) <
      0.1
    ) {
      o.az = o.taz;
      o.el = o.tel;
      o.d = o.td;
    }
  }
  v.dirty = false;
  return true;
}

function pan(t) {
  return [["cam", chain(RZ(0.25 * Math.sin(t * 0.7)), RY(0.2), SK(2.1))]];
}
function spin(t) {
  return [
    ["lidar", SK(1)],
    ["lidarhead", RZ(t * 3)],
  ];
}
function vibrate(t) {
  return [["vib", T(0.0025 * Math.sin(t * 61), 0, 0.01 + 0.003 * Math.sin(t * 47))]];
}
function wind(t) {
  return [
    ["weather", T(0, 0, 0.04)],
    ["cups", chain(T(0, 0.08, 0.2), RZ(t * 3.4))],
  ];
}
function dial(t) {
  return [
    ["gauge", SK(1)],
    [
      "needle",
      chain(T(0.0275, 0, 0.05), RX(0.55 + 0.3 * Math.sin(t * 0.9) + 0.05 * Math.sin(t * 5))),
    ],
  ];
}
function dog(t) {
  return four({ p: [0, 0, 0], h: 0, s: t * 0.5, sp: 0.8, v: 1 }, t, 0).L.map(
    ([name, m, ...rest]) => [name, chain(T(0, 0, -0.33), m), ...rest],
  );
}
function walker(t) {
  return human({ p: [0, 0, 0], h: 0, s: t * 0.5, sp: 0.85, v: 1 }, t, 0, 0, 0).L.map(
    ([name, m, ...rest]) => [name, chain(T(0, 0, -0.68), m), ...rest],
  );
}
function joints({ E }, cam, t, q) {
  const P = [];
  q.forEach(([n, m], i) => {
    if (n === "uhead" || n === "ubody") return;
    const p = at(m, [0, 0, 0]);
    P.push(p[0], p[1], p[2], 0.55 + 0.45 * Math.sin(t * 4 - i));
  });
  E.lines(cam, P, [...AQUA, 1], E.gl.POINTS, 5.5 * E.dpr, false);
}
function rays(sens, cam, t) {
  const S = [],
    a = t * 3;
  for (let i = -3; i < 4; i++)
    S.push([
      [0.1 * Math.cos(a), 0.1 * Math.sin(a), 0],
      [0.34 * Math.cos(a + i * 0.09), 0.34 * Math.sin(a + i * 0.09), 0],
      0.9,
      0,
    ]);
  sens.wire(cam, S, 0.006, AQUA, 0.8, true);
}
function rings(sens, cam, t, parts, upgraded) {
  const p = at(parts[1][1], [0, 0, 0]);
  for (let i = 0; i < 2; i++) {
    const u = (t * 0.45 + i / 2) % 1,
      S = [];
    for (let k = 0; k < 72; k++) {
      const a = (k / 72) * TAU,
        b = ((k + 1) / 72) * TAU,
        R = (0.068 + 0.075 * u) * (upgraded ? 0.45 : 1);
      S.push([
        [p[0], p[1] + R * Math.cos(a), p[2] + R * Math.sin(a)],
        [p[0], p[1] + R * Math.cos(b), p[2] + R * Math.sin(b)],
      ]);
    }
    sens.wire(cam, S, upgraded ? 0.003 : 0.007, AQUA, (1 - u) * 0.9, true);
  }
}
function leak(t) {
  const parts = [["leak", T(0, 0, 0.02)]];
  const u = (t * 0.7) % 1;
  if (u < 0.62) parts.push(["drop", T(0.13, -0.1, 0.19 - 0.24 * (u / 0.62) ** 2)]);
  return parts;
}
function drip(sens, cam, t) {
  const u = (t * 0.7) % 1;

  if (u >= 0.62) {
    const q = (u - 0.62) / 0.38;
    sens.ring(cam, [0.13, -0.1, -0.038], 0.02 + 0.05 * q, [0.6, 0.85, 1], 1 - q, 0.006, true);
  }
}

// A clear ignores the viewport. Pack the dirty tiles on the existing GL
// surface so they can share a clear and the browser can reuse one source
// image for every 2D copy. A large or independently resized tile can take
// a whole batch. No extra texture, context or scaling is needed.
export function drawTiles(engine, dirty, dt, now) {
  const { gl, canvas } = engine;
  let i = 0;
  while (i < dirty.length && !gl.isContextLost()) {
    const start = i;
    engine.begin(canvas.width, canvas.height);
    gl.enable(gl.SCISSOR_TEST);
    let x = 0,
      y = 0,
      row = 0;
    for (; i < dirty.length; i++) {
      const tile = dirty[i];
      const { width: w, height: h } = tile.el;
      if (x + w > canvas.width) {
        y += row;
        row = x = 0;
      }
      if (y + h > canvas.height) break;
      gl.viewport(x, y, w, h);
      gl.scissor(x, y, w, h);
      tile.draw(tile, w, h, dt, now);
      tile.left = x;
      tile.top = canvas.height - y - h;
      x += w;
      row = Math.max(row, h);
    }
    gl.disable(gl.SCISSOR_TEST);
    if (gl.isContextLost()) return;
    for (let j = start; j < i; j++) {
      const { el, ctx, left, top } = dirty[j];
      const { width: w, height: h } = el;
      ctx.clearRect(0, 0, w, h);
      ctx.drawImage(canvas, left, top, w, h, 0, 0, w, h);
    }
  }
}
