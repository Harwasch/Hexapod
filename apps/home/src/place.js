// Draws one 3D place into any number of ordinary 2D canvases on the page.
// One hidden WebGL canvas does the work; each view gets a copy.
(function () {
  "use strict";
  const V = {
    sub: (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]],
    add: (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]],
    mul: (a, s) => [a[0] * s, a[1] * s, a[2] * s],
    dot: (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2],
    cross: (a, b) => [
      a[1] * b[2] - a[2] * b[1],
      a[2] * b[0] - a[0] * b[2],
      a[0] * b[1] - a[1] * b[0],
    ],
    len: (a) => Math.hypot(a[0], a[1], a[2]),
    norm: (a) => {
      const l = Math.hypot(a[0], a[1], a[2]) || 1;
      return [a[0] / l, a[1] / l, a[2] / l];
    },
    mix: (a, b, t) => [
      a[0] + (b[0] - a[0]) * t,
      a[1] + (b[1] - a[1]) * t,
      a[2] + (b[2] - a[2]) * t,
    ],
  };
  const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
  const smooth = (x) => {
    x = clamp(x, 0, 1);
    return x * x * (3 - 2 * x);
  };

  function viewProj(eye, to, fovy, aspect, near, far, shift) {
    const f = V.norm(V.sub(to, eye)),
      s = V.norm(V.cross(f, [0, 0, 1])),
      u = V.cross(s, f);
    const t = 1 / Math.tan(fovy / 2),
      a = (far + near) / (near - far),
      b = (2 * far * near) / (near - far);
    const view = [
      s[0],
      u[0],
      -f[0],
      0,
      s[1],
      u[1],
      -f[1],
      0,
      s[2],
      u[2],
      -f[2],
      0,
      -V.dot(s, eye),
      -V.dot(u, eye),
      V.dot(f, eye),
      1,
    ];
    const p = [
      t / aspect,
      0,
      0,
      0,
      0,
      t,
      0,
      0,
      -(shift ? shift[0] : 0),
      -(shift ? shift[1] : 0),
      a,
      -1,
      0,
      0,
      b,
      0,
    ];
    const m = new Float32Array(16);
    for (let c = 0; c < 4; c++)
      for (let r = 0; r < 4; r++)
        m[c * 4 + r] =
          p[r] * view[c * 4] +
          p[4 + r] * view[c * 4 + 1] +
          p[8 + r] * view[c * 4 + 2] +
          p[12 + r] * view[c * 4 + 3];
    return { m, f, s, u, t, aspect, eye, shift: shift || [0, 0] };
  }

  const NOISE = `
    float h3(vec3 p){p=fract(p*.3183099+vec3(.1,.17,.13));p*=17.;return fract(p.x*p.y*p.z*(p.x+p.y+p.z));}
    float n3(vec3 x){vec3 i=floor(x),f=fract(x);f=f*f*(3.-2.*f);
      return mix(mix(mix(h3(i),h3(i+vec3(1,0,0)),f.x),mix(h3(i+vec3(0,1,0)),h3(i+vec3(1,1,0)),f.x),f.y),
                 mix(mix(h3(i+vec3(0,0,1)),h3(i+vec3(1,0,1)),f.x),mix(h3(i+vec3(0,1,1)),h3(i+vec3(1,1,1)),f.x),f.y),f.z);}`;
  // Is this point in a fixed camera's picture, and is nothing in front of it? 0..1, growing outward while k goes from 0 to 1.
  const SEES = `
    float far(sampler2D d,vec2 u){ vec3 e=texture2D(d,u).rgb; return dot(e,vec3(1.,1./255.,1./65025.))*9.; }
    float sees(mat4 m,sampler2D d,vec3 w,float k){ if(k<=0.) return 0.; vec4 q=m*vec4(w,1.); if(q.w<.05) return 0.; vec2 u=q.xy/q.w; vec2 e=1.-smoothstep(vec2(.93),vec2(1.),abs(u)); u=u*.5+.5; float b=q.w-.035-.012*q.w,t=.0009;
      float o=step(b,far(d,u+vec2(t,t)))+step(b,far(d,u+vec2(-t,t)))+step(b,far(d,u+vec2(t,-t)))+step(b,far(d,u-vec2(t,t))); return e.x*e.y*o*.25*(1.-smoothstep(k*8.5-.6,k*8.5,q.w)); }`;
  const VS = `precision highp float; attribute vec3 p; attribute vec2 t; uniform mat4 vp; uniform vec3 lo,sz,off; uniform vec4 wind; varying vec2 uv; varying vec3 w;
    void main(){ w=lo+p*sz; uv=t; vec3 o=off; if(wind.x>0.){ float h=max(w.z-wind.z-.08,0.); h=h*h/(h+.35); o+=wind.x*h*vec3(sin(wind.y*1.7+w.x*2.3+w.y*1.7)+.4*sin(wind.y*4.3+w.y*9.),.7*cos(wind.y*1.4+w.x*1.9+w.z*2.),0.); } gl_Position=vp*vec4(w+o,1.); }`;
  // Light and coverage are unique to each twig. Its atlas column selects
  // the detailed cut-out. Use this same test in every pass, including scans.
  const sprig = (paint = false) => `
    uniform sampler2D sprigs;
    float edgeCoverage=1.;
    float leaf(vec2 t) {
      if (t.y < .890625 || t.x >= .6875) return 1.;
      vec2 q=t*256.;
      float i=mod(floor(q.x),16.);
      vec2 st=(fract(q)*8.-1.)/6.;
      vec2 uv=(vec2(mod(i,4.),floor(i*.25))+st)/4.;
      float mask=texture2D(sprigs,uv).${paint ? "g" : "r"};
      if(mask<.285) discard;
      // Soften surviving edge fragments with the existing filtered sample.
      // The cut threshold stays identical for depth, colour and picking.
      edgeCoverage=.54+.46*smoothstep(.285,.48,mask);
      return .61+.64*mask;
    }`;

  function hitsLeaf(s, i, u, v) {
    const ix = s.idxData,
      t = s.uvData;
    const at = (j) =>
      (((1 - u - v) * t[2 * ix[i] + j] + u * t[2 * ix[i + 1] + j] + v * t[2 * ix[i + 2] + j]) *
        2048) /
      65535;
    const y = at(1);
    if (y < 1824) return true;
    const x = at(0);
    if (x >= 1408) return true;
    const tile = Math.floor(x / 8) % 16;
    const pixel = (q, i) => Math.min(511, Math.max(0, Math.floor(128 * (i + ((q % 8) - 1) / 6))));
    return s.mask[4 * (pixel(x, tile % 4) + 512 * pixel(y, tile >> 2))] >= 73;
  }

  // The sunlit cutaway needs only the atlas and the leaf test. Compiling
  // separately also drops the coverage taps and unused interpolators on mobile.
  const DAY = `precision highp float;
    varying vec2 uv; uniform sampler2D tex; uniform float ghost;
    ${sprig()}
    void main(){vec3 c=texture2D(tex,uv).rgb*leaf(uv);
      gl_FragColor=vec4(c*ghost,ghost)*edgeCoverage;}`;

  // An opaque surface carries the view through to the bed. Bend two scales of
  // ripples with the channel, before applying scan coverage or camera visibility.
  const GLINT = `
    if(flow.x<0.){
      // A little wind on standing water. The baked silt shows through
      // between short, broken highlights at grazing angles.
      vec2 p=w.xy*vec2(14.,47.);
      float t=flow.y*.52;
      float ripple=n3(vec3(p.x,p.y+t,t*.31))*.6+n3(vec3(p*1.83,t*.6))*.4;
      float grazing=pow(1.-abs(normalize(eye-w).z),3.);
      c=mix(c,vec3(.78,.73,.59),.28*grazing+.41*smoothstep(.68,.92,ripple));
      old=c;
    } else if(flow.x>1.5) {
      // World-scale, folded projections keep grain on the steepest banks.
      vec3 r=w*4.;
      vec2 a=abs(fract((r.xy+r.z*vec2(.28,.81))*.5)*2.-1.);
      vec2 b=abs(fract((r.zy-r.x*vec2(.37,.25))*.5)*2.-1.);
      float rock=texture2D(tex,vec2(.882,.632)+.111*a).g;
      float dust=texture2D(tex,vec2(.882,.632)+.111*b).g;
      float fleck=(rock+.65*dust-.68);
      c*=clamp(1.+fleck*(flow.x>2.5?1.92:1.22),.56,1.52);
      if(flow.x>2.5){
        float h=w.z+.1692+fleck*.015;
        c*=.58+.42*smoothstep(.002,.04,h);
        c+=.18*(1.-smoothstep(.0,.003,abs(h-.004)));
      }
      old=c;
    } else if(flow.x>0.){
      float x=w.x*2.6, y=w.y*2.6, t=flow.y;
      float across=y-.446*x-1.42*sin(.57*x-.22)-.12*sin(1.43*x);
      vec3 r=vec3(x-t*.48,across+.08*sin(x*3.4-t),t*.22);
      float a=n3(r*vec3(4.,13.,1.)), b=n3(r*vec3(9.,25.,2.)+a*.5);
      // The bed carries local depth and wakes from individual emergent stones.
      vec2 p=vec2(x/13.,y/11.96);
      vec3 bed=texture2D(tex,(vec2(1464.5,1288.5)+vec2(319.,239.)*p)/2048.).rgb;
      float riffle=bed.r;
      float ripple=.57*a+.43*b;
      float tree=clamp(bed.g+(b-.5)*.45,0.,1.);
      c=mix(c,vec3(.115,.157,.067),tree*(.12+.19*b));
      float grazing=pow(1.-abs(normalize(eye-w).z),3.);
      vec3 sky=mix(vec3(.73,.86,.94),vec3(.96,.52,.27),eve);
      c=mix(c,sky,(grazing*.57+.145*smoothstep(.54,.93,ripple))*(1.-.7*tree));
      c+=sky*(.205*smoothstep(.78,.95,ripple)*bed.b+.046*(ripple-.49));
      c+=vec3(.82,.85,.8)*riffle*(.065+.67*smoothstep(.55,.77,b));
      old=c;
    }`;
  // Only the sprig parts sway. Static daylight surfaces have neither
  // wind nor a tool offset, even when the crew is animated.
  const STILL = `precision highp float;
    attribute vec3 p; attribute vec2 t; uniform mat4 vp; uniform vec3 lo,sz;
    varying vec2 uv; varying vec3 w;
    void main(){w=lo+p*sz; uv=t; gl_Position=vp*vec4(w,1.);}`;
  // Daylight on the stream and its banks keeps the moving reflections,
  // wet line and projected rock grain. These surfaces have no leaf holes.
  const BANK = `precision highp float;
    varying vec2 uv; varying vec3 w; uniform sampler2D tex;
    uniform vec2 flow; uniform vec3 eye; const float eve=0.;
    ${NOISE}
    void main(){vec3 c=texture2D(tex,uv).rgb, old=c;
      ${GLINT}
      gl_FragColor=vec4(c,1.);}`;
  const SOLID = `precision highp float;
    varying vec2 uv; uniform sampler2D tex;
    void main(){gl_FragColor=vec4(texture2D(tex,uv).rgb,1.);}`;

  // In close views a second scale of scan detail follows steep surfaces.
  // Two folded world projections avoid stretching down banks or across
  // the caps of rectangular charts. The tiles have a neutral mean of 0.5.
  const GRAIN = `
    if(grain>0.){
      bool bark=grain==2.;
      vec3 p=w*(bark?vec3(5.3,5.3,2.4):vec3(3.56));
      vec2 a=abs(fract(p.xy+vec2(.19,.79)*p.z)*2.-1.);
      vec2 b=abs(fract(p.yz+vec2(.28,.66)*p.x)*2.-1.);
      vec2 tile=vec2(1463.,1543.+80.*(grain-1.));
      float d=texture2D(tex,(tile+66.*a)/2048.).r-.5;
      float f=texture2D(tex,(tile+66.*b)/2048.).r-.5;
      float strength = bark ? .91 : (grain==4. ? .34 : .68);
      c*=clamp(1.+(d+f)*strength,.51,1.55);
      old=c;
    }`;

  const FS = (
    derivatives,
    flowing = false,
    cutout = false,
  ) => `${derivatives ? "#extension GL_OES_standard_derivatives : enable" : ""}
    precision highp float; ${cutout ? sprig() + "uniform float grain;" : ""} varying vec2 uv; varying vec3 w; ${flowing ? "uniform vec2 flow; uniform vec3 eye;" : ""}uniform sampler2D tex,cov; uniform float useCov,cut,dir,rag,lift,ghost,soft,pov,eve,live,dim; uniform mat4 ca,cb; uniform sampler2D tex2,da,db; uniform vec2 ck; uniform vec4 hide; ${NOISE} ${SEES}
    void main(){
      float cap=0.,stub=0.; { float q=w.z>1.45?.52:0.; bool X=w.x<hide.x+q,Y=w.y>hide.y-q; if((X&&w.z>hide.z)||(Y&&w.z>hide.w)) discard; if(X||Y) stub=step(.012,w.z); if(X) cap=smoothstep(.028,.018,hide.z-w.z); if(Y) cap=max(cap,smoothstep(.028,.018,hide.w-w.z)); } // a wall in the way sinks to a low edge
      // Ordinary cutaway views have neither a wipe nor a coverage boundary.
      float n=0.;
      if(rag>0. || dir!=0. || useCov>0.) n=n3(w*7.)*.7+n3(w*19.)*.3;
      if(rag>0.){ float d=min(min(2.65-w.z,5.-w.x),w.y); float e=(n*.34+.02*step(.5,fract(w.z*9.)))*rag; if(d<e-.03 && (w.y>4.5||w.x<.04||w.z<.02)) discard; }
      if(dir!=0.){ float s=(w.x+w.y*.35+(n-.5)*.5-cut)*dir; if(s>0.) discard; }
      vec3 c=texture2D(tex,uv).rgb,old=c; float a=1.; if(eve>0.) c=mix(c,texture2D(tex2,uv).rgb,eve);
      ${cutout ? "float luma=leaf(uv); c*=luma; old*=luma;" : ""}
      ${cutout ? GRAIN : ""}
      ${flowing ? GLINT : ""}
      if(live>0.){ float s=max(sees(ca,da,w,ck.x),sees(cb,db,w,ck.y)); s=smoothstep(.3,.7,s); float l=dot(old,vec3(.2126,.7152,.0722)); vec3 was=mix(vec3(.05+.34*pow(l,.85))*vec3(.95,.98,1.),old*.4,.22)*(1.-.5*eve); c=mix(c,mix(was,c,s),live);
        vec4 q=ca*vec4(w,1.),r=cb*vec4(w,1.); float g=max(ck.x<1.&&ck.x>0.?1.-smoothstep(.0,.09,abs(q.w-ck.x*8.5+.35)):0.,ck.y<1.&&ck.y>0.?1.-smoothstep(.0,.09,abs(r.w-ck.y*8.5+.35)):0.); c=mix(c,vec3(1.),g*s*.75*live); }
      if(useCov>0.){
        vec2 k=texture2D(cov,uv).rg; const float e_=.0011; k=max(k,max(max(texture2D(cov,uv+vec2(e_,0.)).rg,texture2D(cov,uv-vec2(e_,0.)).rg),max(texture2D(cov,uv+vec2(0.,e_)).rg,texture2D(cov,uv-vec2(0.,e_)).rg))); float seen=max(pov,smoothstep(.02,.5,k.r+(n-.5)*.35*step(.001,k.r))), done=k.g+(n-.5)*.16*step(.002,k.g)*step(k.g,.995);
        float l=dot(c,vec3(.2126,.7152,.0722)); vec3 grey=vec3(.075+.44*pow(l,.8))*vec3(.96,.99,1.)*(1.-dim);
        float need=mix(1.-smoothstep(.42,.58,done),1.-k.g,soft); float fw=${derivatives ? "max(fwidth(done),.004)" : ".004"}; float edge=(1.-smoothstep(.6,1.8,abs(done-.5)/fw))*step(.02,k.g)*(1.-smoothstep(.02,.12,fw));
        c=mix(c,grey,need*useCov); c=mix(c,vec3(1.),edge*.6*useCov*(1.-soft));
        a=mix(1.,seen,useCov); if(a<.03) discard; c=mix(vec3(.055,.059,.059),c,a);
      }
      if(dir!=0.){ float s=abs(w.x+w.y*.35+(n-.5)*.5-cut); c=mix(vec3(1.),c,smoothstep(0.,.05,s)); }
      c=mix(c,vec3(.2,.21,.215),stub); c=mix(c,vec3(.93),cap*.9); c+=lift; gl_FragColor=vec4(c*ghost,ghost)${cutout ? "*edgeCoverage" : ""}; }`;
  const PV = `precision highp float; attribute vec3 p; attribute vec2 t; uniform vec3 lo,sz; varying vec3 w; void main(){ w=lo+p*sz; gl_Position=vec4(t*2.-1.,0.,1.); }`;
  const PF = `precision highp float; varying vec3 w; uniform vec3 at,eye; uniform vec2 rad,amt; ${NOISE}
    void main(){ float d=distance(w,at)*(1.+.25*(n3(w*4.)-.5)); float s=(1.-smoothstep(rad.x*.45,rad.x,d))*amt.x, k=(1.-smoothstep(rad.y*.3,rad.y,d))*amt.y; gl_FragColor=vec4(s,k,0.,1.); }`;
  const LV = `precision highp float; attribute vec4 q; uniform mat4 vp; uniform float ps; varying float a; void main(){ a=q.w; gl_Position=vp*vec4(q.xyz,1.); gl_PointSize=ps; }`;
  const LF = `precision highp float; varying float a; uniform vec4 col; uniform float dot_; void main(){ float k=1.; if(dot_>0.){ float d=length(gl_PointCoord-.5); k=1.-smoothstep(.4,.5,d);} gl_FragColor=vec4(col.rgb,1.)*col.a*a*k; }`;
  const SV = `precision highp float; attribute vec4 q; uniform mat4 vp; varying vec2 c; void main(){ c=q.zw; gl_Position=vp*vec4(q.xy,.021,1.); }`;
  const SF = `precision highp float; varying vec2 c; uniform float k; void main(){ vec2 d=max(abs(c)-.52,0.)/.48; float a=pow(1.-clamp(length(d),0.,1.),2.)*k; gl_FragColor=vec4(0.,0.,0.,a); }`;

  // At 16 pixels per shoot and below, use the outline of the whole
  // spray. Filter density within one tile so disconnected blades form
  // small contiguous clusters without leaking into the next species.
  function farCrown(data, n, x, y, size, hist) {
    const last = size - 1;
    const density = (u, v) => data[((y + clamp(v, 0, last)) * n + x + clamp(u, 0, last)) * 4 + 2];
    hist.fill(0);
    for (let j = 0; j < size; j++)
      for (let i = 0; i < size; i++) {
        const index = ((y + j) * n + x + i) * 4;
        const total =
          4 * density(i, j) +
          2 * (density(i + 1, j) + density(i - 1, j) + density(i, j + 1) + density(i, j - 1)) +
          density(i + 1, j + 1) +
          density(i - 1, j - 1) +
          density(i + 1, j - 1) +
          density(i - 1, j + 1);
        const weight = size === 16 ? 0.57 : 1;
        const alpha = Math.round(data[index] * (1 - weight) + (weight * total) / 16);
        data[index] = alpha;
        hist[alpha]++;
      }
  }

  class Engine {
    constructor(gl, canvas) {
      this.gl = gl;
      this.canvas = canvas;
      this.states = {};
      this.views = [];
      this.covs = {};
      gl.getExtension("OES_element_index_uint");
      const derivatives = gl.getExtension("OES_standard_derivatives");
      this.aniso = gl.getExtension("EXT_texture_filter_anisotropic");
      // Without derivatives there is still a complete legacy kit path.
      this.derivatives = derivatives;
      this.main = this.prog(VS, FS(derivatives));
      this.paintP = this.prog(PV, PF);
      this.line = this.prog(LV, LF);
      this.shadow = this.prog(SV, SF);
      this.dyn = gl.createBuffer();
      this.gl2 =
        typeof WebGL2RenderingContext !== "undefined" && gl instanceof WebGL2RenderingContext;
      this.eve = null;
      this.white = this.tex(new Uint8Array([255, 255, 0, 255]), 1);
    }
    prog(v, f) {
      const gl = this.gl,
        p = gl.createProgram();
      [
        [gl.VERTEX_SHADER, v],
        [gl.FRAGMENT_SHADER, f],
      ].forEach(([k, s]) => {
        const o = gl.createShader(k);
        gl.shaderSource(o, s);
        gl.compileShader(o);
        if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(o));
        gl.attachShader(p, o);
      });
      gl.linkProgram(p);
      const u = {},
        a = {},
        n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS),
        m = gl.getProgramParameter(p, gl.ACTIVE_ATTRIBUTES);
      for (let i = 0; i < n; i++) {
        const x = gl.getActiveUniform(p, i).name;
        u[x] = gl.getUniformLocation(p, x);
      }
      for (let i = 0; i < m; i++) {
        const x = gl.getActiveAttrib(p, i).name;
        a[x] = gl.getAttribLocation(p, x);
      }
      return { p, u, a };
    }
    tex(src, size, mip) {
      const gl = this.gl,
        t = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      if (size)
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, size, size, 0, gl.RGBA, gl.UNSIGNED_BYTE, src);
      else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, src);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(
        gl.TEXTURE_2D,
        gl.TEXTURE_MIN_FILTER,
        mip ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR,
      );
      if (mip) {
        gl.generateMipmap(gl.TEXTURE_2D);
        if (this.aniso) gl.texParameterf(gl.TEXTURE_2D, this.aniso.TEXTURE_MAX_ANISOTROPY_EXT, 4);
      }
      return t;
    }
    // At distance a box filter alone would turn many tiny leaf holes solid.
    // Match the fraction above the cut threshold for each species and scale.
    leafTexture(mask) {
      const gl = this.gl,
        texture = this.tex(mask, 512);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      let finer = mask;
      for (let n = 256, level = 1; n >= 1; n /= 2, level++) {
        const out = new Uint8Array(n * n * 4);
        const size = Math.max(1, n / 4);
        for (let y = 0; y < n; y += size)
          for (let x = 0; x < n; x += size) {
            let cover = 0;
            const hist = new Uint32Array(256);
            for (let j = y; j < y + size; j++)
              for (let i = x; i < x + size; i++) {
                const p = (2 * j * 2 * n + 2 * i) * 4;
                let sum = 0,
                  area = 0;
                // A scan texel can span dozens of mask texels. Retain the
                // footprint for painting even if a thin leaf is subpixel.
                let touched = false;
                for (const d of [0, 4, 8 * n, 8 * n + 4]) {
                  const a = finer[p + d];
                  sum += a;
                  if (a >= 73) cover++;
                  area += level === 1 ? (a >= 73 ? 255 : 0) : finer[p + d + 2];
                  if (level === 1 ? a >= 73 : finer[p + d + 1]) touched = true;
                }
                const value = Math.round(sum / 4);
                hist[value]++;
                out[(j * n + i) * 4] = value;
                out[(j * n + i) * 4 + 1] = touched ? 255 : 0;
                out[(j * n + i) * 4 + 2] = Math.round(area / 4);
              }
            if (size <= 16 && size >= 4) farCrown(out, n, x, y, size, hist);
            let cut = 255,
              left = Math.round(cover / 4);
            while (cut > 1 && hist[cut] < left) left -= hist[cut--];
            const scale = 73 / cut;
            for (let j = y; j < y + size; j++)
              for (let i = x; i < x + size; i++) {
                const p = (j * n + i) * 4;
                out[p] = Math.min(255, Math.floor(out[p] * scale + 1e-5));
              }
          }
        gl.texImage2D(gl.TEXTURE_2D, level, gl.RGBA, n, n, 0, gl.RGBA, gl.UNSIGNED_BYTE, out);
        finer = out;
      }
      return texture;
    }
    addState(name, meta, buf, image, size) {
      const gl = this.gl,
        s = { meta, parts: meta.parts.map((p) => Object.assign({ off: [0, 0, 0], lift: 0 }, p)) };
      // Auxiliary depth and scan passes traverse the main mesh once.
      // Only drawPart addresses the extra indices at the end of the GPU buffer.
      if (meta.full) s.meta = { ...meta, idx: meta.full };
      if (name === "sim") window.Place.W?.sim.restore?.(s.parts, new Set());
      s.pos = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, s.pos);
      gl.bufferData(gl.ARRAY_BUFFER, new Uint16Array(buf, 0, meta.verts * 3), gl.STATIC_DRAW);
      s.uv = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, s.uv);
      gl.bufferData(
        gl.ARRAY_BUFFER,
        new Uint16Array(buf.slice(meta.verts * 6, meta.verts * 10)),
        gl.STATIC_DRAW,
      );
      s.idxData = new Uint32Array(buf.slice(meta.verts * 10));
      s.idx = gl.createBuffer();
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, s.idx);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, s.idxData, gl.STATIC_DRAW);
      if (meta.full) s.idxData = s.idxData.subarray(0, meta.full);
      s.posData = new Uint16Array(buf, 0, meta.verts * 3);
      if (meta.sprigs) {
        s.uvData = new Uint16Array(buf, meta.verts * 6, meta.verts * 2);
        const c = document.createElement("canvas");
        c.width = c.height = 512;
        const ctx = c.getContext("2d");
        ctx.drawImage(image, 1536, 1536, 512, 512, 0, 0, 512, 512);
        s.mask = ctx.getImageData(0, 0, 512, 512).data;
        s.leaves = this.leafTexture(s.mask);
      }
      s.tex = this.tex(image, size, true);
      s.lo = meta.lo;
      s.sz = V.sub(meta.hi, meta.lo);
      this.states[name] = s;
      return s;
    }
    // Auxiliary shaders have the same position and UV inputs as the colour pass.
    masked(vertex, fragment, paint = false) {
      return this.prog(
        vertex.replace("void main(){", "varying vec2 st; void main(){ st=t;"),
        fragment.replace("void main(){", sprig(paint) + " varying vec2 st; void main(){ leaf(st);"),
      );
    }
    bind(s, pr) {
      const gl = this.gl;
      gl.useProgram(pr.p);
      gl.bindBuffer(gl.ARRAY_BUFFER, s.pos);
      gl.enableVertexAttribArray(pr.a.p);
      gl.vertexAttribPointer(pr.a.p, 3, gl.UNSIGNED_SHORT, true, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, s.uv);
      gl.enableVertexAttribArray(pr.a.t);
      gl.vertexAttribPointer(pr.a.t, 2, gl.UNSIGNED_SHORT, true, 0, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, s.idx);
      gl.uniform3fv(pr.u.lo, s.lo);
      gl.uniform3fv(pr.u.sz, s.sz);
      if (pr.u.sprigs) {
        gl.activeTexture(gl.TEXTURE5);
        gl.bindTexture(gl.TEXTURE_2D, s.leaves);
        gl.uniform1i(pr.u.sprigs, 5);
        gl.activeTexture(gl.TEXTURE0);
      }
    }
    coverage(name, size) {
      if (this.covs[name]) return this.covs[name];
      const gl = this.gl,
        t = this.tex(null, size || 1024),
        f = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, f);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
      gl.clearColor(0, 0, 0, 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      this.back();
      return (this.covs[name] = { t, f, size: size || 1024 });
    }
    clearCoverage(name) {
      const gl = this.gl,
        c = this.coverage(name);
      gl.bindFramebuffer(gl.FRAMEBUFFER, c.f);
      gl.clearColor(0, 0, 0, 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      this.back();
    }
    back() {
      const gl = this.gl;
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      if (this.size) gl.viewport(0, 0, this.size[0], this.size[1]);
      gl.enable(gl.DEPTH_TEST);
    }
    paint(state, name, at, o) {
      const s = this.states[state];
      if (!s) return;
      const gl = this.gl,
        c = this.coverage(name),
        P = s.mask ? (this.cutPaint ??= this.masked(PV, PF, true)) : this.paintP;
      gl.bindFramebuffer(gl.FRAMEBUFFER, c.f);
      gl.viewport(0, 0, c.size, c.size);
      gl.disable(gl.DEPTH_TEST);
      gl.disable(gl.CULL_FACE);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      this.bind(s, P);
      gl.uniform3fv(P.u.at, at);
      gl.uniform2fv(P.u.rad, o.rad);
      gl.uniform2fv(P.u.amt, o.amt);
      gl.drawElements(gl.TRIANGLES, s.meta.full ?? s.meta.idx, gl.UNSIGNED_INT, 0);
      this.back();
    }
    begin(w, h, target) {
      const gl = this.gl;
      this.size = [w, h];
      gl.bindFramebuffer(gl.FRAMEBUFFER, target || null);
      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 0);
      gl.enable(gl.DEPTH_TEST);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);
      this.late = [];
      this.cam = null;
    }
    // things that stand between you and the room turn to glass. They are drawn last, over whatever moves behind them
    flush() {
      const L = this.late || [];
      this.late = [];
      L.forEach(([s, c, o]) => this.draw(s, c, o));
    }
    draw(state, cam, o) {
      const s = this.states[state];
      if (!s) return;
      o = o || {};
      const gl = this.gl,
        W = window.Place.W || {},
        // Projected size depends on both distance and lens angle.
        farView =
          s.meta?.full &&
          Math.hypot(cam.eye[0] - 2.5, cam.eye[1] - 2.3, cam.eye[2] - 0.6) > 1.9 * cam.t,
        grain = !farView && W.grain,
        pond = W.pond,
        water = W.water || (pond && s.parts.some((p) => p.name === pond) && pond),
        sunlit =
          !grain && W.section && !W.walls && !o.dir && !o.live && !o.cov && !o.eve && !o.moved,
        streamDay = sunlit && W.water && W.sprigs && !o.glass,
        day = sunlit && s.mask && !water;
      let P = streamDay
        ? (this.bank ??= this.prog(STILL, BANK))
        : day
          ? (this.day ??= this.prog(VS, DAY))
          : s.mask
            ? water
              ? (this.trees ??= this.prog(VS, FS(this.derivatives, true, true)))
              : (this.dryTrees ??= this.prog(VS, FS(this.derivatives, false, true)))
            : water
              ? (this.flowing ??= this.prog(VS, FS(this.derivatives, true)))
              : this.main;
      this.bind(s, P);
      gl.enable(gl.CULL_FACE);
      gl.cullFace(gl.BACK);
      if (streamDay) gl.disable(gl.BLEND);
      else gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      if (water) gl.uniform3fv(P.u.eye, cam.eye);
      if (P.u.grain) gl.uniform1f(P.u.grain, 0);
      gl.uniformMatrix4fv(P.u.vp, false, cam.m);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, s.tex);
      gl.uniform1i(P.u.tex, 0);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, o.cov ? this.coverage(o.cov).t : this.white);
      gl.uniform1i(P.u.cov, 1);
      gl.activeTexture(gl.TEXTURE4);
      gl.bindTexture(gl.TEXTURE_2D, this.eve || this.white);
      gl.uniform1i(P.u.tex2, 4);
      gl.activeTexture(gl.TEXTURE0);
      this.evening = this.eve && state === "dec" ? o.eve || 0 : 0;
      gl.uniform1f(P.u.eve, this.evening);
      gl.uniform1f(P.u.live, o.live ? o.live.mix : 0);
      this.eyes(P, o.live);
      gl.uniform1f(P.u.useCov, o.cov ? (o.covMix == null ? 1 : o.covMix) : 0);
      gl.uniform1f(P.u.cut, o.cut || 0);
      gl.uniform1f(P.u.dir, o.dir || 0);
      gl.uniform1f(P.u.rag, water || W.section ? 0 : o.rag == null ? 1 : o.rag);
      gl.uniform1f(P.u.ghost, 1);
      gl.uniform1f(P.u.soft, o.soft || 0);
      gl.uniform1f(P.u.pov, o.pov || 0);
      gl.uniform1f(P.u.dim, o.dim || 0);
      if (!o.parts) {
        gl.disable(gl.CULL_FACE);
      }
      gl.uniform4f(P.u.wind, 0, 0, 0, 0);
      if (!o.pov && !this.cam) this.cam = cam;
      // how far each wall is out of the way: 0 stands, 1 cut down. The page eases these; without it they follow the eye at once
      const skin = W.skin || [0.26, 0.14],
        K = o.pov ? [0, 0] : this.open || [cam.eye[0] < 0 ? 1 : 0, cam.eye[1] > 4.6 ? 1 : 0],
        cz = (k) => 0.11 + 2.6 * (1 - k) ** 1.6,
        isWall = (p) =>
          p.name === "shell" || p.name === "pane" || (W.walls && W.walls.indexOf(p.name) >= 0),
        any = K[0] > 0.01 || K[1] > 0.01;
      const side = (p) => {
        // The exposed cross-section isn't a surface the two cameras observe.
        // Leave its baked light intact while the land and water show coverage.
        if (o.live && W.section) gl.uniform1f(P.u.live, p.name === W.section ? 0 : o.live.mix);
        if (grain) gl.uniform1f(P.u.grain, grain[p.name] || 0);
        if (water) {
          const flow = pond
            ? pond === p.name
              ? -1
              : 0
            : water === p.name
              ? 1
              : p.name === "stones"
                ? 3
                : ["section", "rug"].includes(p.name)
                  ? 2
                  : 0;
          // Use the same flow and mask assignments as the full pass. The
          // many opaque blades between them need just one atlas sample.
          if (streamDay) {
            const shader = flow
              ? this.bank
              : W.sprigs.includes(p.name)
                ? (this.day ??= this.prog(VS, DAY))
                : (this.solid ??= this.prog(STILL, SOLID));
            if (P !== shader) {
              P = shader;
              this.bind(s, P);
              gl.uniformMatrix4fv(P.u.vp, false, cam.m);
              if (P === this.day) {
                gl.enable(gl.BLEND);
                gl.uniform3f(P.u.off, 0, 0, 0);
                gl.uniform1f(P.u.ghost, 1);
              } else gl.disable(gl.BLEND);
              gl.uniform1i(P.u.tex, 0);
            }
          }
          gl.uniform2f(P.u.flow, flow, this.wind?.t || 0);
        }
        const y = isWall(p);
        gl.uniform4f(
          P.u.hide,
          y && K[0] > 0.01 ? skin[0] : -99,
          y && K[1] > 0.01 ? 4.6 - skin[1] : 99,
          cz(K[0]),
          cz(K[1]),
        );
      };
      const tall = Math.min(1.2, 1.7 * (W.k || 1)),
        glass = (p) =>
          p.hidden || !any || W.solid?.includes(p.name) || isWall(p) || p.max[2] + p.off[2] < tall
            ? 0
            : Math.max(p.min[0] + p.off[0] < 0.8 ? K[0] : 0, p.max[1] + p.off[1] > 3.85 ? K[1] : 0);
      // Small blades and petals share positions and light at both levels.
      // Painting and camera-coverage views always use the surveyed surfaces.
      const distant = farView && !o.cov && !o.live && !o.pov;
      const drawPart = (p) => {
        if ((!farView || o.pov) && W.farOnly?.includes(p.name)) return;
        const { start, count } = distant && p.distant ? p.distant : p;
        gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_INT, start * 4);
      };
      if (o.glass) {
        // second round, only the parts that turned to glass: their shape first, then one clear layer of colour
        gl.disable(gl.CULL_FACE);
        o.glass.forEach(([p, g]) => {
          side(p);
          this.blow(P, p);
          gl.uniform3fv(P.u.off, o.moved ? p.off : [0, 0, 0]);
          gl.uniform1f(P.u.lift, 0);
          gl.colorMask(false, false, false, false);
          drawPart(p);
          gl.colorMask(true, true, true, true);
          gl.depthFunc(gl.LEQUAL);
          gl.uniform1f(P.u.ghost, 1 - (W.glassFade ?? 0.86) * g);
          drawPart(p);
          gl.depthFunc(gl.LESS);
        });
        gl.uniform1f(P.u.ghost, 1);
        return;
      }
      const G = any ? s.parts.map((p) => [p, glass(p)]).filter((q) => q[1] > 0.01) : [],
        clear = (p) => G.some((q) => q[0] === p);
      if (G.length)
        (this.late = this.late || []).push([state, cam, Object.assign({}, o, { glass: G })]);
      if (!o.moved) {
        gl.uniform3f(P.u.off, 0, 0, 0);
        gl.uniform1f(P.u.lift, 0);
        const wall = s.parts.filter((p) => p.name === "shell" || p.name === "pane");
        const rest = s.parts.filter((p) => !p.hidden && wall.indexOf(p) < 0 && !clear(p));
        if (any) gl.disable(gl.CULL_FACE);
        else gl.enable(gl.CULL_FACE);
        wall.forEach((p) => {
          side(p);
          drawPart(p);
        });
        gl.disable(gl.CULL_FACE);
        // Distant grass and shoots have just a few texels per chart.
        // Sample their colour directly, keeping the leaf mask mipmaps
        // and the full filtering on banks, poppies and other passes.
        const filter = streamDay && distant && this.aniso;
        let simple = false;
        const setFilter = (on) => {
          if (simple === on) return;
          simple = on;
          gl.texParameterf(gl.TEXTURE_2D, filter.TEXTURE_MAX_ANISOTROPY_EXT, on ? 1 : 4);
          gl.texParameteri(
            gl.TEXTURE_2D,
            gl.TEXTURE_MIN_FILTER,
            on ? gl.LINEAR : gl.LINEAR_MIPMAP_LINEAR,
          );
        };
        rest.forEach((p) => {
          side(p);
          if (filter) setFilter(P === this.day || p.name === "fringe" || p.name === "sedges");
          this.blow(P, p);
          drawPart(p);
        });
        if (filter) setFilter(false);
        if (streamDay) gl.enable(gl.BLEND);
      } else {
        s.parts.forEach((p) => {
          const room = p.name === "shell" || p.name === "pane";
          if (room && !any) gl.enable(gl.CULL_FACE);
          else gl.disable(gl.CULL_FACE);
          if (!room && p.name !== "rug") return;
          side(p);
          gl.uniform3fv(P.u.off, p.off);
          gl.uniform1f(P.u.lift, p.lift || 0);
          drawPart(p);
        });
        this.shadows(s, cam, o.shade || W.sim?.obstacles);
        if (o.over) o.over();
        this.bind(s, P);
        gl.disable(gl.CULL_FACE);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, s.tex);
        s.parts.forEach((p) => {
          if (p.hidden || p.name === "shell" || p.name === "pane" || p.name === "rug" || clear(p))
            return;
          side(p);
          this.blow(P, p);
          gl.uniform3fv(P.u.off, p.off);
          gl.uniform1f(P.u.lift, (p.lift || 0) + (p.glow || 0));
          drawPart(p);
        });
      }
    }
    // let go of a place that is no longer shown
    drop() {
      const gl = this.gl,
        seen = new Set();
      Object.values(this.states).forEach((q) => {
        ["pos", "uv", "idx"].forEach((k) => {
          if (!seen.has(q[k])) {
            seen.add(q[k]);
            gl.deleteBuffer(q[k]);
          }
        });
        if (q.leaves && !seen.has(q.leaves)) {
          gl.deleteTexture(q.leaves);
          seen.add(q.leaves);
        }
        if (!seen.has(q.tex)) {
          seen.add(q.tex);
          gl.deleteTexture(q.tex);
        }
      });
      Object.values(this.covs).forEach((c) => {
        gl.deleteTexture(c.t);
        gl.deleteFramebuffer(c.f);
      });
      if (this.eve) gl.deleteTexture(this.eve);
      this.states = {};
      this.covs = {};
      this.eve = null;
      this.wind = null;
    }
    // plants move in the wind: wind = { parts, amount, time }
    blow(P, p) {
      const q = this.wind,
        on = q && q.parts.indexOf(p.name) >= 0;
      this.gl.uniform4f(P.u.wind, on ? q.amount : 0, q ? q.t : 0, p.min[2], 0);
    }
    // hands the two fixed cameras to a shader
    eyes(P, live) {
      const gl = this.gl,
        c = live && live.cams;
      [0, 1].forEach((i) => {
        gl.activeTexture(gl.TEXTURE2 + i);
        gl.bindTexture(gl.TEXTURE_2D, c ? c[i].d : this.white);
        gl.uniform1i(i ? P.u.db : P.u.da, 2 + i);
        gl.uniformMatrix4fv(i ? P.u.cb : P.u.ca, false, c ? c[i].vp.m : new Float32Array(16));
      });
      gl.activeTexture(gl.TEXTURE0);
      gl.uniform2fv(P.u.ck, live ? live.k : [0, 0]);
    }
    shadows(s, cam, some) {
      const gl = this.gl,
        P = this.shadow;
      gl.useProgram(P.p);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.dyn);
      gl.uniformMatrix4fv(P.u.vp, false, cam.m);
      gl.enableVertexAttribArray(P.a.q);
      gl.depthMask(false);
      s.parts.forEach((p) => {
        if (p.hidden || (some && some.indexOf(p.name) < 0)) return;
        if ((window.Place.W ? window.Place.W.sim.flat : ["shell", "pane"]).indexOf(p.name) >= 0)
          return;
        const g = 0.16 + p.off[2] * 0.5,
          x0 = Math.max(0, p.min[0] + p.off[0] - g),
          x1 = Math.min(5, p.max[0] + p.off[0] + g),
          y0 = Math.max(0, p.min[1] + p.off[1] - g),
          y1 = Math.min(4.6, p.max[1] + p.off[1] + g);
        gl.bufferData(
          gl.ARRAY_BUFFER,
          new Float32Array([x0, y0, -1, -1, x1, y0, 1, -1, x0, y1, -1, 1, x1, y1, 1, 1]),
          gl.DYNAMIC_DRAW,
        );
        gl.vertexAttribPointer(P.a.q, 4, gl.FLOAT, false, 0, 0);
        gl.uniform1f(P.u.k, 0.5 / (1 + p.off[2] * 3));
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      });
      gl.depthMask(true);
    }
    lines(cam, pts, col, mode, ps, depth) {
      if (!pts.length) return;
      const gl = this.gl,
        P = this.line;
      gl.useProgram(P.p);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.dyn);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(pts), gl.DYNAMIC_DRAW);
      gl.enableVertexAttribArray(P.a.q);
      gl.vertexAttribPointer(P.a.q, 4, gl.FLOAT, false, 0, 0);
      gl.uniformMatrix4fv(P.u.vp, false, cam.m);
      gl.uniform4fv(P.u.col, col);
      gl.uniform1f(P.u.ps, ps || 1);
      gl.uniform1f(P.u.dot_, mode === gl.POINTS ? 1 : 0);
      if (depth === false) gl.disable(gl.DEPTH_TEST);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.drawArrays(mode, 0, pts.length / 4);
      gl.enable(gl.DEPTH_TEST);
    }
    // The scanning phone: a camera pyramid with thick edges, and its trail as a ribbon.
    phone(cam, eye, to, trail, k) {
      const f = V.norm(V.sub(to, eye)),
        s = V.norm(V.cross(f, [0, 0, 1])),
        u = V.cross(s, f),
        d = 0.42,
        w = 0.15,
        h = 0.28,
        c = V.add(eye, V.mul(f, d));
      const q = [
        [-1, -1],
        [1, -1],
        [1, 1],
        [-1, 1],
      ].map(([a, b]) => V.add(c, V.add(V.mul(s, a * w), V.mul(u, b * h))));
      const e = [];
      const seg = (a, b, r, wa, wb) => {
        const m = V.mix(a, b, 0.5),
          vd = V.norm(V.sub(cam.eye, m)),
          n = V.mul(V.norm(V.cross(V.sub(b, a), vd)), r);
        [
          [a, 1, wa],
          [a, -1, wa],
          [b, 1, wb],
          [b, 1, wb],
          [a, -1, wa],
          [b, -1, wb],
        ].forEach(([p, g, al]) => e.push(...V.add(p, V.mul(n, g)), al));
      };
      const r = (0.0045 * V.len(V.sub(cam.eye, eye))) / 5;
      for (let i = 0; i < 4; i++) {
        seg(eye, q[i], r, 1, 1);
        seg(q[i], q[(i + 1) % 4], r, 1, 1);
      }
      if (trail)
        for (let i = 1; i < trail.length; i++)
          seg(
            trail[i - 1],
            trail[i],
            r * 1.3,
            ((i - 1) / trail.length) * 0.8,
            (i / trail.length) * 0.8,
          );
      this.lines(cam, e, [1, 1, 1, k], this.gl.TRIANGLES, 1, false);
      this.lines(cam, [...eye, 1], [1, 1, 1, k], this.gl.POINTS, 9 * (this.dpr || 1), false);
    }
    ray(cam, nx, ny) {
      const x = ((nx - cam.shift[0]) * cam.aspect) / cam.t,
        y = (ny - cam.shift[1]) / cam.t;
      return V.norm(V.add(cam.f, V.add(V.mul(cam.s, x), V.mul(cam.u, y))));
    }
    // Nearest hit on the real triangles, boxes first.
    hit(state, eye, d, skip) {
      const s = this.states[state];
      if (!s) return null;
      const b0 = eye[0] < 0 && d[0] > 0 ? (0.32 - eye[0]) / d[0] : 0,
        b1 = eye[1] > 4.6 && d[1] < 0 ? (4.28 - eye[1]) / d[1] : 0,
        past = Math.max(b0, b1); // from behind, look past the wall
      if (past) {
        const back = s.parts
            .filter(
              (p) =>
                !window.Place.W?.solid?.includes(p.name) &&
                p.max[2] > Math.min(1.2, 1.7 * ((window.Place.W || {}).k || 1)) &&
                ((b0 && p.min[0] + p.off[0] < 0.8) || (b1 && p.max[1] + p.off[1] > 3.85)) &&
                p.name !== "shell",
            )
            .map((p) => p.name),
          h = this.hit(state, V.add(eye, V.mul(d, past)), d, (skip || []).concat(back));
        return h ? { t: h.t + past, at: h.at, part: h.part } : null;
      }
      let best = 1e9,
        who = null;
      const pd = s.posData,
        ix = s.idxData,
        lo = s.lo,
        sz = s.sz;
      s.parts.forEach((p) => {
        // A distant flower mass is a visual approximation. Always pick the
        // individual blooms and the ground or equipment between them.
        if (p.hidden || window.Place.W?.farOnly?.includes(p.name) || skip?.includes(p.name)) return;
        let t0 = 0,
          t1 = best;
        for (let a = 0; a < 3; a++) {
          const i = 1 / d[a],
            q = (p.min[a] + p.off[a] - 0.01 - eye[a]) * i,
            r = (p.max[a] + p.off[a] + 0.01 - eye[a]) * i;
          t0 = Math.max(t0, Math.min(q, r));
          t1 = Math.min(t1, Math.max(q, r));
        }
        if (t0 > t1) return;
        const ex = eye[0] - p.off[0] - lo[0],
          ey = eye[1] - p.off[1] - lo[1],
          ez = eye[2] - p.off[2] - lo[2],
          k0 = sz[0] / 65535,
          k1 = sz[1] / 65535,
          k2 = sz[2] / 65535;
        for (let i = p.start, n = p.start + p.count; i < n; i += 3) {
          const a = ix[i] * 3,
            b = ix[i + 1] * 3,
            c = ix[i + 2] * 3,
            ax = pd[a] * k0,
            ay = pd[a + 1] * k1,
            az = pd[a + 2] * k2,
            e1x = pd[b] * k0 - ax,
            e1y = pd[b + 1] * k1 - ay,
            e1z = pd[b + 2] * k2 - az,
            e2x = pd[c] * k0 - ax,
            e2y = pd[c + 1] * k1 - ay,
            e2z = pd[c + 2] * k2 - az;
          const px = d[1] * e2z - d[2] * e2y,
            py = d[2] * e2x - d[0] * e2z,
            pz = d[0] * e2y - d[1] * e2x,
            det = e1x * px + e1y * py + e1z * pz;
          if (p.name === "shell" ? det < 1e-9 : Math.abs(det) < 1e-9) continue;
          const inv = 1 / det,
            tx = ex - ax,
            ty = ey - ay,
            tz = ez - az,
            u = (tx * px + ty * py + tz * pz) * inv;
          if (u < 0 || u > 1) continue;
          const qx = ty * e1z - tz * e1y,
            qy = tz * e1x - tx * e1z,
            qz = tx * e1y - ty * e1x,
            v = (d[0] * qx + d[1] * qy + d[2] * qz) * inv;
          if (v < 0 || u + v > 1) continue;
          const t = (e2x * qx + e2y * qy + e2z * qz) * inv;
          if (t > 1e-4 && t < best && (!s.mask || hitsLeaf(s, i, u, v))) {
            best = t;
            who = p;
          }
        }
      });
      return who ? { t: best, at: V.add(eye, V.mul(d, best)), part: who } : null;
    }
  }

  // Closed smooth path through points.
  function path(pts, closed) {
    const n = pts.length,
      seg = closed ? n : n - 1,
      at = (i) => (closed ? pts[((i % n) + n) % n] : pts[clamp(i, 0, n - 1)]);
    return (t) => {
      t = closed ? ((t % 1) + 1) % 1 : clamp(t, 0, 1);
      const x = t * seg,
        i = Math.min(seg - 1, Math.floor(x)),
        f = x - i,
        a = at(i - 1),
        b = at(i),
        c = at(i + 1),
        d = at(i + 2);
      return [0, 1, 2].map(
        (k) =>
          0.5 *
          (2 * b[k] +
            (c[k] - a[k]) * f +
            (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * f * f +
            (3 * b[k] - a[k] - 3 * c[k] + d[k]) * f * f * f),
      );
    };
  }
  // The walk used everywhere: where the phone is, and what it looks at.
  const WALK = {
    eye: path([
      [4.3, 0.75, 1.45],
      [3.1, 0.9, 1.5],
      [1.9, 0.75, 1.45],
      [2.2, 1.35, 1.35],
      [3.35, 1.55, 1.3],
      [4.1, 2.4, 1.45],
      [3.5, 2.9, 1.5],
      [2.9, 1.5, 1.5],
    ]),
    to: path([
      [4.4, 4.0, 1.3],
      [2.6, 4.2, 1.0],
      [0.3, 3.4, 1.2],
      [0.2, 1.6, 1.1],
      [0.9, 1.2, 0.5],
      [2.4, 2.5, 0.3],
      [3.6, 4.4, 1.6],
      [1.4, 4.5, 1.8],
    ]),
  };

  class Orbit {
    constructor(o) {
      this.az = o.az;
      this.el = o.el;
      this.d = o.d;
      this.to = o.to.slice();
      this.taz = o.az;
      this.tel = o.el;
      this.td = o.d;
      this.lim = o.lim || { el: [0.06, 1.35], d: [2.4, 14], az: [-1e9, 1e9] };
      this.fov = o.fov || 0.62;
      this.idle = o.idle || 0;
      this.held = false;
      this.quiet = 0;
    }
    step(dt) {
      if (!this.held) {
        this.quiet += dt;
        if (this.idle && this.quiet > 1.5) {
          this.ph = (this.ph || 0) + dt * 0.22;
          this.taz += Math.cos(this.ph) * this.idle * dt;
        }
      }
      const k = 1 - Math.exp(-dt * 9);
      this.az += (this.taz - this.az) * k;
      this.el += (this.tel - this.el) * k;
      this.d += (this.td - this.d) * k;
    }
    turn(dx, dy) {
      this.quiet = 0;
      this.taz = clamp(this.taz - dx, this.lim.az[0], this.lim.az[1]);
      this.tel = clamp(this.tel + dy, this.lim.el[0], this.lim.el[1]);
    }
    zoom(f) {
      this.quiet = 0;
      this.td = clamp(this.td * f, this.lim.d[0], this.lim.d[1]);
    }
    cam(aspect, shift, fit) {
      const d = this.d * (fit || 1) * (api.W?.orbitScale || 1),
        c = Math.cos(this.el);
      // Allow a deep cutaway to use part of the space above the usual floor.
      const dz = api.W?.orbitDatum || 0;
      const target = dz ? V.add(this.to, [0, 0, dz]) : this.to;
      const az = this.az + (api.W?.orbitTurn || 0);
      const eye = [
        target[0] + d * c * Math.sin(az),
        target[1] - d * c * Math.cos(az),
        target[2] + d * Math.sin(this.el),
      ];
      return viewProj(eye, target, this.fov, aspect, 0.4, 40, shift);
    }
  }
  // Coverage on the CPU too, so the ring can show a true number for this page's room.
  class Cover {
    constructor(E, state, name, size) {
      this.E = E;
      this.state = state;
      this.name = name;
      this.size = size;
      E.coverage(name, size);
      this.pts = null;
      this.val = 0;
    }
    seed() {
      const s = this.E.states[this.state],
        ix = s.idxData,
        pd = s.posData,
        n = 700,
        P = [];
      let r = 7;
      const rnd = () => (r = (r * 16807) % 2147483647) / 2147483647;
      const cum = [];
      let tot = 0;
      for (let i = 0; i < ix.length; i += 3) {
        const v = [0, 1, 2].map((k) => {
          const q = ix[i + k] * 3;
          return [
            s.lo[0] + (pd[q] * s.sz[0]) / 65535,
            s.lo[1] + (pd[q + 1] * s.sz[1]) / 65535,
            s.lo[2] + (pd[q + 2] * s.sz[2]) / 65535,
          ];
        });
        const c = V.mul(V.add(v[0], V.add(v[1], v[2])), 1 / 3);
        tot += c[2] > 2.3 ? 0 : V.len(V.cross(V.sub(v[1], v[0]), V.sub(v[2], v[0])));
        cum.push([tot, c]);
      }
      for (let i = 0; i < n; i++) {
        const x = rnd() * tot;
        let a = 0,
          b = cum.length - 1;
        while (a < b) {
          const m = (a + b) >> 1;
          if (cum[m][0] < x) a = m + 1;
          else b = m;
        }
        P.push([...cum[a][1], 0]);
      }
      this.pts = P;
    }
    reset() {
      if (!this.pts) this.seed();
      this.E.clearCoverage(this.name);
      this.pts.forEach((p) => {
        p[3] = 0;
      });
      this.val = 0;
    }
    paint(at, rad, amt) {
      this.E.paint(this.state, this.name, at, { rad, amt });
      let k = 0;
      this.pts.forEach((p) => {
        const d = Math.hypot(p[0] - at[0], p[1] - at[1], p[2] - at[2]);
        if (d < rad[1]) p[3] += (1 - smooth((d - rad[1] * 0.3) / (rad[1] * 0.7))) * amt[1];
        if (p[3] > 0.5) k++;
      });
      this.val = k / this.pts.length;
    }
    // One step of a person walking with a phone: a few looks around the middle of the picture.
    look(eye, to, dt, power) {
      const c = viewProj(eye, to, 1.05, 0.56, 0.05, 30),
        g = power || 1;
      for (let i = 0; i < 3; i++) {
        this.k = ((this.k || 0) + 0.618034) % 1;
        const x = (this.k * 2 - 1) * 0.75,
          y = Math.sin(this.k * 23.7) * 0.7,
          h = this.E.hit(this.state, eye, this.E.ray(c, x, y));
        if (h && h.t < 4.6) this.paint(h.at, [1.55, 0.95], [1.5 * dt * g, 1.05 * dt * g]);
      }
    }
  }
  const api = { SEES, NOISE, Cover, Engine, Orbit, V, path, WALK, viewProj, clamp, smooth };
  window.Place = api;
})();
