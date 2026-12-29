// The store: a small neighbourhood grocery. What moves in it, and what the page needs to know about it.
(function () {
  "use strict";
  const P = window.Place,
    { T, RZ, RX, RY, chain, plan, person, fitAll, SK } = P,
    k = 0.52,
    PI = Math.PI,
    H = PI / 2;
  // everything below is thought out in metres; the page works in its own units
  const u = (p) => p.map((x) => x * k),
    clamp = (x, a, b) => Math.min(b, Math.max(a, x)),
    smooth = (x) => {
      x = clamp(x, 0, 1);
      return x * x * (3 - 2 * x);
    },
    mix = (a, b, t) => a.map((x, i) => x + (b[i] - x) * t);
  const ramp = (t, a, b) => smooth((t - a) / (b - a)),
    pulse = (t, a, b, r) => Math.min(ramp(t, a, a + r), 1 - ramp(t, b - r, b));
  const ALL = 44;
  // a day's steps, stretched so that everybody is back where they began after ALL seconds. The step marked rest takes up what is left.
  const day = (steps) => {
    const list = steps.map((q) => {
        const o = Object.assign({}, q);
        if (o.go) {
          o.go = o.go.map(u);
          o.v = (o.v || 1.1) * k;
        }
        return o;
      }),
      first = plan(list, k),
      r = list.find((q) => q.rest) || list[0];
    r.stay += ALL - first.all;
    if (r.stay < 0.3) console.warn("store: a day is too long by", (0.3 - r.stay).toFixed(1));
    const pl = plan(list, k);
    let t = 0;
    pl.from = list.map((q) => {
      const a = t;
      t += q.go ? pl.at(a + 0.001).o.dur : q.stay;
      return a;
    });
    return pl;
  };

  // ---- arms that reach a point: replaces the arm on one side (1 left, -1 right) of a person's parts, all in metres
  const inv = (m, p) => {
    const d = [p[0] - m[12], p[1] - m[13], p[2] - m[14]];
    return [0, 4, 8].map((c) => m[c] * d[0] + m[c + 1] * d[1] + m[c + 2] * d[2]);
  };
  const at = (m, p) =>
    [0, 1, 2].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r]);
  function reach(L, side, to, w) {
    // w: 0 the arm hangs as before, 1 the hand is at the point. Gives back the palm.
    const i = side > 0 ? 7 : 12,
      B = L[0][1],
      sh = [0, side * 0.155, 0.405],
      F = L[i + 1][1],
      free = inv(B, at(F, [0.285, 0, 0])),
      want = inv(B, to),
      q = mix(free, want, w),
      d = [q[0] - sh[0], q[1] - sh[1], q[2] - sh[2]],
      a = 0.275,
      b = 0.285,
      R = Math.hypot(d[0], d[1]),
      yaw = Math.atan2(d[1], Math.max(d[0], 0.04)),
      D = clamp(Math.hypot(R, d[2]), 0.12, a + b - 0.004),
      g = Math.atan2(d[2], R),
      e = Math.acos(clamp((a * a + D * D - b * b) / (2 * a * D), -1, 1)),
      t = g - e,
      ex = a * Math.cos(t),
      ez = a * Math.sin(t),
      f = Math.atan2(D * Math.sin(g) - ez, D * Math.cos(g) - ex);
    if (w <= 0) return at(F, [0.285, 0, 0]);
    const S = chain(B, T(...sh), RZ(yaw)),
      fo = chain(
        S,
        T(ex, 0, ez),
        RY(-f),
        side > 0 ? new Float32Array([1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]) : RZ(0),
      );
    L[i] = ["parm", chain(S, RY(-t)), 0, L[i][3]];
    L[i + 1] = ["pfore", fo, 0, L[i + 1][3]];
    return at(fo, [0.3, 0, -0.03]);
  }
  // where somebody is on their plan, in metres
  const pose = (pl, t) => {
    const a = pl.at(t);
    return {
      p: [a.p[0] / k, a.p[1] / k],
      h: a.h,
      s: a.s / k,
      go: a.go,
      o: a.o,
      u: a.u,
      near: a.near,
      i: pl.seg(t),
    };
  };
  const body = (q, t, look, o) => {
    const r = person(q.p, q.h, q.s, q.go, t, o);
    return { L: r.L.map((x) => [x[0], x[1], 0, look]), blob: r.blob };
  };
  const put = (L) => L.map((q) => [q[0], chain(SK(k), q[1]), q[2] || 0, q[3]]); // metres to page
  const spot = (b) => [b[0] * k, b[1] * k, b[2] * k, b[3] * k, b[4], b[5]];

  // ---- the trolley: rolls ahead of whoever pushes it, stands still while they reach for something
  const HANDLE = 0.47;
  function trolley(p, h, s) {
    const M = chain(T(p[0], p[1], 0), RZ(h), T(HANDLE, 0, 0)),
      L = [
        ["trolley", M],
        ["tload", M],
      ];
    [
      [0.12, 0.23],
      [0.12, -0.23],
      [0.84, 0.18],
      [0.84, -0.18],
    ].forEach(([x, y]) => {
      const c = chain(M, T(x, y, 0));
      L.push(["caster", c], ["cwheel", chain(c, T(-0.012, 0, 0.055), RY(s / 0.055))]);
    });
    return {
      M,
      L,
      blob: [
        p[0] + Math.cos(h) * (HANDLE + 0.5),
        p[1] + Math.sin(h) * (HANDLE + 0.5),
        0.52,
        0.29,
        h,
        0.5,
      ],
    };
  }

  // ---- who is in the store
  const LOOKS = {
    mia: {
      a: [0.83, 0.36, 0.24],
      b: [0.93, 0.84, 0.7],
      c: [1.15, 1.1, 1.0],
      s: [1.28, 1.36, 1.42],
      h: [0.42, 0.22, 0.11],
    },
    sam: {
      a: [0.16, 0.4, 0.42],
      b: [0.9, 0.92, 0.86],
      c: [1.9, 1.7, 1.25],
      s: [0.62, 0.56, 0.52],
      h: [0.05, 0.045, 0.05],
    },
    lee: {
      a: [0.93, 0.7, 0.25],
      b: [0.98, 0.95, 0.88],
      c: [0.62, 0.66, 0.74],
      s: [1.12, 1.12, 1.05],
      h: [0.1, 0.08, 0.08],
    },
    kim: {
      a: [0.9, 0.88, 0.82],
      b: [0.82, 0.8, 0.74],
      c: [0.6, 0.62, 0.62],
      s: [0.92, 0.86, 0.82],
      h: [0.6, 0.58, 0.56],
    },
  };
  const HND = [6.05, 1.48],
    TILL = [6.74, 1.66],
    COLD = [5.1, 7.4],
    TINS = [6.2, 5.2];
  // Mia pushes a trolley: takes two things to the counter, pays, then goes round the shelves for milk and a box of cereal
  const MIA = day([
    { stay: 1.9, face: H },
    { go: [HND, [6.4, 1.55], TILL], v: 0.85 },
    { stay: 4.6, face: 0, rest: 1 },
    { go: [TILL, [6.4, 1.55], HND], v: 0.85 },
    { stay: 0.9, face: H },
    {
      go: [
        HND,
        [5.95, 1.8],
        [5.4, 2.15],
        [4.4, 2.5],
        [3.65, 3.3],
        [3.5, 4.3],
        [3.5, 5.8],
        [3.52, 6.35],
        [3.85, 6.95],
        [4.45, 7.3],
        COLD,
      ],
      v: 1.12,
    },
    { stay: 4.2, face: H },
    { stay: 0.8, face: 0 },
    {
      go: [COLD, [7.0, 7.4], [8.0, 7.15], [8.55, 6.7], [8.72, 5.9], [8.4, 5.35], [7.6, 5.14], TINS],
      v: 1.12,
    },
    { stay: 4.2, face: H },
    { stay: 0.8, face: PI },
    {
      go: [
        TINS,
        [4.75, 5.12],
        [4.05, 4.9],
        [3.6, 4.2],
        [3.5, 3.0],
        [3.7, 1.9],
        [4.25, 1.15],
        [4.95, 0.85],
        [5.5, 0.82],
        [5.88, 1.02],
        HND,
      ],
      v: 1.12,
    },
  ]);
  // Sam has a basket on the arm: looks at the fruit, then at the bread, then at the flowers
  const FR1 = [1.13, 5.05],
    FR2 = [1.13, 5.95],
    LOAF = [1.42, 7.86],
    ROSE = [1.16, 3.5];
  const SAM = day([
    { stay: 5.2, face: 0 },
    { go: [FR1, [1.02, 5.5], FR2], v: 0.6 },
    { stay: 5, face: 0, rest: 1 },
    { go: [FR2, [1.0, 6.7], LOAF], v: 0.85 },
    { stay: 4.8, face: H },
    {
      go: [
        LOAF,
        [2.3, 7.35],
        [3.05, 6.9],
        [3.4, 6.2],
        [3.4, 4.6],
        [3.1, 3.5],
        [2.4, 3.05],
        [1.7, 3.15],
        ROSE,
      ],
      v: 0.9,
    },
    { stay: 3.4, face: PI + 0.1 },
    { go: [ROSE, [1.05, 4.2], FR1], v: 0.7 },
  ]);
  // Lee comes in from the street for one jar, pays and goes out again
  const OUT = [-0.42, 3.62],
    JAR = [5.45, 2.98],
    PAY = [6.74, 1.78];
  const LEE = day([
    { stay: 11.5, face: -H },
    { go: [OUT, [-0.42, 2.75], [-0.1, 2.45], [1.0, 2.44], [3.0, 2.55], [4.6, 2.75], JAR], v: 1.15 },
    { stay: 3, face: H },
    { go: [JAR, [5.9, 2.65], [6.45, 2.15], PAY], v: 1.1 },
    { stay: 5.2, face: 0 },
    {
      go: [PAY, [6.2, 1.55], [4.6, 1.7], [2.6, 2.35], [1.0, 2.5], [-0.1, 2.5], [-0.42, 2.8], OUT],
      v: 1.15,
    },
    { stay: 3, face: -H, rest: 1 },
  ]);
  // the shopkeeper stands behind the counter
  const KIM = [8.06, 1.98];
  // the cleaning robot goes up and down in front of the shelves and between them, when nobody is there
  const E1 = [4.75, 2.97],
    E2 = [4.95, 5.06];
  const BOT = day([
    { stay: 0.6, face: PI, rest: 1 },
    { go: [[8.45, 5.0], [7.4, 5.06], E2], v: 0.42 },
    { stay: 1.6, face: 0 },
    { go: [E2, [7.6, 5.06], [8.5, 4.7], [8.55, 3.7], [8.2, 3.08], [7.4, 2.98], E1], v: 0.5 },
    { stay: 1.6, face: 0 },
    { go: [E1, [7.4, 3.08], [8.2, 3.12], [8.62, 3.6], [8.7, 4.4], [8.45, 5.0]], v: 0.5 },
  ]);

  // the door slides aside for whoever comes near it
  const door = (p) => {
    const d = Math.hypot(p[0] * (p[0] < 0 ? 1.2 : 0.8), (p[1] - 2.47) * 1.9);
    return 1 - smooth((d - 0.95) / 0.85);
  };

  function cast(t) {
    t = ((t % ALL) + ALL) % ALL;
    const L = [],
      blobs = [],
      add = (l) => L.push(...put(l)),
      mark = (b) => blobs.push(spot(b));
    // --- Mia and the trolley. She lets go of it while she is at the counter
    const m = pose(MIA, t),
      F = MIA.from,
      seg = m.i,
      ts = t - F[seg],
      roll = seg === 5 || seg === 8 || seg === 11,
      base =
        seg < 5
          ? { p: HND, h: H }
          : seg < 8 && !roll
            ? { p: COLD, h: 0 }
            : !roll
              ? { p: TINS, h: PI }
              : { p: m.p, h: m.h },
      C = trolley(base.p, base.h, roll ? m.s : pose(MIA, F[seg < 5 ? 0 : seg < 8 ? 6 : 9]).s);
    const hold = roll
      ? 1
      : [7, 10, 4].includes(seg)
        ? ramp(ts, 0.3, 0.8)
        : [0, 6, 9].includes(seg)
          ? 1 - ramp(ts, 0, 0.5)
          : 0;
    const mb = body(m, t, LOOKS.mia, {
        push: roll
          ? 0.55
          : Math.max(
              0.55 * hold,
              seg === 0
                ? 0.55 * pulse(ts, 0, 1.9, 0.5)
                : seg === 2
                  ? 0.7 * pulse(ts, 0.2, 1.6, 0.5)
                  : 0,
            ),
        nod: roll ? 0.05 : 0.14,
        look: roll ? 0.22 * Math.sin(t * 0.7) : 0,
      }),
      grip = [1, -1].map((e) => at(C.M, [0, e * 0.19, 1.045]));
    const milkAt = at(C.M, [0.24, -0.12, 0.84]),
      boxAt = at(C.M, [0.24, 0.09, 0.87]),
      arms = [1, -1].map((e, i) => [grip[i], hold]),
      near = [1, -1].map((e) => at(mb.L[0][1], [0.36, e * 0.13, 0.12])),
      LAY = [
        [7.33, 1.8, 1.012],
        [7.33, 1.52, 1.012],
      ];
    let milk = null,
      box = null,
      laid = -1;
    if (seg === 0) {
      const a = ramp(ts, 0.2, 0.9),
        b = ramp(ts, 1.1, 1.9);
      arms.forEach((q, i) => {
        const from = i ? milkAt : boxAt;
        q[0] =
          b > 0
            ? mix(from, near[i], b)
            : mix(grip[i], [from[0], from[1], from[2] + 0.04 * (1 - a)], a);
        q[1] = 1;
      });
      milk = ts > 1.0 ? "hand" : milkAt;
      box = ts > 1.0 ? "hand" : boxAt;
    }
    if (seg === 1) {
      arms.forEach((q, i) => {
        q[0] = near[i];
        q[1] = 1;
      });
      milk = box = "hand";
    }
    if (seg === 2) {
      const a = ramp(ts, 0.5, 1.3),
        b = ramp(ts, 1.5, 2.2);
      arms.forEach((q, i) => {
        const l = [LAY[i][0], LAY[i][1], LAY[i][2] + 0.1 * Math.sin(PI * a)];
        q[0] = a < 1 ? mix(near[i], l, a) : [LAY[i][0], LAY[i][1], 1.06];
        q[1] = 1 - b;
      });
      if (ts < 1.4) milk = box = "hand";
      else laid = ts - 1.4;
      const c = pulse(ts, 2.6, 4.6, 0.7);
      if (c > 0) {
        arms[0] = [[7.2, 2.24, 1.03], c];
      }
    }
    if (seg === 3) laid = MIA.from[3] - MIA.from[2] - 1.4 + ts;
    if (seg === 4) laid = MIA.from[4] - MIA.from[2] - 1.4 + ts;
    if (seg === 5) laid = MIA.from[5] - MIA.from[2] - 1.4 + ts;
    const fetch = (i, shelf, place) => {
      const w = pulse(ts, 0.5, 4.0, 0.8),
        a = ramp(ts, 1.7, 2.7),
        b = ramp(ts, 2.7, 3.2),
        over = [place[0], place[1], place[2] + 0.2];
      let q = ts < 1.7 ? shelf : mix(shelf, over, a);
      if (ts >= 1.7 && b <= 0) q[1] -= 0.2 * Math.sin(PI * a);
      if (b > 0) q = mix(over, place, b);
      if (w >= hold) arms[i] = [q, w];
      return ts < 1.5 ? null : ts < 3.2 ? "hand" : place;
    };
    if (seg === 6) milk = fetch(1, [m.p[0] - 0.1, 7.96, 1.16], milkAt);
    if (seg === 9) box = fetch(0, [m.p[0] - 0.06, 5.74, 1.1], boxAt);
    if (seg > 6) milk = milkAt;
    if (seg > 9) box = boxAt;
    const palms = [1, -1].map((e, i) => reach(mb.L, e, arms[i][0], arms[i][1]));
    add(mb.L);
    add(C.L);
    mark(mb.blob);
    mark(C.blob);
    const thing = (n, p, h) => add([[n, chain(T(p[0], p[1], p[2]), RZ(h || 0))]]),
      mh = mb.L[0][1],
      mA = Math.atan2(mh[1], mh[0]);
    if (milk) thing("gmilk", milk === "hand" ? palms[1] : milk, milk === "hand" ? mA : base.h);
    if (box) thing("gbox", box === "hand" ? palms[0] : box, box === "hand" ? mA + H * 0 : base.h);
    // --- the counter: goods ride the belt, the shopkeeper draws them over the glass and drops them into the bag
    const bag = [7.6, 2.45],
      keep = { t: null, w: 0 },
      pass = (n, q, from, turn) => {
        // q: seconds since the thing was laid down, turn: when the shopkeeper takes it
        const belt = clamp(q, 0, 9) * 0.4,
          y = Math.min(from[1] + belt, turn > 2 && q < turn - 0.5 ? 1.84 : 2.09);
        if (q < turn) {
          const p = [
            from[0] + 0.07 * ramp(q, 0, 0.8),
            turn > 2 ? (q < turn - 0.5 ? y : 1.84 + 0.25 * ramp(q, turn - 0.5, turn)) : y,
            from[2],
          ];
          if (q > turn - 0.7) {
            keep.t = p;
            keep.w = Math.max(keep.w, turn > 2 ? 1 : ramp(q, turn - 0.7, turn));
          }
          return p;
        }
        const a = ramp(q, turn, turn + 0.6),
          b = ramp(q, turn + 0.6, turn + 1.4),
          c = ramp(q, turn + 1.4, turn + 1.8),
          s0 = [from[0] + 0.07, 2.09, from[2]],
          s1 = [7.55, 2.12, from[2] + 0.02],
          up = [bag[0], bag[1], 1.42];
        const p =
          c > 0 ? [bag[0], bag[1], 1.42 - 0.42 * c] : b > 0 ? mix(s1, up, b) : mix(s0, s1, a);
        if (q < turn + 2.2) {
          keep.t = [p[0], p[1], Math.max(p[2], b >= 1 ? 1.3 : 0)];
          keep.w = Math.max(keep.w, turn < 2 ? 1 : 1 - ramp(q, turn + 1.8, turn + 2.2));
        }
        return c >= 1 ? null : p;
      };
    if (laid >= 0) {
      const p1 = pass("gbox", laid, LAY[0], 0.9),
        p2 = pass("gmilk", laid, LAY[1], 3.1);
      if (p1) thing("gbox", p1, 0);
      if (p2) thing("gmilk", p2, 0);
    }
    // --- Lee and the jar
    const l = pose(LEE, t),
      G = LEE.from,
      ls = t - G[l.i],
      lb = body(l, t, LOOKS.lee, {
        nod: l.i === 4 ? 0.15 : 0,
        look: l.i === 4 ? 0.35 * pulse(ls, 1.5, 4.5, 0.6) : 0,
      });
    let jar = null,
      lw = 0,
      lt = [0, 0, 0];
    const carry = () => at(lb.L[0][1], [0.27, -0.16, 0.17]);
    if (l.i === 2) {
      const w = ramp(ls, 0.5, 1.3),
        a = ramp(ls, 1.7, 2.6);
      lt = mix([JAR[0] + 0.1, 3.5, 1.36], carry(), a);
      lw = w;
      if (ls > 1.5) jar = "hand";
    }
    if (l.i === 3) {
      lt = carry();
      lw = 1;
      jar = "hand";
    }
    if (l.i === 4) {
      const c = carry(),
        on = [7.33, 1.66, 0.985],
        off = [7.35, 1.98, 0.985];
      if (ls < 1.5) {
        lt = mix(c, on, ramp(ls, 0.6, 1.4));
        lw = 1;
        jar = "hand";
      } else if (ls < 3.7) {
        lt = ls < 2.2 ? on : off;
        lw = ls < 2.2 ? 1 - ramp(ls, 1.5, 2.1) : ramp(ls, 3.0, 3.7);
        const q = ls - 1.5;
        jar = [7.33 + 0.02 * ramp(q, 0, 0.8), 1.66 + 0.32 * ramp(q, 0, 0.8), 0.965];
        keep.t = [7.46, 2.02, 1.03];
        keep.w = Math.max(keep.w, pulse(ls, 1.9, 3.4, 0.5));
      } else {
        lt = mix(off, c, ramp(ls, 3.8, 4.7));
        lw = 1;
        jar = "hand";
      }
    }
    if (l.i === 5) {
      lt = carry();
      lw = 1;
      jar = "hand";
    }
    if (l.i === 5 && l.p[1] > 3.35) jar = null;
    if (l.i === 6) {
      lt = carry();
      lw = 0;
    }
    const lp = reach(lb.L, -1, lt, lw);
    if (!(l.p[0] < -0.3 && l.p[1] > 3.35)) add(lb.L);
    mark(lb.blob);
    if (jar) thing("gjar", jar === "hand" ? [lp[0], lp[1], lp[2] + 0.02] : jar, 0);
    // --- the shopkeeper
    const idle = 1 - Math.min(1, keep.w * 1.6),
      kb = body(
        { p: KIM, h: PI + 0.1 * Math.sin(t * TAU3) * idle - 0.2 * keep.w, s: 0, go: 0 },
        t,
        LOOKS.kim,
        { push: 0.5 * keep.w, nod: 0.12 + 0.1 * keep.w, look: 0.3 * Math.sin(t * TAU3 * 2) * idle },
      );
    const wipe = [7.72 + 0.06 * Math.cos(t * TAU3 * 14), 1.95 + 0.1 * Math.sin(t * TAU3 * 14), 0.9];
    reach(kb.L, 1, wipe, 0.94 * idle);
    if (keep.t) reach(kb.L, -1, keep.t, keep.w);
    kb.L.push(["apron", kb.L[0][1], 0, LOOKS.kim]);
    add(kb.L);
    mark(kb.blob);
    // --- Sam and the basket
    const s = pose(SAM, t),
      J = SAM.from,
      ss = t - J[s.i],
      fruit = s.i === 0 || s.i === 2,
      sb = body(s, t, LOOKS.sam, {
        push: fruit ? 0.75 * s.near : 0,
        nod: (fruit ? 0.3 : s.i === 6 ? 0.3 : 0.02) * s.near,
        look: s.go ? 0 : 0.12 * Math.sin(t * 0.9),
      }),
      B = sb.L[0][1],
      swing = s.go * 0.07 * Math.sin(s.s * 5.07);
    const arm = reach(sb.L, 1, at(B, [0.29, 0.22, 0.19]), 1),
      el = at(sb.L[8][1], [0.13, 0, 0]);
    add([
      ["hbasket", chain(T(el[0], el[1], el[2] - 0.038), RZ(s.h), RY(swing))],
      ["hloaf", chain(T(el[0], el[1], el[2] - 0.038), RZ(s.h), RY(swing))],
    ]);
    if (fruit) {
      const w = pulse(ss, 0.6, 4.6, 0.7),
        a = ramp(ss, 1.5, 2.2) * (1 - ramp(ss, 3.2, 3.9)),
        src = [s.p[0] + 0.43, s.p[1] - 0.13, 0.83],
        q = mix(src, at(B, [0.33, -0.05, 0.36]), a),
        h = reach(sb.L, -1, q, w);
      if (ss > 1.4 && ss < 4.0) thing("gapple", [h[0], h[1], h[2]], 0);
    }
    if (s.i === 4) {
      const w = pulse(ss, 0.6, 4.5, 0.8);
      reach(sb.L, -1, [s.p[0] + 0.06 + 0.16 * Math.sin((ss - 2.4) * 1.1), 8.4, 1.38], w);
    }
    if (s.i === 6) {
      const w = pulse(ss, 0.5, 3.0, 0.7);
      reach(sb.L, -1, [0.62, s.p[1] + 0.1, 0.98], w);
    }
    add(sb.L);
    mark(sb.blob);
    // --- the robot
    const b = pose(BOT, t),
      R = [b.p[0] * k, b.p[1] * k],
      M = chain(T(R[0], R[1], 0), RZ(b.h), SK(k * 1.45));
    L.push(["scrub", M]);
    blobs.push([R[0], R[1], 0.36 * k, 0.3 * k, b.h, 0.55]);
    return { move: { door: [0, -0.99 * k * door(l.p), 0] }, L, blobs, all: ALL };
  }
  const TAU3 = ((PI * 2) / ALL) * 3;

  P.define({
    name: "store",
    dir: "store/",
    k,
    lamp: [3.1, 2.3, 2.1],
    sun: [1, 0.17],
    eyes: [
      {
        n: "Door camera",
        eye: [0.16, 0.5, 2.3],
        to: [2.9, 2.5, 0.3],
        fov: 1.12,
        asp: 1.5,
        under: [
          [176, 170, 160],
          [52, 46, 44],
        ],
      },
      {
        n: "Aisle camera",
        eye: [4.6, 4.2, 2.5],
        to: [2.4, 1.65, 0.1],
        fov: 1.12,
        asp: 1.5,
        under: [
          [112, 140, 118],
          [34, 42, 38],
        ],
      },
    ],
    sense: [
      { at: [2.02, 4.15, 1.085] },
      { at: [0.012, 1.63, 1.36], puck: H },
      { at: [3.3, 1.82, 0.86] },
    ],
    read: (t, e) => {
      const w = Math.sin(t * 0.6);
      return [
        (38.2 + 0.12 * w - 0.3 * e).toFixed(1) + " °F",
        (e > 0.5 ? 2 : 3 + (Math.sin(t * 0.19) > 0.4 ? 1 : 0)) + " people",
        Math.round(92 - 6 * e - (t % 26) * 0.05) + "% stocked",
      ];
    },
    walk: {
      eye: P.path([
        [3.0, 0.7, 0.78],
        [1.95, 1.05, 0.8],
        [1.83, 2.5, 0.8],
        [2.25, 3.72, 0.82],
        [4.2, 3.84, 0.84],
        [4.66, 3.2, 0.84],
        [3.95, 2.64, 0.84],
        [2.35, 2.62, 0.82],
      ]),
      to: P.path([
        [3.75, 1.6, 0.4],
        [0.1, 1.7, 0.8],
        [0.5, 3.0, 0.5],
        [1.0, 4.5, 0.7],
        [3.9, 4.5, 0.7],
        [3.8, 3.0, 0.5],
        [2.6, 2.9, 0.5],
        [1.0, 1.9, 0.5],
      ]),
    },
    close: {
      x: [2.45, 3.6],
      z: [0.86, 0.12],
      y: 1.84,
      stand: 0.85,
      az: -0.3,
      el: 0.2,
      d: 3.1,
      to: [3.1, 1.9, 0.5],
      full: [3.2, 2.1, 0.7],
    },
    four: { az: 1.0, el: 0.42, d: 7, to: [2.5, 2.1, 0.72] },
    cast,
    walls: ["door"],
    skin: [0.3, 0.2],
    sim: {
      flat: ["shell", "pane", "door"],
      fixed: ["shell", "pane", "door", "fridge", "bread", "seat"],
      group: {},
      basket: "baskets",
      drop: 0.42,
      rest: 0.2,
      stand: 0.4,
      toys: [
        ["gtin", [2.55, 1.15, 0.025]],
        ["gbag", [3.0, 0.55, 0.021]],
        ["gjuice", [1.75, 1.95, 0.021]],
      ],
      parcel: [1.3, 0.75, 0.06],
      goal: [3.3, 2.63, 0.06],
      stops: ["fruit", "bread", "fridge", "shelf1"],
      size: { clean: 1.45 },
      sweeper: "scrub",
      box: null,
      start: {
        carry: [2.2, 0.3, 2.6],
        held: [1.75, 1.1, 0.8],
        tidy: [2.3, 0.2, 1.8],
        look: [2.4, 0.3, 1.9],
        clean: [2.6, 0.5, 0],
      },
      jobs: {
        clean: "Clean the floor",
        tidy: "Clear the aisle",
        look: "Check the shelves",
        carry: "Carry a box",
      },
      block: { part: "cart1", by: [1.4, 1.42], lift: 0.95 },
    },
    days: ["March", "July", "Today"],
  });
})();
