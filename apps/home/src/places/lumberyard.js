// The lumberyard: a truck that stores and fetches long packs, a band saw that cuts slabs, two people, a flat robot with boards.
// Everything here is written in real metres and shrunk by k where it is drawn.
(function () {
  "use strict";
  const P = window.Place,
    { V, T, RZ, RX, RY, chain, plan, actor, fitAll, SK, path, clamp, smooth, wrap } = P,
    k = 0.38,
    TAU = Math.PI * 2,
    H = Math.PI / 2;
  const w2 = (a) => a.map((q) => [q[0] * k, q[1] * k]),
    lerp = (a, b, t) => a + (b - a) * t,
    ramp = (t, a, b) => smooth((t - a) / (b - a)),
    FLIP = new Float32Array([1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);

  // ---- the truck. A pose is [x, y, heading in degrees] of the middle of its front axle; it turns with its back wheels
  const REACH = 1.08,
    UP = 0.1,
    CARRY = 0.17,
    PZ = 0.034,
    LOW = 0.222,
    HIGH = 1.415,
    TOP = 0.772; // heights where a pack can stand: two in the rack, one on the stack
  const S = [4.95, 10.2 - REACH, 90],
    Sg = [4.95, 7.72, 90],
    R = [1.33 + REACH, 4.5, 180],
    Rg = [4.3, 4.5, 180],
    Rn = [3.72, 4.5, 180],
    WA = [6.1, 3.4, 143],
    WB = [6.0, 3.3, 140],
    HOLD = [4.95, 6.45, 90];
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
  // move: v top speed; z: where the forks go meanwhile, over the stretch zf of the move
  const move = (a, b, o) => {
    const c = curve(a, b, o.back, o.f),
      len = c[c.length - 1].l,
      v = o.v || 2.5,
      A = o.a || 1.7,
      r = Math.min(v / A, Math.sqrt(len / A)),
      top = A * r,
      dur = 2 * r + Math.max(0, len - top * r) / top,
      z0 = here() ? here().z1 : TOP;
    add({
      c,
      len,
      back: o.back,
      r,
      top,
      A,
      dur,
      z0,
      z1: o.z == null ? z0 : o.z,
      zf: o.zf || [0, 1],
      a,
      b,
    });
  };
  const lift = (z, dur, o) => {
    const l = here();
    add({ at: l ? l.b || l.at : S, z0: l ? l.z1 : TOP, z1: z, zf: [0, 1], dur, ...o });
  };
  const load = { A: [], B: [] },
    take = (n, z) => {
      lift(z + PZ + UP, 0.8, {});
      load[n].push({ t: here().t0 + (PZ / (PZ + UP)) * 0.5 * here().dur, on: 1 });
    },
    put = (n, z, at) => {
      lift(z, 0.8, {});
      load[n].push({ t: here().t1 - (PZ / (PZ + UP)) * 0.5 * here().dur, on: 0, at, z });
    };
  const slow = { v: 1, a: 1.1 },
    out = { back: 1, v: 1.3, a: 1.3 };
  const toRack = (n, z) => {
    take(n, TOP);
    move(S, Sg, { ...out });
    move(Sg, WA, { back: 1, z: CARRY, zf: [0, 0.8] });
    move(WA, Rg, { z: z + PZ + UP, zf: [0.35, 1], v: 2 });
    if (z > 1) lift(z + PZ + UP, 0.5, {});
    move(Rg, R, slow);
    put(n, z, R);
  };
  const toStack = (n, z) => {
    take(n, z);
    move(R, Rg, { ...out });
    move(Rg, WB, { back: 1, z: CARRY, zf: [0, 0.8] });
    move(WB, Sg, { z: TOP + PZ + UP, zf: [0.5, 1], v: 2.4 });
    move(Sg, S, slow);
    put(n, TOP, S);
  };
  const rest = (s) => {
    move(S, HOLD, { back: 1, z: 0.1, zf: [0.35, 1], v: 1.8 });
    lift(0.1, s, { idle: 1 });
    move(HOLD, Sg, { z: TOP, zf: [0, 0.9], v: 1.6 });
    move(Sg, S, slow);
  };
  // one pack goes in low, the one above it comes out; a pause; then the other way round
  lift(TOP, 0.3, {});
  toRack("A", LOW);
  move(R, Rn, { ...out });
  lift(HIGH, 0.9, {});
  move(Rn, R, slow);
  toStack("B", HIGH);
  rest(3.2);
  toRack("B", HIGH);
  move(R, Rn, { ...out });
  lift(LOW, 0.9, {});
  move(Rn, R, slow);
  toStack("A", LOW);
  rest(3.2);
  const ALL = clock,
    RF = 0.34,
    turns = (Math.round(roll / RF / (TAU / 5)) * (TAU / 5)) / (roll / RF || 1);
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
    for (let i = -4; i <= 4; i++) s += Math.atan(at(t + i * 0.09).c * 1.6);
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
  const HAT = chain(
      T(-0.02, 0, -0.024),
      new Float32Array([1.22, 0, 0, 0, 0, 1.13, 0, 0, 0, 0, 1.2, 0, 0, 0, 0, 1]),
    ),
    pt = (m, p) => P.at(m, p),
    DRIVER = {
      a: [0.2, 0.22, 0.2],
      b: [0.25, 0.27, 0.24],
      c: [0.42, 0.46, 0.5],
      s: [1.18, 1.1, 1.04],
      h: [0.3, 0.17, 0.1],
      t: [0.98, 0.97, 0.94],
    },
    DX = -0.12,
    DZ = 0.2;
  function truck(t) {
    const q = at(t),
      st = steer(t),
      back = facing(t),
      M = chain(T(q.x * k, q.y * k, 0), RZ(q.h), SK(k)),
      L = [],
      s = (q.s / RF) * turns,
      sway = clamp(q.sp * q.sp * q.c * 0.012, -0.03, 0.03);
    L.push(
      ["ltruck", M],
      ["lmast", M],
      ["linner", chain(M, T(0, 0, q.z / 2))],
      ["lcarr", chain(M, T(0, 0, q.z))],
      ["llamp", chain(M, T(-1.22, 0.32, 2.4), RZ(((t * TAU) / ALL) * Math.round(ALL * 1.1)))],
    );
    [1, -1].forEach((e) => {
      L.push(
        ["lwheel", chain(M, T(0, e * 0.56, RF), RY(s))],
        ["lrear", chain(M, T(-1.74, e * 0.52, 0.27), RZ(-st), RY((s * RF) / 0.27))],
      );
    });
    const SW = [T(0.03 + DX, 0, 1.15 + DZ), RY(-0.52), RZ(st * 3.2)],
      I = chain(...SW);
    L.push(["lsteer", chain(M, I)]);
    // the driver, seated: looks where the truck goes
    const B = chain(
        T(-0.5 + DX, 0, 1.055 + DZ),
        RZ(-back * 0.42),
        RX(sway * 2),
        RY(-0.1 + 0.1 * back),
      ),
      D = (n, m) => L.push([n, chain(M, m), 0, DRIVER]);
    D("ptorso", B);
    D("pneck", B);
    D("vestO", B);
    D("phips", chain(T(-0.5 + DX, 0, 1.05 + DZ), RY(-0.12)));
    const hd = chain(
      B,
      T(0.012, 0, 0.565),
      RZ(
        -back * 1.15 +
          (1 - back) * clamp(-st * 0.5, -0.5, 0.5) +
          0.08 * Math.sin(((t * TAU) / ALL) * 7),
      ),
      RY(q.z > 0.9 && !back ? -0.2 * smooth((q.z - 0.9) / 0.6) : 0.1 * (1 - back)),
    );
    D("phead", hd);
    D("phard", chain(hd, HAT));
    [1, -1].forEach((e) => {
      const sh = pt(B, [0.0, e * 0.155, 0.405]),
        hand = e > 0 ? pt(I, [0.1, 0.1, 0.055]) : [-0.24 + DX, -0.33, 1.14 + DZ],
        a = limb(sh, hand, 0.275, 0.29, [-0.35, e * 0.5, -0.75]);
      D("parm", a[0]);
      D("pfore", e > 0 ? chain(a[1], FLIP) : a[1]);
      const hp = [-0.48 + DX, e * 0.1, 1.02 + DZ],
        ft = [(e > 0 ? -0.03 : 0) + DX, e * 0.13, 0.68 + DZ],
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
      blob: [(q.x - 0.75 * c) * k, (q.y - 0.75 * n) * k, 1.62 * k, 0.74 * k, q.h, 0.6],
    };
  }
  const START = { A: { at: S, z: TOP }, B: { at: R, z: HIGH } };
  function pack(n, t, q) {
    // where a pack is: on the forks or where it was put down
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
    return { m: chain(T(x * k, y * k, 0), RZ(h), SK(k), T(0, 0, e.z)), z: e.z, x, y, h, still: 1 };
  }

  // ---- the saw, four slabs in every round of the truck. CY: seconds for one slab
  const CY = ALL / 4,
    stretch = (list, i, total) => {
      const a = plan(list, k).all;
      list[i].stay += total - a;
      return plan(list, k);
    },
    start = (steps, id) => {
      let t = 0;
      const q = plan(steps, k);
      for (let i = 0; i < steps.length; i++) {
        const o = q.at(t + 1e-4).o;
        if (steps[i].id === id) return [t, t + o.dur];
        t += o.dur;
      }
      return [0, 0];
    };
  const X = 9.15,
    CUT = 0.949,
    HY0 = 11.0,
    HY1 = 7.96,
    HBASE = 9.42,
    SLABY = 9.3,
    STOPY = 6.6,
    PIT = (0.936 - 0.42) / 7,
    OFF = 0.72,
    WX = 8.43;
  const c0 = 1.3,
    c1 = CY * 0.47,
    r1 = CY * 0.62,
    s1 = CY * 0.72; // the cut starts, ends; the head is back; the slab has come to rest
  const headY = (u) =>
    u < c0
      ? HY0
      : u < c1
        ? HY0 + (HY1 - HY0) * P.clamp((u - c0) / (c1 - c0), 0, 1)
        : u < r1
          ? lerp(HY1, HY0, ramp(u, c1 + 0.3, r1))
          : HY0;
  // the one who stacks: starts the saw at its box, waits at the table, lifts the slab, turns round, lays it on the stack that sinks
  const at0 = [8.34, 7.8],
    at1 = [WX, STOPY],
    WM = [
      { stay: 2, face: 2.46, up: 0.5, id: "press" },
      { go: w2([at0, [8.42, 7.2], at1]), v: 0.85 * k, face: 0, id: "walk" },
      { stay: 1, face: 0, nod: 0.1, look: 0.85, id: "wait" },
      { stay: 1.5, face: 0, push: 1, nod: 0.4, id: "grab" },
      { stay: 2.5, face: Math.PI, push: 1, hold: 1, nod: 0.3, id: "lay" },
      { go: w2([at1, [8.42, 7.2], at0]), v: 0.85 * k, id: "back" },
    ];
  WM[2].stay += CY - plan(WM, k).all;
  const WP = plan(WM, k),
    tg = start(WM, "grab"),
    tl = start(WM, "lay"),
    STACK = {
      a: [0.62, 0.2, 0.13],
      b: [0.72, 0.28, 0.18],
      c: [0.5, 0.56, 0.72],
      s: [0.74, 0.62, 0.55],
      h: [0.09, 0.07, 0.06],
    };
  const wearing = (r, v, look) => {
      const q = r.L.find((x) => x[0] === "ptorso");
      r.L.push([v, q[1], 0, look]);
      return r;
    },
    muffs = (r, look) => {
      r.L.push(["muffs", r.L.find((x) => x[0] === "phead")[1], 0, look]);
      return r;
    };
  const seed = (i) => {
    const x = Math.sin(i * 127.1 + 3.7) * 43758.5453;
    return x - Math.floor(x);
  };
  function saw(t) {
    const u = ((t % CY) + CY) % CY,
      y = headY(u),
      L = [],
      a = WP.at(u);
    let M;
    // the slab: on the log, over the rollers, in two hands, on the stack, and down with it
    const pick = tg[0] + 0.75,
      got = tg[1],
      laid = tl[0] + 1.75,
      sink = ramp(u, laid + 0.2, laid + 1.5),
      hold = 1.03;
    const o = a.o,
      arms = ramp(u, tg[0], tg[0] + 0.6) * (1 - ramp(u, laid + 0.05, laid + 0.6)),
      who = P.person(a.p, a.h, a.s / k, a.go, t, {
        push: arms,
        up: o.up ? a.near : 0,
        nod:
          (o.nod || 0) * a.near +
          0.25 * ramp(u, laid - 0.7, laid) * (1 - ramp(u, laid + 0.3, laid + 0.8)),
        look: o.look ? o.look * a.near : 0,
      });
    const w = muffs(
      wearing(
        {
          L: fitAll(
            who.L.map((q) => [q[0], q[1], 0, STACK]),
            a.p,
            k,
          ),
          blob: who.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)),
        },
        "vestY",
        STACK,
      ),
      STACK,
    );
    if (u < pick) M = chain(SK(k), T(X, lerp(SLABY, STOPY, ramp(u, r1 - 0.35, s1)), CUT));
    else if (u < laid) {
      const z =
          u < got
            ? lerp(CUT, hold, ramp(u, pick, got))
            : lerp(hold, 0.9597, ramp(u, laid - 0.55, laid)),
        dx = lerp(OFF, 0.71, ramp(u, got, laid));
      M = chain(T(a.p[0], a.p[1], 0), RZ(a.h), SK(k), T(dx, 0, z));
    } else M = chain(SK(k), T(WX - 0.71, STOPY, 0.9597 - PIT * sink), RZ(Math.PI));
    const up = 0.0535 * ramp(u, s1 + 0.2, s1 + 1.4);
    L.push(["slab", M], ["fresh", chain(SK(k), T(X, SLABY, 0.944 + up))]);
    // sawdust flies from the blade to the heap while it cuts
    for (let i = 0; i < 16; i++) {
      const f = u * 1.7 + i / 16,
        n = Math.floor(f),
        g = (f - n) / 1.7,
        b = u - g;
      if (b < c0 + 0.5 || b > c1 - 0.25) continue;
      const r = seed(i + n * 16),
        r2 = seed(i * 3 + n * 7 + 5),
        hy = headY(b) - 0.05;
      L.push([
        "chips",
        chain(
          SK(k),
          T(
            8.24 - (0.25 + 0.5 * r) * g,
            hy + (r2 - 0.5) * 0.5 * g,
            Math.max(0.05, 0.82 - 0.2 * g - 4.2 * g * g),
          ),
          RZ(r * 6),
          RX(g * 9),
          SK(0.75 + 0.6 * r2),
        ),
      ]);
    }
    return {
      L: L.concat(w.L),
      blobs: [w.blob],
      u,
      move: {
        sawhead: [
          0,
          (y - HBASE) * k + (u > c0 && u < c1 ? 0.0006 * Math.sin(t * 60) : 0),
          u > c1 && u < r1 ? 0.03 * k * ramp(u, c1, c1 + 0.3) * (1 - ramp(u, r1 - 0.3, r1)) : 0,
        ],
        log: [0, 0, up * k],
        slabs: [0, 0, -PIT * k * sink],
        slab1: [0, 0, -0.6],
      },
    };
  }

  // ---- the one who measures: marks a board at the bench, checks a sheet, measures the logs
  const MARK = {
      a: [0.17, 0.27, 0.44],
      b: [0.9, 0.87, 0.8],
      c: [0.8, 0.7, 0.52],
      s: [1.02, 0.95, 0.88],
      h: [0.13, 0.09, 0.07],
      t: [0.97, 0.8, 0.2],
    },
    b0 = [11.93, 7.1],
    b1 = [11.62, 5.42],
    b2 = [11.25, 7.72];
  const NM = [
      { stay: 6, face: 0, push: 0.85, nod: 0.42, id: "mark" },
      { go: w2([b0, [11.6, 6.3], b1]), v: 0.95 * k },
      { stay: 5, face: 0, push: 1, nod: 0.35, id: "sheet" },
      { go: w2([b1, [11.2, 6.3], b2]), v: 0.95 * k },
      { stay: 6, face: H + 0.12, push: 0.95, nod: 0.16, id: "logs" },
      { go: w2([b2, [11.5, 7.35], b0]), v: 0.8 * k },
    ],
    NP = stretch(NM, 0, ALL / 2);
  function mark(t) {
    const r = wearing(actor(NP, t, k, MARK, "phard"), "vestO", MARK),
      id = r.a.o.id,
      f = r.L.filter((x) => x[0] === "pfore"),
      hand = (i) => chain(f[i][1], T(0.335, 0, 0)),
      at_ = (i) => pt(hand(i), [0, 0, 0]),
      on = r.a.near;
    r.L.forEach((q) => {
      if (q[0] === "phard") q[1] = chain(q[1], HAT);
    });
    const up = (i, m) => {
      const p = at_(i);
      return chain(T(...p), RZ(r.a.h), SK(k), m || SK(1));
    };
    if (id === "mark") {
      r.L.push(["pencil", up(1, chain(T(0.02 * Math.sin(t * 5), 0.0, -0.03), RY(0.35)))]);
    } else r.L.push(["tape", up(1, T(0.0, 0, -0.045))]);
    if (id === "sheet") {
      const l = 0.5 * on;
      if (l > 0.02)
        r.L.push([
          "blade",
          up(
            1,
            chain(
              T(0.04, 0, -0.08),
              RY(0.05),
              new Float32Array([l, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]),
            ),
          ),
        ]);
    }
    if (id === "logs") {
      const l = 0.31 * on;
      if (l > 0.02)
        r.L.push([
          "blade",
          up(
            1,
            chain(
              T(0.0, 0.04, -0.02),
              RZ(H),
              RX(H),
              new Float32Array([l, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]),
            ),
          ),
        ]);
    }
    return { L: r.L, blobs: [r.blob] };
  }

  // ---- the flat robot: from the bench to the sheets and back, it drives both ways round
  const BP = w2([
      [10.72, 5.55],
      [10.74, 3.9],
      [10.45, 2.55],
      [9.5, 1.72],
      [8.3, 1.42],
      [6.4, 1.36],
      [4.72, 1.36],
    ]),
    BM = [
      { stay: 3, face: -H },
      { go: BP, v: 1.15 * k },
      { stay: 3, face: Math.PI },
      { go: BP.slice().reverse(), v: 1.15 * k, back: 1, face: -H },
    ],
    BR = (() => {
      delete BM[3].face;
      const r = ALL / 2 - plan(BM, k).all;
      BM[0].stay += r / 2;
      BM[2].stay += r / 2;
      return plan(BM, k);
    })();
  function bot(t) {
    const a = BR.at(t),
      M = chain(T(a.p[0], a.p[1], 0), RZ(a.h), SK(k)),
      L = [
        ["bot", M],
        ["boards", M],
      ],
      s = a.s / k / 0.105;
    [-0.46, 0.46].forEach((x) =>
      [-0.27, 0.27].forEach((y) => L.push(["botw", chain(M, T(x, y, 0.105), RY(s))])),
    );
    return { L, blobs: [[a.p[0], a.p[1], 1.0 * k, 0.46 * k, a.h, 0.5]] };
  }
  function cast(t) {
    const f = truck(t),
      A = pack("A", t, f.q),
      B = pack("B", t, f.q),
      s = saw(t),
      m = mark(t),
      b = bot(t);
    return {
      L: f.L.concat(
        [
          ["pack", A.m],
          ["pack2", B.m],
        ],
        s.L,
        m.L,
        b.L,
      ),
      blobs: [f.blob, ...s.blobs, ...m.blobs, ...b.blobs],
      move: s.move,
      all: ALL,
    };
  }
  const K = (p) => p.map((x) => x * k);
  P.define({
    name: "lumberyard",
    dir: "lumberyard/",
    k,
    lamp: K([6.4, 6.6, 4.7]),
    sun: [0.78, 0.14],
    eyes: [
      {
        n: "Yard camera",
        eye: K([3.5, 2.05, 4.55]),
        to: K([8.2, 6.2, 0.3]),
        fov: 1.2,
        asp: 1.5,
        under: [
          [158, 160, 150],
          [34, 34, 40],
        ],
      },
      {
        n: "Saw camera",
        eye: K([10.75, 11.85, 3.42]),
        to: K([5.6, 6.6, 0.3]),
        fov: 1.3,
        asp: 1.5,
        under: [
          [158, 160, 150],
          [34, 34, 40],
        ],
      },
    ],
    sense: [
      { at: K([5.6, 10.8, 1.1]) },
      { at: K([7.72, 8.31, 1.52]) },
      { at: K([12.0, 11.95, 1.7]), puck: 0 },
    ],
    read: (t, e) => {
      const w = Math.sin(t * 0.6);
      return [
        (11.8 + 0.3 * e + 0.05 * w).toFixed(1) + "% moisture",
        (31.6 + 0.5 * Math.sin(t * 1.3) + 0.2 * Math.sin(t * 3.1)).toFixed(1) + " m/s blade",
        (0.62 - 0.18 * e + 0.06 * Math.sin(t * 0.8)).toFixed(2) + " mg/m³ dust",
      ];
    },
    walk: {
      eye: path([
        [4.5, 0.42, 0.62],
        [3.3, 0.5, 0.62],
        [1.75, 0.75, 0.62],
        [1.5, 1.7, 0.62],
        [1.75, 2.7, 0.62],
        [2.5, 2.2, 0.62],
        [3.95, 2.0, 0.62],
        [3.0, 1.2, 0.62],
      ]),
      to: path([
        [4.6, 2.2, 0.3],
        [2.4, 3.8, 0.6],
        [0.2, 1.0, 0.8],
        [0.2, 2.4, 0.8],
        [1.4, 4.3, 0.7],
        [3.3, 3.6, 0.5],
        [4.3, 3.9, 0.5],
        [3.0, 2.8, 0.3],
      ]),
    },
    close: {
      x: [2.4, 4.7],
      z: [1.6, 0.25],
      y: 3.6,
      stand: 2.0,
      az: -0.3,
      el: 0.2,
      d: 3.7,
      to: [3.45, 3.55, 0.5],
      full: [3.5, 3.6, 0.6],
    },
    four: { az: 0.85, el: 0.42, d: 7, to: [2.45, 2.1, 0.6] },
    cast,
    walls: ["signs"],
    skin: [0.12, 0.14],
    sim: {
      flat: [
        "shell",
        "pane",
        "shed",
        "glaze",
        "signs",
        "tags",
        "sawhead",
        "heap",
        "log",
        "slab1",
        "slabs",
      ],
      fixed: [
        "shell",
        "pane",
        "shed",
        "post1",
        "post2",
        "post3",
        "glaze",
        "signs",
        "tags",
        "packs",
        "packs2",
        "sawbox",
        "rackA",
        "rackB",
        "dust",
        "saw",
        "sawhead",
        "log",
        "slab1",
        "slabs",
        "lift",
        "rollers",
        "heap",
        "logs",
      ],
      group: {},
      basket: "bin",
      drop: 0.42,
      rest: 0.235,
      stand: 0.5,
      toys: [
        ["off1", [2.32, 2.3, 0.0125]],
        ["off2", [3.55, 1.35, 0.015]],
        ["off3", [1.6, 1.1, 0.019]],
      ],
      toySize: 1.15,
      parcel: [2.0, 0.75, 0.115 * k * 1.3],
      goal: [3.98, 2.45, 0.115 * k * 1.3],
      stops: ["logs", "glulam", "packs", "rackB"],
      size: { clean: 2.2, tidy: 1.5, look: 1.5, carry: 1.3 },
      sweeper: "sweeper",
      box: "screws",
      start: {
        carry: [4.25, 0.95, 2.9],
        held: [2.1, 1.0, 0.5],
        tidy: [4.3, 2.5, 3.1],
        look: [4.4, 1.6, 2.6],
        clean: [4.5, 0.85, Math.PI],
      },
      jobs: {
        clean: "Sweep the sawdust",
        tidy: "Sort the offcuts",
        look: "Count the stacks",
        carry: "Carry a box of screws",
      },
      block: { part: "pallets", by: [-1.15, 0.1], lift: 0.5 },
    },
    days: ["March", "July", "Today"],
  });
  P.lumberyard = { runs, ALL, CY, at, steer, load, WP, NP, BR, c0, c1, r1, s1, tg, tl };
})();
