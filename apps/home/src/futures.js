// One job, tried a thousand times at once in the same place. Every try is worked out here, in the page:
// each starts a little differently, prefers its own way, and meets the people who walk there. Those that
// bump or come too close to somebody end there. What is left says how well the plan holds, and where it breaks.
const TAU = Math.PI * 2,
  C = 0.05, // one cell of the floor, in page units
  NX = 106,
  NY = 104,
  Y0 = -0.5,
  N = NX * NY,
  DT = 0.05,
  FAR = 1e9;
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const smooth = (x) => {
  x = clamp(x, 0, 1);
  return x * x * (3 - 2 * x);
};
const cell = (x, y) =>
  clamp(Math.floor((y - Y0) / C), 0, NY - 1) * NX + clamp(Math.floor(x / C), 0, NX - 1);

// the same thousand every time, so a moved thing is the only difference between two runs
export function dice(seed) {
  let a = seed >>> 0;
  const f = () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  f.bell = () => (f() + f() + f() + f() - 2) * 1.73; // about a normal spread of 1
  return f;
}

// how far every cell is from the nearest thing. boxes: [x0, y0, x1, y1]
export function room(boxes) {
  const d = new Float32Array(N);
  for (let j = 0; j < NY; j++)
    for (let i = 0; i < NX; i++) {
      const x = (i + 0.5) * C,
        y = Y0 + (j + 0.5) * C;
      let m = Math.min(x, 4.6 - y, 5.25 - x, y + 0.45);
      for (const b of boxes) {
        const dx = Math.max(b[0] - x, 0, x - b[2]),
          dy = Math.max(b[1] - y, 0, y - b[3]);
        m = Math.min(m, Math.hypot(dx, dy));
      }
      d[j * NX + i] = m;
    }
  return d;
}

// cost to the goal from every cell, for a robot that wants `keep` clear and has its own taste for ways
function field(free, goal, keep, taste, busy) {
  const cost = new Float32Array(N).fill(FAR),
    heap = [],
    put = (c, k) => {
      let i = heap.push([c, k]) - 1;
      while (i) {
        const q = (i - 1) >> 1;
        if (heap[q][0] <= heap[i][0]) break;
        [heap[q], heap[i]] = [heap[i], heap[q]];
        i = q;
      }
    },
    take = () => {
      const o = heap[0],
        l = heap.pop();
      if (heap.length) {
        heap[0] = l;
        for (let i = 0; ;) {
          let a = i * 2 + 1;
          if (a >= heap.length) break;
          if (a + 1 < heap.length && heap[a + 1][0] < heap[a][0]) a++;
          if (heap[i][0] <= heap[a][0]) break;
          [heap[i], heap[a]] = [heap[a], heap[i]];
          i = a;
        }
      }
      return o;
    };
  const g = cell(goal[0], goal[1]);
  cost[g] = 0;
  put(0, g);
  while (heap.length) {
    const [c, k] = take();
    if (c > cost[k]) continue;
    const x = k % NX,
      y = (k / NX) | 0;
    for (let b = -1; b <= 1; b++)
      for (let a = -1; a <= 1; a++) {
        if ((!a && !b) || x + a < 0 || y + b < 0 || x + a >= NX || y + b >= NY) continue;
        const n = (y + b) * NX + x + a;
        // near the two ends it has to come close to things
        if (free[n] < keep * 0.5 && cost[k] > 7) continue;
        const tight = free[n] < keep && cost[k] > 7 ? 40 : 0,
          near = Math.max(0, keep * 1.6 - free[n]) / keep,
          e =
            c +
            Math.hypot(a, b) * (1 + near * near * 3 + taste(x + a, y + b) + 9 * busy[n] + tight);
        if (e < cost[n] - 1e-4) {
          cost[n] = e;
          put(e, n);
        }
      }
  }
  return cost;
}

// where people spend their time: the live twin has seen it, so the plan keeps away from there
function crowd(people, r) {
  const h = new Float32Array(N);
  for (let s = 0; s < people.length; s += 4)
    for (const [x, y, q] of people[s]) {
      const e = q + r * 1.5,
        n = Math.ceil(e / C),
        i0 = Math.floor(x / C),
        j0 = Math.floor((y - Y0) / C);
      for (let j = Math.max(0, j0 - n); j <= Math.min(NY - 1, j0 + n); j++)
        for (let i = Math.max(0, i0 - n); i <= Math.min(NX - 1, i0 + n); i++)
          if (Math.hypot(i - i0, j - j0) * C < e) h[j * NX + i] += 4 / people.length;
    }
  return h;
}

// Runs them all. job: { from, to, r, v, turn, boxes, who(t) -> [[x, y, r], ...], seed, n }
export function run(job) {
  const { from, to, r, v, turn, who } = job,
    n = job.n || 1000,
    steps = Math.round(
      clamp((2.4 * Math.hypot(to[0] - from[0], to[1] - from[1])) / v + 6, 14, 34) / DT,
    ),
    free = room(job.boxes),
    rnd = dice(job.seed || 7),
    ways = [],
    people = Array.from({ length: steps }, (_, i) => who(i * DT)),
    busy = crowd(people, r);
  // two dozen tastes: a few bumps and dips spread over the floor make one way look better than another
  for (let w = 0; w < 24; w++) {
    const hills = Array.from({ length: 5 }, () => [
      rnd() * NX,
      rnd() * NY,
      0.5 + rnd() * 4.5,
      12 + rnd() * 18,
    ]);
    ways.push(
      field(
        free,
        to,
        r * (0.92 + rnd() * 0.34),
        (x, y) => {
          let s = 0;
          if (w)
            for (const [a, b, k, q] of hills)
              s += k * Math.exp(-((x - a) ** 2 + (y - b) ** 2) / (q * q));
          return s;
        },
        busy,
      ),
    );
  }
  const tries = [];
  for (let i = 0; i < n; i++) {
    const way = ways[i % ways.length],
      mine = r * (1 + rnd.bell() * 0.045),
      fast = v * (1 + rnd.bell() * 0.13),
      pull = rnd.bell() * 0.16, // wheels never pull quite evenly
      care = rnd() < 0.07 ? 0.3 : 0.75 + rnd() * 0.6; // a few see people late
    const sway = 0.15 + rnd() * 0.5,
      wave = 0.5 + rnd() * 1.1,
      phase = rnd() * TAU;
    let x = from[0] + rnd.bell() * r * 0.3,
      y = from[1] + rnd.bell() * r * 0.3,
      h = from[2] + rnd.bell() * 0.35,
      sp = 0,
      ok = false,
      nearest = FAR,
      since = 0,
      why = null,
      room_ = FAR,
      end = steps - 1;
    const late = Math.floor((rnd() * 1.6) / DT),
      p = [];
    for (let s = late; s < steps; s++) {
      if (s === late || (s - late) % 3 === 0) p.push(x, y, h);
      const gone = s - late,
        left = Math.hypot(to[0] - x, to[1] - y);
      if (left < 0.12) {
        ok = true;
        end = s;
        break;
      }
      // a look a little ahead, down the slope of its own map
      let a = x,
        b = y;
      for (let q = 0; q < 4; q++) {
        const k = cell(a, b),
          i0 = k % NX,
          j0 = (k / NX) | 0;
        let best = way[k],
          bi = i0,
          bj = j0;
        for (let dj = -1; dj <= 1; dj++)
          for (let di = -1; di <= 1; di++) {
            const ii = i0 + di,
              jj = j0 + dj;
            if (ii < 0 || jj < 0 || ii >= NX || jj >= NY) continue;
            const c = way[jj * NX + ii];
            if (c < best) {
              best = c;
              bi = ii;
              bj = jj;
            }
          }
        a = (bi + 0.5) * C;
        b = Y0 + (bj + 0.5) * C;
      }
      // each leans its own way, now left, now right, and round whoever stands in front
      const lean = Math.min(1, left * 1.6 - 0.7, gone * DT * 0.9, (free[cell(x, y)] - mine) * 7);
      if (lean > 0) {
        const c = Math.atan2(b - y, a - x) + lean * sway * Math.sin(gone * DT * wave + phase);
        let side = 0;
        for (const [px, py, pr] of people[s]) {
          const dx = px - x,
            dy = py - y,
            d = Math.hypot(dx, dy),
            reach = pr + mine + 0.42 * care,
            cross = Math.cos(c) * dy - Math.sin(c) * dx;
          if (d < reach && dx * Math.cos(c) + dy * Math.sin(c) > 0)
            side += (cross > 0 ? -1 : 1) * smooth((reach - d) / (0.42 * care)) * 1.25;
        }
        // and off whatever it is about to touch
        const L_ =
            free[cell(x + Math.cos(c + 0.7) * mine * 1.1, y + Math.sin(c + 0.7) * mine * 1.1)],
          R_ = free[cell(x + Math.cos(c - 0.7) * mine * 1.1, y + Math.sin(c - 0.7) * mine * 1.1)];
        if (Math.min(L_, R_) < mine * 1.05) side += clamp(((L_ - R_) / mine) * 1.6, -0.9, 0.9);
        const q = c + clamp(side, -1.5, 1.5);
        a = x + Math.cos(q);
        b = y + Math.sin(q);
      }
      if (left < 0.3) {
        a = to[0];
        b = to[1];
      }
      let e = Math.atan2(b - y, a - x) - h;
      e -= Math.round(e / TAU) * TAU;
      h += clamp(e * 6, -turn, turn) * DT + pull * DT * sp * 1.4;
      let slow = 1;
      for (const [px, py, pr] of people[s]) {
        const dx = px - x,
          dy = py - y,
          d = Math.hypot(dx, dy) - pr - mine,
          ahead = (dx * Math.cos(h) + dy * Math.sin(h)) / (Math.hypot(dx, dy) || 1);
        if (ahead > 0.1) slow = Math.min(slow, clamp((d - 0.05 * care) / (0.34 * care), 0, 1));
        if (d < -0.015 && ahead > 0 && gone > 12 && sp > fast * 0.15) why = "close";
      }
      const near = free[cell(x + Math.cos(h) * 0.12, y + Math.sin(h) * 0.12)] - mine;
      // it gives up after a while without getting any closer
      const togo = way[cell(x, y)];
      if (togo < nearest - 1.5 || gone * DT < 1.5 || slow < 0.6) {
        nearest = Math.min(nearest, togo);
        since = s;
      } else if (s - since > 3.2 / DT) why = "stuck";
      const want =
        fast *
        slow *
        clamp(0.45 + near * 6, 0.25, 1) *
        Math.max(0, 1 - Math.abs(e) * 0.95) *
        clamp(left * 3.5 + 0.12, 0, 1);
      sp += (want - sp) * (1 - Math.exp(-DT * 7));
      x += Math.cos(h) * sp * DT;
      y += Math.sin(h) * sp * DT;
      const f = free[cell(x, y)];
      const ends = Math.min(left, Math.hypot(x - from[0], y - from[1]));
      if (ends > r * 2.2) {
        room_ = Math.min(room_, f - mine);
        if (f < mine * 0.86) why = "bump";
      }
      if (why) {
        end = s;
        break;
      }
    }
    p.push(x, y, h);
    tries.push({ ok, why: ok ? null : why || "stuck", late, end, p, x, y, room: room_ });
  }
  const good = tries.filter((t) => t.ok);
  // the best: soon there, and never near anything
  const score = (t) => (t.end - t.late) * DT - 9 * Math.min(t.room, 0.16);
  const best = good.reduce((a, t) => (!a || score(t) < score(a) ? t : a), null);
  return {
    tries,
    n,
    made: good.length,
    best,
    spots: spots(tries.filter((t) => Math.hypot(t.x - from[0], t.y - from[1]) > r * 2.5)),
    long: tries.reduce((a, t) => Math.max(a, t.end), 0) * DT,
  };
}

// where most of the failed ones ended: up to three places, biggest first
export function spots(tries, reach = 0.34) {
  const bad = tries.filter((t) => !t.ok),
    left = new Set(bad),
    out = [];
  while (out.length < 3 && left.size) {
    let top = null;
    for (const t of left) {
      const near = [...left].filter((q) => Math.hypot(q.x - t.x, q.y - t.y) < reach);
      if (!top || near.length > top.length) top = near;
    }
    if (top.length < Math.max(6, tries.length * 0.015)) break;
    const s = [0, 0];
    top.forEach((q) => {
      s[0] += q.x / top.length;
      s[1] += q.y / top.length;
      left.delete(q);
    });
    out.push({ x: s[0], y: s[1], n: top.length });
  }
  return out;
}

// where the try is at second t of the run: x, y, heading, way gone, speed
export function where(t, s) {
  const m = t.p.length / 3,
    u = clamp((s / DT - t.late) / 3, 0, m - 1),
    i = Math.min(m - 2, Math.floor(u)),
    f = clamp(u - i, 0, 1);
  if (m < 2) return { p: [t.p[0], t.p[1], 0], h: t.p[2], s: 0, sp: 0 };
  const a = i * 3,
    b = a + 3;
  let d = t.p[b + 2] - t.p[a + 2];
  d -= Math.round(d / TAU) * TAU;
  if (!t.way) {
    t.way = [0];
    for (let k = 1; k < m; k++)
      t.way.push(
        t.way[k - 1] + Math.hypot(t.p[k * 3] - t.p[k * 3 - 3], t.p[k * 3 + 1] - t.p[k * 3 - 2]),
      );
  }
  return {
    p: [t.p[a] + (t.p[b] - t.p[a]) * f, t.p[a + 1] + (t.p[b + 1] - t.p[a + 1]) * f, 0],
    h: t.p[a + 2] + d * f,
    s: t.way[i] + (t.way[i + 1] - t.way[i]) * f,
    sp: u > 0 && u < m - 1 ? (t.way[i + 1] - t.way[i]) / (3 * DT) : 0,
  };
}

// ---- drawing: every try is a ribbon on the floor, laid down once; the clock in the shader does the rest
const VS = `precision highp float; attribute vec4 a; attribute vec2 b; uniform mat4 vp; varying float t,end,side;
  void main(){ t=a.z; end=b.x; side=b.y; gl_Position=vp*vec4(a.xy,.0235,1.); }`;
const FS = `precision highp float; varying float t,end,side; uniform float now,rest,k,thin;
  void main(){ if(t>now) discard; float bad=step(end,0.),e=abs(end),over=max(now-e,0.);
    float edge=1.-abs(side)*abs(side),red=bad*smoothstep(0.,.25,over),near=exp(-(e-t)*3.);
    float head=exp(-(min(now,e)-t)*5.)*(1.-smoothstep(.1,.7,over));
    vec3 c=mix(vec3(.30,.90,.86),vec3(1.,.40,.33),red);
    float a=mix(.13*thin,.03*thin+.8*near*(1.-.6*smoothstep(.3,4.,over)),red);
    a*=1.-rest*mix(.45,.85,bad); c=mix(c,vec3(.93,1.,1.),head); a=max(a,head)*edge*k;
    gl_FragColor=vec4(c*a,a); }`;

export class Ribbons {
  constructor(E) {
    this.E = E;
    this.P = E.prog(VS, FS);
    this.b = E.gl.createBuffer();
    this.n = 0;
  }
  fill(result, w) {
    const gl = this.E.gl;
    let m = 0;
    result.tries.forEach((t) => (m += t.p.length / 3 - 1));
    const d = new Float32Array(m * 36);
    let o = 0;
    for (const t of result.tries) {
      const c = t.p.length / 3,
        end = t.end * DT * (t.ok ? 1 : -1),
        at = (i) => Math.min(t.end, t.late + i * 3) * DT,
        side = (i) => {
          const a = Math.max(0, i - 1) * 3,
            b = Math.min(c - 1, i + 1) * 3,
            x = t.p[b] - t.p[a],
            y = t.p[b + 1] - t.p[a + 1],
            l = Math.hypot(x, y) || 1;
          return [(-y / l) * w, (x / l) * w];
        };
      let s0 = side(0);
      for (let i = 1; i < c; i++) {
        const s1 = side(i);
        for (const [j, q, s] of [
          [i - 1, 1, s0],
          [i - 1, -1, s0],
          [i, 1, s1],
          [i, 1, s1],
          [i - 1, -1, s0],
          [i, -1, s1],
        ]) {
          d[o++] = t.p[j * 3] + s[0] * q;
          d[o++] = t.p[j * 3 + 1] + s[1] * q;
          d[o++] = at(j);
          d[o++] = 0;
          d[o++] = end;
          d[o++] = q;
        }
        s0 = s1;
      }
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, this.b);
    gl.bufferData(gl.ARRAY_BUFFER, d, gl.STATIC_DRAW);
    this.n = o / 6;
    this.thin = clamp(1000 / result.n, 1, 3);
  }
  draw(cam, now, rest, k) {
    if (!this.n) return;
    const gl = this.E.gl,
      P = this.P;
    gl.useProgram(P.p);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.b);
    gl.enableVertexAttribArray(P.a.a);
    gl.vertexAttribPointer(P.a.a, 4, gl.FLOAT, false, 24, 0);
    gl.enableVertexAttribArray(P.a.b);
    gl.vertexAttribPointer(P.a.b, 2, gl.FLOAT, false, 24, 16);
    gl.uniformMatrix4fv(P.u.vp, false, cam.m);
    gl.uniform1f(P.u.now, now);
    gl.uniform1f(P.u.rest, rest);
    gl.uniform1f(P.u.k, k);
    gl.uniform1f(P.u.thin, this.thin);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.disable(gl.CULL_FACE);
    gl.depthMask(false);
    gl.drawArrays(gl.TRIANGLES, 0, this.n);
    gl.depthMask(true);
    gl.disableVertexAttribArray(P.a.b);
  }
}

// ---- the whole show for one picture: all tries run, the best one stays, and a robot does it once
const KIND = {
  carry: { r: 0.3, v: 0.82, turn: 2.6, body: "human" },
  tidy: { r: 0.31, v: 1.15, turn: 3.4, body: "arm" },
  look: { r: 0.27, v: 0.85, turn: 2.8, body: "four" },
  clean: { r: 0.185, v: 0.9, turn: 5, body: "vac" },
};
export class Futures {
  constructor(kit, state, job, n) {
    this.kit = kit;
    this.E = kit.E;
    this.state = state;
    this.n = n || 1000;
    this.R = new Ribbons(kit.E);
    this.clock = 4; // where in the day of this place the run starts
    this.pick(job || "carry");
  }
  pick(job) {
    this.job = job;
    this.before = null;
    // the story: something was left in the way, the tries find it, it goes back to its place
    const left = (window.Place.W.sim.left || {})[job];
    this.fix = left && !this.touched ? left : null;
    if (this.fix) this.shift(this.fix.by);
    this.start();
  }
  shift(by) {
    this.E.states[this.state].parts.forEach((p) => {
      if (p.name === this.fix.part) p.goal = [by[0], by[1], 0];
    });
  }
  moved() {
    this.touched = true;
    this.fix = null;
    this.before = this.result ? this.result.made / this.result.n : null;
    this.start();
  }
  start() {
    const P = window.Place,
      W = P.W,
      S = W.sim,
      K = KIND[this.job],
      k = (this.k = W.k * ((S.size && S.size[this.job]) || 1)),
      r = K.r * k,
      parts = this.E.states[this.state].parts,
      boxes = parts
        .filter((p) => !S.flat.includes(p.name))
        .map((p) => {
          const o = p.goal || p.off;
          return [p.min[0] + o[0], p.min[1] + o[1], p.max[0] + o[0], p.max[1] + o[1]];
        }),
      free = room(boxes),
      s = (S.futures && S.futures[this.job]) || ends(S, this.job);
    const open = (q) => {
      let b = q,
        bd = FAR;
      for (let j = 0; j < NY; j++)
        for (let i = 0; i < NX; i++) {
          const x = (i + 0.5) * C,
            y = Y0 + (j + 0.5) * C,
            d = (x - q[0]) ** 2 + (y - q[1]) ** 2;
          if (free[j * NX + i] > r * 1.12 && d < bd) {
            bd = d;
            b = [x, y, q[2] || 0];
          }
        }
      return b;
    };
    this.from = open(s[0]);
    this.to = open(s[1]);
    this.result = run({
      from: this.from,
      to: this.to,
      r,
      v: K.v * k,
      turn: K.turn,
      boxes,
      who: (t) =>
        this.people(t)
          .blobs.filter((b) => b[2] > 0.03)
          .map((b) => [b[0], b[1], Math.min(b[2], b[3]) * 0.62]),
      n: this.n,
    });
    this.R.fill(this.result, 0.011);
    this.t = 0;
    this.phase = "all";
    this.rest = 0;
  }
  people(t) {
    return window.Place.W.cast(this.clock + t, false);
  }
  // how many have got there by now, out of those that have ended
  get share() {
    return this.result.made / this.result.n;
  }
  count() {
    const s = this.t / DT;
    let made = 0;
    for (const t of this.result.tries) if (t.ok && t.end <= s) made++;
    return this.phase === "all" ? made : this.result.made;
  }
  step(dt) {
    if (this.phase === "all") {
      this.t += dt * Math.max(2.6, this.result.long / 6.5);
      if (this.t > this.result.long + 1.6) {
        this.phase = "back";
        this.w = 0;
      }
    } else if (this.phase === "back") {
      this.w += dt;
      this.rest = smooth(this.w / 1.1);
      if (this.fix && this.w > 2.6) {
        this.shift([0, 0]);
        const was = this.share;
        this.fix = null;
        this.start();
        this.before = was;
        this.t = -2.5; // time to see it go
      } else if (!this.fix && this.w > 1.5) {
        this.phase = "one";
        this.u = this.result.best ? this.result.best.late * DT : 0;
      }
    } else {
      const b = this.result.best;
      this.u += dt * 1.5;
      if (this.u > (b ? b.end * DT : 1) + 3.4) {
        this.before = null;
        this.start();
      }
    }
  }
  draw(cam, o) {
    o = o || {};
    const k = o.k == null ? 1 : o.k,
      K = this.kit,
      P = window.Place,
      b = this.result.best,
      one = this.phase === "one",
      now = one ? this.u : this.t,
      C0 = this.people(
        one
          ? this.u
          : this.phase === "back"
            ? this.fix
              ? this.t
              : this.t * (1 - this.rest)
            : this.t,
      );
    this.E.draw(this.state, cam, {
      moved: true,
      rag: 0,
      cut: o.cut,
      dir: o.dir,
      dusk:
        0.86 *
        (one
          ? Math.max(0, 1 - (this.u - (b ? b.late * DT : 0)) / 2)
          : clamp(this.t / 1.5, this.before == null ? 0 : 1, 1)) *
        k,
      over: () => {
        this.R.draw(
          cam,
          one || this.phase === "back" ? this.result.long + 2.2 : now,
          this.rest * (this.fix ? 0.15 : 1),
          k,
        );
        if (b && this.rest > 0 && !this.fix) {
          const q = [],
            m = (b.p.length / 3) * smooth(this.rest);
          for (let i = 0; i < m; i++) q.push([b.p[i * 3], b.p[i * 3 + 1], 0]);
          K.band(cam, q, 0.024, [0.25, 0.92, 0.88], 0.95 * k);
        }
        if (this.rest > 0)
          this.result.spots.forEach((s) =>
            K.ring(
              cam,
              [s.x, s.y, 0.026],
              Math.min(0.3, 0.09 + 0.0012 * s.n * (1000 / this.n)),
              [1, 0.42, 0.36],
              0.9 * this.rest * k,
              0.016,
              true,
            ),
          );
      },
    });
    K.cast(cam, C0, { k });
    if (b && !this.fix && (one || this.rest > 0.6)) {
      const a = where(b, one ? this.u : 0),
        g = { p: a.p, h: a.h, s: a.s / this.k, sp: a.sp / this.k, v: KIND[this.job].v },
        done = one ? smooth((this.u - b.end * DT - 0.2) / 0.8) : 0,
        body = KIND[this.job].body,
        r =
          body === "human"
            ? P.human(g, this.u || 0, done, 1, 0)
            : body === "arm"
              ? P.arm(g, [0.2, 0, 0.62], -0.25, 0.75, 0)
              : body === "four"
                ? P.four(g, this.u || 0, 0)
                : P.vac(g, 0),
        L = P.fitAll(r.L, a.p, this.k).slice();
      if (r.box) L.push([P.W.sim.box || "parcel", P.fit(r.box, a.p, this.k)]);
      const [A, B] = K.split(L);
      K.blobs(cam, [r.blob.map((x, i) => (i === 2 || i === 3 ? x * this.k : x))]);
      K.shade(cam, A, 0.28 * k, P.W.sun, P.W.room);
      K.draw(cam, A, { k });
      if (B.length) K.gear.draw(cam, B, { k });
    }
  }
}
// from today's description of a place: where each job starts and where it ends
function ends(S, job) {
  if (job === "carry") return [[S.parcel[0], S.parcel[1], S.start.held[2]], S.goal];
  const a = S.start[job],
    t = S.toys;
  return job === "tidy" ? [a, t[t.length - 1][1]] : [a, S.goal];
}
