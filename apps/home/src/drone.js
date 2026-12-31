// Scanning a place with a camera, by drone or by hand. The video colours exactly what the camera sees, as it moves.
(function () {
  const {
      V,
      viewProj,
      clamp,
      smooth,
      T,
      RZ,
      RY,
      RX,
      SK,
      chain,
      at,
      SEES,
      Map2,
      plan,
      actor,
      wrap,
    } = window.Place,
    TAU = Math.PI * 2,
    H = Math.PI / 2;
  const ROT = [
      [-0.135, -0.155, 1],
      [-0.135, 0.155, -1],
      [0.135, -0.155, -1],
      [0.135, 0.155, 1],
    ],
    NECK = 0.1,
    DROP = -0.058;
  const size = (W) => (W.k && W.k < 1 ? Math.max(0.85, W.k * 1.25) : 1.2);
  // solid parts, and the spinning rotors as clear discs
  const body = (p, h, tilt, bank, look, k, t, spin) => {
    const M = chain(T(p[0], p[1], p[2]), RZ(h), RX(bank || 0), RY(tilt || 0), SK(k)),
      L = [
        ["drone", M],
        ["gimbal", chain(M, T(NECK, 0, DROP), RY(look - (tilt || 0)))],
      ],
      fog = [];
    ROT.forEach(([x, y, s], i) => {
      const R = chain(M, T(x, y, 0));
      if (spin < 0.55) L.push(["prop", chain(R, RZ(s * t * 24 * spin + i))]);
      else {
        fog.push(["disc", R]);
        fog.push(["prop", chain(R, RZ(s * t * 41 + i))]);
      }
    });
    return { L, fog };
  };
  const show = (air, cam, b, k) => {
    air.draw(cam, b.L, { k, studio: "drone" });
    if (b.fog.length) air.draw(cam, b.fog, { k: k * 0.16, studio: "drone" });
  };
  const lens = (p, h, k) => [
    p[0] + Math.cos(h) * NECK * k,
    p[1] + Math.sin(h) * NECK * k,
    p[2] + DROP * k,
  ];
  const aim = (h, down) => [
    Math.cos(h) * Math.cos(down),
    Math.sin(h) * Math.cos(down),
    -Math.sin(down),
  ];

  // how high things stand, read from the scan itself
  const map = (E, W) => {
    if (W.high) return W.high;
    const N = 21,
      M = 19,
      r = [],
      skip = ["shell", "pane"].concat(W.walls || []);
    for (let j = 0; j < M; j++)
      for (let i = 0; i < N; i++) {
        const h = E.hit(
          "dec",
          [0.05 + i * 0.245, 0.05 + j * 0.25, 4.5],
          [0.0007, 0.0009, -1],
          skip,
        );
        r.push(h ? h.at[2] : 0);
      }
    const top = (x, y, g) => {
      let m = 0;
      for (
        let j = Math.max(0, Math.floor((y - g) / 0.25));
        j <= Math.min(M - 1, Math.ceil((y + g) / 0.25));
        j++
      )
        for (
          let i = Math.max(0, Math.floor((x - g) / 0.245));
          i <= Math.min(N - 1, Math.ceil((x + g) / 0.245));
          i++
        )
          m = Math.max(m, r[j * N + i]);
      return m;
    };
    let home = null,
      best = 1e9;
    const s = size(W);
    for (let x = 0.6; x < 4.6; x += 0.2)
      for (let y = 0.45; y < 3.8; y += 0.2)
        if (top(x, y, 0.32 * s) < 0.06) {
          const d = Math.hypot(x - 3.6, (y - 0.55) * 1.4);
          if (d < best) {
            best = d;
            home = [x, y];
          }
        }
    return (W.high = {
      top,
      home: home || [4.2, 0.6],
      k: s,
      sit: 0.1815 * s,
      low: 1.3 * Math.max(0.8, s * 0.85),
    });
  };
  const even = (P, step) => {
    const out = [P[0].slice()];
    let left = step;
    for (let i = 0; i < P.length - 1; i++) {
      let a = P[i];
      const b = P[i + 1];
      let l = V.len(V.sub(b, a));
      while (l >= left && l > 0) {
        a = a.map((v, j) => v + ((b[j] - v) * left) / l);
        out.push(a);
        l = V.len(V.sub(b, a));
        left = step;
      }
      left -= l;
    }
    return out;
  };
  const soften = (A, n) => {
    for (let q = 0; q < n; q++)
      A = A.map((p, i) =>
        i && i < A.length - 1 ? p.map((v, j) => (A[i - 1][j] + v * 2 + A[i + 1][j]) / 4) : p,
      );
    return A;
  };
  // One lap, always looking into the place: along the front, round the corner, up the side, then back a little higher.
  // Each point holds x, y, z, heading and how far down the camera looks.
  const route = (E, W) => {
    const m = map(E, W);
    if (m.route) return m.route;
    const d = Math.PI / 180,
      K = [
        [...m.home, 0, 100, 66],
        [2.6, 0.72, 0, 92, 54],
        [1.15, 0.72, 0, 82, 40],
        [1.15, 0.72, 0, 82, 34],
        [2.6, 0.72, 0, 97, 32],
        [4.1, 0.78, 0, 130, 34],
        [4.3, 1.9, 0, 160, 34],
        [4.3, 3.0, 0, 184, 24],
        [4.3, 3.0, 1, 180, 2],
        [4.3, 1.9, 1, 158, -2],
        [4.1, 0.78, 1, 128, -2],
        [...m.home, 1, 104, 4],
      ];
    let P = [];
    for (let i = 0; i < K.length - 1; i++)
      for (let j = 0; j < 14; j++) P.push(K[i].map((v, q) => v + ((K[i + 1][q] - v) * j) / 14));
    P.push(K[K.length - 1].slice());
    let Z = P.map((p) => Math.max(m.low, m.top(p[0], p[1], 0.4 * m.k) + 0.36 * m.k) + p[2] * 0.42);
    for (let q = 0; q < 6; q++)
      Z = Z.map((v, i) => Math.max(Z[Math.max(0, i - 1)], v, Z[Math.min(Z.length - 1, i + 1)]));
    P = P.map((p, i) => [p[0], p[1], Z[i], p[3] * d, p[4] * d]);
    P = soften(P, 70);
    return (m.route = soften(even(P, 0.05), 60));
  };
  // The person walks between a few open spots and looks round from each. `back`: the other way round, so that a drone
  // that sets off at the same time starts at the other end
  const walk = (E, W, back) => {
    const kept = back ? "strollBack" : "stroll";
    if (W[kept]) return W[kept];
    const k = W.k || 1,
      G = new Map2(E.states.dec.parts, 0.3 * k),
      spots = [
        [4.25, 0.9, 120],
        [2.7, 0.75, 95],
        [1.7, 0.8, 78],
        [3.7, 1.7, 140],
        [4.2, 2.7, 182],
      ],
      L = [];
    let from = null;
    if (back) spots.reverse();
    spots.forEach(([x, y, a]) => {
      const f = G.free([x, y]);
      if (!f) return;
      const p = G.xy(f[0], f[1]);
      if (Math.hypot(p[0] - x, p[1] - y) > 1.1) return;
      if (from) {
        const r = G.route(from, p);
        if (!r || r.length < 6) return;
        L.push({
          go: r.map((q) => [q[0], q[1]]),
          v: 0.95 * Math.max(0.62, k),
          push: 0.8,
          hold: 1,
          nod: 0.1,
        });
      }
      L.push({ stay: 1.5, face: (a * Math.PI) / 180, push: 0.8, hold: 1, nod: 0.1, look: 0 });
      from = p;
    });
    const pl = plan(L, 1);
    return (W[kept] = { pl, spots: L.filter((q) => q.stay), k });
  };

  // ---- video: the camera's depth picture decides what each frame reaches; frames are weakest at their edges, so colour grows in smoothly
  const PV = `precision highp float; attribute vec3 p; attribute vec2 t; uniform vec3 lo,sz; varying vec3 w; void main(){ w=lo+p*sz; gl_Position=vec4(t*2.-1.,0.,1.); }`;
  const PF = `precision highp float; varying vec3 w; uniform mat4 m; uniform sampler2D d; uniform float k; ${SEES} void main(){ vec4 q=m*vec4(w,1.); vec2 e=abs(q.xy/q.w); float s=sees(m,d,w,1.)*k*(1.-smoothstep(.45,1.,e.x))*(1.-smoothstep(.45,1.,e.y)); gl_FragColor=vec4(s,s,0.,1.); }`;
  const N = 512;
  let film = null;
  const paper = (E) => {
    if (film && film.E === E) return film;
    const gl = E.gl,
      t = E.tex(null, N),
      f = gl.createFramebuffer(),
      r = gl.createRenderbuffer();
    gl.bindTexture(gl.TEXTURE_2D, t);
    [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER].forEach((q) =>
      gl.texParameteri(gl.TEXTURE_2D, q, gl.NEAREST),
    );
    gl.bindFramebuffer(gl.FRAMEBUFFER, f);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
    gl.bindRenderbuffer(gl.RENDERBUFFER, r);
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, N, N);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, r);
    return (film = { E, t, f, P: E.prog(PV, PF) });
  };
  const snap = (E, kit, cov, c, k) => {
    const gl = E.gl,
      F = paper(E),
      s = E.states.dec,
      D = kit.D,
      C = E.coverage(cov.name, cov.size);
    gl.bindFramebuffer(gl.FRAMEBUFFER, F.f);
    gl.viewport(0, 0, N, N);
    gl.clearColor(1, 1, 1, 1);
    gl.enable(gl.DEPTH_TEST);
    gl.depthMask(true);
    gl.disable(gl.BLEND);
    gl.disable(gl.CULL_FACE);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.useProgram(D.p);
    gl.bindBuffer(gl.ARRAY_BUFFER, s.pos);
    gl.enableVertexAttribArray(D.a.p);
    gl.vertexAttribPointer(D.a.p, 3, gl.UNSIGNED_SHORT, true, 0, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, s.idx);
    gl.uniform3fv(D.u.lo, s.lo);
    gl.uniform3fv(D.u.sz, s.sz);
    gl.uniformMatrix4fv(D.u.vp, false, c.m);
    gl.drawElements(gl.TRIANGLES, s.meta.idx, gl.UNSIGNED_INT, 0);
    gl.bindFramebuffer(gl.FRAMEBUFFER, C.f);
    gl.viewport(0, 0, C.size, C.size);
    gl.disable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    E.bind(s, F.P);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, F.t);
    gl.uniform1i(F.P.u.d, 0);
    gl.uniformMatrix4fv(F.P.u.m, false, c.m);
    gl.uniform1f(F.P.u.k, k);
    gl.drawElements(gl.TRIANGLES, s.meta.idx, gl.UNSIGNED_INT, 0);
    E.back();
  };
  // the camera's view as a thin, steady pyramid
  const view = (kit, cam, eye, f, fov, asp, len, k) => {
    if (k < 0.01) return;
    const s = V.norm(V.cross(f, [0, 0, 1])),
      u = V.cross(s, f),
      t = Math.tan(fov / 2) * len,
      c = V.add(eye, V.mul(f, len)),
      q = [
        [-1, -1],
        [1, -1],
        [1, 1],
        [-1, 1],
      ].map(([a, b]) => V.add(c, V.add(V.mul(s, a * t * asp), V.mul(u, b * t)))),
      S = [];
    for (let i = 0; i < 4; i++) S.push([eye, q[i], 0.9, 0.55], [q[i], q[(i + 1) % 4], 0.9, 0.9]);
    const e = [];
    [0, 1, 2, 0, 2, 3].forEach((i) => e.push(...q[i], 1));
    kit.E.lines(cam, e, [1, 1, 1, k * 0.07], kit.E.gl.TRIANGLES, 1, true);
    kit.wire(cam, S, 0.0045, [1, 1, 1], k, true);
  };

  const RATE = 3.2; // how fast colour builds up while the camera looks at something
  class Scan {
    // how: 'drone' or 'hand'. air: drone, case and phone. kit: the person
    constructor(E, W, how, air, kit, cov) {
      Object.assign(this, {
        E,
        W,
        how,
        air,
        kit,
        cov,
        t: 0,
        s: 0,
        wait: 0,
        tilt: 0,
        bank: 0,
        spin: 0,
        beam: 0,
        over: 0,
        up: 0,
      });
      E.coverage(cov.name, cov.size);
      E.clearCoverage(cov.name);
      E.paint("dec", cov.name, [2.5, 2.3, 1], { rad: [40, 40], amt: [1, 0] });
      if (how === "drone") {
        this.M = map(E, W);
        this.R = route(E, W);
        this.go = "start";
        this.v = 0;
        this.pose();
      } else {
        this.G = walk(E, W, cov.back);
        this.pose();
      }
    }
    get part() {
      return clamp(
        this.how === "drone" ? this.s / (this.R.length - 1) : this.t / this.G.pl.all,
        0,
        1,
      );
    }
    pose() {
      if (this.how === "drone") {
        const i = Math.min(this.R.length - 2, Math.floor(this.s)),
          q = this.R[i].map((v, j) => v + (this.R[i + 1][j] - v) * (this.s - i)),
          M = this.M,
          z = M.sit + (q[2] - M.sit) * this.up;
        this.p = [q[0], q[1], z];
        this.h = q[3];
        this.down = q[4];
        this.eye = lens(this.p, this.h, M.k);
        this.f = aim(this.h, this.down);
        this.fov = 1.06;
        this.asp = 1.45;
      } else {
        const t = Math.min(this.t, this.G.pl.all - 0.01),
          k = this.G.k,
          A = actor(this.G.pl, t, k),
          a = this.G.pl.at(t),
          u = a.o.stay ? a.u / a.o.stay : 0,
          w = a.o.stay ? Math.sin(Math.PI * clamp(u, 0, 1)) : 0;
        this.A = A;
        const hands = A.L.filter((q) => q[0] === "pfore").map((q) => at(q[1], [0.345, 0, -0.004]));
        this.h = a.h + 0.42 * Math.sin(u * TAU) * w;
        this.down =
          0.42 -
          (a.o.stay
            ? 0.62 *
              smooth(clamp((u - 0.3) / 0.5, 0, 1)) *
              (1 - smooth(clamp((u - 0.85) / 0.15, 0, 1)))
            : 0);
        const c = V.mul(V.add(hands[0], hands[1]), 0.5);
        this.f = aim(this.h, this.down);
        this.eye = V.add(c, [Math.cos(a.h) * 0.02 * k, Math.sin(a.h) * 0.02 * k, 0.075 * k]);
        this.fov = 1.12;
        this.asp = 0.72;
        this.big = k * 1.25;
      }
    }
    step(dt) {
      this.t += dt;
      let on;
      if (this.how === "drone") {
        const n = this.R.length - 1,
          was = this.p,
          wh = this.h;
        this.spin = clamp(
          this.spin + (this.go === "down" && this.up < 0.01 ? -dt * 1.2 : dt * 1.4),
          0,
          1,
        );
        if (this.go === "start") {
          if (this.t > 0.9) this.go = "up";
        } else if (this.go === "up") {
          this.up1 = Math.min(1, (this.up1 || 0) + dt / 1.7);
          this.up = smooth(this.up1);
          if (this.up1 >= 1) this.go = "fly";
        } else if (this.go === "fly") {
          const top = n / 11.5,
            stop = Math.sqrt(2 * 9 * Math.max(0, n - this.s));
          this.v = Math.min(this.v + 11 * dt, top, stop + 0.4);
          this.s = Math.min(n, this.s + this.v * dt);
          if (this.s >= n - 0.02) {
            this.s = n;
            this.go = "down";
            this.up1 = 1;
          }
        } else {
          this.up1 = Math.max(0, this.up1 - dt / 1.9);
          this.up = smooth(this.up1);
          if (this.up1 <= 0) this.over += dt;
        }
        this.pose();
        const vx = (this.p[0] - was[0]) / dt,
          vy = (this.p[1] - was[1]) / dt,
          c = Math.cos(wh),
          s = Math.sin(wh),
          q = 1 - Math.exp(-dt * 2.5);
        this.tilt += ((vx * c + vy * s) * 0.05 - this.tilt) * q;
        this.bank += (-(-vx * s + vy * c) * 0.05 - this.bank) * q;
        on = this.go === "fly";
      } else {
        this.pose();
        on = this.t < this.G.pl.all - 0.3;
        if (this.t > this.G.pl.all) this.over += dt;
      }
      this.beam = clamp(this.beam + (on ? dt : -dt) * 2.5, 0, 1);
      const E = this.E;
      if (on && (this.wait += dt) >= 0.03) {
        snap(
          E,
          this.kit || this.air,
          this.cov,
          viewProj(this.eye, V.add(this.eye, this.f), this.fov, this.asp, 0.06, 12),
          Math.min(0.5, this.wait * RATE),
        );
        this.wait = 0;
      }
      // once it is done, what no camera saw comes in too; with two at work, once both are
      if (!on && this.part > 0.5 && (!this.mate || this.mate.part >= 0.99))
        E.paint("dec", this.cov.name, [2.5, 2.3, 1], { rad: [30, 30], amt: [1.6 * dt, 0.9 * dt] });
    }
    // jump ahead without showing it
    skip(t) {
      for (let i = 0; i < t * 30; i++) {
        this.step(1 / 30);
      }
    }
    finish() {
      this.E.paint("dec", this.cov.name, [2.5, 2.3, 1], { rad: [30, 30], amt: [9, 9] });
    }
    draw(cam, k) {
      if (k <= 0.01) return;
      const { E, air, W } = this,
        tool = this.kit || air,
        len = this.how === "drone" ? 0.62 * this.M.k : 0.5 * Math.max(0.7, this.G.k);
      if (this.how === "drone") {
        const m = this.M,
          b = body(this.p, this.h, this.tilt, this.bank, this.down, m.k, this.t, this.spin),
          L = [["dock", chain(T(m.home[0], m.home[1], 0.012), SK(m.k))]];
        air.shade(cam, L.concat(b.L), 0.3 * k, W.sun, W.room);
        air.draw(cam, L, { k, studio: "drone" });
        show(air, cam, b, k);
      } else {
        const A = this.A,
          a = Math.atan2(this.f[1], this.f[0]),
          ph = [["phone", chain(T(...this.eye), RZ(a), RY(this.down), SK(this.big))]];
        tool.blobs(cam, [A.blob.slice(0, 5).concat(A.blob[5] * k)]);
        tool.shade(cam, A.L, 0.3 * k, W.sun, W.room);
        tool.draw(cam, A.L, { k });
        air.draw(cam, ph, { k });
      }
      view(tool, cam, this.eye, this.f, this.fov, this.asp, len, this.beam * k);
    }
  }
  // The drone and a person with a phone, scanning the same place together
  class Pair {
    constructor(E, W, air, kit, cov) {
      this.cov = cov;
      this.all = [
        new Scan(E, W, "drone", air, null, cov),
        new Scan(E, W, "hand", air, kit, { ...cov, back: true }),
      ];
      const [a, b] = this.all;
      a.mate = b;
      b.mate = a;
    }
    get part() {
      return Math.min(...this.all.map((s) => s.part));
    }
    get over() {
      return Math.min(...this.all.map((s) => s.over));
    }
    step(dt) {
      this.all.forEach((s) => s.step(dt));
    }
    skip(t) {
      for (let i = 0; i < t * 30; i++) this.step(1 / 30);
    }
    finish() {
      this.all[0].finish();
    }
    draw(cam, k) {
      this.all.forEach((s) => s.draw(cam, k));
    }
  }
  window.Place.Drone = { Scan, Pair, map, route, walk, view, body, show, lens, aim, size };
})();
