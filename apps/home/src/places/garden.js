// The garden behind a house: what the page needs to know about it, and everything that moves there.
(function () {
  "use strict";
  const P = window.Place,
    { V, T, RZ, RX, RY, SK, chain, plan, person, robot, fitAll, dog, at, clamp, smooth } = P,
    k = 0.8,
    TAU = Math.PI * 2,
    Q = Math.PI / 2;
  const FLIP = new Float32Array([1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]),
    mix = (a, b, t) => a + (b - a) * t,
    ramp = (u, a, b) => smooth((u - a) / (b - a));
  const back = (m, p) => {
    const d = [p[0] - m[12], p[1] - m[13], p[2] - m[14]];
    return [0, 1, 2].map((c) => m[c * 4] * d[0] + m[c * 4 + 1] * d[1] + m[c * 4 + 2] * d[2]);
  }; // a point seen from a part
  // two links that put a hand at point p, seen from the shoulder; the elbow points down and back, and the arm turns outward as it comes up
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
      d = clamp(Math.hypot(r, z), 0.06, U + F - 0.002),
      t = Math.atan2(z, r),
      q = t - Math.acos(clamp((U * U + d * d - F * F) / (2 * U * d), -1, 1)),
      ex = U * Math.cos(q),
      ez = U * Math.sin(q),
      e = Math.atan2(d * Math.sin(t) - ez, d * Math.cos(t) - ex),
      R = chain(S, RZ(yaw), RX(a));
    return {
      up: chain(R, RY(-q)),
      fore: chain(R, T(ex, 0, ez), RY(-e)),
      hand: at(chain(R, T(ex, 0, ez), RY(-e)), [F + 0.012, 0, -0.004]),
    };
  };
  const big = (p, q) => [p[0] + (q[0] - p[0]) / k, p[1] + (q[1] - p[1]) / k, q[2] / k]; // a place in the garden, in the metres of somebody who stands at p

  // ---- the gardener: takes the can from the log, waters two beds, puts it back, picks an orange
  const LOG = [3.52, 3.88, 0.4],
    S0 = [3.3, 3.66],
    W1 = [3.17, 1.62],
    W2 = [3.15, 2.78],
    T1 = [3.16, 3.36],
    C1 = [2.93, 2.8],
    ORANGE = [2.8, 3.48, 1.22],
    CRATE = [2.52, 2.86, 0.17];
  const GRIP = [LOG[0], LOG[1], LOG[2] + 0.001 + 0.34 * k];
  const ANNA = plan(
      [
        { stay: 2, face: Q, tag: "take" },
        { go: [S0, [3.16, 3.2], W1], v: 0.86 },
        { stay: 5.4, face: 0, tag: "water" },
        { go: [W1, W2], v: 0.8 },
        { stay: 4.6, face: 0, tag: "water" },
        { go: [W2, [3.14, 3.25], S0], v: 0.8 },
        { stay: 2, face: Q, tag: "put" },
        { go: [S0, T1], v: 0.66 },
        { stay: 3, face: Math.PI, tag: "pick" },
        { go: [T1, [3.1, 3.05], C1], v: 0.66 },
        { stay: 2.6, face: Math.PI, tag: "drop" },
        { go: [C1, [3.1, 3.2], S0], v: 0.8 },
      ],
      k,
    ),
    ALL = ANNA.all,
    SEG = ANNA.seg;
  const LA = {
      a: [0.8, 0.42, 0.26],
      b: [0.95, 0.89, 0.78],
      c: [0.8, 0.92, 0.84],
      s: [0.86, 0.8, 0.76],
      h: [0.13, 0.09, 0.07],
    },
    LB = {
      a: [0.22, 0.4, 0.33],
      b: [0.25, 0.45, 0.37],
      c: [1.35, 1.12, 0.82],
      s: [1.28, 1.3, 1.32],
      h: [0.42, 0.26, 0.15],
    };
  function gardener(t) {
    const a = ANNA.at(t),
      o = a.o,
      u = a.u,
      n = SEG(t),
      tag = o.tag,
      near = a.near,
      L = [],
      wet = tag === "water" ? ramp(u, 0.5, 1.3) * (1 - ramp(u, o.dur - 1.2, o.dur - 0.4)) : 0;
    const R = person(a.p, a.h, a.s / k, a.go, t, {
        push: wet * 0.55 + (tag === "take" || tag === "put" ? 0.3 * near : 0),
        nod: near * ({ water: 0.3, take: 0.28, put: 0.28, pick: -0.22, drop: 0.34 }[tag] || 0),
        look: o.go
          ? 0
          : tag === "water"
            ? 0.16 * Math.sin(u * 1.1)
            : tag === "take" || tag === "put"
              ? -0.45 * near
              : 0.1 * Math.sin(t * 0.8),
      }),
      B = R.L[0][1],
      S = chain(B, T(0, -0.155, 0.405));
    const holds = (n === 0 && u > 0.95) || (n > 0 && n < 6) || (n === 6 && u < 1.05),
      free = [0.07 + 0.16 * a.go * Math.sin((a.s / k / 1.24) * TAU), -0.06, -0.545],
      hang = [0.06 + 0.02 * a.go * Math.sin((a.s / k / 1.24) * TAU), -0.15, -0.49],
      pour = [0.4, 0.1 + 0.07 * Math.sin((u - 0.5) * 1.5) * wet, -0.23],
      m3 = (x, y, w) => x.map((q, i) => mix(q, y[i], w));
    let hand = holds ? hang : free,
      fruit = null;
    const grip = back(S, big(a.p, GRIP)),
      hung = back(S, big(a.p, ORANGE)),
      above = back(S, [a.p[0] + (CRATE[0] - a.p[0]) / k, a.p[1] + (CRATE[1] - a.p[1]) / k, 0.98]);
    if (tag === "take")
      hand = u < 0.95 ? m3(free, grip, ramp(u, 0.15, 0.9)) : m3(grip, hang, ramp(u, 1, 1.8));
    else if (tag === "put")
      hand = u < 1.05 ? m3(hang, grip, ramp(u, 0.2, 1)) : m3(grip, free, ramp(u, 1.1, 1.85));
    else if (wet) hand = m3(hang, pour, wet);
    const carry = [0.26, -0.02, -0.36];
    if (tag === "pick")
      hand = u < 1.5 ? m3(free, hung, ramp(u, 0.3, 1.35)) : m3(hung, carry, ramp(u, 1.6, 2.6));
    else if (n === 9) hand = carry;
    else if (tag === "drop")
      hand = u < 1.2 ? m3(carry, above, ramp(u, 0.2, 0.95)) : m3(above, free, ramp(u, 1.3, 2.2));
    const r = reach(S, hand);
    R.L[12] = ["parm", r.up];
    R.L[13] = ["pfore", r.fore];
    const D = R.L.map((q) => [q[0], q[1], 0, LA]);
    D.push(["straw", R.L[3][1]]);
    const one = SK(1 / k),
      out = fitAll(D, a.p, k),
      H = r.hand,
      page = (q) => [a.p[0] + (q[0] - a.p[0]) * k, a.p[1] + (q[1] - a.p[1]) * k, q[2] * k];
    if (holds) {
      const M = chain(
        T(H[0], H[1], H[2]),
        RZ(a.h + (tag === "water" ? 0.2 * Math.sin((u - 0.5) * 1.5) * wet : 0)),
        RY(0.62 * wet + 0.03 * a.go * Math.sin(t * 5)),
      );
      out.push(...fitAll([["can", M]], a.p, k)); // water leaves the rose and falls to the soil
      if (wet > 0.9)
        for (let i = 0; i < 15; i++) {
          const g = (t * 2.6 + i / 15) % 1,
            q = page(at(M, [0.342, 0.022 * Math.sin(i * 2.4), -0.066 + 0.016 * Math.cos(i * 2.4)])),
            f = g * 0.3,
            v = 0.62 * k;
          const p = [
            q[0] + Math.cos(a.h) * v * f + Math.sin(i * 7.1) * 0.05 * f,
            q[1] + Math.sin(a.h) * v * f + Math.cos(i * 5.3) * 0.1 * f,
            q[2] - 4.9 * k * f * f,
          ];
          if (p[2] > 0.235) out.push(["drop", chain(T(p[0], p[1], p[2]), SK(k))]);
        }
    } else out.push(["can", chain(T(GRIP[0], GRIP[1], GRIP[2]), RZ(Q), SK(k))]);
    // one orange on the tree, in the hand, in the crate
    let f = null,
      sz = 1;
    if (n < 8 || (n === 8 && u < 1.42)) {
      f = ORANGE;
      if (n < 2) sz = ramp(t % ALL, 0.5, 6);
    } else if (n < 10 || (n === 10 && u < 1.06)) f = page(at(r.fore, [0.315, 0, -0.045]));
    else if (n === 10 && u < 1.9) {
      const g = u - 1.06,
        a0 = page(at(r.fore, [0.315, 0, -0.045])),
        m = clamp(g / 0.32, 0, 1);
      f = [
        mix(a0[0], CRATE[0], m),
        mix(a0[1], CRATE[1], m),
        Math.max(CRATE[2], a0[2] - 4.9 * k * g * g),
      ];
    }
    if (f && sz > 0.02)
      out.push(["orange", chain(T(f[0], f[1], f[2]), RZ(1.2), SK(k * sz * 0.93))]);
    return { L: out, blob: R.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)), a };
  }
  // ---- somebody with the wheelbarrow, in the view you can turn all the way round
  const BX = 1.02,
    G0 = 3.06 - 0.705 * k,
    A0 = [BX, G0 - 0.2],
    GO = 0.32,
    A1 = [BX, A0[1] + GO],
    F0 = [BX, 2.12];
  const BEN = plan(
    [
      { stay: 1.2, face: Q, grab: 1 },
      { go: [A0, A1], v: 0.34, face: Q, grab: 2 },
      { stay: 0.8, face: Q, grab: 1 },
      { go: [A1, F0], v: 0.5, back: 1, face: Q },
      { go: [F0, [1.42, 1.9], [1.35, 1.5], [0.72, 1.66]], v: 0.8 },
      { stay: 3, face: Math.PI },
      { go: [[0.72, 1.66], [1.3, 1.45], [1.42, 1.85], F0, A1], v: 0.8 },
      { stay: 1, face: Q, grab: 1 },
      { go: [A1, A0], v: 0.32, back: 1, face: Q, grab: 2 },
      { stay: 1, face: Q, grab: 1 },
      { go: [A0, F0], v: 0.5, back: 1, face: Q },
      { go: [F0, [1.45, 1.85], [1.5, 1.35]], v: 0.8 },
      { stay: 3.4, face: -2.4, nod: 0.25 },
      { go: [[1.5, 1.35], [1.45, 1.85], F0, A0], v: 0.8 },
    ],
    k,
  );
  function helper(t) {
    const x = (t / ALL) * BEN.all,
      a = BEN.at(x),
      o = a.o,
      n = BEN.seg(x),
      push = n === 1 || n === 8 ? a.p[1] - A0[1] : n > 1 && n < 8 ? GO : 0,
      prev =
        n === 0 || n === 7
          ? ramp(a.u, 0.1, 0.8)
          : n === 2 || n === 9
            ? 1 - ramp(a.u, 0.2, o.dur - 0.1)
            : o.grab
              ? 1
              : 0,
      lift = n === 1 || n === 8 ? 0.035 * a.near : 0,
      R = person(a.p, a.h, a.s / k, a.go, x, {
        push: prev * 0.9,
        back: o.back,
        nod: (o.nod || 0) * a.near + prev * 0.15,
        look: o.go ? 0 : 0.25 * Math.sin(x * 0.8) * a.near,
      });
    if (prev > 0)
      [1, -1].forEach((e) => {
        const S = chain(R.L[0][1], T(0, e * 0.155, 0.405)),
          g = back(S, big(a.p, [BX - e * 0.264 * k, G0 + push, 0.705 * k + lift])),
          f = [0.07, e * 0.054, -0.537],
          r = reach(
            S,
            f.map((q, i) => mix(q, g[i], prev)),
          );
        R.L[e > 0 ? 7 : 12] = ["parm", r.up];
        R.L[e > 0 ? 8 : 13] = ["pfore", e > 0 ? chain(r.fore, FLIP) : r.fore];
      });
    return {
      L: fitAll(
        R.L.map((q) => [q[0], q[1], 0, LB]),
        a.p,
        k,
      ),
      blob: R.blob.map((q, i) => (i === 2 || i === 3 ? q * k : q)),
      push: [0, push, lift],
    };
  }
  // ---- the dog: a round on the grass, a sniff, a run round the tree
  const REX = plan(
    [
      { stay: 1.6, face: -0.6 },
      {
        go: [
          [2.05, 1.42],
          [2.6, 1.36],
          [2.72, 1.9],
          [2.3, 2.3],
          [1.98, 1.95],
          [2.05, 1.42],
          [2.55, 1.34],
          [2.74, 1.8],
          [2.36, 2.36],
        ],
        v: 0.8,
      },
      { stay: 2.2, face: 1.0 },
      {
        go: [
          [2.36, 2.36],
          [2.0, 2.5],
          [1.66, 2.86],
          [1.66, 3.5],
          [1.86, 3.9],
          [2.35, 3.93],
          [2.72, 3.72],
          [2.62, 3.3],
          [2.0, 3.0],
          [1.95, 2.4],
          [2.3, 1.95],
        ],
        v: 0.8,
      },
      { stay: 1.6, face: -0.9 },
      {
        go: [
          [2.3, 1.95],
          [2.7, 1.75],
          [2.62, 1.36],
          [2.05, 1.42],
        ],
        v: 0.8,
      },
    ],
    k,
  );
  const pet = (t) => {
    const a = REX.at((t / ALL) * REX.all),
      way = () => ({
        p: a.p,
        h: a.h,
        look: a.h + P.wrap(REX.at((t / ALL) * REX.all + 0.35).h - a.h) * a.go,
      });
    return dog(a.s, t, a.go * 0.95, way, k);
  };
  // ---- the lawn robot: rows, wheels turn by the way they go
  const y0 = 0.4,
    y1 = 0.62,
    y2 = 0.84,
    y3 = 1.06,
    xa = 2.12,
    xb = 4.62,
    MOW = plan(
      [
        { stay: 1.4, face: Math.PI },
        {
          go: [
            [xb, y0],
            [xa, y0],
            [xa, y1],
            [xb, y1],
            [xb, y2],
            [xa, y2],
            [xa, y3],
            [xb, y3],
            [xb + 0.06, y2],
            [xb + 0.06, y1],
            [xb, y0],
          ],
          v: 0.42,
        },
      ],
      k,
    ),
    S = 0.82;
  const mower = (t) => {
    const a = MOW.at((t / ALL) * MOW.all),
      full = MOW.at(MOW.all - 0.001).s,
      turns = Math.round(full / (0.108 * S * k) / TAU) * TAU,
      w = (a.s / full) * turns,
      B = chain(T(a.p[0], a.p[1], 0), RZ(a.h), SK(k)),
      L = [["mowbody", B]];
    [1, -1].forEach((s) => {
      const m = chain(B, T(-0.15 * S, s * 0.215 * S, 0.118 * S));
      L.push(
        ["mowwheel", s > 0 ? chain(m, RY(w)) : chain(m, FLIP, RY(w))],
        ["mowcast", chain(B, T(0.24 * S, s * 0.135 * S, 0.036 * S), RY(w * 3))],
      );
    });
    return { L, blob: [a.p[0], a.p[1], 0.27 * k, 0.22 * k, a.h, 0.5] };
  };
  // ---- butterflies over the flowers, a robin between the shed, the pole and a bed
  const FLY = [
    ["flywing", [0.42, 3.05, 0.62], [0.2, 0.5, 0.16], [2, 3, 5], 0],
    ["flywing", [4.35, 1.62, 0.66], [0.42, 0.26, 0.14], [3, 2, 7], 2.1],
    ["flyblue", [2.75, 4.12, 1.0], [0.45, 0.12, 0.26], [2, 5, 3], 4.0],
  ];
  const flies = (t) => {
    const L = [];
    FLY.forEach(([w, c, r, n, f]) => {
      const p = (x) => {
          const a = (x / ALL) * TAU;
          return [
            c[0] + r[0] * Math.sin(n[0] * a + f) + 0.03 * Math.sin(11 * a + f),
            c[1] + r[1] * Math.sin(n[1] * a + f * 2),
            c[2] + r[2] * Math.sin(n[2] * a + f) + 0.022 * Math.sin(23 * a),
          ];
        },
        q = p(t),
        d = p(t + 0.45),
        e = p(t - 0.1),
        h = Math.atan2(d[1] - e[1], d[0] - e[0]),
        g = 0.5 + 0.5 * Math.sin(((17 * t) / ALL) * TAU + f),
        beat = Math.round(ALL * 6),
        z = 0.25 + (0.35 + 0.6 * g) * (1 + Math.sin(((beat * t) / ALL) * TAU)) * 0.75,
        M = chain(
          T(q[0], q[1], q[2] + 0.01 * Math.sin(((beat * t) / ALL) * TAU)),
          RZ(h),
          RY(-0.25),
          SK(k * 1.25),
        );
      L.push(["flybody", M], [w, chain(M, RX(z))], [w, chain(M, FLIP, RX(z))]);
    });
    return L;
  };
  const SIT = [
      [4.62, 4.14, 1.735, -2.2],
      [1.7, 2.42, 2.055, -0.9],
      [4.4, 1.345, 0.285, 2.4],
      [0.6, 4.5, 1.605, -1.0],
    ].map((p) => p),
    BT = [
      [0, 7],
      [1, 7],
      [2, 6],
      [1, 5],
    ];
  function robin(t) {
    const x = ((t % ALL) / ALL) * 4,
      i = Math.floor(x) % 4,
      u = ((x - i) * ALL) / 4,
      A = SIT[[0, 1, 2, 1][i]],
      N = SIT[[1, 2, 1, 0][i]],
      len = Math.hypot(N[0] - A[0], N[1] - A[1], N[2] - A[2]),
      fly = len / 1.9 + 0.35,
      stay = ALL / 4 - fly,
      F = 0.06 * k * 1.15;
    let p,
      h,
      flap = 0,
      tilt = 0,
      nod = 0,
      turn = 0;
    const face = Math.atan2(N[1] - A[1], N[0] - A[0]),
      pv = SIT[[1, 0, 1, 2][i]],
      came = Math.atan2(A[1] - pv[1], A[0] - pv[0]);
    if (u < stay) {
      const hop = Math.floor(u / 1.3),
        w = u / 1.3 - hop,
        j = ramp(w, 0, 0.22),
        tw = (n) =>
          n <= 0
            ? came
            : u + 1.6 > stay && n * 1.3 + 0.3 > stay - 1.6
              ? face
              : came + Math.sin(n * 2.7 + i) * 1.1;
      h = tw(hop - 1) + P.wrap(tw(hop) - tw(hop - 1)) * j;
      if (stay - u < 1.2) h = h + P.wrap(face - h) * ramp(u, stay - 1.2, stay - 0.7);
      p = [
        A[0],
        A[1],
        A[2] + F + 0.03 * Math.sin(Math.PI * clamp(w / 0.22, 0, 1)) * (hop > 0 ? 1 : 0),
      ];
      nod = hop % 3 === 1 ? 0.7 * Math.sin(Math.PI * clamp((w - 0.35) / 0.3, 0, 1)) : 0;
      turn = 0.5 * Math.sin(Math.floor(u * 1.7) * 2.1) * ramp((u * 1.7) % 1, 0, 0.2);
      tilt = -0.12;
      if (hop <= 0) flap = 1 - ramp(u, 0, 0.25);
    } else {
      const w = smooth((u - stay) / fly),
        b = V.mix(A, N, w);
      p = [b[0], b[1], b[2] + F + Math.sin(Math.PI * w) * 0.3];
      h = face;
      flap = Math.min(1, (u - stay) / 0.12);
      tilt = mix(-0.12, -0.35 * Math.cos(Math.PI * w), ramp(w, 0, 0.15) * (1 - ramp(w, 0.75, 1)));
    }
    const M = chain(T(p[0], p[1], p[2]), RZ(h), RY(tilt), SK(k * 1.15)),
      beat = 1.0 * Math.sin(t * TAU * 9),
      a = mix(-1.42, 0.15 + beat, clamp(flap, 0, 1)),
      wing = (m) =>
        chain(
          m,
          T(0.01, mix(0.031, 0.022, clamp(flap, 0, 1)), 0.016),
          RX(a),
          flap < 0.5 ? RZ(1.4 * (1 - flap * 2)) : RZ(0),
        );
    return [
      ["birdbody", M],
      ["birdhead", chain(M, T(0.044, 0, 0.022), RZ(turn), RY(nod - tilt * 0.8))],
      ["birdwing", wing(M)],
      ["birdwing", wing(chain(M, FLIP))],
    ];
  }
  const wind = (t) => [
    ["cups", chain(T(4.06, 4.14, 2.175), RZ((t * TAU * Math.round(ALL * 0.9)) / ALL), SK(k))],
    [
      "vane",
      chain(
        T(4.14, 4.14, 2.035),
        RZ(2.6 + 0.3 * Math.sin((t / ALL) * TAU * 3) + 0.12 * Math.sin((t / ALL) * TAU * 11)),
        SK(k),
      ),
    ],
  ];
  function cast(t, push) {
    const A = gardener(t),
      D = pet(t),
      M = mower(t),
      H = push ? helper(t) : null;
    return {
      move: { barrow: H ? H.push : [0, 0, 0] },
      L: A.L.concat(D.L, M.L, H ? H.L : [], flies(t), robin(t), wind(t)),
      blobs: [A.blob, D.blob, M.blob].concat(H ? [H.blob] : []),
      all: ALL,
    };
  }
  P.define({
    name: "garden",
    dir: "garden/",
    k,
    lamp: [1.25, 2.0, 1.75],
    sun: [0.78, 0.14],
    wind: ["cypress", "crown", "climbtop", "plantsA", "plantsB", "border1", "border2"],
    eyes: [
      {
        n: "House camera",
        eye: [0.14, 3.8, 2.3],
        to: [2.7, 1.8, 0.1],
        fov: 1.16,
        asp: 1.5,
        under: [
          [158, 178, 164],
          [26, 34, 46],
        ],
      },
      {
        n: "Shed camera",
        eye: [4.86, 3.6, 1.5],
        to: [1.75, 1.5, 0.15],
        fov: 1.25,
        asp: 1.5,
        under: [
          [164, 182, 170],
          [28, 34, 46],
        ],
      },
    ],
    sense: [{ at: [4.1, 3.712, 1.235], puck: 0 }, { at: [4.06, 4.14, 2.18] }],
    read: (t, e) => {
      const w = Math.sin(t * 0.7);
      return [
        (61.4 - 6.8 * e + 0.1 * w).toFixed(1) + " °F",
        (4.2 - 1.6 * e + 0.5 * Math.sin(t * 0.9) + 0.2 * Math.sin(t * 2.3)).toFixed(1) + " mph",
      ];
    },
    walk: {
      eye: P.path([
        [4.5, 0.5, 1.2],
        [3.2, 0.62, 1.25],
        [2.2, 0.85, 1.2],
        [2.2, 1.7, 1.15],
        [2.15, 2.55, 1.2],
        [3.0, 2.35, 1.2],
        [3.1, 1.5, 1.2],
        [2.6, 0.7, 1.2],
      ]),
      to: P.path([
        [4.2, 3.4, 0.8],
        [2.6, 4.0, 1.0],
        [0.3, 0.9, 0.9],
        [0.1, 2.6, 1.3],
        [0.9, 4.4, 1.3],
        [3.4, 4.5, 0.9],
        [4.4, 2.2, 0.3],
        [1.2, 2.2, 0.1],
      ]),
    },
    close: {
      x: [2.45, 4.55],
      z: [1.75, 0.35],
      y: 4.1,
      stand: 2.6,
      az: -0.3,
      el: 0.2,
      d: 3.6,
      to: [3.3, 3.95, 0.85],
      full: [3.4, 4, 0.9],
    },
    four: { az: 0.85, el: 0.4, d: 7, to: [2.5, 2.1, 0.72] },
    cast,
    walls: ["house", "fence", "hose"],
    skin: [0.3, 0.12],
    sim: {
      flat: [
        "shell",
        "pane",
        "house",
        "fence",
        "hose",
        "grass",
        "climber",
        "climbtop",
        "crown",
        "bulbs",
        "stakes",
        "tabletop",
        "plantsA",
        "plantsB",
      ],
      fixed: [
        "shell",
        "pane",
        "house",
        "fence",
        "hose",
        "grass",
        "climber",
        "climbtop",
        "trunk",
        "crown",
        "cypress",
        "border1",
        "border2",
        "pole",
        "bulbs",
        "stakes",
        "shed",
      ],
      group: { gtable: ["tabletop"], bedA: ["plantsA"], bedB: ["plantsB"], trunk: ["crown"] },
      basket: "crate",
      drop: 0.44,
      rest: 0.19,
      stand: 0.54,
      toySize: 1.15,
      toys: [
        ["orange", [2.35, 2.05, 0.04]],
        ["orange", [3.05, 0.75, 0.04]],
        ["orange", [1.62, 2.86, 0.04]],
      ],
      parcel: [1.45, 2.62, 0.115 * k],
      goal: [4.05, 0.98, 0.115 * k],
      stops: ["bedA", "trunk", "border1", "bedB"],
      size: null,
      sweeper: "mower",
      box: "soil",
      start: {
        carry: [4.7, 0.55, 2.4],
        held: [1.9, 2.1, -0.5],
        tidy: [4.75, 0.5, 2.6],
        look: [4.7, 0.4, 2.0],
        clean: [4.7, 0.42, Math.PI],
      },
      jobs: {
        clean: "Mow the lawn",
        tidy: "Pick up oranges",
        look: "Check the plants",
        carry: "Carry soil",
      },
      block: { part: "barrow", by: [2.0, -1.5], lift: 0.8 },
      idle: (t) =>
        wind(t % ALL).concat([["can", chain(T(GRIP[0], GRIP[1], GRIP[2]), RZ(Q), SK(k))]]),
    },
    days: ["March", "July", "Today"],
  });
})();
