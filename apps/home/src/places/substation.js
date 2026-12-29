// The substation: one 34.5 kV line bay and a 20 MVA transformer. Written in real metres; k turns them into page units.
// The line is switched out and back once a round, in the order that keeps it safe: breaker opens, disconnector opens, disconnector closes, breaker closes.
(function () {
  "use strict";
  const P = window.Place,
    { T, RZ, RX, RY, SK, chain, plan, person, human, fitAll, path, clamp, smooth } = P,
    k = 0.34,
    ALL = 44,
    TAU = Math.PI * 2,
    Q = Math.PI / 2;
  const S = SK(k),
    put = (n, ...m) => [n, chain(S, ...m), 0],
    ramp = (t, a, b) => smooth((t - a) / (b - a)),
    mod = (a, b) => ((a % b) + b) % b,
    K = (p) => p.map((v) => v * k),
    m2 = (l) => l.map(K);

  // ---- switching. off: the breaker position, 0 closed and 1 open. gap: the disconnector, 0 closed and 1 wide open
  const OFF = 8.5,
    GAP = [11, 15.6],
    BACK = [26.5, 31.1],
    ON = 34,
    off = (t) => ramp(t, OFF, OFF + 0.22) * (1 - ramp(t, ON, ON + 0.22)),
    gap = (t) => ramp(t, ...GAP) * (1 - ramp(t, ...BACK));
  const PX = [6.95, 8.15, 9.35],
    Y0 = 10.75,
    Y1 = 11.85,
    FANS = [
      [3.03, 4.52, -1],
      [4.07, 4.52, -1],
      [3.03, 10.08, 1],
      [4.07, 10.08, 1],
    ];
  function plant(t) {
    const L = [],
      a = gap(t) * Q,
      f = off(t) * Math.PI;
    PX.forEach((x) =>
      L.push(put("sarmA", T(x, Y0, 3.222), RZ(Q - a)), put("sarmB", T(x, Y1, 3.222), RZ(-Q + a))),
    );
    L.push(put("sflag", T(9.653, 9.93, 1.66), RZ(f)));
    FANS.forEach(([x, y, s], i) =>
      L.push(
        put("sfan", T(x, y, 1.36), RZ(s * Q), RX(s * ((t * TAU * (i % 2 ? 62 : 66)) / ALL + i))),
      ),
    );
    return L;
  }

  // ---- people
  const go = (pts, o) => Object.assign({ go: m2(pts), v: 1.05 * k }, o),
    full = (list, i) => {
      list[i].stay += ALL - plan(list, k).all;
      if (list[i].stay < 0.8) console.warn("plan too long", list[i].stay);
      return plan(list, k);
    },
    clock = (pl, i) => {
      let t = 0;
      for (let n = 0; n < i; n++) t = pl.at(t + 1e-4).o.t0 + pl.at(t + 1e-4).o.dur;
      return t;
    };
  const TRI = [11.2, 7.62],
    AIM = 2.3,
    A0 = [TRI[0] - Math.cos(AIM) * 0.77, TRI[1] - Math.sin(AIM) * 0.77],
    A1 = [11.0, 6.55],
    A2 = [12.92, 8.62];
  const ONE = full(
    [
      { stay: 17, face: AIM, c: 0.82, nod: 0.12 },
      go([A0, [11.6, 6.75], A1]),
      { stay: 5.5, face: Math.PI, c: 0.55, nod: 0.3 },
      go([A1, [11.5, 6.6], A0]),
      { stay: 3, face: AIM, c: 0.82, nod: 0.12 },
      go([A0, [12.2, 7.3], A2]),
      { stay: 3, face: 0.5, up: 1 },
      go([A2, [12.3, 7.4], A0]),
    ],
    2,
  );
  const B0 = [13.5, 5.42],
    B1 = [12.05, 4.75];
  const TWO = full(
    [
      { stay: 5.4, face: Q, c: 0.5, nod: 0.12 },
      { stay: 3.8, face: Q, up: 0.72 },
      go([B0, [12.9, 4.9], B1]),
      { stay: 7.6, face: 2.0, look: 0.05 },
      go([B1, [12.8, 4.85], B0]),
      { stay: 1, face: Q, c: 0.5, nod: 0.12 },
      { stay: 3, face: Q, up: 0.72 },
      { stay: 4, face: Q, c: 0.5, nod: 0.12 },
      { stay: 3.6, face: Q, up: 0.72 },
      { stay: 1.4, face: Q, c: 0.5, nod: 0.12 },
    ],
    5,
  );
  const WA = {
      a: [0.9, 0.38, 0.11],
      b: [0.93, 0.42, 0.13],
      c: [4.1, 1.55, 0.42],
      s: [0.68, 0.6, 0.56],
      h: [0.9, 0.89, 0.86],
      t: [0.98, 0.97, 0.94],
    },
    WB = {
      a: [0.15, 0.31, 0.58],
      b: [0.17, 0.34, 0.62],
      c: [0.72, 1.25, 1.65],
      s: [1.24, 1.22, 1.2],
      h: [0.93, 0.7, 0.22],
      t: [1, 0.77, 0.14],
    },
    HAT = chain(T(-0.012, 0, -0.018), SK(1.1));
  const held = (pl, t) => {
    let s = 0;
    for (let i = 0; i < 7; i++) s += pl.at(t + 0.5 * (i / 6 - 0.5)).o.c || 0;
    return s / 7;
  };
  function worker(pl, t, look, coat) {
    const a = pl.at(t),
      o = a.o,
      c = held(pl, t),
      G = person(a.p, a.h, a.s / k, a.go, t, {
        push: c,
        up: o.up ? o.up * a.near : 0,
        nod: (o.nod || 0) * a.near,
        look: o.go ? 0 : (o.look || 0.16) * Math.sin((t * TAU) / 11) * a.near,
      }),
      L = G.L.map((q) => [q[0], q[1], 0, look]),
      f = (n) => L.find((q) => q[0] === n)[1],
      hd = chain(f("phead"), HAT);
    L.push(["phard", hd, 0, look], ["svisor", hd, 0], [coat, f("ptorso"), 0]);
    return {
      L: fitAll(L, a.p, k),
      blob: G.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)),
      a,
    };
  }
  const camera = (t) => {
    const w = AIM + 0.035 * Math.sin((t / ALL) * TAU * 3),
      M = T(TRI[0], TRI[1], 0);
    return {
      L: [
        put("strip", M, RZ(AIM)),
        put("scam", M, T(0, 0, 1.13), RZ(w), RY(-0.1 + 0.02 * Math.sin((t / ALL) * TAU * 4))),
      ],
      blob: [TRI[0] * k, TRI[1] * k, 0.4 * k, 0.4 * k, 0, 0.4],
    };
  };

  // ---- the inspection robot walks its round; at the breaker and at the transformer it sits back and looks up
  const R0 = [11.3, 10.25],
    R1 = [3.55, 3.2],
    R2 = [6.0, 1.75],
    RND = full(
      [
        { stay: 4.5, face: Math.PI, tilt: 1 },
        go(
          [
            R0,
            [12.2, 9.6],
            [12.45, 8.2],
            [12.62, 6.4],
            [12.6, 3.6],
            [11.6, 1.75],
            [9.0, 1.45],
            [5.2, 1.6],
            [4.0, 2.2],
            R1,
          ],
          { v: 1.12 * k },
        ),
        { stay: 5, face: Q, tilt: 1 },
        go(
          [
            R1,
            [4.3, 2.05],
            [6.5, 1.35],
            [9.6, 1.35],
            [12.0, 1.9],
            [12.75, 3.7],
            [12.62, 6.4],
            [12.45, 8.2],
            [12.2, 9.6],
            R0,
          ],
          { v: 1.12 * k },
        ),
      ],
      0,
    );
  const two = (r, z, a, b, up) => {
      const d = clamp(Math.hypot(r, z), 0.02, a + b - 1e-3),
        n = Math.acos(clamp((a * a + d * d - b * b) / (2 * a * d), -1, 1)),
        q = Math.atan2(z, r) + up * n,
        ex = a * Math.cos(q),
        ez = a * Math.sin(q),
        t = Math.atan2(z, r);
      return [q, Math.atan2(d * Math.sin(t) - ez, d * Math.cos(t) - ex)];
    },
    HIP = [
      [0.18, 0.105, 0],
      [0.18, -0.105, 0.5],
      [-0.18, 0.105, 0.5],
      [-0.18, -0.105, 0],
    ],
    FLIP = new Float32Array([1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  function four(t) {
    const a = RND.at(t),
      go_ = a.go,
      up = a.o.tilt
        ? 0.42 * smooth((a.u - 0.5) / 0.9) * (1 - smooth((a.u - a.o.dur + 1.1) / 0.9))
        : 0,
      sway = (up / 0.42) * 0.12 * Math.sin((a.u - 0.5) * 1.6),
      step = 0.2,
      f = a.s / k / (step * 2),
      W = f * TAU,
      z =
        0.315 +
        go_ * 0.006 * Math.sin(W * 2) +
        0.004 * Math.sin((t / ALL) * TAU * 17) * (1 - go_) -
        up * 0.02,
      G = chain(T(a.p[0], a.p[1], 0), RZ(a.h)),
      B = chain(G, T(0, 0, z), RZ(sway), RY(-up + go_ * 0.012 * Math.sin(W * 2 + 1))),
      L = [["qbody", B, 0]],
      c = Math.cos(up),
      s = Math.sin(up);
    HIP.forEach(([x, y, p]) => {
      const q = mod(f + p, 1),
        sw = q < 0.5,
        fx = (sw ? smooth(q * 2) * 2 - 1 : 1 - (q - 0.5) * 4) * step * 0.5 * go_ - 0.012,
        fz = sw ? Math.sin(q * TAU) * 0.06 * go_ : 0,
        hx = x * c + 0.01 * s,
        hz = z + x * s - 0.01 * c,
        [q1, q2] = two(x + fx - hx, fz + 0.031 - hz - 0, 0.2, 0.2, -1),
        h = chain(G, RZ(sway * 0.0), T(hx, y, hz)),
        e = y > 0 ? 0.03 : -0.03;
      L.push(
        ["qhip", y > 0 ? h : chain(h, FLIP), 0],
        ["qthigh", chain(h, T(0, e, 0), RY(-q1)), 0],
        ["qshin", chain(h, T(Math.cos(q1) * 0.2, e, Math.sin(q1) * 0.2), RY(-q2)), 0],
      );
    });
    return { L: fitAll(L, a.p, k), blob: [a.p[0], a.p[1], 0.42 * k, 0.26 * k, a.h, 0.55] };
  }

  // ---- step 3 shows one more: a robot brings a spare insulator to the open trench, looks round, and takes it back
  const H0 = [11.85, 1.2],
    H1 = [9.35, 2.62],
    H2 = [11.1, 4.55],
    WORK = [
      { stay: 3.4, face: 0, id: "pick" },
      go([H0, [11.0, 1.6], [10.1, 2.45], H1], { v: 0.9 * k, id: "bring" }),
      { stay: 3.4, face: Math.PI, id: "put" },
      go([H1, [10.2, 2.7], [11.0, 3.4], H2], { v: 0.9 * k, id: "free" }),
      { stay: 5, face: 2.75, id: "look" },
      go([H2, [11.0, 3.4], [10.2, 2.7], H1], { v: 0.9 * k, id: "free" }),
      { stay: 3.4, face: Math.PI, id: "pick" },
      go([H1, [10.1, 2.45], [11.0, 1.6], H0], { v: 0.9 * k, id: "bring" }),
      { stay: 3.4, face: 0, id: "put" },
      { stay: 2, face: 0, id: "rest" },
    ],
    HUM = full(WORK, 9);
  const pose = (t) => {
    const a = HUM.at(t),
      u = a.u,
      id = a.o.id,
      dn = ramp(u, 0.5, 1.45) * (1 - ramp(u, 1.95, 2.95)),
      low = id === "pick" || id === "put" ? dn : 0,
      hold =
        id === "bring"
          ? 1
          : id === "pick"
            ? ramp(u, 0.4, 1.4)
            : id === "put"
              ? 1 - ramp(u, 1.95, 2.9)
              : 0;
    return { a, low, hold, id, u, m: { p: a.p, h: a.h, s: a.s / k, sp: a.go, v: 1 } };
  };
  const lay = (at, h) => {
    const r = human({ p: K(at), h, s: 0, sp: 0, v: 1 }, 0, 1, 1, 0);
    return P.fit(r.box, K(at), k);
  };
  function helper(t) {
    const q = pose(t),
      r = human(q.m, t, q.low, q.hold, 0),
      n = HUM.seg(t),
      has = q.id === "bring" || (q.id === "pick" && q.u > 1.7) || (q.id === "put" && q.u < 1.7),
      M = has ? P.fit(r.box, q.a.p, k) : n < 1 || n > 7 ? lay(H0, 0) : lay(H1, Math.PI);
    return {
      L: fitAll(r.L, q.a.p, k).concat([["sbox", M, 0]]),
      blobs: [r.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x))].concat(
        has ? [] : [[M[12], M[13], 0.15 * k, 0.18 * k, 0, 0.4]],
      ),
    };
  }
  function cast(t, push) {
    t = mod(t, ALL);
    const a = worker(ONE, t, WA, "sjackO"),
      b = worker(TWO, t, WB, "sjackB"),
      r = four(t),
      c = camera(t),
      h = push ? helper(t) : { L: [], blobs: [] };
    return {
      L: a.L.concat(b.L, r.L, h.L, c.L, plant(t)),
      blobs: [a.blob, b.blob, r.blob, c.blob].concat(h.blobs),
      move: null,
      all: ALL,
    };
  }

  P.define({
    name: "substation",
    dir: "substation/",
    k,
    lamp: [3.3, 3.2, 1.9],
    sun: [0.78, 0.14],
    eyes: [
      {
        n: "Gate camera",
        eye: K([0.8, 0.86, 4.28]),
        to: [2.55, 2.45, 0.1],
        fov: 1.2,
        asp: 1.5,
        under: [
          [166, 168, 166],
          [34, 40, 54],
        ],
      },
      {
        n: "Bay camera",
        eye: K([13.32, 12.0, 5.75]),
        to: [2.55, 1.75, 0.1],
        fov: 1.14,
        asp: 1.5,
        under: [
          [166, 168, 166],
          [36, 42, 56],
        ],
      },
    ],
    sense: [
      { at: K([10.26, 6.05, 0.98]), puck: 0 },
      { at: K([0.04, 3.9, 2.55]), puck: Q },
      { at: K([4.62, 6.88, 2.02]) },
    ],
    read: (t, e) => [
      (154.2 + 5.6 * e + 0.2 * Math.sin(t * 0.5)).toFixed(1) + " °F",
      (14.6 + 1.9 * e + 0.12 * Math.sin(t * 0.8) + 0.05 * Math.sin(t * 2.1)).toFixed(1) + " MW",
      (34.6 - 0.2 * e + 0.06 * Math.sin(t * 1.3)).toFixed(1) + " kV",
    ],
    walk: {
      eye: path([
        [4.3, 0.45, 0.8],
        [3.2, 0.5, 0.85],
        [2.1, 0.62, 0.82],
        [1.35, 0.74, 0.78],
        [2.3, 0.7, 0.8],
        [3.75, 0.85, 0.85],
        [4.1, 2.0, 0.85],
        [4.15, 3.0, 0.95],
      ]),
      to: path([
        [3.4, 2.6, 0.6],
        [2.6, 2.6, 0.6],
        [1.2, 2.2, 0.7],
        [0.05, 0.8, 0.6],
        [1.6, 2.6, 0.9],
        [3.0, 3.2, 0.8],
        [2.7, 3.4, 1.0],
        [2.8, 4.3, 1.2],
      ]),
    },
    close: {
      x: [0.75, 2.35],
      z: [1.5, 0.3],
      y: 1.6,
      stand: 0.42,
      az: 0.12,
      el: 0.24,
      d: 3.1,
      to: [1.5, 1.75, 0.66],
      full: [1.6, 2.0, 0.7],
    },
    four: { az: 0.82, el: 0.42, d: 7.3, to: [2.45, 2.45, 0.72] },
    cast,
    walls: ["building", "fence", "signs"],
    skin: [0.3, 0.12],
    sim: {
      flat: ["shell", "building", "fence", "line", "bus", "signs"],
      fixed: [
        "shell",
        "building",
        "fence",
        "line",
        "bus",
        "signs",
        "cables",
        "bay",
        "disconnector",
        "breaker",
        "cts",
        "gantry",
        "transformer",
        "bund",
        "aux",
        "mast",
        "kiosk",
        "mcab",
        "bollard1",
      ],
      group: {},
      basket: "bin",
      stand: 0.285,
      drop: 0.215,
      rest: 0.1,
      toySize: 1.7,
      toys: [
        ["tclamp", K([8.3, 1.5, 0.055])],
        ["tins", K([11.2, 4.7, 0.085])],
        ["tbolt", K([3.1, 2.4, 0.058])],
      ],
      parcel: K([4.9, 1.5, 0.115]),
      goal: K([11.25, 10.4, 0.115]),
      stops: ["bund", "mcab", "bay", "kiosk"],
      size: { clean: 2.4 },
      sweeper: "ssweep",
      box: "sbox",
      start: {
        carry: K([9.2, 1.3]).concat(2.9),
        held: K([11.9, 2.4]).concat(1.5),
        tidy: K([10.2, 1.4]).concat(2.6),
        look: K([12.6, 2.9]).concat(2.6),
        clean: K([12.0, 0.9]).concat(Math.PI),
      },
      jobs: {
        clean: "Clear the road",
        tidy: "Pick up parts",
        look: "Check the equipment",
        carry: "Carry a spare part",
      },
      block: { part: "spares", by: K([-1.8, 3.7]), lift: 0.5 },
      idle: (t) => plant(mod(t, ALL)),
    },
    days: ["March", "July", "Today"],
  });
})();
