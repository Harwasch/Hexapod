// The factory: a machining cell with a belt and a six-axis arm, a cart on its lane, two people, a floor scrubber.
// Written in metres of the real hall; k turns them into page units.
(function () {
  "use strict";
  const P = window.Place,
    { T, RZ, RX, RY, chain, plan, person, fit, fitAll, SK, smooth, clamp, wrap, path } = P,
    k = 0.5,
    ALL = 40,
    TAU = Math.PI * 2,
    Q = Math.PI / 2;
  const S = SK(k),
    put = (name, ...m) => [name, chain(S, ...m), 0],
    ramp = (t, a, b) => smooth((t - a) / (b - a)),
    mod = (a, b) => ((a % b) + b) % b;
  const swift = (x) => {
    x = clamp(x, 0, 1);
    return x * x * x * (10 - 15 * x + 6 * x * x);
  };

  // ---- the line. A part every 5 seconds: cut in the machine, out on belt 1, taken by the arm, set on belt 2, into the packing cell.
  const BH = 0.84,
    CY = 5,
    V1 = 0.25,
    Y1 = 7.4,
    Y2 = 8.42,
    PICK = 5.64,
    PLACE = 6.85,
    OFF = 2.4,
    CUT = 1.72,
    GO = -(PICK - CUT) / V1 - 0.2,
    IN = GO - 4.5;
  const AS = 1.24,
    ARM = {
      x: 5.6,
      y: 8.42,
      z: 0.49,
      a1: 0.15 * AS,
      d1: 0.42 * AS,
      l2: 0.78 * AS,
      a3: 0.12 * AS,
      l3: 0.74 * AS,
      tool: 0.11 * AS + 0.2,
    },
    big = SK(AS);
  function reach(x, y, z) {
    // the six joints for a gripper that points straight down at x, y, z
    const A = ARM,
      dx = x - A.x,
      dy = y - A.y,
      yaw = Math.atan2(dy, dx),
      r = Math.hypot(dx, dy),
      l3 = Math.hypot(A.l3, A.a3),
      R = r - A.a1,
      Z = z + A.tool - A.z - A.d1,
      d = Math.min(Math.hypot(R, Z), A.l2 + l3 - 1e-3);
    const q1 =
        Math.atan2(Z, R) +
        Math.acos(clamp((A.l2 * A.l2 + d * d - l3 * l3) / (2 * A.l2 * d), -1, 1)),
      ex = A.a1 + A.l2 * Math.cos(q1),
      ez = A.d1 + A.l2 * Math.sin(q1),
      q2 = Math.atan2(Z + A.d1 - ez, r - ex) - Math.atan2(A.a3, A.l3);
    return { yaw, r, q1, ex, ez, q2, wz: Z + A.d1 };
  }
  // where the gripper is, u seconds after it closed on a part (0..5), and how far the jaws are open
  function hand(u) {
    const e = u > 2.7 ? u - CY : u,
      a = [PICK + V1 * clamp(e, -1.9, 1.3), Y1],
      b = [PLACE + V1 * clamp(u - OFF, -1.2, 0.7), Y2],
      pol = (p) => [Math.atan2(p[1] - ARM.y, p[0] - ARM.x), Math.hypot(p[0] - ARM.x, p[1] - ARM.y)];
    const w = swift((u - 0.45) / 1.4) * (1 - swift((u - 2.9) / 1.35)),
      pa = pol(a),
      pb = pol(b),
      yaw = pa[0] + (pb[0] - pa[0]) * w,
      r = pa[1] + (pb[1] - pa[1]) * w,
      up =
        0.3 *
        (ramp(u, 0.08, 0.75) * (1 - ramp(u, 1.6, 2.3)) +
          ramp(u, 2.62, 3.25) * (1 - ramp(u, 4.05, 4.76)));
    return {
      p: [ARM.x + Math.cos(yaw) * r, ARM.y + Math.sin(yaw) * r, BH + 0.085 + up],
      open: Math.max(ramp(u, OFF, OFF + 0.24) * (1 - ramp(u, 4.78, 5))),
    };
  }
  function line(t) {
    const L = [],
      u = mod(t, CY),
      h = hand(u),
      j = reach(...h.p),
      A = ARM,
      B = chain(T(A.x, A.y, A.z), RZ(j.yaw)),
      H = chain(B, T(j.r, 0, j.wz), RY(Q)),
      G = chain(H, T(0.11 * AS, 0, 0), RX(j.yaw)),
      o = 0.08 + 0.034 * h.open;
    L.push(
      put("abase", T(A.x, A.y, A.z), big),
      put("aturret", B, big),
      put("aupper", B, T(A.a1, 0, A.d1), RY(-j.q1), big),
      put("afore", B, T(j.ex, 0, j.ez), RY(-j.q2), big),
      put("ahand", H, big),
      put("agrip", G),
      put("ajaw", G, T(0, o, 0)),
      put("ajaw", G, RX(Math.PI), T(0, o, 0)),
    );
    // parts
    let cut = 0,
      move = 0,
      pack = 0;
    for (let n = 0; n < ALL / CY; n++) {
      const v = mod(t - n * CY - IN, ALL) + IN;
      let x,
        y = Y1,
        z = BH;
      if (v < GO - 2.9) {
        x = 0.72 + (CUT - 0.72) * swift((v - IN) / 1.6);
        move = 1;
      } else if (v < GO) {
        x = CUT;
        cut = v - GO + 2.9;
      } else if (v < 0) {
        const s = v - GO;
        x = CUT + (s < 0.4 ? (V1 * s * s) / 0.8 : V1 * (s - 0.2));
        if (s < 1) move = 1;
      } else if (v < OFF) {
        const q = hand(v).p;
        x = q[0];
        y = q[1];
        z = q[2] - 0.085;
      } else {
        x = PLACE + V1 * (v - OFF);
        y = Y2;
        if (x > 8.75) continue;
        if (x > 8.2) pack = 1;
      }
      L.push(put("fpart", T(x, y, z), RZ(n * 0.7)));
    }
    // spindle: down, round the bore, up
    const dn = cut ? ramp(cut, 0.15, 0.6) * (1 - ramp(cut, 2.3, 2.75)) : 0,
      w = cut * 3.4,
      rr = 0.034 * (cut ? ramp(cut, 0.5, 0.9) * (1 - ramp(cut, 2, 2.3)) : 0),
      sx = CUT + rr * Math.cos(w),
      sy = Y1 + rr * Math.sin(w),
      sz = 1.14 - 0.165 * dn;
    L.push(put("fhead", T(sx, Y1, sz)), put("ftool", T(sx, sy, sz), RZ(t * TAU * 6.5)));
    // belts: ribs run along the top, turn round the end rollers and go back underneath
    const s = mod(V1 * t, 0.25),
      turn = (cx, d) => {
        const a = d / 0.05;
        return Math.abs(a) <= Math.PI
          ? [T(cx + 0.05 * Math.sin(a), 0, BH - 0.05 + 0.05 * Math.cos(a)), RY(a)]
          : [T(cx - Math.sign(a) * (Math.abs(d) - 0.157), 0, BH - 0.1), RY(Math.PI)];
      };
    L.push(put("fribs", T(2.515 + s, Y1, BH)));
    [16, 17].forEach((i) => {
      const x = 2.515 + i * 0.25 + s;
      L.push(
        x < 6.73 ? put("frib", T(x, Y1, BH)) : put("frib", T(0, Y1, 0), ...turn(6.73, x - 6.73)),
      );
    });
    L.push(put("gribs", T(6.625 + s, Y2, BH)));
    const bx = 6.375 + s;
    L.push(
      bx > 6.55 ? put("grib", T(bx, Y2, BH)) : put("grib", T(0, Y2, 0), ...turn(6.55, bx - 6.55)),
    );
    // light towers, extractor fan
    const m1 = T(2.86, 6.94, 2.37),
      m2 = T(9.56, 7.76, 2.1),
      blink = (t * 2) % 1 < 0.55;
    L.push(put("ltower", m1), put("ltower", m2));
    if (cut || !move) L.push(put("llitg", m1));
    else if (blink) L.push(put("llita", m1));
    if (!pack || blink) L.push(put("llitg", m2));
    L.push(put("ffan", T(7.9, 9.09, 4.02), RZ(-Q), RX(t * TAU * 1.25)));
    return L;
  }

  // ---- the cart on its lane: one lap in the time of the film, with a stop at the bench and one by the line
  const LANE = [4.35, 2.5, 7.95, 5.3, 0.75],
    lane = (s) => {
      const [x0, y0, x1, y1, r] = LANE,
        a = x1 - x0 - 2 * r,
        b = y1 - y0 - 2 * r,
        c = r * Q;
      s = mod(s, 2 * (a + b) + 4 * c);
      const seg = [
          [x0 + r, y0, 0, a],
          [x1, y0 + r, Q, b],
          [x1 - r, y1, Math.PI, a],
          [x0, y1 - r, -Q, b],
        ],
        ctr = [
          [x1 - r, y0 + r],
          [x1 - r, y1 - r],
          [x0 + r, y1 - r],
          [x0 + r, y0 + r],
        ];
      for (let i = 0; i < 4; i++) {
        const [x, y, h, l] = seg[i];
        if (s < l) return [x + Math.cos(h) * s, y + Math.sin(h) * s, h];
        s -= l;
        if (s < c) {
          const g = h + s / r;
          return [ctr[i][0] + r * Math.sin(g), ctr[i][1] - r * Math.cos(g), g];
        }
        s -= c;
      }
      return [x0 + r, y0, 0];
    },
    LAP = (() => {
      const [x0, y0, x1, y1, r] = LANE;
      return 2 * (x1 - x0 + y1 - y0 - 4 * r) + TAU * r;
    })();
  const LEGS = [
      [2.5, 13, 0, 5.75],
      [21, 31.5, 5.75, LAP],
    ],
    ease = (t, d) => {
      const a = 1.2,
        v = 1 / (d - a);
      return t < 0
        ? 0
        : t < a
          ? (v * t * t) / (2 * a)
          : t < d - a
            ? v * (t - a / 2)
            : t < d
              ? 1 - (v * (d - t) ** 2) / (2 * a)
              : 1;
    };
  function cart(t) {
    let s = 0;
    LEGS.forEach(([a, b, p, q]) => {
      s += (q - p) * ease(t - a, b - a);
    });
    s += 1.1;
    const [x, y, h] = lane(s),
      M = chain(T(x, y, 0), RZ(h)),
      L = [put("cart", M)];
    [-1, 1].forEach((a) =>
      [-1, 1].forEach((b) =>
        L.push(put("cwheel", M, T(a * 0.29, b * 0.262, 0.075), RY(s / 0.075))),
      ),
    );
    return { L, blob: [x * k, y * k, 0.56 * k, 0.4 * k, h, 0.6] };
  }
  // ---- the floor scrubber works the front of the hall
  const RUN = P.track([
    [2.05, 0.42, 0],
    [3.0, 0.4, 0],
    [3.95, 0.42, 0],
    [4.12, 0.62, 0],
    [3.95, 0.84, 0],
    [3.0, 0.86, 0],
    [2.0, 0.84, 0],
    [1.84, 0.62, 0],
  ]);
  function scrub(t) {
    const q = RUN((t / ALL) * RUN.len * 1),
      z = k * 1.8;
    return {
      L: [["scrub", chain(T(q.p[0], q.p[1], 0), RZ(q.h), SK(z)), 0]],
      blob: [q.p[0], q.p[1], 0.2 * z, 0.17 * z, q.h, 0.5],
    };
  }

  // ---- people
  const m2 = (l) => l.map((p) => p.map((x) => x * k)),
    full = (list, i) => {
      const d = ALL - plan(list, k).all;
      list[i].stay += d;
      if (list[i].stay < 0.8) console.warn("plan too long", d);
      return plan(list, k);
    },
    go = (pts, o) => Object.assign({ go: m2(pts), v: 1.12 * k }, o);
  const BN = [1.15, 4.86],
    RK = [1.22, 3.76],
    ST = [5.76, 4.36],
    WK = [6.27, 4.36],
    PI = Math.PI;
  // one takes a tote from the bench to the assembly table, builds, and brings it back. c: both hands on something, 0..1
  const ONE = full(
    [
      { stay: 1.3, face: PI, c: 1 },
      go([BN, [1.55, 4.66], [3.0, 4.42], [4.7, 4.42], ST], { c: 1, face: null }),
      { stay: 1, face: -Q, c: 1 },
      go([ST, WK], { v: 0.7 * k, face: -Q }),
      { stay: 9, face: -Q, c: 0.72, nod: 0.32, w: 1 },
      go([WK, ST], { v: 0.7 * k, face: -Q }),
      { stay: 0.9, face: -Q, c: 1 },
      go([ST, [4.7, 4.5], [3.0, 4.5], [1.6, 4.72], BN], { c: 1 }),
      { stay: 1.1, face: PI, c: 1 },
      go([BN, [1.4, 4.3], RK]),
      { stay: 3.2, face: PI, up: 1 },
      go([RK, [1.4, 4.3], BN]),
    ],
    4,
  );
  const PN = [2.74, 6.02],
    LN = [5.95, 6.2],
    CE = [8.95, 6.36],
    PL = [2.42, 1.5];
  const TWO = full(
    [
      { stay: 3.6, face: Q, up: 1 },
      go([PN, [3.3, 6.16], [4.6, 6.2], LN]),
      { stay: 4.2, face: Q, c: 0.8, nod: 0.3 },
      go([LN, [7.2, 6.2], [8.4, 6.22], CE]),
      { stay: 3, face: Q, c: 0.8, nod: 0.34 },
      go([CE, [8.2, 6.1], [5.0, 6.08], [3.3, 5.85], [2.95, 5.0], [2.92, 2.6], PL]),
      { stay: 3.6, face: -2.75, c: 0.8, nod: 0.34 },
      go([PL, [2.85, 2.5], [2.95, 4.6], [2.86, 5.5], PN]),
    ],
    4,
  );
  const LOOKS = [
    {
      a: [0.2, 0.24, 0.3],
      b: [0.24, 0.29, 0.36],
      c: [0.8, 0.84, 0.95],
      s: [1.24, 1.26, 1.3],
      h: [0.3, 0.17, 0.09],
      t: [0.98, 0.97, 0.93],
    },
    {
      a: [0.3, 0.36, 0.44],
      b: [0.36, 0.43, 0.52],
      c: [0.62, 0.62, 0.66],
      s: [0.62, 0.56, 0.54],
      h: [0.05, 0.04, 0.04],
      t: [1, 0.74, 0.12],
    },
  ];
  // how much of a step's c holds now: runs smoothly into the next step
  const held = (pl, t) => {
    const n = 7,
      w = 0.5;
    let s = 0;
    for (let i = 0; i < n; i++) s += pl.at(t + w * (i / (n - 1) - 0.5)).o.c || 0;
    return s / n;
  };
  function worker(pl, t, look) {
    const a = pl.at(t),
      o = a.o,
      c = held(pl, t),
      G = person(a.p, a.h, a.s / k, a.go, t, {
        push: c,
        up: o.up ? a.near : 0,
        nod: (o.nod || 0) * a.near,
        look: o.go ? 0 : (o.w ? 0.1 : 0.22) * Math.sin((t * TAU) / 8) * a.near,
      }),
      L = G.L.map((q) => [q[0], q[1], 0, look]),
      f = (n) => L.find((q) => q[0] === n)[1];
    L.push(
      ["phard", chain(f("phead"), T(0.002, 0, -0.004), SK(1.06)), 0, look],
      ["fvest", f("ptorso"), 0, look],
    );
    return {
      L,
      a,
      c,
      G,
      left: L.filter((q) => q[0] === "pfore")[0][1],
      blob: G.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)),
    };
  }
  function tote(t) {
    // on the bench, in the hands, on the table
    const a = ONE.at(t),
      i = ONE.seg(t),
      at = (p, h) =>
        chain(
          T(p[0] * k + Math.cos(h) * 0.47 * k, p[1] * k + Math.sin(h) * 0.47 * k, 0.905 * k),
          RZ(h),
        );
    const M =
      i === 0 || i > 7
        ? at(BN, PI)
        : i === 1 || i === 7
          ? at([a.p[0] / k, a.p[1] / k], a.h)
          : at(ST, -Q);
    return [["ftote", chain(M, S), 0]];
  }
  function people(t) {
    const one = worker(ONE, t, LOOKS[0]),
      two = worker(TWO, t, LOOKS[1]),
      c = two.c;
    two.L.push([
      "ftab",
      chain(
        two.left,
        T(0.35, 0.13 * Math.min(1, c * 1.3) - 0.02, 0.022),
        RX(Q * (1 - Math.min(1, c * 1.3))),
      ),
      0,
    ]);
    return {
      L: fitAll(one.L, one.a.p, k).concat(fitAll(two.L, two.a.p, k), tote(t)),
      blobs: [one.blob, two.blob],
    };
  }
  function cast(t) {
    t = mod(t, ALL);
    const H = people(t),
      C = cart(t),
      F = scrub(t);
    return {
      L: H.L.concat(C.L, F.L, line(t)),
      blobs: H.blobs.concat([C.blob, F.blob]),
      move: null,
      all: ALL,
    };
  }

  P.define({
    name: "factory",
    dir: "factory/",
    k,
    lamp: [2.5, 2.9, 1.7],
    sun: [0.78, 0.14],
    eyes: [
      {
        n: "Door camera",
        eye: [0.4, 0.16, 2.36],
        to: [2.95, 3.1, 0.3],
        fov: 1.04,
        asp: 1.5,
        under: [
          [178, 174, 166],
          [44, 44, 52],
        ],
      },
      {
        n: "Line camera",
        eye: [4.62, 4.22, 2.4],
        to: [2.0, 1.95, 0.05],
        fov: 1.12,
        asp: 1.5,
        under: [
          [176, 172, 164],
          [42, 42, 50],
        ],
      },
    ],
    sense: [
      { at: [1.535, 3.575, 0.95], puck: Q },
      { at: [3.075, 3.49, 0.27] },
      { at: [1.99, 4.338, 0.92], puck: 0 },
    ],
    read: (t, e) => [
      (2.1 + 0.06 * Math.sin(t * 1.3)).toFixed(1) + " mm/s",
      Math.round(118 - 4 * e + 1.2 * Math.sin(t * 0.5)) + " °F",
      (18.4 - 3.1 * e + 0.5 * Math.sin(t * 0.9)).toFixed(1) + " kW",
    ],
    walk: {
      eye: path([
        [4.55, 0.7, 0.9],
        [3.3, 0.72, 0.95],
        [2.0, 0.8, 0.9],
        [1.5, 1.7, 0.85],
        [1.7, 2.7, 0.9],
        [2.75, 2.75, 0.9],
        [3.85, 2.7, 0.95],
        [3.6, 0.95, 1],
      ]),
      to: path([
        [4.4, 3.6, 0.7],
        [3.0, 3.8, 0.6],
        [0.3, 0.9, 0.7],
        [0.2, 2.2, 0.7],
        [1.1, 4.0, 0.7],
        [2.7, 4.4, 1.0],
        [4.3, 4.3, 0.6],
        [1.6, 2.6, 0.6],
      ]),
    },
    close: {
      x: [0.7, 3.3],
      z: [1.35, 0.25],
      y: 3.6,
      stand: 2.3,
      az: 0.02,
      el: 0.2,
      d: 3.1,
      to: [1.95, 3.6, 0.62],
      full: [2.0, 3.8, 0.7],
    },
    four: { az: 0.82, el: 0.42, d: 6.6, to: [2.35, 2.45, 0.5] },
    cast,
    walls: ["art"],
    skin: [0.34, 0.34],
    sim: {
      flat: ["shell", "pane", "art"],
      fixed: [
        "shell",
        "pane",
        "art",
        "mill",
        "belt",
        "belt2",
        "pedestal",
        "controller",
        "cabinet",
        "fence1",
        "fence2",
        "fence3",
        "cell",
        "rack",
        "bench",
      ],
      group: {},
      basket: "partsbin",
      stand: 0.33,
      drop: 0.3,
      rest: 0.15,
      toys: [
        ["tpart", [2.35, 1.1, 0.0225]],
        ["trotor", [3.05, 2.72, 0.0225]],
        ["tcoil", [3.95, 0.7, 0.02]],
      ],
      left: { carry: { part: "pallet2", by: [1.47, 2.25] } },
      parcel: [1.42, 0.42, 0.0575],
      goal: [4.0, 2.98, 0.0575],
      stops: ["mill", "belt", "cell", "rack"],
      size: { clean: 1.8 },
      sweeper: "scrub",
      box: null,
      start: {
        carry: [2.6, 0.35, 2.9],
        held: [1.75, 1.05, 0.6],
        tidy: [1.7, 0.5, 1.0],
        look: [4.6, 0.4, 2.4],
        clean: [4.7, 0.35, Math.PI],
      },
      jobs: {
        clean: "Clean the floor",
        tidy: "Sort parts",
        look: "Check the machines",
        carry: "Carry a box",
      },
      block: { part: "trolley", by: [1.72, -0.5], lift: 0.5 },
      idle: (t) => line(mod(t, ALL)),
    },
    days: ["March", "July", "Today"],
  });
})();
