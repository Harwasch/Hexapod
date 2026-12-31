// Optional turntable assets. Keep each upgrade atomic, including the moving
// parts: until the last map is decoded Kit draws the original assembly.
import { file } from "./files.js";
import { fetchMesh } from "./mesh.js";

const vertex = `
precision highp float;
attribute vec4 p,n;
attribute vec2 t;
uniform mat4 vp,m;
uniform vec2 bounds;
varying vec3 world,N;
varying vec2 uv,finish;
void main(){
  vec4 x=m*vec4(bounds.x+p.xyz*bounds.y,1.);
  world=x.xyz;
  N=mat3(m)*n.xyz;
  uv=t;
  finish=vec2(p.w,n.w);
  gl_Position=vp*x;
}`;

const fragment = `#extension GL_OES_standard_derivatives : enable
precision highp float;
varying vec3 world,N;
varying vec2 uv,finish;
uniform vec3 eye,front,lamp;
uniform float fade,eve,layer,scene,exposure;
uniform sampler2D base,normalMap,orm,studio;

vec3 reflection(vec3 R,float rough){
  vec2 p=vec2(atan(dot(R.xy,vec2(-front.y,front.x)),dot(R,front))/6.2831853+.5,
              clamp(.5-asin(clamp(R.z,-1.,1.))/3.14159265,.003,.997));
  float level=min(2.999,rough*rough*8.+.3);
  p.y=(p.y+floor(level))*.25;
  vec3 a=texture2D(studio,p).rgb,b=texture2D(studio,p+vec2(0,.25)).rgb;
  return mix(a*a,b*b,fract(level))*14.167;
}

vec3 perturb(vec3 n){
  vec3 x=dFdx(world),y=dFdy(world);
  vec2 a=dFdx(uv),b=dFdy(uv);
  vec3 u=cross(y,n),v=cross(n,x);
  vec3 t=u*a.x+v*b.x,s=u*a.y+v*b.y;
  float k=inversesqrt(max(1.e-22,max(dot(t,t),dot(s,s))));
  vec2 d=texture2D(normalMap,uv).rg*2.-1.;
  return normalize(n+(t*d.x+s*d.y)*k);
}

// GGX with correlated Smith masking. The broad key has a finite angular size.
vec3 key(vec3 n,vec3 v,vec3 l,float r,vec3 f0){
  vec3 h=normalize(l+v);
  float nl=max(0.,dot(n,l)),nv=max(.001,dot(n,v)),nh=max(0.,dot(n,h));
  float a=r*r+.14,a2=a*a;
  float d=nh*nh*(a2-1.)+1.;
  float vis=.5/max(.001,nl*sqrt(nv*nv*(1.-a2)+a2)+nv*sqrt(nl*nl*(1.-a2)+a2));
  vec3 F=f0+(1.-f0)*pow(1.-max(0.,dot(v,h)),5.);
  return nl*F*vis*a2/(3.14159*d*d);
}

vec3 display(vec3 c){
  // Linear until the shoulder, then roll the peak off toward display white.
  float peak=max(max(c.r,c.g),c.b);
  if(peak>.65){
    float mapped=1.-.35*.35/(peak-.3);
    c=mix(c*(mapped/peak),vec3(mapped),1.-1./(1.+.12*(peak-mapped)));
  }
  return mix(c*12.92,1.055*pow(c,vec3(1./2.4))-.055,step(vec3(.0031308),c));
}
// Clear water. The film transmits the page underneath. A vertical strip
// light in the studio makes the boundary legible even at grazing angles.
vec4 water(vec3 n,vec3 v){
  vec3 R=reflect(-v,n);
  vec3 side=vec3(-front.y,front.x,0.);
  float nv=clamp(dot(n,v),0.,1.);
  float f=.02+.98*pow(1.-nv,5.);
  vec3 env=reflection(R,.11);
  if(finish.y<-.65){
    // Approximate both interfaces of a sphere looking into the light tent.
    vec3 ray=refract(-v,n,.75);
    vec3 exitN=normalize(n-2.*dot(ray,n)*ray);
    vec3 through=reflection(refract(ray,-exitN,1.3333),.12);
    float sparkle=pow(max(0.,dot(n,normalize(v+side*.48-vec3(0.,0.,.56)))),48.);
    vec3 c=mix(through*.12,env,f)+env*.21+vec3(.022,.058,.092)+sparkle*3.;
    // Small ground beads refract the dark floor, the suspended drop
    // transmits the scene behind it.
    float bead=step(-.86,finish.y);
    float a=clamp(.26+.69*bead+c.g+.19*(1.-nv),.25,1.);
    return vec4(display(c)*a,a);
  }
  float u=dot(R,side)+.48*R.z;
  float d=length(world.xy+vec2(.058,.022));
  u+=.0022*sin(d*142.)*(1.-smoothstep(.09,.19,d));
  float strip=smoothstep(.253,.262,u)*(1.-smoothstep(.287,.38,u));
  strip+=.53*(1.-smoothstep(.0008,.005,abs(u-.242)));
  float curl=smoothstep(.002,.15,1.-n.z);
  vec3 c=env*.35+vec3(.72,.87,1.)*(.082+strip*2.15+curl*(.16+.4*abs(dot(n,side))));
  float a=clamp(.33+f*1.6+strip*.37+curl*.69,0.,1.);
  return vec4(display(c*(.24+f))*a,a);
}
void main(){
  if(layer==2. || layer==4.){
    vec2 xy=(uv-vec2(.375))*2.74;
    float falloff=max(0.,1.-dot(xy,xy));
    gl_FragColor=vec4(0.,0.,0.,fade*(layer==2.? .85*falloff*falloff : .34*falloff));
    return;
  }
  vec3 v=normalize(eye-world),surface=normalize(N);
  vec3 nx=dFdx(surface),ny=dFdy(surface);
  vec3 n=perturb(surface);
  if(finish.y<0.){gl_FragColor=water(surface,v);return;}
  float nv=clamp(dot(n,v),0.,1.);
  vec3 albedo=pow(texture2D(base,uv).rgb,vec3(2.2));
  // Matte soil uses baked relief across the whole print area of the
  // colour atlas. Its UVs span several unrelated instrument finishes.
  if(finish.y>.2 && finish.y<.3){
    float diffuse=.42+.71*max(0.,dot(surface,normalize(front+vec3(0.,0.,1.))));
    gl_FragColor=vec4(display(albedo*diffuse*finish.x),1.);
    return;
  }
  vec3 material=texture2D(orm,uv).rgb;
  float ao=material.r*finish.x,rough=clamp(material.g,.07,1.),metal=material.b;
  // Filter small, curved highlights over the pixel footprint. Add
  // capped normal variance to the squared GGX slope before shading.
  float variance=min(.055,.12*(dot(nx,nx)+dot(ny,ny)));
  rough=sqrt(sqrt(rough*rough*rough*rough+variance));
  vec3 f0=mix(vec3(.04),albedo,metal);
  vec3 F=f0+(max(vec3(1.-rough),f0)-f0)*pow(1.-nv,5.);
  vec3 env=reflection(reflect(-v,n),rough);
  vec3 side=vec3(-front.y,front.x,0.);
  vec3 L=normalize(front*.65-side*.8+vec3(0.,0.,.95));
  vec3 rim=normalize(-front*.6+side+vec3(0.,0.,.6));
  vec3 fill=mix(vec3(.095,.088,.084),vec3(.49,.54,.61),.5+.5*n.z);
  vec3 light=fill+vec3(1.,.965,.9)*max(dot(n,L),0.)+vec3(.53,.6,.7)*max(dot(n,rim),0.);
  vec3 night=vec3(.11,.13,.2)+vec3(1.4,.72,.32)*max(dot(n,normalize(lamp-world)),0.);
  light=mix(light,night,eve);
  float power=(1.-.4*scene)*(1.-.72*eve);
  vec3 spec=env*F+key(n,v,L,rough,f0)*.4+key(n,v,rim,rough,f0)*.28;
  vec3 color=(albedo*(1.-F)*(1.-metal)*light+spec*power)*ao;
  if(finish.y>.8) color=albedo*1.6;
  else if(finish.y>.4) color+=env*(.032+.09*pow(1.-nv,4.))*power;
  float alpha=fade;
  if(layer==1.){
    float fresnel=.045+.85*pow(1.-nv,5.);
    alpha*=min(.92,.012+fresnel*(.3+max(env.r,env.b)*1.15));
    color=env*.65+vec3(.05,.08,.1);
  }
  if(layer==3.){color=vec3(0.);alpha*=.21;}
  gl_FragColor=vec4(display(color*exposure)*alpha,alpha);
}`;

const contexts = new WeakMap();

async function imageFor(E, url) {
  const image = new Image();
  image.src = url;
  await image.decode();
  if (
    image.width > E.gl.getParameter(E.gl.MAX_TEXTURE_SIZE) ||
    image.height > E.gl.getParameter(E.gl.MAX_TEXTURE_SIZE)
  )
    throw new Error("texture too large");
  return image;
}

function upload(E, image, mip, base) {
  const gl = E.gl;
  const t = E.tex(image, 0, false);
  if (mip) {
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
  }
  // Oblique surfaces (in particular the landing pad) need finer detail
  // along the short axis of the pixel footprint than a single mip allows.
  const af = base && gl.getExtension("EXT_texture_filter_anisotropic");
  if (af)
    gl.texParameterf(
      gl.TEXTURE_2D,
      af.TEXTURE_MAX_ANISOTROPY_EXT,
      Math.min(4, gl.getParameter(af.MAX_TEXTURE_MAX_ANISOTROPY_EXT)),
    );
  if (!t || gl.getError() !== gl.NO_ERROR) throw new Error("studio texture upload failed");
  return t;
}

// Keep the original orbit and the same projection for overlays. Limit the
// requested magnification only when a turn would push a part out of frame.
// Use the packed positions so even thin cables and angled rails are included.
export function tileFraming(meta, geometry) {
  const indices = new Uint16Array(geometry, meta.verts * 16);
  const raw = new Uint16Array(geometry, 0, meta.verts * 4);
  // Fit the swept volume, so a stride, a rotating cup or a falling drop
  // cannot zoom the camera. Coordinates are in tile space, in metres.
  const sweep = [];
  function box(x0, x1, y0, y1, z0, z1) {
    for (const x of [x0, x1])
      for (const y of [y0, y1]) for (const z of [z0, z1]) sweep.push(x, y, z);
  }
  const { qbody, ubody, drop, cups } = meta.parts;
  if (qbody) {
    box(-0.24, 0.325, -0.14, 0.14, -0.1, 0.075);
    box(-0.4, 0.29, -0.17, 0.17, -0.335, 0.02);
  }
  if (ubody) {
    box(-0.26, 0.325, -0.155, 0.155, -0.715, 0.14);
    box(-0.15, 0.29, -0.275, 0.275, -0.05, 0.53);
    box(-0.06, 0.14, -0.105, 0.105, 0.53, 0.72);
    box(-0.12, 0.15, -0.2, 0.2, 0, 0.58);
  }
  if (drop) box(0.116, 0.144, -0.114, -0.086, -0.064, 0.212);
  if (cups) box(-0.1, 0.1, -0.02, 0.18, 0.176, 0.224);

  const points = {};
  for (const [key, [start, count]] of Object.entries(meta.parts)) {
    if (qbody || ubody || key === "drop" || key === "cups") continue;
    const unique = new Set(indices.subarray(start, start + count));
    const xyz = new Float32Array(unique.size * 3);
    let j = 0;
    for (const i of unique)
      for (let k = 0; k < 3; k++)
        xyz[j++] = meta.lo + (raw[i * 4 + k] / 65535) * (meta.hi - meta.lo);
    points[key] = xyz;
  }
  return (vp, list, scale = 1) => {
    let edge = 0,
      bottom = 0,
      top = 0;
    function project(m, p) {
      for (let i = 0; i < p.length; i += 3) {
        const x = p[i],
          y = p[i + 1],
          z = p[i + 2];
        const w = m[3] * x + m[7] * y + m[11] * z + m[15];
        const v = (m[1] * x + m[5] * y + m[9] * z + m[13]) / w;
        edge = Math.max(edge, Math.abs(m[0] * x + m[4] * y + m[8] * z + m[12]) / w);
        bottom = Math.min(bottom, v);
        top = Math.max(top, v);
      }
    }
    if (sweep.length) project(vp, sweep);
    for (const [key, transform] of list)
      if (points[key]) project(window.Place.chain(vp, transform), points[key]);
    // The quadruped pivots at its back. Use the free space above it
    // when its forward foot would otherwise leave the square tile.
    const height = qbody ? (top - bottom) * 0.5 : -bottom;
    const zoom = Math.min(scale, 0.96 / Math.max(edge, top, height));
    const lift = qbody ? Math.max(0, -0.96 - zoom * bottom) : 0;
    for (let i = 0; i < 16; i += 4) {
      vp[i] *= zoom;
      vp[i + 1] = vp[i + 1] * zoom + vp[i + 3] * lift;
    }
  };
}

async function create(E, name, tile) {
  const gl = E.gl;
  if (!contexts.has(E)) {
    // A failed program applies to the whole context. Avoid recompiling for
    // each tile. Individual map failures only affect users of that map.
    contexts.set(E, null);
    if (!gl.getExtension("OES_standard_derivatives")) return null;
    const program = E.prog(vertex, fragment);
    if (!gl.getProgramParameter(program.p, gl.LINK_STATUS)) return null;
    if (gl.getParameter(gl.MAX_TEXTURE_SIZE) < 1024) return null;
    contexts.set(E, { program, maps: new Map() });
  }
  const context = contexts.get(E);
  if (!context) return null;
  const { program, maps } = context;
  const { meta, geometry } = await fetchMesh(file("studio/" + name + ".mesh"));
  if (meta.studio !== 1) throw new Error("unknown studio mesh");
  const finish = meta.finishMaps ?? name;
  const textures = await Promise.all(
    [name + "-base", finish + "-normal", finish + "-orm", "studio"].map((key) => {
      const url = file("studio/" + key + ".webp");
      if (!maps.has(url))
        maps.set(
          url,
          imageFor(E, url).then((image) =>
            upload(E, image, key !== "studio", key.endsWith("-base")),
          ),
        );
      return maps.get(url);
    }),
  );
  if (gl.isContextLost()) return null;
  const samplers = ["base", "normalMap", "orm", "studio"].map((key) => program.u[key]);
  const buffer = (type, bytes) => {
    const b = gl.createBuffer();
    gl.bindBuffer(type, b);
    gl.bufferData(type, bytes, gl.STATIC_DRAW);
    return b;
  };
  const offset = meta.verts * 16;
  const vertices = buffer(gl.ARRAY_BUFFER, new Uint8Array(geometry, 0, offset));
  const indices = buffer(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(geometry, offset));
  if (!vertices || !indices || gl.getError() !== gl.NO_ERROR)
    throw new Error("studio buffer upload failed");
  const frame = tile && tileFraming(meta, geometry);
  // Lift the black camera bodies and cables against the page background.
  const exposure =
    { any: 1.65, lidar: 1.48, thermal: 1.25, power: 1.22, vib: 1.36, plc: 1.14, tag: 1.14 }[name] ??
    1;
  const drawModel = (cam, list, options) => {
    const { p, u, a } = program;
    const { parts, verts } = meta;
    const M = list[0][1];
    const scene = !!E.cam;
    const dx = cam.eye[0] - M[12],
      dy = cam.eye[1] - M[13],
      d = Math.hypot(dx, dy) || 1;
    const far =
      scene && Math.hypot(dx, dy, cam.eye[2] - M[14]) > 3.5 * Math.hypot(M[0], M[1], M[2]);
    const part = (key) => (far && parts["far" + key]) || parts[key];
    if (!list.every(([key]) => part(key))) return false;
    if (frame) frame(cam.m, list, options.scale);
    gl.useProgram(p);
    gl.bindBuffer(gl.ARRAY_BUFFER, vertices);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, indices);
    for (const x of [a.p, a.n, a.t]) gl.enableVertexAttribArray(x);
    gl.vertexAttribPointer(a.p, 4, gl.UNSIGNED_SHORT, true, 8, 0);
    gl.vertexAttribPointer(a.n, 4, gl.BYTE, true, 4, verts * 8);
    gl.vertexAttribPointer(a.t, 2, gl.UNSIGNED_SHORT, true, 4, verts * 12);
    textures.forEach((tex, i) => {
      gl.activeTexture(gl.TEXTURE0 + i);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.uniform1i(samplers[i], i);
    });
    gl.activeTexture(gl.TEXTURE0);
    gl.uniform2f(u.bounds, meta.lo, meta.hi - meta.lo);
    gl.uniformMatrix4fv(u.vp, false, cam.m);
    gl.uniform3fv(u.eye, cam.eye);
    gl.uniform3f(u.front, dx / d, dy / d, 0);
    gl.uniform3fv(u.lamp, window.Place.W?.lamp || [3.83, 4.1, 1.4]);
    gl.uniform1f(u.fade, options.k ?? 1);
    gl.uniform1f(u.scene, +scene);
    gl.uniform1f(u.exposure, exposure);
    gl.uniform1f(u.eve, options.eve ?? (scene ? E.evening : 0));
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.enable(gl.CULL_FACE);
    function draw(key, m, layer) {
      const [start, count] = part(key);
      gl.uniform1f(u.layer, layer);
      gl.uniformMatrix4fv(u.m, false, m);
      gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_SHORT, start * 2);
    }
    if (list[0][0] === "disc") {
      gl.disable(gl.CULL_FACE);
      gl.depthMask(false);
    }
    for (const [key, m] of list) {
      // four() mirrors the right hip across the sagittal plane.
      const mirrored = key === "qhip" && m[5] < 0;
      if (mirrored) gl.frontFace(gl.CW);
      draw(key, m, 0);
      if (mirrored) gl.frontFace(gl.CCW);
    }
    if (list[0][0] === "dock") draw("lid", M, 0);
    gl.depthMask(false);
    // Draw the needle shadow behind the hand, then the cover glass over both.
    if (parts.cast) draw("cast", list[1][1], 3);
    if (parts.glass) draw("glass", M, 1);
    if (parts.qbody || parts.ubody) {
      // Project each sole onto the fixed floor, fading as that foot lifts.
      const { at, T } = window.Place;
      const dog = !!parts.qbody;
      const floor = dog ? -0.33 : -0.68;
      for (const [key, m] of list) {
        if (key !== (dog ? "qshin" : "ufoot")) continue;
        const [x, y, z] = at(m, dog ? [0.2, 0, 0] : [0.03, 0, 0]);
        const lift = z - floor - (dog ? 0.021 : 0.07);
        gl.uniform1f(u.fade, Math.min(1, Math.max(0, 1 - lift / 0.1)));
        draw("shadow", T(x, y, floor), 2);
      }
    } else if (parts.shadow && (!parts.dock || list[0][0] === "dock")) draw("shadow", M, 2);
    if (parts.padShadow && list[0][0] === "dock" && !scene) draw("padShadow", M, 4);
    gl.disable(gl.CULL_FACE);
    gl.depthMask(true);
    for (const x of [a.p, a.n, a.t]) gl.disableVertexAttribArray(x);
    return true;
  };
  return { draw: drawModel, meta, v: vertices, i: indices };
}

// Reuse the distant silhouette in each of the three stencil passes, even
// when the camera is close. Other kits and the phone keep their own caster.
export function studioShadow(kit, list) {
  const model = loads.get(kit)?.get("drone");
  if (!model || !list.every(([name]) => model.meta.parts["far" + name])) return null;
  const casters = [];
  for (const [name, transform] of list) {
    casters.push(["far" + name, transform]);
    if (name === "dock") casters.push(["farlid", transform]);
  }
  return { model, casters };
}

// Limit simultaneous tile upgrades when a full row scrolls into view.
// A tile scrolled away while queued can try again on its next visible frame.
const pending = [];
let active = 0;
function drain() {
  while (active < 2 && pending.length) {
    const job = pending.shift();
    active++;
    job().finally(() => {
      active--;
      drain();
    });
  }
}

// One request per assembly per context. Failed upgrades stay on the original kit.
const loads = new WeakMap();
export function prepareStudio(kit, name, options = {}) {
  let models = loads.get(kit);
  if (!models) loads.set(kit, (models = new Map()));
  if (!models.has(name)) {
    models.set(name, null);
    const load = async () => {
      if (options.near && !options.near()) {
        models.delete(name);
        options.settled();
        return;
      }
      try {
        const model = await create(kit.E, name, options.tile);
        if (model) {
          models.set(name, model);
          options.settled?.();
        }
      } catch (e) {
        console.warn("Studio model unavailable", name, e);
      }
    };
    if (options.tile) {
      pending.push(load);
      drain();
    } else return load();
  }
}

export function studioDraw(kit, name, cam, list, options) {
  prepareStudio(kit, name, options);
  return loads.get(kit).get(name)?.draw(cam, list, options);
}

export const studioReady = (kit, name) => !!loads.get(kit)?.get(name);
