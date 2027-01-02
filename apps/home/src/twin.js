import { studioDraw, studioShadow } from "./studio.js";
// What happens after the scan: cameras and sensors keep the place live, and robots try jobs in a clean copy of it.
// Works on top of place.js. Everything here is worked out in the page: the camera cones, the routes, the bumps.
(function () {
  "use strict";
  const { V, path, viewProj, clamp, smooth } = window.Place,
    TAU = Math.PI * 2;
  // ---- small matrices, column by column
  const mul = (a, b) => {
    const o = new Float32Array(16);
    for (let c = 0; c < 4; c++)
      for (let r = 0; r < 4; r++)
        o[c * 4 + r] =
          a[r] * b[c * 4] +
          a[4 + r] * b[c * 4 + 1] +
          a[8 + r] * b[c * 4 + 2] +
          a[12 + r] * b[c * 4 + 3];
    return o;
  };
  const T = (x, y, z) => new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]);
  const RZ = (a) => {
    const c = Math.cos(a),
      s = Math.sin(a);
    return new Float32Array([c, s, 0, 0, -s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  };
  const RY = (a) => {
    const c = Math.cos(a),
      s = Math.sin(a);
    return new Float32Array([c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1]);
  }; // positive turns the nose down
  const RX = (a) => {
    const c = Math.cos(a),
      s = Math.sin(a);
    return new Float32Array([1, 0, 0, 0, 0, c, s, 0, 0, -s, c, 0, 0, 0, 0, 1]);
  };
  const S1 = (y) => new Float32Array([1, 0, 0, 0, 0, y, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  const at = (m, p) =>
    [0, 1, 2].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r]);
  const chain = (...m) => m.reduce(mul);
  const wrap = (a) => {
    a = (a + Math.PI) % TAU;
    if (a < 0) a += TAU;
    return a - Math.PI;
  };
  // two links in a plane: angles (up is positive) that put the end at distance r, height z
  const two = (r, z, a, b, up) => {
    const d = clamp(Math.hypot(r, z), 0.02, a + b - 1e-3),
      k = Math.acos(clamp((a * a + d * d - b * b) / (2 * a * d), -1, 1)),
      t = Math.atan2(z, r),
      q = t + up * k;
    const ex = a * Math.cos(q),
      ez = a * Math.sin(q),
      R = d * Math.cos(t),
      Z = d * Math.sin(t);
    return [q, Math.atan2(Z - ez, R - ex)];
  };

  // the place in use: see LIVING below for everything a place says about itself. k: how big one metre is in page units
  let W = null;
  const api = window.Place,
    ROOMWALK = { eye: api.WALK.eye, to: api.WALK.to },
    use = (w) => {
      W = w;
      api.W = w;
      Object.assign(api.WALK, w.walk || ROOMWALK);
      return w;
    };
  const SK = (k) => new Float32Array([k, 0, 0, 0, 0, k, 0, 0, 0, 0, k, 0, 0, 0, 0, 1]);
  const fit = (M, p, k) => (k === 1 ? M : chain(T(p[0] * (1 - k), p[1] * (1 - k), 0), SK(k), M)); // shrink a thing towards where it stands
  const fitAll = (L, p, k) =>
    k === 1
      ? L
      : L.map((q) => {
          const o = q.slice();
          o[1] = fit(q[1], p, k);
          return o;
        });

  // ---- drawing the moving things
  const VS = `precision highp float; attribute vec4 p,n,c; uniform mat4 vp,m; uniform vec3 q; varying vec3 w,N,O; varying vec4 C;
    void main(){ O=p.xyz*q.y+q.x; vec4 x=m*vec4(O,1.); w=x.xyz; N=mat3(m[0].xyz,m[1].xyz,m[2].xyz)*n.xyz; C=c; gl_Position=vp*x; }`;
  const FS = (
    live,
    rim,
  ) => `precision highp float; varying vec3 w,N,O; varying vec4 C; ${window.Place.NOISE} uniform vec3 eye; uniform float eve,only,k,red; uniform vec3 wa,wb,wc,ws,wh,wt,lamp; uniform mat4 ca,cb; uniform sampler2D da,db; uniform vec2 ck; uniform float tall; ${live}
    void main(){ if(tall>0.&&((eye.x<0.&&w.x<(w.z>tall?.45:-.03))||(eye.y>4.6&&w.y>(w.z>tall?4.3:4.63)))) discard; // goes away together with its wall
      vec3 n=normalize(N),v=normalize(eye-w); if(dot(n,v)<0.) n=normalize(n-1.1*dot(n,v)*v); float a=k;
      if(only>0.){ float s=max(sees(ca,da,w,ck.x),sees(cb,db,w,ck.y)); a*=mix(1.,smoothstep(.25,.6,s),only); if(a<.02) discard; }
      float up=n.z*.5+.5; vec3 L=normalize(vec3(-.8,-.25,.62)),F=normalize(vec3(.35,-.85,.45));
      vec3 day=mix(vec3(.42,.38,.35),vec3(.74,.78,.84),up)+vec3(.42,.37,.3)*max(dot(n,L),0.)+vec3(.2,.19,.18)*max(dot(n,F),0.);
      vec3 l=lamp-w; float d=length(l); vec3 nite=mix(vec3(.2,.17,.17),vec3(.3,.29,.36),up)+vec3(1.5,.92,.5)*max(dot(n,l/d)*.8+.2,0.)/(.45+.5*d*d)+vec3(.1,.13,.22)*max(dot(n,L),0.);
      vec3 li=mix(day,nite,eve); float ao=mix(.55,1.,clamp(w.z*3.2+up*.7,0.,1.)); vec3 h=normalize(L+v); float sp=pow(max(dot(n,h),0.),46.)*.22*(1.-eve*.7);
      float id=C.a*255.,tx=1.; vec3 base=C.rgb; if(id>20.&&id<40.) base*=ws; else if(id>80.&&id<100.) base=wh; else if(id>100.&&id<140.) base=mix(wa,wb,smoothstep(.3,.75,dot(C.rgb,vec3(.33)))); else if(id>160.&&id<200.) base*=wc; else if(id>200.&&id<220.) base*=wt; if(id>40.&&id<80.) tx=.86+.28*n3(vec3(O.x*70.,O.y*170.,O.z*170.)); else if(id>80.&&id<100.) tx=.7+.6*n3(vec3(O.x*60.,O.y*60.,O.z*22.)*4.); else if(id<140.&&id>100.) tx=.9+.13*sin(O.z*560.+2.*sin(atan(O.y,O.x)*46.))+.08*n3(O*220.); else if(id<200.&&id>160.) tx=.88+.24*n3(vec3(O.x*340.,O.y*340.,O.z*90.)); if(id>40.&&id<200.) sp*=.25;
      vec3 c=pow(base,vec3(1.08))*tx*li*ao+sp;
      ${
        rim
          ? `// Warm grazing light along the shoulders and feather edges.
      float edge=1.-clamp(abs(dot(n,v)),0.,1.);
      float rim=pow(edge,2.)*max(dot(n,normalize(vec3(-1.34,1.24,.45))),0.);
      c+=eve*vec3(.96,.66,.37)*rim;`
          : ""
      }
      c=mix(c,C.rgb*1.15,step(.95,C.a)); c=mix(c,vec3(1.,.3,.26),red); gl_FragColor=vec4(c*a,a); }`;
  const DV = `precision highp float; attribute vec3 p; uniform vec3 lo,sz; uniform mat4 vp; varying float d; void main(){ gl_Position=vp*vec4(lo+p*sz,1.); d=gl_Position.w; }`;
  const DF = `precision highp float; varying float d; void main(){ float x=clamp(d/9.,0.,.9999); vec3 e=fract(x*vec3(1.,255.,65025.)); e-=e.yzz*vec3(1./255.,1./255.,0.); gl_FragColor=vec4(e,1.); }`;
  // real shadows: the thing itself, pressed flat along the light
  const CV = `precision highp float; attribute vec4 p; uniform mat4 vp,m; uniform vec4 q,s; varying vec3 w; void main(){ vec4 x=m*vec4(p.xyz*q.y+q.x,1.); w=x.xyz; gl_Position=vp*vec4(x.xy+s.xy*max(x.z,0.),s.z,1.); w.xy=x.xy+s.xy*max(x.z,0.); }`;
  const CF = `precision highp float; varying vec3 w; uniform vec4 s,room; void main(){ if(w.x<room.x||w.y<room.y||w.x>room.z||w.y>room.w) discard; gl_FragColor=vec4(0.,0.,0.,s.w); }`;
  const LOOK = {
    a: [0.14, 0.29, 0.47],
    b: [0.93, 0.9, 0.84],
    c: [1, 1, 1],
    s: [1, 1, 1],
    h: [0.17, 0.12, 0.1],
    t: [1, 0.78, 0.16],
  };
  // Resolve a part at its own joint, for both the visible and projected mesh.
  const atDistance = (cam, m) =>
    Math.hypot(cam.eye[0] - m[12], cam.eye[1] - m[13], cam.eye[2] - m[14]) > 4.3;
  class Kit {
    constructor(E, meta, bytes) {
      const gl = E.gl,
        n = meta.verts;
      this.E = E;
      this.meta = meta;
      this.P = E.prog(VS, FS(window.Place.SEES, meta.rimLight));
      this.D = E.prog(DV, DF);
      this.S = E.prog(CV, CF);
      const buf = (k, d) => {
        const b = gl.createBuffer();
        gl.bindBuffer(k, b);
        gl.bufferData(k, d, gl.STATIC_DRAW);
        return b;
      };
      this.v = buf(gl.ARRAY_BUFFER, new Uint8Array(bytes, 0, n * 16));
      this.i = buf(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(bytes.slice(n * 16)));
      this.n = n;
    }
    // list: [part name, matrix, red 0..1]
    draw(cam, list, o) {
      o = o || {};
      if (o.studio && studioDraw(this, o.studio, cam, list, o)) return;
      const gl = this.E.gl,
        P = this.P,
        n = this.n;
      gl.useProgram(P.p);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.v);
      gl.enableVertexAttribArray(P.a.p);
      gl.vertexAttribPointer(P.a.p, 4, gl.UNSIGNED_SHORT, true, 8, 0);
      gl.enableVertexAttribArray(P.a.n);
      gl.vertexAttribPointer(P.a.n, 4, gl.BYTE, true, 4, n * 8);
      gl.enableVertexAttribArray(P.a.c);
      gl.vertexAttribPointer(P.a.c, 4, gl.UNSIGNED_BYTE, true, 4, n * 12);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.i);
      gl.uniformMatrix4fv(P.u.vp, false, cam.m);
      gl.uniform3f(P.u.q, this.meta.lo, this.meta.hi - this.meta.lo, 0);
      gl.uniform3fv(P.u.eye, cam.eye);
      gl.uniform1f(P.u.eve, o.eve || 0);
      gl.uniform1f(P.u.k, o.k == null ? 1 : o.k);
      gl.uniform1f(P.u.tall, o.tile ? 0 : Math.min(1.2, 1.95 * ((W && W.k) || 1)));
      gl.uniform3fv(P.u.lamp, (W && W.lamp) || [3.83, 4.1, 1.4]);
      gl.uniform1f(P.u.only, o.live ? o.live.mix : 0);
      this.E.eyes(P, o.live);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.CULL_FACE);
      let was = null;
      const wear = (l) => {
        if (l === was) return;
        was = l;
        ["a", "b", "c", "s", "h", "t"].forEach((x) => gl.uniform3fv(P.u["w" + x], l[x] || LOOK[x]));
      };
      wear(LOOK);
      list.forEach(([name, m, red, look]) => {
        wear(look || LOOK);
        const far = this.meta.parts["far_" + name];
        const q = far && atDistance(cam, m) ? far : this.meta.parts[name];
        gl.uniform1f(P.u.red, red || 0);
        gl.uniformMatrix4fv(P.u.m, false, m);
        gl.drawElements(gl.TRIANGLES, q[1], gl.UNSIGNED_SHORT, q[0] * 2);
      });
      [P.a.p, P.a.n, P.a.c].forEach((a) => gl.disableVertexAttribArray(a));
    }
    shade(cam, list, k, sun, room, plane) {
      const gl = this.E.gl,
        P = this.S;
      if (!P || k <= 0) return;
      const { model, casters } = studioShadow(this, list) ?? { model: this, casters: list };
      gl.useProgram(P.p);
      gl.bindBuffer(gl.ARRAY_BUFFER, model.v);
      gl.enableVertexAttribArray(P.a.p);
      gl.vertexAttribPointer(P.a.p, 4, gl.UNSIGNED_SHORT, true, 8, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, model.i);
      gl.uniformMatrix4fv(P.u.vp, false, cam.m);
      gl.uniform4f(P.u.q, model.meta.lo, model.meta.hi - model.meta.lo, 0, 0);
      gl.uniform4fv(P.u.room, room || [0, -0.4, 5, 4.58]);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.CULL_FACE);
      const [x, y] = sun || [0.78, 0.14];
      gl.depthMask(false);
      gl.enable(gl.STENCIL_TEST);
      gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
      const n = this.soft || 3;
      const z = plane == null ? 0.0212 : plane + 0.001;
      // Pick before translating onto the water plane. Up close the bird and
      // the crew keep the same shadow contours as their full geometry.
      const meshes = casters.map(([name, m]) => {
        const parts = model.meta.parts,
          far = parts["far_shadow_" + name];
        const range = far && atDistance(cam, m) ? far : parts["shadow_" + name] || parts[name];
        return [range, plane ? chain(T(0, 0, -plane), m) : m];
      });
      Array.from({ length: n }, (_, i) => (i * 2) / (n - 1) - 1).forEach((j, i) => {
        gl.stencilMask(1 << i);
        gl.stencilFunc(gl.NOTEQUAL, 1 << i, 1 << i); // each layer darkens a spot once
        gl.uniform4f(P.u.s, x * (1 + j * 0.1), y + j * 0.05, z + i * 0.0003, k / n);
        meshes.forEach(([q, m]) => {
          gl.uniformMatrix4fv(P.u.m, false, m);
          gl.drawElements(gl.TRIANGLES, q[1], gl.UNSIGNED_SHORT, q[0] * 2);
        });
      });
      gl.stencilMask(255);
      gl.disable(gl.STENCIL_TEST);
      gl.depthMask(true);
      gl.disableVertexAttribArray(P.a.p);
    }
    // soft dark patches on the floor: [x, y, half length, half width, heading, strength]
    blobs(cam, list, plane) {
      const E = this.E,
        gl = E.gl,
        P = E.shadow;
      gl.useProgram(P.p);
      gl.bindBuffer(gl.ARRAY_BUFFER, E.dyn);
      const vp = plane == null ? cam.m : chain(cam.m, T(0, 0, plane - 0.021));
      gl.uniformMatrix4fv(P.u.vp, false, vp);
      gl.enableVertexAttribArray(P.a.q);
      gl.depthMask(false);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.CULL_FACE);
      list.forEach(([x, y, a, b, h, k]) => {
        const c = Math.cos(h),
          s = Math.sin(h),
          d = [];
        [
          [-1, -1],
          [1, -1],
          [-1, 1],
          [1, 1],
        ].forEach(([i, j]) =>
          d.push(
            clamp(x + c * a * i - s * b * j, 0, 5),
            clamp(y + s * a * i + c * b * j, 0, 4.6),
            i,
            j,
          ),
        );
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(d), gl.DYNAMIC_DRAW);
        gl.vertexAttribPointer(P.a.q, 4, gl.FLOAT, false, 0, 0);
        gl.uniform1f(P.u.k, k);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      });
      gl.depthMask(true);
    }
    // draws a mixed list: whatever is not in the shared set comes from the place's own set
    split(L) {
      const g = this.gear,
        own = [],
        other = [];
      L.forEach((q) => {
        if (this.meta.parts[q[0]]) own.push(q);
        else if (g && g.meta.parts[q[0]]) other.push(q);
      });
      return [own, other];
    }
    // a whole cast: people and pets from the shared set, the place's own machines from its set
    cast(cam, C, o) {
      o = o || {};
      const k = o.k == null ? 1 : o.k,
        e = o.eve || 0,
        g = this.gear;
      if (k <= 0) return;
      this.blobs(
        cam,
        C.blobs.map((b) => b.slice(0, 5).concat(b[5] * k)),
        C.contactZ,
      );
      const q = (C.shadow ?? 0.3) * k * (1 - 0.7 * e),
        sun = W.sun,
        room = W.room;
      const [A, B] = this.split(C.L.concat(C.gear || []));
      this.shade(cam, A, q, sun, room);
      if (g && C.waterline != null) {
        // Project the bird and insects onto the surface they stand on or fly over.
        g.shade(cam, B.slice(0, C.shore), q, sun, room, 0);
        g.shade(cam, B.slice(C.shore), q, sun, room, C.waterline);
      } else if (g) g.shade(cam, B, q, sun, room, C.floor);
      this.draw(cam, A, { eve: e, k });
      // Outdoors at dusk the sky still fills the shaded side of a figure.
      if (g) g.draw(cam, B, { eve: e * (C.dusk ?? 1), k });
    }
    depthPass(s, c) {
      const E = this.E,
        gl = E.gl;
      const P = s.mask ? (this.cutDepth ??= E.masked("attribute vec2 t;" + DV, DF)) : this.D;
      if (s.mask) E.bind(s, P);
      else {
        gl.useProgram(P.p);
        gl.bindBuffer(gl.ARRAY_BUFFER, s.pos);
        gl.enableVertexAttribArray(P.a.p);
        gl.vertexAttribPointer(P.a.p, 3, gl.UNSIGNED_SHORT, true, 0, 0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, s.idx);
        gl.uniform3fv(P.u.lo, s.lo);
        gl.uniform3fv(P.u.sz, s.sz);
      }
      gl.uniformMatrix4fv(P.u.vp, false, c.m);
      gl.drawElements(gl.TRIANGLES, s.meta.idx, gl.UNSIGNED_INT, 0);
    }
    // what a fixed camera can see: distance to the first surface, once per camera since the room stands still
    depth(state, c) {
      const E = this.E,
        gl = E.gl,
        s = E.states[state],
        N = 1024,
        t = E.tex(null, N),
        f = gl.createFramebuffer(),
        r = gl.createRenderbuffer();
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.bindFramebuffer(gl.FRAMEBUFFER, f);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
      gl.bindRenderbuffer(gl.RENDERBUFFER, r);
      gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, N, N);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, r);
      gl.viewport(0, 0, N, N);
      gl.clearColor(1, 1, 1, 1);
      gl.enable(gl.DEPTH_TEST);
      gl.disable(gl.BLEND);
      gl.disable(gl.CULL_FACE);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      this.depthPass(s, c);
      E.back();
      return t;
    }
    // thin lines that face the viewer. segs: [a, b, strengthA, strengthB]
    wire(cam, segs, r, col, k, depth) {
      const e = [];
      segs.forEach(([a, b, wa, wb]) => {
        const q = V.mix(a, b, 0.5),
          g = (r * V.len(V.sub(cam.eye, q))) / 5,
          n = V.mul(V.norm(V.cross(V.sub(b, a), V.norm(V.sub(cam.eye, q)))), g);
        if (wa == null) wa = 1;
        if (wb == null) wb = 1;
        e.push(
          ...V.add(a, n),
          wa,
          ...V.sub(a, n),
          wa,
          ...V.add(b, n),
          wb,
          ...V.add(b, n),
          wb,
          ...V.sub(a, n),
          wa,
          ...V.sub(b, n),
          wb,
        );
      });
      this.E.lines(cam, e, [...col, k], this.E.gl.TRIANGLES, 1, depth);
    }
    ring(cam, p, r, col, k, wd, depth) {
      const s = [];
      for (let i = 0; i < 36; i++) {
        const a = (i / 36) * TAU,
          b = ((i + 1) / 36) * TAU;
        s.push([
          [p[0] + Math.cos(a) * r, p[1] + Math.sin(a) * r, p[2]],
          [p[0] + Math.cos(b) * r, p[1] + Math.sin(b) * r, p[2]],
        ]);
      }
      this.wire(cam, s, wd || 0.008, col, k, depth);
    }
    cone(cam, eye, to, fov, asp, len, k, col) {
      const c = viewProj(eye, to, fov, asp, 0.1, 9),
        t = 1 / c.t,
        m = V.add(eye, V.mul(c.f, len)),
        q = [
          [-1, -1],
          [1, -1],
          [1, 1],
          [-1, 1],
        ].map(([a, b]) => V.add(m, V.add(V.mul(c.s, a * t * asp * len), V.mul(c.u, b * t * len)))),
        s = [];
      for (let i = 0; i < 4; i++) s.push([eye, q[i]], [q[i], q[(i + 1) % 4]]);
      this.wire(cam, s, 0.0045, col || [1, 1, 1], k, false);
    }
    // flat ribbon on the floor
    band(cam, pts, w, col, k) {
      const e = [];
      for (let i = 1; i < pts.length; i++) {
        const a = pts[i - 1],
          b = pts[i];
        if (!a || !b) continue;
        const d = V.norm([b[0] - a[0], b[1] - a[1], 0]),
          n = [-d[1] * w, d[0] * w, 0],
          z = 0.0225;
        const q = [
          [a, 1],
          [a, -1],
          [b, 1],
          [b, 1],
          [a, -1],
          [b, -1],
        ];
        q.forEach(([p, s]) => {
          const x = p[0] + n[0] * s,
            y = p[1] + n[1] * s;
          e.push(x, y, z + (W.sim.heightAt?.(x, y) || 0), 1);
        });
      }
      if (e.length) this.E.lines(cam, e, [...col, k], this.E.gl.TRIANGLES, 1, true);
    }
  }

  // ---- the dog
  const DOG = path(
    [
      [3.9, 3.2, 0],
      [3.35, 2.75, 0],
      [3.3, 1.75, 0],
      [2.6, 1.35, 0],
      [2.0, 0.95, 0],
      [1.6, 0.55, 0],
      [2.4, 0.3, 0],
      [3.4, 0.6, 0],
      [4.2, 1.0, 0],
      [4.5, 2.1, 0],
      [4.35, 3.0, 0],
    ],
    true,
  );
  // a closed way over the floor; f: where something is after s along it. f.len: its whole length
  const track = (P) => {
    const D = typeof P === "function" ? P : path(P, true);
    let L = 0,
      a = D(0);
    for (let i = 1; i <= 200; i++) {
      const b = D(i / 200);
      L += V.len(V.sub(b, a));
      a = b;
    }
    const f = (s) => {
      const u = s / L,
        p = D(u),
        q = D(u + 0.012),
        r = D(u + 0.05);
      return {
        p,
        h: Math.atan2(q[1] - p[1], q[0] - p[0]),
        look: Math.atan2(r[1] - p[1], r[0] - p[0]),
      };
    };
    f.len = L;
    return f;
  };
  const dogAt = track(DOG),
    LONG = dogAt.len;
  function dog(s, t, go, way, k) {
    // s: distance along its way, go: 0 standing, 1 trotting, k: size
    if (k && k !== 1) {
      const q = (way || dogAt)(s),
        d = dog(s / k, t, go, () => q);
      return {
        L: fitAll(d.L, q.p, k),
        blob: d.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)),
        p: q.p,
      };
    }
    const { p, h, look } = (way || dogAt)(s),
      W = (s / 0.6) * TAU,
      b = go * 0.012 * Math.sin(W * 2),
      z = 0.425 + b,
      B = chain(
        T(p[0], p[1], z),
        RZ(h),
        RY(go * 0.02 * Math.sin(W * 2 + 1)),
        RX(go * 0.03 * Math.sin(W)),
      ),
      L = [["dbody", B]];
    const nod = go * 0.04 * Math.sin(W * 2 + 0.6) - 0.05,
      turn = clamp(wrap(look - h) * 1.1, -0.6, 0.6) + (1 - go) * 0.35 * Math.sin(t * 0.9);
    L.push(
      ["collar", chain(B, T(0.317, 0, 0.128), RY(0.42))],
      ["dhead", chain(B, T(0.34, 0, 0.2), RZ(turn), RY(nod + 0.06))],
      ["dtail", chain(B, T(-0.285, 0, 0.04), RZ(0.45 * Math.sin(t * 9)), RY(-0.1))],
    );
    [
      [0.2, 0.066, 0],
      [0.2, -0.066, 0.5],
      [-0.19, 0.064, 0.5],
      [-0.19, -0.064, 0],
    ].forEach(([x, y, f], i) => {
      const q = (((W / TAU + f) % 1) + 1) % 1,
        st = 0.15,
        sw = q < 0.5,
        fx = (sw ? smooth(q * 2) * 2 - 1 : 1 - (q - 0.5) * 4) * st * go,
        fz = sw ? Math.sin(q * TAU) * 0.065 * go : 0;
      const hind = i > 1,
        tx = fx - (hind ? 0.02 : 0),
        tz = fz + 0.035 - (z - 0.045),
        a = two(tx, tz, 0.17, 0.19, hind ? -1 : 1); // knee and elbow both fold the natural way
      const u = chain(B, T(x, y, -0.045)),
        up = chain(u, RY(-a[0] - Math.PI / 2));
      L.push(
        ["dlegu", up],
        [
          "dlegl",
          chain(
            u,
            T(Math.cos(a[0]) * 0.17, 0, Math.sin(a[0]) * 0.17),
            RY((-a[1] - Math.PI / 2) * 0.999),
          ),
        ],
      );
    });
    return { L, blob: [p[0], p[1], 0.42, 0.2, h, 0.5], p };
  }

  // ---- a person. free: arms swing; push: both hands ahead at hand height; up: one hand raised to a shelf
  function person(p, h, s, go, t, o) {
    o = o || {};
    const step = 0.62,
      f = s / (step * 2),
      W = f * TAU,
      back = o.back ? -1 : 1,
      z = 0.925 - 0.022 * go + go * 0.016 * Math.cos(W * 2),
      lean = 0.045 * go * back + 0.17 * (o.push || 0),
      G = chain(T(p[0], p[1], z), RZ(h)),
      B = chain(G, RY(lean), RZ(go * 0.1 * Math.sin(W))),
      L = [
        ["ptorso", B],
        ["pneck", B],
        ["phips", chain(G, RZ(-go * 0.07 * Math.sin(W)), RX(go * 0.03 * Math.sin(W)))],
        ["phead", chain(B, T(0.012, 0, 0.565), RZ(o.look || 0), RY(-lean * 0.7 + (o.nod || 0)))],
      ];
    [1, -1].forEach((e) => {
      const q = (((f + (e > 0 ? 0 : 0.5)) % 1) + 1) % 1,
        sw = q < 0.5,
        fx = (sw ? smooth(q * 2) * 2 - 1 : 1 - (q - 0.5) * 4) * step * 0.5 * go,
        fz = sw ? Math.sin(q * TAU) * 0.075 * go : 0,
        [a, b] = two(fx - 0.01, fz + 0.11 - z, 0.42, 0.4, 1),
        hp = chain(G, T(0, e * 0.085, -0.03)),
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
            RY(sw ? go * (0.5 * Math.cos(q * TAU)) : go * 0.22 * smooth((q - 0.8) * 5)),
          ),
        ],
      );
      const S = chain(B, T(0.0, e * 0.155, 0.405)),
        w = go * 0.46 * Math.sin(W) * e * -back,
        k = e < 0 && o.up ? o.up : 0,
        fr = [0.07 + 0.3 * Math.sin(w) + 0.05 * go, -0.54 + 0.06 * Math.abs(w)],
        ps = [0.44, -0.3 + 0.06 * Math.sin(W * 2)],
        hi = [0.42, 0.24],
        hd = fr.map((x, i) => x + (ps[i] - x) * (o.push || 0)).map((x, i) => x + (hi[i] - x) * k),
        [c, d] = two(hd[0], hd[1], 0.275, 0.3, -1),
        tw = e * (0.1 * (1 - (o.push || 0)) - 0.1 * k);
      L.push(
        ["parm", chain(S, RX(tw), RY(-c))],
        [
          "pfore",
          chain(
            S,
            RX(tw),
            T(Math.cos(c) * 0.275, 0, Math.sin(c) * 0.275),
            RY(-d),
            S1(e > 0 ? -1 : 1),
          ),
        ],
      );
    });
    return { L, blob: [p[0], p[1], 0.33, 0.28, h, 0.5], p, z };
  }

  // ---- a day in the place, written as steps: walk along points, or stay and look. The same second always looks the same.
  const plan = (list, k) => {
    // k: size of a metre, so steps look right in a bigger place shown smaller
    k = k || 1;
    let t0 = 0,
      s0 = 0,
      h = null;
    const S = list.map((q) => {
        const o = Object.assign({}, q);
        o.t0 = t0;
        o.s0 = s0;
        if (q.go) {
          o.pts = round(q.go);
          o.len = (o.pts.length - 1) * 0.04;
          o.v = q.v || 1.05;
          o.dur = o.len / o.v + 0.5;
        } else o.dur = q.stay;
        t0 += o.dur;
        s0 += q.go ? o.len * (q.back ? -1 : 1) : 0;
        return o;
      }),
      all = t0;
    const pos = (o, d) => {
        const x = clamp(d / 0.04, 0, o.pts.length - 1),
          i = Math.min(o.pts.length - 2, Math.floor(x));
        return V.mix(o.pts[i], o.pts[i + 1], x - i);
      },
      dir = (o, d) => {
        const a = pos(o, d - 0.12),
          b = pos(o, d + 0.12);
        return Math.atan2(b[1] - a[1], b[0] - a[0]) + (o.back ? Math.PI : 0);
      };
    S.forEach((o, i) => {
      const n = S[(i + S.length - 1) % S.length];
      if (o.go) {
        o.h1 = o.face != null ? o.face : dir(o, o.len);
      } else {
        const b = S.slice(0, i)
          .reverse()
          .concat(S.slice(i).reverse())
          .find((x) => x.go);
        o.at = b.pts[b.pts.length - 1];
        o.h1 = o.face;
      }
    });
    S.forEach((o, i) => {
      o.h0 = S[(i + S.length - 1) % S.length].h1;
    });
    const turn = (a, b, k) => a + wrap(b - a) * k;
    return {
      all,
      seg(t) {
        t = ((t % all) + all) % all;
        return S.findIndex((x) => t < x.t0 + x.dur);
      },
      at(t) {
        t = ((t % all) + all) % all;
        const o = S.find((x) => t < x.t0 + x.dur) || S[S.length - 1],
          u = t - o.t0,
          near = Math.min(smooth(u / 0.5), smooth((o.dur - u) / 0.5));
        if (o.go) {
          const a = 0.5,
            T_ = o.dur,
            sp = o.v,
            d =
              u < a
                ? (sp * u * u) / (2 * a)
                : u > T_ - a
                  ? o.len - (sp * (T_ - u) ** 2) / (2 * a)
                  : sp * (u - a / 2),
            g = clamp(Math.min(u, T_ - u) / a, 0, 1);
          return {
            p: pos(o, d),
            h: turn(o.h0, o.face != null ? o.face : dir(o, d), smooth(u / 0.55)),
            s: o.s0 + d * (o.back ? -1 : 1),
            go: g * clamp(o.v / k / 0.9, 0.55, 1),
            o,
            u,
            near,
          };
        }
        return { p: o.at, h: turn(o.h0, o.h1, smooth(u / 0.7)), s: o.s0, go: 0, o, u, near };
      },
    };
  };
  // somebody following a plan at second t. Steps can say push, up, back, nod, look, hold; look: clothes, skin, hair and hat colours
  const actor = (pl, t, k, look, hat) => {
    const a = pl.at(t),
      o = a.o,
      P = person(a.p, a.h, a.s / k, a.go, t, {
        push: o.push ? o.push * (o.hold ? 1 : a.near) : 0,
        up: o.up ? a.near : 0,
        back: o.back,
        nod: (o.nod || 0) * a.near,
        look: o.look != null ? o.look * a.near : o.go ? 0 : 0.25 * Math.sin(t * 0.8) * a.near,
      }),
      L = P.L.map((q) => [q[0], q[1], 0, look]);
    if (hat) L.push([hat, L.find((q) => q[0] === "phead")[1], 0, look]);
    return {
      L: fitAll(L, a.p, k),
      blob: P.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)),
      a,
    };
  };
  // a robot following a plan: 'human' (hold: carries the parcel), 'four' or 'vac'
  const robot = (kind, pl, t, k, hold) => {
    const a = pl.at(t),
      m = { p: a.p, h: a.h, s: a.s / k, sp: a.go, v: 1 },
      r =
        kind === "human"
          ? human(m, t, 0, hold || 0, 0)
          : kind === "four"
            ? four(m, t, 0)
            : vac(m, 0),
      L = r.L.slice();
    if (hold > 0.5 && r.box) L.push(["parcel", r.box]);
    return {
      L: fitAll(L, a.p, k),
      blob: r.blob.map((x, i) => (i === 2 || i === 3 ? x * k : x)),
      a,
      box: r.box && fit(r.box, a.p, k),
    };
  };
  const Q = Math.PI / 2,
    A0 = [1.12, 0.84],
    A1 = [1.12, 1.66];
  const WHO = {
    push: plan([
      { stay: 1.1, face: Q, push: 1 },
      { go: [A0, A1], v: 0.55, face: Q, push: 1 },
      { stay: 0.4, face: Q },
      { go: [A1, [1.75, 1.15], [3.05, 1.12], [3.55, 1.7], [3.95, 3.3], [4.4, 3.68]] },
      { stay: 2.8, face: Q, up: 1 },
      { go: [[4.4, 3.68], [4.3, 2.2], [3.4, 0.75], [1.9, 0.6], [1.25, 1.0], A1] },
      { stay: 0.6, face: Q, push: 1 },
      { go: [A1, A0], v: 0.5, back: 1, face: Q, push: 1 },
      { stay: 0.4, face: Q },
      { go: [A0, [1.9, 0.45], [3.3, 0.62], [4.25, 1.25], [4.25, 2.5], [3.55, 2.85]] },
      { stay: 1.8, face: -2.6, nod: 0.2 },
      { go: [[3.55, 2.85], [4.2, 1.9], [3.3, 0.75], [1.9, 0.5], A0] },
    ]),
    walk: plan([
      { stay: 1.6, face: 2.2 },
      { go: [A0, [1.9, 0.7], [3.05, 1.12], [3.55, 1.7], [3.95, 3.3], [4.4, 3.68]] },
      { stay: 3, face: Q, up: 1 },
      { go: [[4.4, 3.68], [4.3, 2.2], [3.4, 0.75], [1.9, 0.6], A0] },
      { stay: 1.4, face: 1.9 },
      { go: [A0, [1.9, 0.45], [3.3, 0.62], [4.25, 1.25], [4.25, 2.5], [3.55, 2.85]] },
      { stay: 2.4, face: -2.6, nod: 0.2 },
      { go: [[3.55, 2.85], [4.2, 1.9], [3.3, 0.75], [1.9, 0.5], A0] },
    ]),
  };
  const VAC = path(
      [
        [4.65, 3.3, 0],
        [3.3, 3.05, 0],
        [3.35, 1.5, 0],
        [2.2, 1.5, 0],
        [1.85, 0.55, 0],
        [3.3, 0.42, 0],
        [4.55, 0.5, 0],
        [4.65, 1.8, 0],
      ],
      true,
    ),
    VLEN = (() => {
      let s = 0;
      for (let i = 0; i < 200; i++) s += V.len(V.sub(VAC((i + 1) / 200), VAC(i / 200)));
      return s;
    })();
  const PH = { push: [0.62, 0.44], walk: [0.66, 0.2] };
  // everything that moves at second t; push: the chair is pushed too
  function life(t, push) {
    const key = push ? "push" : "walk",
      W = WHO[key],
      [pd, pv] = PH[key],
      a = W.at(t),
      o = a.o,
      P = person(a.p, a.h, a.s, a.go, t, {
        push: o.push ? a.near : 0,
        up: o.up ? a.near : 0,
        back: o.back,
        nod: (o.nod || 0) * a.near,
        look: o.go ? 0 : 0.25 * Math.sin(t * 0.8) * a.near,
      });
    const laps = Math.max(1, Math.round((W.all * 1.25) / LONG)),
      s = (((t / W.all) * laps + pd) % 1) * LONG,
      D = dog(s, t, 1),
      b = dogAt(s + 0.82 + 0.16 * Math.sin(t * 1.7)),
      hop = 0.062 + 0.022 + 0.1 * Math.abs(Math.sin(t * 3.1)) ** 2;
    const u = (t / W.all + pv) % 1,
      v = VAC(u),
      v2 = VAC(u + 0.008),
      vh = Math.atan2(v2[1] - v[1], v2[0] - v[0]);
    const seg = W.seg(t),
      chair = !push
        ? 0
        : seg === 1 || seg === 7
          ? a.p[1] - A0[1]
          : seg > 1 && seg < 7
            ? A1[1] - A0[1]
            : 0;
    return {
      move: push ? { chair: [0, chair, 0] } : null,
      L: P.L.concat(
        D.L,
        [["ball", chain(T(b.p[0], b.p[1], hop), RZ(b.h), RY(t * 14))]],
        [["vac", chain(T(v[0], v[1], 0.008), RZ(vh))]],
      ),
      blobs: [
        P.blob,
        D.blob,
        [b.p[0], b.p[1], 0.1, 0.1, 0, 0.45],
        [v[0], v[1], 0.23, 0.23, 0, 0.5],
      ],
      who: a,
      dog: D.p,
      vac: v,
      chair,
      all: W.all,
    };
  }

  // ---- the living room, and what every place has to say about itself
  const LIVING = {
    name: "living",
    dir: "",
    k: 1,
    room: [0, -0.4, 5, 4.58],
    sun: [0.78, 0.14],
    lamp: [3.83, 4.1, 1.4],
    eyes: [
      {
        n: "Window camera",
        eye: [0.34, 0.22, 2.32],
        to: [2.55, 3.1, 0.3],
        fov: 1.08,
        asp: 1.5,
        under: [
          [196, 190, 182],
          [58, 50, 54],
        ],
      },
      {
        n: "Sofa camera",
        eye: [3.28, 4.44, 2.42],
        to: [2.0, 1.75, 0.1],
        fov: 1.22,
        asp: 1.5,
        under: [
          [150, 98, 72],
          [40, 26, 24],
        ],
      },
    ],
    sense: [
      { at: [3.18, 4.575, 1.55], puck: 0 },
      { at: [0.03, 3.62, 1.5], puck: Math.PI / 2 },
    ],
    read: (t, e) => {
      const w = Math.sin(t * 0.7);
      return [
        (71.4 - 2.1 * e + 0.1 * w).toFixed(1) + " °F",
        Math.round(640 - 548 * e + 6 * w) + " lux",
      ];
    },
    walk: null, // the path in place.js
    close: {
      x: [2.35, 4.65],
      z: [1.72, 0.36],
      y: 4.3,
      stand: 2.75,
      az: -0.34,
      el: 0.17,
      d: 3.75,
      to: [3.3, 4, 0.92],
      full: [3.4, 4, 1],
    },
    cast: life,
    four: { az: 0.85, el: 0.4, d: 7, to: [2.5, 2.1, 0.72] },
    sim: {
      flat: ["shell", "pane", "rug", "art", "tabletop", "blanket"],
      fixed: ["shell", "pane", "rug", "art"],
      group: { table: ["tabletop"], sofa: ["blanket"] },
      basket: "basket",
      drop: 0.56,
      rest: 0.4,
      toys: [
        ["ball", [3.02, 3.12, 0.062]],
        ["block", [4.2, 1.5, 0.046]],
        ["paper", [3.1, 0.5, 0.05]],
      ],
      parcel: [1.55, 0.42, 0.115],
      goal: [3.62, 2.98, 0.115],
      stops: ["shelf", "plant", "chair", "guitar"],
      size: null,
      sweeper: null,
      start: {
        carry: [3.6, -0.1, 2.9],
        held: [1.75, 0.75, 0.6],
        tidy: [1.95, -0.1, 1.2],
        look: [4.6, 0.15, 2.6],
        clean: [4.75, 0.1, Math.PI],
      },
      jobs: {
        clean: "Clean the floor",
        tidy: "Tidy up",
        look: "Check the room",
        carry: "Carry a box",
      },
      block: { part: "chair", by: [2.42, 0.1], lift: 0.95 },
    },
    days: ["March", "July", "Today"],
  };
  const PLACES = { living: LIVING },
    define = (w) => {
      PLACES[w.name] = Object.assign(
        { room: [0, -0.4, 5, 4.58], sun: [0.78, 0.14], days: LIVING.days, four: LIVING.four },
        w,
      );
    };
  use(LIVING);

  // ---- fixed cameras and sensors
  class Twin {
    constructor(kit) {
      this.kit = kit;
      this.E = kit.E;
      this.k = [0, 0];
      this.on = [true, true];
      this.t = 0;
      this.s = 0;
      this.go = 1;
      this.eve = 0;
      this.mix = 1;
      this.W = W;
      W.eyes.forEach((c) => {
        c.vp = c.vp || viewProj(c.eye, c.to, c.fov, c.asp, 0.08, 9);
        c.d = c.d || kit.depth("dec", c.vp);
      });
    }
    step(dt) {
      this.t += dt;
      const t = this.t;
      [0, 1].forEach((i) => {
        const want = this.on[i] && t > 0.4 + i * 1.1 ? 1 : 0;
        this.k[i] = clamp(this.k[i] + (want ? dt / 1.7 : -dt / 0.7), 0, 1);
      });
      const c = t % 34,
        stop = c > 14 && c < 17.5;
      this.go += ((stop ? 0 : 1) - this.go) * (1 - Math.exp(-dt * 5));
      this.s += dt * 0.92 * this.go;
      const e = t % 26;
      this.eve = smooth((e - 9) / 3.2) * (1 - smooth((e - 22.5) / 3));
      this.pulse = (t * 0.6) % 1;
    }
    live(mix) {
      return { mix: mix == null ? this.mix : mix, k: this.k, cams: W.eyes };
    }
    life() {
      return W.cast(this.t + 5, false);
    }
    eyes() {
      return W.eyes;
    }
    // put: how far each thing still is from its place
    things(put) {
      const at = (p, i) => T(...(put ? V.add(p, put[i]) : p));
      return W.eyes
        .map((c, i) => {
          const f = V.norm(V.sub(c.to, c.eye));
          return ["cam", chain(at(c.eye, i), RZ(Math.atan2(f[1], f[0])), RY(-Math.asin(f[2])))];
        })
        .concat(
          W.sense
            .map((c, i) => (c.puck == null ? null : ["puck", chain(at(c.at, i + 2), RZ(c.puck))]))
            .filter(Boolean),
        );
    }
    draw(cam, o) {
      o = o || {};
      const live = this.live(o.mix),
        K = this.kit,
        C = this.life();
      this.set("dec", C);
      this.E.draw("dec", cam, {
        cov: o.cov,
        eve: this.eve,
        live,
        rag: o.rag,
        cut: o.cut,
        dir: o.dir,
        ...this.loose(C),
      });
      const show = o.dog == null ? 1 : o.dog;
      if (show > 0) K.cast(cam, C, { k: show, eve: this.eve });
      this.things(o.put).forEach((q, i) => {
        const k = o.on ? o.on[i] : 1;
        if (k > 0.01)
          K.draw(
            cam,
            [
              o.big
                ? [
                    q[0],
                    chain(
                      q[1],
                      new Float32Array([
                        o.big,
                        0,
                        0,
                        0,
                        0,
                        o.big,
                        0,
                        0,
                        0,
                        0,
                        o.big,
                        0,
                        0,
                        0,
                        0,
                        1,
                      ]),
                    ),
                  ]
                : q,
            ],
            { eve: this.eve * 0.6, k },
          );
      });
      W.eyes.forEach((c, i) => {
        if (this.k[i] > 0.01)
          K.cone(cam, c.eye, c.to, c.fov, c.asp, 0.55 * smooth(this.k[i] * 2), 0.95);
      });
      if (this.t > 3.4 && !o.quiet)
        W.sense.forEach((s, i) => {
          const p = (this.pulse + i * 0.33) % 1;
          this.E.lines(
            cam,
            [...s.at, 1],
            [1, 1, 1, (1 - p) * 0.55],
            this.E.gl.POINTS,
            (8 + 26 * p) * (this.E.dpr || 1),
            false,
          );
          this.E.lines(
            cam,
            [...s.at, 1],
            [1, 1, 1, 1],
            this.E.gl.POINTS,
            7 * (this.E.dpr || 1),
            false,
          );
        });
    }
    // things that belong to the scan but can be moved: where they are now
    set(state, C) {
      if (!C.move) return;
      const P = this.E.states[state].parts;
      Object.keys(C.move).forEach((n) => {
        P.forEach((p) => {
          if (p.name === n) p.off = C.move[n];
        });
      });
    }
    loose(C) {
      return C.move ? { moved: true, shade: Object.keys(C.move) } : {};
    }
    feed(i, w, h) {
      const c = W.eyes[i],
        cam = viewProj(c.eye, c.to, c.fov, w / h, 0.12, 9);
      const C = this.life();
      this.set("dec", C);
      this.E.draw("dec", cam, { eve: this.eve, pov: 1, rag: 0, ...this.loose(C) });
      this.kit.cast(cam, C, { eve: this.eve });
    }
    read() {
      return W.read(this.t, this.eve);
    }
  }

  // ---- finding a way through the furniture
  const CELL = 0.1,
    NX = 54,
    NY = 52,
    X0 = -0.0,
    Y0 = -0.5,
    SOLID = { indexOf: (n) => W.sim.flat.indexOf(n) };
  class Map2 {
    constructor(parts, r) {
      this.r = r;
      this.b = new Uint8Array(NX * NY);
      this.boxes = parts
        .filter((p) => SOLID.indexOf(p.name) < 0)
        .map((p) => ({
          n: p.name,
          a: [p.min[0] + p.off[0], p.min[1] + p.off[1]],
          b: [p.max[0] + p.off[0], p.max[1] + p.off[1]],
          p,
        }));
      for (let j = 0; j < NY; j++)
        for (let i = 0; i < NX; i++) {
          const [x, y] = this.xy(i, j);
          this.b[j * NX + i] = this.hit(x, y) ? 1 : 0;
        }
    }
    xy(i, j) {
      return [X0 + (i + 0.5) * CELL, Y0 + (j + 0.5) * CELL];
    }
    ij(p) {
      return [
        clamp(Math.floor((p[0] - X0) / CELL), 0, NX - 1),
        clamp(Math.floor((p[1] - Y0) / CELL), 0, NY - 1),
      ];
    }
    hit(x, y, slack) {
      const r = this.r - (slack || 0);
      if (W.sim.blocked?.(x, y, Math.max(r, 0.01))) return true;
      if (x < r || y > 4.6 - r || x > 5.25 || y < -0.42) return true;
      const q = this.boxes.find((o) => {
        const dx = Math.max(o.a[0] - x, 0, x - o.b[0]),
          dy = Math.max(o.a[1] - y, 0, y - o.b[1]);
        return (
          Math.hypot(dx, dy) <
          (o.n === "table" ? r - 0.06 : o.n === "lamp" || o.n === "plant" ? r - 0.07 : r)
        );
      });
      return q || false;
    }
    free(p) {
      const [a, b] = this.ij(p);
      let best = null,
        bd = 1e9;
      for (let j = 0; j < NY; j++)
        for (let i = 0; i < NX; i++)
          if (!this.b[j * NX + i]) {
            const d = (i - a) ** 2 + (j - b) ** 2;
            if (d < bd) {
              bd = d;
              best = [i, j];
            }
          }
      return best;
    }
    route(from, to) {
      const s = this.free(from),
        g = this.free(to);
      if (!s || !g) return null;
      const N = NX * NY,
        cost = new Float32Array(N).fill(1e9),
        prev = new Int32Array(N).fill(-1),
        open = [],
        push = (k, f) => {
          let i = open.push([f, k]) - 1;
          while (i) {
            const q = (i - 1) >> 1;
            if (open[q][0] <= open[i][0]) break;
            [open[q], open[i]] = [open[i], open[q]];
            i = q;
          }
        },
        pop = () => {
          const o = open[0],
            l = open.pop();
          if (open.length) {
            open[0] = l;
            let i = 0;
            for (;;) {
              let a = i * 2 + 1;
              if (a >= open.length) break;
              if (a + 1 < open.length && open[a + 1][0] < open[a][0]) a++;
              if (open[i][0] <= open[a][0]) break;
              [open[i], open[a]] = [open[a], open[i]];
              i = a;
            }
          }
          return o;
        };
      const S = s[1] * NX + s[0],
        G = g[1] * NX + g[0];
      cost[S] = 0;
      push(S, 0);
      while (open.length) {
        const [, k] = pop();
        if (k === G) break;
        const x = k % NX,
          y = (k / NX) | 0;
        for (let dy = -1; dy <= 1; dy++)
          for (let dx = -1; dx <= 1; dx++) {
            const a = x + dx,
              b = y + dy;
            if ((!dx && !dy) || a < 0 || b < 0 || a >= NX || b >= NY) continue;
            const n = b * NX + a;
            if (this.b[n] || (dx && dy && (this.b[y * NX + a] || this.b[b * NX + x]))) continue;
            const c = cost[k] + Math.hypot(dx, dy);
            if (c < cost[n] - 1e-6) {
              cost[n] = c;
              prev[n] = k;
              push(n, c + Math.hypot(a - g[0], b - g[1]));
            }
          }
      }
      if (cost[G] > 1e8) return null;
      let p = [];
      for (let k = G; k >= 0; k = prev[k]) p.push(this.xy(k % NX, (k / NX) | 0));
      p.reverse();
      const goal = this.hit(to[0], to[1]) ? null : to.slice(0, 2);
      if (goal) p.push(goal);
      p.unshift(from.slice(0, 2));
      const q = [p[0]];
      let i = 0;
      while (i < p.length - 1) {
        let j = p.length - 1;
        while (j > i + 1 && !this.clear(p[i], p[j])) j--;
        q.push(p[j]);
        i = j;
      }
      return round(q);
    }
    clear(a, b) {
      const n = Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / 0.05);
      for (let i = 1; i < n; i++) {
        const t = i / n;
        if (this.hit(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, 0.02)) return false;
      }
      return true;
    }
  }
  // round the corners, then step evenly
  function round(q) {
    let p = q.map((a) => [a[0], a[1], 0]);
    for (let n = 0; n < 2; n++) {
      const o = [p[0]];
      for (let i = 0; i < p.length - 1; i++) {
        const a = p[i],
          b = p[i + 1],
          l = V.len(V.sub(b, a)),
          c = Math.min(0.25, 0.22 / (l || 1));
        if (i) o.push(V.mix(a, b, c));
        if (i < p.length - 2) o.push(V.mix(b, a, c));
      }
      o.push(p[p.length - 1]);
      p = o;
    }
    const out = [p[0]];
    let left = 0.04;
    for (let i = 0; i < p.length - 1; i++) {
      let a = p[i];
      const b = p[i + 1];
      let l = V.len(V.sub(b, a));
      while (l >= left) {
        a = V.mix(a, b, left / l);
        out.push(a);
        l = V.len(V.sub(b, a));
        left = 0.04;
      }
      left -= l;
    }
    out.push(p[p.length - 1]);
    return out;
  }
  const near = (parts, name) => {
    const q = parts.find((p) => p.name === name);
    return [(q.min[0] + q.max[0]) / 2 + q.off[0], (q.min[1] + q.max[1]) / 2 + q.off[1], q];
  };

  // ---- a body that follows a route
  class Mover {
    constructor(x, y, h, v, turn) {
      this.p = [x, y, 0];
      this.h = h;
      this.v = v;
      this.w = turn;
      this.s = 0;
      this.sp = 0;
      this.done = [];
    }
    go(r) {
      this.r = r;
      this.i = 0;
    }
    step(dt) {
      // returns true when it has arrived
      const r = this.r;
      if (!r) return true;
      const end = r[r.length - 1],
        left = Math.hypot(end[0] - this.p[0], end[1] - this.p[1]) + (r.length - this.i > 8 ? 1 : 0);
      let q = r[Math.min(r.length - 1, this.i + 5)];
      const a = Math.atan2(q[1] - this.p[1], q[0] - this.p[0]),
        e = left < 0.06 ? 0 : wrap(a - this.h);
      this.h += clamp(e, -this.w * dt, this.w * dt);
      const want =
        left < 0.05
          ? 0
          : this.v * Math.max(0, 1 - Math.abs(e) * 1.15) * clamp(left * 3.2 + 0.1, 0, 1);
      this.sp += (want - this.sp) * (1 - Math.exp(-dt * 7));
      let d = this.sp * dt;
      this.s += d;
      const p0 = this.p.slice();
      while (d > 0 && this.i < r.length - 1) {
        const n = r[this.i + 1],
          l = Math.hypot(n[0] - this.p[0], n[1] - this.p[1]);
        if (l > d) {
          this.p[0] += ((n[0] - this.p[0]) * d) / l;
          this.p[1] += ((n[1] - this.p[1]) * d) / l;
          d = 0;
        } else {
          this.p[0] = n[0];
          this.p[1] = n[1];
          this.i++;
          d -= l;
        }
      }
      const l = this.done[this.done.length - 1];
      if (!l || Math.hypot(l[0] - this.p[0], l[1] - this.p[1]) > 0.05) {
        this.done.push(this.p.slice());
        if (this.done.length > 900) this.done.shift();
      }
      this.moved = Math.hypot(p0[0] - this.p[0], p0[1] - this.p[1]);
      return left < 0.05;
    }
    face(x, y, dt) {
      const e = wrap(Math.atan2(y - this.p[1], x - this.p[0]) - this.h);
      this.h += clamp(e, -this.w * dt, this.w * dt);
      return Math.abs(e) < 0.03;
    }
  }

  // ---- three robots
  const REST = [0.2, 0, 0.62],
    ARM = { a: 0.34, b: 0.3 };
  function arm(m, hand, pitch, grip, red) {
    // hand: gripper centre in the robot's own frame
    const B = chain(T(m.p[0], m.p[1], 0), RZ(m.h)),
      sh = [0.12, 0, 0.345],
      yaw = Math.atan2(hand[1] - sh[1], hand[0] - sh[0]),
      r = Math.hypot(hand[0] - sh[0], hand[1] - sh[1]),
      g = 0.125,
      wr = r - Math.cos(pitch) * g,
      wz = hand[2] - sh[2] - Math.sin(pitch) * g,
      [q1, q2] = two(wr, wz, ARM.a, ARM.b, 1),
      t = chain(B, T(0.12, 0, 0.255), RZ(yaw)),
      s = chain(B, T(...sh), RZ(yaw)),
      e = chain(s, T(Math.cos(q1) * ARM.a, 0, Math.sin(q1) * ARM.a)),
      w = chain(e, T(Math.cos(q2) * ARM.b, 0, Math.sin(q2) * ARM.b)),
      H = chain(w, RY(-pitch)),
      o = 0.012 + 0.05 * grip;
    return {
      L: [
        ["mbase", B, red],
        ["mturret", t, red],
        ["mupper", chain(s, RY(-q1)), red],
        ["mfore", chain(e, RY(-q2)), red],
        ["mhand", H, red],
        ["mfing", chain(H, T(0.07, o, 0)), red],
        ["mfing", chain(H, T(0.07, -o, 0), S1(-1)), red],
      ],
      blob: [m.p[0], m.p[1], 0.42, 0.34, m.h, 0.62],
      tip: at(H, [g + 0.015, 0, 0]),
    };
  }
  const HIP = [
    [0.18, 0.105, 0],
    [0.18, -0.105, 0.5],
    [-0.18, 0.105, 0.5],
    [-0.18, -0.105, 0],
  ];
  function four(m, t, red) {
    // a trot: opposite legs move together
    const go = clamp(m.sp / (m.v * 0.6), 0, 1),
      step = 0.2,
      f = m.s / (step * 2),
      W = f * TAU,
      z = 0.315 + go * 0.006 * Math.sin(W * 2) + 0.004 * Math.sin(t * 2.4) * (1 - go),
      B = chain(T(m.p[0], m.p[1], z), RZ(m.h), RY(go * 0.012 * Math.sin(W * 2 + 1))),
      L = [["qbody", B, red]];
    HIP.forEach(([x, y, a]) => {
      const q = (((f + a) % 1) + 1) % 1,
        sw = q < 0.5,
        fx = (sw ? smooth(q * 2) * 2 - 1 : 1 - (q - 0.5) * 4) * step * 0.5 * go - 0.012,
        fz = sw ? Math.sin(q * TAU) * 0.06 * go : 0,
        [q1, q2] = two(fx, fz + 0.021 - z + 0.01, 0.2, 0.2, -1),
        h = chain(B, T(x, y, -0.01));
      L.push(
        ["qhip", y > 0 ? h : chain(h, S1(-1)), red],
        ["qthigh", chain(h, T(0, y > 0 ? 0.03 : -0.03, 0), RY(-q1)), red],
        [
          "qshin",
          chain(h, T(Math.cos(q1) * 0.2, y > 0 ? 0.03 : -0.03, Math.sin(q1) * 0.2), RY(-q2)),
          red,
        ],
      );
    });
    return { L, blob: [m.p[0], m.p[1], 0.42, 0.26, m.h, 0.55], eye: at(B, [0.33, 0, 0.035]) };
  }
  // walks on two legs; low: 0 standing, 1 crouched; hold: 0 arms swing, 1 both hands forward around the parcel
  function human(m, t, low, hold, red) {
    const go = clamp(m.sp / (m.v * 0.6), 0, 1),
      step = 0.34,
      f = m.s / (step * 2),
      W = f * TAU,
      z = 0.765 - 0.02 * go + go * 0.012 * Math.cos(W * 2) - 0.37 * low,
      lean = 0.05 * go + 0.82 * low + 0.05 * hold * (1 - low),
      G = chain(T(m.p[0], m.p[1], z), RZ(m.h)),
      B = chain(G, RY(lean), RZ(go * 0.07 * Math.sin(W) * (1 - hold))),
      L = [
        ["ubody", B, red],
        [
          "uhead",
          chain(
            B,
            T(0, 0, 0.485),
            RY(-lean * 0.55 + 0.1 * hold),
            RZ(0.12 * Math.sin(t * 0.8) * (1 - go)),
          ),
          red,
        ],
      ];
    [1, -1].forEach((s) => {
      const q = (((f + (s > 0 ? 0 : 0.5)) % 1) + 1) % 1,
        sw = q < 0.5,
        fx = (sw ? smooth(q * 2) * 2 - 1 : 1 - (q - 0.5) * 4) * step * 0.5 * go - 0.02 * low,
        fz = sw ? Math.sin(q * TAU) * 0.085 * go : 0,
        [q1, q2] = two(fx, fz + 0.07 - z, 0.35, 0.35, 1),
        h = chain(G, T(0, s * 0.085, 0)),
        k = [Math.cos(q1) * 0.35, Math.sin(q1) * 0.35],
        e = [k[0] + Math.cos(q2) * 0.35, k[1] + Math.sin(q2) * 0.35];
      L.push(
        ["uthigh", chain(h, RY(-q1)), red],
        ["ushin", chain(h, T(k[0], 0, k[1]), RY(-q2)), red],
        ["ufoot", chain(h, T(e[0], 0, e[1]), RY(sw ? go * 0.35 * Math.cos(q * TAU) : 0)), red],
      );
      const c = Math.cos(lean),
        n = Math.sin(lean),
        sx = 0.4 * n,
        sz = 0.4 * c,
        wave = s * go * 0.42 * Math.sin(W),
        free = [0.1 + 0.24 * Math.sin(-wave), -0.42],
        tx = 0.36 + 0.12 * low,
        tz = (0.2 + 0.12 * low) * (1 - low) + (0.125 - z) * low,
        hx = free[0] + (tx - sx - free[0]) * hold,
        hz = free[1] + (tz - sz - free[1]) * hold,
        [a1, a2] = two(hx, hz, 0.24, 0.25, -1),
        S = chain(G, T(sx, s * (0.215 - 0.012 * hold), sz));
      L.push(
        ["uarm", chain(S, RY(-a1)), red],
        ["ufore", chain(S, T(Math.cos(a1) * 0.24, 0, Math.sin(a1) * 0.24), RY(-a2)), red],
      );
    });
    return {
      L,
      blob: [m.p[0], m.p[1], 0.34, 0.34, m.h, 0.6],
      tip: at(G, [0.36 + 0.12 * low + 0.03, 0, (0.2 + 0.12 * low) * (1 - low) + (0.125 - z) * low]),
      box: chain(
        G,
        T(0.36 + 0.12 * low + 0.03, 0, (0.2 + 0.12 * low) * (1 - low) + (0.125 - z) * low),
      ),
    };
  }
  const vac = (m, red) => ({
    L: [["vac", chain(T(m.p[0], m.p[1], 0), RZ(m.h)), red]],
    blob: [m.p[0], m.p[1], 0.27, 0.27, 0, 0.55],
  });

  // ---- the job, tried until it works
  class Sim {
    constructor(kit, state) {
      this.kit = kit;
      this.E = kit.E;
      this.state = state;
      this.t = 0;
      this.pick("tidy");
    }
    parts() {
      return this.E.states[this.state].parts;
    }
    pick(job, held) {
      this.job = job;
      this.held = held;
      this.tries = 0;
      this.old = [];
      this.start();
    }
    start() {
      const J = this.job;
      this.phase = "think";
      this.wait = 0.5;
      this.red = 0;
      this.back = null;
      this.log = [];
      this.n = 0;
      this.hold = null;
      this.toys = W.sim.toys.map(([n, p]) => ({ n, p: p.slice() }));
      this.hand = REST.slice();
      this.pitch = 0;
      this.grip = 1;
      this.tries++;
      this.low = 0;
      this.arms = 0;
      this.box = W.sim.parcel.slice();
      this.boxM = T(...W.sim.parcel);
      const k = (this.k = W.k * ((W.sim.size && W.sim.size[J]) || 1)),
        st = W.sim.start[J === "carry" && this.held ? "held" : J],
        sp = { carry: [0.82, 2.6], tidy: [1.15, 3.4], look: [0.85, 2.8], clean: [1.5, 9] }[J];
      this.m = new Mover(st[0], st[1], st[2], sp[0] * k, sp[1]);
      this.map = new Map2(
        this.parts(),
        k * (J === "tidy" ? 0.31 : J === "look" ? 0.27 : J === "carry" ? 0.3 : 0.185),
      );
      this.lit = {};
      this.route = null;
      this.say = "Try " + this.tries;
      this.smart = this.tries > 1;
      this.sweep = null;
      this.clean = 0;
      if (J === "carry" && this.held) {
        this.arms = 1;
        this.phase = "lifted";
        this.wait = 0.3;
        this.hold = this.box;
      }
    }
    moved() {
      this.map = new Map2(this.parts(), this.map.r);
      this.smart = true;
      if (this.goal && this.m.r) this.plan(this.goal);
      if (this.job === "clean") this.sweep = null;
    } // furniture was moved: find a new way from here
    plan(g) {
      this.goal = g;
      let r = null;
      if (this.smart) r = this.map.route(this.m.p, g);
      else {
        const a = this.m.p,
          b = g;
        r = round([
          [a[0], a[1]],
          [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2],
          [b[0], b[1]],
        ]);
      }
      this.route = r;
      this.m.go(r);
      if (!r) this.say = "No way through";
      return !!r;
    }
    stops() {
      const P = this.parts(),
        out = (n, d) => {
          const c = near(P, n),
            q = c[2];
          const o = [];
          for (let i = 0; i < 24; i++) {
            const a = (i / 24) * TAU,
              hx = (q.max[0] - q.min[0]) / 2 + d,
              hy = (q.max[1] - q.min[1]) / 2 + d,
              p = [c[0] + Math.cos(a) * hx, c[1] + Math.sin(a) * hy];
            if (!this.map.hit(p[0], p[1]))
              o.push([p, Math.hypot(p[0] - this.m.p[0], p[1] - this.m.p[1])]);
          }
          o.sort((x, y) => x[1] - y[1]);
          return o.length ? o[0][0] : null;
        };
      return W.sim.stops.map((n) => ({ n, at: near(P, n), p: out(n, 0.55 * this.k) }));
    }
    lanes() {
      // back and forth over every free part of the floor, joined by real routes
      const M = this.map,
        L = [];
      this.total = 0;
      const gap = 0.29 * this.k;
      for (let y = 0.28, k = 0; y < 4.4; y += gap, k++) {
        let run = null;
        const row = [];
        for (let x = 0.2; x <= 4.85; x += 0.05) {
          const ok = !M.hit(x, y);
          if (ok) {
            this.total++;
            if (!run) run = [x, x];
            run[1] = x;
          }
          if ((!ok || x > 4.8) && run) {
            if (run[1] - run[0] > 0.12) row.push(run);
            run = null;
          }
        }
        if (k % 2 === 0) row.reverse();
        row.forEach((q) =>
          L.push(
            k % 2 === 0
              ? [
                  [q[1], y],
                  [q[0], y],
                ]
              : [
                  [q[0], y],
                  [q[1], y],
                ],
          ),
        );
      }
      const pts = [];
      let c = this.m.p;
      const left = L.slice();
      while (left.length) {
        let b = 0,
          bd = 1e9,
          rev = false;
        left.forEach((l, i) => {
          [0, 1].forEach((e) => {
            const d = Math.hypot(l[e][0] - c[0], (l[e][1] - c[1]) * 1.6);
            if (d < bd) {
              bd = d;
              b = i;
              rev = !!e;
            }
          });
        });
        const l = left.splice(b, 1)[0];
        const [p, q] = rev ? [l[1], l[0]] : l;
        const r = M.route(c, p);
        if (!r) continue;
        r.forEach((x) => pts.push(x));
        const n = Math.max(2, Math.ceil(Math.hypot(q[0] - p[0], q[1] - p[1]) / 0.04));
        for (let i = 0; i <= n; i++) pts.push([p[0] + ((q[0] - p[0]) * i) / n, p[1], 0]);
        c = [q[0], q[1], 0];
      }
      return pts;
    }
    reach(goal, pitch, grip, dt, sp) {
      const k = 1 - Math.exp(-dt * (sp || 6));
      this.hand = V.mix(this.hand, goal, k);
      this.pitch += (pitch - this.pitch) * k;
      this.grip += (grip - this.grip) * k;
      return V.len(V.sub(this.hand, goal)) < 0.02 && Math.abs(this.grip - grip) < 0.15;
    }
    meter() {
      const m = this.m,
        k = this.k;
      return k === 1 ? m : { p: m.p, h: m.h, s: m.s / k, sp: m.sp / k, v: m.v / k };
    }
    // Mover paths are planar. Resolve body, carried objects and camera
    // in the same local frame at the surveyed height under the chassis.
    groundZ() {
      const [x, y] = this.m.p;
      return W.sim.heightAt?.(x, y);
    }
    heldBox(matrix) {
      const fitted = fit(matrix, this.m.p, this.k);
      const z = this.groundZ();
      return z ? chain(T(0, 0, z), fitted) : fitted;
    }
    near(q) {
      const p = this.m.p,
        k = this.k;
      return [p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k, q[2] * k + (this.groundZ() ?? 0)];
    }
    own(p) {
      const c = Math.cos(-this.m.h),
        s = Math.sin(-this.m.h),
        x = p[0] - this.m.p[0],
        y = p[1] - this.m.p[1];
      return [
        (x * c - y * s) / this.k,
        (x * s + y * c) / this.k,
        (p[2] - (this.groundZ() ?? 0)) / this.k,
      ];
    }
    step(dt) {
      if (this.job === "clean") dt = Math.min(0.06, (dt * 2.2) / this.k);
      this.t += dt;
      const m = this.m,
        P = this.parts();
      if (this.back) {
        // the simulator rewinds
        const b = this.back;
        this.red = Math.max(0, this.red - dt * 0.6);
        if (this.t < b.t) return;
        for (let i = 0; i < Math.ceil(dt * 200) && this.log.length > 1; i++) {
          const q = this.log.pop();
          m.p = q[0];
          m.h = q[1];
          m.s = q[2];
        }
        if (this.log.length < 2) {
          this.old.push(b.trail);
          if (this.old.length > 3) this.old.shift();
          this.start();
        }
        return;
      }
      if (this.wait > 0) {
        this.wait -= dt;
        return;
      }
      const was = [m.p.slice(), m.h, m.s],
        bump = () => {
          if (this.smart) return false;
          const o = this.map.hit(m.p[0], m.p[1], 0.03);
          if (!o) return false;
          this.red = 1;
          this.say = "Bump";
          this.hitAt = m.p.slice();
          this.back = { t: this.t + 0.9, trail: m.done.slice() };
          m.sp = 0;
          return true;
        };
      if (this.job === "tidy") {
        const toy = this.toys.find((q) => !q.in),
          bk = near(P, W.sim.basket),
          k = this.k;
        if (this.phase === "think") {
          if (!toy) {
            this.phase = "done";
            this.say = this.n === 3 ? "Done" : this.n + " of 3";
            this.wait = 3.2;
            this.smart = true;
            return;
          }
          const c = this.m.p,
            d = Math.atan2(c[1] - toy.p[1], c[0] - toy.p[0]);
          let best = null;
          for (let i = 0; i < 16 && !best; i++) {
            const a = d + (i % 2 ? 1 : -1) * Math.ceil(i / 2) * 0.39,
              q = [toy.p[0] + Math.cos(a) * 0.5 * k, toy.p[1] + Math.sin(a) * 0.5 * k];
            if (!this.map.hit(q[0], q[1])) best = q;
          }
          if (!best || !this.plan(best)) {
            toy.in = true;
            return;
          }
          this.phase = "go";
        } else if (this.phase === "go") {
          this.reach(REST, 0, 1, dt, 5);
          if (m.step(dt)) this.phase = "turn";
          else if (bump()) return;
        } else if (this.phase === "turn") {
          m.sp = 0;
          if (m.face(toy.p[0], toy.p[1], dt)) this.phase = "down";
        } else if (this.phase === "down") {
          if (this.reach(V.add(this.own(toy.p), [0, 0, 0.015]), -Math.PI / 2 + 0.12, 1, dt))
            this.phase = "grab";
        } else if (this.phase === "grab") {
          if (this.reach(V.add(this.own(toy.p), [0, 0, 0.015]), -Math.PI / 2 + 0.12, 0.75, dt, 9)) {
            this.hold = toy;
            this.phase = "lift";
          }
        } else if (this.phase === "lift") {
          if (this.reach(REST, -0.25, 0.75, dt, 5)) {
            const c = m.p,
              a0 = Math.atan2(c[1] - bk[1], c[0] - bk[0]);
            let best = null;
            for (let i = 0; i < 20 && !best; i++) {
              const a = a0 + (i % 2 ? 1 : -1) * Math.ceil(i / 2) * 0.32,
                q = [
                  bk[0] + Math.cos(a) * (W.sim.stand || 0.58),
                  bk[1] + Math.sin(a) * (W.sim.stand || 0.58),
                ];
              if (!this.map.hit(q[0], q[1])) best = q;
            }
            if (best && this.plan(best)) this.phase = "carry";
          }
        } else if (this.phase === "carry") {
          this.reach(REST, -0.25, 0.75, dt, 5);
          if (m.step(dt)) this.phase = "aim";
          else if (bump()) return;
        } else if (this.phase === "aim") {
          m.sp = 0;
          if (m.face(bk[0], bk[1], dt)) this.phase = "over";
        } else if (this.phase === "over") {
          if (this.reach(this.own([bk[0], bk[1], W.sim.drop]), -Math.PI / 2 + 0.15, 0.75, dt)) {
            this.hold.p = this.near(arm(this.meter(), this.hand, this.pitch, this.grip, 0).tip);
            this.hold.in = true;
            this.hold.fall = this.hold.p.slice();
            this.hold = null;
            this.n++;
            this.phase = "open";
            this.say = this.n + " of 3";
          }
        } else if (this.phase === "open") {
          if (
            this.reach(
              this.own([bk[0], bk[1], W.sim.drop + 0.06 * k]),
              -Math.PI / 2 + 0.15,
              1,
              dt,
              7,
            )
          )
            this.phase = "think";
        } else if (this.phase === "done") {
          this.tries = 0;
          this.old = [];
          this.start();
          this.say = "Try 1";
        }
        this.toys.forEach((q, i) => {
          if (q.fall) {
            const g = [bk[0] + (i - 1) * 0.07 * k, bk[1] + (i % 2) * 0.05 * k, W.sim.rest];
            q.p[2] = Math.max(g[2], q.p[2] - dt * 1.4);
            q.p[0] += (g[0] - q.p[0]) * dt * 5;
            q.p[1] += (g[1] - q.p[1]) * dt * 5;
          }
        });
      } else if (this.job === "carry") {
        const ease = (k, v, sp) => {
            this[k] += (v - this[k]) * (1 - Math.exp(-dt * sp));
            return Math.abs(this[k] - v) < 0.025;
          },
          beside = (q) => {
            const a0 = Math.atan2(m.p[1] - q[1], m.p[0] - q[0]);
            for (let i = 0; i < 20; i++) {
              const a = a0 + (i % 2 ? 1 : -1) * Math.ceil(i / 2) * 0.32,
                p = [q[0] + Math.cos(a) * 0.51 * this.k, q[1] + Math.sin(a) * 0.51 * this.k];
              if (!this.map.hit(p[0], p[1])) return p;
            }
            return null;
          };
        if (this.phase === "think") {
          const p = beside(this.box);
          if (!p || !this.plan(p)) {
            this.say = "No way through";
            this.wait = 1.5;
            return;
          }
          this.phase = "go";
        } else if (this.phase === "go") {
          if (m.step(dt)) this.phase = "turn";
          else if (bump()) return;
        } else if (this.phase === "turn") {
          m.sp *= Math.exp(-dt * 7);
          if (m.face(this.box[0], this.box[1], dt)) this.phase = "down";
        } else if (this.phase === "down") {
          m.sp = 0;
          ease("arms", 1, 5);
          if (ease("low", 1, 4)) this.phase = "lift";
        } else if (this.phase === "lift") {
          this.hold = this.box;
          if (ease("low", 0, 4)) this.phase = "lifted";
        } else if (this.phase === "lifted") {
          this.hold = this.box;
          const p = beside(W.sim.goal);
          if (!p || !this.plan(p)) {
            this.say = "No way through";
            this.wait = 1.5;
            return;
          }
          this.phase = "carry";
        } else if (this.phase === "carry") {
          if (m.step(dt)) this.phase = "aim";
          else if (bump()) return;
        } else if (this.phase === "aim") {
          m.sp *= Math.exp(-dt * 7);
          if (m.face(W.sim.goal[0], W.sim.goal[1], dt)) this.phase = "put";
        } else if (this.phase === "put") {
          m.sp = 0;
          if (ease("low", 1, 4)) {
            const q = human(this.meter(), this.t, this.low, this.arms, 0);
            this.box = this.near(q.tip);
            this.boxM = this.heldBox(q.box);
            this.hold = null;
            this.phase = "up";
          }
        } else if (this.phase === "up") {
          ease("arms", 0, 4);
          if (ease("low", 0, 4)) {
            this.phase = "done";
            this.say = "Done";
            this.wait = 2.8;
          }
        } else if (this.phase === "done") {
          this.tries = 0;
          this.old = [];
          this.start();
        }
      } else if (this.job === "look") {
        if (this.phase === "think") {
          this.st = this.stops();
          while (this.n < this.st.length && !this.st[this.n].p) this.n++;
          if (this.n >= this.st.length) {
            this.phase = "done";
            this.say = "Done";
            this.wait = 2.6;
            return;
          }
          if (!this.plan(this.st[this.n].p)) {
            this.n++;
            return;
          }
          this.phase = "go";
        } else if (this.phase === "go") {
          if (m.step(dt)) this.phase = "turn";
          else if (bump()) return;
        } else if (this.phase === "turn") {
          m.sp *= Math.exp(-dt * 6);
          const q = this.st[this.n].at;
          if (m.face(q[0], q[1], dt)) {
            this.phase = "see";
            this.see = 0;
          }
        } else if (this.phase === "see") {
          this.see += dt;
          if (this.see > 1.3) {
            this.lit[this.st[this.n].n] = this.t;
            this.n++;
            this.say = this.n + " of 4";
            this.phase = "think";
          }
        } else if (this.phase === "done") {
          this.tries = 0;
          this.old = [];
          this.start();
        }
      } else {
        if (this.phase === "think") {
          this.smart = true;
          if (!this.sweep) {
            this.sweep = this.lanes();
            m.done = [];
            this.seen = new Set();
          }
          this.route = null;
          m.go(this.sweep);
          this.phase = "go";
        } else if (this.phase === "go") {
          if (!this.sweep) {
            this.phase = "think";
            return;
          }
          const end = m.step(dt);
          const M = this.map;
          const gap = 0.29 * this.k;
          for (let y = 0.28; y < 4.4; y += gap)
            if (Math.abs(y - m.p[1]) < 0.16 * this.k)
              for (let x = 0.2; x <= 4.85; x += 0.05)
                if (Math.abs(x - m.p[0]) < Math.max(0.06, 0.17 * this.k) && !M.hit(x, y))
                  this.seen.add(Math.round(x * 20) + ":" + Math.round(y * 100));
          this.clean = Math.min(1, this.seen.size / this.total);
          this.say = Math.round(this.clean * 100) + "%";
          if (end || m.i >= this.sweep.length - 1) {
            this.phase = "done";
            this.wait = 2.6;
          }
        } else if (this.phase === "done") {
          this.tries = 0;
          this.start();
        }
      }
      if (!this.smart && (m.sp > 0.01 || Math.abs(wrap(m.h - was[1])) > 1e-3)) this.log.push(was);
    }
    draw(cam, o) {
      o = o || {};
      const K = this.kit,
        m = this.m,
        P = this.parts(),
        k = o.k == null ? 1 : o.k;
      P.forEach((p) => {
        const a = this.lit[p.name];
        p.glow = a
          ? 0.22 * Math.exp(-(this.t - a) * 1.1)
          : this.job === "look" && this.phase === "see" && this.st[this.n].n === p.name
            ? 0.16 * Math.sin(Math.min(1, this.see) * Math.PI)
            : 0;
      });
      this.E.draw(this.state, cam, {
        moved: true,
        rag: 0,
        cut: o.cut,
        dir: o.dir,
        over: () => {
          if (this.job === "clean") K.band(cam, m.done, 0.15, [0.25, 0.82, 0.79], 0.34 * k);
          this.old.forEach((q, i) => {
            K.band(cam, q, 0.02, [1, 0.42, 0.37], 0.5 * k);
            const e = q[q.length - 1];
            if (e) {
              const z = 0.024,
                a = 0.1;
              K.wire(
                cam,
                [
                  [
                    [e[0] - a, e[1] - a, z],
                    [e[0] + a, e[1] + a, z],
                  ],
                  [
                    [e[0] - a, e[1] + a, z],
                    [e[0] + a, e[1] - a, z],
                  ],
                ],
                0.02,
                [1, 0.42, 0.37],
                0.9 * k,
                true,
              );
            }
          });
          if (this.back)
            K.band(
              cam,
              m.done.slice(0, this.log.length ? undefined : 0),
              0.02,
              [1, 0.42, 0.37],
              0.55 * k,
            );
          else if (this.job !== "clean") {
            K.band(cam, m.done.slice(-160), 0.02, [1, 1, 1], 0.5 * k);
            if (this.route && (this.phase === "go" || this.phase === "carry")) {
              const d = this.route.slice(m.i),
                s = [];
              for (let i = 0; i + 2 < d.length; i += 5) s.push(d[i], d[i + 2], null);
              K.band(cam, s, 0.022, [0.25, 0.92, 0.88], k);
            }
          }
        },
      });
      const kk = this.k,
        mm = this.meter(),
        r =
          this.job === "tidy"
            ? arm(mm, this.hand, this.pitch, this.grip, this.red * 0.75)
            : this.job === "carry"
              ? human(mm, this.t, this.low, this.arms, this.red * 0.75)
              : this.job === "look"
                ? four(mm, this.t, this.red * 0.75)
                : vac(mm, 0),
        own = this.job === "clean" && W.sim.sweeper && K.gear,
        L = own ? [] : fitAll(r.L, m.p, kk).slice(),
        B = [r.blob.map((x, i) => (i === 2 || i === 3 ? x * kk : x))];
      // A surveyed verge can rise above the datum of the equipment bench.
      const floor = this.groundZ();
      if (floor) for (const q of L) q[1] = chain(T(0, 0, floor), q[1]);
      if (this.job === "tidy") {
        if (this.hold) this.hold.p = this.near(r.tip);
        this.toys.forEach((q) => {
          L.push([q.n, chain(T(...q.p), SK(kk * (W.sim.toySize || 1)))]);
          if (!q.in && q !== this.hold) B.push([q.p[0], q.p[1], 0.1 * kk, 0.1 * kk, 0, 0.5]);
        });
      }
      if (this.job === "carry") {
        if (this.hold) {
          this.box = this.near(r.tip);
          this.hold = this.box;
          this.boxM = this.heldBox(r.box);
        } else {
          this.box[2] = Math.max(0.115 * kk, this.box[2] - 0.02 * kk);
          if (kk !== 1 && this.boxM[0] === 1 && this.boxM[1] === 0)
            this.boxM = chain(T(...this.box), SK(kk));
          this.boxM[14] = this.box[2];
          B.push([this.box[0], this.box[1], 0.24 * kk, 0.26 * kk, 0, 0.5]);
        }
        L.push([W.sim.box || "parcel", this.boxM]);
      }
      if (own)
        L.push(
          ...fitAll(
            [[W.sim.sweeper, chain(T(m.p[0], m.p[1], 0), RZ(m.h)), this.red * 0.75]],
            m.p,
            kk,
          ),
        );
      if (W.sim.idle) L.push(...W.sim.idle(this.t));
      const [A, O] = K.split(L);
      // Loose items left behind still sit on the bench.
      if (floor && B.length > 1) K.blobs(cam, B.splice(1), 0);
      K.blobs(cam, B, floor);
      K.shade(cam, A, 0.28 * k, W.sun, W.room, floor);
      K.draw(cam, A, { k });
      if (O.length) {
        K.gear.shade(cam, O, 0.28 * k, W.sun, W.room);
        K.gear.draw(cam, O, { k });
      }
      this.top = [
        m.p[0],
        m.p[1],
        (floor ?? 0) +
          kk *
            (this.job === "carry"
              ? 1.55
              : this.job === "tidy"
                ? 0.95
                : this.job === "look"
                  ? 0.52
                  : 0.3),
      ];
      if (this.red > 0)
        K.ring(
          cam,
          [m.p[0], m.p[1], (floor ?? 0) + 0.03],
          (0.34 + (1 - this.red) * 0.3) * kk,
          [1, 0.36, 0.3],
          this.red * k,
          0.014,
          false,
        );
      if (this.job === "look") {
        const s = this.phase === "see" ? smooth(Math.min(1, this.see * 3)) : 0.35,
          q = this.st && this.st[Math.min(this.n, 3)];
        const f = [Math.cos(m.h), Math.sin(m.h), 0.18];
        const ey = this.near(r.eye);
        K.cone(
          cam,
          ey,
          q && this.phase === "see" ? [q.at[0], q.at[1], 0.55] : V.add(ey, f),
          0.7,
          1.3,
          0.22 + 0.45 * s,
          0.4 + 0.55 * s,
          this.phase === "see" ? [0.35, 0.95, 0.9] : null,
        );
      }
    }
  }
  // where a 3D point lands in the picture, 0..1 from the top left
  const spot = (cam, p) => {
    const m = cam.m,
      x = m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12],
      y = m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13],
      w = m[3] * p[0] + m[7] * p[1] + m[11] * p[2] + m[15];
    return [(x / w + 1) / 2, (1 - y / w) / 2];
  };
  Object.assign(window.Place, {
    Kit,
    Twin,
    Sim,
    spot,
    dog,
    track,
    actor,
    robot,
    person,
    life,
    plan,
    PLACES,
    define,
    use,
    fit,
    fitAll,
    SK,
    round,
    at,
    wrap,
    LONG,
    dogAt,
    VAC,
    WHO,
    PH,
    arm,
    four,
    human,
    vac,
    Mover,
    Map2,
    chain,
    T,
    RZ,
    RX,
    RY,
  });
})();
