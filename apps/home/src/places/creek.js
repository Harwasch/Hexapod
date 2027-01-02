import survey from "./creek/survey.json";
// A 13 m reach. Positions used by the page are scaled by k.
(function () {
  "use strict";
  const P = window.Place,
    { path } = P,
    k = 5 / 13;
  const camera = (n, eye, to) => ({
    n,
    eye,
    to,
    fov: 1.43,
    asp: 1.5,
    under: [
      [174, 199, 211],
      [42, 47, 71],
    ],
  });
  const keep = Array.from({ length: 8 }, (_, i) => "keep_0" + (i + 1));
  const { V, chain, T, RY, RZ, at, SK, smooth } = P,
    period = 16,
    pi = Math.PI;
  const wrap = (t) => ((t % period) + period) % period;
  const world = SK(k),
    frame = (p, h) => chain(T(...p), RZ(h));
  // The ankle target stays fixed during stance. During swing only that boot
  // travels, even while the carrier pivots to return the tray to the barrow.
  const stops = [
    [11.07, 0],
    [11.07, 0],
    [11.07, pi / 3],
    [11.07, (pi * 2) / 3],
    [11.07, pi],
    [10.74, pi],
    [10.26, pi],
    [9.78, pi],
    [9.3, pi],
    [8.82, pi],
    [8.34, pi],
    [7.86, pi],
    [7.38, pi],
    [6.9, pi],
    [6.9, pi],
    [6.9, pi * 1.25],
    [6.9, pi * 1.5],
    [6.9, pi * 1.75],
    [6.9, 2 * pi],
    [6.9, 2 * pi],
    [7.38, 2 * pi],
    [7.86, 2 * pi],
    [8.34, 2 * pi],
    [8.82, 2 * pi],
    [9.3, 2 * pi],
    [9.78, 2 * pi],
    [10.26, 2 * pi],
    [10.74, 2 * pi],
    [11.07, 2 * pi],
    [11.07, 2 * pi],
    [11.07, 2 * pi],
  ];
  const stay = (i) => stops[Math.max(0, Math.min(i, stops.length - 1))];
  function stride(t) {
    const s = Math.max(0, t * 2 - 1),
      i = Math.floor(s),
      u = s - i;
    const a = stay(i),
      b = stay(i + 1),
      h = a[1] + (b[1] - a[1]) * smooth(u);
    const x = a[0] + (b[0] - a[0]) * u;
    const speed = Math.min(1, Math.abs(b[0] - a[0]) * 4);
    const passing = speed * Math.sin(u * pi);
    const sway = (i % 2 ? -1 : 1) * passing;
    // A stance spans two body positions. Land between them so the hips
    // pass directly over the supporting boot halfway into the next step.
    const landing = (j) => [(stay(j - 1)[0] + stay(j)[0]) / 2, (stay(j - 1)[1] + stay(j)[1]) / 2];
    const boot = (j) => {
      const index = (j === 1 ? 1 : 0) === i % 2 ? i : i - 1;
      const start = landing(index),
        end = landing(index + 2),
        swing = i === index ? smooth(u) : 1;
      const turn = start[1] + (end[1] - start[1]) * swing;
      const foot = ([x, h]) => {
        const width = 0.106 + 0.056 * Math.abs(Math.sin(h));
        return [x - width * j * Math.sin(h), 1.86 + width * j * Math.cos(h), 0];
      };
      // Swing round the planted ankle on a turn, keeping both feet apart.
      const p = foot([start[0] + swing * (end[0] - start[0]), turn]);
      p[2] = Math.sin(swing * pi) * Math.min(0.079, 0.15 * V.len(V.sub(foot(start), foot(end))));
      return chain(frame(p, turn + j * 0.132), RY(p[2] * 1.56 * Math.cos(swing * pi)));
    };
    return {
      root: frame([x, 1.86 + 0.022 * sway * Math.cos(h), 0], h),
      sway,
      boot,
      up: 0.898 + 0.029 * passing ** 2,
    };
  }
  // Aim a Z-aligned piece between two sockets. Lengths are the garment patterns in gear.py.
  function link(a, b, length, side) {
    const d = V.sub(b, a),
      w = V.norm(d),
      u = V.norm(V.cross(w, side));
    return new Float32Array([...u, 0, ...V.cross(w, u), 0, ...V.mul(d, 1 / length), 0, ...a, 1]);
  }
  function joint(a, b, pole, l, r) {
    const delta = V.sub(b, a),
      d = V.len(delta),
      axis = V.norm(delta);
    const direction = V.norm(V.sub(pole, V.mul(axis, V.dot(axis, pole))));
    const x = (l * l - r * r + d * d) / (2 * d);
    return V.add(V.add(a, V.mul(axis, x)), V.mul(direction, Math.sqrt(Math.max(0, l * l - x * x))));
  }
  function crew(t, put, blobs) {
    const walk = stride(t);
    for (const i of [0, 1]) {
      const nm = "crew" + i;
      const root = i ? walk.root : frame([5.28, 2.54, 0], 0.08);
      const lift = smooth((t - 0.12) / 0.8) * (1 - smooth((t - 14.5) / 0.98));
      const dip = 0.5 - 0.5 * Math.cos(t * pi);
      const chest = chain(
        root,
        T(0, 0, i ? walk.up : 0.512),
        RY(i ? 0.413 - 0.191 * lift + 0.038 * walk.sway : 0.97 + 0.14 * dip),
        RZ(i ? -0.104 * walk.sway : -0.106 * dip),
        P.RX(i ? 0.041 * walk.sway : 0.052 - 0.067 * dip),
      );
      put(nm + "chest", chest);
      put(
        nm + "face",
        chest,
        T(0.02, 0, 0.529),
        RZ(i ? 0.29 * Math.sin((t * pi) / 4) : -0.26 + 0.16 * dip),
        RY(i ? 0.14 - 0.145 * lift + 0.153 * dip : -0.37 + 0.15 * dip),
      );
      // The load lags the shoulders a little. Solve the hands from its
      // tilted handles so the fingers follow the weight through each turn.
      const tray = chain(
        root,
        T(0.54 - 0.153 * lift, -0.013 * walk.sway, 0.785 + lift * (walk.up + 0.062 - 0.785)),
        RZ(-0.047 * walk.sway),
        P.RX(0.034 * walk.sway),
        RY(0.018 * lift * Math.sin(2 * pi * t)),
      );
      if (i) put("seedflat", tray);
      else put("seedling", root, T(0.636, 0.097, 0));
      const dir = (p) => V.sub(at(root, p), at(root, [0, 0, 0]));
      const side = dir([0, 1, 0]);
      for (const j of [-1, 1]) {
        const shoulder = at(chest, [0, j * 0.178, 0.409]);
        const palm = i
          ? at(tray, [0, j * 0.268, 0.101])
          : at(
              root,
              j < 0 ? [0.618, -0.185, 0.342 - 0.114 * dip] : [0.636, 0.097, 0.221 + 0.025 * dip],
            );
        const elbow = joint(shoulder, palm, dir([-0.6, j * 0.68, -0.7]), 0.318, 0.294);
        put(nm + "sleeve", link(shoulder, elbow, 0.318, side));
        put(nm + "fore", link(elbow, palm, 0.294, side));
        const grip = j > 0 ? "glove" : "gloveR";
        if (i)
          put(
            grip,
            tray,
            T(0, j * 0.268, 0.101),
            P.RX(j * (0.154 - 0.113 * lift + 0.046 * walk.sway)),
          );
        else {
          const tool = chain(T(...palm), RZ(0.08 - 0.19 * dip), RY(j < 0 ? -0.22 + 0.25 * dip : 0));
          put(grip, tool, RY(pi / 2));
          if (j < 0) put("dibble", tool);
        }
        const hip = at(root, [0, j * 0.09, i ? walk.up : 0.512]);
        const boot = i
          ? walk.boot(j)
          : chain(root, T(j < 0 ? -0.313 : 0.378, j * 0.171, 0), RZ(j < 0 ? pi : 0.34));
        const ankle = at(boot, [0, 0, 0.11]);
        const knee =
          !i && j < 0
            ? at(root, [0.096, -0.16, 0.092])
            : joint(hip, ankle, dir([1, j * 0.16, 0.03]), 0.437, 0.408);
        put(nm + "boot", boot);
        put(nm + "thigh", link(hip, knee, 0.448, side));
        put(nm + "calf", link(knee, ankle, 0.426, side));
        const sole = at(boot, [0.044, 0, 0]);
        blobs.push([
          sole[0] * k,
          sole[1] * k,
          0.248 * k,
          0.132 * k,
          Math.atan2(boot[1], boot[0]),
          0.69 - 3.84 * sole[2],
        ]);
        if (!i && j < 0) blobs.push([knee[0] * k, knee[1] * k, 0.164 * k, 0.134 * k, 0, 0.55]);
      }
    }
  }
  function wildlife(t, put) {
    const bird = frame([7.45, 4.42, -0.39], 0.15);
    put("wader", bird);
    put(
      "waderHead",
      bird,
      T(0.215, 0, 1.109),
      RZ(0.35 * Math.sin((t * pi) / 4)),
      RY(0.165 + 0.12 * Math.sin((t * pi) / 2)),
    );
    for (let i = 0; i < 4; i++) {
      const a = (t * pi) / 4 + i * 1.83;
      const insect = frame(
        [
          6.2 + i * 0.56 + 0.27 * Math.sin(a),
          5.45 + 0.27 * Math.cos(a),
          0.06 + 0.1 * Math.sin(a * 3),
        ],
        -a,
      );
      put("darner", insect);
      for (const s of [-1, 1])
        put("wingpair", insect, RZ(s < 0 ? pi : 0), P.RX(0.46 * Math.sin(104 * a)));
    }
  }
  function cast(time, _, date = "dec") {
    const t = wrap(time + (date === "jul" ? 0.41 : 5)),
      L = [],
      blobs = [];
    const put = (name, ...parts) => L.push([name, chain(world, ...parts)]);
    crew(t, put, blobs);
    const shore = L.length;
    if (date !== "jul") wildlife(t, put);
    return {
      L,
      blobs,
      dusk: 0.42,
      contactZ: 0.001,
      move: null,
      all: period,
      shore,
      waterline: -0.44 * k,
    };
  }
  const bytes = (s) => Uint8Array.from(atob(s), (a) => a.charCodeAt(0));
  // Row zero faces the viewer. Closed cells are water (1), slope (2),
  // outside the service path (3) or a protected planting (4).
  const width = 130,
    height = 120,
    step = 0.1 * k;
  const mm = new DataView(bytes(survey.height).buffer);
  const ground = {
    width,
    height,
    step,
    heights: Float32Array.from(
      { length: width * height },
      (_, i) => (mm.getInt16(i * 2, true) * k) / 1000,
    ),
    closed: bytes(survey.closed),
  };
  // Summed area table for swept footprints, including while dragging a prop.
  const pitch = width + 1,
    sum = new Int32Array(pitch * (height + 1));
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++) {
      const i = (y + 1) * pitch + x + 1;
      sum[i] =
        sum[i - 1] +
        sum[i - pitch] -
        sum[i - 1 - pitch] +
        Number(ground.closed[y * width + x] !== 0);
    }
  const clear = (x0, y0, x1, y1) => {
    const l = Math.floor(x0 / step),
      r = Math.ceil(x1 / step),
      b = Math.floor(y0 / step),
      t = Math.ceil(y1 / step);
    return (
      l >= 0 &&
      b >= 0 &&
      t <= height &&
      r <= width &&
      sum[t * pitch + r] - sum[t * pitch + l] - sum[b * pitch + r] + sum[b * pitch + l] === 0
    );
  };
  const work = survey.sites.map(([x, y], i) => {
    const id = String(i + 1).padStart(2, "0");
    return {
      before: (i % 2 ? "litter_" : "weed_") + id,
      after: "native_" + id,
      at: [k * x, k * y, 0],
    };
  });
  const obstacles = ["basket", "barrow", "log", "pail", "flat"];
  const scenery = [
    "section",
    "water",
    "rug",
    "stones",
    "roots",
    "fringe",
    "guard",
    "sedges",
    "poppies",
    "snag",
    "understory",
  ];
  const plants = work.flatMap((o) => [o.before, o.after]);
  const fixed = [...scenery, ...keep, ...plants];
  function restore(parts, completed) {
    for (const p of parts) {
      if (p.name.startsWith("native_")) p.hidden = !completed.has(+p.name.slice(-2));
      else if (p.name.startsWith("litter_") || p.name.startsWith("weed_"))
        p.hidden = completed.has(+p.name.slice(-2));
    }
  }
  const site = (x, y, z = 0) => [x * k, y * k, z * k];
  const start = [...site(9.1, 1.49).slice(0, 2), pi];
  const sim = {
    ground,
    work,
    keep,
    obstacles,
    restore,
    blocked: (x, y, r) => !clear(x - r, y - r, x + r, y + r),
    canPlace(p, dx, dy, parts) {
      const l = p.min[0] + dx,
        r = p.max[0] + dx,
        b = p.min[1] + dy,
        t = p.max[1] + dy;
      return (
        clear(l, b, r, t) &&
        !parts.some((q) => {
          if (p === q || q.hidden || scenery.includes(q.name)) return false;
          const [x, y] = q.goal || q.off;
          return l < q.max[0] + x && r > q.min[0] + x && b < q.max[1] + y && t > q.min[1] + y;
        })
      );
    },
    flat: [...scenery, ...plants],
    fixed,
    group: {},
    basket: "basket",
    drop: 0.24,
    rest: 0.049,
    stand: 0.278,
    pickup: start.slice(0, 2),
    collection: site(3.09, 0.79),
    toys: [
      ["cplug", site(8.75, 1.38, 0.072)],
      ["cplug", site(6.35, 1.87, 0.072)],
      ["cplug", site(4.18, 1.16, 0.072)],
    ],
    parcel: site(9.56, 1.26, 0.143),
    goal: site(2.16, 1.28, 0.143),
    box: "plantbox",
    stops: ["pail", "flat", "log", "basket"],
    size: { carry: 1.24, look: 1.18, tidy: 1.2, clean: 1.82 },
    start: {
      carry: [3.17, 0.51, 0.14],
      held: [3.84, 0.49, pi],
      tidy: start,
      look: start,
      clean: start,
    },
    jobs: {
      carry: "Carry a crate",
      look: "Check supplies",
      tidy: "Collect litter",
      clean: "Sweep the path",
    },
    block: { part: "pail", by: [-1.48 * k, 0.58 * k], lift: 0.5 },
  };
  P.define({
    name: "creek",
    dir: "creek/",
    k,
    days: ["2024", "2025", "Today"],
    lamp: [1.46, 1.84, 1.68],
    sun: [1.34, -1.24],
    room: [0, 0, 5, 4.6],
    eyes: [
      camera("Bank camera", [0.29, 0.35, 2.18], [2.39, 2.71, 0.22]),
      camera("Bend camera", [5.21, 0.04, 2.22], [3.54, 1.83, 0.07]),
    ],
    sense: [{ at: [1.4, 1.49, 0.07] }, { at: [4.94, 0.31, 0.82] }, { at: [0.29, 0.35, 0.91] }],
    read(t, e) {
      return [
        (35.3 + 0.5 * e + 0.06 * Math.sin(0.3 * t)).toFixed(1) + "% moisture",
        (65.1 - 7 * e + 0.1 * Math.sin(t * 0.4)).toFixed(1) + " °F",
        (4.1 - 1.9 * e + 0.56 * Math.cos(t)).toFixed(1) + " mph",
      ];
    },
    walk: {
      eye: path([
        [4.18, 0.68, 0.65],
        [3.1, 0.68, 0.63],
        [2.2, 0.72, 0.64],
        [1.36, 0.64, 0.61],
        [1.43, 0.88, 0.62],
        [2.46, 0.6, 0.61],
        [3.36, 0.73, 0.64],
        [4.2, 1.26, 0.64],
      ]),
      to: path([
        [3.68, 2.58, 0.04],
        [2.37, 3, 0.21],
        [1.08, 3.11, 0.74],
        [0.38, 1.96, 0.11],
        [1.1, 2.26, 0],
        [2, 3.91, 1.26],
        [2.9, 2.06, 0.12],
        [3.79, 3.4, 0.65],
      ]),
    },
    close: {
      x: [1.62, 3.42],
      z: [0.82, -0.13],
      y: 2.34,
      stand: 0.84,
      az: 0.35,
      el: 0.41,
      d: 3.4,
      to: [2.5, 2.33, 0.81],
      full: [2.44, 2.3, 0.08],
    },
    four: { az: 0.55, el: 0.48, d: 7.9, to: [2.5, 2.22, 1.05] },
    wind: keep,
    sprigs: [...keep, "understory"],
    solid: [...scenery, "works", "stubble"],
    water: "water",
    section: "section",
    orbitDatum: -0.682,
    glassFade: 0.52,
    orbitScale: 1.078,
    byDate: true,
    cast,
    sim,
  });
})();
