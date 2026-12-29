// The depot: an electric van leaves its charging bay and backs in again, somebody unplugs it and plugs it in, a van is loaded, another one is washed and checked.
// Everything here is written in real metres and shrunk by k where it is drawn.
(function () {
  "use strict";
  const P = window.Place,
    { V, T, RZ, RX, RY, chain, plan, fitAll, SK, path, clamp, smooth, wrap } = P,
    k = 0.34,
    TAU = Math.PI * 2,
    H = Math.PI / 2,
    ALL = 45;
  const w2 = (a) => a.map((q) => [q[0] * k, q[1] * k]),
    lerp = (a, b, t) => a + (b - a) * t,
    mix = V.mix,
    pt = (m, p) => P.at(m, p),
    RS = (x, y, z) => new Float32Array([x, 0, 0, 0, 0, y, 0, 0, 0, 0, z, 0, 0, 0, 0, 1]);

  // ---- the van's way: out of the bay to the left, then back to the waiting place. It comes home the same way, backwards.
  const BAY = [10.35, 11.5],
    RM = 4.1,
    WB = 3.5,
    R = 0.36;
  const WAY = (() => {
    const D = Math.PI / 180,
      S = [
        [1, 3.8, 0],
        [1, 0.8, -1],
        [1, 38 * D * RM - 0.8, -1],
        [1, 0.8, 0],
        [-1, 0.5, 1],
        [-1, 34 * D * RM - 0.5, 1],
        [-1, 0.5, 0],
        [-1, 0.12, 0],
      ],
      o = [{ x: BAY[0], y: BAY[1], h: -H, c: 0, l: 0, s: 0 }];
    let x = BAY[0],
      y = BAY[1],
      h = -H,
      c = 0,
      l = 0,
      s = 0,
      turn = 0;
    S.forEach(([g, len, c1], q) => {
      const n = Math.round(len / 0.04),
        c0 = c;
      for (let i = 0; i < n; i++) {
        c = c0 + ((c1 - c0) * (i + 1)) / n;
        const e = c / RM,
          d = (g * len) / n;
        h += (e * d) / 2;
        x += Math.cos(h) * d;
        y += Math.sin(h) * d;
        h += (e * d) / 2;
        l += Math.abs(d);
        s += d;
        o.push({ x, y, h, c: e, l, s });
      }
      if (q === 3) turn = l;
    });
    return { o, turn, len: l };
  })();
  const on = (l) => {
    const o = WAY.o;
    let i = 0,
      j = o.length - 1;
    while (j - i > 1) {
      const m = (i + j) >> 1;
      if (o[m].l <= l) i = m;
      else j = m;
    }
    const a = o[i],
      b = o[j],
      f = clamp((l - a.l) / (b.l - a.l || 1), 0, 1);
    return {
      x: lerp(a.x, b.x, f),
      y: lerp(a.y, b.y, f),
      h: lerp(a.h, b.h, f),
      c: lerp(a.c, b.c, f),
      s: lerp(a.s, b.s, f),
    };
  };
  // drives from a to b (metres along the way) with a soft start and stop; returns when it is there
  const RUN = [];
  const drive = (t0, a, b, v, acc) => {
    const d = Math.abs(b - a),
      r = Math.min(v / acc, Math.sqrt(d / acc)),
      top = acc * r,
      dur = 2 * r + (d - top * r) / top;
    RUN.push({ t0, t1: t0 + dur, a, b, r, top, acc, d });
    return t0 + dur;
  };
  const OUT = 9.0;
  let q0 = drive(OUT, 0, WAY.turn, 2.1, 1.1);
  q0 = drive(q0 + 0.55, WAY.turn, WAY.len, 1.3, 0.9);
  q0 = drive(q0 + 3.0, WAY.len, WAY.turn, 1.4, 1);
  const HOME = drive(q0 + 0.55, WAY.turn, 0, 1.65, 0.85);
  const along = (t) => {
    let l = 0,
      sp = 0;
    RUN.forEach((o) => {
      if (t < o.t0) return;
      const u = Math.min(t, o.t1) - o.t0,
        T_ = o.t1 - o.t0,
        d =
          u < o.r
            ? 0.5 * o.acc * u * u
            : u > T_ - o.r
              ? o.d - 0.5 * o.acc * (T_ - u) ** 2
              : 0.5 * o.acc * o.r * o.r + o.top * (u - o.r);
      l = o.a + Math.sign(o.b - o.a) * d;
      sp = Math.max(0, Math.min(u, T_ - u, o.r)) * o.acc * (t < o.t1 ? 1 : 0);
    });
    return { l, sp };
  };
  const van = (t) => {
    t = ((t % ALL) + ALL) % ALL;
    const a = along(t),
      p = on(a.l);
    p.sp = a.sp;
    p.back = RUN.some((o, i) => (i === 1 || i === 3) && t > o.t0 - 0.9 && t < o.t1 - 0.5) ? 1 : 0;
    return p;
  };
  const even = (f, t, w) => {
    let s = 0;
    for (let i = -4; i <= 4; i++) s += f(t + i * w);
    return s / 9;
  };
  const steer = (t) => even((u) => Math.atan(van(u).c * WB), t, 0.07),
    facing = (t) => even((u) => van(u).back, t, 0.09);

  // ---- bodies: two bones from p to q, bending towards b. Limbs lie along their own x
  const aim = (p, q, up) => {
    const x = V.norm(V.sub(q, p)),
      y = V.norm(V.cross(up, x)),
      z = V.cross(x, y);
    return new Float32Array([...x, 0, ...y, 0, ...z, 0, ...p, 1]);
  };
  const limb = (p, q, a, b, bend) => {
    let d = V.sub(q, p),
      l = V.len(d);
    const m = a + b - 0.004;
    if (l > m) {
      d = V.mul(d, m / l);
      q = V.add(p, d);
      l = m;
    }
    const e = V.norm(d),
      n = V.norm(V.sub(bend, V.mul(e, V.dot(bend, e)))),
      x = (a * a + l * l - b * b) / (2 * l),
      h = Math.sqrt(Math.max(0, a * a - x * x)),
      j = V.add(p, V.add(V.mul(e, x), V.mul(n, h)));
    return [aim(p, j, [0.01, 0.02, 1]), aim(j, q, [0.01, 0.02, 1]), q];
  };
  const FLIP = RS(1, -1, 1),
    HAT = chain(T(-0.02, 0, -0.022), SK(1.2));
  // somebody following a plan whose hands go where they are told. hands: [left, right], each null or { at: [x, y, z] in metres in the yard, w: how much }
  const body = (pl, t, look, hat, vest, o) => {
    const a = pl.at(t),
      s = a.o;
    o = o || {};
    const r = P.person(a.p, a.h, a.s / k, a.go, t, {
        back: s.back,
        nod: (s.nod || 0) * a.near + (o.nod || 0),
        look: s.look != null ? s.look * a.near : s.go ? 0 : 0.22 * Math.sin(t * 0.8) * a.near,
      }),
      L = r.L.map((q) => [q[0], q[1], 0, look]),
      B = L[0][1],
      c = Math.cos(a.h),
      n = Math.sin(a.h),
      px = a.p[0],
      py = a.p[1];
    const loc = (p) => [px + p[0] - px / k, py + p[1] - py / k, p[2]]; // yard metres to the metres of this body
    (o.hands || []).forEach((q, i) => {
      if (!q || q.w < 0.002) return;
      const e = i ? -1 : 1,
        j = i ? 12 : 7,
        now = pt(L[j + 1][1], [0.29, 0, 0]),
        sh = pt(B, [0, e * 0.155, 0.405]),
        to = mix(now, loc(q.at), q.w),
        A = limb(sh, to, 0.275, 0.29, [-0.35 * c - e * 0.35 * n, -0.35 * n + e * 0.35 * c, -0.75]);
      L[j][1] = A[0];
      L[j + 1][1] = e > 0 ? chain(A[1], FLIP) : A[1];
    });
    if (vest) L.push([vest, B, 0, look]);
    if (hat) L.push([hat, chain(L[3][1], hat === "phard" ? HAT : T(0, 0, 0)), 0, look]);
    return {
      L: fitAll(L, a.p, k),
      blob: r.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)),
      a,
      me: [px / k, py / k],
      h: a.h,
    };
  };
  const own = (b, p) => {
    const c = Math.cos(b.h),
      n = Math.sin(b.h);
    return [b.me[0] + p[0] * c - p[1] * n, b.me[1] + p[0] * n + p[1] * c, p[2]];
  }; // a spot in front of somebody, in the yard
  // a plan whose steps start at given seconds: the step before each mark is stretched
  const timed = (S, total) => {
    S = S.map((q) => Object.assign({}, q));
    const len = (n) => {
      let t = 0;
      for (let i = 0; i < n; i++)
        t += S[i].stay != null ? S[i].stay : plan([S[i], { stay: 1, face: 0 }], k).all - 1;
      return t;
    };
    S.forEach((q, i) => {
      if (q.at != null) {
        let j = i - 1;
        while (S[j].stay == null) j--;
        S[j].stay += q.at - len(i);
        if (S[j].stay < 0.2) throw new Error("no time before step " + i + ": " + S[j].stay);
      }
    });
    let j = S.length - 1;
    while (S[j].stay == null) j--;
    S[j].stay += total - len(S.length);
    S.start = (id) => len(S.findIndex((q) => q.id === id));
    return S;
  };

  // ---- whoever looks after the plugs
  const WAIT = [12.8, 7.75],
    NOSE = [10.98, 6.47],
    PS = [12.04, 8.3],
    v = 1.05 * k,
    wp = [
      [12.55, 7.0],
      [11.9, 6.5],
    ],
    pw = [
      [11.45, 6.6],
      [11.98, 7.35],
    ];
  const PLUGS = timed(
      [
        { stay: 0.4, face: -2.4 },
        { go: w2([WAIT, ...wp, NOSE]), v },
        { stay: 1.5, face: H, nod: 0.2, id: "off" },
        { go: w2([NOSE, ...pw, PS]), v },
        { stay: 1.35, face: H, nod: 0.15, id: "hang" },
        { go: w2([PS, [12.35, 7.85], WAIT]), v },
        { stay: 9, face: -2.35, id: "watch" },
        { go: w2([WAIT, [12.4, 7.8], PS]), v, at: HOME - 1.2 },
        { stay: 1.35, face: H, nod: 0.15, id: "take" },
        { go: w2([PS, ...pw.slice().reverse(), NOSE]), v },
        { stay: 1.9, face: H, nod: 0.2, id: "on" },
        { go: w2([NOSE, ...wp.slice().reverse(), WAIT]), v },
        { stay: 0.6, face: -2.4 },
      ],
      ALL,
    ),
    PP = plan(PLUGS, k),
    at = PLUGS.start;
  const PORT = { p: [BAY[0] + 0.45, BAY[1] - 4.44, 0.785], h: H, e: 0.05 },
    HOLD = { p: [11.98, 8.985, 0.83], h: H, e: -0.2 },
    M1 = at("off") + 0.55,
    M2 = at("hang") + 0.1,
    M3 = at("take") + 0.55,
    M4 = at("on") + 0.1,
    OFF = 0.75; // when it leaves or reaches a place
  const dirOf = (q) => [
      Math.cos(q.h) * Math.cos(q.e),
      Math.sin(q.h) * Math.cos(q.e),
      Math.sin(q.e),
    ],
    grip = (q) => V.add(q.p, V.add(V.mul(dirOf(q), -0.27), [0, 0, -0.03])),
    LIGHT = M4 + OFF + 0.9;
  const POST = [12.1, 8.95, 0.62],
    PLUGGER = {
      a: [0.12, 0.2, 0.42],
      b: [0.16, 0.26, 0.5],
      c: [0.5, 0.55, 0.72],
      s: [0.86, 0.76, 0.7],
      h: [0.1, 0.07, 0.06],
      t: [0.98, 0.97, 0.94],
    };
  function plugging(t) {
    const pose = (b) => ({ p: own(b, [0.62, -0.13, 1.0]), h: b.h, e: -0.12 }),
      blend = (a, b, u) => {
        u = smooth(u);
        return {
          p: V.add(mix(a.p, b.p, u), [0, 0, 0.06 * Math.sin(Math.PI * u)]),
          h: a.h + wrap(b.h - a.h) * u,
          e: lerp(a.e, b.e, u),
        };
      };
    const b0 = body(PP, t, PLUGGER),
      C = pose(b0);
    const q =
      t < M1
        ? PORT
        : t < M1 + OFF
          ? blend(PORT, C, (t - M1) / OFF)
          : t < M2
            ? C
            : t < M2 + OFF
              ? blend(C, HOLD, (t - M2) / OFF)
              : t < M3
                ? HOLD
                : t < M3 + OFF
                  ? blend(HOLD, C, (t - M3) / OFF)
                  : t < M4
                    ? C
                    : t < M4 + OFF
                      ? blend(C, PORT, (t - M4) / OFF)
                      : PORT;
    const w = Math.max(
        smooth((t - M1 + 0.6) / 0.5) * (1 - smooth((t - M2 - OFF - 0.05) / 0.45)),
        smooth((t - M3 + 0.6) / 0.5) * (1 - smooth((t - M4 - OFF - 0.05) / 0.5)),
      ),
      b = body(PP, t, PLUGGER, "phard", "vestY", { hands: [null, { at: grip(q), w }] });
    const tail = V.add(q.p, V.add(V.mul(dirOf(q), -0.29), [0, 0, -0.13])),
      L = b.L;
    L.push(["plug", chain(SK(k), T(...q.p), RZ(q.h), RY(-q.e))]);
    cable(POST, tail, L);
    return { L, blob: b.blob, on: t < M1 || t > LIGHT };
  }
  // a cable of fixed length: falls, lies on the ground, rises. The slack goes out sideways
  const N = 26,
    LEN = 4.3;
  function cable(A, B, L) {
    const f = (t) => (t < 1 ? (1 - t) ** 2 : 0),
      r = 0.03,
      d = V.sub(B, A),
      near = 1 - smooth((Math.hypot(d[0], d[1]) - 0.3) / 1.6),
      way = V.norm([lerp(0.55, 1, near), lerp(-0.3, -0.42, near), 0]),
      across = [-way[1], way[0], 0];
    const make = (s) => {
        const o = [];
        for (let i = 0; i <= N; i++) {
          const u = i / N,
            e = u * u * (3 - 2 * u),
            q = Math.sin(Math.PI * u) ** 1.3 * s,
            c = Math.sin(TAU * u) * s * 0.3 * near;
          o.push([
            A[0] + d[0] * e + way[0] * q + across[0] * c,
            A[1] + d[1] * e + way[1] * q + across[1] * c,
            r + (A[2] - r) * f(u / 0.34) + (B[2] - r) * f((1 - u) / 0.34),
          ]);
        }
        return o;
      },
      long = (o) => {
        let s = 0;
        for (let i = 0; i < N; i++) s += V.len(V.sub(o[i + 1], o[i]));
        return s;
      };
    let a = 0,
      b = 2.4;
    for (let i = 0; i < 12; i++) {
      const m = (a + b) / 2;
      if (long(make(m)) < LEN) a = m;
      else b = m;
    }
    const o = make(a);
    for (let i = 0; i < N; i++)
      L.push([
        "link",
        chain(SK(k), aim(o[i], o[i + 1], [0.02, 0.03, 1]), RS(V.len(V.sub(o[i + 1], o[i])), 1, 1)),
      ]);
  }

  // ---- the van with its driver
  const DRIVER = {
    a: [0.16, 0.22, 0.3],
    b: [0.2, 0.27, 0.36],
    c: [0.45, 0.47, 0.56],
    s: [1.16, 1.1, 1.04],
    h: [0.36, 0.2, 0.1],
    t: [1, 1, 1],
  };
  function drivenVan(t, lit) {
    const q = van(t),
      st = steer(t),
      back = facing(t),
      M = chain(T(q.x * k, q.y * k, 0), RZ(q.h), SK(k)),
      L = [["evan", M]],
      roll = q.s / R,
      busy = smooth((t - OUT + 1.2) / 0.8) * (1 - smooth((t - HOME - 0.4) / 0.8));
    [
      [WB, 1],
      [WB, -1],
      [0, 1],
      [0, -1],
    ].forEach(([x, e]) =>
      L.push([
        "ewheel",
        chain(
          M,
          T(x, e * 0.86, R),
          RZ((x ? st * (1 + st * e * 0.12) : 0) + (e < 0 ? Math.PI : 0)),
          RY(roll * e),
        ),
      ]),
    );
    if (lit > 0.02) L.push(["eled", M]);
    else if (t > M4 + OFF && Math.floor(t * 3) % 2) L.push(["eledb", M]);
    if (busy > 0.5) L.push(["ebeam", M]);
    const Wh = chain(T(3.32, 0.42, 1.3), RY(-0.95), RZ(st * 2.6)),
      B = chain(T(2.6, 0.42, 0.96), RZ(-back * 0.3), RY(-0.08)),
      D = (n, m) => L.push([n, chain(M, m), 0, DRIVER]);
    L.push(["esteer", chain(M, Wh)]);
    D("ptorso", B);
    D("pneck", B);
    D("phips", chain(T(2.6, 0.42, 0.955), RY(-0.12)));
    const look =
      clamp(st * 0.7, -0.5, 0.5) * (1 - back) -
      back * 1.05 +
      0.3 * Math.sin(((t * TAU) / ALL) * 6) * (1 - busy);
    D("phead", chain(B, T(0.012, 0, 0.565), RZ(look), RY(0.08)));
    [1, -1].forEach((e) => {
      const a = limb(pt(B, [0, e * 0.155, 0.405]), pt(Wh, [-0.03, e * 0.165, 0.03]), 0.275, 0.29, [
        -0.2,
        e * 0.6,
        -0.7,
      ]);
      D("parm", a[0]);
      D("pfore", e > 0 ? chain(a[1], FLIP) : a[1]);
      const b = limb([2.64, 0.42 + e * 0.1, 0.93], [3.28, 0.42 + e * 0.12, 0.7], 0.42, 0.4, [
        0.5,
        e * 0.1,
        0.8,
      ]);
      D("pthigh", b[0]);
      D("pshin", b[1]);
    });
    const c = Math.cos(q.h),
      n = Math.sin(q.h);
    return {
      L,
      blob: [(q.x + 1.65 * c) * k, (q.y + 1.65 * n) * k, 2.95 * k, 1.25 * k, q.h, 0.62],
      q,
    };
  }

  // ---- loading: boxes out of the cage, into the open van. Five boxes in one round
  const CG = [4.5, 5.4],
    VN = [4.85, 6.4],
    TURN = ALL / 5,
    LOADS = timed(
      [
        { stay: 1.5, face: Math.PI, nod: 0.22, id: "grab" },
        { go: w2([CG, [4.72, 5.75], VN]), v: 0.85 * k, face: H },
        { stay: 1.7, face: H, nod: 0.12, id: "put" },
        { go: w2([VN, [4.72, 5.95], CG]), v: 0.95 * k, face: Math.PI },
        { stay: 1, face: Math.PI, nod: 0.18 },
      ],
      TURN,
    ),
    LP = plan(LOADS, k),
    LOADER = {
      a: [0.2, 0.24, 0.3],
      b: [0.24, 0.29, 0.36],
      c: [0.42, 0.4, 0.38],
      s: [0.62, 0.52, 0.46],
      h: [0.06, 0.05, 0.05],
      t: [1, 1, 1],
    };
  function loading(t) {
    const u = ((t % TURN) + TURN) % TURN,
      b0 = body(LP, u, LOADER),
      C = own(b0, [0.4, 0, 1.06]),
      IN = [3.6, 5.24, 0.915],
      IN2 = [3.62, 5.38, 1.12],
      ON = [4.85, 7.44, 1.1],
      DOWN = [4.85, 8.25, 1.02],
      g0 = 0.25,
      g1 = LOADS.start("grab") + 1.15,
      p0 = LOADS.start("put") + 0.15,
      p1 = p0 + 0.8;
    let p = C,
      h = b0.h,
      s = 1;
    if (u < g0) {
      p = IN;
      h = 0;
      s = u / g0;
    } else if (u < g1) {
      const e = (u - g0) / (g1 - g0);
      p = e < 0.4 ? mix(IN, IN2, smooth(e / 0.4)) : mix(IN2, C, smooth((e - 0.4) / 0.6));
      h = lerp(0, b0.h - Math.PI, smooth(e));
    } else if (u < p0) h = b0.h;
    else if (u < p1) {
      p = V.add(mix(C, ON, smooth((u - p0) / 0.8)), [
        0,
        0,
        0.08 * Math.sin((Math.PI * (u - p0)) / 0.8),
      ]);
    } else if (u < p1 + 0.9) {
      const e = smooth((u - p1) / 0.9);
      p = mix(ON, DOWN, e);
      s = 1 - e;
    } else s = 0;
    const w = smooth((u + 0.1) / 0.4) * (1 - smooth((u - p1 - 0.15) / 0.5)),
      reach = u < p1 ? p : ON,
      c = Math.cos(b0.h),
      n = Math.sin(b0.h),
      hands = [1, -1].map((e) => ({
        at: [
          reach[0] - n * e * 0.15 - c * 0.05,
          reach[1] + c * e * 0.15 - n * 0.05,
          reach[2] - 0.04,
        ],
        w,
      })),
      b = body(LP, u, LOADER, "phard", "vestO", { hands });
    if (s > 0.01) b.L.push(["pbox", chain(SK(k), T(...p), RZ(h), SK(s))]);
    return b;
  }

  // ---- the check after the wash: once round the van with a tablet
  const y1 = 4.5,
    y0 = 0.92,
    CK = timed(
      [
        { stay: 4.2, face: -H, nod: 0.3 },
        {
          go: w2([
            [1.95, y1],
            [2.6, 4.38],
            [3.3, 3.75],
            [3.5, 2.7],
          ]),
          v: 0.8 * k,
        },
        { stay: 5, face: Math.PI, nod: 0.26 },
        {
          go: w2([
            [3.5, 2.7],
            [3.35, 1.75],
            [2.75, 1.1],
            [1.95, y0],
          ]),
          v: 0.8 * k,
        },
        { stay: 5, face: H, nod: 0.3 },
        {
          go: w2([
            [1.95, y0],
            [2.75, 1.1],
            [3.4, 1.85],
            [3.5, 2.85],
            [3.25, 3.85],
            [2.6, 4.38],
            [1.95, y1],
          ]),
          v: 0.95 * k,
        },
      ],
      ALL,
    ),
    CP = plan(CK, k),
    CHECK = {
      a: [0.86, 0.88, 0.9],
      b: [0.93, 0.94, 0.95],
      c: [0.6, 0.66, 0.85],
      s: [1, 0.94, 0.88],
      h: [0.2, 0.1, 0.05],
      t: [1, 1, 1],
    };
  function checking(t) {
    const b0 = body(CP, t, CHECK),
      lift = b0.a.go ? 0 : 0.05 * b0.a.near,
      C = own(b0, [0.4, 0.02, 1.1 + lift]),
      l = own(b0, [0.36, 0.15, 1.07 + lift]),
      r = own(b0, [
        0.38 + 0.03 * Math.sin(t * 5) * b0.a.near,
        -0.06 + 0.05 * Math.sin(t * 2.3),
        1.13 + lift,
      ]),
      tap = b0.a.go ? 0 : b0.a.near * smooth(Math.sin(t * 0.9) * 2 + 1),
      rest = own(b0, [0.36, -0.13, 1.07 + lift]),
      b = body(CP, t, CHECK, null, "vestY", {
        hands: [
          { at: l, w: 1 },
          { at: mix(rest, r, tap), w: 1 },
        ],
      });
    b.L.push(["pad", chain(SK(k), T(...C), RZ(b0.h), RY(-0.62))]);
    return b;
  }

  const wash = (t) => {
    const a = ((t * TAU) / ALL) * 40;
    return [
      ["brushv", chain(SK(k), T(0.66, 1.2, 0), RZ(a), SK(1))],
      ["brushv", chain(SK(k), T(0.66, 4.2, 0), RZ(-a))],
      ["brushh", chain(SK(k), T(0.66, 1.71, 2.98), RX(-H), RZ(a))],
    ];
  };
  function cast(t) {
    t = ((t % ALL) + ALL) % ALL;
    const p = plugging(t),
      d = drivenVan(t, p.on ? 0.5 + 0.5 * Math.sin(((t * TAU) / ALL) * 36) + 0.06 : 0),
      l = loading(t),
      c = checking(t);
    return {
      L: d.L.concat(p.L, l.L, c.L, wash(t)),
      blobs: [d.blob, p.blob, l.blob, c.blob],
      move: null,
      all: ALL,
    };
  }
  const still = (() => {
    const L = [["plug", chain(SK(k), T(...HOLD.p), RZ(HOLD.h), RY(-HOLD.e))]];
    cable(POST, V.add(HOLD.p, V.add(V.mul(dirOf(HOLD), -0.29), [0, 0, -0.13])), L);
    return L;
  })();
  const K = (p) => p.map((x) => x * k),
    box = 0.115 * k * 1.5;
  P.define({
    name: "depot",
    dir: "depot/",
    k,
    lamp: K([7.6, 4.0, 7.2]),
    sun: [0.78, 0.14],
    eyes: [
      {
        n: "Gate camera",
        eye: K([1.35, 1.5, 4.15]),
        to: K([9.0, 7.0, 0.3]),
        fov: 1.2,
        asp: 1.5,
        under: [
          [142, 146, 152],
          [30, 36, 48],
        ],
      },
      {
        n: "Canopy camera",
        eye: K([11.35, 7.3, 4.05]),
        to: K([4.6, 2.0, 0.4]),
        fov: 1.24,
        asp: 1.5,
        under: [
          [142, 146, 152],
          [30, 36, 48],
        ],
      },
    ],
    sense: [
      { at: K([11.98, 9.0, 1.4]) },
      { at: K([7.6, 7.35, 1.05]) },
      { at: K([12.2, 12.55, 1.7]) },
    ],
    read: (t, e) => {
      const w = Math.sin(t * 0.6);
      return [
        (48.2 + 2.6 * e + 0.3 * w).toFixed(1) + " kW",
        Math.min(97, Math.round(64 + 9 * e + t * 0.05)) + "% battery",
        (88.4 - 7.2 * e + 0.2 * w).toFixed(1) + " °F",
      ];
    },
    walk: {
      eye: path([
        [4.45, 0.8, 0.56],
        [3.3, 0.6, 0.56],
        [2.0, 0.7, 0.56],
        [1.62, 1.35, 0.56],
        [2.75, 1.42, 0.56],
        [3.55, 1.5, 0.56],
        [4.3, 2.0, 0.56],
        [2.9, 0.95, 0.56],
      ]),
      to: path([
        [4.4, 2.6, 0.4],
        [2.6, 2.6, 0.5],
        [0.3, 0.9, 0.5],
        [0.2, 2.4, 0.7],
        [1.7, 2.9, 0.5],
        [2.7, 3.0, 0.5],
        [4.6, 3.6, 0.5],
        [2.4, 2.5, 0.5],
      ]),
    },
    close: {
      x: [1.3, 3.5],
      z: [1.5, 0.2],
      y: 2.55,
      stand: 1.4,
      az: -0.3,
      el: 0.2,
      d: 3.5,
      to: [2.35, 2.45, 0.55],
      full: [2.4, 2.5, 0.6],
    },
    four: { az: 0.85, el: 0.42, d: 7, to: [2.5, 2.05, 0.5] },
    cast,
    skin: [0.2, 0.1],
    sim: {
      flat: ["shell", "pane", "canopy"],
      fixed: [
        "shell",
        "pane",
        "canopy",
        "col1",
        "col2",
        "gantry",
        "washvan",
        "truck",
        "van2",
        "vdoor1",
        "vdoor2",
        "van3",
        "post1",
        "post2",
        "post3",
        "stop",
        "power",
        "kiosk",
        "barrier",
      ],
      group: {},
      basket: "crate",
      drop: 0.4,
      rest: 0.13,
      stand: 0.46,
      toySize: 1,
      toys: [
        ["tcone", K([4.6, 4.85, 0.13 * 1.6])],
        ["tcone", K([11.4, 4.7, 0.13 * 1.6])],
        ["tcone", K([7.4, 1.0, 0.13 * 1.6])],
      ],
      parcel: [1.98, 0.54, box],
      goal: [1.65, 2.02, box],
      stops: ["post3", "post2", "power", "post1"],
      size: { clean: 2.7, tidy: 1.75, look: 1.8, carry: 1.45 },
      sweeper: "sweeper",
      box: "box1",
      start: {
        carry: [4.2, 0.5, 2.9],
        held: [2.75, 1.0, 2.4],
        tidy: [4.45, 0.72, 3],
        look: [4.3, 0.9, 2.6],
        clean: [3.8, 0.2, Math.PI],
      },
      jobs: {
        clean: "Sweep the yard",
        tidy: "Pick up cones",
        look: "Check the chargers",
        carry: "Load a parcel",
      },
      block: { part: "tools", by: [0.62, 1.3], lift: 0.5 },
      idle: (t) => wash(t).concat(still),
    },
    days: ["March", "July", "Today"],
  });
  P.depot = { WAY, RUN, HOME, OUT, van, PLUGS, at, LIGHT };
})();
