// The building site: an excavator that loads a dumper, a mixer and a hoist, and five people at work.
// Everything here is written in real metres and shrunk by k where it is drawn. Each thing is a pure function of the second t.
(function () {
  "use strict";
  const P = window.Place,
    { V, T, RZ, RX, RY, chain, plan, SK, path, clamp, smooth } = P,
    at = P.at,
    k = 0.38,
    TAU = Math.PI * 2,
    H = Math.PI / 2,
    ALL = 44;
  const w2 = (a) => a.map((q) => [q[0] * k, q[1] * k]),
    lerp = (a, b, t) => a + (b - a) * t,
    m3 = (a, b, t) => a.map((x, i) => lerp(x, b[i], t)),
    mod = (t) => ((t % ALL) + ALL) % ALL,
    ramp = (t, a, b) => smooth((t - a) / (b - a)),
    S3 = (x, y, z) => new Float32Array([x, 0, 0, 0, 0, y, 0, 0, 0, 0, z, 0, 0, 0, 0, 1]);
  const FLIP = new Float32Array([1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]),
    K1 = SK(k);
  // a smooth curve through values at given seconds that never swings past them
  const curve = (keys, i, loop) => {
    const x = keys.map((q) => q[0]),
      y = keys.map((q) => q[i]),
      n = x.length,
      d = [],
      h = [];
    for (let j = 0; j < n - 1; j++) {
      h.push(x[j + 1] - x[j]);
      d.push((y[j + 1] - y[j]) / h[j]);
    }
    const g = [];
    for (let j = 0; j < n; j++) {
      const a = j ? d[j - 1] : loop ? d[n - 2] : 0,
        b = j < n - 1 ? d[j] : loop ? d[0] : 0,
        ha = j ? h[j - 1] : h[n - 2],
        hb = j < n - 1 ? h[j] : h[0];
      g.push(a * b <= 0 ? 0 : (3 * (ha + hb)) / ((2 * hb + ha) / a + (hb + 2 * ha) / b));
    }
    return (t) => {
      let j = 0;
      while (j < n - 2 && t >= x[j + 1]) j++;
      const u = clamp((t - x[j]) / h[j], 0, 1),
        s = u * u * (3 - 2 * u),
        q = u * u * u - u * u;
      return (
        y[j] * (1 - s) + y[j + 1] * s + h[j] * (g[j] * (u * u * u - 2 * u * u + u) + g[j + 1] * q)
      );
    };
  };
  // ---- limbs. The thing lies along its own x from p to q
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
  const HAT = chain(T(-0.026, 0, -0.022), SK(1.13));
  // somebody at work. p: feet; z: floor; h: heading; low: 0 stands, 1 squats; lean, twist, nod, yaw; hands: where the left and right hand are, in metres of the site. Hips, knees and elbows follow
  function man(o, look, vest) {
    const L = [],
      G = chain(T(o.p[0], o.p[1], o.z || 0), RZ(o.h)),
      low = o.low || 0,
      hz = 0.925 - 0.5 * low,
      lean = (o.lean || 0) + 0.04,
      hx = -0.12 * low - 0.05 * Math.max(0, lean),
      add = (n, m) => L.push([n, chain(K1, m), 0, look]),
      B = chain(G, T(hx, 0, hz), RY(lean), RZ(o.twist || 0)),
      Q = chain(G, T(hx, 0, hz), RY(lean * 0.45));
    add("ptorso", B);
    add("pneck", B);
    add(vest, B);
    add("phips", Q);
    const hd = chain(B, T(0.012, 0, 0.565), RZ(o.yaw || 0), RY(-lean * 0.6 + (o.nod || 0)));
    add("phead", hd);
    add("phard", chain(hd, HAT));
    [1, -1].forEach((e, i) => {
      const fx = e > 0 ? 0.05 + 0.1 * low : -0.06 - 0.02 * low,
        hp = at(G, [hx, e * 0.085, hz - 0.03]),
        ft = at(G, [fx, e * (0.1 + 0.05 * low), 0.11]),
        b = limb(hp, ft, 0.42, 0.4, at(RZ(o.h), [1, e * 0.35 * low, 0.12]));
      add("pthigh", b[0]);
      add("pshin", b[1]);
      add("pshoe", chain(G, T(fx, e * (0.1 + 0.05 * low), 0.11), RZ(e * 0.12)));
      const sh = at(B, [0, e * 0.155, 0.405]),
        rest = at(G, [hx + 0.1 + 0.3 * lean, e * 0.24, hz - 0.1]),
        q = (o.hands && o.hands[i]) || rest,
        bend = at(RZ(o.h), [-0.35, e * 0.5, -0.75]),
        a = limb(sh, q, 0.275, 0.325, bend);
      add("parm", a[0]);
      add("pfore", e > 0 ? chain(a[1], FLIP) : a[1]);
    });
    return { L, B, G, blob: [o.p[0] * k, o.p[1] * k, 0.33 * k, 0.28 * k, o.h, 0.5] };
  }

  // ---------------------------------------------------------------- the excavator
  const DIG = [8.92, 7.25],
    F = [0.88, -0.28, 0.8],
    BL = 2.55,
    SL = 1.4,
    BU = 0.78,
    D2 = Math.PI / 180,
    L0 = [8.0, 4.1],
    SKIP = [8.42, 4.1];
  const TH = Math.atan2(SKIP[1] - DIG[1], SKIP[0] - DIG[0]) + TAU,
    RS = Math.hypot(SKIP[0] - DIG[0], SKIP[1] - DIG[1]);
  // seconds, direction (degrees), reach and height of the tips of the teeth, direction of the teeth, how full
  const KEYS = [],
    tip = (t, th, r, z, phi, f) => {
      const q = phi * D2;
      KEYS.push([t, th, r - BU * Math.cos(q), z - BU * Math.sin(q), phi, f]);
    },
    pin = (t, th, r, z, phi, f) => KEYS.push([t, th, r, z, phi, f]),
    TD = TH / D2;
  const scoop = (t) => {
      tip(t, 180, 4.28, 0.38, -84, 0);
      tip(t + 0.8, 180, 4.12, -0.42, -100, 0.05);
      tip(t + 2.2, 180, 3.62, -0.27, -128, 0.7);
      tip(t + 3.0, 180, 3.28, 0.1, -166, 1);
      pin(t + 3.9, 184, 3.85, 1.35, -192, 1);
    },
    dump = (t) => {
      pin(t, TD - 5, RS + 0.28, 2.14, -192, 1);
      pin(t + 0.5, TD, RS + 0.02, 2.2, -172, 1);
      pin(t + 1.3, TD, RS - 0.16, 2.24, -78, 0);
      pin(t + 1.75, TD - 1, RS - 0.16, 2.24, -72, 0);
    };
  pin(0, 205, 3.9, 1.7, -192, 1);
  dump(1.7);
  scoop(5.6);
  dump(11.3);
  scoop(15.2);
  dump(20.9);
  // while the dumper is away: two long passes that trim the slope, then the next bucketful
  [24.6, 29.0].forEach((t, i) => {
    tip(t, 180 + i * 1.2, 4.32, 0.22, -96, 0);
    tip(t + 1.0, 180 + i * 1.2, 4.18, -0.45, -122, 0);
    tip(t + 2.6, 180 + i * 1.2, 3.7, -0.29, -128, 0.12);
    tip(t + 3.5, 180 + i, 3.3, -0.02, -140, i ? 0.12 : 0.1);
  });
  scoop(33.4);
  pin(39.6, 205, 3.9, 1.7, -192, 1);
  pin(ALL, 205, 3.9, 1.7, -192, 1);
  const cv = [1, 2, 3, 4, 5].map((i) => curve(KEYS, i, false)),
    DUMPS = [1.7, 11.3, 20.9];
  const ramX = (a, b) => {
    const d = V.sub(b, a);
    return chain(T(...a), RY(-Math.atan2(d[2], d[0])));
  };
  function dig(t) {
    const th = cv[0](t) * D2,
      r = cv[1](t),
      z = cv[2](t) + 0.008 * Math.sin(((t * TAU) / ALL) * 41),
      phi = cv[3](t) * D2,
      f = clamp(cv[4](t), 0, 1),
      sl = th + Math.asin(-F[1] / r),
      rr = Math.sqrt(r * r - F[1] * F[1]),
      px = rr - F[0],
      pz = z - F[2],
      d = Math.min(Math.hypot(px, pz), BL + SL - 0.002),
      q1 = Math.atan2(pz, px) + Math.acos(clamp((BL * BL + d * d - SL * SL) / (2 * BL * d), -1, 1)),
      e = [BL * Math.cos(q1), BL * Math.sin(q1)],
      q2 = Math.atan2(pz - e[1], px - e[0]);
    const U = chain(T(DIG[0], DIG[1], 0), RZ(sl)),
      b = chain(T(...F), RY(-q1)),
      s = chain(T(F[0] + e[0], F[1], F[2] + e[1]), RY(-q2)),
      w = chain(
        T(F[0] + e[0] + SL * Math.cos(q2), F[1], F[2] + e[1] + SL * Math.sin(q2)),
        RY(-phi),
      ),
      L = [],
      add = (n, m) => L.push([n, chain(K1, U, m)]),
      I = RZ(0);
    L.push(["exunder", chain(K1, T(DIG[0], DIG[1], 0), RZ(Math.PI))]);
    add("exupper", I);
    add("exbeacon", chain(T(-0.4, 0.18, 2.6), RZ(((t * TAU) / ALL) * 48)));
    add("exboom", b);
    add("exstick", s);
    add("exbucket", w);
    const ram = (n, p, q) => {
      add(n + "b", ramX(p, q));
      add(n + "r", ramX(q, p));
    };
    ram("cb", [1.12, F[1], 0.56], at(b, [1.06, 0, 0.33]));
    ram("cs", at(b, [1.18, 0, 0.78]), at(s, [-0.36, 0, 0.12]));
    const A = at(s, [1.14, 0, 0.03]),
      E = at(w, [-0.03, 0, 0.2]),
      dx = E[0] - A[0],
      dz = E[2] - A[2],
      l = clamp(Math.hypot(dx, dz), 0.052, 0.548),
      a = (0.09 - 0.0625 + l * l) / (2 * l),
      h = Math.sqrt(Math.max(0, 0.09 - a * a)),
      J = [A[0] + (a * dx - h * dz) / l, A[1], A[2] + (a * dz + h * dx) / l];
    add("exrock", ramX(A, J));
    add("exlink", ramX(J, E));
    ram("ck", at(s, [0.13, 0, 0.32]), J);
    if (f > 0.02) add("exsoil", chain(w, T(0.31, 0, 0.12), SK(Math.cbrt(f)), T(-0.31, 0, -0.12)));
    return { L, U, w: chain(U, w), sl, f, phi };
  }
  const OPER = {
    a: [0.13, 0.16, 0.2],
    b: [0.17, 0.2, 0.25],
    c: [0.5, 0.52, 0.6],
    s: [0.74, 0.64, 0.58],
    h: [0.08, 0.06, 0.05],
    t: [0.98, 0.97, 0.94],
  };
  function driver(d, t) {
    // seated in the cab, both hands on the sticks
    const L = [],
      D = (n, m) => L.push([n, chain(K1, d.U, m), 0, OPER]),
      B = chain(T(-0.24, 0.43, 1.36), RY(-0.06)),
      hd = chain(
        B,
        T(0.012, 0, 0.565),
        RZ(-0.22 + 0.1 * Math.sin(((t * TAU) / ALL) * 6)),
        RY(0.16 + 0.1 * Math.sin(((t * TAU) / ALL) * 5)),
      );
    D("ptorso", B);
    D("pneck", B);
    D("vestY", B);
    D("phips", chain(T(-0.24, 0.43, 1.355), RY(-0.1)));
    D("phead", hd);
    D("phard", chain(hd, HAT));
    [1, -1].forEach((e) => {
      const sh = at(B, [0, e * 0.155, 0.405]),
        a = limb(
          sh,
          [0.1 + 0.025 * Math.sin(((t * TAU) / ALL) * (e > 0 ? 23 : 31)), 0.43 + e * 0.3, 1.5],
          0.275,
          0.3,
          [-0.4, e * 0.5, -0.7],
        );
      D("parm", a[0]);
      D("pfore", e > 0 ? chain(a[1], FLIP) : a[1]);
      const b = limb(
        [-0.22, 0.43 + e * 0.1, 1.33],
        [0.34, 0.43 + e * 0.14, 1.02],
        0.42,
        0.4,
        [0.7, 0, 0.7],
      );
      D("pthigh", b[0]);
      D("pshin", b[1]);
      D("pshoe", chain(T(...b[2]), RY(-0.15)));
    });
    return L;
  }

  // ---------------------------------------------------------------- the dumper: out to the heap, turn, tip, and the same way back
  const WAY = (() => {
      const p = [L0, [L0[0] + 1.45, L0[1]], [11.48 - 1.45, 2.3], [11.48, 2.3]],
        o = [];
      let l = 0;
      for (let i = 0; i <= 80; i++) {
        const t = i / 80,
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
        if (i) l += Math.hypot(q[0] - o[i - 1][0], q[1] - o[i - 1][1]);
        o.push([q[0], q[1], Math.atan2(v[1], v[0]), l]);
      }
      return o;
    })(),
    WL = WAY[80][3],
    UPY = 2.76,
    GW = 0.84;
  const trap = (u, T_, L) => {
    const a = 0.7,
      v = L / (T_ - a);
    u = clamp(u, 0, T_);
    return u < a
      ? (v * u * u) / (2 * a)
      : u > T_ - a
        ? L - (v * (T_ - u) ** 2) / (2 * a)
        : v * (u - a / 2);
  };
  const GO = 23.2,
    T1 = 4.0,
    T2 = 1.7,
    T3 = 1.1,
    TF = T1 + T2 + T3,
    TIP = 5.2; // leave at GO; drive, turn on the spot, close up, tip
  const out = (u) => {
    if (u < T1) {
      const s = trap(u, T1, WL);
      let i = 0;
      while (i < 79 && WAY[i + 1][3] < s) i++;
      const f = (s - WAY[i][3]) / (WAY[i + 1][3] - WAY[i][3]);
      return {
        p: [lerp(WAY[i][0], WAY[i + 1][0], f), lerp(WAY[i][1], WAY[i + 1][1], f)],
        h: lerp(WAY[i][2], WAY[i + 1][2], f),
        s,
      };
    }
    if (u < T1 + T2) return { p: [11.48, 2.3], h: H * ramp(u, T1, T1 + T2), s: WL };
    const s = trap(u - T1 - T2, T3, UPY - 2.3);
    return { p: [11.48, 2.3 + s], h: H, s: WL + s };
  };
  function haul(t) {
    const u = t - GO,
      back = u - TF - TIP,
      q = u < 0 ? out(0) : u < TF ? out(u) : back < 0 ? out(TF) : out(Math.max(0, TF - back)),
      v = clamp(u - TF, 0, TIP),
      tilt = 1.12 * ramp(v, 0.2, 1.8) * (1 - ramp(v, 3.5, 5.0)),
      left = u < TF ? 1 : 1 - ramp(v, 1.0, 2.7);
    let fill = 0;
    DUMPS.forEach((d, i) => {
      fill += (i ? 0.32 : 0.36) * ramp(t, d + 0.75, d + 1.45);
    });
    fill = Math.min(1, fill) * left;
    return { ...q, tilt, fill, v, on: u > TF && back < 0 };
  }
  const rnd = (i) => {
    const x = Math.sin(i * 127.1 + 3.7) * 43758.5453;
    return x - Math.floor(x);
  };
  function dumper(t, d) {
    const q = haul(t),
      M = chain(T(q.p[0], q.p[1], 0), RZ(q.h)),
      L = [],
      add = (n, m, l) => L.push([n, chain(K1, M, m), 0, l]),
      PIT = (Math.PI * 0.185) / 6,
      R = 0.185,
      z0 = 0.2;
    add("dmbody", RZ(0));
    add("dmlamp", chain(T(-1.0, -0.3, 1.06), RZ(((t * TAU) / ALL) * 52)));
    [1, -1].forEach((e) => {
      const s = q.s + e * -((q.h * GW) / 2),
        f = ((s % PIT) + PIT) % PIT,
        y = e * 0.42;
      add("dmflat", T(-f + PIT * 0.5, y, z0 - R - 0.006));
      add("dmflat", T(f - PIT * 0.5, y, z0 + R + 0.006));
      add("dmend", chain(T(0.765, y, z0), RY(f / R - (PIT * 0.5) / R), SK(1.03)));
      add("dmend", chain(T(-0.765, y, z0), RY(Math.PI + f / R - (PIT * 0.5) / R), SK(1.03)));
    });
    const S = chain(T(0.62, 0, 0.6), RY(q.tilt));
    add("dmskip", S);
    const a = [-0.36, 0, 0.5],
      b = at(S, [-0.28, 0, -0.08]);
    add("dmcylb", ramX(a, b));
    add("dmcylr", ramX(b, a));
    if (q.fill > 0.03)
      add(
        "dmsoil",
        chain(
          S,
          T(-0.22 + 0.16 * q.tilt * (1 - q.fill), 0, -0.03 + 0.33 * q.fill),
          S3(0.8 + 0.2 * q.fill, 0.8 + 0.2 * q.fill, 0.35 + 0.75 * q.fill),
          T(0.22, 0, 0),
        ),
      );
    // earth in the air: out of the bucket into the skip, out of the skip on the heap
    const fly = (n, t0, len, from, zf, sp) => {
      for (let i = 0; i < n; i++) {
        const g = t - t0 - rnd(i) * len;
        if (g < 0) continue;
        const p = from(i),
          z = p[2] - 4.9 * g * g - 0.3 * g,
          gl = zf(p);
        if (z < gl) continue;
        L.push([
          "clod" + (i % 3),
          chain(
            K1,
            T(p[0] + sp[0] * g * (0.4 + rnd(i + 9)), p[1] + sp[1] * g * (0.4 + rnd(i + 9)), z),
            RZ(i),
            RY(g * 5 + i),
            SK(1 + 0.5 * rnd(i + 5)),
          ),
        ]);
      }
    };
    DUMPS.forEach((c, j) => {
      if (t > c + 0.5 && t < c + 2.2)
        fly(
          20,
          c + 0.55,
          0.85,
          (i) => at(d.w, [0.34 + 0.36 * rnd(i + 40), 0.5 * (rnd(i + 20) - 0.5), -0.06]),
          () => 0.72 + 0.16 * j,
          [0, 0],
        );
    });
    if (q.on && q.v > 0.7 && q.v < 3.6)
      fly(
        26,
        GO + TF + 0.85,
        1.9,
        (i) => at(chain(M, S), [0.6, 0.8 * (rnd(i + 20) - 0.5), 0.26 + 0.18 * rnd(i + 60)]),
        () => 0.22,
        [0, 0.5],
      );
    return { L, q, blob: [q.p[0] * k, q.p[1] * k, 1.12 * k, 0.58 * k, q.h, 0.6] };
  }

  // ---------------------------------------------------------------- mixer, tub and hoist
  const TUB = [2.17, 2.25],
    MIX = [3.02, 2.25, 0.95],
    HZ = 5.36,
    F1 = 3.05,
    IN = 0.6,
    UP = F1 + 0.42,
    HOOK = 1.17;
  function hoist(t) {
    const L = [],
      add = (n, m) => L.push([n, chain(K1, m)]),
      up = ramp(t, 7.6, 15.0) * (1 - ramp(t, 24.0, 31.6)),
      inn = ramp(t, 15.0, 17.4) * (1 - ramp(t, 21.8, 24.0)),
      tip_ = ramp(t, 17.9, 19.3) * (1 - ramp(t, 20.6, 21.7)),
      x = lerp(TUB[0], IN, inn),
      sw =
        0.025 *
        Math.sin(t * 2.6) *
        (up > 0.01 ? 1 : 0) *
        (1 - tip_) *
        ramp(t, 8, 10) *
        (1 - ramp(t, 29, 31.6)),
      z = 0.012 + UP * up,
      full = ramp(t, 2.4, 5.6) * (1 - ramp(t, 18.4, 19.5)) * (t < 40 ? 1 : 0),
      C = chain(T(x, TUB[1], HZ), RY(0));
    add("trolley", T(x, TUB[1], HZ - 0.1));
    const B = chain(T(x + sw, TUB[1], z));
    add("bail", B);
    const E = chain(B, T(0, 0, 0.27), RY(-1.75 * tip_), T(0, 0, -0.27));
    add("tub", E);
    if (full > 0.03)
      add(
        "tubmix",
        chain(E, T(0, 0, 0.07 + 0.3 * full), S3(0.93 + 0.07 * full, 0.93 + 0.07 * full, 1)),
      );
    add("hook", T(x + sw, TUB[1], z + HOOK));
    const top = HZ - 0.38,
      len = top - (z + HOOK + 0.04);
    add("rope", chain(T(x + sw * 0.5, TUB[1], top), S3(1, 1, len)));
    if (tip_ > 0.55 && full > 0.05 && full < 0.97)
      for (let i = 0; i < 3; i++) {
        const g = (t * 1.9 + i / 3) % 1;
        add(
          "clod" + i,
          chain(T(x - 0.42 - 0.05 * i, TUB[1] + 0.08 * (i - 1), z + 0.22 - 0.28 * g), SK(1.2)),
        );
      }
    // the drum turns all the time; it tilts to pour
    const pour = ramp(t, 0.6, 2.0) * (1 - ramp(t, 5.4, 6.8)),
      D = chain(T(...MIX), RZ(Math.PI), RY(0.62 + 1.28 * pour));
    add("mdrum", chain(D, RZ(((t * TAU) / ALL) * 19)));
    add("mwheel", chain(T(MIX[0] + 0.02, MIX[1] - 0.6, MIX[2]), RY(-pour * 2.6)));
    if (t > 2.0 && t < 5.5)
      add(
        "mpour",
        chain(T(2.5, TUB[1], 0.7), S3(1, 1.1 + 0.15 * Math.sin(t * 9), 1.15 - 0.5 * full)),
      );
    return { L, x: x + sw, z, tip: tip_, up, inn, pour };
  }

  // ---------------------------------------------------------------- people
  const MIXM = {
      a: [0.8, 0.42, 0.18],
      b: [0.86, 0.5, 0.24],
      c: [0.55, 0.6, 0.8],
      s: [1.06, 1.02, 0.96],
      h: [0.2, 0.13, 0.09],
      t: [0.96, 0.74, 0.14],
    },
    DECK = {
      a: [0.26, 0.36, 0.3],
      b: [0.3, 0.4, 0.34],
      c: [0.85, 0.78, 0.6],
      s: [0.66, 0.55, 0.5],
      h: [0.06, 0.05, 0.05],
      t: [0.18, 0.42, 0.8],
    },
    TIE = {
      a: [0.2, 0.3, 0.5],
      b: [0.24, 0.36, 0.56],
      c: [0.45, 0.47, 0.52],
      s: [1.18, 1.1, 1.04],
      h: [0.42, 0.24, 0.12],
      t: [0.95, 0.96, 0.94],
    },
    BANK = {
      a: [0.3, 0.3, 0.34],
      b: [0.34, 0.34, 0.38],
      c: [0.32, 0.36, 0.5],
      s: [0.86, 0.78, 0.72],
      h: [0.1, 0.07, 0.06],
      t: [0.96, 0.74, 0.14],
    },
    SURV = {
      a: [0.5, 0.2, 0.24],
      b: [0.56, 0.26, 0.3],
      c: [0.72, 0.7, 0.66],
      s: [1.2, 1.14, 1.08],
      h: [0.3, 0.16, 0.08],
      t: [0.95, 0.96, 0.94],
    };
  const hold = (m, p) => at(m, p);
  // turns the tilt wheel while the mixer pours, then shovels sand from the big bag into the drum
  function mixman(t, hs) {
    const p = [2.98, 1.34],
      WH = [MIX[0] + 0.02, MIX[1] - 0.6, MIX[2]],
      SH = [11.0, 40.6],
      N = 9,
      on = ramp(t, 9.6, 10.8) * (1 - ramp(t, 41.0, 42.2)),
      L = [];
    const u = clamp((t - SH[0]) / (SH[1] - SH[0]), 0, 0.99999) * N,
      c = u % 1,
      go = ramp(c, 0.06, 0.2) * 1,
      lift_ = ramp(c, 0.26, 0.52),
      turn = ramp(c, 0.3, 0.58),
      tilt = ramp(c, 0.6, 0.7) * (1 - ramp(c, 0.74, 0.84)),
      home = ramp(c, 0.78, 0.99),
      a = turn * (1 - home),
      up = lift_ * (1 - home),
      dip = go * (1 - lift_);
    // the blade: in the sand, then up at the mouth of the drum; the grip follows on the near side
    const A = [3.62, 1.06, 0.8 - 0.16 * dip],
      Bk = [2.8, 2.02, 1.46],
      blade = m3(A, Bk, a);
    blade[2] = lerp(A[2], Bk[2], up) + 0.1 * Math.sin(a * Math.PI);
    const ga = [2.72, 1.44, 1.1 + 0.08 * dip],
      gb = [3.06, 1.16, 1.16],
      grip = m3(ga, gb, a);
    const M = chain(aim(grip, blade, [0.01, 0.02, 1]), RX(tilt * 2.2)),
      h = lerp(-0.3, H + 0.05, a);
    const w = WH,
      ang = -hs.pour * 2.6,
      wl = [w[0] - 0.13, w[1] - 0.02, w[2] + 0.1 * Math.cos(ang)],
      wr = [w[0] + 0.15, w[1] - 0.02, w[2] - 0.08 * Math.cos(ang) + 0.03],
      sL = hold(M, [0.1, 0, 0.02]),
      sR = hold(M, [0.58, 0, 0.02]); // left at the grip, right down the shaft
    const face = lerp(H, h, on),
      body = man(
        {
          p,
          h: face,
          lean: lerp(0.1, 0.16 + 0.22 * dip, on),
          hands: on < 0.02 ? [wl, wr] : on > 0.98 ? [sL, sR] : [m3(wl, sL, on), m3(wr, sR, on)],
          nod: 0.22,
          yaw: 0,
          low: 0.12 * dip * on,
        },
        MIXM,
        "vestO",
      );
    L.push(...body.L);
    const rest = chain(T(3.42, 1.62, 1.03), RY(1.35)); // the shovel leans on the mixer when it is not used
    if (on > 0.5) {
      L.push(["shovel", chain(K1, M)]);
      if (c > 0.2 && c < 0.72) L.push(["shsand", chain(K1, M)]);
    } else L.push(["shovel", chain(K1, rest)]);
    return { L, blob: body.blob };
  }
  // up on the slab: waits for the tub, tips it into the trough, checks a prop
  const DP = plan([
    { stay: 15.2, face: -H, tag: "wait" },
    { stay: 8.4, face: -H, tag: "tip" },
    {
      go: [
        [0.72, 3.02],
        [0.78, 3.6],
        [0.72, 4.28],
      ],
      v: 0.8,
      tag: "go",
    },
    { stay: 9, face: H + 0.1, tag: "prop" },
    {
      go: [
        [0.72, 4.28],
        [0.78, 3.6],
        [0.72, 3.02],
      ],
      v: 0.8,
      tag: "go",
    },
    { stay: 1, face: -H, tag: "end" },
  ]);
  const fillUp = (pl, list, i) => {
    list[i].stay += ALL - pl.all;
    return plan(list);
  };
  const DLIST = [
      { stay: 15.2, face: -H, tag: "wait" },
      { stay: 8.4, face: -H, tag: "tip" },
      {
        go: [
          [0.72, 3.02],
          [0.8, 3.5],
          [0.74, 4.22],
        ],
        v: 0.8,
        tag: "go",
      },
      { stay: 9, face: H, tag: "prop" },
      {
        go: [
          [0.74, 4.22],
          [0.8, 3.5],
          [0.72, 3.02],
        ],
        v: 0.8,
        tag: "go",
      },
      { stay: 1, face: -H, tag: "end" },
    ],
    DK = fillUp(DP, DLIST, 5);
  const walker = (a, t, look, vest, z) => {
    const R = P.person(a.p, a.h, a.s, a.go, t, {
      look: a.o.go ? 0 : 0.2 * Math.sin(t * 0.8) * a.near,
    });
    const L = R.L.map((q) => [q[0], chain(K1, T(0, 0, z || 0), q[1]), 0, look]);
    L.push(
      [vest, chain(K1, T(0, 0, z || 0), R.L[0][1]), 0, look],
      ["phard", chain(K1, T(0, 0, z || 0), R.L[3][1], HAT), 0, look],
    );
    return { L, R, blob: [a.p[0] * k, a.p[1] * k, 0.33 * k, 0.28 * k, a.h, 0.5] };
  };
  function deckman(t, hs) {
    const a = DK.at(t),
      o = a.o,
      u = a.u;
    if (o.go) return walker(a, t, DECK, "vestY", F1);
    let hands = null,
      lean = 0,
      nod = 0.1,
      yaw = 0;
    const G = chain(T(a.p[0], a.p[1], F1), RZ(a.h)),
      idle = [at(G, [0.1, 0.24, 0.82]), at(G, [0.1, -0.24, 0.82])];
    if (o.tag === "wait") {
      const s = ramp(u, 7.6, 8.6) * (1 - ramp(u, 13.6, 14.6)),
        w = u * 5;
      hands = [
        idle[0],
        m3(
          idle[1],
          at(G, [0.4 + 0.05 * Math.cos(w), -0.34 + 0.1 * Math.cos(w), 1.42 + 0.1 * Math.sin(w)]),
          s,
        ),
      ];
      nod = 0.1 + 0.28 * ramp(u, 5, 7) * (1 - ramp(u, 11, 15));
      yaw = 0.55 * ramp(u, 5, 7) * (1 - ramp(u, 12, 15));
    }
    if (o.tag === "tip") {
      const s = ramp(u, 1.2, 2.2) * (1 - ramp(u, 6.5, 7.5)),
        q = [hs.x, TUB[1], hs.z + 0.27],
        ca = Math.cos(1.75 * hs.tip),
        sa = Math.sin(1.75 * hs.tip),
        rim = (x, y) => [q[0] + x * ca - 0.17 * sa, q[1] + y, q[2] + 0.17 * ca + x * sa];
      hands = [m3(idle[0], rim(0.22, 0.27), s), m3(idle[1], rim(-0.18, 0.29), s)];
      lean = 0.3 * s;
      nod = 0.3;
    }
    if (o.tag === "prop") {
      const s = ramp(u, 0.5, 1.4) * (1 - ramp(u, o.dur - 1.3, o.dur - 0.4)),
        w = Math.sin(u * 2.4) * 0.8,
        c = [0.62, 4.75, F1 + 1.36];
      hands = [
        m3(idle[0], [c[0] - 0.08 * Math.cos(w), c[1] - 0.07 + 0.06 * Math.sin(w), c[2] + 0.03], s),
        m3(idle[1], [c[0] + 0.08 * Math.cos(w), c[1] - 0.07 - 0.06 * Math.sin(w), c[2] - 0.02], s),
      ];
      lean = 0.08 * s;
      nod = -0.05;
    }
    return man({ p: a.p, z: F1, h: a.h, hands: hands || idle, lean, nod, yaw }, DECK, "vestY");
  }
  // ties the steel mat, three crossings further each time
  const TX = [3.62, 4.18, 4.74],
    TLIST = [],
    TYP = (() => {
      TX.concat([TX[1]]).forEach((x, i, A) => {
        TLIST.push(
          { stay: 8.6, face: -H, tag: "tie" },
          {
            go: [
              [x, 5.02],
              [(x + A[(i + 1) % 4]) / 2, 5.05],
              [A[(i + 1) % 4], 5.02],
            ],
            v: 0.5,
            face: -H,
          },
        );
      });
      const all = plan(TLIST).all;
      TLIST.forEach((q) => {
        if (q.stay) q.stay += (ALL - all) / 4;
      });
      return plan(TLIST);
    })();
  function tier(t) {
    const a = TYP.at(t),
      o = a.o,
      u = a.u;
    if (o.go) {
      const w = walker(a, t, TIE, "vestO", 0.03),
        f = w.L.find((q) => q[0] === "pfore" && q[1][5] * 0 === 0);
      void f;
      return w;
    }
    const low = ramp(u, 0.3, 1.3) * (1 - ramp(u, o.dur - 1.2, o.dur - 0.2)),
      n = Math.floor(clamp((u - 1.5) / 2.0, 0, 2.99)),
      v = clamp((u - 1.5) / 2.0 - n, 0, 1),
      px = (i) => [-0.17, 0, 0.17][i],
      cx = a.p[0] + lerp(px(n), px(Math.min(2, n + 1)), ramp(v, 0.78, 1)),
      cy = 4.36,
      w = u * 9,
      tie = ramp(v, 0.1, 0.25) * (1 - ramp(v, 0.65, 0.8)),
      G = chain(T(a.p[0], a.p[1], 0.03), RZ(a.h)),
      idle = [at(G, [0.1, 0.24, 0.82]), at(G, [0.1, -0.24, 0.82])];
    const r = [
        cx - 0.05 + 0.015 * Math.cos(w) * tie,
        cy + 0.02,
        0.2 + 0.015 * Math.sin(w) * tie + 0.1 * (1 - tie),
      ],
      l = [cx + 0.12, cy + 0.06, 0.14 + 0.03 * (1 - tie)],
      q = man(
        {
          p: a.p,
          z: 0.03,
          h: a.h,
          low,
          lean: 0.72 * low,
          nod: 0.15 + 0.1 * low,
          hands: [m3(idle[0], l, low), m3(idle[1], r, low)],
        },
        TIE,
        "vestO",
      ),
      hand = q.L.filter((x) => x[0] === "pfore")[1];
    if (low > 0.5) q.L.push(["nips", chain(hand[1], T(0.36, 0, 0), RY(-0.3), RX(w * 0.5 * tie))]);
    return q;
  }
  // drives the dumper from a box on the belt, and shows the way with one arm
  function banks(t, dq) {
    const p = [9.62, 5.22],
      to = Math.atan2(dq.p[1] - p[1], dq.p[0] - p[0]),
      T0 = (x) => {
        const q = haul(mod(x)).p;
        return Math.atan2(q[1] - p[1], q[0] - p[0]);
      };
    let h = 0,
      c0 = 0;
    for (let i = -4; i <= 4; i++) {
      h += T0(t + i * 0.12);
      c0++;
    }
    h /= c0;
    void to;
    const drive = clamp(
        ramp(t, GO - 0.8, GO) * (1 - ramp(t, GO + 2 * TF + TIP, GO + 2 * TF + TIP + 0.8)),
        0,
        1,
      ),
      s =
        (1 - drive) *
        (ramp(t, 0.3, 1.0) * (1 - ramp(t, 3.6, 4.4)) +
          ramp(t, 9.8, 10.6) * (1 - ramp(t, 13.2, 14)) +
          ramp(t, 19.4, 20.2) * (1 - ramp(t, 22, 22.8))),
      G = chain(T(p[0], p[1], 0), RZ(h)),
      w = ((t * TAU) / ALL) * 40,
      box = chain(G, T(0.27, 0, 1.06), RY(-0.25));
    const L = at(box, [-0.01, 0.075, 0.1]),
      R = at(box, [-0.01 + 0.02 * Math.sin(t * 5) * drive, -0.075, 0.1]),
      sig = at(G, [
        0.34 + 0.03 * Math.cos(w),
        -0.4 - 0.04 * Math.sin(w),
        1.62 + 0.07 * Math.sin(w),
      ]),
      q = man(
        {
          p,
          h,
          hands: [L, m3(R, sig, s)],
          nod: 0.12 * drive,
          yaw: 0.12 * Math.sin(((t * TAU) / ALL) * 5),
        },
        BANK,
        "vestO",
      );
    q.L.push(["radio", chain(K1, box)]);
    return q;
  }
  // measures with a prism on a pole; the instrument on the tripod turns after it by itself
  const TRI = [8.05, 0.98],
    SP = [
      [4.75, 2.35],
      [6.45, 1.75],
      [9.35, 2.05],
    ],
    POFF = [0.34, -0.2],
    stand = (s, h) => [
      s[0] - POFF[0] * Math.cos(h) + POFF[1] * Math.sin(h),
      s[1] - POFF[0] * Math.sin(h) - POFF[1] * Math.cos(h),
    ],
    HS = [0.0, -0.35, 0.1],
    ST = SP.map((s, i) => stand(s, HS[i])),
    SLIST = [
      { stay: 6, face: HS[0], tag: "m" },
      { go: [ST[0], [5.3, 2.35], [5.75, 2.1], ST[1]], v: 0.95 },
      { stay: 6, face: HS[1], tag: "m" },
      { go: [ST[1], [7.1, 2.3], [8.1, 2.4], ST[2]], v: 0.95 },
      { stay: 6, face: HS[2], tag: "m" },
      { go: [ST[2], [8.3, 2.55], [6.6, 2.7], [5.0, 2.72], [4.15, 2.6], ST[0]], v: 0.95 },
    ],
    SPL = (() => {
      const all = plan(SLIST).all;
      SLIST.forEach((q) => {
        if (q.stay) q.stay += (ALL - all) / 3;
      });
      return plan(SLIST);
    })(),
    SOFF = 18.5;
  function survey(t) {
    const a = SPL.at(t + SOFF),
      o = a.o,
      G = chain(T(a.p[0], a.p[1], 0), RZ(a.h)),
      carry = o.go ? Math.min(ramp(a.u, 0.1, 0.6), 1 - ramp(a.u, o.dur - 0.5, o.dur - 0.02)) : 0,
      base = at(G, [POFF[0], POFF[1], 0.1 * carry]),
      m = chain(T(...base), RZ(a.h), RY(-0.05 * carry)),
      w = walker(a, t, SURV, "vestY"),
      B = w.R.L[0][1],
      arm = (e, q) => {
        const sh = at(B, [0, e * 0.155, 0.405]),
          l = limb(sh, q, 0.275, 0.325, at(RZ(a.h), [-0.35, e * 0.5, -0.75]));
        return [l[0], e > 0 ? chain(l[1], FLIP) : l[1]];
      };
    const R = arm(-1, at(m, [-0.03, 0.0, 1.12])),
      near = o.go ? 0 : a.near,
      L = w.L,
      idx = (n, i) => L.map((q, j) => (q[0] === n ? j : -1)).filter((j) => j >= 0)[i];
    L[idx("parm", 1)] = ["parm", chain(K1, R[0]), 0, SURV];
    L[idx("pfore", 1)] = ["pfore", chain(K1, R[1]), 0, SURV]; // left hand taps the screen on the pole while measuring
    if (near > 0.02) {
      const f = at(B, [0.12, 0.2, -0.12]),
        q = arm(1, m3(f, at(m, [-0.1, 0.03 + 0.02 * Math.sin(t * 4), 1.25]), near));
      L[idx("parm", 0)] = ["parm", chain(K1, q[0]), 0, SURV];
      L[idx("pfore", 0)] = ["pfore", chain(K1, q[1]), 0, SURV];
    }
    L.push(["pole", chain(K1, m)]);
    const pr = at(m, [0, 0, 1.93]);
    L.push([
      "tshead",
      chain(K1, T(TRI[0], TRI[1], 1.325), RZ(Math.atan2(pr[1] - TRI[1], pr[0] - TRI[0]))),
    ]);
    return { L, blob: w.blob };
  }

  const AWAY = [1e3, 1e3, -1e3],
    gone = { digger: AWAY, digshade: AWAY, mixshade: AWAY, drum: AWAY, tub: AWAY, tshead: AWAY }; // these stand still in the scan; while the place is live the moving ones take over
  function cast(t0) {
    const t = mod(t0),
      d = dig(t),
      u = dumper(t, d),
      h = hoist(t),
      P_ = [mixman(t, h), tier(t), banks(t, u.q), survey(t)],
      top = deckman(t, h);
    return {
      L: d.L.concat(driver(d, t), u.L, h.L, top.L, ...P_.map((q) => q.L)),
      blobs: [
        [DIG[0] * k, DIG[1] * k, 1.5 * k, 1.2 * k, Math.PI, 1],
        u.blob,
        ...P_.map((q) => q.blob),
        [TUB[0] * k, TUB[1] * k, 0.4 * k, 0.4 * k, 0, 0.55 * (1 - ramp(h.up, 0, 0.3))],
      ],
      move: gone,
      all: ALL,
    };
  }
  const K = (p) => p.map((x) => x * k);
  P.define({
    name: "construction",
    dir: "construction/",
    k,
    lamp: K([6.2, 5.0, 4.3]),
    sun: [0.78, 0.14],
    eyes: [
      {
        n: "Gate camera",
        eye: K([6.8, 9.35, 5.5]),
        to: K([5.7, 2.9, 0]),
        fov: 1.22,
        asp: 1.5,
        under: [
          [158, 140, 118],
          [40, 38, 44],
        ],
      },
      {
        n: "Scaffold camera",
        eye: K([2.2, 4.2, 5.45]),
        to: K([8.9, 5.0, 0]),
        fov: 1.16,
        asp: 1.5,
        under: [
          [158, 140, 118],
          [40, 38, 44],
        ],
      },
    ],
    sense: [
      { at: K([5.75, 5.35, 0.06]) },
      { at: K([10.55, 9.545, 2.3]), puck: 0 },
      { at: K([2.14, 4.25, 5.52]) },
    ],
    read: (t, e) => {
      const w = Math.sin(t * 0.7);
      return [
        (74.6 - 5.8 * e + 0.1 * w).toFixed(1) + " °F",
        Math.round(76 - 17 * e + 2.2 * Math.sin(t * 1.1) + 1.4 * Math.sin(t * 2.7)) + " dB",
        (7.4 - 2.9 * e + 0.8 * Math.sin(t * 0.9) + 0.3 * Math.sin(t * 2.3)).toFixed(1) + " mph",
      ];
    },
    walk: {
      eye: path([
        [4.35, 0.7, 0.56],
        [3.3, 0.78, 0.56],
        [2.2, 0.85, 0.56],
        [1.45, 0.95, 0.56],
        [2.0, 1.05, 0.56],
        [3.0, 1.1, 0.56],
        [3.75, 1.75, 0.56],
        [3.3, 0.95, 0.56],
      ]),
      to: path([
        [4.3, 2.6, 0.5],
        [2.9, 3.4, 0.7],
        [0.4, 1.5, 0.8],
        [0.3, 2.6, 0.9],
        [1.4, 4.4, 0.6],
        [3.4, 3.8, 1.0],
        [3.4, 3.9, 1.0],
        [1.4, 2.4, 0.4],
      ]),
    },
    close: {
      x: [2.3, 3.8],
      z: [1.45, 0.32],
      y: 3.2,
      stand: 2.15,
      az: -0.3,
      el: 0.2,
      d: 3.7,
      to: [3.05, 3.2, 0.72],
      full: [3.15, 3.3, 0.8],
    },
    four: { az: 0.85, el: 0.42, d: 7.2, to: [2.45, 2.15, 0.72] },
    cast,
    walls: ["building", "jib"],
    skin: [0.5, 0.06],
    sim: {
      flat: ["shell", "digshade", "mixshade", "jib"],
      fixed: [
        "shell",
        "building",
        "jib",
        "edge2",
        "scaffold",
        "cabins",
        "stairs",
        "trench",
        "mat",
        "digger",
        "heap",
        "genset",
        "skip",
      ],
      group: { tripod: ["tshead"], mixer: ["drum", "tub"] },
      basket: "offcuts",
      drop: 0.3,
      rest: 0.13,
      stand: 0.36,
      toySize: 1,
      toys: [
        ["toywood", [2.2, 0.9, 0.013]],
        ["toybar", [3.4, 0.95, 0.015]],
        ["toypipe", [3.55, 1.65, 0.032]],
      ],
      parcel: [1.95, 0.88, 0.115 * k * 1.5],
      goal: [3.45, 2.05, 0.115 * k * 1.5],
      stops: ["digger", "mat", "heap", "cabins"],
      size: { clean: 2.2, tidy: 1.5, look: 1.6, carry: 1.5 },
      sweeper: "sweeper",
      box: "blockbox",
      start: {
        carry: [4.55, 0.95, 2.9],
        held: [2.95, 0.8, 1.2],
        tidy: [3.6, 0.72, 2.6],
        look: [4.6, 0.85, 2.4],
        clean: [3.6, 0.2, Math.PI],
      },
      jobs: {
        clean: "Clear the ground",
        tidy: "Sort the offcuts",
        look: "Inspect the site",
        carry: "Carry a block box",
      },
      block: { part: "offcuts", by: [0.44, -0.74], lift: 0.4 },
    },
    days: ["March", "July", "Today"],
  });
  P.construction = { ALL, dig, haul, cast, KEYS, SPL, TYP, DK };
})();
