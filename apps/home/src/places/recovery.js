// The resource recovery centre: a sorting line with two robots, a truck with a bale clamp, two people.
// Everything here is written in real metres and shrunk by k where it is drawn.
(function () {
  "use strict";
  const P = window.Place,
    { V, T, RZ, RX, RY, chain, plan, actor, fitAll, SK, path, clamp, smooth, wrap } = P,
    k = 0.4,
    TAU = Math.PI * 2,
    H = Math.PI / 2,
    ALL = 36;
  const S = SK(k),
    put = (name, ...m) => [name, chain(S, ...m), 0],
    mod = (a, b) => ((a % b) + b) % b,
    lerp = (a, b, t) => a + (b - a) * t,
    ramp = (t, a, b) => smooth(clamp((t - a) / (b - a), 0, 1));
  const swift = (x) => {
      x = clamp(x, 0, 1);
      return x * x * x * (10 - 15 * x + 6 * x * x);
    },
    S1 = new Float32Array([1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);

  // ---- the belt: up from the hopper, along the platform, into the baler. One thing a second.
  const BY = 10.35,
    BZ = 2.5,
    X0 = 9.9,
    Z0 = 0.98,
    XB = 7.25,
    XE = 2.33,
    L1 = Math.hypot(X0 - XB, BZ - Z0),
    PIT = Math.atan2(BZ - Z0, X0 - XB),
    LEN = L1 + XB - XE,
    SPD = 0.35;
  const on = (s, h) => {
    // a place on the belt, h above it: matrix without its turn
    if (s < L1 - 0.1)
      return chain(T(X0 - s * Math.cos(PIT), BY, Z0 + s * Math.sin(PIT)), RY(PIT), T(0, 0, h));
    const q = smooth(clamp((s - L1 + 0.1) / 0.2, 0, 1)),
      x = s < L1 ? X0 - s * Math.cos(PIT) : XB - (s - L1),
      z = s < L1 ? Z0 + s * Math.sin(PIT) : BZ;
    return chain(T(x, BY, z), RY(PIT * (1 - q)), T(0, 0, h));
  };
  const KIND = {
    iclear: 0.0578,
    iblue: 0.0578,
    igreen: 0.0578,
    icanr: 0.057,
    icans: 0.057,
    itet: 0.048,
    ibox: 0.096,
    ibox2: 0.071,
    iflat: 0.0155,
  };
  const EVEN = ["icanr", "itet", "icans", "icans", "itet", "icanr"],
    BOT = ["iclear", "igreen", "iclear", "iblue", "iclear", "igreen", "iblue", "iclear", "iclear"],
    CARD = ["ibox", "iflat", "ibox2", "ibox", "ibox2", "iflat", "ibox", "ibox2", "iflat"];
  const what = (j) => {
    j = mod(j, ALL);
    const o = Math.sin(j * 12.9898) * 43758.5453,
      r = o - Math.floor(o);
    return j % 2 === 0
      ? { n: EVEN[(j / 2) % 6], y: (r - 0.5) * 0.3, a: r * 6.28, d: 1 }
      : j % 4 === 1
        ? { n: BOT[(j - 1) / 4], y: (r - 0.5) * 0.16, a: 0, d: 2 }
        : { n: CARD[(j - 3) / 4], y: (r - 0.5) * 0.12, a: (r - 0.5) * 0.7, d: 3 };
  };
  const sx = (x) => L1 + XB - x;

  // ---- the delta robot: three arms, one plate, one suction cup
  const D = {
      x: 5.45,
      y: 10.58,
      z: 3.8,
      R: 0.19,
      a: 0.36,
      L: 0.86,
      e: 0.055,
      cup: 0.165,
      drop: [5.45, 11.05, 2.93],
    },
    tD = sx(D.x) / SPD;
  const plate = (u, i0, i1) => {
    // the tip of the cup, u seconds after a catch (0..2)
    const e = u > 1.3 ? u - 2 : u,
      it = u > 1.3 ? i1 : i0,
      a = [D.x - SPD * clamp(e, -0.4, 0.25), BY + it.y, BZ + 2 * KIND[it.n]],
      w = swift((u - 0.16) / 0.62) * (1 - swift((u - 1.02) / 0.62)),
      up = ramp(u, 0.06, 0.42) * (1 - ramp(u, 1.42, 1.93));
    return [
      lerp(a[0], D.drop[0], w),
      lerp(a[1], D.drop[1], w),
      lerp(a[2], D.drop[2] + 2 * KIND[i0.n] * (u < 1 ? 1 : 1 - ramp(u, 1, 1.4)), up),
    ];
  };
  function delta(t) {
    const L = [],
      T0 = t - tD,
      j = Math.floor(T0 / 2) * 2,
      u = T0 - j,
      p = plate(u, what(j), what(j + 2)),
      c = [p[0] - D.x, p[1] - D.y, p[2] + D.cup - D.z];
    let bad = 0;
    for (let i = 0; i < 3; i++) {
      const f = H + (i * TAU) / 3,
        C = Math.cos(f),
        N = Math.sin(f),
        x = c[0] * C + c[1] * N + D.e - D.R,
        y = -c[0] * N + c[1] * C,
        z = c[2],
        d = Math.hypot(x, z),
        l = Math.sqrt(D.L * D.L - y * y),
        q = (D.a * D.a + d * d - l * l) / (2 * D.a * d);
      if (Math.abs(q) > 1) bad = 1;
      const g = Math.atan2(-z, x) - Math.acos(clamp(q, -1, 1));
      const r = D.R + D.a * Math.cos(g),
        E = [D.x + C * r, D.y + N * r, D.z - D.a * Math.sin(g)],
        J = [D.x + c[0] + C * D.e, D.y + c[1] + N * D.e, D.z + c[2]],
        v = V.norm(V.sub(J, E)),
        tn = [-N, C, 0],
        zz = V.cross(v, tn);
      L.push(
        put("dup", T(D.x, D.y, D.z), RZ(f), T(D.R, 0, 0), RY(g)),
        put("drod", new Float32Array([...v, 0, ...tn, 0, ...zz, 0, ...E, 1])),
      );
    }
    L.push(put("deff", T(D.x + c[0], D.y + c[1], D.z + c[2])));
    return { L, bad };
  }

  // ---- the jointed arm: takes bottles
  const AS = 0.9,
    ARM = {
      x: 3.95,
      y: 11.02,
      z: 2.32,
      a1: 0.15 * AS,
      d1: 0.42 * AS,
      l2: 0.78 * AS,
      a3: 0.12 * AS,
      l3: 0.74 * AS,
      tool: 0.11 * AS + 0.2,
    },
    big = SK(AS),
    AX = 4.62,
    tA = sx(AX) / SPD,
    DROP = [3.12, 11.05];
  function reach(x, y, z) {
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
  function hand(u, i0, i1) {
    // u: 0..4 after closing on a bottle
    const e = u > 2.7 ? u - 4 : u,
      it = u > 2.7 ? i1 : i0,
      a = [AX - SPD * clamp(e, -0.55, 0.4), BY + it.y],
      pol = (p) => [Math.atan2(p[1] - ARM.y, p[0] - ARM.x), Math.hypot(p[0] - ARM.x, p[1] - ARM.y)],
      pa = pol(a),
      pb = pol(DROP);
    if (pb[0] > 0) pb[0] -= TAU;
    const w = swift((u - 0.4) / 1.3) * (1 - swift((u - 2.1) / 1.25)),
      yaw = lerp(pa[0], pb[0], w),
      r = lerp(pa[1], pb[1], w),
      up = 0.44 * ramp(u, 0.08, 0.7) * (1 - ramp(u, 3.05, 3.86));
    return {
      p: [ARM.x + Math.cos(yaw) * r, ARM.y + Math.sin(yaw) * r, BZ + 0.058 + up],
      open: ramp(u, 1.78, 1.96) * (1 - ramp(u, 3.8, 4)),
    };
  }
  function big6(t) {
    const T0 = t - tA - 1,
      j = Math.floor(T0 / 4) * 4 + 1,
      u = T0 + 1 - j,
      h = hand(u, what(j), what(j + 4)),
      q = reach(...h.p),
      A = ARM,
      B = chain(T(A.x, A.y, A.z), RZ(q.yaw)),
      G0 = chain(B, T(q.r, 0, q.wz), RY(H)),
      G = chain(G0, T(0.11 * AS, 0, 0), RX(q.yaw)),
      o = 0.066 + 0.04 * h.open;
    return [
      put("abase", T(A.x, A.y, A.z), big),
      put("aturret", B, big),
      put("aupper", B, T(A.a1, 0, A.d1), RY(-q.q1), big),
      put("afore", B, T(q.ex, 0, q.ez), RY(-q.q2), big),
      put("ahand", G0, big),
      put("agrip", G),
      put("ajaw", G, T(0, o, 0)),
      put("ajaw", G, RX(Math.PI), T(0, o, 0)),
    ];
  }
  function line(t) {
    const L = [],
      d = delta(t);
    L.push(...d.L, ...big6(t));
    const last = Math.floor(LEN / SPD) + 3;
    for (let j = Math.floor(t) - last; j <= Math.floor(t); j++) {
      const i = what(j),
        hh = KIND[i.n],
        a = t - j,
        s = a * SPD;
      let M;
      const flat = (x, y, z) => T(x, y, z);
      if (i.d === 1 && a > tD) {
        const u = a - tD;
        if (u < 0.92) {
          const p = plate(u, i, i);
          M = flat(p[0], p[1], p[2] - hh);
        } else {
          const p = plate(0.92, i, i),
            f = u - 0.92,
            z = p[2] - hh - 4.9 * f * f;
          if (z < 2.22) continue;
          M = flat(p[0], p[1], z);
        }
      } else if (i.d === 2 && a > tA) {
        const u = a - tA;
        if (u < 1.84) M = flat(...hand(u, i, i).p);
        else {
          const p = hand(1.84, i, i).p,
            f = u - 1.84,
            z = p[2] - 4.9 * f * f;
          if (z < 2.2) continue;
          M = flat(p[0], p[1], z);
        }
      } else if (s > LEN) {
        const f = a - LEN / SPD,
          z = BZ + hh - 4.9 * f * f;
        if (z < 1.4) continue;
        M = chain(
          T(XE - SPD * f - 0.12 * Math.min(1, f * 4), BY + i.y, z),
          RY(-Math.min(1.3, f * 3.4)),
        );
      } else M = chain(on(s, hh + (i.d === 3 ? 0.002 : 0)), T(0, i.y, 0));
      L.push(put(i.n, M, RZ(i.a)));
    }
    // ribs on the belt
    const g = 0.5,
      r0 = mod(t * SPD, g);
    for (let s = r0 + 0.3; s < LEN + 0.3; s += g) {
      const e = s - (L1 + XB - 2.4);
      if (e < 0) L.push(put("cleat", on(s, 0)));
      else if (e < 0.3) {
        const a = e / 0.1;
        L.push(put("cleat", T(2.4 - 0.1 * Math.sin(a), BY, BZ - 0.1 + 0.1 * Math.cos(a)), RY(-a)));
      }
    }
    return L;
  }

  // ---- the truck. A pose is [x, y, heading in degrees] of the middle of its front axle; it turns with its back wheels
  const B = [2.52, 8.0, 180],
    F = [11.25, 8.15, 90],
    REACH = 1.02,
    TBL = 0.4,
    UP = 0.1;
  // a way made of straights and bends, [length, turn in degrees] each, forwards or backwards from pose a
  const curve = (a, segs, back) => {
    const s = back ? -1 : 1,
      o = [{ x: a[0], y: a[1], h: (a[2] * Math.PI) / 180, l: 0, c: 0 }];
    let l = 0;
    segs.forEach(([len, deg]) => {
      const n = Math.max(6, Math.ceil(len / 0.05)),
        d = len / n,
        w = (deg * Math.PI) / 180 / n;
      for (let i = 0; i < n; i++) {
        const q = o[o.length - 1],
          m = q.h + w / 2;
        l += d;
        o.push({
          x: q.x + Math.cos(m) * d * s,
          y: q.y + Math.sin(m) * d * s,
          h: q.h + w,
          l,
          c: (w / d) * s,
        });
      }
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
  const move = (segs, o) => {
    const l = here(),
      a = l.b || l.at,
      c = curve(a, segs, o.back),
      e = c[c.length - 1],
      b = [e.x, e.y, (e.h * 180) / Math.PI],
      len = c[c.length - 1].l,
      v = o.v || 2,
      A = o.a || 1.5,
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
      z0: here().z1,
      z1: o.z == null ? here().z1 : o.z,
      zf: o.zf || [0, 1],
      a,
      b,
      w0: here().w1,
      w1: here().w1,
    });
  };
  const still = (dur, o) => {
    const l = here();
    add(
      Object.assign(
        {
          at: l ? l.b || l.at : B,
          z0: l ? l.z1 : TBL,
          z1: l ? l.z1 : TBL,
          zf: [0, 1],
          w0: l ? l.w1 : 1,
          w1: l ? l.w1 : 1,
          dur,
        },
        o,
      ),
    );
  }; // w: 1 open, 0 closed on the bale
  still(0.75, { w1: 0 });
  const tGrip = clock - 0.1;
  still(0.7, { z1: TBL + UP });
  move(
    [
      [0.9, 0],
      [1.571, -45],
      [1.021, -45],
      [0.645, 0],
    ],
    { back: 1, v: 1.0, a: 0.8 },
  );
  still(0.35, {});
  move(
    [
      [1.806, -90],
      [3.74, 0],
      [1.806, 90],
    ],
    { v: 1.35, a: 0.8 },
  );
  still(0.3, {});
  still(0.8, { z1: TBL });
  const tSet = clock;
  still(0.7, { w1: 1 });
  move(
    [
      [1.806, -90],
      [3.88, 0],
      [2.042, 90],
    ],
    { back: 1, v: 1.35, a: 0.8 },
  );
  still(0.35, {});
  move(
    [
      [1.0, 0],
      [2.042, 90],
      [1.1, 0],
    ],
    { v: 1.05, a: 0.75 },
  );
  const busy = clock,
    slack = ALL - busy;
  still(Math.max(0.2, slack), { at: B });
  const turns = (Math.round(roll / 0.25 / (TAU / 5)) * (TAU / 5)) / (roll / 0.25 || 1);
  const at = (t) => {
    t = mod(t, ALL);
    const o = runs.find((q) => t < q.t1) || here(),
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
    const zt = o.len ? d / o.len : u / o.dur;
    return {
      x,
      y,
      h,
      c,
      z: lerp(o.z0, o.z1, smooth(clamp((zt - o.zf[0]) / (o.zf[1] - o.zf[0]), 0, 1))),
      w: lerp(o.w0, o.w1, smooth(clamp(u / Math.min(o.dur, 0.7), 0, 1))),
      sp,
      s: o.s0 + d * (o.back ? -1 : 1),
      o,
    };
  };
  const steer = (t) => {
      let s = 0;
      for (let i = -4; i <= 4; i++) s += Math.atan(at(t + i * 0.08).c * 1.15);
      return clamp(s / 9, -1.15, 1.15);
    },
    facing = (t) => {
      let s = 0;
      for (let i = -3; i <= 3; i++) s += at(t + 0.35 + i * 0.12).o.back ? 1 : 0;
      return smooth(s / 7);
    };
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
  const HAT = chain(T(-0.022, 0, -0.022), SK(1.17)),
    pt = (m, p) => P.at(m, p),
    DRIVER = {
      a: [0.15, 0.2, 0.26],
      b: [0.18, 0.24, 0.31],
      c: [0.5, 0.54, 0.62],
      s: [0.66, 0.55, 0.5],
      h: [0.06, 0.05, 0.05],
      t: [0.98, 0.97, 0.94],
    };
  function truck(t) {
    const q = at(t),
      st = steer(t),
      back = facing(t),
      M = chain(T(q.x * k, q.y * k, 0), RZ(q.h), S),
      L = [],
      s = (q.s / 0.25) * turns,
      sway = clamp(q.sp * q.sp * q.c * 0.012, -0.03, 0.03),
      Z = q.z;
    L.push(
      ["ftruck", M],
      ["fmast", M],
      ["finner", chain(M, T(0, 0, Z / 2))],
      ["ccarr", chain(M, T(0, 0, Z))],
      ["flamp", chain(M, T(-0.86, 0.3, 2.13), RZ(((t * TAU) / ALL) * Math.round(ALL * 1.1)))],
    );
    const g = 0.428 + 0.085 * q.w;
    L.push(["carm", chain(M, T(0, g, Z))], ["carm", chain(M, T(0, -g, Z), S1)]);
    [1, -1].forEach((e) => {
      L.push(
        ["fwheel", chain(M, T(0, e * 0.43, 0.25), RY(s))],
        ["frear", chain(M, T(-1.15, e * 0.4, 0.2), RZ(-st), RY(s * 1.25))],
      );
    });
    const I = chain(T(0.03, 0, 1.15), RY(-0.52), RZ(st * 2.6));
    L.push(["fsteer", chain(M, I)]);
    const tw = back * 0.42,
      Bd = chain(T(-0.5, 0, 1.055), RZ(-tw), RX(sway * 2), RY(-0.1 + 0.1 * back)),
      O = (n, m) => L.push([n, chain(M, m), 0, DRIVER]);
    O("ptorso", Bd);
    O("pneck", Bd);
    O("vestO", Bd);
    O("phips", chain(T(-0.5, 0, 1.05), RY(-0.12)));
    const hd = chain(
      Bd,
      T(0.012, 0, 0.565),
      RZ(
        -back * 1.15 +
          (1 - back) * clamp(st * 0.5, -0.6, 0.6) +
          0.06 * Math.sin(((t * TAU) / ALL) * 7),
      ),
      RY(0.1 * (1 - back)),
    );
    O("phead", hd);
    O("phard", chain(hd, HAT));
    [1, -1].forEach((e) => {
      const sh = pt(Bd, [0.0, e * 0.155, 0.405]),
        hn = e > 0 ? pt(I, [0.1, 0.1, 0.055]) : [-0.24, -0.33, 1.14],
        a = limb(sh, hn, 0.275, 0.29, [-0.35, e * 0.5, -0.75]);
      O("parm", a[0]);
      const fa = e > 0 ? chain(a[1], S1) : a[1];
      O("pfore", fa);
      O("glove", fa);
      const hp = [-0.48, e * 0.1, 1.02],
        ft = [e > 0 ? -0.03 : 0.0, e * 0.13, 0.68],
        b = limb(hp, ft, 0.42, 0.4, [0.7, e * 0.12, 0.7]);
      O("pthigh", b[0]);
      O("pshin", b[1]);
      O("pshoe", chain(T(...b[2]), RY(-0.1)));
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
  // ---- bales: pressed, taken by the truck, set on the rollers, moved along and out through the hatch
  const PRESS = [tSet + 1, tSet + 7],
    GAP = 1.1,
    IN = 9.17,
    tRoll = tSet + 2.6;
  function bales(t, q) {
    t = mod(t, ALL);
    const L = [],
      low = [],
      out = 8.0,
      r = GAP * ramp(t, tRoll, tRoll + 4.2),
      after = t > tSet;
    if (t < tGrip) L.push(put("bale", T(1.5, out, TBL)));
    else if (!after) {
      L.push(put("bale", T(q.x, q.y, q.z), RZ(q.h), T(REACH, 0, 0)));
      const X = q.x + Math.cos(q.h) * REACH,
        Y = q.y + Math.sin(q.h) * REACH;
      if (X > 3.4 && Y < 7.9)
        low.push([
          X * k,
          Y * k,
          0.52 * k,
          0.46 * k,
          q.h,
          0.5 * ramp(X, 3.4, 4) * (1 - ramp(Y, 7.2, 7.9)),
        ]);
    }
    if (after) {
      const y = lerp(out + 1.75, out, swift((t - PRESS[0]) / (PRESS[1] - PRESS[0])));
      if (t > PRESS[0]) L.push(put("bale", T(1.5, y, TBL)));
      L.push(put("bale", T(11.25, IN + r, TBL), RZ(H)));
    }
    [1, 2].forEach((i) => {
      const y = IN + GAP * i + (after ? r : 0);
      if (y < 12.46) L.push(put("bale", T(11.25, y, TBL), RZ(H)));
    });
    const m = ramp(t, tRoll, tRoll + 0.8) * (1 - ramp(t, tRoll + 3.4, tRoll + 5));
    for (let i = 0; i < 8; i++) {
      const x = 10.64 + i * 0.1743,
        mid = Math.abs(x - 11.25) < 0.46;
      L.push(
        put(
          "strip",
          T(x, 11.44, 2.06),
          RX(
            mid
              ? 0.3 + m * 0.05 * Math.sin(t * 5 + i * 1.3)
              : 0.012 * Math.sin(((t * TAU) / ALL) * 6 + i),
          ),
        ),
      );
    }
    return { L, low };
  }

  // ---- people
  const w2 = (a) => a.map((q) => [q[0] * k, q[1] * k]),
    full = (list, ids) => {
      const d = ALL - plan(list, k).all;
      ids.forEach((i) => {
        list[i].stay += d / ids.length;
      });
      if (list[ids[0]].stay < 0.5) console.warn("plan too long", d);
      return plan(list, k);
    };
  const PUSH = {
      a: [0.2, 0.3, 0.38],
      b: [0.25, 0.36, 0.45],
      c: [0.62, 0.6, 0.56],
      s: [1.2, 1.12, 1.05],
      h: [0.45, 0.28, 0.14],
      t: [1, 0.74, 0.12],
    },
    CHECK = {
      a: [0.32, 0.2, 0.24],
      b: [0.38, 0.25, 0.29],
      c: [0.45, 0.5, 0.62],
      s: [0.9, 0.8, 0.72],
      h: [0.1, 0.07, 0.06],
      t: [0.12, 0.62, 0.6],
    };
  const PQ = [4.72, 3.18],
    PR = [8.95, 1.85],
    hold = { push: 1, hold: 1 },
    PP = full(
      [
        { stay: 3, face: Math.PI, nod: 0.25, ...hold },
        {
          go: w2([
            PQ,
            [4.62, 2.5],
            [4.95, 1.45],
            [6.0, 1.0],
            [7.6, 0.95],
            [8.9, 1.0],
            [9.65, 1.35],
            [9.6, 1.85],
            PR,
          ]),
          v: 1.0 * k,
          ...hold,
        },
        { stay: 3, face: Math.PI + 0.1, nod: 0.1, ...hold },
        {
          go: w2([PR, [7.8, 1.85], [6.6, 1.95], [5.7, 2.5], [5.25, 3.0], PQ]),
          v: 1.0 * k,
          ...hold,
        },
      ],
      [0, 2],
    ),
    P0 = 4;
  const yw = 9.38,
    step = (a, b) => ({
      go: w2([
        [a, yw],
        [b, yw],
      ]),
      v: 0.8 * k,
      push: 0.8,
      hold: 1,
    }),
    CP = full(
      [
        { stay: 4, face: H, push: 0.8, hold: 1, nod: 0.22, id: "screen" },
        step(6.52, 5.5),
        { stay: 4, face: H, push: 0.8, hold: 1, nod: 0.1 },
        step(5.5, 3.9),
        { stay: 4, face: H + 0.1, push: 0.8, hold: 1, nod: 0.3 },
        step(3.9, 6.52),
      ],
      [0, 2, 4],
    );
  const dress = (A, look, lift) => {
    const f = (n) => A.L.find((x) => x[0] === n)[1];
    A.L.forEach((q) => {
      if (q[0] === "phard") q[1] = chain(q[1], HAT);
    });
    A.L.push(["vestO", f("ptorso"), 0, look]);
    A.L.filter((q) => q[0] === "pfore").forEach((q) => A.L.push(["glove", q[1], 0, look]));
    if (lift)
      A.L.forEach((q) => {
        q[1] = chain(T(0, 0, lift * k), q[1]);
      });
    return A;
  };
  function people(t) {
    const a = dress(actor(PP, t + P0, k, PUSH, "phard"), PUSH),
      h = a.a.h,
      p = a.a.p,
      C = chain(T(p[0], p[1], 0), RZ(h), S, T(0.93, 0, 0)),
      s = a.a.s / k / 0.08,
      L = a.L;
    L.push(["cont", C]);
    [-1, 1].forEach((i) =>
      [-1, 1].forEach((j) => L.push(["cwh", chain(C, T(i * 0.22, j * 0.33, 0.08), RY(s))])),
    );
    const b = dress(actor(CP, t, k, CHECK, "phard"), CHECK, 1.7),
      hs = b.L.filter((q) => q[0] === "pfore").map((q) => pt(q[1], [0.32, 0, 0.03])),
      m = V.mul(V.add(hs[0], hs[1]), 0.5);
    L.push(...b.L, ["pad", chain(T(...m), RZ(b.a.h), SK(k * 1.42), T(0.02, 0, 0.03), RY(0.85))]);
    return {
      L,
      blobs: [
        a.blob,
        [p[0] + Math.cos(h) * 0.93 * k, p[1] + Math.sin(h) * 0.93 * k, 0.36 * k, 0.52 * k, h, 0.55],
      ],
    };
  }
  function cast(t) {
    t = mod(t, ALL);
    const f = truck(t),
      b = bales(t, f.q),
      p = people(t);
    return {
      L: f.L.concat(b.L, p.L, line(t)),
      blobs: [f.blob, ...p.blobs, ...b.low],
      move: null,
      all: ALL,
    };
  }
  const K = (p) => p.map((x) => x * k),
    KK = (a) => path(a.map(K));
  P.define({
    name: "recovery",
    dir: "recovery/",
    k,
    lamp: K([6.2, 5.2, 5.6]),
    sun: [0.78, 0.14],
    eyes: [
      {
        n: "Line camera",
        eye: K([0.42, 3.85, 4.5]),
        to: K([6.9, 7.65, 1.0]),
        fov: 1.32,
        asp: 1.5,
        under: [
          [178, 176, 170],
          [44, 42, 42],
        ],
      },
      {
        n: "Bunker camera",
        eye: K([11.95, 11.0, 5.95]),
        to: K([5.6, 4.4, 0.2]),
        fov: 1.2,
        asp: 1.5,
        under: [
          [178, 176, 170],
          [44, 42, 42],
        ],
      },
    ],
    sense: [
      { at: K([7.18, 3.77, 1.29]) },
      { at: K([6.86, 9.755, 3.0]), puck: 0 },
      { at: K([0.33, 5.55, 2.7]), puck: H },
    ],
    read: (t, e) => {
      const w = Math.sin(t * 0.6);
      return [
        Math.round(412 + 1.2 * w) + " kg",
        (97.8 - 0.4 * e + 0.2 * Math.sin(t * 0.9)).toFixed(1) + "% pure",
        (14.2 - 1.6 * e + 0.3 * w).toFixed(1) + " t/h",
      ];
    },
    walk: {
      eye: KK([
        [11.2, 1.1, 1.5],
        [8.2, 1.0, 1.5],
        [4.9, 1.3, 1.5],
        [4.5, 3.6, 1.5],
        [4.7, 6.2, 1.5],
        [6.6, 6.7, 1.5],
        [9.2, 6.8, 1.5],
        [6.6, 6.0, 1.5],
      ]),
      to: KK([
        [10.6, 5, 1.0],
        [6.5, 8.5, 1.6],
        [0.4, 2, 1.2],
        [0.4, 4.6, 1.5],
        [1.4, 9.2, 1.7],
        [5.4, 10.6, 2.2],
        [10.6, 10.8, 1.8],
        [10.0, 4.4, 0.9],
      ]),
    },
    close: {
      x: [1.3, 3.5],
      z: [1.6, 0.3],
      y: 3.62,
      stand: 2.45,
      az: -0.12,
      el: 0.2,
      d: 3.5,
      to: [2.35, 3.7, 0.72],
      full: [2.4, 3.9, 0.8],
    },
    four: { az: 0.85, el: 0.42, d: 7, to: [2.45, 2.1, 0.72] },
    cast,
    sim: {
      flat: ["shell", "pane"],
      fixed: [
        "shell",
        "pane",
        "bunkers",
        "heap1",
        "heap2",
        "heap3",
        "heap4",
        "brooms",
        "platform",
        "conveyor",
        "sorter",
        "baler",
        "dispatch",
        "cages",
        "portal",
        "pedestal",
        "guard",
      ],
      group: {},
      basket: "crate",
      drop: 0.32,
      rest: 0.1,
      stand: 0.36,
      toySize: 1,
      toys: [
        ["iclear", [1.95, 0.75, 0.0231]],
        ["igreen", [3.55, 2.7, 0.0231]],
        ["iblue", [2.75, 2.45, 0.0231]],
      ],
      parcel: [2.35, 0.5, 0.115 * k * 1.35],
      goal: [2.05, 2.75, 0.115 * k * 1.35],
      stops: ["baler", "sorter", "scale", "stack1"],
      size: { clean: 2.2, tidy: 1.5, look: 1.5, carry: 1.35 },
      sweeper: "sweeper",
      box: null,
      start: {
        carry: [4.0, 0.4, 2.9],
        held: [2.5, 0.7, 1.4],
        tidy: [3.4, 0.4, 2.6],
        look: [3.6, 0.5, 2.4],
        clean: [4.3, 0.35, Math.PI],
      },
      jobs: {
        clean: "Sweep the hall",
        tidy: "Sort the bottles",
        look: "Check the line",
        carry: "Carry a box",
      },
      block: { part: "ewaste", by: [-1.0, -1.9], lift: 0.5 },
      idle: (t) => line(mod(t, ALL)).concat(bales(0, at(0)).L),
    },
    days: ["March", "July", "Today"],
  });
  P.recovery = { runs, at, busy, slack, delta, PP, CP, tSet, tGrip, steer };
})();
