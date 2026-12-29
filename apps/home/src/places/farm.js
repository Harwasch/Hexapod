// The farm: a tractor on its round, two people who pick and empty crates, a robot that weeds a bed, hens and a dog.
// The crates go round for real: filled at the bed, carried by the trailer, tipped out at the barn, brought back empty.
(function () {
  "use strict";
  const P = window.Place,
    { V, T, RZ, RX, RY, SK, chain, plan, fitAll, dog, at, clamp, smooth, wrap, path } = P,
    k = 0.38,
    TAU = Math.PI * 2,
    Q = Math.PI / 2;
  const FLIP = new Float32Array([1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]),
    mix = (a, b, t) => a + (b - a) * t,
    mixv = (a, b, t) => a.map((q, i) => mix(q, b[i], t)),
    ramp = (u, a, b) => smooth((u - a) / (b - a));
  const back = (m, p) => {
    const d = [p[0] - m[12], p[1] - m[13], p[2] - m[14]];
    return [0, 1, 2].map((c) => m[c * 4] * d[0] + m[c * 4 + 1] * d[1] + m[c * 4 + 2] * d[2]);
  }; // a point seen from a part
  const two = (r, z, a, b, up) => {
    const d = clamp(Math.hypot(r, z), 0.02, a + b - 1e-3),
      q = Math.atan2(z, r) + up * Math.acos(clamp((a * a + d * d - b * b) / (2 * a * d), -1, 1)),
      t = Math.atan2(z, r);
    return [q, Math.atan2(d * Math.sin(t) - a * Math.sin(q), d * Math.cos(t) - a * Math.cos(q))];
  };
  // two links that put a hand at point p, seen from the shoulder
  const reach = (S, p0) => {
    const yaw = Math.atan2(p0[1], Math.max(p0[0], 0.02)) * ramp(p0[2], -0.45, -0.12),
      cy = Math.cos(yaw),
      sy = Math.sin(yaw),
      p = [p0[0] * cy + p0[1] * sy, p0[1] * cy - p0[0] * sy, p0[2]],
      r = p[0],
      w = Math.hypot(p[1], p[2]),
      z = p[2] > 0 ? w : -w,
      a = z > 0 ? Math.atan2(-p[1], p[2]) : Math.atan2(p[1], -p[2]),
      U = 0.275,
      F = 0.3,
      [q, e] = two(r, z, U, F, -1),
      R = chain(S, RZ(yaw), RX(a));
    return [chain(R, RY(-q)), chain(R, T(U * Math.cos(q), 0, U * Math.sin(q)), RY(-e))];
  };
  const big = (p, q) => [p[0] + (q[0] - p[0]) / k, p[1] + (q[1] - p[1]) / k, q[2] / k]; // a place in the yard, in the metres of somebody who stands at p

  // ---- somebody at work. low: how far the hips drop; lean: bend forward; hands: [left, right] places in the yard with how much they are held there; seat: hips and feet of somebody who sits
  function folk(p, h, s, go, t, look, o) {
    const step = 0.62,
      f = s / (step * 2),
      W = f * TAU,
      low = o.low || 0,
      lean = 0.045 * go + (o.lean || 0),
      z = o.seat ? o.seat.z : 0.925 - 0.022 * go + go * 0.016 * Math.cos(W * 2) - low,
      sh = o.seat ? 0 : -0.16 * (o.lean || 0),
      G = chain(T(p[0], p[1], 0), RZ(h), T(sh, 0, z)),
      B = chain(G, RY(lean), RZ(go * 0.1 * Math.sin(W))),
      L = [
        ["ptorso", B],
        ["pneck", B],
        ["phips", chain(G, RY(lean * 0.35), RZ(-go * 0.07 * Math.sin(W)))],
        ["phead", chain(B, T(0.012, 0, 0.565), RZ(o.look || 0), RY(-lean * 0.55 + (o.nod || 0)))],
      ];
    [1, -1].forEach((e, j) => {
      const q = (((f + (e > 0 ? 0 : 0.5)) % 1) + 1) % 1,
        sw = q < 0.5,
        fx =
          (sw ? smooth(q * 2) * 2 - 1 : 1 - (q - 0.5) * 4) * step * 0.5 * go -
          sh +
          (low > 0.2 ? e * 0.07 * low : 0),
        fz = sw ? Math.sin(q * TAU) * 0.075 * go : 0,
        foot = o.seat ? o.seat.foot : [fx - 0.01, fz + 0.11 - z],
        [a, b] = two(foot[0], foot[1], 0.42, 0.4, 1),
        hp = chain(G, T(0, e * (0.085 + 0.05 * low), -0.03)),
        kx = Math.cos(a) * 0.42,
        kz = Math.sin(a) * 0.42;
      L.push(
        ["pthigh", chain(hp, RY(-a))],
        ["pshin", chain(hp, T(kx, 0, kz), RY(-b))],
        [
          "pshoe",
          chain(
            hp,
            T(kx + Math.cos(b) * 0.4, 0, kz + Math.sin(b) * 0.4),
            RY(
              o.seat
                ? -0.1
                : sw
                  ? go * (0.5 * Math.cos(q * TAU))
                  : go * 0.22 * smooth((q - 0.8) * 5),
            ),
          ),
        ],
      );
      const S = chain(B, T(0, e * 0.155, 0.405)),
        w = go * 0.46 * Math.sin(W) * -e,
        free = [
          0.07 + 0.3 * Math.sin(w) + 0.05 * go + 0.1 * lean,
          e * 0.054,
          -0.54 + 0.06 * Math.abs(w),
        ],
        H = o.hands && o.hands[j],
        m = H ? mixv(free, back(S, H.big || big(p, H.p)), H.w) : free,
        r = reach(S, m);
      L.push(["parm", r[0]], ["pfore", e > 0 ? chain(r[1], FLIP) : r[1]]);
    });
    const out = L.map((q) => [q[0], q[1], 0, look]);
    if (look.hat) out.push([look.hat, L[3][1], 0, look]);
    return o.raw ? out : fitAll(out, p, k);
  }
  const body = (a, h) => [a.p[0], a.p[1], 0.33 * k, 0.28 * k, h == null ? a.h : h, 0.5];

  // ---- the track: a rounded rectangle, driven clockwise. The back axle follows it exactly, the trailer is pulled by its pin
  const X0 = 0.78,
    X1 = 4.0,
    Y0 = 0.56,
    Y1 = 3.4,
    R0 = 0.95,
    LB = 1.436 * k,
    HI = 0.54 * k,
    DB = 1.4 * k;
  const ROAD = (() => {
    const c = [
        [X0 + R0, Y0 + R0, -Q, -Math.PI],
        [X0 + R0, Y1 - R0, Math.PI, Q],
        [X1 - R0, Y1 - R0, Q, 0],
        [X1 - R0, Y0 + R0, 0, -Q],
      ],
      raw = [];
    c.forEach(([x, y, a, b]) => {
      for (let i = 0; i <= 40; i++) {
        const q = a + ((b - a) * i) / 40;
        raw.push([x + R0 * Math.cos(q), y + R0 * Math.sin(q)]);
      }
    });
    const even = (A, n) => {
      const B = A.concat([A[0]]),
        l = [0];
      for (let i = 1; i < B.length; i++)
        l.push(l[i - 1] + Math.hypot(B[i][0] - B[i - 1][0], B[i][1] - B[i - 1][1]));
      const all = l[l.length - 1],
        o = [];
      let j = 0;
      for (let i = 0; i < n; i++) {
        const s = (all * i) / n;
        while (l[j + 1] < s) j++;
        const f = (s - l[j]) / (l[j + 1] - l[j] || 1);
        o.push([mix(B[j][0], B[j + 1][0], f), mix(B[j][1], B[j + 1][1], f)]);
      }
      return [o, all];
    };
    const N = 800;
    let [A, len] = even(raw, N);
    for (let q = 0; q < 220; q++)
      A = A.map((p, i) => {
        const a = A[(i + N - 1) % N],
          b = A[(i + 1) % N];
        return [(a[0] + 2 * p[0] + b[0]) / 4, (a[1] + 2 * p[1] + b[1]) / 4];
      });
    [A, len] = even(A, N);
    const h = A.map((p, i) => {
        const a = A[(i + N - 2) % N],
          b = A[(i + 2) % N];
        return Math.atan2(b[1] - a[1], b[0] - a[0]);
      }),
      c2 = h.map((x, i) => wrap(h[(i + 6) % N] - h[(i + N - 6) % N]) / ((12 * len) / N));
    let f = h[0];
    const tr = [];
    let pin = null;
    for (let n = 0; n < N * 3; n++) {
      const i = n % N,
        q = [A[i][0] - Math.cos(h[i]) * HI, A[i][1] - Math.sin(h[i]) * HI];
      if (pin) {
        const d = Math.hypot(q[0] - pin[0], q[1] - pin[1]),
          w = Math.atan2(q[1] - pin[1], q[0] - pin[0]);
        f += (d * Math.sin(w - f)) / DB;
      }
      pin = q;
      tr[i] = f;
    }
    const I = (a, s) => {
        const x = ((((s / len) * N) % N) + N) % N,
          i = Math.floor(x),
          j = (i + 1) % N,
          u = x - i;
        return [a[i], a[j], u];
      },
      ang = (a, s) => {
        const [p, q, u] = I(a, s);
        return p + wrap(q - p) * u;
      };
    const near = (x, y) => {
      let b = 0,
        d = 1e9;
      A.forEach((p, i) => {
        const e = Math.hypot(p[0] - x, p[1] - y);
        if (e < d) {
          d = e;
          b = i;
        }
      });
      return (b * len) / N;
    };
    return {
      len,
      near,
      at: (s) => {
        const [p, q, u] = I(A, s),
          [c, d, v] = I(c2, s),
          h0 = ang(h, s),
          f0 = ang(tr, s),
          x = mix(p[0], q[0], u),
          y = mix(p[1], q[1], u),
          px = x - Math.cos(h0) * HI,
          py = y - Math.sin(h0) * HI;
        return {
          x,
          y,
          h: h0,
          c: mix(c, d, v),
          f: f0,
          tx: px - Math.cos(f0) * DB,
          ty: py - Math.sin(f0) * DB,
        };
      },
    };
  })();
  // it stops twice in a round: A where the crates are filled, B at the barn door
  const SA = ROAD.near(1.62, Y0),
    SB0 = ROAD.near(X0, 2.66),
    SB = SB0 < SA ? SB0 + ROAD.len : SB0,
    VT = 1.55 * k,
    AC = 0.75 * k,
    WAIT_A = 6.6,
    WAIT_B = 12.4,
    ride = (d) => d / VT + VT / AC,
    D1 = SB - SA,
    D2 = ROAD.len - D1,
    TB = WAIT_A + ride(D1),
    TC = TB + WAIT_B,
    ALL = TC + ride(D2);
  const gone = (u, d) => {
    const T_ = ride(d),
      a = VT / AC;
    u = clamp(u, 0, T_);
    return u < a ? 0.5 * AC * u * u : u > T_ - a ? d - 0.5 * AC * (T_ - u) ** 2 : VT * (u - a / 2);
  };
  const way = (t) => {
    t = ((t % ALL) + ALL) % ALL;
    return (
      SA + (t < WAIT_A ? 0 : t < TB ? gone(t - WAIT_A, D1) : t < TC ? D1 : D1 + gone(t - TC, D2))
    );
  };
  const cart = (t) => {
    const r = ROAD.at(way(t));
    return chain(T(r.tx, r.ty, 0), RZ(r.f), SK(k));
  };
  const turns = (R) => {
      const n = Math.round(ROAD.len / (R * k) / TAU);
      return (s) => ((s - SA) / ROAD.len) * n * TAU;
    },
    rollR = turns(0.54),
    rollF = turns(0.335),
    rollT = turns(0.32);
  const DRIVER = {
    a: [0.86, 0.6, 0.22],
    b: [0.93, 0.72, 0.32],
    c: [0.95, 0.95, 1.05],
    s: [0.8, 0.72, 0.66],
    h: [0.1, 0.07, 0.06],
    t: [0.22, 0.34, 0.38],
    hat: "cap",
  };
  function tractor(t) {
    const s = way(t),
      r = ROAD.at(s),
      go = Math.min(1, Math.abs(way(t + 0.1) - way(t - 0.1)) / 0.2 / VT),
      shake = 0.006 * go * Math.sin(t * 23) + 0.002 * Math.sin(t * 41),
      B = chain(T(r.x, r.y, 0), RZ(r.h), SK(k), T(0, 0, shake)),
      F = chain(T(r.x, r.y, 0), RZ(r.h), SK(k)),
      C = chain(T(r.tx, r.ty, 0), RZ(r.f), SK(k)),
      st = Math.atan(ROAD.at(s + 0.05).c * LB),
      L = [
        ["tractor", B],
        ["trailer", C],
      ],
      w = rollR(s),
      v = rollF(s),
      q = rollT(s);
    [1, -1].forEach((e) => {
      const side = (M, a) => (e > 0 ? chain(M, RY(a)) : chain(M, FLIP, RY(a)));
      L.push(
        ["wheelR", side(chain(F, T(0, e * 0.487, 0.54)), w)],
        ["wheelF", side(chain(F, T(1.436, e * 0.487, 0.335), RZ(st)), v)],
        ["wheelT", side(chain(C, T(0, e * 0.47, 0.32)), q)],
      );
    });
    const turn = st * 3.2,
      wh = chain(B, T(0.42, 0, 1.31), RY(-0.42), RZ(turn));
    L.push(["swheel", wh]);
    // the driver sits, holds the wheel and looks back at the people while standing
    const u = ((t % ALL) + ALL) % ALL,
      look =
        u < WAIT_A
          ? 1.15 * ramp(u, 0.3, 1.1) * (1 - ramp(u, WAIT_A - 1, WAIT_A - 0.2)) * -1
          : u > TB && u < TC
            ? 1.2 * ramp(u, TB + 0.4, TB + 1.2) * (1 - ramp(u, TC - 1, TC - 0.2))
            : clamp(st * 1.3, -0.6, 0.6),
      man = [0, 0],
      gx = (a) =>
        at(chain(T(0.42, 0, 1.31 + 0), RY(-0.42), RZ(clamp(turn, -0.5, 0.5))), [
          0.17 * Math.cos(a),
          0.17 * Math.sin(a),
          0,
        ]),
      H = [2.35, -2.35].map((a) => ({ big: gx(a), w: 1 }));
    const D = folk(man, 0, 0, 0, t, DRIVER, {
        raw: 1,
        seat: { z: 1.02, foot: [0.4, -0.3] },
        lean: 0.06,
        look,
        hands: H,
      }),
      M = chain(B, T(0.06, 0, 0));
    D.forEach((q) => {
      L.push([q[0], chain(M, q[1]), 0, q[3]]);
    });
    const mid = at(B, [0.7, 0, 0]),
      tm = at(C, [0.1, 0, 0]);
    return {
      L,
      C,
      r,
      blobs: [
        [mid[0], mid[1], 1.14 * k, 0.62 * k, r.h, 0.55],
        [tm[0], tm[1], 1.08 * k, 0.6 * k, r.f, 0.5],
      ],
    };
  }

  // ---- crates. A pose is [x, y, height of the bottom, heading, tilt]
  const BZ = 0.7,
    slot = (C, e) => {
      const p = at(C, [-0.8, e * 0.26, BZ]);
      return [p[0], p[1], p[2], Math.atan2(C[1], C[0]), 0];
    };
  const held = (a) => [
    a.p[0] + Math.cos(a.h) * 0.42 * k,
    a.p[1] + Math.sin(a.h) * 0.42 * k,
    (0.84 + 0.012 * a.go * Math.sin((a.s / k / 0.62) * TAU)) * k,
    a.h,
    0,
  ];
  const blend = (a, b, u) => [
    mix(a[0], b[0], u),
    mix(a[1], b[1], u),
    mix(a[2], b[2], u) + 0.05 * k * Math.sin(Math.PI * u),
    a[3] + wrap(b[3] - a[3]) * u,
    mix(a[4], b[4], u),
  ];
  const matrix = (c) =>
    chain(T(c[0], c[1], c[2]), RZ(c[3]), SK(k), T(0, 0, 0.1), RY(c[4]), T(0, 0, -0.1));
  const grips = (c) => {
    const M = matrix(c);
    return [
      [0, 0.205, 0.125],
      [0, -0.205, 0.125],
    ].map((p) => at(M, p));
  };
  const PUT = 1.6,
    IN = [
      [0.065, 0.095],
      [-0.065, 0.095],
      [0.065, -0.095],
      [-0.065, -0.095],
    ]; // seconds to put down or lift; where the four heads lie in a crate
  const down = (u) => ({
      c: ramp(u, 0.15, 1.0),
      w: 1 - ramp(u, 1.05, 1.4),
      b: ramp(u, 0, 0.95) * (1 - ramp(u, 1.1, PUT)),
    }),
    up = (u) => down(PUT - u);

  // ---- a list of steps with fixed moments: {stay: .., until: moment} waits for something
  const steps = (list) => {
    let c = 0;
    const o = list.map((q) => {
      const s = Object.assign({}, q);
      if (s.go) c += ((P.round(s.go).length - 1) * 0.04) / s.v + 0.5;
      else {
        if (s.until != null) s.stay = Math.max(0.3, s.until - c);
        c += s.stay;
      }
      return s;
    });
    const pl = plan(o, k),
      from = {};
    let x = 0;
    o.forEach((q, i) => {
      if (q.id) from[q.id] = x;
      x += q.go ? ((P.round(q.go).length - 1) * 0.04) / q.v + 0.5 : q.stay;
    });
    pl.from = from;
    pl.sum = x;
    return pl;
  };
  const cA = cart(0),
    cB = cart(TB),
    away = (C, e) => at(C, [-1.27, e * 0.26, 0]).slice(0, 2),
    A1 = away(cA, 1),
    A2 = away(cA, -1),
    B1 = away(cB, 1),
    B2 = away(cB, -1),
    hA = Math.atan2(cA[1], cA[0]),
    hB = Math.atan2(cB[1], cB[0]);
  // ---- the picker: gives the full crate to the trailer, takes an empty one, fills it at the bed
  const HX = [2.58, 2.71, 2.84, 2.97],
    HY = 1.235,
    WA = [3.06, 1.0],
    DN = [2.775, 0.885],
    GA = [2.775, 1.06, 0, Q, 0],
    K1 = [2.6, 1.035],
    K2 = [2.95, 1.035],
    PICK = 8.6,
    w1 = 1.1 * k;
  const PA = steps([
    { stay: 0.25, face: hA, id: "come" },
    { go: [WA, [3.05, 0.62], A1], v: w1, face: hA },
    { stay: PUT, face: hA, id: "load" },
    { go: [A1, A2], v: 0.7 * k, face: hA },
    { stay: PUT, face: hA, id: "empty" },
    { go: [A2, [A2[0] + 0.06, 0.78], DN], v: w1 },
    { stay: PUT, face: Q, id: "down" },
    { go: [DN, [2.64, 0.9], K1], v: 0.8 * k, face: Q },
    { stay: PICK, face: Q, id: "one" },
    { go: [K1, [2.66, 0.87], [2.88, 0.87], K2], v: 0.9 * k, face: Q },
    { stay: PICK, face: Q, id: "two" },
    { go: [K2, [2.9, 0.9], DN], v: 0.8 * k, face: Q },
    { stay: PUT, face: Q, id: "lift" },
    { go: [DN, [2.94, 0.87], WA], v: w1, face: hA + 0.5 },
    { stay: 1, until: ALL, face: hA + 0.5, id: "wait" },
  ]);
  // the four pickings: when a head is gripped, pulled and laid in the crate
  const JOB = [0, 1, 2, 3].map((i) => {
    const b = PA.from[i < 2 ? "one" : "two"] + 1.2 + (i % 2) * 3.2;
    return { i, a: b, grip: b + 0.9, lay: b + 2.2, end: b + 2.9, right: i < 2 };
  });
  // ---- the second one waits at the barn, empties the crate into the big bin, then feeds the hens
  const WB = [0.2, 1.5],
    BT = [0.215, 1.865],
    BINC = [0.035, 1.865, 0.315, Math.PI, 0],
    HF = [1.93, 3.7];
  const PB = steps([
    { stay: 0.4, until: TB + 0.1, face: -0.3, id: "wait" },
    { go: [WB, B1], v: w1 * 1.2, face: hB },
    { stay: PUT, face: hB, id: "take" },
    { go: [B1, [0.36, B1[1] + 0.12], BT], v: w1 * 1.15 },
    { stay: 2.5, face: Math.PI, id: "tip" },
    { go: [BT, [0.36, B1[1] + 0.1], [0.62, B1[1] - 0.06], B2], v: w1 * 1.25, face: hB },
    { stay: PUT, face: hB, id: "give" },
    { go: [B2, [0.6, B2[1] - 0.02], WB], v: w1 * 0.9 },
    { stay: 2.4, face: hB },
    { go: [WB, [0.7, 1.9], [0.72, 2.8], [1.1, 3.45], HF], v: w1 * 1.15 },
    { stay: 5.6, face: Q, id: "feed" },
    { go: [HF, [1.1, 3.45], [0.72, 2.8], [0.7, 1.9], WB], v: w1 * 1.2 },
    { stay: 1, until: TB + ALL, face: -0.3 },
  ]);
  // PB runs from its own waiting moment: its second TB is the tractor's second TB, so both have the same length
  const LOOKA = {
      a: [0.2, 0.42, 0.4],
      b: [0.9, 0.88, 0.78],
      c: [0.92, 0.84, 0.72],
      s: [1.16, 1.12, 1.08],
      h: [0.4, 0.22, 0.11],
      hat: "straw",
    },
    LOOKB = {
      a: [0.62, 0.22, 0.18],
      b: [0.7, 0.3, 0.24],
      c: [0.7, 0.78, 0.95],
      s: [0.62, 0.56, 0.54],
      h: [0.07, 0.055, 0.05],
    };
  const atA = (t) => PA.at(((t % ALL) + ALL) % ALL),
    tb = (t) => {
      const x = ((t % ALL) + ALL) % ALL;
      return x < TB + 0.05 ? x + ALL : x;
    },
    atB = (t) => PB.at(tb(t)); // the wait at the start of the list is the end of the round before
  // where a crate is, x seconds after it came to the picker's trailer full; it is back in the same hands after two rounds
  const tA = PA.from,
    bB = PB.from;
  function crate(x) {
    x = ((x % (2 * ALL)) + 2 * ALL) % (2 * ALL);
    const t = x % ALL,
      C = cart(t),
      a = atA(t),
      b = atB(t);
    if (x < ALL) {
      if (t < tA.load) return { c: held(a), by: "A" };
      if (t < tA.load + PUT) return { c: blend(held(a), slot(C, 1), down(t - tA.load).c), by: "A" };
      if (t < bB.take) return { c: slot(C, 1) };
      if (t < bB.take + PUT) return { c: blend(held(b), slot(C, 1), up(t - bB.take).c), by: "B" };
      if (t < bB.tip) return { c: held(b), by: "B" };
      const u = t - bB.tip;
      if (u < 2.5) {
        const w = ramp(u, 0.1, 0.7) * (1 - ramp(u, 1.9, 2.45)),
          c = blend(held(b), BINC, w);
        c[4] = 2.0 * ramp(u, 0.6, 1.2) * (1 - ramp(u, 1.7, 2.1));
        return { c, by: "B" };
      }
      if (t < bB.give) return { c: held(b), by: "B" };
      if (t < bB.give + PUT)
        return { c: blend(held(b), slot(C, -1), down(t - bB.give).c), by: "B" };
      return { c: slot(C, -1) };
    }
    if (t < tA.empty) return { c: slot(C, -1) };
    if (t < tA.empty + PUT) return { c: blend(held(a), slot(C, -1), up(t - tA.empty).c), by: "A" };
    if (t < tA.down) return { c: held(a), by: "A" };
    if (t < tA.down + PUT) return { c: blend(held(a), GA, down(t - tA.down).c), by: "A" };
    if (t < tA.lift) return { c: GA };
    if (t < tA.lift + PUT) return { c: blend(held(a), GA, up(t - tA.lift).c), by: "A" };
    return { c: held(a), by: "A" };
  }
  const HS = k,
    inCrate = (c, i) => at(matrix(c), [IN[i][0], IN[i][1], 0.095 + 0.014 * (i % 2)]);
  function people(t) {
    t = ((t % ALL) + ALL) % ALL;
    const L = [],
      c1 = crate(t),
      c2 = crate(t + ALL);
    [c1, c2].forEach((q) => L.push(["crate", matrix(q.c)]));
    // ---- the picker
    const a = atA(t),
      id = a.o.id,
      u = a.u,
      o = { hands: [null, null], nod: 0 };
    const mine = [c1, c2].find((q) => q.by === "A");
    let w = mine ? 1 : 0;
    if (id === "load" || id === "empty" || id === "down" || id === "lift") {
      const g = id === "load" || id === "down" ? down(u) : up(u),
        low = id === "load" || id === "empty";
      w = g.w;
      o.lean = g.b * (low ? 0.42 : 0.95);
      o.low = g.b * (low ? 0.07 : 0.5);
      o.nod = 0.22 * g.b;
    }
    if (mine) {
      const g = grips(mine.c),
        left = Math.cos(mine.c[3] - a.h) > 0 ? g : [g[1], g[0]];
      o.hands = left.map((p) => ({ p, w }));
    }
    const free = []; // heads that are not standing in the bed
    if (id === "one" || id === "two") {
      const b = ramp(u, 0.1, 1.1) * (1 - ramp(u, PICK - 1.0, PICK - 0.1));
      o.low = 0.5 * b;
      o.lean = 0.92 * b;
      o.nod = 0.12 * b;
      const J = JOB.filter((j) => j.right === (id === "one")),
        knee = { p: [a.p[0] + (id === "one" ? -0.07 : 0.07), a.p[1] + 0.13, 0.46 * k], w: 0.8 * b };
      o.hands = id === "one" ? [knee, null] : [null, knee];
      const j = J.find((q) => t >= q.a && t < q.end) || (t < J[0].a ? null : null),
        h = id === "one" ? 1 : 0,
        rest = [a.p[0] + (id === "one" ? 0.06 : -0.06), a.p[1] + 0.14, 0.42 * k];
      let hand = rest;
      if (j) {
        const bed = [HX[j.i], HY, 0.055 + 0.05 * k],
          cell = inCrate(GA, j.i),
          over = [cell[0], cell[1], cell[2] + 0.07 * k];
        hand =
          t < j.grip
            ? mixv(rest, bed, ramp(t, j.a, j.grip - 0.1))
            : t < j.lay
              ? mixv(bed, over, ramp(t, j.grip + 0.15, j.lay))
              : mixv(over, rest, ramp(t, j.lay + 0.15, j.end));
        hand = hand.slice();
        if (t > j.grip && t < j.lay)
          hand[2] += 0.16 * k * Math.sin(Math.PI * ramp(t, j.grip + 0.15, j.lay));
        o.look =
          (id === "one" ? -0.3 : 0.3) *
          ramp(t, j.grip + 0.2, j.lay) *
          (1 - ramp(t, j.lay + 0.2, j.end));
      }
      o.hands[h] = { p: hand, w: b };
    }
    if (id === "wait") {
      o.look = 0.5 * ramp(u, 0.4, 1.4) + 0.12 * Math.sin(t * 0.8);
    }
    if (!o.look && !a.go && !id) o.look = 0.1 * Math.sin(t);
    L.push(...folk(a.p, a.h, a.s / k, a.go, t, LOOKA, o));
    // the four heads: in the bed, in the hand, in the crate
    JOB.forEach((j) => {
      let p,
        s = 1,
        h = j.i * 1.3;
      if (t < j.grip) {
        p = [HX[j.i], HY, 0.047];
        s = ramp(t, 1.5 + j.i * 0.5, 11 + j.i * 0.5);
      } else if (t < j.lay + 0.12) {
        const q =
          a.o.id === "one" || a.o.id === "two" ? o.hands[id === "one" ? 1 : 0].p : inCrate(GA, j.i);
        p = [q[0], q[1], q[2] - 0.055 * k];
        if (t < j.grip + 0.15) p = mixv([HX[j.i], HY, 0.047], p, ramp(t, j.grip, j.grip + 0.15));
        if (t > j.lay) p = mixv(p, inCrate(GA, j.i), ramp(t, j.lay, j.lay + 0.12));
      } else {
        const q = inCrate(c2.c, j.i);
        p = q;
        h += c2.c[3] - Q;
      }
      if (s > 0.03) L.push(["head", chain(T(p[0], p[1], p[2]), RZ(h), SK(HS * s))]);
    });
    // the four that ride in the full crate, and fall into the bin
    const tip = t - bB.tip;
    [0, 1, 2, 3].forEach((i) => {
      const f0 = 0.98 + i * 0.07;
      if (tip < f0) {
        const q = inCrate(c1.c, i),
          M = matrix(c1.c);
        M[12] = q[0];
        M[13] = q[1];
        M[14] = q[2];
        L.push(["head", chain(M, RZ(i * 1.3))]);
      } else if (tip < f0 + 1.5) {
        const c = crate(bB.tip + f0).c,
          q = inCrate(c, i),
          v = tip - f0,
          e = [BINC[0] - 0.05 + 0.05 * (i % 2), BINC[1] + (i < 2 ? 0.07 : -0.07), 0.185],
          f = clamp(v / 0.3, 0, 1);
        const z = Math.max(e[2], q[2] - 4.9 * k * v * v);
        L.push([
          "head",
          chain(
            T(mix(q[0], e[0], f), mix(q[1], e[1], f), z),
            RZ(i),
            RY(2 * (1 - f)),
            SK(HS * (1 - ramp(v, 0.7, 1.5)) + 1e-4),
          ),
        ]);
      }
    });
    // ---- the one at the barn
    const b = atB(t),
      q = { hands: [null, null], nod: 0 },
      ib = b.o.id,
      v = b.u,
      his = c1.by === "B" ? c1 : null;
    let wb = his ? 1 : 0;
    if (ib === "take" || ib === "give") {
      const g = ib === "give" ? down(v) : up(v);
      wb = g.w;
      q.lean = 0.42 * g.b;
      q.low = 0.07 * g.b;
      q.nod = 0.2 * g.b;
    }
    if (ib === "tip") {
      const g = ramp(v, 0.1, 0.8) * (1 - ramp(v, 1.8, 2.5));
      q.lean = 0.22 * g;
      q.nod = 0.25 * g;
    }
    if (his) q.hands = grips(his.c).map((p) => ({ p, w: wb }));
    if (ib === "feed") {
      const n = Math.floor(v / 1.4),
        x = v / 1.4 - n,
        g = b.near,
        s = ramp(x, 0.15, 0.5) * (1 - ramp(x, 0.55, 0.95));
      q.nod = 0.3 * g;
      q.lean = 0.1 * g;
      q.hands = [
        { p: [HF[0] - 0.055, HF[1] + 0.07, 0.98 * k], w: g },
        { p: [HF[0] + 0.05 + 0.1 * s, HF[1] + 0.06 + 0.09 * s, (0.98 + 0.12 * s) * k], w: g },
      ];
      if (x > 0.5 && x < 0.95 && g > 0.6)
        for (let i = 0; i < 9; i++) {
          const f = (x - 0.5) * 1.4,
            d = [0.1 * Math.sin(i * 2.4) * f, 0.55 * f + 0.06 * Math.cos(i * 1.7) * f];
          const z = 1.1 * k - 4.9 * k * f * f * 0.8;
          if (z > 0.02)
            L.push([
              "bee",
              chain(T(HF[0] + 0.15 + d[0], HF[1] + 0.15 + d[1] * 0.5, z), SK(k * 0.8)),
            ]);
        }
    }
    if (!ib || ib === "wait") q.look = b.go ? 0 : 0.35 * Math.sin(t * 0.6) * b.near;
    L.push(...folk(b.p, b.h, b.s / k, b.go, t, LOOKB, q));
    if (ib === "feed" || (b.o.go && t > bB.feed - 6 && t < bB.feed + 9)) {
      /* hands are free on this way */
    }
    return { L, blobs: [body(a), body(b)] };
  }

  // ---- the weeding robot: works along its bed to the far end and back, stops, looks and pulls
  const RX0 = 1.67,
    RX1 = 2.97,
    RY0 = 1.875,
    NS = 6;
  function weeder(t) {
    const x = ((((t % ALL) + ALL) % ALL) / ALL) * NS * 2,
      i = Math.floor(x),
      u = x - i,
      D = ALL / (NS * 2),
      mv = smooth(clamp((u * D) / 1.15, 0, 1)),
      n0 = i < NS ? i : 2 * NS - i,
      n1 = i < NS ? i + 1 : 2 * NS - i - 1,
      f = mix(n0, n1, mv) / NS,
      px = mix(RX0, RX1, f),
      M = chain(T(px, RY0, 0), SK(k)),
      roll = (px - RX0) / (0.215 * k),
      L = [["weeder", M]];
    [1, -1].forEach((e) =>
      [-0.42, 0.36].forEach((wx) => {
        const m = chain(M, T(wx, e * 0.68, 0.215));
        L.push(["wwheel", e > 0 ? chain(m, RY(roll)) : chain(m, FLIP, RY(roll))]);
      }),
    );
    const w = clamp((u * D - 1.0) / (D - 1.05), 0, 1),
      spots = [
        [0.86, 0.17],
        [0.8, -0.15],
      ].map(([a, b], j) => [a - 0.05 * Math.sin(i * 2.1 + j), b * (i % 2 ? 1 : -1)]),
      rest = [0.8, 0, 0.4],
      hit = (g, a, b) => ramp(g, a, a + 0.1) * (1 - ramp(g, b - 0.08, b)),
      s1 = hit(w, 0.1, 0.46),
      s2 = hit(w, 0.54, 0.92),
      ga = ramp(w, 0, 0.14) * (1 - ramp(w, 0.46, 0.58)),
      gb = ramp(w, 0.46, 0.6) * (1 - ramp(w, 0.9, 1)),
      goal = [
        rest[0] + (spots[0][0] - rest[0]) * ga + (spots[1][0] - rest[0]) * gb,
        spots[0][1] * ga + spots[1][1] * gb,
        0.36 - 0.2 * Math.max(s1, s2) + 0.02 * Math.sin(t * 20) * Math.max(s1, s2),
      ];
    const S0 = [0.6, 0, 0.74],
      dx = goal[0] - S0[0],
      dy = goal[1] - S0[1],
      yaw = Math.atan2(dy, dx),
      r = Math.hypot(dx, dy),
      [q1, q2] = two(r, goal[2] + 0.13 - S0[2], 0.28, 0.28, 1),
      A = chain(M, T(S0[0], 0, S0[2]), RZ(yaw)),
      E = chain(A, T(0.28 * Math.cos(q1), 0, 0.28 * Math.sin(q1)));
    L.push(
      ["wturret", chain(M, T(S0[0], 0, S0[2] + 0.05), RZ(yaw))],
      ["warm1", chain(A, RY(-q1))],
      ["warm2", chain(E, RY(-q2))],
      ["wtool", chain(E, T(0.28 * Math.cos(q2), 0, 0.28 * Math.sin(q2)), RZ(t * 5 * 0))],
    );
    return {
      L,
      blobs: [
        [px, RY0 - 0.68 * k, 0.52 * k, 0.1 * k, 0, 0.5],
        [px, RY0 + 0.68 * k, 0.52 * k, 0.1 * k, 0, 0.5],
      ],
    };
  }

  // ---- hens: a few steps, a look, some pecking
  const hen = (kind, pts, seed) => {
    const l = [];
    pts.forEach((p, i) => {
      const q = pts[(i + 1) % pts.length];
      l.push(
        {
          stay: 2.6 + 1.7 * Math.abs(Math.sin(seed + i * 2.3)),
          face: Math.atan2(q[1] - p[1], q[0] - p[0]) + 0.9 * Math.sin(seed * 3 + i),
        },
        { go: [p, q], v: 0.3 * k },
      );
    });
    const pl = plan(l, k);
    return (t) => {
      const x = ((((t % ALL) + ALL) % ALL) / ALL) * pl.all,
        a = pl.at(x),
        w = (a.s / k / 0.13) * TAU,
        c = x * 1.1 + seed,
        n = Math.floor(c),
        f = c - n,
        g = (1 - a.go) * (n % 4 === 3 ? 0 : 1) * a.near,
        peck =
          g *
          Math.pow(Math.sin(Math.PI * clamp(f / 0.75, 0, 1)), 2) *
          (0.86 + 0.14 * Math.cos(f * 30)),
        bob = a.go * 0.02 * Math.sin(w * 2),
        B = chain(
          T(a.p[0], a.p[1], 0),
          RZ(a.h),
          SK(k),
          T(0, 0, 0.245 + 0.006 * Math.abs(Math.sin(w))),
          RY(0.5 * peck),
        ),
        L = [
          ["hen" + kind, B],
          [
            "henh" + kind,
            chain(
              B,
              T(0.098 + bob, 0, 0.075),
              RZ(g < 0.2 && !a.go ? 0.7 * Math.sin(Math.floor(x * 1.6) * 2.1 + seed) : 0),
              RY(1.75 * peck),
            ),
          ],
        ];
      [1, -1].forEach((e) => {
        const s = Math.sin(w + (e > 0 ? 0 : Math.PI)) * a.go;
        L.push([
          "henleg",
          chain(
            T(a.p[0], a.p[1], 0),
            RZ(a.h),
            SK(k),
            T(
              -0.01,
              e * 0.042,
              0.134 + 0.018 * Math.max(0, Math.cos(w + (e > 0 ? 0 : Math.PI))) * a.go,
            ),
            RY(-0.5 * s),
          ),
        ]);
      });
      return { L, blob: [a.p[0], a.p[1], 0.19 * k, 0.13 * k, a.h, 0.45] };
    };
  };
  const HENS = [
      hen(
        "W",
        [
          [4.36, 0.36],
          [4.22, 0.3],
          [4.42, 0.22],
          [4.48, 0.4],
        ],
        1,
      ),
      hen(
        "B",
        [
          [3.52, 1.42],
          [3.6, 1.7],
          [3.48, 1.95],
          [3.58, 1.6],
        ],
        2.2,
      ),
      hen(
        "B",
        [
          [4.4, 3.36],
          [4.33, 3.24],
          [4.44, 3.12],
        ],
        3.7,
      ),
    ],
    PEN = [
      hen(
        "W",
        [
          [1.86, 3.92],
          [2.02, 4.02],
          [1.88, 4.05],
        ],
        0.6,
      ),
      hen(
        "B",
        [
          [2.14, 3.93],
          [2.18, 3.99],
          [2.06, 3.9],
        ],
        4.1,
      ),
    ];
  // ---- the dog: waits on the grass while the tractor passes, then runs over to the picker and back
  const D0 = [4.47, 1.96],
    REX = (() => {
      const go = 1.5 * k,
        l = [
          { stay: 1, until: 2.2, face: -2.2 },
          { go: [D0, [4.32, 1.75], [4.15, 1.15], [3.75, 0.72], [3.38, 0.66]], v: go },
          { stay: 3.2, face: 3.0 },
          {
            go: [
              [3.38, 0.66],
              [3.3, 0.4],
              [3.62, 0.36],
              [4.0, 0.62],
              [3.72, 0.98],
              [3.36, 0.92],
            ],
            v: go * 0.9,
          },
          { stay: 3.0, face: 2.9 },
          {
            go: [
              [3.36, 0.92],
              [3.78, 0.86],
              [4.12, 1.2],
              [4.3, 1.85],
              [4.24, 2.6],
              [4.0, 2.75],
              [3.92, 2.4],
              [4.2, 2.1],
              D0,
            ],
            v: go,
          },
          { stay: 1, until: ALL, face: -2.2 },
        ];
      return steps(l);
    })();
  const pet = (t) => {
    const a = REX.at(t),
      way = () => ({ p: a.p, h: a.h, look: a.h + P.wrap(REX.at(t + 0.35).h - a.h) * a.go });
    return dog(a.s, t, a.go * 0.95, way, k);
  };
  // ---- bees at the hives; the wind gauge
  const bees = (t) =>
    [0, 1, 2, 3, 4, 5].map((i) => {
      const y = i % 2 ? 1.7 : 1.99,
        p = (x) => {
          const a = (x / ALL) * TAU,
            n = 5 + i;
          return [
            4.7 - 0.1 * (1 - Math.cos(n * a + i)) - 0.03 * Math.sin(11 * a),
            y + 0.13 * Math.sin((n - 2) * a + i * 2),
            0.16 + 0.12 * (1 + Math.sin((n + 1) * a + i)) + 0.012 * Math.sin(31 * a),
          ];
        },
        q = p(t),
        d = p(t + 0.2);
      return [
        "bee",
        chain(T(q[0], q[1], q[2]), RZ(Math.atan2(d[1] - q[1], d[0] - q[0])), SK(k * 0.95)),
      ];
    });
  const MAST = [3.42, 2.7],
    wind = (t) => [
      [
        "cups",
        chain(
          T(MAST[0] + 0.073, MAST[1], 0.815),
          RZ((t * TAU * Math.round(ALL * 0.8)) / ALL),
          SK(k),
        ),
      ],
      [
        "vane",
        chain(
          T(MAST[0] - 0.073, MAST[1], 0.815),
          RZ(-0.5 + 0.3 * Math.sin((t / ALL) * TAU * 3) + 0.12 * Math.sin((t / ALL) * TAU * 11)),
          SK(k * 0.9),
        ),
      ],
    ];
  function cast(t, push) {
    const A = tractor(t),
      B = people(t),
      C = weeder(t),
      D = pet(t),
      H = HENS.map((h) => h(t)),
      N = PEN.map((h) => h(t));
    return {
      L: A.L.concat(B.L, C.L, D.L, ...H.map((h) => h.L), ...N.map((h) => h.L), bees(t), wind(t)),
      blobs: [...A.blobs, ...B.blobs, ...C.blobs, D.blob, ...H.map((h) => h.blob)],
      move: null,
      all: ALL,
    };
  }
  const BED = [0, 1, 2, 3].map((i) => ["head", chain(T(HX[i], HY, 0.047), RZ(i * 1.3), SK(HS))]);
  P.define({
    name: "farm",
    dir: "farm/",
    k,
    lamp: [0.45, 2.2, 1.5],
    sun: [0.78, 0.14],
    wind: ["toms", "wheat"],
    eyes: [
      {
        n: "Barn camera",
        eye: [0.2, 3.3, 2.25],
        to: [2.9, 2.0, 0.32],
        fov: 1.14,
        asp: 1.5,
        under: [
          [170, 186, 190],
          [28, 34, 48],
        ],
      },
      {
        n: "Field camera",
        eye: [4.02, 3.72, 2.2],
        to: [1.45, 1.75, 0.15],
        fov: 1.16,
        asp: 1.5,
        under: [
          [170, 186, 190],
          [28, 34, 48],
        ],
      },
    ],
    sense: [
      { at: [3.235, 1.15, 0.137] },
      { at: [0.028, 1.06, 1.52], puck: Q },
      { at: [MAST[0], MAST[1], 0.8] },
    ],
    read: (t, e) => {
      const w = Math.sin(t * 0.7);
      return [
        (31.6 + 0.8 * e + 0.1 * Math.sin(t * 0.4)).toFixed(1) + "% moisture",
        (63.8 - 7.2 * e + 0.1 * w).toFixed(1) + " °F",
        (6.2 - 2.4 * e + 0.7 * Math.sin(t * 0.9) + 0.3 * Math.sin(t * 2.3)).toFixed(1) + " mph",
      ];
    },
    walk: {
      eye: path([
        [4.45, 0.45, 0.95],
        [3.3, 0.45, 0.95],
        [2.2, 0.45, 0.95],
        [1.05, 0.75, 0.95],
        [0.95, 1.9, 1.0],
        [1.3, 3.3, 1.05],
        [2.9, 3.35, 1.0],
        [3.9, 1.7, 0.95],
      ]),
      to: path([
        [4.5, 2.4, 0.3],
        [2.7, 2.2, 0.3],
        [0.3, 0.6, 0.5],
        [0.05, 2.0, 0.7],
        [0.1, 3.5, 0.6],
        [1.6, 4.3, 0.4],
        [4.4, 4.0, 0.9],
        [2.0, 2.0, 0.2],
      ]),
    },
    close: {
      x: [1.45, 3.35],
      z: [0.95, 0.1],
      y: 2.15,
      stand: 0.72,
      az: -0.32,
      el: 0.3,
      d: 3.5,
      to: [2.35, 2.0, 0.3],
      full: [2.4, 2.2, 0.3],
    },
    four: { az: 0.85, el: 0.42, d: 7, to: [2.5, 2.1, 0.62] },
    cast,
    walls: ["barn", "back", "leanto"],
    skin: [0.56, 0.44],
    sim: {
      flat: ["shell", "pane", "barn", "back", "grass"],
      fixed: [
        "shell",
        "pane",
        "barn",
        "back",
        "grass",
        "leanto",
        "silo",
        "feed",
        "lettuce",
        "carrots",
        "wheat",
        "toms",
        "mast",
        "coop",
        "run",
        "tank",
        "bin",
      ],
      group: {},
      basket: "basket",
      drop: 0.34,
      rest: 0.135,
      stand: 0.4,
      toySize: 1,
      toys: [
        ["pumpk", [2.05, 0.62, 0.031]],
        ["beet", [3.62, 0.92, 0.026]],
        ["pumpk", [4.18, 2.3, 0.031]],
      ],
      parcel: [3.98, 2.35, 0.115 * k * 1.5],
      goal: [0.76, 1.45, 0.115 * k * 1.5],
      stops: ["lettuce", "wheat", "toms", "carrots"],
      size: { clean: 2.1, tidy: 1.5, look: 1.5, carry: 1.5 },
      sweeper: "sweeper",
      box: "kcrate",
      start: {
        carry: [3.9, 0.4, 1.4],
        held: [3.5, 0.62, Math.PI],
        tidy: [0.84, 2.75, -1.4],
        look: [4.2, 0.5, 2.4],
        clean: [4.2, 0.45, Math.PI],
      },
      jobs: {
        clean: "Sweep the yard",
        tidy: "Pick up vegetables",
        look: "Check the crops",
        carry: "Carry a crate",
      },
      block: { part: "barrow", by: [1.35, -3.36], lift: 0.8 },
      idle: (t) => wind(t % ALL).concat(weeder(t % ALL).L, BED),
    },
    days: ["March", "July", "Today"],
  });
  P.farm = { ALL, TB, TC, PA, PB, atA, atB, crate, way, ROAD, REX };
})();
