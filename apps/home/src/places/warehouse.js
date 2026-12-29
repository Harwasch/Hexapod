// The warehouse: a truck that fetches and stores pallets, a packing line, a cart that drives by itself.
// Everything here is written in real metres and shrunk by k where it is drawn.
(function () {
  "use strict";
  const P = window.Place,
    { V, T, RZ, RX, RY, chain, plan, actor, fitAll, SK, path, clamp, smooth, wrap } = P,
    k = 0.42,
    TAU = Math.PI * 2,
    H = Math.PI / 2;
  const w2 = (a) => a.map((q) => [q[0] * k, q[1] * k]),
    lerp = (a, b, t) => a + (b - a) * t;

  // ---- the truck. A pose is [x, y, heading in degrees] of the middle of its front axle; it turns with its back wheels
  const S1 = [5.85, 9.18, 90],
    S1g = [5.85, 7.93, 90],
    S2 = [1.81, 7.68, 180],
    S2g = [3.2, 7.68, 180],
    F1 = [4.4, 3.62, 270],
    F2 = [5.9, 3.62, 270],
    g = (f) => [f[0], 4.85, 270],
    REACH = 1.02,
    UP = 0.12,
    CARRY = 0.16,
    PZ = 0.0455;
  const curve = (a, b, back, f) => {
    // from pose to pose, forwards or backwards
    const s = back ? -1 : 1,
      d = Math.hypot(b[0] - a[0], b[1] - a[1]) * (f || 0.42) * s,
      r = Math.PI / 180,
      p = [
        a,
        [a[0] + Math.cos(a[2] * r) * d, a[1] + Math.sin(a[2] * r) * d],
        [b[0] - Math.cos(b[2] * r) * d, b[1] - Math.sin(b[2] * r) * d],
        b,
      ],
      N = 80,
      o = [];
    let l = 0;
    for (let i = 0; i <= N; i++) {
      const t = i / N,
        u = 1 - t,
        q = [0, 1].map(
          (c) =>
            u * u * u * p[0][c] +
            3 * u * u * t * p[1][c] +
            3 * u * t * t * p[2][c] +
            t * t * t * p[3][c],
        ),
        v = [0, 1].map(
          (c) =>
            3 * u * u * (p[1][c] - p[0][c]) +
            6 * u * t * (p[2][c] - p[1][c]) +
            3 * t * t * (p[3][c] - p[2][c]),
        );
      if (i) l += Math.hypot(q[0] - o[i - 1].x, q[1] - o[i - 1].y);
      o.push({ x: q[0], y: q[1], h: Math.atan2(v[1] * s, v[0] * s), l });
    }
    for (let i = 1; i <= N; i++) o[i].h = o[i - 1].h + wrap(o[i].h - o[i - 1].h);
    o.forEach((q, i) => {
      const m = o[Math.max(0, i - 2)],
        n = o[Math.min(N, i + 2)];
      q.c = ((n.h - m.h) / (n.l - m.l || 1)) * s;
    });
    return o;
  };
  const runs = [];
  let clock = 0,
    roll = 0;
  const add = (o) => {
      o.t0 = clock;
      clock += o.dur;
      o.t1 = clock;
      o.s0 = roll;
      roll += o.len ? o.len * (o.back ? -1 : 1) : 0;
      runs.push(o);
    },
    here = () => runs[runs.length - 1];
  // move: v top speed; z: where the forks go meanwhile, over the stretch of the move from..to
  const move = (a, b, o) => {
    const c = curve(a, b, o.back, o.f),
      len = c[c.length - 1].l,
      v = o.v || 2.8,
      A = o.a || 2.1,
      r = Math.min(v / A, Math.sqrt(len / A)),
      top = A * r,
      dur = 2 * r + Math.max(0, len - top * r) / top;
    add({
      c,
      len,
      back: o.back,
      r,
      top,
      A,
      dur,
      z0: here() ? here().z1 : 0,
      z1: o.z == null ? (here() ? here().z1 : 0) : o.z,
      zf: o.zf || [0, 1],
      a,
      b,
    });
  };
  const lift = (z, dur, o) => {
    const l = here();
    add({ at: l ? l.b || l.at : F1, z0: l ? l.z1 : 0, z1: z, zf: [0, 1], dur, ...o });
  };
  const L1 = 0,
    L2 = 3.05,
    load = { A: [], B: [] },
    take = (n, z) => {
      lift(z + PZ + UP, 0.75, {});
      load[n].push({ t: here().t0 + (PZ / (PZ + UP)) * 0.5 * here().dur, on: 1 });
    },
    put = (n, z, at) => {
      lift(z, 0.75, {});
      load[n].push({ t: here().t1 - (PZ / (PZ + UP)) * 0.5 * here().dur, on: 0, at, z });
    };
  // A up, B down, A down, B up: every pallet is always on the forks, on the floor or in the rack
  const W1 = [7.95, 6.85, 158],
    W2 = [7.9, 6.8, 172],
    K2 = [7.45, 7.5, 184],
    K1 = [5.0, 8.15, 214];
  lift(0, 0.25, {});
  take("A", 0);
  move(F1, W1, { back: 1, z: CARRY });
  move(W1, S1g, { z: L2 + PZ + UP, zf: [0.35, 1], v: 2 });
  lift(L2 + PZ + UP, 0.7, {});
  move(S1g, S1, { v: 1, a: 1.2 });
  put("A", L2, S1);
  move(S1, S1g, { back: 1, v: 1.3 });
  move(S1g, W2, { back: 1, z: 0, zf: [0, 1], v: 2.2 });
  move(W2, S2g, { z: L1, zf: [0.4, 1], v: 2.4 });
  move(S2g, S2, { v: 1.1, a: 1.2 });
  take("B", L1);
  move(S2, S2g, { back: 1, v: 1.2 });
  move(S2g, K2, { back: 1, z: CARRY, zf: [0, 0.8] });
  move(K2, g(F2), {});
  move(g(F2), F2, { v: 1.1 });
  put("B", 0, F2);
  move(F2, g(F2), { back: 1, v: 1.6 });
  move(g(F2), W1, { back: 1 });
  move(W1, S1g, { z: L2, zf: [0.25, 1], v: 2 });
  lift(L2, 0.5, {});
  move(S1g, S1, { v: 1, a: 1.2 });
  take("A", L2);
  move(S1, S1g, { back: 1, v: 1.2 });
  move(S1g, W2, { back: 1, z: CARRY, zf: [0, 1], v: 2 });
  move(W2, g(F1), {});
  move(g(F1), F1, { v: 1.1 });
  put("A", 0, F1);
  move(F1, [5.1, 7.3, 266], { back: 1 });
  move([5.1, 7.3, 266], g(F2), {});
  move(g(F2), F2, { v: 1.3 });
  take("B", 0);
  move(F2, [7.7, 7.25, 178], { back: 1, z: CARRY });
  move([7.7, 7.25, 178], S2g, { z: L1 + CARRY, zf: [0.3, 1] });
  move(S2g, S2, { v: 1, a: 1.2 });
  put("B", L1, S2);
  move(S2, S2g, { back: 1, v: 1.4 });
  move(S2g, K1, { back: 1, z: 0, zf: [0, 1] });
  move(K1, g(F1), {});
  move(g(F1), F1, { v: 1.3 });
  const ALL = clock,
    turns = (Math.round(roll / 0.25 / (TAU / 5)) * (TAU / 5)) / (roll / 0.25 || 1);
  const at = (t) => {
    t = ((t % ALL) + ALL) % ALL;
    const o = runs.find((q) => t < q.t1) || runs[runs.length - 1],
      u = t - o.t0;
    let x,
      y,
      h,
      c = 0,
      d = 0,
      sp = 0;
    if (o.c) {
      const T_ = o.dur;
      d =
        u < o.r
          ? 0.5 * o.A * u * u
          : u > T_ - o.r
            ? o.len - 0.5 * o.A * (T_ - u) ** 2
            : 0.5 * o.A * o.r * o.r + o.top * (u - o.r);
      sp = Math.min(u, T_ - u, o.r) * o.A * (o.back ? -1 : 1);
      d = clamp(d, 0, o.len);
      let i = 0,
        j = o.c.length - 1;
      while (j - i > 1) {
        const m = (i + j) >> 1;
        if (o.c[m].l <= d) i = m;
        else j = m;
      }
      const a = o.c[i],
        b = o.c[j],
        f = (d - a.l) / (b.l - a.l || 1);
      x = lerp(a.x, b.x, f);
      y = lerp(a.y, b.y, f);
      h = lerp(a.h, b.h, f);
      c = lerp(a.c, b.c, f);
    } else [x, y, h] = [o.at[0], o.at[1], (o.at[2] * Math.PI) / 180];
    const zt = o.len ? d / o.len : u / o.dur,
      z = lerp(o.z0, o.z1, smooth((zt - o.zf[0]) / (o.zf[1] - o.zf[0])));
    return { x, y, h, c, z, sp, s: o.s0 + d * (o.back ? -1 : 1), o };
  };
  const steer = (t) => {
    let s = 0;
    for (let i = -4; i <= 4; i++) s += Math.atan(at(t + i * 0.09).c * 1.15);
    return s / 9;
  };
  const facing = (t) => {
    let s = 0;
    for (let i = -3; i <= 3; i++) s += at(t + 0.35 + i * 0.12).o.back ? 1 : 0;
    return smooth(s / 7);
  };
  // two bones from p to q in space, bending towards b. Limbs lie along their own x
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
  const HAT = chain(T(-0.012, 0, -0.018), SK(1.1)),
    pt = (m, p) => P.at(m, p),
    DRIVER = {
      a: [0.13, 0.16, 0.2],
      b: [0.17, 0.2, 0.25],
      c: [0.5, 0.52, 0.6],
      s: [0.72, 0.62, 0.56],
      h: [0.08, 0.06, 0.05],
      t: [0.98, 0.97, 0.94],
    };
  function truck(t) {
    const q = at(t),
      st = steer(t),
      back = facing(t),
      M = chain(T(q.x * k, q.y * k, 0), RZ(q.h), SK(k)),
      L = [],
      s = (q.s / 0.25) * turns,
      sway = clamp(q.sp * q.sp * q.c * 0.012, -0.03, 0.03);
    L.push(
      ["ftruck", M],
      ["fmast", M],
      ["finner", chain(M, T(0, 0, q.z / 2))],
      ["fcarr", chain(M, T(0, 0, q.z))],
      ["flamp", chain(M, T(-0.86, 0.3, 2.13), RZ(((t * TAU) / ALL) * Math.round(ALL * 1.1)))],
    );
    [1, -1].forEach((e) => {
      L.push(
        ["fwheel", chain(M, T(0, e * 0.43, 0.25), RY(s))],
        ["frear", chain(M, T(-1.15, e * 0.4, 0.2), RZ(-st), RY(s * 1.25))],
      );
    });
    const Wh = chain(M, T(0.03, 0, 1.15), RY(-0.52), RZ(st * 3.2)),
      I = chain(T(0.03, 0, 1.15), RY(-0.52), RZ(st * 3.2));
    L.push(["fsteer", Wh]);
    // the driver, seated: looks where the truck goes
    const tw = back * 0.42,
      B = chain(T(-0.5, 0, 1.055), RZ(-tw), RX(sway * 2), RY(-0.1 + 0.1 * back)),
      D = (n, m) => L.push([n, chain(M, m), 0, DRIVER]);
    D("ptorso", B);
    D("pneck", B);
    D("vestO", B);
    D("phips", chain(T(-0.5, 0, 1.05), RY(-0.12)));
    const hd = chain(
      B,
      T(0.012, 0, 0.565),
      RZ(
        -back * 1.15 +
          (1 - back) * clamp(-st * 0.5, -0.5, 0.5) +
          0.08 * Math.sin(((t * TAU) / ALL) * 7),
      ),
      RY(q.z > 1.3 && !back ? -0.32 * smooth((q.z - 1.3) / 1.2) : 0.1 * (1 - back)),
    );
    D("phead", hd);
    D("phard", chain(hd, HAT));
    [1, -1].forEach((e) => {
      const sh = pt(B, [0.0, e * 0.155, 0.405]),
        hand = e > 0 ? pt(I, [0.1, 0.1, 0.055]) : [-0.24, -0.33, 1.14],
        a = limb(sh, hand, 0.275, 0.29, [-0.35, e * 0.5, -0.75]);
      D("parm", a[0]);
      D(
        "pfore",
        e > 0
          ? chain(a[1], new Float32Array([1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]))
          : a[1],
      );
      const hp = [-0.48, e * 0.1, 1.02],
        ft = [e > 0 ? -0.03 : 0.0, e * 0.13, 0.68],
        b = limb(hp, ft, 0.42, 0.4, [0.7, e * 0.12, 0.7]);
      D("pthigh", b[0]);
      D("pshin", b[1]);
      D("pshoe", chain(T(...b[2]), RY(-0.1)));
    });
    const c = Math.cos(q.h),
      n = Math.sin(q.h);
    return {
      L,
      q,
      M,
      blob: [(q.x - 0.42 * c) * k, (q.y - 0.42 * n) * k, 1.2 * k, 0.62 * k, q.h, 0.6],
    };
  }
  const START = { A: { at: F1, z: 0 }, B: { at: S2, z: L1 } };
  function pallet(n, t, q) {
    // where a load is: on the forks or where it was put down
    t = ((t % ALL) + ALL) % ALL;
    let e = null;
    load[n].forEach((x) => {
      if (x.t <= t) e = x;
    });
    if (e && e.on) {
      const z = q.z - PZ;
      return {
        m: chain(T(q.x * k, q.y * k, 0), RZ(q.h), SK(k), T(REACH, 0, z)),
        z,
        x: q.x + Math.cos(q.h) * REACH,
        y: q.y + Math.sin(q.h) * REACH,
        h: q.h,
      };
    }
    if (!e) e = START[n];
    const h = (e.at[2] * Math.PI) / 180,
      x = e.at[0] + Math.cos(h) * REACH,
      y = e.at[1] + Math.sin(h) * REACH;
    return { m: chain(T(x * k, y * k, 0), RZ(h), SK(k), T(0, 0, e.z)), z: e.z, x, y, h };
  }

  // ---- the packing line, three times in every round of the truck
  const HALF = ALL / 3,
    stretch = (list, i, total) => {
      const a = plan(list, k).all;
      list[i].stay += total - a;
      return plan(list, k);
    },
    near = (p, n) => (p.seg ? null : null);
  const start = (steps, id) => {
    let t = 0;
    const q = plan(steps, k);
    for (let i = 0; i < steps.length; i++) {
      const o = q.at(t + 1e-4).o;
      if (steps[i].id === id) return [t, t + o.dur];
      t += o.dur;
    }
    return [0, 0];
  };
  const B0 = [7.36, 4.29],
    B1 = [7.71, 4.29],
    A0 = [8.62, 1.4],
    A1 = [8.18, 1.4],
    HM = [
      { stay: 0.9, face: 0, id: "raise" },
      { go: w2([B0, B1]), v: 0.5 * k, face: 0, id: "in" },
      { stay: 0.5, face: 0, id: "grab" },
      { go: w2([B1, B0]), v: 0.6 * k, back: 1, face: 0 },
      {
        go: w2([B0, [7.5, 3.4], [8.0, 2.6], [8.45, 1.95], A0]),
        v: 1.05 * k,
        face: -Math.PI,
        id: "bring",
      },
      { stay: 0.5, face: -Math.PI, id: "wait" },
      { go: w2([A0, A1]), v: 0.5 * k, face: -Math.PI },
      { stay: 0.6, face: -Math.PI, id: "drop" },
      { go: w2([A1, A0]), v: 0.6 * k, back: 1, face: -Math.PI, id: "out" },
      { stay: 0.8, face: -Math.PI, id: "down" },
      { go: w2([A0, [8.4, 2.05], [7.95, 2.7], [7.35, 3.5], B0]), v: 1.0 * k, face: 0, id: "home" },
      { stay: 1, face: 0, id: "rest" },
    ];
  // the cart leaves right after the drop and is back before the next one
  const HP = stretch(HM, 11, HALF),
    at_ = (id, e) => start(HM, id)[e || 0],
    CP = [
      [7.55, 1.4],
      [6.3, 1.15],
      [3.3, 1.13],
      [2.3, 1.75],
      [2.15, 2.9],
      [1.8, 3.72],
      [1.08, 3.95],
    ],
    CM = [
      { stay: 1, face: 0, id: "load" },
      { go: w2(CP), v: 1.45 * k, back: 1, face: null, id: "go" },
      { stay: 3.2, face: 0, id: "charge" },
      { go: w2(CP.slice().reverse()), v: 1.45 * k },
      { stay: 0.6, face: 0, id: "wait" },
    ];
  CM.forEach((o) => {
    if (o.face === null) delete o.face;
  });
  const cartAt0 = at_("down", 0) + 0.9; // second in the robot's round at which the cart sets off
  const CPL = (() => {
      CM[0].stay = 1;
      const q = plan(CM, k).all,
        rest = HALF - q;
      CM[0].stay += Math.max(0, rest * 0.6);
      CM[2].stay += Math.min(rest, rest * 0.4);
      return plan(CM, k);
    })(),
    cartTime = (u) => u - cartAt0 + start(CM, "go")[0];
  const door = (u) => {
    const a = at_("wait", 0) - 0.9,
      b = at_("down", 0) - 0.1;
    return smooth((u - a) / 0.8) * (1 - smooth((u - b) / 0.8));
  }; // 1 is open
  function line(t) {
    const L = [],
      blobs = [],
      u0 = ((t % HALF) + HALF) % HALF,
      a = HP.at(u0),
      id = a.o.id,
      hold =
        id === "raise"
          ? smooth(a.u / a.o.dur)
          : id === "down"
            ? 1 - smooth(a.u / a.o.dur)
            : ["home", "rest"].includes(id)
              ? 0
              : 1,
      m = { p: a.p, h: a.h, s: a.s / k, sp: a.go, v: 1 },
      r = P.human(m, t, 0, hold, 0),
      R = fitAll(r.L, a.p, k);
    L.push(...R);
    blobs.push(r.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)));
    const c = CPL.at(cartTime(u0)),
      C = chain(T(c.p[0], c.p[1], 0), RZ(c.h), SK(k)),
      open = door(u0);
    L.push(["cart", C], ["cartdoor", chain(C, T(0, 0, 1.005 - 0.4 * open))]);
    blobs.push([c.p[0], c.p[1], 0.56 * k, 0.42 * k, c.h, 0.55]);
    // two parcels are under way at any time: one rolls out while the other rides in the cart
    const grab = at_("grab", 1) - 0.15,
      drop = at_("drop", 0) + 0.35,
      shut = at_("down", 0) + 0.9,
      out = grab - HALF * 0.62;
    [0, 1].forEach((j) => {
      const u = u0 - j * HALF;
      let M; // the box taken in this round comes out of the machine at `out`, maybe in the round before
      const rolls = (v) => {
        const p = v - out,
          x = lerp(10.45, 9.35, smooth(p / 2.4)),
          x2 = lerp(9.35, 8.1, smooth((p - 8.6) / 2.6));
        return chain(SK(k), T(p < 8 ? x : x2, 4.29, 0.971));
      };
      const v = j ? u0 - HALF : u0;
      const w = j ? u0 : null; // j 0: the box of this round; j 1: the box of the next round, already on its way
      if (!j) {
        if (v < grab) M = v < out ? null : rolls(v);
        else if (v < drop) M = P.fit(r.box, a.p, k);
        else if (v < shut) M = chain(SK(k), T(7.79, 1.4, 0.968), RZ(Math.PI));
      } else if (v >= out) M = rolls(v);
      L.push(["box1", M || chain(T(10.6 * k, 4.3 * k, 1.2 * k), SK(1e-4))]);
    });
    return { L, blobs, u0 };
  }

  // ---- people
  const PACK = {
      a: [0.16, 0.2, 0.26],
      b: [0.2, 0.24, 0.3],
      c: [0.75, 0.72, 0.66],
      s: [1.22, 1.16, 1.1],
      h: [0.42, 0.2, 0.1],
    },
    SCAN = {
      a: [0.2, 0.32, 0.5],
      b: [0.24, 0.37, 0.56],
      c: [0.62, 0.66, 0.8],
      s: [1.02, 0.98, 0.92],
      h: [0.12, 0.09, 0.08],
      t: [0.2, 0.44, 0.82],
    };
  const pk = (x) => [x * k, 3.63 * k],
    step = (a, b) => ({ go: [pk(a), pk(b)], v: 0.75 * k, face: H }),
    outAt = at_("grab", 1) - 0.15 - HALF * 0.62,
    PM = [
      { stay: 1, face: H, nod: 0.16, id: "wait" },
      { stay: 5.4, face: H, push: 0.8, nod: 0.3, id: "work" },
      step(9.35, 8.72),
      { stay: 2.2, face: H, nod: 0.3, push: 0.7 },
      step(8.72, 9.62),
      { stay: 3, face: H, up: 0.55, look: 0.0 },
      step(9.62, 9.35),
    ],
    PP = stretch(PM, 0, HALF),
    pOff = outAt + 2.1 - start(PM, "work")[0];
  const y0 = 9.1,
    SM = [
      { stay: 3.4, face: H, up: 1 },
      {
        go: w2([
          [9.65, y0],
          [10.25, 9.0],
          [10.85, y0],
        ]),
        v: 0.8 * k,
        face: H,
      },
      { stay: 3.4, face: H, up: 1 },
      {
        go: w2([
          [10.85, y0],
          [10.85, 8.4],
          [10.7, 6.5],
        ]),
        v: 1.05 * k,
      },
      { stay: 3.5, face: -Math.PI - 0.5, nod: 0.3, id: "write" },
      {
        go: w2([
          [10.7, 6.5],
          [10.75, 7.6],
          [10.2, 8.7],
          [9.65, y0],
        ]),
        v: 1.05 * k,
        face: H,
      },
    ],
    SP = stretch(SM, 4, HALF);
  const wearing = (r, v, look) => {
    const q = r.L.find((x) => x[0] === "ptorso");
    r.L.push([v, q[1], 0, look]);
    return r;
  };
  function people(t) {
    const a = wearing(actor(PP, t - pOff, k, PACK), "vestY", PACK),
      b = wearing(actor(SP, t, k, SCAN, "phard"), "vestO", SCAN),
      hand = b.L.filter((x) => x[0] === "pfore")[1];
    const el = Math.max(0, Math.asin(clamp(hand[1][2] / k, -1, 1)));
    b.L.push(["scan", chain(hand[1], T(0.3, 0, 0), RY(el), T(-0.3, 0, 0)), 0, SCAN]);
    b.L.forEach((q) => {
      if (q[0] === "phard") q[1] = chain(q[1], HAT);
    });
    return { L: a.L.concat(b.L), blobs: [a.blob, b.blob] };
  }
  function cast(t) {
    const f = truck(t),
      A = pallet("A", t, f.q),
      B = pallet("B", t, f.q),
      l = line(t),
      p = people(t),
      bl = (q) => [
        q.x * k,
        q.y * k,
        0.62 * k,
        0.54 * k,
        q.h,
        0.55 * clamp(1 - q.z / 0.8, 0, 1) * smooth((q.x - 1.85) / 0.5),
      ],
      low = [A, B].filter((q) => q.z < 0.5 && q.x > 1.85);
    return {
      L: f.L.concat(
        [
          ["loadA", A.m],
          ["loadB", B.m],
        ],
        l.L,
        p.L,
      ),
      blobs: [f.blob, ...l.blobs, ...p.blobs, ...low.map(bl)],
      move: null,
      all: ALL,
    };
  }
  const K = (p) => p.map((x) => x * k);
  P.define({
    name: "warehouse",
    dir: "warehouse/",
    k,
    lamp: K([6.8, 4.8, 5.8]),
    sun: [0.78, 0.14],
    eyes: [
      {
        n: "Dock camera",
        eye: K([6.5, 9.4, 5.3]),
        to: K([2.7, 2.7, 0.2]),
        fov: 1.02,
        asp: 1.5,
        under: [
          [150, 146, 138],
          [40, 36, 34],
        ],
      },
      {
        n: "Aisle camera",
        eye: K([0.35, 5.3, 4.5]),
        to: K([7.6, 6.1, 0.6]),
        fov: 1.2,
        asp: 1.5,
        under: [
          [150, 146, 138],
          [40, 36, 34],
        ],
      },
    ],
    sense: [
      { at: K([6.6, 9.6, 1.95]), puck: 0 },
      { at: K([0.22, 3.58, 2.3]), puck: H },
      { at: K([0.42, 3.95, 1.17]) },
    ],
    read: (t, e) => {
      const w = Math.sin(t * 0.6);
      return [
        (64.2 - 2.4 * e + 0.1 * w).toFixed(1) + " °F",
        Math.round(48 + 3 * e + 0.6 * w) + "% humid",
        Math.round(82 + 6 * e + Math.min(5, t * 0.03)) + "% charged",
      ];
    },
    walk: {
      eye: path([
        [4.55, 0.38, 0.62],
        [3.3, 0.4, 0.62],
        [1.75, 0.55, 0.62],
        [1.55, 1.7, 0.62],
        [1.8, 2.8, 0.62],
        [2.9, 2.95, 0.62],
        [4.35, 3.1, 0.62],
        [2.75, 2.65, 0.62],
      ]),
      to: path([
        [4.3, 1.8, 0.45],
        [2.6, 3.6, 0.8],
        [0.1, 1.0, 0.7],
        [0.1, 2.3, 0.8],
        [0.6, 3.8, 1.1],
        [2.7, 4.3, 1.1],
        [4.2, 4.3, 0.8],
        [3.7, 1.9, 0.45],
      ]),
    },
    close: {
      x: [2.2, 4.6],
      z: [1.85, 0.3],
      y: 4.15,
      stand: 2.85,
      az: -0.32,
      el: 0.16,
      d: 3.6,
      to: [3.35, 4.05, 0.98],
      full: [3.4, 4.1, 1],
    },
    four: { az: 0.85, el: 0.42, d: 7, to: [2.45, 2.1, 0.72] },
    cast,
    skin: [0.32, 0.26],
    sim: {
      flat: ["shell", "pane", "load1", "load2"],
      fixed: ["shell", "pane", "rack1", "rack2", "load1", "load2"],
      group: { rack1: ["load1"], rack2: ["load2"] },
      basket: "order",
      drop: 0.36,
      rest: 0.215,
      stand: 0.36,
      toySize: 1,
      toys: [
        ["pack1", [2.0, 2.0, 0.029]],
        ["pack2", [3.9, 2.95, 0.017]],
        ["pack3", [1.75, 0.6, 0.032]],
      ],
      parcel: [2.75, 0.5, 0.115 * k * 1.3],
      goal: [3.0, 3.55, 0.115 * k * 1.3],
      stops: ["rack1", "bench", "charger", "pallets"],
      size: { clean: 2.2, tidy: 1.5, look: 1.5, carry: 1.3 },
      sweeper: "sweeper",
      box: "box1",
      start: {
        carry: [4.6, 0.3, 2.9],
        held: [2.42, 0.72, 1.4],
        tidy: [3.2, 0.3, 2.2],
        look: [4.5, 0.4, 2.6],
        clean: [4.6, 0.2, Math.PI],
      },
      jobs: {
        clean: "Sweep the aisles",
        tidy: "Pick an order",
        look: "Check the racks",
        carry: "Carry a box",
      },
      block: { part: "pallets", by: [2.3, -0.2], lift: 0.5 },
    },
    days: ["March", "July", "Today"],
  });
  P.warehouse = {
    runs,
    ALL,
    at,
    steer,
    load,
    HM,
    CM,
    start,
    plans: { HP, CPL, PP, SP },
    cartAt0,
    outAt,
  };
})();
