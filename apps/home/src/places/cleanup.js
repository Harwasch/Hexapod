import survey from "./cleanup/survey.json";

const P = window.Place;
const { V, T, RX, RY, RZ, SK, chain, at, path } = P;
const k = 5 / 13,
  metres = SK(k),
  site = (...p) => p.map((u) => u * k);
const { sin, cos, PI } = Math;

function along(a, b, side, length) {
  const d = V.sub(b, a),
    z = V.norm(d),
    x = V.norm(V.cross(z, side)),
    y = V.cross(z, x);
  return new Float32Array([...x, 0, ...y, 0, ...V.mul(d, 1 / length), 0, ...a, 1]);
}

// Project the bend direction onto the hinge plane and use the measured
// lengths of the two bones. The foot and tool frames own the endpoints.
function joint(a, b, pole, l, r) {
  const delta = V.sub(b, a),
    d = V.len(delta),
    u = V.norm(delta);
  const v = V.norm(V.cross(V.cross(u, pole), u));
  const x = (d * d + l * l - r * r) / (2 * d);
  return V.add(a, V.add(V.mul(u, x), V.mul(v, Math.sqrt(Math.max(0, l * l - x * x)))));
}

function cast(t, _, date = "dec") {
  const L = [],
    blobs = [],
    all = 12;
  const put = (name, ...frames) => L.push([name, chain(metres, ...frames)]);
  const phase = (2 * PI * t) / all;
  function worker(demo, sorting) {
    const name = demo && !sorting ? "crew0" : "crew1";
    const angle = sorting ? -2.61 : demo ? -0.89 : -0.164;
    const base = sorting ? [10.84, 6.42, 0] : demo ? [1.37, 2.72, 0] : [7.55, 5.87, 0];
    const root = chain(T(...base), RZ(angle));
    const hand = (...f) => chain(root, ...f);
    const push = 0.5 + 0.5 * sin((sorting ? 3 : 2) * phase + 0.34);
    const hip = [
      -0.051 + 0.045 * push,
      0.037 - 0.069 * push,
      0.911 - (sorting ? 0.09 : demo ? 0.068 : 0.023) * push,
    ];
    const bend = sorting ? 0.152 + 0.56 * push : demo ? 0.27 + 0.332 * push : 0.1 + 0.146 * push;
    const torso = hand(
      T(...hip),
      RZ((sorting ? 0.195 : 0.124) * sin(phase * 2) - 0.099),
      RY(bend),
      RX(0.055 * sin(phase * 3)),
    );
    put(name + "chest", torso);
    const brick = hand(
      T(0.396 + 0.093 * push, 0.045 * sin(phase * 3), 1.231 - 0.337 * push),
      RZ(0.135 * sin(phase * 3)),
      RX(0.28 * cos(phase * 3)),
    );
    if (sorting) {
      put("sortingVest", torso);
      put("recovered", brick);
    }
    put(
      name + "face",
      torso,
      T(0.02, 0, 0.529),
      RZ(demo ? 0.41 * cos(phase * 2) : 0.19 * sin(phase * 2)),
      RY((demo ? 0.34 : 0.22) + 0.113 * cos(phase * 3)),
    );
    const side = V.sub(at(root, [0, 1, 0]), base);
    const vial = hand(
      T(0.461 + 0.063 * push, -0.064 + 0.032 * sin(phase * 2), 1.132 + 0.076 * cos(phase * 2)),
    );
    const nozzle = chain(
      vial,
      T(0, 0, 0.11 + 0.058 * (1 - push)),
      RZ(-1.17 + 0.14 * sin(phase * 2)),
      RY(0.47 + 0.214 * push),
      T(-0.191, 0, 0),
    );
    for (const s of [-1, 1]) {
      const toe = hand(T(-s * (demo ? 0.172 : 0.12), s * 0.167, 0), RZ(s * 0.213));
      put(name + "boot", toe);
      const [x, y] = at(toe, [0.045, 0, 0]);
      blobs.push([x * k, y * k, 0.23 * k, 0.105 * k, angle + s * 0.213, 0.74]);
      const upper = at(root, V.add(hip, [0, s * 0.093, 0])),
        ankle = at(toe, [0, 0, 0.11]);
      const knee = joint(upper, ankle, V.sub(at(root, [1, 0.24 * s, 0]), base), 0.437, 0.408);
      put(name + "thigh", along(upper, knee, side, 0.448));
      put(name + "calf", along(knee, ankle, side, 0.426));
      const grip = sorting
        ? chain(brick, T(0, s * 0.106, 0))
        : demo
          ? s < 0
            ? hand(
                T(0.327 + 0.108 * push, -0.232 - 0.11 * sin(phase * 4), 0.958 - 0.206 * push),
                RZ(0.24 * cos(phase * 2)),
                RY(0.75 + 0.58 * push),
              )
            : hand(
                T(0.373 + 0.048 * cos(phase * 3), 0.134, 1.182 + 0.081 * cos(phase * 2)),
                RZ(-0.43),
                RY(-0.32),
              )
          : s < 0
            ? vial
            : nozzle;
      if (sorting) put("palm" + s, grip);
      else {
        put(demo ? (s < 0 ? "probe" : "meter") : s < 0 ? "flask" : "wand", grip);
        put(s < 0 ? (demo ? "gloveR" : "gloveSample") : "glove", grip);
      }
      const shoulder = at(torso, [0.009, s * 0.178, 0.409]),
        palm = at(grip, [0, 0, 0]);
      const elbow = joint(
        shoulder,
        palm,
        V.sub(at(root, [-0.74 + 0.18 * push, s * (0.51 + 0.138 * sin(phase * 2 + s)), -1]), base),
        0.318,
        0.294,
      );
      put(name + "sleeve", along(shoulder, elbow, side, 0.318));
      put(name + "fore", along(elbow, palm, side, 0.294));
    }
    if (!demo) {
      const a = [8.42, 5.86, 0.995],
        b = at(nozzle, [-0.089, 0, 0]);
      let last = a;
      for (let j = 1; j <= 12; j++) {
        const u = j / 12;
        const point = V.add(
          V.add(V.mul(a, 1 - u), V.mul(b, u)),
          V.mul([0.028, 0.093, 0.175], 4 * u * (1 - u)),
        );
        put("hose", along(last, point, [0, 1, 0], 1));
        last = point;
      }
      for (const [i, x, y, z, az] of [
        [0, 8.987, 5.282, 0.83, -1.86],
        [1, 5.09, 10.59, 3.897, 0.542],
      ]) {
        const post = chain(T(x, y, z), RZ(az));
        put(i ? "dove" : "lark", post);
        put(
          i ? "doveHead" : "larkHead",
          post,
          i ? T(0.062, 0, 0.174) : T(0.032, 0, 0.121),
          RZ(0.72 * sin((3 + i) * phase + i)),
          RY(0.16 * cos(phase * 7 + i)),
        );
      }
      for (const [i, x, y] of [
        [0, 5.73, 2.62],
        [1, 6.25, 1.78],
        [2, 8.11, 7.79],
        [3, 4.4, 7.42],
        [4, 9.22, 3.21],
        [5, 2.18, 2.82],
      ]) {
        const a = phase * (i + 2) + i;
        const body = chain(
          T(x + 0.384 * sin(a), y - 0.332 * cos(a), 1.21 + 0.144 * sin(a * 2 + i)),
          RZ(a),
          RY(0.23 * sin(a * 3)),
        );
        put("swallowtail", body);
        for (const s of [-1, 1])
          put("wing" + s, body, RX(s * (0.42 + 0.88 * sin(phase * (93 + i * 2) + i))));
      }
    }
  }
  worker(date === "jul", false);
  if (date === "jul") worker(true, true);
  return { L, blobs, all, contactZ: 0.001, floor: 0, shadow: 0.38, dusk: 0.39 };
}

const bytes = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const step = 0.1 * k,
  width = 130,
  height = 120,
  closed = bytes(survey.closed);
const source = new DataView(bytes(survey.height).buffer);
const heights = Float32Array.from(closed, (_, i) => (source.getInt16(i * 2, true) * k) / 1000);
function heightAt(x, y) {
  const u = P.clamp(x / step - 0.5, 0, width - 1),
    v = P.clamp(y / step - 0.5, 0, height - 1);
  const i = Math.min(width - 2, Math.floor(u)),
    j = Math.min(height - 2, Math.floor(v)),
    n = j * width + i;
  const line = (a) => heights[a] + (heights[a + 1] - heights[a]) * (u - i);
  return line(n) + (line(n + width) - line(n)) * (v - j);
}
function excluded(left, bottom, right, top) {
  if (left < 0 || bottom < 0 || right > width * step || top > height * step) return true;
  for (let i = Math.floor(left / step); i < Math.ceil(right / step); i++)
    for (let j = Math.floor(bottom / step); j < Math.ceil(top / step); j++)
      if (closed[j * width + i]) return true;
  return false;
}
const crowns = ["crown01", "crown02", "crown03"];
const meadow = ["section", "stones", "rug", "margin", "flowers", "meadow", "drifts"];
const fixed = [...meadow, ...crowns, "grape", "well", "stems", "brickwork"];
const pickup = site(2.68, 5.44),
  start = [...pickup, 0];
const sim = {
  ground: { width, height, step, heights, closed },
  heightAt,
  fixed,
  flat: fixed,
  group: {},
  obstacles: ["basket", "case", "cooler", "pail", "chest"],
  blocked: (x, y, r) => excluded(x - r, y - r, x + r, y + r),
  canPlace(p, dx, dy, parts) {
    const l = p.min[0] + dx,
      b = p.min[1] + dy,
      r = p.max[0] + dx,
      t = p.max[1] + dy;
    if (excluded(l, b, r, t)) return false;
    return parts.every((q) => {
      if (p === q || fixed.includes(q.name)) return true;
      const [x, y] = q.goal || q.off;
      return l >= q.max[0] + x || r <= q.min[0] + x || b >= q.max[1] + y || t <= q.min[1] + y;
    });
  },
  pickup,
  collection: site(1.37, 4.56, 0),
  basket: "basket",
  drop: 0.259,
  rest: 0.049,
  stand: 0.271,
  toys: [
    [3.71, 5.61],
    [4.87, 4.43],
    [6.29, 5.82],
  ].map(([x, y]) => ["cplug", site(x, y, 0.072)]),
  box: "plantbox",
  parcel: site(2.01, 5.64, 0.143),
  goal: site(6.04, 4.56, 0.143),
  stops: ["basket", "chest", "case", "cooler"],
  start: { carry: start, tidy: start, look: start, clean: start, held: [...pickup, PI] },
  size: { carry: 1.24, look: 1.18, tidy: 1.2, clean: 1.82 },
  jobs: {
    carry: "Carry a crate",
    look: "Check supplies",
    tidy: "Collect bottles",
    clean: "Sweep the path",
  },
  block: { part: "cooler", by: site(-1.25, 0.38), lift: 0.5 },
};

function stroll(back) {
  const waypoints = [
    [4.21, 4.76, 1.76],
    [6.07, 4.47, 0.82],
    [9.75, 4.41, 2.14],
    [10.21, 4.83, 2.46],
    [6.1, 4.26, 1.81],
    [4.51, 5.83, 2.84],
  ];
  if (back) waypoints.reverse();
  const steps = [];
  for (const [i, [x, y, face]] of waypoints.entries()) {
    const next = waypoints[(i + 1) % waypoints.length];
    const gait = { push: 0.8, hold: 1, nod: 0.1 };
    steps.push(
      { ...gait, stay: 1.58, face, look: 0 },
      { ...gait, go: [site(x, y), site(next[0], next[1])], v: 0.96 * k },
    );
  }
  return { pl: P.plan(steps, k), spots: steps.filter((q) => q.stay), k };
}
const camera = (n, eye, to) => ({
  n,
  eye,
  to,
  fov: 1.48,
  asp: 1.5,
  under: [
    [164, 185, 207],
    [55, 55, 62],
  ],
});
P.define({
  name: "cleanup",
  dir: "cleanup/",
  days: ["2023", "2025", "Today"],
  k,
  room: [0, 0, 5, 4.6],
  lamp: site(7, 4, 4.52),
  sun: [0.97, 1.285],
  eyes: [
    camera("Well camera", site(13, 3.67, 5.62), site(7.32, 5.83, 0.63)),
    camera("Meadow camera", site(1.15, 0.63, 5.84), site(5.82, 6.42, 1.04)),
  ],
  sense: [
    { at: site(8.987, 6.438, 0.83) },
    { at: site(5.13, 10.19, 2.04) },
    { at: site(3.28, 3.41, 0.32) },
  ],
  read(t, e) {
    return [
      (2.68 + 0.012 * sin(t * 0.19)).toFixed(2) + " m",
      (72 - 9 * e + 0.22 * sin(t * 0.4)).toFixed(1) + " °F",
      (26.5 + 0.21 * cos(t * 0.26)).toFixed(1) + "%",
    ];
  },
  stroll: stroll(false),
  strollBack: stroll(true),
  walk: {
    eye: path(
      [
        [3.97, 5.41, 1.63],
        [5.08, 5.37, 1.62],
        [6.29, 4.43, 1.61],
        [7.95, 4.24, 1.58],
        [9.13, 4.24, 1.61],
        [10.22, 4.75, 1.63],
        [10.34, 6, 1.62],
      ].map((p) => site(...p)),
    ),
    to: path(
      [
        [3.06, 7.32, 1.7],
        [5.13, 10.4, 2.08],
        [7.28, 6.03, 1.37],
        [7.81, 5.87, 1.19],
        [8.42, 5.86, 0.944],
        [8.54, 5.7, 1.07],
        [8.67, 8.6, 1.49],
      ].map((p) => site(...p)),
    ),
  },
  close: {
    x: [1.34, 3.68],
    z: [1.46, 0],
    y: 2.31,
    stand: 1.87,
    az: 0.37,
    el: 0.43,
    d: 3.68,
    to: [2.86, 2.31, 1.03],
    full: [2.41, 2.37, 0.16],
  },
  four: { az: 0.49, el: 0.54, d: 8.24, to: [2.5, 2.3, 0.95] },
  wind: crowns,
  farOnly: ["drifts"],
  solid: [
    ...fixed,
    "vessel",
    "gantry",
    "sampler",
    "enclosure",
    "sheet",
    "salvage",
    "bund",
    "reclaimed",
    "rubble",
  ],
  grain: {
    rug: 1,
    stones: 1,
    section: 1,
    stems: 2,
    brickwork: 3,
    well: 4,
    vessel: 4,
    bund: 4,
    gantry: 4,
    grape: 4,
    reclaimed: 3,
    salvage: 4,
  },
  section: "section",
  orbitDatum: -0.57,
  orbitScale: 1.095,
  orbitTurn: -0.093,
  byDate: true,
  cast,
  sim,
});
