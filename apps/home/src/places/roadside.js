import survey from "./roadside/survey.json";

const P = window.Place;
const { V, SK, chain, T, RZ, RY, RX, at, path } = P;
const k = 5 / 13,
  world = SK(k);
const site = (x, y, z = 0) => [x * k, y * k, z * k];
const period = 12;

// Solve in metres. The pole selects which side of the limb bends outwards.
function limb(a, b, pole, l, r) {
  const d = V.sub(b, a),
    h = V.len(d),
    axis = V.norm(d);
  const out = V.norm(V.sub(pole, V.mul(axis, V.dot(axis, pole))));
  const reach = (h * h + l * l - r * r) / (2 * h);
  return V.add(
    a,
    V.add(V.mul(axis, reach), V.mul(out, Math.sqrt(Math.max(0, l * l - reach * reach)))),
  );
}
function segment(a, b, side, len) {
  const v = V.sub(b, a),
    z = V.norm(v),
    x = V.norm(V.cross(z, side));
  return new Float32Array([...x, 0, ...V.cross(z, x), 0, ...V.mul(v, 1 / len), 0, ...a, 1]);
}

function cast(time, _, date = "dec") {
  const L = [],
    blobs = [];
  const july = date === "jul",
    phase = (time * Math.PI) / 6;
  const put = (name, ...transforms) => L.push([name, chain(world, ...transforms)]);
  for (const i of july ? [0, 1] : [0]) {
    const name = "crew" + i;
    const q = phase * (i ? 2 : 3) + i * 1.3 + (july ? 1.4 : 0.79);
    const reach = (1 - Math.cos(q)) * 0.5;
    const busy = i === Number(july);
    const bend = busy ? 0.046 + 0.441 * reach : 0.069 + 0.13 * reach;
    const heading = i ? -2.16 : july ? -0.44 : -0.68;
    const base = i ? [8.13, 5.87, 0] : [july ? 4.79 : 6.1, 5.35, 0];
    const root = chain(T(...base), RZ(heading));
    const direction = (x, y, z) => V.sub(at(root, [x, y, z]), base);
    const side = direction(0, 1, 0);
    const height = 0.91 - 0.07 * reach * Number(busy);
    // Settle onto the leading boot as the jaws descend. The loaded
    // shoulder drops while the free one follows the tip of the tool.
    const transfer = busy ? reach : 0.21;
    const hip = [-0.046 + 0.074 * transfer, 0.048 - 0.093 * transfer, height];
    const chest = chain(
      root,
      T(...hip),
      RZ(0.246 * transfer - 0.14 + 0.11 * Math.sin(q)),
      RY(bend),
      RX(-0.103 + 0.191 * transfer + 0.026 * Math.sin(phase * 3)),
    );
    put(name + "chest", chest);
    put(
      name + "face",
      chest,
      T(0.02, 0, 0.529),
      RZ(-0.276 + 0.241 * Math.cos(phase * 2 + i)),
      RY((busy ? 0.058 : 0.02) + 0.11 * Math.sin(q)),
    );
    for (const j of [-1, 1]) {
      const foot = chain(root, T(-j * (busy ? 0.189 : 0.093), j * 0.154, 0), RZ(j * 0.181));
      put(name + "boot", foot);
      const sole = at(foot, [0.043, 0, 0]);
      blobs.push([sole[0] * k, sole[1] * k, 0.234 * k, 0.122 * k, heading + j * 0.181, 0.71]);
      const thigh = at(root, V.add(hip, [0, j * 0.093, 0])),
        ankle = at(foot, [0, 0, 0.11]);
      const knee = limb(thigh, ankle, direction(1, j * 0.19, 0.12), 0.437, 0.408);
      put(name + "thigh", segment(thigh, knee, side, 0.448));
      put(name + "calf", segment(knee, ankle, side, 0.426));

      // The handle frame owns the glove and the tool. Both hands stay on
      // their loads as the shoulders dip and the weighted bag swings.
      const grip =
        j < 0
          ? chain(
              root,
              T(
                (busy ? 0.244 : 0.179) + 0.169 * reach,
                -0.285 - 0.065 * Math.sin(q),
                1.048 - 0.15 * reach,
              ),
              RZ(0.39 * Math.sin(q) - 0.27),
              RY(busy ? 0.74 + 0.4 * reach : 0.36 + 0.34 * reach),
            )
          : chain(
              root,
              T(
                (busy ? 0.178 : 0.147) + 0.078 * Math.cos(q),
                0.385 + 0.017 * reach,
                0.85 - 0.039 * reach,
              ),
              RZ(0.281 * Math.sin(q)),
              RX(0.055 * Math.cos(q)),
              RY(-0.094 * Math.sin(q)),
            );
      put(j < 0 ? "grabber" : "liner" + i, grip);
      put(j < 0 ? "gloveR" : "glove", grip);
      const shoulder = at(chest, [0, j * 0.178, 0.409]),
        palm = at(grip, [0, 0, 0]);
      const elbow = limb(
        shoulder,
        palm,
        direction(-0.72, j * (busy ? 0.39 : 0.68), -0.87),
        0.318,
        0.294,
      );
      put(name + "sleeve", segment(shoulder, elbow, side, 0.318));
      put(name + "fore", segment(elbow, palm, side, 0.294));
    }
  }
  if (!july) {
    const perch = chain(T(10.31, 3.607, 0.775), RZ(-0.37));
    put("lark", perch);
    const turn = 0.76 * Math.sin(3 * phase + 0.4);
    put("larkHead", perch, T(0.032, 0, 0.121), RZ(turn), RY(0.13 * Math.sin(phase * 7)));

    for (const [i, x, y] of [
      [0, 4.24, 7.22],
      [1, 7.45, 6.87],
      [2, 8.1, 7.46],
    ]) {
      const a = phase * (i + 2) + i * 2.73;
      const body = chain(
        T(
          x + 0.51 * Math.cos(a),
          y + 0.26 * Math.sin(a),
          1.02 + 0.197 * Math.sin(a * 3.0) + i * 0.09,
        ),
        RZ(a + 1.57),
        RY(-0.23 * Math.cos(a * 2)),
      );
      put("swallowtail", body);
      for (const s of [-1, 1])
        put("wing" + s, body, RX(s * (0.51 + 0.8 * Math.sin(phase * (93 + 2 * i) + i))));
    }
  }
  return { L, blobs, contactZ: 0.001, floor: 0, shadow: 0.39, dusk: 0.41, all: period, move: null };
}

// The bank is surveyed at 10 cm centres. Machine and drag footprints use
// open cells only, while each tool can query the height independently.
const width = 130,
  height = 120,
  step = k * 0.1;
const decode = (s) => Uint8Array.from(atob(s), (v) => v.charCodeAt(0));
const mm = new DataView(decode(survey.height).buffer);
const heights = Float32Array.from(
  { length: width * height },
  (_, i) => (mm.getInt16(2 * i, true) * k) / 1000,
);
const closed = decode(survey.closed);
const ground = { width, height, step, heights, closed };
function heightAt(x, y) {
  const u = P.clamp(x / step - 0.5, 0, width - 1),
    v = P.clamp(y / step - 0.5, 0, height - 1);
  const a = Math.min(Math.floor(u), width - 2),
    b = Math.min(Math.floor(v), height - 2);
  const line = (j) => heights[j * width + a] * (1 - u + a) + heights[j * width + a + 1] * (u - a);
  return line(b) * (1 - v + b) + line(b + 1) * (v - b);
}
function clear(l, b, r, t, level = false) {
  if (l < 0 || b < 0 || r > width * step || t > height * step) return false;
  for (let j = Math.floor(b / step); j < Math.ceil(t / step); j++)
    for (let i = Math.floor(l / step); i < Math.ceil(r / step); i++) {
      const u = j * width + i;
      if (closed[u] || (level && heights[u] !== 0)) return false;
    }
  return true;
}
const work = survey.sites.map((p, i) => {
  const id = String(i + 1).padStart(2, "0");
  return { before: "litter_" + id, after: "native_" + id, at: site(...p) };
});
const keep = ["keep_01", "keep_02", "keep_03"];
const obstacles = ["basket", "case", "bollard", "pail", "barrier"];
const scenery = [
  "section",
  "rug",
  "stones",
  "rail",
  "closure",
  "fence",
  "meadow",
  "flowers",
  "drifts",
  "margin",
];
const crowns = ["crown01", "crown02"];
const flat = [...scenery, ...crowns, ...work.flatMap((w) => [w.before, w.after])];
const pickup = site(2.69, 5.32).slice(0, 2);
const start = [...pickup, 0];
const sim = {
  ground,
  heightAt,
  work,
  keep,
  obstacles,
  flat,
  fixed: [...flat, ...keep],
  group: {},
  blocked: (x, y, r) => !clear(x - r, y - r, x + r, y + r),
  restore(parts, completed) {
    for (const p of parts) {
      const i = +p.name.slice(-2);
      if (p.name === work[i - 1]?.before) p.hidden = completed.has(i);
      if (p.name === work[i - 1]?.after) p.hidden = !completed.has(i);
    }
  },
  canPlace(p, dx, dy, parts) {
    const l = p.min[0] + dx,
      b = p.min[1] + dy,
      r = p.max[0] + dx,
      t = p.max[1] + dy;
    // Rigid flat-bottomed equipment needs a level seat.
    return (
      clear(l, b, r, t, true) &&
      !parts.some((q) => {
        if (q === p || scenery.includes(q.name) || crowns.includes(q.name)) return false;
        const [x, y] = q.goal || q.off;
        return l < q.max[0] + x && r > q.min[0] + x && b < q.max[1] + y && t > q.min[1] + y;
      })
    );
  },
  pickup,
  collection: site(1.39, 4.59),
  basket: "basket",
  drop: 0.259,
  rest: 0.049,
  stand: 0.271,
  toys: [
    [3.86, 5.31],
    [6.02, 6.12],
    [7.16, 4.71],
  ].map(([x, y]) => ["cplug", site(x, y, 0.072)]),
  parcel: site(2.01, 5.64, 0.143),
  goal: site(7.65, 5.47, 0.143),
  box: "plantbox",
  stops: ["basket", "case", "barrier", "pail"],
  start: { carry: start, tidy: start, look: start, clean: start, held: [...pickup, Math.PI] },
  size: { carry: 1.24, look: 1.18, tidy: 1.2, clean: 1.82 },
  jobs: {
    carry: "Carry a crate",
    look: "Check supplies",
    tidy: "Collect litter",
    clean: "Sweep the verge",
  },
  block: { part: "pail", by: [-1.25 * k, 0.57 * k], lift: 0.5 },
};
const camera = (n, eye, to) => ({
  n,
  eye,
  to,
  fov: 1.48,
  asp: 1.5,
  under: [
    [173, 193, 203],
    [55, 52, 67],
  ],
});
// The generic scan stops span the lane and the gully. Walk a closed loop
// on the level strip behind the rail, with a pause to look up the bank,
// one facing the inlet and another facing the traffic barrier.
function scanWalk(reverse) {
  const stops = [
    [4.46, 5.07, 2.16],
    [5.82, 4.87, -1.46],
    [8.4, 5.13, 0.18],
    [8.28, 6.1, 1.96],
    [5.52, 6.09, 2.7],
  ];
  if (reverse) stops.reverse();
  const move = { push: 0.8, hold: 1, nod: 0.1 };
  const steps = stops.flatMap(([x, y, face], i) => {
    const [u, v] = stops[(i + 1) % stops.length];
    return [
      { ...move, stay: 1.5, face, look: 0 },
      {
        ...move,
        go: [
          [x * k, y * k],
          [u * k, v * k],
        ],
        v: 0.99 * k,
      },
    ];
  });
  return { pl: P.plan(steps, k), spots: steps.filter((q) => q.stay), k };
}

P.define({
  name: "roadside",
  dir: "roadside/",
  k,
  days: ["March", "July", "Today"],
  lamp: site(6, 3.84, 4.73),
  sun: [1.34, -1.24],
  room: [0, 0, 5, 4.6],
  eyes: [
    camera("Verge camera", site(1.15, 3.04, 4.94), site(5.63, 5.58, 0.45)),
    camera("Inlet camera", site(13.2, 1.41, 5.45), site(8.14, 4.91, 0.28)),
  ],
  sense: [
    { at: site(10.31, 5.4, 0.1) },
    { at: site(8.44, 11, 2.56) },
    { at: site(2.8, 3.47, 0.81) },
  ],
  read(t, e) {
    return [
      (4.1 + 0.12 * Math.sin(0.42 * t)).toFixed(1) + " cm",
      (73 - 8 * e + 0.13 * Math.cos(0.29 * t)).toFixed(1) + " °F",
      (5.8 - 2 * e + 0.53 * Math.sin(0.96 * t)).toFixed(1) + " mph",
    ];
  },
  stroll: scanWalk(false),
  strollBack: scanWalk(true),
  walk: {
    eye: path([
      site(1.56, 6.71, 1.68),
      site(3.6, 6.73, 1.68),
      site(5.37, 5.92, 1.61),
      site(6.94, 6.1, 1.61),
      site(7.47, 4.97, 1.62),
      site(9.19, 4.49, 1.61),
      site(10.1, 4.46, 1.51),
    ]),
    to: path([
      site(4.87, 7.56, 0.6),
      site(5.4, 5.2, 0.82),
      site(7.6, 8.0, 1.1),
      site(8.7, 6.3, 0.72),
      site(8.1, 5.84, 0.87),
      site(10.74, 5.55, -0.2),
      site(10.74, 7.52, 0.61),
    ]),
  },
  close: {
    x: [1.43, 3.62],
    z: [1.25, 0],
    y: 2.4,
    stand: 1.77,
    az: 0.32,
    el: 0.45,
    d: 3.61,
    to: [2.72, 2.33, 1.01],
    full: [2.46, 2.31, 0.13],
  },
  four: { az: 0.58, el: 0.54, d: 8.3, to: [2.5, 2.3, 1.18] },
  wind: crowns,
  farOnly: ["drifts"],
  solid: [...scenery, "water", "service", "sacks", "refuse"],
  pond: "water",
  grain: {
    rug: 1,
    stones: 1,
    section: 1,
    keep_01: 2,
    keep_02: 2,
    barrier: 2,
    keep_03: 3,
    rail: 4,
    service: 4,
  },
  section: "section",
  orbitDatum: -0.61,
  orbitScale: 1.105,
  orbitTurn: 0.136,
  glassFade: 0.52,
  byDate: true,
  cast,
  sim,
});
