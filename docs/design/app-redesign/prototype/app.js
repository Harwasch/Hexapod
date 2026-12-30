import * as T from "./lib/three.module.min.js";
import { MeshoptDecoder } from "./lib/meshopt_decoder.module.js";

const $ = (s) => document.querySelector(s);
const canvas = $("#world");
const renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true });
renderer.autoClear = false;
renderer.setClearColor(0, 0);
// A single repeating grain tile breaks up the low-contrast ground gradient.
function groundGrain() {
  const tile = document.createElement("canvas");
  tile.width = tile.height = 128;
  const ctx = tile.getContext("2d"),
    pixels = ctx.createImageData(128, 128);
  for (let i = 0; i < pixels.data.length; i += 4) {
    const tone = Math.random() < 0.5 ? 255 : 0;
    pixels.data.set([tone, tone, tone, Math.random() * (tone ? 2.5 : 20)], i);
  }
  ctx.putImageData(pixels, 0, 0);
  canvas.style.setProperty("--grain", "url(" + tile.toDataURL() + ")");
}
groundGrain();
const perspective = new T.PerspectiveCamera(34, 1, 0.025, 80),
  flat = new T.OrthographicCamera(-3.67, 3.67, 3.67, -3.67, 0.025, 80);
flat.up.set(0, 0, 1);
let camera = perspective;
camera.up.set(0, 0, 1);
const clamp = T.MathUtils.clamp;
const focus = new T.Vector3(2.5, 2.3, 1);
const natural = { yaw: 0.66, pitch: 0.44, zoom: 1 };
let orbit = { ...natural };
let width, height, frame;
const motion = matchMedia("(prefers-reduced-motion: reduce)");
function invalidate() {
  if (!frame) frame = requestAnimationFrame(draw);
}
function resize() {
  width = innerWidth;
  height = $("#app").clientHeight;
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.setSize(width, height);
  if (document.body.classList.contains("sim")) simBox = stage();
  invalidate();
}
addEventListener("resize", resize);
resize();

// The GLBs share one layout: quantized position and UV, triangle indices, baked WebP.
// Match neighbouring surface samples across UV seams and disconnected vertex
// buffers. Weight islands by physical area so dense speckle cannot win.
function inspectScan(points, index, parts) {
  const parent = Int32Array.from({ length: points.length / 3 }, (_, i) => i);
  function root(i) {
    while (parent[i] !== i) {
      parent[i] = parent[parent[i]];
      i = parent[i];
    }
    return i;
  }
  const cells = new Map(),
    areas = new Float32Array(index.length / 3);
  const cell = 0.08;
  const a = new T.Vector3(),
    b = new T.Vector3(),
    c = new T.Vector3(),
    cross = new T.Vector3();
  for (let i = 0; i < index.length; i += 3) {
    const id = index[i];
    parent[root(index[i + 1])] = root(id);
    parent[root(index[i + 2])] = root(id);
    a.fromArray(points, id * 3);
    b.fromArray(points, index[i + 1] * 3).sub(a);
    c.fromArray(points, index[i + 2] * 3).sub(a);
    areas[i / 3] = cross.crossVectors(b, c).length() / 2;
    const steps = clamp(Math.ceil(Math.max(b.length(), c.length()) / (cell * 0.8)), 1, 90);
    for (let s = 0; s <= steps; s++)
      for (let t = 0; t <= steps - s; t++) {
        const coord = (k) => Math.round((a[k] + (s * b[k] + t * c[k]) / steps) / cell);
        const key = coord("x") + 4096 * (coord("y") + 4096 * coord("z"));
        const other = cells.get(key);
        if (other === undefined) cells.set(key, id);
        else parent[root(id)] = root(other);
      }
  }
  let winner,
    largest = 0,
    total = 0;
  const sums = new Map();
  for (let i = 0; i < areas.length; i++) {
    const r = root(index[i * 3]),
      area = (sums.get(r) || 0) + areas[i];
    sums.set(r, area);
    total += areas[i];
    if (area > largest) {
      largest = area;
      winner = r;
    }
  }
  const box = new T.Box3(),
    kept = [];
  for (const p of parts) {
    const start = kept.length;
    for (let i = p.start; i < p.start + p.count; i += 3) {
      if (root(index[i]) !== winner) continue;
      for (let j = 0; j < 3; j++) {
        const id = index[i + j];
        kept.push(id);
        box.expandByPoint(a.fromArray(points, id * 3));
      }
    }
    p.start = start;
    p.count = kept.length - start;
  }
  const size = box.getSize(new T.Vector3());
  if (largest < total * 0.45 || size.x * size.y < 0.75 || largest < 1) return { photo: true };
  const center = box.getCenter(new T.Vector3());
  center.z = box.min.z + size.z * 0.39;
  const zoom = Math.min(
    6.6 / Math.hypot(size.x, size.y),
    4.9 / (size.z + Math.max(size.x, size.y) * 0.48),
  );
  return { center, zoom, turn: 0.29, indices: new Uint32Array(kept), box };
}

// A soft, local bed of reflected light follows the actual floor silhouette.
// It bridges small holes but fades completely at the outer boundary.
function footprint(scan, points) {
  const map = document.createElement("canvas");
  map.width = map.height = 192;
  const ctx = map.getContext("2d"),
    { indices, box, center } = scan;
  const span = Math.max(box.max.x - box.min.x, box.max.y - box.min.y) * 1.5;
  ctx.translate(96, 96);
  ctx.scale(192 / span, -192 / span);
  ctx.translate(-center.x, -center.y);
  for (let i = 0; i < indices.length; i += 3) {
    const a = indices[i] * 3,
      b = indices[i + 1] * 3,
      c = indices[i + 2] * 3;
    if (points[a + 2] > box.min.z + 0.13) continue;
    ctx.beginPath();
    ctx.moveTo(points[a], points[a + 1]);
    ctx.lineTo(points[b], points[b + 1]);
    ctx.lineTo(points[c], points[c + 1]);
    ctx.fill();
  }
  const mask = new T.CanvasTexture(map);
  const plane = new T.Mesh(
    new T.PlaneGeometry(span, span),
    new T.ShaderMaterial({
      uniforms: { mask: { value: mask } },
      transparent: true,
      depthWrite: false,
      vertexShader: `varying vec2 st;void main(){st=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
      fragmentShader: `varying vec2 st;uniform sampler2D mask;void main(){
 float broad=textureLod(mask,st,4.).a;
 float near=textureLod(mask,st,3.).a;
 gl_FragColor=vec4(vec3(.012)+vec3(.35,.305,.25)*smoothstep(.12,.62,near),smoothstep(.0,.56,broad)*.89);
 }`,
    }),
  );
  plane.position.set(center.x, center.y, box.min.z - 0.045);
  return plane;
}

// The camera turns about one eye. Accumulate the angular extent of the
// observed strip and feather it with noise fixed to surfaces in the room.
const coverage = { value: new T.Vector3() };
const reveal = `
uniform vec3 sweep;
float hashCell(vec3 p){
 p=fract(p*vec3(.1031,.11369,.13787));
 p+=dot(p,p.yzx+19.19);
 return fract((p.x+p.y)*p.z);
}
float cloud(vec3 p){
 vec3 i=floor(p), t=fract(p);
 t=t*t*(3.-2.*t);
 vec3 x=vec3(1.,0.,0.),y=x.yxz,z=x.yzx;
 return mix(mix(mix(hashCell(i),hashCell(i+x),t.x),mix(hashCell(i+y),hashCell(i+x+y),t.x),t.y),
            mix(mix(hashCell(i+z),hashCell(i+x+z),t.x),mix(hashCell(i+y+z),hashCell(i+1.),t.x),t.y),t.z);
}
vec3 exposed(vec3 color,vec3 point,float mini){
 if(sweep.z==0.)return color;
 float l=dot(color,vec3(.2126,.7152,.0722));
 vec3 grey=vec3(.08+.73*l);
 if(sweep.z<0.)return grey;
 vec3 v=point-vec3(4.45,.38,1.42);
 float angle=atan(v.y,v.x);if(angle<0.)angle+=6.283;
 float edge=angle-clamp(angle,sweep.x,sweep.y);
 float elevation=atan(v.z,length(v.xy))+.17;
 float noise=.25*(cloud(point*2.)-.5)+.14*(cloud(point*6.)-.5)+.075*(cloud(point*16.)-.5);
 float d=sweep.z-length(vec2(edge,elevation*.69))+noise;
 if(mini>.5&&d<0.)discard;
 return mix(grey,color,smoothstep(-.036,.036,d))+.095*(1.-smoothstep(.001,.021,abs(d)));
}
`;
async function loadModel(key) {
  const response = await fetch("./models/" + key + ".glb");
  if (!response.ok) throw Error(key);
  const data = await response.arrayBuffer();
  const length = new DataView(data).getUint32(12, true);
  const gltf = JSON.parse(new TextDecoder().decode(new Uint8Array(data, 20, length)));
  function bytes({ byteOffset, byteLength }) {
    return new Uint8Array(data, 28 + length + byteOffset, byteLength);
  }
  const [pos, idx, pic] = gltf.bufferViews;
  const image = createImageBitmap(new Blob([bytes(pic)], { type: "image/webp" }));
  await MeshoptDecoder.ready;
  function decode(view) {
    const ext = view.extensions.EXT_meshopt_compression;
    const out = new Uint8Array(view.byteLength);
    MeshoptDecoder.decodeGltfBuffer(out, ext.count, ext.byteStride, bytes(ext), ext.mode);
    return out.buffer;
  }
  const raw = new Uint16Array(decode(pos));
  const points = new Float32Array(raw.length / 2);
  const { translation, scale } = gltf.nodes[0];
  for (let i = 0; i < points.length; i++) {
    const axis = i % 3;
    points[i] = translation[axis] + (scale[axis] * raw[i * 2 - axis]) / 65535;
  }
  const geo = new T.BufferGeometry();
  geo.setAttribute("position", new T.BufferAttribute(points, 3));
  geo.setAttribute(
    "uv",
    new T.InterleavedBufferAttribute(new T.InterleavedBuffer(raw, 6), 2, 4, true),
  );
  let index = new Uint32Array(decode(idx));
  const { parts, scan } = gltf.meshes[0].extras;
  const framing = scan ? inspectScan(points, index, parts) : null;
  if (framing?.indices) index = framing.indices;
  geo.setIndex(new T.BufferAttribute(index, 1));

  const wall = new Uint8Array(raw.length / 6);
  for (const p of parts)
    if (["shell", "pane", "art", "door"].includes(p.name)) {
      for (let i = p.start; i < p.start + p.count; i++) wall[index[i]] = 1;
    }
  if (key === "living-sim")
    for (const p of parts) {
      if (p.name === "rug") for (let i = p.start; i < p.start + p.count; i++) wall[index[i]] = 2;
    }
  geo.setAttribute("wall", new T.BufferAttribute(wall, 1));
  geo.setAttribute("chosen", new T.BufferAttribute(new Uint8Array(wall.length), 1));
  const texture = new T.Texture(await image);
  texture.flipY = false;
  texture.anisotropy = 4;
  texture.needsUpdate = true;
  if (framing?.photo) {
    const photo = new T.Mesh(
      new T.PlaneGeometry(6.72, 5.46),
      new T.ShaderMaterial({
        uniforms: { picture: { value: texture } },
        vertexShader: `varying vec2 st;void main(){st=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
        fragmentShader: `varying vec2 st;uniform sampler2D picture;void main(){
 vec2 edge=abs(st-.5)*vec2(1.23,1.);
 if(length(max(edge-vec2(.545,.43),0.))>.07)discard;
 gl_FragColor=texture2D(picture,vec2(.5+.71*(st.x-.5),.56-.88*(st.y-.5)));
 }`,
      }),
    );
    photo.position.copy(focus);
    photo.userData = { key, photo: true, bytes: data.byteLength };
    return photo;
  }
  if (framing) fitScan(framing, points);
  const pigments = new Float32Array(wall.length * 3);
  const finishes = {
    floor: [0.49, 0.37, 0.27],
    desktop: [0.72, 0.49, 0.29],
    iron: [0.14, 0.16, 0.18],
    keys: [0.62, 0.63, 0.61],
    paper: [0.88, 0.83, 0.72],
    folder: [0.34, 0.51, 0.52],
    display: [0.16, 0.29, 0.33],
  };
  for (const p of parts)
    if (finishes[p.name])
      for (let i = p.start; i < p.start + p.count; i++)
        pigments.set(finishes[p.name], index[i] * 3);
  geo.setAttribute("pigment", new T.BufferAttribute(pigments, 3));
  const material = new T.ShaderMaterial({
    side: T.DoubleSide,
    uniforms: {
      mixAmount: { value: 1 },
      plain: { value: 0 },
      furnished: { value: key === "living-sim" ? 1 : 0 },
      rough: { value: scan ? 1 : 0 },
      sweep: coverage,
      mini: { value: 0 },
      picture: { value: texture },
      cut: { value: new T.Vector2(4, 4) },
    },
    vertexShader: `attribute vec3 pigment;varying vec3 tint;attribute float wall,chosen;varying float lift;
varying vec3 point; varying vec2 st; varying float surface;
void main(){
tint=pigment;point=position;st=uv;surface=wall;lift=chosen*.5;point.z+=lift*.14;
gl_Position=projectionMatrix*modelViewMatrix*vec4(point,1.);
}`,
    fragmentShader: `varying float lift;uniform sampler2D picture;uniform float mini,rough,furnished,mixAmount,plain;
${reveal}varying vec3 tint;
uniform vec2 cut;
varying vec3 point; varying vec2 st; varying float surface;
void main(){
float h=4.;
if(surface>.5&&surface<1.5){
 if(point.x<.31 && point.y<4.59)h=cut.x;
 if(point.y>4.42 && point.x>.01)h=min(h,cut.y);
 if(point.x<=.01&&point.y>=4.59)h=min(cut.x,cut.y);
 if(point.z>max(h,.00025)||(h<=.001&&(point.x<-.001||point.y>4.601)))discard;
}
vec3 color=texture2D(picture,st).rgb;
if(furnished>.5){
 if(surface>1.5)discard;
 else if(surface>.5&&abs(point.z)<.001){
  float row=floor(point.y*7.);
  float plank=floor(point.x*.75+row*.37);
  float seam=min(fract(point.y*7.),fract(point.x*.75+row*.37));
  float grain=sin(173.*point.y+sin(5.*point.x+row))+sin(point.y*76.+sin(point.x*3.));
  color*=vec3(.91,.77,.63);
  color+=.017*grain+.048*sin(row*41.+plank*31.)-.082*(1.-smoothstep(.0,.035,seam));
 }
}
if(rough>.5){
 float haze=sin(dot(point,vec3(3.4,-2.4,3.6)))+.5*cos(point.y*5.+point.x*2.+point.z);
 color=mix(color,textureLod(picture,st,3.3).rgb,.77*smoothstep(.36,1.2,haze));
 float l=dot(color,vec3(.24,.65,.11));color=mix(color,vec3(l),.42)*vec3(.95,1.,1.06);
 if(point.x<.03&&color.r>1.2*color.b)color=vec3(.53,.68,.7)*l*1.43;
 if(tint.r>0.){
 vec3 N=normalize(cross(dFdx(point),dFdy(point)));
 color=tint*(.71+.26*abs(N.z)+.09*abs(N.x));
 if(tint.r>.71&&tint.r<.75)color+=.015*sin(point.x*122.+sin(point.y*4.));
 if(tint.r>.48&&tint.r<.50){
 float row=floor(point.y*7.);float seam=min(fract(point.y*7.),fract(point.x*.68+row*.33));
 float grain=sin(173.*point.y+sin(5.*point.x+row))+sin(point.y*76.+sin(point.x*3.));
 color+=.021*grain+.042*sin(row*41.+floor(point.x*.68+row*.33))-.058*(1.-smoothstep(.0,.02,seam));
 color*=.78+.33*smoothstep(.05,1.6,point.x);
 color*=1.-.38*exp(-1.6*pow(length((point.xy-vec2(1.77,2.26))*vec2(1.3,.84)),2.));
 }
 if(tint.r>.6&&tint.r<.64&&N.z>.75)color*=.47+.39*smoothstep(0.,.16,min(fract(point.y*22.),fract(point.x*25.)));
 if(tint.g>.28&&tint.g<.30)color+=vec3(.16,.25,.33)*smoothstep(1.,1.53,point.z)+.2*step(1.25+.12*sin(point.y*8.)+.04*cos(point.y*19.),point.z);
 }
}
color=(color-.36)*1.065+.376;
if(h<=.001&&point.z<-.001)color=vec3(.21,.145,.10);

color=exposed(color,point,mini);
if(plain>2.5) color=floor(8.*pow(max(color,vec3(.0)),vec3(.89,.96,1.05)))/8.;
else if(plain>1.5) color=mix(color,vec3(.98,.94,.86),.25)+.19*step(.6,color.r);
else if(plain>.5){
 vec3 n=normalize(cross(dFdx(point),dFdy(point)));
 color=vec3(.75,.76,.75)*(.47+.49*abs(dot(n,normalize(vec3(.45,-.32,1.)))));
}
gl_FragColor=vec4(color+lift*.18,mixAmount);
}`,
  });
  const mesh = new T.Mesh(geo, material);
  mesh.userData = {
    parts,
    key,
    framing,
    bytes: data.byteLength,
    source: data,
    ground: framing ? footprint(framing, points) : null,
  };
  return mesh;
}

// Feather the footprint in world space so the contact shadow turns with the floor.

const shadow = new T.Mesh(
  new T.PlaneGeometry(10, 10),
  new T.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    vertexShader: `varying vec2 p;void main(){p=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
    fragmentShader: `varying vec2 p;void main(){
float d=length(max(vec2(0.),abs(p)-vec2(2.35,2.15)));
gl_FragColor=vec4(0.,0.,0.,.68*exp(-d*d*3.)+.24*exp(-d*d*16.));}`,
  }),
);
shadow.position.set(2.5, 2.3, -0.145);
function pose(view, box, framing) {
  const special = view === orbit && pro();
  camera = special && options.flat ? flat : perspective;
  const target = framing?.center ?? focus;
  const { pitch, zoom } = view;
  const yaw = view.yaw + (framing?.turn ?? 0);
  const r = 12;
  camera.position
    .set(Math.sin(yaw) * Math.cos(pitch), -Math.cos(yaw) * Math.cos(pitch), Math.sin(pitch))
    .multiplyScalar(r)
    .add(target);
  camera.lookAt(target);
  camera.zoom = zoom * (framing?.zoom ?? 1);
  camera.fov = special ? options.lens : 34;
  if (camera === flat) camera.zoom *= 34 / options.lens;
  camera.setViewOffset(
    box.w,
    box.h,
    box.w / 2 - box.x - (view.panX ?? 0) - (framing?.offset?.x ?? 0) * box.w,
    box.h / 2 - box.y - (view.panY ?? 0) - (framing?.offset?.y ?? 0) * box.h,
    width,
    height,
  );
}
const phone = matchMedia("(max-width:700px), (max-height:500px) and (max-width:950px)");
let camerasShown = false;
let layout = new URLSearchParams(location.search).get("phone") === "2" ? 2 : 1;
function switchPhone(n) {
  layout = n;
  const url = new URL(location.href);
  url.searchParams.set("phone", n);
  history.replaceState(null, "", url);
  reflectPhone();
  invalidate();
}
function reflectPhone() {
  document.documentElement.dataset.phone = layout;
  document
    .querySelectorAll(".layouts button")
    .forEach((b, i) => b.setAttribute("aria-pressed", i + 1 === layout));
}
function stage() {
  if (document.body.classList.contains("building") && height > 500) {
    const s = Math.min(width * 0.935, (height - 197) * 1.18);
    return { w: s, h: s, x: width * 0.512, y: height * 0.43 };
  }
  const landscape = phone.matches && width > height;
  if (phone.matches && pro() && $(".expert") && !expanded) {
    const visible = height - ($(".dock")?.offsetHeight ?? 110);
    const top = landscape ? 61 : 70;
    const available =
      (landscape ? visible : visible * (height < 665 ? 0.53 : 0.58)) - top - (simulation ? 38 : 12);
    const s = Math.min((landscape ? width - 280 : width) * 0.89, available * 1.16);
    return { w: s, h: s, x: landscape ? (width - 280) / 2 : width / 2, y: top + available * 0.47 };
  }
  if (phone.matches) {
    const dock = $(".dock");
    const open = expanded && !!dock;
    const top = landscape
      ? 62
      : layout === 2 && !open && !camerasShown && !past() && !simulation
        ? 132
        : 72;
    const areaW = landscape ? width * 0.436 : width;
    const reserved = landscape
      ? 0
      : open
        ? dock.offsetHeight
        : camerasShown
          ? 168
          : simulation
            ? 117
            : past()
              ? 138
              : 167;
    const free = height - reserved - top;
    const s = Math.min(areaW * 0.968, Math.max(90, free * 1.18));
    return { w: s, h: s, x: areaW * 0.504, y: top + free * 0.47 };
  }
  // Portrait tablets have room for a horizontal camera row below the model.
  if (!expert && height > width && height >= 940) {
    const space = height - 484;
    const s = Math.min(width * 0.92, space * 1.18);
    return { w: s, h: s, x: width * 0.504, y: 80 + space * 0.47 };
  }
  const w = width - Math.max(expert && width < 1100 ? 280 : 0, clamp(width * 0.2, 216, 290));
  // The open rows need a little more headroom at laptop heights.
  const space = height - 340;
  const s = Math.min(w * 0.935, space * 1.22);
  return { w: s, h: s, x: w * 0.512, y: 86 + space * 0.45 };
}
function renderRoom(model, view, box) {
  pose(view, box, model.userData.framing);
  if (model.userData.photo) {
    model.quaternion.copy(camera.quaternion);
    renderer.render(model, camera);
    return;
  }
  renderer.render(model.userData.ground ?? shadow, camera);
  const cut = model.material.uniforms.cut.value;
  const special = view === orbit && pro();
  if (special && options.grid) renderer.render(grid, camera);
  const ceiling = special ? options.cut : 4;
  const x = !walls || camera.position.x < 0 ? 0 : ceiling,
    y = !walls || camera.position.y > 4.6 ? 0 : ceiling;
  const step = motion.matches ? 4 : Math.min(1, delta * 0.016);
  cut.x += clamp(x - cut.x, -step, step);
  cut.y += clamp(y - cut.y, -step, step);
  if (Math.abs(cut.x - x) + Math.abs(cut.y - y) > 0.001) invalidate();
  if (special) layers(model);
  else renderer.render(model, camera);
}
let room;
let lastFrame = 0,
  delta = 0;
function draw(time) {
  if (frame) cancelAnimationFrame(frame);
  delta = clamp(time - lastFrame, 10, 48);
  lastFrame = time;
  frame = 0;
  renderer.clear();
  if (transition || gallery || capturing || simulation) resetPose(room);
  if (transition) {
    drawTransition(time);
    return;
  }
  if (gallery) {
    drawGallery();
    return;
  }
  if (!room) return;
  if (capturing) drawScan(time);
  else if (simulation) drawSimulation(time);
  else drawPlace(time);
  if (expert) {
    annotations();
    if (section === "View")
      document.querySelectorAll('[data-act^="axis-"]').forEach((b, i) => {
        const pressed = String(i === axisIndex());
        if (b.getAttribute("aria-pressed") !== pressed) b.setAttribute("aria-pressed", pressed);
      });
  }
  if (peek && !feeds.length && $(".peek canvas")) {
    const target = $(".peek canvas"),
      box = stage(),
      d = renderer.getPixelRatio();
    target
      .getContext("2d")
      .drawImage(
        canvas,
        (box.x - box.w * 0.58) * d,
        (box.y - box.h * 0.34) * d,
        box.w * 1.16 * d,
        box.h * 0.696 * d,
        0,
        0,
        320,
        192,
      );
  }
  document.body.dataset.ready = "true";
}

const fingers = new Map();
let tapStart;
canvas.oncontextmenu = (e) => e.preventDefault();
function distance() {
  const [a, b] = fingers.values();
  return Math.hypot(a.x - b.x, a.y - b.y);
}
canvas.onpointerdown = (e) => {
  tapStart = fingers.size ? null : e;
  canvas.setPointerCapture(e.pointerId);
  fingers.set(e.pointerId, e);
  if (
    simMesh &&
    !(pro() && (section === "Measure" || (section === "Robot" && options.picking >= 0)))
  ) {
    if (fingers.size === 1) pickItem(e);
    else cancelDrag();
  }
};
canvas.onpointerup = canvas.onpointercancel = (e) => {
  if (drag?.start.pointerId === e.pointerId) {
    if (e.type === "pointercancel") cancelDrag();
    else {
      dragItem(e);
      finishDrag();
    }
  }
  if (
    (pro() ||
      (phone.matches && !simulation && !capturing && !gallery && activeCam < 0 && $(".dock"))) &&
    room &&
    tapStart &&
    e.type === "pointerup" &&
    Math.hypot(tapStart.x - e.x, tapStart.y - e.y) < 4
  ) {
    if (phone.matches && !pro() && !simulation && tapMount(e)) openTiles();
    else if (pro()) {
      if (section === "Measure") measureAt(e);
      else if (section === "Robot" && options.picking >= 0) putTarget(e);
      else if (!simulation && !room.userData.photo) pickScene(e);
    }
  }
  tapStart = null;
  fingers.delete(e.pointerId);
};
canvas.onpointermove = (e) => {
  if (activeCam >= 0 || dragItem(e)) return;
  if (simMesh && !fingers.size && e.pointerType === "mouse") hoverItem(e);
  if (capturing) {
    panScan(e);
    return;
  }
  const last = fingers.get(e.pointerId);
  if (!last) return;
  const d = fingers.size === 2 ? distance() : 0;
  fingers.set(e.pointerId, e);
  if (d) moved();
  if (d) orbit.zoom = clamp((orbit.zoom * distance()) / d, 0.6, 2.7);
  else {
    moved();
    const dx = e.x - last.x,
      dy = e.y - last.y;
    if (e.shiftKey || e.buttons === 2) {
      orbit.panX = (orbit.panX ?? 0) + dx;
      orbit.panY = (orbit.panY ?? 0) + dy;
    } else if (e.ctrlKey) orbit.zoom = clamp(orbit.zoom * Math.exp(-dy * 0.01), 0.6, 2.7);
    else {
      orbit.yaw -= dx * (pro() && options.blender ? 0.005 : 0.008);
      orbit.pitch = clamp(
        orbit.pitch + dy * (pro() && options.blender ? -0.005 : 0.006),
        0.001,
        Math.PI / 2,
      );
    }
  }
  invalidate();
};
canvas.onwheel = (e) => {
  if (activeCam >= 0) return;
  moved();
  orbit.zoom = clamp(orbit.zoom * Math.exp(-e.deltaY * 0.001), 0.6, 2.7);
  invalidate();
};
canvas.onkeydown = (e) => {
  if (activeCam >= 0) return;
  if (
    pro() &&
    pointKeys() &&
    ["ArrowUp", "ArrowRight", "ArrowDown", "ArrowLeft", "Enter", " "].includes(e.key)
  ) {
    e.preventDefault();
    const p = crosshair(),
      n = e.shiftKey ? 1 : 12;
    p.x = clamp(
      p.x + n * (Number(e.key === "ArrowRight") - Number(e.key === "ArrowLeft")),
      10,
      viewWidth() - 10,
    );
    p.y = clamp(
      p.y + n * (Number(e.key === "ArrowDown") - Number(e.key === "ArrowUp")),
      10,
      $(".overlay").offsetHeight - 8,
    );
    if (e.key === "Enter" || e.key === " ") {
      if (section === "Measure") measureAt(p);
      else putTarget(p);
    }
    invalidate();
    return;
  }
  if (simMesh && selected && pro() && ["r", "h"].includes(e.key.toLowerCase())) {
    gesture++;
    if (e.key.toLowerCase() === "h") releaseAction("hide-object");
    else {
      editObject("turn", (turns[selected.name] ?? 0) + (e.shiftKey ? -15 : 15));
      panel();
    }
    return;
  }
  if (simMesh && editByKey(e)) return;
  if (e.key === "+" || e.key === "-") {
    orbit.zoom = clamp(orbit.zoom * (e.key === "+" ? 1.1 : 1 / 1.1), 0.6, 2.7);
    moved();
    invalidate();
    return;
  }
  if (!e.key.startsWith("Arrow")) return;
  e.preventDefault();
  if (capturing) {
    pan = clamp(pan + (e.key === "ArrowLeft" ? 0.1 : -0.1), -0.76, 0.76);
    invalidate();
    return;
  }
  moved();
  if (e.key === "ArrowRight") orbit.yaw += 0.16;
  if (e.key === "ArrowLeft") orbit.yaw -= 0.16;
  if (e.key === "ArrowDown") orbit.pitch = Math.max(0.12, orbit.pitch - 0.1);
  if (e.key === "ArrowUp") orbit.pitch = Math.min(1.48, orbit.pitch + 0.1);
  invalidate();
};

const main = $("main"),
  dialog = $("dialog");
// The source is an open dollhouse. Finish the missing faces for interior views.
const lining = new T.Mesh(
  new T.BoxGeometry(5.16, 4.62, 2.68),
  new T.ShaderMaterial({
    uniforms: { sweep: coverage },
    side: T.BackSide,
    vertexShader: `varying vec3 p;void main(){p=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
    fragmentShader: `varying vec3 p;
${reveal}
void main(){
vec3 d=vec3(2.58,2.31,1.34)-abs(p);
float edge=max(max(min(d.x,d.y),min(d.x,d.z)),min(d.y,d.z));
vec3 tint=p.z>1.33?vec3(.77,.74,.7):vec3(.68,.65,.61);
gl_FragColor=vec4(exposed(tint*(.78+.21*smoothstep(0.,.55,edge)-.045*p.x),p+vec3(2.5,2.3,1.31),0.),1.);}`,
  }),
);
lining.position.set(2.5, 2.3, 1.31);
function renderInterior() {
  renderer.render(room, camera);
  if (current.id === "living" || current.id === "factory" || room.userData.framing)
    renderer.render(lining, camera);
}
const paths = {
  cameras: "M3 6h12v12H3zM15 10l6-3v10l-6-3",
  back: "M20 12H4m7-7-7 7 7 7",
  close: "M6 6l12 12M6 18 18 6",
  scan: "M3 8V5a2 2 0 0 1 2-2h3m8 0h3a2 2 0 0 1 2 2v3m0 8v3a2 2 0 0 1-2 2h-3M8 21H5a2 2 0 0 1-2-2v-3M7 9l5-2.7L17 9v6l-5 2.7L7 15zm0 0 5 3 5-3m-5 3v5.7",
  box: "M3 7l9-5 9 5v10l-9 5-9-5zm0 0 9 5 9-5m-9 5v10",
  more: "M5 12h.1m6.9 0h.1m6.9 0h.1",
  plus: "M5 12h14M12 5v14",
  centre: "M2 12h5m10 0h5M12 2v5m0 10v5M4 12a8 8 0 1 0 16 0 8 8 0 1 0-16 0",
  bell: "M4 17h16l-2-4V9a6 6 0 0 0-12 0v4zm6 3q2 3 4 0",
};
function icon(name) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${name === "more" ? 3.5 : 1.7}" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
}
function button(action, label, symbol = "", style = "") {
  const name =
    action === "add-camera"
      ? "Add camera"
      : label
        ? ""
        : { back: "Back", close: "Close", more: "More" }[symbol];
  return `<button type="button" class="${style}" data-act="${action}" ${name ? 'aria-label="' + name + '"' : ""}>${symbol ? icon(symbol) : ""}${label}</button>`;
}
const scanButton = () => button("scan", "Scan", "scan", "primary scan");
const dot = '<i class="dot"></i>';
const closeButton = () => button("Close", "", "close", "round");
const backButton = () => button("Back", "", "back", "glass round");
let keyboard = false,
  sheetOpener;
document.addEventListener(
  "keydown",
  () => {
    keyboard = true;
  },
  true,
);
document.addEventListener(
  "pointerdown",
  () => {
    keyboard = false;
  },
  true,
);
function focusForKeys(selector) {
  if (keyboard) $(selector)?.focus({ preventScroll: true });
}
function sheet(title, content) {
  const prior = document.activeElement.dataset.act;
  if (!dialog.open) sheetOpener = prior;
  dialog.classList.toggle("place-menu", title === escapeText(current.name) && !gallery);
  dialog.setAttribute("aria-label", title);
  dialog.scrollTop = 0;
  dialog.innerHTML = `<header><h2 tabindex="-1" autofocus>${title}</h2>${closeButton()}</header>${content}`;
  if (!dialog.open) dialog.showModal();
  if (keyboard) {
    const same = prior && dialog.querySelector('[data-act="' + prior + '"]');
    (same || dialog.querySelector("input,button")).focus();
  }
}
dialog.addEventListener("close", () => {
  if (!dialog.open && sheetOpener && document.activeElement === document.body)
    focusForKeys('[data-act="' + sheetOpener + '"]:not([hidden])');
  if (["#menu", "#qr"].includes(location.hash)) setHash(gallery ? "places" : "place");
});
dialog.onclick = (e) => {
  if (e.target === dialog && e.clientX >= 0) {
    const r = dialog.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
      dialog.close();
  }
};
const escapeText = (value) => {
  const node = document.createElement("span");
  node.textContent = value;
  return node.innerHTML;
};
let current = { name: "Living room", id: "living", model: "living-now" };
const defaultFeeds = [
  { name: "Shelf", eye: [4.74, 4.06, 2.1], target: [1.12, 2.28, 0.46] },
  { name: "Door", at: 0.58, eye: [0.2, 0.5, 2.3], target: [2.62, 3.38, 0.67] },
];
const cache = new Map();
const models = new Map();
function getModel(key) {
  if (!cache.has(key))
    cache.set(
      key,
      loadModel(key).then((m) => {
        models.set(key, m);
        invalidate();
        return m;
      }),
    );
  return cache.get(key);
}
let activeCam = -1,
  scrub = 1,
  expanded = false,
  changed = false,
  flight = 0,
  flightCam = 0;
const isLive = (p = current) => !p.status || p.status === "Live";
const scanDates = (p = current) => [
  "Mar 4",
  "Jul 9",
  p.status === "3 days ago" ? "Dec 27" : "Dec 28",
];
const endLabel = () => (isLive() ? "Live" : scanDates()[2]);
function statusText(p) {
  return isLive(p)
    ? dot
    : p.status + (p.status.startsWith("Building") ? '<i class="progress"></i>' : "");
}
// Synthetic UTC calendar. Camera spans indicate when a camera was connected.
// There is no media store. The preview is another projection of the same GLB.
const day = 86400,
  hour = 3600,
  start = Date.UTC(2026, 0, 1) / 1000;
const now = start + 363 * day + 21 * hour + 43 * 60 + 28;
const july = start + 189 * day + 19 * hour + 35 * 60 + 9;
const december = (p = current) => start + (p.status === "3 days ago" ? 360 : 361) * day + 10 * hour;
const endTime = () =>
  isLive() ? now : december() + 105 + Math.floor(noise(current.id === "living" ? 68 : 62) * 512);
const months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
function dateAt(t) {
  const d = new Date(t * 1000);
  return months[d.getUTCMonth()] + " " + d.getUTCDate();
}
const clockAt = (t) => new Date(t * 1000).toISOString().slice(11, 19);
const cursor = () => Math.round(start + scrub * (endTime() - start));
const past = () => scrub < 1;
const dayIndex = (t = cursor()) => (t >= december() ? 2 : t >= july - 2 * hour ? 1 : 0);
const tileDate = () => (past() ? "<small>" + dateAt(cursor()) + "</small>" : dot);
function noise(i) {
  let n = Math.imul(i ^ (i >>> 16), 0x45d9f3b);
  n = Math.imul(n ^ (n >>> 16), 0x45d9f3b);
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}
const kinds = ["Door opened", "Person seen", "Chair moved", "Scan", "Room changed", "Door after 9"];
let order = [],
  muted = new Set(),
  selectionRange;
function scanTimes(p = current) {
  const dates =
    p.id === "living"
      ? [
          start + 8 * hour,
          start + 33 * day + 15 * hour,
          start + 62 * day + 9 * hour,
          start + 96 * day + 13 * hour,
          start + 143 * day + 11 * hour,
          july - 2 * hour,
          start + 221 * day + 17 * hour,
          start + 302 * day + 8 * hour,
          december(p),
        ]
      : [start + 62 * day + 9 * hour, july - 2 * hour, december(p)];
  return dates.map((t, i) => ({
    t,
    cam: -1,
    kind: 3,
    length: 105 + Math.floor(noise(i + 60) * 512),
    row: "Scans",
  }));
}
function scanMarks() {
  return scans(current).map(
    (date) =>
      scanTimes(current).find((m) => dateAt(m.t) === date) ?? {
        t: Date.parse(date + " 2026 10:00 UTC") / 1000,
        cam: -1,
        kind: 3,
        length: 257,
        row: "Scans",
      },
  );
}
const recordings = Array.from({ length: 4 }, (_, cam) => {
  const spans = [];
  for (let d = 0; d < 364; d++) {
    const a = start + day * d,
      n = cam * 5000 + d;
    // Planned maintenance and occasional multi-day outages.
    if (
      (cam === 0 && ((d >= 73 && d < 81) || (d >= 226 && d < 239))) ||
      (cam === 1 && ((d >= 151 && d < 162) || (d >= 319 && d < 326)))
    )
      continue;
    if ((d === 358 && cam === 0) || (d === 361 && cam === 1)) {
      spans.push([a, a + 7 * hour], [a + 15 * hour, a + day]);
      continue;
    }
    const gap = a + (d === 189 || d === 363 ? 17.9 + cam * 2.4 : 7 + noise(10 + n) * 13) * hour;
    if (d === 189 || d === 363 || noise(456 + n) < 0.21)
      spans.push([a, gap], [gap + hour * (0.18 + noise(n + 29) * 0.72), a + day]);
    else spans.push([a, a + day]);
  }
  return spans;
});
const connected = (cam, t) => recordings[cam].some(([a, b]) => t >= a && t < b);
const events = [];
function addEvent(t, kind) {
  const cam = kind === 0 || kind === 5 ? 1 : kind === 1 ? Math.floor(noise(t) * 2) : 0;
  if (!connected(cam, t)) return;
  events.push({
    t,
    kind,
    cam,
    duration: Math.round(200 + noise(t) * 2200),
    row: ["Door", "People", "Changes", "", "Changes", "Alerts"][kind],
  });
}
for (let i = 1; events.length < 59; i++) {
  const d = Math.floor(noise(i + 880) * 356);
  if ((d % 7 === 2 || d % 7 === 3) && noise(i + 800) < 0.76) continue;
  const t =
    start +
    day * d +
    Math.floor(hour * (noise(i + 309) > 0.25 ? 17 + noise(i + 92) * 5 : 7 + noise(i + 60) * 10));
  addEvent(t, [0, 1, 1, 2, 4][i % 5]);
  if (i % 4 === 0) addEvent(t + Math.floor(240 * noise(i + 50)) + 6, 1);
}
for (const [i, offset] of [
  -6120, -4719, -3236, -3102, -3071, -2954, -2921, -1280, -347, -24, 0, 13, 56, 93, 194, 382, 403,
  1021, 1928, 2784, 3987, 5764,
].entries())
  addEvent(july + offset, i === 21 ? 5 : i === 10 ? 0 : [1, 0, 2, 4, 1][i % 5]);
for (const [i, offset] of [
  19021, 16108, 11891, 11682, 9011, 8712, 6920, 5401, 2014, 284, 141, 35,
].entries())
  addEvent(now - offset, [1, 0, 4, 2][i % 4]);
// Visits on either side of the July sample evening.
for (const d of [187, 188, 190, 191, 192]) {
  for (let i = 0; i < 2 + noise(d) * 4; i++) {
    const hourOfDay = i === 0 ? 7 + noise(d) * 2 : 16 + noise(31 * d + i) * 6;
    addEvent(start + d * day + Math.round(hourOfDay * hour), [0, 1, 2, 1, 4, 0][i]);
  }
}
// The last week has distinct morning visits and longer evening clusters.
for (let d = 357; d <= 363; d++) {
  const base = start + d * day;
  const visits = [7.2 + noise(d) * 1.7, 17.1 + noise(d + 1), 19 + noise(d + 7) * 1.2];
  for (const [i, at] of visits.entries()) {
    const count = i ? 3 + Math.floor(noise(d * 5 + i) * 9) : 1 + Math.floor(noise(d) * 4);
    for (let j = 0; j < count; j++) {
      const t =
        base + Math.round((at + noise(d * 62 + i * 15 + j) ** 1.5 * (i ? 2.12 : 0.48)) * hour);
      if (t <= now) addEvent(t, j === 0 ? 0 : [1, 2, 4, 1][(d + j) % 4]);
    }
  }
}
function rows() {
  const names = feeds.length
    ? ["Scans", ...feeds.map((f) => f.name), "People", "Changes", "Alerts"]
    : ["Scans"];
  return [...new Set([...order.filter((n) => names.includes(n)), ...names])];
}
let kindFilter = -1,
  camFilter = -1;
const visible = (name) => !muted.has(name);
function marks() {
  return [...(isLive() ? events.filter((m) => feeds[m.cam]) : []), ...scanMarks()]
    .filter(
      (m) =>
        m.t <= endTime() &&
        (m.kind !== 5 || (alertText && showAlert)) &&
        visible(m.row) &&
        (camFilter < 0 || m.cam === camFilter) &&
        (kindFilter < 0 || m.kind === kindFilter),
    )
    .sort((a, b) => a.t - b.t);
}
function stepTime(dir, fine = false) {
  pause();
  const list = marks(),
    t = cursor();
  const next = dir > 0 ? list.find((m) => m.t > t) : list.findLast((m) => m.t < t);
  seek(fine ? t + dir : (next?.t ?? (dir > 0 ? endTime() : start)));
}
function rowMenu() {
  sheet(
    "Rows",
    rows()
      .map(
        (name, i) =>
          `<div class="row-setting">${row("lane-" + i, escapeText(name), "", visible(name))}${i ? button("raise-" + i, "Up") : ""}${i < rows().length - 1 ? button("lower-" + i, "Down") : ""}</div>`,
      )
      .join(""),
  );
}
$("aside").insertAdjacentHTML(
  "afterbegin",
  `<div class="layouts" role="group" aria-label="Phone layout">${button("phone-1", "Phone 1")}${button("phone-2", "Phone 2")}</div>`,
);
reflectPhone();

let span,
  first,
  rate = 1,
  playing = false,
  playTimer,
  peek,
  selectedEvent;
const total = () => endTime() - start;
function range(s, from) {
  span = clamp(s, 6, total());
  first = clamp(from, start, endTime() - span);
}
function revealTime(t) {
  if (t < first || t > first + span) range(span, t - span * 0.5);
}
function seek(t, follow = true) {
  if (comparing()) {
    options.compare = false;
    panel();
  }
  scrub = clamp((Math.round(t) - start) / total(), 0, 1);
  if (follow) revealTime(cursor());
  updateTime();
}
function pause() {
  clearInterval(playTimer);
  playing = false;
}
function play() {
  if (playing) {
    pause();
    updateTime();
    return;
  }
  if (!past()) seek(marks().findLast((m) => m.t < endTime())?.t ?? start);
  let tick = performance.now(),
    base = cursor();
  playing = true;
  playTimer = setInterval(() => {
    if (!$(".track") || simulation || capturing) {
      pause();
      return;
    }
    const t = base + Math.floor(((performance.now() - tick) * rate) / 1000);
    if (t >= endTime()) pause();
    if (t !== cursor()) seek(t);
  }, 60);
  updateTime();
}
function datedKey(day = dayIndex()) {
  if (!["living", "factory"].includes(current.id)) return current.model;
  return current.id + "-" + ["mar", "jul", "dec"][day];
}
let wanted;
function refreshModel() {
  const key = current.model;
  wanted = key;
  getModel(key).then(async (model) => {
    // A photo has no interior. Use the sample room as the simulated camera.
    if (capturing && model.userData.photo) model = await getModel("living-now");
    if (wanted === key && capturing) {
      room = model;
      invalidate();
    }
  });
}
let feeds = defaultFeeds;
function cameraTiles() {
  return `<svg class="leaders" aria-hidden="true">${feeds.map(() => '<path/><circle r="3"/>').join("")}</svg>
<section class="feeds" aria-label="Cameras">${feeds.map((c, i) => `<button class="feed" data-act="view-${i}"><canvas width="400" height="240"></canvas><span>${tileDate()}${c.name}</span></button>`).join("")}${feeds.length < 4 ? button("add-camera", "Camera", "plus", "add") : ""}</section>`;
}
function interior(cam) {
  camera = perspective;
  const { eye, target } = cam;
  camera.clearViewOffset();
  camera.aspect = 5 / 3;
  camera.zoom = 1;
  camera.fov = cam.lens ?? 61;
  camera.position.fromArray(eye);
  camera.lookAt(...target);
  camera.updateProjectionMatrix();
}
// Pick a real point on the shell for each mount. A vanished wall has no pin.
// Search down and along the wall if the intended mounting spot was never scanned.
function mounts(model) {
  if (model.userData.mounts?.length === feeds.length) return model.userData.mounts;
  const raycaster = new T.Raycaster();
  const result = feeds.map((feed, i) => {
    const side = i === 0 ? "y" : "x";
    const target = feed.target;
    for (const z of [2.29, 2.14, 1.98, 1.77, 1.57]) {
      for (const offset of [0, 0.19, 0.41, 0.68, 1.05, 1.6]) {
        const base =
          side === "y"
            ? new T.Vector3(4.56 - offset, 3.95, z)
            : new T.Vector3(0.58, feed.at + offset, z);
        const dir = side === "y" ? new T.Vector3(0, 1, 0) : new T.Vector3(-1, 0, 0);
        raycaster.set(base, dir);
        raycaster.far = 1;
        const hit = raycaster
          .intersectObject(model)
          .find(
            (h) =>
              model.geometry.attributes.wall.getX(h.face.a) > 0 &&
              Math.abs(h.face.normal[side]) > 0.65,
          );
        if (hit) {
          const eye = hit.point.clone().addScaledVector(dir, -0.22).toArray();
          return { eye, target, point: hit.point, side };
        }
      }
    }
    const box = model.userData.framing?.box;
    if (box && i === 0) {
      const shelf = model.userData.parts.find((p) => p.name === "shelf" && p.count);
      if (shelf) {
        const bounds = new T.Box3();
        const g = model.geometry;
        for (let j = shelf.start; j < shelf.start + shelf.count; j++)
          bounds.expandByPoint(
            new T.Vector3().fromBufferAttribute(g.attributes.position, g.index.array[j]),
          );
        const point = new T.Vector3(bounds.max.x - 0.08, bounds.min.y, bounds.max.z - 0.17);
        return {
          point,
          eye: [point.x + 0.06, point.y - 0.18, point.z + 0.1],
          target: [1, 1.95, 0.65],
        };
      }
    }
    const eye = box ? [box.max.x - 0.3, box.max.y - 0.44, 1.95] : feed.eye;
    return { eye, target };
  });
  model.userData.mounts = result;
  return result;
}
function paintTiles() {
  const tiles = [...document.querySelectorAll(".feed canvas")];
  if (!tiles.length || room.userData.photo || tiles[0].dataset.key === room.userData.key) return;
  const cut = room.material.uniforms.cut.value,
    save = cut.clone();
  cut.set(4, 4);
  const scale = renderer.getPixelRatio(),
    w = Math.min(400, canvas.width, canvas.height / 0.6),
    h = w * 0.6;
  renderer.setViewport(0, 0, w / scale, h / scale);
  tiles.forEach((target, i) => {
    interior(placed(room)[i]);
    renderer.clear();
    renderInterior();
    const ctx = target.getContext("2d");
    ctx.fillStyle = "#282929";
    ctx.fillRect(0, 0, target.width, target.height);
    ctx.drawImage(canvas, 0, canvas.height - h, w, h, 0, 0, target.width, target.height);
    target.dataset.key = room.userData.key;
  });
  $(".feeds").classList.add("ready");
  preview();
  renderer.setViewport(0, 0, width, height);
  renderer.clear();
  cut.copy(save);
  invalidate();
}
function leaders() {
  const svg = $(".leaders");
  if (!svg) return;
  svg.toggleAttribute("hidden", !!flight);
  if (flight || (!phone.matches && !$(".feeds").offsetWidth)) return;
  const row = !pro() && getComputedStyle($(".feeds")).flexDirection === "row";
  const rail = $(".feeds").getBoundingClientRect();
  const { x: cx, y: cy, w } = stage();
  const radius = w * orbit.zoom;
  const cut = room.material.uniforms.cut.value;
  document.querySelectorAll(".feed").forEach((el, i) => {
    const pin = placed(room)[i],
      path = svg.children[i * 2],
      point = path.nextElementSibling;
    const r = el.getBoundingClientRect();
    const hide =
      drawing()?.hidden === i + 1 ||
      !pin.point ||
      cut[pin.side] < pin.point.z ||
      (!phone.matches &&
        !pro() &&
        (row
          ? r.left < rail.left || r.right > rail.right
          : r.top < rail.top || r.bottom > rail.bottom));
    point.style.display = hide ? "none" : "";
    path.style.display =
      !hide && (!phone.matches || camerasShown) && el.matches(":hover,:focus-visible")
        ? ""
        : "none";
    if (hide) return;
    const p = pin.point.clone().applyMatrix4(room.matrixWorld).project(camera);
    const x = ((1 + p.x) * width) / 2,
      y = ((1 - p.y) * height) / 2;
    point.setAttribute("cx", x);
    point.setAttribute("cy", y);
    // Travel round the outside of the projected footprint.
    const top = cy - radius * 0.37,
      side = cx + Math.sign(x - cx) * radius * 0.52;
    const tx = row ? r.left + r.width / 2 : r.left,
      ty = row ? r.top : r.top + r.height / 2;
    const route =
      row && height > width
        ? `L${side} ${y} V${ty - 14} L${tx} ${ty}`
        : `V${top} H${cx + radius * 0.53} L${tx} ${ty}`;
    path.setAttribute("d", `M${x} ${y} ${route}`);
  });
}
function drawPlace() {
  document.body.classList.toggle("photo", !!room.userData.photo);
  if (room.userData.photo) {
    renderRoom(room, natural, stage());
    return;
  }
  resetPose(room);
  paintTiles();
  const dest = activeCam >= 0 ? 1 : 0;
  flight += clamp(dest - flight, -delta / 360, delta / 360);
  if (motion.matches || expert || Math.abs(dest - flight) < 0.001) flight = dest;
  if (flight !== dest) invalidate();
  if (!flight) {
    alignScan();
    drawExpert();
    leaders();
    return;
  }
  camera = perspective;
  const t = flight * flight * (3 - 2 * flight);
  const framing = room.userData.framing;
  pose(orbit, stage(), framing);
  const c = placed(room)[flightCam];
  const aim = (framing?.center ?? focus).clone().lerp(new T.Vector3(...c.target), t);
  camera.position.lerp(new T.Vector3(...c.eye), t);
  camera.lookAt(aim);
  camera.clearViewOffset();
  camera.setViewOffset(
    width,
    height,
    (width / 2 - stage().x - (framing?.offset?.x ?? 0) * stage().w) * (1 - t),
    (height / 2 - stage().y - (framing?.offset?.y ?? 0) * stage().h) * (1 - t),
    width,
    height,
  );
  camera.fov = T.MathUtils.lerp(
    34,
    clamp(((c.lens ?? 61) * 1.23) / Math.sqrt(width / height), 30, 115),
    t,
  );
  camera.zoom = T.MathUtils.lerp((orbit.zoom * (framing?.zoom ?? 1) * stage().h) / height, 1, t);
  camera.updateProjectionMatrix();
  room.material.uniforms.cut.value.set(4, 4);
  renderInterior();
  if (flight === 1) $(".enlarged")?.classList.add("ready");
}
function moved() {
  if (!changed) {
    changed = true;
    $(".centre")?.removeAttribute("hidden");
  }
}
function openCamera(i) {
  if (i < 0 && location.hash === "#camera") setHash("place");

  const previous = activeCam;
  if (i >= 0) flightCam = i;
  activeCam = i;
  document.body.classList.toggle("viewing", i >= 0);
  $(".enlarged")?.remove();
  if (i >= 0) {
    main.insertAdjacentHTML(
      "beforeend",
      `<button class="enlarged" data-act="exit-camera" aria-label="Close" aria-describedby="camera-caption"><span id="camera-caption">${tileDate()}${feeds[i].name}</span>${icon("close")}</button>`,
    );
    $(".enlarged").focus({ preventScroll: true });
  } else if (previous >= 0) {
    if (phone.matches && !pro()) openTiles();
    (pro() ? $("[data-act=enlarge]") : document.querySelectorAll(".feed")[previous])?.focus({
      preventScroll: true,
    });
  }
  invalidate();
}
paths.door = "M4 21h16M7 21V3h11v18M14 12h.5";
paths.motion = "M12 9a3 3 0 1 0 0-6 3 3 0 1 0 0 6zm-6 12v-3a6 6 0 0 1 12 0v3";
function phoneActions() {
  return (
    button("cameras", "Cameras", "cameras", "mobile") +
    button("scan", "Scan", "scan", "primary shutter mobile")
  );
}
function timeline() {
  return `<section class="dock${isLive() ? "" : " archived"}">
 <div class="transport"><button data-act="play" aria-label="Play"></button></div>
 <div class="history">
 <div class="mobile-cue"></div><div class="strip"><div class="labels"></div>
 <div class="rail"><canvas class="track" role="slider" tabindex="0" aria-label="Time line" aria-valuemin="${start}" aria-valuemax="${endTime()}"></canvas>
 <button class="clock" data-act="reveal" disabled></button><canvas class="overview" tabindex="0" role="slider" aria-label="Visible range" hidden></canvas></div></div>
 <div class="tools">${button("rows", "Rows")}${button("zoom-time", "Fit")}${button("alerts", "Tell me when…")}</div>
 <div class="peek" hidden><canvas width="320" height="192"></canvas><div></div></div>
 </div>
 <nav>${button("live", (isLive() ? dot : "") + endLabel(), "", "go-live")}${phoneActions()}${button("simulate", "Simulate", "box")}</nav>
 <button class="grip" aria-label="Close time line" data-act="dismiss"></button>
 <button class="time-more" data-act="time-more" aria-label="More time controls">${icon("more")}</button></section>`;
}

const scales = [
  1,
  2,
  5,
  10,
  15,
  30,
  60,
  120,
  300,
  600,
  900,
  1800,
  hour,
  2 * hour,
  3 * hour,
  6 * hour,
  12 * hour,
  day,
  2 * day,
  7 * day,
  14 * day,
  30 * day,
  60 * day,
  90 * day,
  180 * day,
];
function pixels(c) {
  const w = c.clientWidth,
    h = c.clientHeight,
    d = Math.min(devicePixelRatio, 2);
  if (c.width !== w * d || c.height !== h * d) {
    c.width = w * d;
    c.height = h * d;
  }
  const ctx = c.getContext("2d");
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return [ctx, w, h];
}
function ink(ctx, x, y, w, h, color) {
  ctx.fillStyle = color;
  ctx.fillRect(Math.round(x), Math.round(y), w, h);
}
function ruler(ctx, w, h, exclude, markers = []) {
  const unit = span / w;
  const major = scales.find((s) => s / unit > (s < 60 ? 62 : phone.matches ? 36 : 55)) ?? 180 * day;
  const minor =
    major >= day
      ? major === day
        ? day / 4
        : major >= 30 * day
          ? day * 7
          : day
      : major / (major % 5 === 0 && major < 60 ? 5 : 6);
  ctx.font = phone.matches ? '500 11px "Instrument Sans"' : '500 12px "Instrument Sans"';
  const top = expanded ? 29 : 19;
  let end = -1;
  function tick(t, next) {
    const a = (t - first) / unit;
    if (a >= 0) {
      const label =
        major >= day || t % day === 0 ? dateAt(t) : clockAt(t).slice(0, major < 60 ? 8 : 5);
      const len = Math.min(ctx.measureText(label).width, major / unit - 5);
      const x = Math.max(0, Math.min(a - len / 2, w - len));
      const fits = a >= len / 2 || x + len + 3 < (next - first) / unit - len / 2;
      if (
        !markers.some((m) => x + len + 5 > m.left && x < m.right + 5) &&
        fits &&
        x >= end &&
        (x + len < exclude[0] - 3 || x > exclude[1] + 3)
      ) {
        ctx.fillStyle = "#bbc1be";
        ctx.fillText(label, x, expanded ? 14 : 11, len);
        end = x + len + 3;
      }
      ink(ctx, a, top - 6, 1, 6, "#858d8b");
      if (expanded) ink(ctx, a, top, 1, h - top, "#ffffff0e");
    }
    const count = Math.round((next - t) / minor);
    for (let j = 1; j < count; j++)
      ink(
        ctx,
        (t + ((next - t) * j) / count - first) / unit,
        top - (j * 2 === count ? 4 : 2),
        1,
        j * 2 === count ? 4 : 2,
        "#68716f",
      );
  }
  if (major >= 30 * day) {
    const stride = major / (30 * day);
    for (let m = 0; m < 12; m += stride)
      tick(Date.UTC(2026, m, 1) / 1000, Date.UTC(2026, m + stride, 1) / 1000);
  } else
    for (let t = Math.floor(first / major) * major; t <= first + span; t += major)
      tick(t, t + major);
}
const laneColors = ["#91a7b9", "#bdab92", "#a6b6ae", "#a4a0b0"];
// Each visible event belongs to one half-open interval. The final bin also owns the endpoint.
function histogram(list, w) {
  const counts = new Uint16Array(Math.max(1, Math.floor(w / 3)));
  for (const m of list) {
    if (m.kind === 3 || m.t < first || m.t > first + span) continue;
    counts[Math.min(counts.length - 1, Math.floor(((m.t - first) * counts.length) / span))]++;
  }
  return counts;
}
function activity(ctx, list, w, base, h) {
  const counts = histogram(list, w),
    peak = Math.max(2, ...counts);
  const selected =
    cursor() === first + span
      ? counts.length - 1
      : Math.floor(((cursor() - first) * counts.length) / span);
  counts.forEach((n, i) => {
    if (!n) return;
    // At Fit, one event may occupy less than a pixel. Let the canvas
    // cover a fraction of that pixel instead of rounding the bar away.
    const height = (n * h) / peak;
    const size = peak > h ? height : Math.round(height);
    ctx.fillStyle = i === selected ? "#f5f4f0" : "#9bb0b0";
    ctx.fillRect(Math.round((i * w) / counts.length), Math.round(base) - size, 2, size);
  });
}
function lanes() {
  return [...(feeds.length ? ["Activity"] : []), ...rows().filter(visible)];
}
function rowHeight() {
  if (!phone.matches) return 24;
  return height < 500 ? 17 : height < 680 ? 19 : 24;
}
function drawEvents(ctx, list, project, y, h) {
  // Group by screen distance within a lane. A crowd is a single translucent
  // span, so closely spaced events cannot accumulate to white.
  for (const name of new Set(list.map((m) => m.row))) {
    const groups = [];
    for (const m of list) {
      if (m.kind === 3 || m.row !== name) continue;
      const x = project(m.t);
      if (x < 0 || x > ctx.canvas.clientWidth) continue;
      const previous = groups.at(-1);
      if (previous && x - previous.end < 6) {
        previous.end = x;
        previous.count++;
      } else groups.push({ x, end: x, count: 1, m });
    }
    const Y = y(name);
    const tone = { People: "#b4c4be", Changes: "#baabb5", Alerts: "#beb89d" }[name] ?? "#bdab92";
    groups.forEach(({ x, end, count, m }, i) => {
      const selected = m.t === cursor();
      const room =
        x - (groups[i - 1]?.end ?? -Infinity) > 14 && (groups[i + 1]?.x ?? Infinity) - x > 14;
      if (count > 1) {
        ctx.globalAlpha = Math.min(0.82, 0.35 + Math.log2(count) * 0.12);
        ink(ctx, x - 1, Y - h / 2, Math.max(4, end - x + 3), h, tone);
        ctx.globalAlpha = 1;
      } else if (expanded && span < 7 * day && room) {
        glyph(ctx, Math.round(x) + 0.5, Math.round(Y) + 0.5, m.kind);
      } else
        ink(
          ctx,
          x,
          Y - h / 2,
          Math.max(3, Math.min(16, ((m.duration ?? 0) * ctx.canvas.clientWidth) / span)),
          h,
          selected ? "#fff" : tone,
        );
    });
  }
}

function glyph(ctx, x, y, k) {
  ctx.beginPath();
  if (k === 0) {
    ctx.rect(x - 3, y - 5, 6, 10);
    ctx.moveTo(x + 1, y);
    ctx.lineTo(x + 2, y);
  }
  if (k === 1) {
    ctx.arc(x, y - 3, 2, 0, Math.PI * 2);
    ctx.moveTo(x - 4, y + 5);
    ctx.quadraticCurveTo(x, y - 5, x + 4, y + 5);
  }
  if (k === 2) {
    ctx.moveTo(x - 5, y);
    ctx.lineTo(x + 5, y);
    ctx.moveTo(x + 1, y - 4);
    ctx.lineTo(x + 5, y);
    ctx.lineTo(x + 1, y + 4);
  }
  if (k === 4) {
    ctx.moveTo(x, y - 5);
    ctx.lineTo(x + 4, y);
    ctx.lineTo(x, y + 5);
    ctx.lineTo(x - 4, y);
    ctx.closePath();
  }
  if (k === 5) {
    ctx.moveTo(x, y - 5);
    ctx.lineTo(x, y + 2);
    ctx.moveTo(x, y + 4);
    ctx.lineTo(x, y + 5);
  }
  ctx.strokeStyle = "#e2e6e4";
  ctx.stroke();
}
function compareTimes() {
  const dates = scanDates();
  return [options.left, options.right].map(
    (i) => scanTimes().find((m) => dateAt(m.t) === dates[i]).t,
  );
}
function compareMarkers(ctx, w, project) {
  ctx.font = '600 13px "Instrument Sans"';
  return compareTimes().map((t) => {
    const x = project(t),
      text = dateAt(t),
      len = ctx.measureText(text).width;
    const left = x + len + 8 > w ? x - len - 6 : x + 6;
    return { x, text, left, right: left + len };
  });
}
function renderAxis() {
  const c = $(".track");
  if (!c?.clientWidth) return;
  const names = lanes(),
    labels = $(".labels"),
    labelHeight = rowHeight();
  const labelKey = names.join("|") + labelHeight + expanded + phone.matches;
  if (labels.dataset.key !== labelKey) {
    labels.dataset.key = labelKey;
    labels.innerHTML = names
      .map((name) => `<div style="height:${labelHeight}px">${escapeText(name)}</div>`)
      .join("");
    c.style.height = expanded ? 32 + names.length * labelHeight + "px" : "";
    invalidate();
  }
  const [ctx, w, h] = pixels(c);
  const list = marks(),
    project = (t) => ((t - first) * w) / span;
  const markers = comparing() ? compareMarkers(ctx, w, project) : [];
  const off = cursor() < first ? -1 : cursor() > first + span ? 1 : 0;
  const px = clamp(Math.round(project(cursor())), 0, w - 1);
  const event = list.find((m) => m.t === cursor());
  selectedEvent = event;
  const stamp = $(".clock"),
    live = !past() && isLive();
  const label =
    event && !off
      ? (event.kind === 5 ? alertText : kinds[event.kind]) +
        (event.cam >= 0 ? " · " + feeds[event.cam].name : "")
      : "";
  const cue = $(".mobile-cue");
  cue.textContent = label;
  stamp.textContent =
    (off < 0 ? "←  " : "") +
    dateAt(cursor()) +
    "\u2002" +
    clockAt(cursor()) +
    (off > 0 ? "  →" : "");
  stamp.disabled = !off;
  stamp.setAttribute("aria-label", (off ? "Return to " : "") + stamp.textContent);
  const len = stamp.offsetWidth;
  const left = off
    ? off < 0
      ? 0
      : w - len
    : px + len + 6 < w
      ? px + 6
      : Math.max(0, px - len - 6);
  const bare = phone.matches && !expanded;
  stamp.style.left = phone.matches ? "" : left + "px";
  stamp.dataset.edge = off;
  if (bare) {
    ctx.font = '500 12px "Instrument Sans"';
    ctx.fillStyle = "#b7bfbc";
    const label = (t) => (span < day ? clockAt(t).slice(0, span < 90 ? 8 : 5) : dateAt(t));
    ctx.fillText((span < day ? dateAt(first) + "  " : "") + label(first), 0, 12);
    const last = label(first + span);
    ctx.fillText(last, w - ctx.measureText(last).width - 11, 12);
    ink(ctx, 0, h - 5, w, 1, "#ffffff29");
    if (!feeds.length) {
      const step = scales.find((s) => (s * w) / span >= 32) ?? day;
      for (let t = Math.ceil(first / step) * step; t < first + span; t += step)
        ink(ctx, project(t), h - 11, 1, 6, "#828987");
    }
  } else
    ruler(
      ctx,
      w,
      h,
      phone.matches || comparing()
        ? [-10, -10]
        : off
          ? [left, left + len]
          : [Math.min(px, left), Math.max(px, left + len)],
      markers,
    );
  const y = (name) => 29 + (names.indexOf(name) + 0.5) * labelHeight;
  if (expanded)
    for (let i = 0; i <= names.length; i++) ink(ctx, 0, 29 + labelHeight * i, w, 1, "#ffffff0f");
  if (feeds.length)
    activity(
      ctx,
      list,
      w,
      expanded ? y("Activity") + labelHeight / 2 - 2 : h - (bare ? 5 : 3),
      expanded ? labelHeight - 4 : bare ? 22 : 24,
    );
  if (expanded)
    feeds.forEach((f, i) => {
      if (!names.includes(f.name)) return;
      for (const [a, b] of recordings[i]) {
        if (a >= first + span) break;
        if (b <= first) continue;
        const l = Math.max(0, Math.floor(project(a))),
          r = Math.min(w, Math.ceil(project(b)));
        ink(ctx, l, y(f.name) - 1, r - l, 2, laneColors[i]);
      }
    });
  for (const m of list) {
    if (m.kind !== 3) continue;
    const x = project(m.t),
      end = project(m.t + m.length);
    if (x > w || end < 0) continue;
    // A completed scan ends at the non-live limit. Keep its end fixed
    // and give even a sub-pixel span a legible footprint beside the needle.
    const terminal = !isLive() && m.t + m.length === endTime();
    const length = Math.max(terminal ? 11 : 2, Math.ceil(end - x));
    const left = terminal ? end - length : x;
    const size = expanded ? 10 : 7;
    const at = expanded ? y("Scans") : bare ? 20 : 24;
    ink(ctx, clamp(left, -length, w - 2), at - size / 2, length, size, "#edece9");
    if (length > 3) ink(ctx, left + 1, at - size / 2 + 1, length - 2, size - 2, "#777d79");
  }
  if (expanded) drawEvents(ctx, list, project, y, 9);
  if (selectionRange) {
    const [a, b] = selectionRange;
    ink(ctx, Math.min(a, b) * w, 0, Math.abs(b - a) * w, h, "#ffffff24");
  }
  if (markers.length) {
    ctx.font = '600 13px "Instrument Sans"';
    for (const m of markers) {
      ink(ctx, m.x, 0, 1, h, "#efefea");
      ink(ctx, m.x - 3, 0, 7, 2, "#efefea");
      ctx.fillText(m.text, m.left, expanded ? 14 : 12);
    }
  } else if (!off) {
    const color = live ? "#3fd0c9" : "#f5f4f0";
    const head = bare ? (px < 85 || (px > w - 60 && px < w - 9) ? 16 : 5) : phone.matches ? 17 : 0;
    ink(ctx, px, head, 1, h - head - (bare ? 2 : 0), color);
    ink(ctx, clamp(px - 3, 0, w - 7), head, 7, 2, color);
  }
  const bar = $(".overview");
  bar.hidden = !expanded || span >= total();
  if (bar.hidden) return;
  const [mini, W, H] = pixels(bar);
  const mid = H / 2 - 2;
  const X = (t) => (W * (t - start)) / total();
  const windowWidth = Math.max(3, (W * span) / total()),
    windowLeft = Math.min(W - windowWidth, X(first));
  ink(mini, 0, mid, W, 4, "#383e3d");
  for (const m of list) ink(mini, X(m.t), mid, 1, 4, "#636c69");
  ink(mini, windowLeft, mid, windowWidth, 4, "#c5ccc9");

  bar.setAttribute("aria-valuenow", Math.round((X(first) * 100) / W));
  bar.setAttribute(
    "aria-valuetext",
    dateAt(first) +
      " " +
      clockAt(first) +
      " – " +
      dateAt(first + span) +
      " " +
      clockAt(first + span),
  );
}
function preview() {
  const frame = $(".peek");
  if (!frame) return;
  frame.hidden = !peek;
  if (!peek) return;
  const cam = selectedEvent?.cam >= 0 ? selectedEvent.cam : peek.cam;
  const target = frame.querySelector("canvas");
  const source = document.querySelectorAll(".feed canvas")[cam];
  target.hidden = false;
  if (!source) invalidate();
  if (source) target.getContext("2d").drawImage(source, 0, 0, target.width, target.height);
  frame.lastElementChild.textContent =
    (selectedEvent && !expanded
      ? (selectedEvent.kind === 5 ? alertText : kinds[selectedEvent.kind]) + " · "
      : "") +
    (source ? feeds[cam].name : "Scan") +
    "\u2002" +
    dateAt(cursor()) +
    "\u2002" +
    clockAt(cursor());
  frame.style.left = clamp(peek.x - frame.offsetWidth / 2, 8, width - frame.offsetWidth - 8) + "px";
}

// Fade the outgoing buttons in their original positions without keeping
// a copy of the controls or letting them participate in the new grid.
function fadeActions() {
  if (motion.matches || !phone.matches || past()) return;
  for (const b of document.querySelectorAll(".dock nav button:not(.go-live)")) {
    const { x, y, width, height } = b.getBoundingClientRect();
    if (!width) continue;
    const frame = {
      position: "fixed",
      display: "inline-flex",
      pointerEvents: "none",
      left: x + "px",
      top: y + "px",
      width: width + "px",
      height: height + "px",
    };
    b.animate(
      [
        { ...frame, opacity: 1 },
        { ...frame, opacity: 0 },
      ],
      120,
    );
  }
}
function updateTime() {
  const t = $(".track");
  if (!t) return;
  const key = past() ? datedKey() : current.model;
  wanted = key;
  // Commit the handle, text, model and pictures together even on a cold cache.
  if (!models.has(key)) {
    getModel(key).then((model) => {
      if (wanted !== key || gallery || capturing) return;
      room = model;
      if (t.isConnected) updateTime();
      invalidate();
    });
    return;
  }
  const swap =
    room !== models.get(key) || ($(".feed canvas")?.dataset.key !== key && feeds.length > 0);
  room = models.get(key);
  const date = dateAt(cursor()),
    stamp = clockAt(cursor());
  document.body.classList.toggle("past", past());
  if (phone.matches && expanded) {
    if (expert) {
      expert = false;
      panel();
    }
    camerasShown = false;
    document.body.classList.remove("cameras");
  }
  if (expanded && options.full) setSheet(false);
  const layoutChanged = $(".dock").classList.contains("open") !== expanded;
  if (layoutChanged && expanded) fadeActions();
  $(".dock").classList.toggle("open", expanded);
  if (!isLive()) $(".go-live").setAttribute("aria-label", "Last scan, " + endLabel());
  $(".go-live").setAttribute("aria-pressed", !past() && !simulation && !comparing());
  $("[data-act=simulate]").setAttribute("aria-pressed", simulation);
  t.setAttribute("aria-valuenow", cursor());
  t.setAttribute("aria-valuetext", date + " " + stamp);
  document.querySelectorAll(".feed span").forEach((el, i) => {
    const label = tileDate() + feeds[i].name;
    if (el.innerHTML !== label) el.innerHTML = label;
  });
  $(".transport button").setAttribute("aria-pressed", playing);
  $("[data-act=play]").setAttribute("aria-label", playing ? "Pause" : "Play");
  renderAxis();
  document.body.style.setProperty("--edge", $(".dock").offsetHeight + "px");
  preview();
  syncTime();
  if (pro() && section === "Events") followEvent();
  if (
    pro() &&
    ["Scan", "Export", "Camera"].includes(section) &&
    !peek &&
    $(".expert")?.dataset.date !== String(cursor())
  )
    panel();
  if (swap || layoutChanged) invalidate();
}
function zoomAt(factor, x) {
  expanded = true;
  const s = clamp(span * factor, 6, total());
  range(s, first + (span - s) * x);
  updateTime();
}
function resetRange() {
  pause();
  peek = null;
  camFilter = kindFilter = -1;
  const s = 7 * day;
  range(s, endTime() - s);
}
function openTiles() {
  pause();
  expanded = false;
  peek = null;
  if (expert) toggleExpert(false, false);
  camerasShown = true;
  document.body.classList.add("cameras");
  updateTime();
  invalidate();
  focusForKeys(".feeds button");
}
function dismiss() {
  const wasCamera = camerasShown;
  camerasShown = false;
  document.body.classList.remove("cameras");
  pause();
  peek = null;
  expanded = false;
  revealTime(cursor());
  updateTime();
  invalidate();
  focusForKeys(wasCamera ? '[data-act="cameras"]' : ".track");
}
function wireTime() {
  const track = $(".track"),
    bar = $(".overview");

  for (const grip of document.querySelectorAll(".grip,.camera-grip")) {
    let origin;
    grip.onpointerdown = (e) => {
      origin = e.y;
      grip.setPointerCapture(e.pointerId);
    };
    grip.onpointerup = (e) => {
      if (Math.abs(e.y - origin) < 6) return;
      if (e.y > origin) dismiss();
      else if (!phone.matches) {
        expanded = true;
        updateTime();
      }
    };
  }
  // Expansion moves the lower controls under the finger. Consume the synthetic
  // click so lifting a finger cannot activate a newly exposed button.
  let lastTap = -Infinity;
  $(".tools").addEventListener(
    "touchend",
    (e) => {
      const b = e.target.closest("button");
      if (!b || !e.cancelable) return;
      const touch = e.changedTouches[0];
      if (!b.contains(document.elementFromPoint(touch.clientX, touch.clientY))) return;
      e.preventDefault();
      b.click();
    },
    { passive: false },
  );
  track.addEventListener("touchend", (e) => e.cancelable && e.preventDefault(), { passive: false });
  const hands = new Map();
  let drag, hover;
  const local = (e) =>
    clamp((e.clientX - track.getBoundingClientRect().left) / track.clientWidth, 0, 1);
  function clearHover(commit = false) {
    peek = null;
    if (hover != null && !commit) scrub = hover;
    hover = null;
    updateTime();
  }
  function sample(e, fraction = local(e)) {
    const x = fraction,
      t = first + span * x,
      unit = span / track.clientWidth;
    const y = e.clientY - track.getBoundingClientRect().top;
    const lane = lanes()[Math.floor((y - 29) / rowHeight())];
    peek = {
      x: e.clientX,
      cam: Math.max(
        0,
        feeds.findIndex((f) => f.name === lane),
      ),
    };
    let best = (e.pointerType === "touch" ? 9 : 5) * unit,
      at = t;
    if (!e.altKey)
      for (const m of [...marks(), { t: endTime() }]) {
        const d = Math.abs(m.t - t);
        if (d < best && m.t >= first && m.t <= first + span) {
          best = d;
          at = m.t;
        }
      }
    seek(at, false);
  }
  track.onpointerdown = (e) => {
    if (comparing()) {
      const t = first + span * local(e);
      seek(t);
      return;
    }
    pause();
    track.setPointerCapture(e.pointerId);
    hands.set(e.pointerId, e.clientX);
    const opened = expanded;
    const fraction = local(e),
      rowY = e.y - track.getBoundingClientRect().top;
    const select =
      opened && feeds.length && (e.shiftKey || (rowY >= 29 && rowY < 29 + rowHeight()));
    selectionRange = null;
    const original = hover ?? scrub;
    hover = null;
    expanded = true;
    updateTime();
    if (hands.size === 2) {
      scrub = drag.original;
      const [a, b] = hands.values();
      drag = {
        pinch: Math.max(1, Math.abs(a - b)),
        anchor: first + local({ clientX: (a + b) / 2 }) * span,
        span,
      };
      peek = null;
      updateTime();
      return;
    }
    const near =
      Math.abs((start + original * total() - first) / span - local(e)) * track.clientWidth <
      (e.pointerType === "touch" ? 23 : 12);
    drag = {
      x: e.clientX,
      from: first,
      opened,
      select,
      fraction,
      pan: !select && opened && span < total() && !near && rowY > 29,
      original,
    };
    if (!drag.pan && (opened || !phone.matches)) sample(e, fraction);
  };
  track.onpointermove = (e) => {
    if (!hands.has(e.pointerId)) {
      if (
        !comparing() &&
        (!phone.matches || expanded) &&
        !e.buttons &&
        (hover != null || $(".clock").disabled) &&
        e.pointerType === "mouse" &&
        !playing
      ) {
        hover ??= scrub;
        sample(e);
      }
      return;
    }
    hands.set(e.pointerId, e.clientX);
    if (drag?.pinch && hands.size === 2) {
      const [a, b] = hands.values(),
        s = clamp((drag.span * drag.pinch) / Math.max(1, Math.abs(a - b)), 6, total());
      range(s, drag.anchor - local({ clientX: (a + b) / 2 }) * s);
      updateTime();
    } else if (drag && !drag.pinch) {
      if (drag.select) {
        selectionRange = [drag.fraction, local(e)];
        sample(e);
      } else if (drag.pan) {
        if (Math.abs(drag.x - e.clientX) > 3) drag.moved = true;
        if (drag.moved) {
          peek = null;
          scrub = drag.original;
          range(span, drag.from + ((drag.x - e.clientX) * span) / track.clientWidth);
          updateTime();
        }
      } else sample(e);
    }
  };
  track.onpointerleave = () => {
    if (!hands.size && hover != null) clearHover();
  };
  track.onpointerup = track.onpointercancel = (e) => {
    hands.delete(e.pointerId);
    if (!hands.size) {
      if (selectionRange) {
        const [a, b] = selectionRange;
        if (Math.abs(b - a) * track.clientWidth > 6) {
          range(span * Math.abs(b - a), first + Math.min(a, b) * span);
          seek(first + span / 2);
        }
        selectionRange = null;
      }
      if (drag?.pan && !drag.moved) sample(e);
      if (e.pointerType === "touch" && drag && !drag.pinch && Math.abs(e.clientX - drag.x) < 5) {
        if (e.timeStamp - lastTap < 310) range(total(), start);
        lastTap = drag.opened ? e.timeStamp : -Infinity;
      }
      drag = null;
      clearHover(true);
    }
  };
  $(".history").onwheel = (e) => {
    if (comparing()) return;
    e.preventDefault();
    clearHover();
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      range(span, first + ((e.deltaX || e.deltaY) * span) / track.clientWidth);
      updateTime();
    } else {
      const anchor = first + span * local(e);
      expanded = true;
      updateTime();
      const s = clamp(span * Math.exp(clamp(e.deltaY * 0.003, -2, 2)), 6, total());
      range(s, anchor - local(e) * s);
      updateTime();
    }
  };
  track.ondblclick = () => {
    range(total(), start);
    expanded = true;
    updateTime();
  };
  let anchor;
  function panOverview(e) {
    const t = start + ((e.clientX - bar.getBoundingClientRect().left) * total()) / bar.clientWidth;
    if (e.type === "pointerdown") {
      bar.setPointerCapture(e.pointerId);
      anchor = t >= first && t <= first + span ? t - first : span / 2;
    }
    range(span, t - anchor);
    updateTime();
  }
  bar.onpointerdown = panOverview;
  bar.onpointermove = (e) => {
    if (bar.hasPointerCapture(e.pointerId)) panOverview(e);
  };
  track.onkeydown = bar.onkeydown = (e) => {
    const k = e.key;
    if (
      ![
        "Home",
        "End",
        "ArrowUp",
        "ArrowDown",
        "ArrowLeft",
        "ArrowRight",
        "+",
        "-",
        "Enter",
        " ",
      ].includes(k)
    )
      return;
    e.preventDefault();
    if (comparing()) {
      options.compare = false;
      panel();
    }
    clearHover();
    if (k === " ") {
      if (phone.matches) expanded = true;
      play();
      return;
    }
    pause();
    if (k === "Enter") {
      if (expanded) return dismiss();
      expanded = true;
      updateTime();
      return;
    }
    expanded = true;
    if (["ArrowUp", "ArrowDown", "+", "-"].includes(k)) {
      zoomAt(k === "ArrowUp" || k === "+" ? 0.25 : 4, clamp((cursor() - first) / span, 0, 1));
      return;
    }
    const dir = k === "ArrowRight" ? 1 : -1;
    if (e.target === bar) {
      range(
        span,
        k === "Home" ? start : k === "End" ? endTime() - span : first + span * dir * 0.25,
      );
      updateTime();
    } else if (k === "Home" || k === "End") seek(k === "Home" ? start : endTime());
    else stepTime(dir, e.shiftKey);
  };
  updateTime();
  getModel(current.model);
}
addEventListener("resize", () => {
  if ($(".expert")) panel();
  if (!phone.matches) {
    camerasShown = false;
    document.body.classList.remove("cameras");
  }
  if ($(".track")) updateTime();
});
document.fonts.ready.then(() => {
  if ($(".track")) renderAxis();
});

function place() {
  order = [];
  muted.clear();
  resetRange();
  if (location.hash === "#timeline" || location.hash === "#past") {
    scrub = (july - start) / total();
    if (location.hash === "#past") range(6 * hour, july - 3 * hour);
    else range(7 * day, july - 3 * day);
  }
  feeds = current.feeds ??= isLive() ? defaultFeeds.slice() : [];
  canvas.tabIndex = 0;
  canvas.setAttribute("aria-label", current.name);
  document.body.classList.toggle("cameras", camerasShown && phone.matches);
  main.innerHTML = `<header class="place-head"><div>${backButton()}<div class="identity"><h1>${escapeText(current.name)}</h1>${isLive() ? dot : '<span class="status">' + statusText(current) + "</span>"}</div></div><div>${scanButton()}${button("more", "", "more", "glass round")}</div></header>

${button("centre", "Centre", "centre", "glass centre")}
${cameraTiles()}<button class="camera-grip" aria-label="Close cameras" data-act="dismiss"></button>${timeline()}`;
  $(".centre").hidden = !changed;
  for (const event of ["scroll", "pointerover", "pointerout", "focusin", "focusout"])
    $(".feeds").addEventListener(event, invalidate);
  wireTime();
  panel();
  openCamera(activeCam);
}
function form(title, label, action, value = "") {
  sheet(
    title,
    `<form data-form="${action}"><input required aria-label="${title}" maxlength="48" autofocus/>${button("submit", label, "", "primary")}</form>`,
  );
  $("dialog button[data-act=submit]").type = "submit";
  $("dialog input").value = value;
  $("dialog input").focus();
}
let alertText = "Door after 9",
  notify = true,
  showAlert = true;
function editAlert() {
  form("Tell me when…", "Save", "alert", alertText);
  if (alertText)
    dialog.insertAdjacentHTML(
      "beforeend",
      row("notify", "Notify", "", notify) +
        row("show-alert", "Show", "", showAlert) +
        row("remove-alert", "Remove", "trash", ""),
    );
}
dialog.onsubmit = (e) => {
  e.preventDefault();
  if (e.target.dataset.form === "nudge") options.nudge = $("dialog input").value;
  if (e.target.dataset.form === "alert") {
    alertText = $("dialog input").value;
    updateTime();
    if (section === "Events") panel();
  }
  if (e.target.dataset.form === "rename") {
    current.name = $("dialog input").value.trim() || current.name;
    refreshName();
  }
  if (e.target.dataset.form === "report") toast("Reported");
  if (e.target.dataset.form === "camera") {
    if (!isLive() && !room?.userData.photo) current.status = "Live";
    feeds.push({
      name:
        $("dialog input")
          .value.replace(/[^a-zA-Z0-9 -]/g, "")
          .slice(0, 14) || "Window",
      at: 2 + 0.5 * (feeds.length - 2),
      eye: [0.32, 2 + 0.5 * (feeds.length - 2), 1.8],
      target: [3.8, 3, 0.85],
    });
    place();
  }
  dialog.close();
};
function act(a) {
  if (!a) return;
  control(a);
  if (a === "toggle-keep") {
    current.keep = !current.keep;
    panel();
  }
  if (a === "scan") {
    if (phone.matches) startScan();
    else qrSheet();
  }
  if (a === "again" || a === "use-camera") startScan();
  if (a === "simulate" && !simulation && !document.body.classList.contains("building")) simulate();
  if (a === "undo") undoMove();
  if (a === "save") saveSim();
  if (a === "build-model") buildModel();

  menuAction(a);
  if (a === "record" && room) toggleRecord();
  if (a === "cancel-scan") cancelScan();
  if (a === "choose" && !recording) choosePlace();
  if (a.startsWith("choose-")) {
    current = places[+a.slice(7)] ?? newPlace();
    dialog.close();
    startScan();
  }
  if (a.startsWith("pick-")) enterPlace(+a.slice(5));
  if (a === "dismiss") dismiss();
  if (a === "Back") {
    if (phone.matches && $(".dock") && (camerasShown || expanded)) dismiss();
    else if (phone.matches && pro()) toggleExpert(false, false);
    else if (phone.matches && simulation) exitSimulation();
    else leavePlace();
  }
  if (a.startsWith("options-")) {
    current = places[+a.slice(8)];
    act("more");
  }
  if (a.startsWith("view-")) {
    const i = +a.split("-")[1];
    if (pro()) selectCamera(i);
    else openCamera(i);
  }
  if (a === "exit-camera") openCamera(-1);
  if (a === "Close") dialog.close();
  if (a === "cameras") openTiles();
  if (a.startsWith("phone-")) switchPhone(+a.at(-1));
  if (a === "time-more") sheet("Time", row("rows", "Rows") + row("alerts", "Tell me when…"));
  if (a === "rows") rowMenu();
  if (/^(raise|lower|lane)-/.test(a)) {
    const i = +a.split("-")[1],
      r = rows(),
      name = r[i];
    if (a.startsWith("lane")) {
      if (!visible(name)) muted.delete(name);
      else if (r.filter(visible).length > 1) muted.add(name);
    } else {
      r.splice(i, 1);
      r.splice(i + (a.startsWith("raise") ? -1 : 1), 0, name);
      order = r;
    }
    rowMenu();
    updateTime();
    focusForKeys('[data-act="' + a + '"]');
  }
  if (a === "play") play();
  if (a === "reveal") {
    revealTime(cursor());
    updateTime();
    focusForKeys(".track");
  }
  if (a === "zoom-time") {
    expanded = true;
    range(total(), start);
    updateTime();
  }
  if (a === "live") {
    if (comparing()) {
      options.compare = false;
      panel();
    }
    pause();
    if (simulation) restorePlace();
    scrub = 1;
    expanded = false;
    resetRange();
    updateTime();
    setHash("place");
  }
  if (a === "centre") {
    if (dialog.open) dialog.close();
    focusForKeys("#world");
    changed = false;
    orbit = { ...natural };
    $(".centre").hidden = true;
    invalidate();
  }
  if (a === "alerts") editAlert();
  if (a === "notify" || a === "show-alert" || a === "remove-alert") {
    if (a === "remove-alert") {
      alertText = "";
      dialog.close();
    } else {
      if (a === "notify") notify = !notify;
      else showAlert = !showAlert;
      const el = dialog.querySelector('[data-act="' + a + '"]');
      el.querySelector("i").classList.toggle("on");
      el.setAttribute("aria-checked", el.querySelector("i").classList.contains("on"));
    }
    updateTime();
    if (section === "Events") panel();
  }
  if (a === "add-camera" && room?.userData.photo) startScan();
  else if (a === "add-camera" && pro()) deviceOptions();
  else if (a === "add-camera" || a === "local-camera") form("Camera", "Add", "camera", "Window");
  if (a === "pair-phone" || a === "pair-tapo") pairDevice(a === "pair-phone");
  if (a === "unpair") {
    current.paired = false;
    deviceOptions();
  }
  if (a === "pair-approve") {
    current.paired = true;
    form("Camera", "Add", "camera", "Bridge");
  }
  if (a === "pair-deny") deviceOptions();
  if (a === "copy-local") copySample();
  if (a === "remove-account")
    sheet(
      "Delete account",
      line("Simulated", "h@example.com") + button("delete-sample", "Delete", "", "primary full"),
    );
  if (a === "delete-sample") {
    const sample = places;
    places = [];
    dialog.close();
    showPlaces();
    toast("Deleted", () => {
      places = sample;
      showPlaces();
    });
  }
}
document.addEventListener("click", (e) => {
  const el = e.target.closest("button");
  if (el) act(el.dataset.act);
});
document.addEventListener("pointerdown", (e) => {
  if (!phone.matches && expanded && !e.target.closest(".dock,dialog,aside,.expert,.overlay")) {
    expanded = false;
    updateTime();
  }
});
document.addEventListener("keydown", (e) => {
  if (
    !dialog.open &&
    !gallery &&
    !capturing &&
    $(".track") &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    !e.target.matches("input,select,textarea")
  ) {
    const k = e.key.toUpperCase();
    if (
      e.key === " " &&
      !e.defaultPrevented &&
      !simulation &&
      activeCam < 0 &&
      !(phone.matches && (camerasShown || expert)) &&
      !e.target.closest("button")
    ) {
      e.preventDefault();
      if (phone.matches) expanded = true;
      play();
      return;
    }
    if (k === "E" && activeCam < 0) {
      e.preventDefault();
      toggleExpert(!expert);
      return;
    }
    if (pro()) {
      const name = groupsOfTools().find((n) => hotkey[n] === k);
      if (name) {
        activate(name);
        return;
      }
    }
  }
  if (
    !dialog.open &&
    (e.ctrlKey || e.metaKey) &&
    e.key.toLowerCase() === "z" &&
    !e.target.matches("input,textarea")
  ) {
    if (simulation || pro()) {
      e.preventDefault();
      if (simulation) undoMove();
      else if (section === "Measure") {
        options.points.pop();
        invalidate();
      } else selectedAction("undo-pose");
    }
  }
  if (e.key === "Escape" && !dialog.open) {
    if (phone.matches && activeCam < 0 && (camerasShown || expanded) && $(".dock")) {
      dismiss();
      return;
    }
    if (pro() && options.full) {
      setSheet(false);
      focusForKeys(".sheet-size");
      return;
    }
    if (pro() && options.picking >= 0) {
      options.picking = -1;
      panel();
      focusForKeys('[data-act="fold-Robot"]');
      return;
    }
    if (
      !phone.matches &&
      pro() &&
      section &&
      (!simulation || section !== "Simulate") &&
      !expanded
    ) {
      const last = section;
      activate("");
      focusForKeys('[data-act="fold-' + last + '"]');
      return;
    }
    if (phone.matches && pro() && !simulation) {
      toggleExpert(false, false);
      return;
    }
    if (simulation && selected) cancelDrag();
    else if (simulation) {
      exitSimulation();
      focusForKeys("[data-act=simulate]");
    } else if (capturing) cancelScan();
    else if (activeCam >= 0) openCamera(-1);
    else if (expanded) dismiss();
  }
});

const brand = `<div class="brand"><svg viewBox="0 0 26 26" width="26" height="26" aria-hidden="true"><path d="M13 2 23 7.5v11L13 24 3 18.5v-11z" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round"/><path d="M13 13 23 7.5v11L13 24z" fill="currentColor"/></svg>Teloverse</div>`;
const catalog = [
  current,
  ...[
    "factory",
    "garden",
    "warehouse",
    "farm",
    "store",
    "construction",
    "depot",
    "lumberyard",
    "substation",
    "recovery",
  ].map((id, i) => ({
    id,
    model: id + "-dec",
    name: [
      "Factory",
      "Garden",
      "Warehouse",
      "Farm",
      "Store",
      "Construction site",
      "Depot",
      "Lumberyard",
      "Substation",
      "Recovery centre",
    ][i],
    status: ["Building 60%", "2 days ago", "Live", "3 days ago"][i % 4],
  })),
];
catalog.splice(1, 0, { name: "Office", model: "office-now", id: "office", status: "2 days ago" });
let places = catalog.slice(0, 4),
  gallery = false,
  scrollTop = 0,
  transition;
function card(p, i) {
  return `<article>
<button class="pick" data-act="pick-${i}">
<div class="preview"></div>
<div class="caption"><strong>${escapeText(p.name)}</strong>
<span>${statusText(p)}${isLive(p) ? "Live" : ""}</span></div>
</button>${button("options-" + i, "", "more", "options round glass")}</article>`;
}
function showPlaces() {
  pause();
  resetSimulation();
  clearInterval(buildTimer);
  gallery = true;
  document.body.className = "gallery";
  canvas.setAttribute("aria-label", "Places");
  canvas.tabIndex = -1;
  main.innerHTML = `<header class="gallery-head">${brand}<div>${scanButton()}${button("account", "H", "", "round glass account")}</div></header>
 <section class="collection" aria-label="Places"><div class="grid ${places.length === 1 ? "solo" : ""}">${places.map(card).join("")}</div></section>`;
  if (!places.length) emptyState();
  else $(".grid").classList.toggle("many", places.length > 4);
  $(".account").setAttribute("aria-label", "Account");
  const collection = $(".collection");
  collection.scrollTop = scrollTop;
  collection.onscroll = invalidate;
  let hold;
  document.querySelectorAll(".pick").forEach((el, i) => {
    const p = places[i];
    p.view = { ...natural, pitch: p.id === "living" ? 0.44 : 0.51 };
    const menu = (e) => {
      e.preventDefault();
      clearTimeout(hold);
      act("options-" + i);
    };
    el.oncontextmenu = menu;
    el.onpointerdown = (e) => {
      if (e.pointerType === "touch") hold = setTimeout(() => menu(e), 520);
    };
    el.onpointerup = el.onpointercancel = () => clearTimeout(hold);
    el.onpointermove = (e) => {
      if (motion.matches || e.pointerType === "touch") return;
      const r = el.getBoundingClientRect();
      p.view.yaw = natural.yaw + ((e.x - r.left) / r.width - 0.5) * 0.76;
      invalidate();
    };
    el.onpointerleave = () => {
      p.view.yaw = natural.yaw;
      invalidate();
    };
  });
  invalidate();
}
function bounds(el) {
  const r = el.getBoundingClientRect();
  const lead = el.closest("article").matches(":first-child");
  const s = Math.min(r.width * (lead ? 0.99 : 0.96), r.height * 1.23);
  // Hold the base against the caption, including in unequal grid columns.
  return { w: s, h: s, x: r.left + r.width * 0.51, y: r.bottom - s * 0.435 };
}
function drawGallery() {
  let ready = true;
  document.querySelectorAll(".preview").forEach((el, i) => {
    const box = bounds(el);
    if (box.y - box.h / 2 > height || box.y + box.h / 2 < 0) return;
    const p = places[i],
      m = models.get(p.model);
    if (!m) {
      getModel(p.model);
      ready = false;
      return;
    }
    renderRoom(m, p.view, box);
  });
  if (ready) document.body.dataset.ready = "true";
}
function tween(a, b, t) {
  return Object.fromEntries(Object.keys(a).map((k) => [k, T.MathUtils.lerp(a[k], b[k], t)]));
}
function drawTransition(time) {
  const { from, to, start, mesh } = transition;
  const t = motion.matches ? 1 : clamp((time - start) / 360, 0, 1);
  const ease = t * t * (3 - 2 * t);
  renderRoom(mesh, tween(from.view, to.view, ease), tween(from.box, to.box, ease));
  if (t === 1) transition = null;
  invalidate();
}
function cardPose(i) {
  const el = document.querySelectorAll(".preview")[i];
  return { view: { ...places[i].view }, box: bounds(el) };
}
function setHash(name) {
  if (name === "place" && current.id !== "living" && catalog.includes(current)) name = current.id;
  history.replaceState(null, "", "#" + name);
}
async function enterPlace(i) {
  if (dialog.open || !gallery) return;
  const p = places[i];
  const mesh = await getModel(p.model);
  if (!gallery) return;
  current = p;
  expert = localStorage.getItem("expert") === "on";
  options = prefs();
  section = "View";
  camerasShown = false;
  scrollTop = $(".collection").scrollTop;
  const from = cardPose(i);
  gallery = false;
  changed = false;
  orbit = { ...natural };
  room = mesh;
  scrub = 1;
  expanded = false;
  flight = 0;
  activeCam = -1;
  document.body.className = "";
  canvas.tabIndex = 0;
  canvas.setAttribute("aria-label", p.name);
  setHash("place");
  place();
  focusForKeys("[data-act=Back]");
  transition = { from, to: { box: stage(), view: orbit }, start: performance.now(), mesh };
  invalidate();
}
function leavePlace() {
  clearInterval(buildTimer);
  const from = { box: stage(), view: orbit },
    i = places.indexOf(current);
  setHash("places");
  showPlaces();
  focusForKeys('[data-act="pick-' + i + '"]');
  if (i >= 0 && room) transition = { from, to: cardPose(i), mesh: room, start: performance.now() };
}
function route() {
  resetSimulation();
  if (capturing) origin = null;
  orbit = { ...natural };
  changed = false;
  flight = 0;
  camerasShown = false;
  capturing = false;
  recording = 0;
  clearInterval(buildTimer);
  pause();
  peek = null;
  const name = location.hash.slice(1) || "places";
  expert =
    ["expert", "expert-simulate", "compare", "measure"].includes(name) ||
    localStorage.getItem("expert") === "on";
  options = prefs();
  section = name === "measure" ? "Measure" : name === "compare" ? "Time" : "View";
  options.compare = name === "compare";
  dialog.close();
  transition = null;
  document.body.className = "";
  if (["places", "one", "two", "twelve", "empty"].includes(name)) {
    places = catalog.slice(0, { one: 1, two: 2, twelve: 12, empty: 0 }[name] ?? 4);
    scrollTop = 0;
    showPlaces();
    return;
  }
  gallery = false;
  current = catalog.find((p) => name === "place-" + p.model || name === p.id) || catalog[0];
  if (!places.includes(current)) places.push(current);
  canvas.tabIndex = 0;
  scrub = name === "past" ? 0.44 : 1;
  expanded = ["past", "timeline"].includes(name);
  activeCam = name === "camera" ? 1 : -1;
  if (name === "scan") {
    startScan();
    return;
  }
  if (name === "building") {
    startBuild();
    return;
  }
  place();
  if (name === "simulate" || name === "expert-simulate") simulate();
  if (name === "menu") placeMenu();
  if (name === "qr") qrSheet();
}

// Scan previews are synthetic. The same angular mask reveals both the room and the miniature.
let capturing = false,
  recording = 0,
  buildTimer,
  pan = 0,
  scanStart,
  origin;
paths.down = "M6 9l6 6 6-6";
function newPlace() {
  return { name: "New place", id: "living", model: "living-now", fresh: true };
}
function choosePlace() {
  sheet(
    "Places",
    places.map((p, i) => button("choose-" + i, escapeText(p.name), "", "row")).join("") +
      button("choose-new", "New place", "plus", "row"),
  );
}
function startScan() {
  resetSimulation();
  if (!capturing) {
    origin = { gallery, current };
    if (gallery) current = places[0] || newPlace();
  }
  clearInterval(buildTimer);
  setHash("scan");
  gallery = false;
  transition = null;
  activeCam = -1;
  flight = 0;
  expanded = false;
  scrub = 1;
  pan = 0;
  canvas.setAttribute("aria-label", "Scan");
  capturing = true;
  room = null;
  recording = 0;
  scanStart = performance.now();
  document.body.className = "capturing";
  dialog.close();
  main.innerHTML = `<header class="scan-head">${button("cancel-scan", "", "close", "round glass")}${button("choose", escapeText(current.name), "down", "glass choice")}<span class="sim-label">Simulated</span></header>
 <div class="mini"><canvas width="360" height="300"></canvas></div>
 <div class="recorder"><time>00:00</time><button class="record" data-act="record"><span>Record</span></button></div>`;
  canvas.tabIndex = 0;
  focusForKeys("[data-act=cancel-scan]");
  refreshModel();
  invalidate();
}
function cancelScan() {
  capturing = false;
  recording = 0;
  current = origin.current;
  document.body.className = "";
  if (origin.gallery) {
    setHash("places");
    showPlaces();
  } else {
    setHash("place");
    place();
  }
  if (keyboard)
    [...document.querySelectorAll("[data-act=scan]")].find((el) => el.offsetWidth)?.focus();
}
function panScan(e) {
  const last = fingers.get(e.pointerId);
  if (!last) return;
  pan = clamp(pan + (e.x - last.x) * 0.003, -0.76, 0.76);
  fingers.set(e.pointerId, e);
  invalidate();
}
function toggleRecord() {
  if (recording) {
    if (current.fresh) {
      current.fresh = false;
      places.unshift(current);
    }
    dissolve();
    startBuild();
    return;
  }
  observed.set(4, 0);
  recording = performance.now();
  document.body.classList.add("recording");
  $(".choice").disabled = true;
  $(".record span").textContent = "Stop";
  invalidate();
}
const observed = new T.Vector2();
function drawScan(time) {
  const elapsed = recording ? Math.max(0, (time - recording) / 1000) : 0;
  const wait = motion.matches ? 0 : (time - scanStart) / 1000;
  const heading = clamp(
    (recording && !motion.matches
      ? Math.min(3.09, 2.28 + elapsed * 0.16)
      : 2.28 + 0.08 * Math.sin(wait * 0.8)) + pan,
    1.45,
    3.12,
  );
  const u = room.material.uniforms;
  u.cut.value.set(4, 4);
  coverage.value.z = -1;
  if (recording) {
    observed.x = Math.min(observed.x, heading);
    observed.y = Math.max(observed.y, heading);
    const radius = Math.min(0.61, 0.07 + elapsed * 0.115, (width / height) * 0.82);
    coverage.value.set(observed.x, observed.y, radius);
    const map = $(".mini canvas");
    const w = Math.min(canvas.width, 360),
      h = (w * 5) / 6;
    renderer.setViewport(0, 0, w / renderer.getPixelRatio(), h / renderer.getPixelRatio());
    u.mini.value = 1;
    pose({ ...natural, zoom: 1.12 }, { w: 1.2, h: 1, x: 0.6, y: 0.45 });
    // Match the miniature's viewport instead of the full canvas.
    camera.clearViewOffset();
    camera.aspect = 1.2;
    camera.updateProjectionMatrix();
    renderer.render(room, camera);
    const ctx = map.getContext("2d");
    ctx.clearRect(0, 0, 360, 300);
    ctx.drawImage(canvas, 0, canvas.height - h, w, h, 0, 0, 360, 300);
    u.mini.value = 0;
    renderer.setViewport(0, 0, width, height);
    renderer.clear();
    $("time").textContent = [Math.floor(elapsed / 60), Math.floor(elapsed % 60)]
      .map((t) => String(t).padStart(2, "0"))
      .join(":");
  }
  interior({
    eye: [4.45, 0.38, 1.42],
    target: [4.45 + Math.cos(heading) * 3, 0.38 + Math.sin(heading) * 3, 0.91],
  });
  camera.aspect = width / height;
  camera.fov = clamp(78 / Math.sqrt(camera.aspect), 52, 82);
  camera.updateProjectionMatrix();
  renderInterior();
  coverage.value.z = 0;
  if (recording || !motion.matches) invalidate();
}
function dissolve() {
  if (motion.matches || !room) return;
  const layer = document.createElement("canvas");
  layer.width = canvas.width;
  layer.height = canvas.height;
  layer.className = "dissolve";
  draw(performance.now());
  layer.getContext("2d").drawImage(canvas, 0, 0);
  $("#app").append(layer);
  layer.addEventListener("animationend", () => layer.remove());
}
function startBuild() {
  if (simulation) resetSimulation();
  pause();
  clearInterval(buildTimer);
  setHash("building");
  capturing = false;
  recording = 0;
  activeCam = -1;
  expanded = false;
  scrub = 1;
  orbit = { ...natural };
  changed = false;
  document.body.className = "building";
  place();
  $(".dock").remove();
  main.insertAdjacentHTML(
    "beforeend",
    `<section class="build glass"><div><span role="status"></span><div class="meter"><i></i></div></div>${button("again", "Scan more", "scan", "primary")}</section>`,
  );
  const start = performance.now();
  function progress() {
    const t = Math.min(1, (performance.now() - start) / 11000);
    const status = t < 0.18 ? "Uploading" : t < 0.38 ? "Aligning" : t < 1 ? "Building" : "Ready";
    $(".build span").textContent = status;
    $(".meter i").style.width = t * 100 + "%";
    if (t === 1) {
      clearInterval(buildTimer);
      buildTimer = setTimeout(finishBuild, 1500);
    }
  }
  progress();
  clearInterval(buildTimer);
  buildTimer = setInterval(progress, 120);
}
function finishBuild() {
  clearInterval(buildTimer);
  document.body.classList.remove("building");
  setHash("place");
  place();
}

// Simulation keeps edits on its own mesh. A tap selects a group, then the floor
// sets its new centre. Dragging uses the same ray and commits one undo entry.
let simulation = false,
  simMesh,
  selected,
  hovered,
  drag,
  simBox,
  simRequest = 0;
let edits = [],
  robot;
function resetSimulation() {
  canvas.removeAttribute("aria-description");
  hovered = null;
  canvas.style.cursor = "";
  if (simMesh) {
    selected = null;
    highlight();
    const attr = simMesh.geometry.attributes.position;
    attr.array.set(simMesh.userData.original);
    attr.needsUpdate = true;
  }
  options.driving = false;
  options.done = false;
  simRequest++;
  simulation = false;
  simMesh = null;
  selected = null;
  drag = null;
  edits = [];
}
function robotModel() {
  const group = new T.Group();
  const contact = new T.Mesh(
    new T.PlaneGeometry(0.84, 0.84),
    new T.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      vertexShader: `varying vec2 st;void main(){st=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
      fragmentShader: `varying vec2 st;void main(){gl_FragColor=vec4(0.,0.,0.,.48*(1.-smoothstep(.23,.46,length(st-.5))));}`,
    }),
  );
  group.add(contact);
  const body = (r, h, z, color, x = 0) => {
    const geo = new T.CylinderGeometry(r, r, h, 40);
    geo.rotateX(Math.PI / 2);
    const part = new T.Mesh(geo, new T.MeshStandardMaterial({ color, roughness: 0.64 }));
    part.position.set(x, 0, z);
    group.add(part);
  };
  body(0.255, 0.044, 0.032, 0x151616);
  body(0.245, 0.112, 0.088, 0xf5f4f0);
  body(0.247, 0.038, 0.088, 0x202222);
  body(0.082, 0.037, 0.16, 0x363837, -0.08);
  body(0.075, 0.012, 0.183, 0xeeeeea, -0.08);
  body(0.025, 0.008, 0.15, 0x161818, 0.12);
  group.add(new T.HemisphereLight(0xffffff, 0x85817b, 1.95));
  const light = new T.DirectionalLight(0xfff9f1, 2.2);
  light.position.set(-2, -1, 4);
  group.add(light);
  return group;
}
// The two atlases use different UVs. Draw the original rug triangles
// directly from the scan, sharing its texture and vertex buffers.
function scannedRug(scan) {
  const part = scan.userData.parts.find((p) => p.name === "rug");
  const geometry = new T.BufferGeometry();
  geometry.setIndex(scan.geometry.index);
  for (const [name, attr] of Object.entries(scan.geometry.attributes))
    geometry.setAttribute(name, attr);
  geometry.setDrawRange(part.start, part.count);
  return new T.Mesh(geometry, scan.material);
}
async function simulate() {
  const request = ++simRequest;
  simBox = stage();
  const key = ["living", "factory"].includes(current.id)
    ? current.id + "-sim"
    : current.built
      ? current.model
      : null;
  const mesh = key ? await getModel(key) : null;
  if (key === "living-sim") mesh.userData.rug ??= scannedRug(await getModel("living-now"));
  if (request !== simRequest || gallery || capturing) return;
  if (mesh && room) dissolve();
  setHash(expert ? "expert-simulate" : "simulate");
  section = "Simulate";
  options.compare = false;
  scrub = 1;
  expanded = false;
  resetRange();
  simulation = true;
  updateTime();
  document.body.className = "sim";
  document.body.style.setProperty("--edge", $(".dock").offsetHeight + "px");
  $(".place-head").querySelector(".sim-label")?.remove();
  $(".place-head").insertAdjacentHTML("beforeend", '<span class="sim-label">Simulated</span>');
  $(".sim-actions")?.remove();
  const usable = mesh && !mesh.userData.photo;
  main.insertAdjacentHTML(
    "beforeend",
    `<div class="sim-actions glass" ${usable ? "hidden" : ""}>${usable ? button("undo", "Undo", "undo") + button("save", "Save", "", "primary") : button("build-model", "Build model", "", "primary")}</div>`,
  );
  if (!usable) {
    panel();
    focusForKeys("[data-act=build-model]");
    document.body.classList.add("no-model");
    invalidate();
    return;
  }
  simMesh = mesh;
  canvas.setAttribute(
    "aria-description",
    "Space cycles objects. Enter lifts or drops. Arrow keys move the lifted object. Escape cancels.",
  );
  focusForKeys("#world");
  if (!robot) robot = robotModel();
  const attr = mesh.geometry.attributes.position;
  mesh.userData.original ??= attr.array.slice();
  attr.array.set(current.saved ?? mesh.userData.original);
  turns = { ...current.turns };
  panel();
  attr.needsUpdate = true;

  invalidate();
}
function buildModel() {
  if (room?.userData.photo) {
    startScan();
    return;
  }
  current.built = true;
  simulate();
}
function restorePlace() {
  resetSimulation();
  document.body.className = "";
  $(".sim-actions")?.remove();
  $(".sim-label")?.remove();
  section = "View";
  panel();
  setHash("place");
  invalidate();
}
function exitSimulation() {
  restorePlace();
  updateTime();
}
const selection = new T.Mesh(
  new T.RingGeometry(0.94, 1, 80),
  new T.MeshBasicMaterial({ color: 0xf5f4f0, transparent: true, opacity: 0.96 }),
);
function drawSimulation(time) {
  renderRoom(simMesh || room, orbit, phone.matches || pro() || height > width ? stage() : simBox);
  if (!simMesh) return;
  if (simMesh.userData.rug) renderer.render(simMesh.userData.rug, camera);
  if (pro() && options.running) options.run = (options.run + delta * 0.001 * options.speed) % 3600;
  syncNumber("run", options.run);
  const t = pro() ? options.run * 0.57 : motion.matches ? 0 : time * 0.00057;
  robot.position.set(2.78 + 1.22 * Math.sin(t), 0.72 + 0.28 * Math.cos(t), 0.014);
  robot.rotation.z = Math.atan2(-0.28 * Math.sin(t), 1.22 * Math.cos(t));
  if (pro() && simMesh && (options.driving || options.done || section === "Robot")) drive();
  robot.scale.set(
    pro() && options.robot === 1 ? 1.55 : 1,
    1,
    pro() && options.robot === 1 ? 1.7 : 1,
  );
  if (!pro() || options.robot !== 2) renderer.render(robot, camera);
  if (pro()) drawBoxes();
  if (selected) renderer.render(selection, camera);
  if (pro() ? options.running : !motion.matches) invalidate();
}
const ray = new T.Raycaster();
const floor = new T.Plane(new T.Vector3(0, 0, 1), 0);
function floorAt(e) {
  ray.setFromCamera({ x: (e.x / width) * 2 - 1, y: 1 - (e.y / height) * 2 }, camera);
  return ray.ray.intersectPlane(floor, new T.Vector3());
}
const groups = { tabletop: "table", blanket: "sofa" };
function itemAt(includeFloor = false) {
  const cut = simMesh.material.uniforms.cut.value;
  const parts = simMesh.userData.parts;
  for (const hit of ray.intersectObject(simMesh)) {
    const part = parts.find(
      (p) => hit.faceIndex * 3 >= p.start && hit.faceIndex * 3 < p.start + p.count,
    );
    if (!part) continue;
    if (["shell", "pane", "art", "door"].includes(part.name)) {
      if (
        (hit.point.x < 0.31 && hit.point.z > cut.x) ||
        (hit.point.y > 4.42 && hit.point.z > cut.y)
      )
        continue;
      return includeFloor && hit.point.z < 0.03 ? "floor" : null;
    }
    if (["floor", "rug"].includes(part.name)) return includeFloor ? "floor" : null;
    return groups[part.name] || part.name;
  }
  return null;
}
function hoverItem(e) {
  if (!floorAt(e)) return;
  const name = itemAt();
  if (name === hovered?.name || (!name && !hovered)) return;
  hovered = name ? objectGroup(name) : null;
  canvas.style.cursor = hovered ? "pointer" : "";
  highlight();
}
canvas.onpointerleave = () => {
  if (!hovered || !simMesh) return;
  hovered = null;
  canvas.style.cursor = "";
  highlight();
};
function pickItem(e) {
  const at = floorAt(e);
  if (!at) return;
  if (drag?.keyboard) cancelDrag();
  const name = itemAt(true);
  hovered = null;
  if (!name || name === "floor") {
    if (selected && name === "floor") drag = { at: selected.center, start: e, floorTap: true };
    else selected = null;
    highlight();
    return;
  }
  selectGroup(name);
  drag = { at, start: e };
}
function selectGroup(name) {
  selected = objectGroup(name);
  if (pro()) {
    if (keyboard && document.activeElement === canvas) {
      section = "Simulate";
      panel();
    } else activate("Simulate");
  }
  const size = selected.box.getSize(new T.Vector3());
  selection.scale.set(size.x * 0.61 + 0.1, size.y * 0.61 + 0.1, 1);
  selection.position.set(selected.center.x, selected.center.y, 0.025);
  highlight();
}
// Keyboard edits go through the same bounds and undo stack as a drag.
function editByKey(e) {
  if (![" ", "Enter"].includes(e.key) && !(drag?.keyboard && e.key.startsWith("Arrow")))
    return false;
  e.preventDefault();
  if (e.key === " " || (e.key === "Enter" && !drag?.keyboard)) {
    const names = [
      ...new Set(
        simMesh.userData.parts
          .filter(
            (p) => p.count && !["floor", "rug", "shell", "pane", "art", "door"].includes(p.name),
          )
          .map((p) => groups[p.name] || p.name),
      ),
    ];
    if (!names.length) return true;
    const next = names[(names.indexOf(selected?.name) + 1) % names.length];
    cancelDrag();
    hovered = null;
    selectGroup(next);
    drag = { keyboard: true, start: {}, offset: new T.Vector3() };
  } else if (e.key === "Enter") {
    finishDrag();
    selected = null;
    highlight();
  } else {
    const dx = Number(e.key === "ArrowRight") - Number(e.key === "ArrowLeft");
    const dy = Number(e.key === "ArrowUp") - Number(e.key === "ArrowDown");
    const step = new T.Vector3(dx, dy, 0).applyAxisAngle(camera.up, orbit.yaw).multiplyScalar(0.15);
    translateItem(drag.offset.add(step));
  }
  return true;
}
canvas.onfocus = invalidate;
canvas.onblur = () => {
  invalidate();
  if (drag?.keyboard) {
    finishDrag();
    selected = null;
    highlight();
  }
};
function objectGroup(name) {
  const geo = simMesh.geometry;
  const indices = new Set();
  for (const p of simMesh.userData.parts)
    if ((groups[p.name] || p.name) === name) {
      for (let i = p.start; i < p.start + p.count; i++) indices.add(geo.index.array[i]);
    }
  const box = new T.Box3();
  for (const i of indices)
    box.expandByPoint(new T.Vector3().fromBufferAttribute(geo.attributes.position, i));
  return { name, indices, center: box.getCenter(new T.Vector3()), box };
}
function highlight() {
  const geo = simMesh.geometry;
  const weights = geo.attributes.chosen;
  weights.array.fill(0);
  if (hovered) for (const i of hovered.indices) weights.array[i] = 1;
  if (selected) for (const i of selected.indices) weights.array[i] = 2;
  weights.needsUpdate = true;
  invalidate();
}
function cancelDrag() {
  if (drag?.before) {
    const attr = simMesh.geometry.attributes.position;
    attr.array.set(drag.before);
    attr.needsUpdate = true;
  }
  drag = null;
  selected = null;
  highlight();
}
function dragItem(e) {
  if (!drag || drag.start.pointerId !== e.pointerId) return false;
  const distance = Math.hypot(e.x - drag.start.x, e.y - drag.start.y);
  // A second tap drops the object. A swipe on that same floor orbits.
  if (drag.floorTap) {
    if (distance > 5) {
      cancelDrag();
      return false;
    }
    if (e.type !== "pointerup") return true;
  } else if (!drag.before && distance < 4) return true;
  const point = floorAt(e);
  if (point) translateItem(point.sub(drag.at));
  return true;
}
function translateItem(shift) {
  const attr = simMesh.geometry.attributes.position;
  const b = selected.box;
  const dx = clamp(shift.x, -b.min.x, 5 - b.max.x),
    dy = clamp(shift.y, -b.min.y, 4.6 - b.max.y);
  if (!dx && !dy && !drag.before) return;
  drag.before ??= attr.array.slice();
  drag.moved = !!(dx || dy);
  selection.position.set(selected.center.x + dx, selected.center.y + dy, 0.025);
  for (const i of selected.indices)
    attr.setXY(i, drag.before[i * 3] + dx, drag.before[i * 3 + 1] + dy);
  attr.needsUpdate = true;
  invalidate();
}
function finishDrag() {
  if (drag?.moved) {
    edits.push(drag.before);
    if (edits.length > 12) edits.shift();
    $(".sim-actions").hidden = false;
    selected = null;
    highlight();
  }
  drag = null;
  if (pro()) panel();
}
function undoMove() {
  if (!edits.length) return;
  const attr = simMesh.geometry.attributes.position;
  const edit = edits.pop();
  attr.array.set(edit.before ?? edit);
  if (edit.turns) turns = edit.turns;
  simMesh.geometry.computeBoundingSphere();
  attr.needsUpdate = true;
  $(".sim-actions").hidden = !edits.length;
  if (!edits.length) focusForKeys("#world");
  selected = null;
  highlight();
  if (pro()) panel();
}
function saveSim() {
  (current.versions ??= []).push({
    points: current.saved ?? simMesh.userData.original,
    angles: current.turns,
  });
  current.turns = { ...turns };
  current.saved = simMesh.geometry.attributes.position.array.slice();
  selected = null;
  highlight();
  exitSimulation();
  focusForKeys("[data-act=simulate]");
  toast("Saved");
}

// QR version 5-L, byte mode, mask 0. Encode the actual page address locally.
function qrCode(url) {
  const n = 37;
  const grid = Array.from({ length: n }, () => Array(n).fill(null));
  const bytes = new TextEncoder().encode(url);
  if (bytes.length > 106) return "";
  const bits = [];
  function append(x, count) {
    for (let i = count - 1; i >= 0; i--) bits.push((x >> i) & 1);
  }
  append(4, 4);
  append(bytes.length, 8);
  for (const b of bytes) append(b, 8);
  append(0, 4);
  for (let i = 0; bits.length < 864; i++) append(i % 2 ? 17 : 236, 8);
  // Reed-Solomon parity, 26 codewords in a single block.
  function multiply(a, b) {
    let v = 0;
    for (; b; b >>= 1) {
      if (b & 1) v ^= a;
      a = (a << 1) ^ (a & 128 ? 285 : 0);
    }
    return v;
  }
  const divisor = Array(26).fill(0);
  divisor[25] = 1;
  for (let i = 0, root = 1; i < 26; i++, root = multiply(root, 2)) {
    for (let j = 0; j < 26; j++) divisor[j] = multiply(divisor[j], root) ^ (divisor[j + 1] || 0);
  }
  const parity = Array(26).fill(0);
  for (let i = 0; i < bits.length; i += 8) {
    const f = bits.slice(i, i + 8).reduce((a, b) => 2 * a + b, 0) ^ parity.shift();
    parity.push(0);
    for (let j = 0; j < 26; j++) parity[j] ^= multiply(divisor[j], f);
  }
  for (const b of parity) append(b, 8);
  for (let i = 0; i < n; i++) grid[6][i] = grid[i][6] = i % 2 === 0;
  for (const [x, y, r] of [
    [3, 3, 4],
    [33, 3, 4],
    [3, 33, 4],
    [30, 30, 2],
  ]) {
    for (let j = -r; j <= r; j++)
      for (let i = -r; i <= r; i++) {
        const d = Math.max(Math.abs(i), Math.abs(j));
        if (grid[y + j]?.[x + i] !== undefined)
          grid[y + j][x + i] = r === 2 ? d !== 1 : d !== 2 && d !== 4;
      }
  }
  for (let i = 0; i < 15; i++) {
    const bit = (0x77c4 >> i) & 1;
    if (i < 8) grid[8][36 - i] = bit;
    else grid[22 + i][8] = bit;
    if (i < 8) grid[i < 6 ? i : i + 1][8] = bit;
    else grid[8][i === 8 ? 7 : 14 - i] = bit;
  }
  grid[29][8] = 1;
  let k = 0,
    up = true;
  for (let x = 36; x > 0; x -= 2) {
    if (x === 6) x--;
    for (let row = 0; row < n; row++) {
      const y = up ? 36 - row : row;
      for (const col of [x, x - 1])
        if (grid[y][col] === null) grid[y][col] = (bits[k++] || 0) ^ ((col + y) % 2 === 0);
    }
    up = !up;
  }
  const path = grid
    .map((row, y) => row.map((on, x) => (on ? "M" + x + " " + y + "h1v1h-1z" : "")).join(""))
    .join("");
  return `<svg class="qr" role="img" aria-label="Scan" viewBox="-4 -4 45 45" shape-rendering="crispEdges"><path fill="#0e0f0f" d="${path}"/></svg>`;
}
function qrSheet() {
  sheet(
    "Scan",
    qrCode(location.href.split("#")[0] + "#scan") +
      button("use-camera", "Use this camera", "cameras", "primary full"),
  );
}

Object.assign(paths, {
  undo: "M9 5l-6 6 6 6M3 11h10q8 0 8 8",
  improve: "M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z",
  share: "M12 15V2m-5 5 5-5 5 5M6 10H4v11h16V10h-2",
  walls: "M3 20V7l9-4 9 4v13l-9-4zM12 3v13",
  mouse: "M6 9a6 6 0 0 1 12 0v6a6 6 0 0 1-12 0zM12 7v3",
  rename: "M4 16 17 3l4 4L8 20l-5 1 1-5zm10-10 4 4",
  trash: "M4 6h16m-14 0 1 15h10l1-15M9 6V3h6v3m-5 4v7m4-7v7",
  report: "M5 22V4q4-3 8 0t7 0v10q-3 3-7 0t-8 0",
  next: "M9 5l7 7-7 7",
});
let walls = true,
  voice = false,
  area = false,
  toastTimer,
  undoDelete,
  scanIndex;
function toast(text, undo) {
  $(".toast")?.remove();
  clearTimeout(toastTimer);
  undoDelete = undo;
  document.body.insertAdjacentHTML(
    "beforeend",
    `<div role="status" class="toast glass">${escapeText(text)}${undo ? button("restore", "Undo") : ""}</div>`,
  );
  toastTimer = setTimeout(() => $(".toast")?.remove(), 4000);
}
function row(action, label, symbol = "", value) {
  const end =
    typeof value === "boolean"
      ? `<i class="switch ${value ? "on" : ""}"></i>`
      : (value ?? icon("next"));
  return `<button data-act="${action}" class="row" ${typeof value === "boolean" ? 'role="switch" aria-checked="' + value + '"' : ""}>${symbol ? icon(symbol) : ""}${label}<span>${end}</span></button>`;
}
function placeMenu() {
  sheet(
    escapeText(current.name),
    row("expert", "Expert", "", expert) +
      (phone.matches && changed ? row("centre", "Centre", "centre") : "") +
      row("improve", "Improve", "improve") +
      row("share", "Share", "share") +
      "<hr>" +
      row("walls", "Walls", "walls", walls) +
      (phone.matches || matchMedia("(pointer: coarse)").matches
        ? ""
        : row("mouse", "Mouse controls", "mouse")) +
      row("scans", "Scans", "scan") +
      "<hr>" +
      row("rename", "Rename", "rename") +
      row("delete", "Delete", "trash", "") +
      row("report", "Report", "report") +
      "<footer>" +
      button("privacy", "Privacy") +
      button("terms", "Terms") +
      "</footer>",
  );
}
// Service-bound choices are local examples. No pairing secret or command is generated.
function deviceOptions() {
  sheet(
    "Camera",
    row("local-camera", "Camera") +
      row("pair-phone", "Phone") +
      row(current.paired ? "unpair" : "pair-tapo", current.paired ? "Revoke Tapo" : "Pair Tapo"),
  );
}
function pairDevice(phone) {
  const action = phone ? "pair-phone" : "pair-tapo";
  const sample = "Demo " + (options.serial = (options.serial ?? 0) + 1);
  const link = location.href.split("#")[0] + "#scan";
  sheet(
    "Simulated",
    (phone ? qrCode(link) : "") +
      line(escapeText(current.name), '<output id="sample-text">' + sample + "</output>") +
      button("copy-local", "Copy") +
      button(action, "New code") +
      row("pair-approve", "Approve") +
      row("pair-deny", "Deny"),
  );
}
async function copySample() {
  try {
    await navigator.clipboard.writeText($("#sample-text").textContent);
    $("[data-act=copy-local]").textContent = "Copied";
  } catch {
    window.getSelection().selectAllChildren($("#sample-text"));
  }
}
function account() {
  sheet(
    "Account",
    row("email", "Email", "", "h@example.com") +
      row("storage", "Storage", "", "4.2 / 10 GB") +
      row("voice", "Voice", "", voice) +
      "<hr>" +
      button("signout", "Sign out", "", "row"),
  );
}
function improve() {
  sheet(
    "Improve",
    row("area", "Only this area", "", area) +
      "<hr>" +
      row("order", "5 minutes", "", area ? "$1" : "$3") +
      row("order", "20 minutes", "", area ? "$4" : "$9"),
  );
}
function scans(p) {
  return (p.scans ??= scanTimes(p)
    .map((m) => dateAt(m.t))
    .reverse());
}
function listScans() {
  sheet(
    "Scans",
    scans(current)
      .map((date, i) => row("date-" + i, date, "scan"))
      .join("") || button("scan", "Scan", "scan", "primary full"),
  );
}
function refreshName() {
  if (gallery) showPlaces();
  else {
    $("h1").textContent = current.name;
    canvas.setAttribute("aria-label", current.name);
  }
}
function deletePlace() {
  const p = current,
    i = places.indexOf(p);
  places.splice(i, 1);
  dialog.close();
  setHash("places");
  showPlaces();
  toast("Deleted", () => {
    places.splice(i, 0, p);
    showPlaces();
  });
}
function menuAction(a) {
  switch (a) {
    case "more":
      placeMenu();
      break;
    case "account":
      account();
      break;
    case "voice":
      voice = !voice;
      account();
      break;
    case "storage":
      sheet("Storage", '<p>4.2 / 10 GB</p><div class="meter"><i style="width:42%"></i></div>');
      break;
    case "email":
      sheet("Email", "<p>h@example.com</p>" + row("remove-account", "Delete account", "trash", ""));
      break;
    case "signout":
      sheet("Sign out", button("signin", "Sign in", "", "primary full"));
      break;
    case "signin":
      dialog.close();
      break;
    case "improve":
      improve();
      break;
    case "area":
      area = !area;
      improve();
      break;
    case "order":
      dialog.close();
      if (gallery) {
        gallery = false;
        document.body.className = "";
        canvas.tabIndex = 0;
      }
      startBuild();
      break;
    case "walls":
      walls = !walls;
      placeMenu();
      invalidate();
      break;
    case "mouse":
      sheet("Mouse controls", "<dl><dt>Drag</dt><dd>Orbit</dd><dt>Scroll</dt><dd>Zoom</dd></dl>");
      break;
    case "share":
      sheet("Share", button("copy", "Copy link", "share", "primary full"));
      break;
    case "copy":
      copyLink();
      break;
    case "scans":
      listScans();
      break;
    case "move":
      sheet(
        "Move",
        places
          .filter((p) => p !== current)
          .map((p) => row("move-" + places.indexOf(p), escapeText(p.name)))
          .join("") + row("move-new", "New place", "plus"),
      );
      break;
    case "remove-scan": {
      const list = scans(current),
        date = list.splice(scanIndex, 1)[0],
        index = scanIndex;
      dialog.close();
      const refresh = () => {
        if (!gallery) {
          updateTime();
          panel();
        }
      };
      refresh();
      toast("Deleted", () => {
        list.splice(index, 0, date);
        refresh();
      });
      break;
    }
    case "rename":
      form("Rename", "Save", "rename", current.name);
      break;
    case "delete":
      deletePlace();
      break;
    case "restore":
      $(".toast")?.remove();
      undoDelete?.();
      break;
    case "report":
      form("Report", "Send", "report");
      break;
    case "privacy":
      sheet("Privacy", "<p>Teloverse</p>");
      break;
    case "terms":
      sheet("Terms", "<p>Teloverse</p>");
      break;
    case "samples":
      sheet(
        "Made-up data",
        ["empty", "one", "two", "places", "twelve"]
          .map((s, i) =>
            row("sample-" + s, ["0 places", "1 place", "2 places", "4 places", "12 places"][i]),
          )
          .join(""),
      );
      break;
  }
  if (a.startsWith("sample-")) {
    setHash(a.slice(7));
    route();
  }
  if (a.startsWith("date-")) {
    scanIndex = +a.slice(5);
    sheet(
      scans(current)[scanIndex],
      row("move", "Move") + row("remove-scan", "Delete", "trash", ""),
    );
  }
  if (a.startsWith("move-")) {
    let p = places[+a.slice(5)];
    if (!p) {
      p = newPlace();
      p.scans = [];
      places.push(p);
    }
    const index = scanIndex,
      source = scans(current),
      dest = scans(p),
      date = source.splice(index, 1)[0];
    dest.unshift(date);
    gesture++;
    rememberPose(() => {
      source.splice(index, 0, date);
      dest.splice(dest.indexOf(date), 1);
    });
    dialog.close();
    toast("Moved");
    if (gallery) showPlaces();
    else {
      updateTime();
      panel();
    }
  }
}
async function copyLink() {
  const link = location.href.split("#")[0] + "#place-" + current.model;
  try {
    await navigator.clipboard.writeText(link);
    dialog.close();
    toast("Copied");
  } catch {
    sheet("Share", '<input readonly aria-label="Share">');
    $("dialog input").value = link;
    $("dialog input").select();
  }
}
function emptyState() {
  document.body.classList.add("empty");
  $(".collection").innerHTML = `<div class="empty-art">
 <svg viewBox="0 0 400 300" fill="none" aria-hidden="true">
 <defs>
 <linearGradient id="light" x2=".3" y2="1"><stop stop-color="#f5f4f0" stop-opacity=".34"/><stop offset="1" stop-color="#f5f4f0" stop-opacity="0"/></linearGradient>
 <pattern id="dots" width="5" height="5" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r=".65" fill="#f5f4f0"/></pattern>
 </defs>
 <g stroke="#f5f4f0" stroke-opacity=".65" stroke-linejoin="round">
 <path d="M57 90 205 32 343 90 343 204 195 273 57 205Z" fill="url(#light)"/>
 <path d="M57 205 205 145 343 204M205 32V145M85 115l74-30v55l-74 30ZM122 100v55M85 143l74-31" />
 <path d="M57 90 195 150 343 90M195 150v123" stroke-dasharray="3 6"/>
 <path d="M240 102l68 29v43l-68-29zM140 204l59-26 57 25-57 28zM140 204v16m116-17v16m-57 12v17" fill="url(#dots)"/>
 </g>
 <path d="M57 132 195 191 343 132v72l-148 69-138-68Z" fill="url(#light)"/>
 <path d="M57 132 195 191 343 132" stroke="#f5f4f0" stroke-width="2"/>
 </svg>${scanButton()}</div>`;
}
// Expert shares the orbit, clock and model cache with the simple view.
const prefs = () => ({
  real: true,
  mesh: false,
  model: false,
  realMix: 100,
  meshMix: 70,
  modelMix: 100,
  wire: false,
  cut: 3,
  lens: 34,
  flat: false,
  grid: false,
  scale: true,
  blender: false,
  compare: false,
  left: 0,
  right: 2,
  split: 50,
  measure: "Distance",
  points: [],
  run: 0,
  running: !motion.matches,
  speed: 1,
  robot: 0,
  camera: 0,
  quality: 0,
  method: 0,
  area: 0,
  boxes: false,
  job: 0,
  cargo: 0,
  picking: -1,
  agent: true,
  host: 0,
  setup: 0,
  agentType: 0,
  style: 0,
  hiddenCamera: 0,
  picture: -1,
});
let options = prefs(),
  expert = localStorage.getItem("expert") === "on",
  section = "View";
const pro = () =>
  expert &&
  !gallery &&
  !capturing &&
  !document.body.classList.contains("building") &&
  activeCam < 0;
const hasModel = () => ["living", "factory"].includes(current.id);
const groupsOfTools = () =>
  simulation
    ? [
        "Simulate",
        ...(simMesh && objectNames().length ? ["Robot", "Model"] : []),
        "View",
        "Measure",
      ]
    : [
        "View",
        "Measure",
        "Time",
        "Events",
        ...(feeds.length || phone.matches ? ["Camera"] : []),
        "Scan",
        "Improve",
        "Export",
        ...(room?.userData.photo ? [] : ["Draw"]),
      ];
const hotkey = {
  Robot: "R",
  Model: "B",
  Draw: "D",
  Camera: "C",
  Scan: "A",
  Improve: "I",
  Export: "X",
  View: "V",
  Measure: "M",
  Time: "T",
  Events: "N",
  Simulate: "S",
};
const knobs = new Map();
function line(name, content) {
  return `<div class="param"><span>${name}</span><div>${content}</div></div>`;
}
function knob(id, label, value, min, max, step, unit, reset, apply) {
  const decimals = String(step).split(".")[1]?.length ?? 0;
  const fmt = (n) => Number(n).toFixed(decimals);
  knobs.set(id, { min, max, step, reset, apply, fmt });
  return `<label class="number"><input aria-label="${label}" data-number="${id}" type="number" inputmode="decimal" step="${step}" min="${min}" max="${max}" value="${fmt(value)}"><span>${unit}</span></label>`;
}
function optionNumber(key, label, min, max, step, unit) {
  return knob(key, label, options[key], min, max, step, unit, prefs()[key], (v) => {
    options[key] = v;
  });
}
function choose(key, label, items, index) {
  return `<select data-choice="${key}" aria-label="${label}">${items.map((item, i) => `<option value="${i}" ${index === i ? "selected" : ""}>${escapeText(item)}</option>`).join("")}</select>`;
}
function toggle(key, label) {
  return `<button data-act="option-${key}" aria-label="${label}" role="switch" aria-checked="${options[key]}"><i></i></button>`;
}
function choices(names, action, on) {
  return names
    .map(
      (name, i) => `<button data-act="${action}-${i}" aria-pressed="${on === i}">${name}</button>`,
    )
    .join("");
}
function axisIndex() {
  if (orbit.pitch === Math.PI / 2) return 0;
  if (orbit.pitch !== 0.001) return -1;
  return orbit.yaw === 0 ? 1 : orbit.yaw === Math.PI / 2 ? 2 : -1;
}
function viewTool() {
  return (
    (simulation
      ? ""
      : (hasModel() ? ["real", "mesh", "model"] : ["real", "mesh"])
          .map((key) => {
            const name = key[0].toUpperCase() + key.slice(1);
            return line(
              name,
              toggle(key, name) + optionNumber(key + "Mix", name + " opacity", 0, 100, 1, "%"),
            );
          })
          .join("")) +
    line("Wireframe", toggle("wire", "Wireframe")) +
    line("Walls", optionNumber("cut", "Walls", 0, 3, 0.01, "m")) +
    line("Lens", optionNumber("lens", "Lens", 20, 84, 1, "°")) +
    line("Projection", choices(["Perspective", "Flat"], "projection", +options.flat)) +
    line("View", choices(["Top", "Front", "Side"], "axis", axisIndex())) +
    (matchMedia("(pointer:coarse)").matches
      ? ""
      : line("Mouse", choices(["Map", "Blender"], "nav", +options.blender))) +
    line("Grid", toggle("grid", "Grid")) +
    line("Scale", toggle("scale", "Scale"))
  );
}
const modes = ["Distance", "Height", "Area"];
function measureTool() {
  return (
    line("", choices(modes, "measure", modes.indexOf(options.measure))) +
    line(
      "Points",
      `<output id="count">${options.points.length}</output>` +
        button("remove-point", "Undo") +
        button("clear-points", "Clear"),
    ) +
    line(options.measure, `<output id="result">—</output>`)
  );
}
function dateInput(t) {
  return new Date(t * 1000).toISOString().slice(0, 10);
}
function comparisonStrip() {
  const point = (t) => (100 * (t - start)) / total();
  const pins = compareTimes();
  return `<div class="compare-strip" aria-hidden="true">${scanTimes()
    .map((m) => `<i class="${pins.includes(m.t) ? "marked" : ""}" style="left:${point(m.t)}%"></i>`)
    .join("")}</div>`;
}
function timeTool() {
  const dates = scanDates();
  const t = cursor();
  const compare = hasModel()
    ? line(
        "Compare",
        (phone.matches && options.compare ? comparisonStrip() : "") + toggle("compare", "Compare"),
      )
    : "";
  if (hasModel() && options.compare)
    return (
      compare +
      line("Left", choose("left", "Left date", dates, options.left)) +
      line("Right", choose("right", "Right date", dates, options.right)) +
      line("Split", optionNumber("split", "Split", 0, 100, 1, "%"))
    );
  return (
    compare +
    line(
      "Date",
      `<input aria-label="Date" type="date" id="calendar" value="${dateInput(t)}" min="${dateInput(start)}" max="${dateInput(endTime())}">`,
    ) +
    line(
      "Time",
      [3600, 60, 1]
        .map((u, i) =>
          knob(
            "time" + i,
            ["Hours", "Minutes", "Seconds"][i],
            Math.floor(t / u) % (i ? 60 : 24),
            0,
            i ? 59 : 23,
            1,
            ["h", "m", "s"][i],
            0,
            (v) => {
              pause();
              seek(cursor() + (v - (Math.floor(cursor() / u) % (i ? 60 : 24))) * u);
            },
          ),
        )
        .join(""),
    ) +
    line(
      "Speed",
      knob("rate", "Speed", rate, 1, 16, 1, "×", 1, (v) => {
        const resume = playing;
        pause();
        rate = v;
        if (resume) play();
      }),
    ) +
    line("Step", button("earlier", "−1 s") + button("later", "+1 s")) +
    line("Event", button("previous", "Previous") + button("next", "Next"))
  );
}
function followEvent() {
  const list = $(".event-list");
  if (!list) return;
  const currentTime = cursor();
  const row =
    Array.from(list.children).find((el) => Number(el.dataset.at) <= currentTime) ??
    list.lastElementChild;
  if (!row || row.hasAttribute("aria-current")) return;
  list.querySelector("[aria-current]")?.removeAttribute("aria-current");
  row.setAttribute("aria-current", "time");
  const above = Math.max(0, Math.floor((list.clientHeight / row.offsetHeight - 1) / 2));
  list.scrollTop = row.offsetTop - above * row.offsetHeight;
  if (!phone.matches) {
    const pane = $(".expert");
    const bottom = list.offsetTop + list.clientHeight;
    if (bottom > pane.scrollTop + pane.clientHeight)
      pane.scrollTop = bottom - pane.clientHeight + 6;
  }
}
function eventTool() {
  return (
    line("Kind", choose("kind", "Kind", ["All", ...kinds.slice(0, 5), alertText], kindFilter + 1)) +
    line("Camera", choose("cam", "Camera", ["All", ...feeds.map((f) => f.name)], camFilter + 1)) +
    `<div class="event-list">${
      marks()
        .reverse()
        .map(
          (m) =>
            `<button data-at="${m.t}" data-act="event-${m.t}"><span>${dateAt(m.t)}</span><span>${m.kind === 5 ? escapeText(alertText) : kinds[m.kind]}</span>${clockAt(m.t)}</button>`,
        )
        .join("") || "No events"
    }</div>` +
    button("alerts", "Tell me when…")
  );
}
function activate(name) {
  if (phone.matches && expanded) {
    expanded = false;
    updateTime();
  }
  if (name !== "Robot") options.picking = -1;
  if (name === "Camera" && section !== "Camera")
    options.savedMount = current.calibration?.[options.camera];
  section = name;
  if (name !== "Time") options.compare = false;
  panel(true);
  const el = $(".fold[aria-expanded=true]");
  if (el) {
    if (keyboard) {
      if (name === "Measure") canvas.focus({ preventScroll: true });
      else el.focus({ preventScroll: true });
    }
  }
}
function setSheet(full) {
  const panel = $(".expert");
  if (!panel) return;
  if (expanded && full) {
    expanded = false;
    updateTime();
  }
  options.full = full;
  panel.classList.toggle("full", full);
  $(".sheet-size").setAttribute("aria-label", full ? "Half height" : "Full height");
  invalidate();
}
function bindSheet() {
  const grip = $(".sheet-size");
  setSheet(!!options.full && !expanded);
  let y,
    moved = false;
  grip.onpointerdown = (e) => {
    y = e.clientY;
    moved = false;
    grip.setPointerCapture(e.pointerId);
  };
  grip.onpointerup = (e) => {
    if (Math.abs(y - e.clientY) > 16) {
      moved = true;
      setSheet(y > e.clientY);
    }
  };
  grip.onclick = (e) => {
    if (!moved || !e.detail) setSheet(!options.full);
    moved = false;
  };
}
function syncComparison() {
  const active = comparing();
  if (active && !options.priorRange) {
    options.priorRange = [span, first];
    pause();
    peek = null;
    range(total(), start);
  } else if (!active && options.priorRange) {
    range(...options.priorRange);
    delete options.priorRange;
  }
  document.body.classList.toggle("comparing", active);
  const live = $(".go-live");
  if (!live) return;
  live.setAttribute("aria-pressed", !past() && !simulation && !active);
  renderAxis();
}
function panel(reveal = false) {
  const old = $(".expert"),
    tiles = $(".feeds");
  if (!tiles) return;
  const scroll = old?.scrollTop || 0;
  const stripLeft = old?.querySelector(".sections")?.scrollLeft || 0;
  const focused = old?.contains(document.activeElement) ? document.activeElement.dataset : null;
  main.append(tiles);
  old?.remove();
  $(".overlay")?.remove();
  document.body.classList.toggle("advanced", expert);
  syncComparison();
  invalidate();
  if (phone.matches)
    document.body.style.setProperty("--edge", ($(".dock")?.offsetHeight ?? 0) + "px");
  if (!expert) return;
  knobs.clear();
  const tools = {
    Robot: jobTool,
    Model: modelTool,
    Draw: drawingTool,
    View: viewTool,
    Measure: measureTool,
    Time: timeTool,
    Events: eventTool,
    Simulate: simTool,
    Camera: cameraTool,
    Scan: scanTool,
    Improve: improveTool,
    Export: exportTool,
  };
  const names = groupsOfTools();
  if (phone.matches && !names.includes(section)) section = names[0];
  const currentTool =
    section && names.includes(section) ? `<div class="tool">${tools[section]()}</div>` : "";
  const folds = names
    .map((name) => {
      const open = section === name;
      const label = `<button class="fold" data-act="fold-${name}" aria-expanded="${open}">${icon("down")}${name}<kbd>${hotkey[name]}</kbd></button>`;
      return phone.matches
        ? label
        : `<section class="group">${label}${open ? currentTool : ""}</section>`;
    })
    .join("");
  const cameras = '<div class="camline"></div>';
  const body = phone.matches
    ? `<div class="sections" role="group" aria-label="Sections">${folds}</div>${cameras}${currentTool}`
    : cameras + folds;
  main.insertAdjacentHTML(
    "beforeend",
    `<div class="overlay"><svg id="annotations"></svg><div class="scale"></div><input type="range" id="split" min="0" max="100" value="${options.split}" aria-label="Compare split" hidden></div>
 <section class="expert" aria-label="Expert"><header><strong>Expert</strong><kbd>E</kbd><button class="sheet-size"></button>${button("expert-close", "", "close", "round")}</header>
 ${body}</section>`,
  );
  $(".camline").append(tiles);
  const el = $(".expert");
  bindSheet();
  el.dataset.date = cursor();
  el.dataset.section = section;
  const active = el.querySelector(".fold[aria-expanded=true]");
  const strip = el.querySelector(".sections");
  if (strip) {
    strip.scrollLeft = stripLeft;
    if (active) {
      const x = active.offsetLeft - strip.scrollLeft;
      if (x < 8 || x + active.offsetWidth > strip.clientWidth - 8)
        strip.scrollLeft = active.offsetLeft - (strip.clientWidth - active.offsetWidth) / 2;
    }
  }
  if (old?.dataset.section === section && !reveal) el.scrollTop = scroll;
  else if (!strip && active) {
    const group = active.closest(".group");
    const top = group.offsetTop - el.querySelector("header").offsetHeight;
    el.scrollTop = Math.max(
      0,
      Math.min(top, group.offsetTop + group.offsetHeight - el.clientHeight),
    );
  }
  followEvent();
  el.onscroll = invalidate;
  if (focused && old.dataset.section === section) {
    const id = focused.act ? "act" : focused.choice ? "choice" : focused.number ? "number" : null;
    if (id)
      el.querySelector("[data-" + id + "='" + focused[id] + "']")?.focus({ preventScroll: true });
  }
  $("#split").ondblclick = (e) => {
    e.target.value = prefs().split;
    e.target.oninput(e);
  };
  $("#split").oninput = (e) => {
    options.split = Number(e.target.value);
    syncNumber("split", options.split);
    invalidate();
  };
  el.onchange = (e) => {
    const key = e.target.dataset.choice,
      n = Number(e.target.value);
    if (e.target.id === "calendar" && e.target.value) {
      pause();
      seek(Date.parse(e.target.value + "T00:00:00Z") / 1000 + (cursor() % day));
      return;
    }
    if (!key) return;
    if (key === "picture") {
      options.picture = n;
      recallDrawing();
      return;
    }
    if (key === "scanDate") {
      const date = scans(current)[n];
      const m = scanMarks().find((m) => dateAt(m.t) === date);
      if (m) {
        pause();
        seek(m.t);
        panel();
      }
      return;
    }
    if (key === "job" || key === "cargo") {
      options.done = false;
      options.miss = null;
      options.driving = false;
    }
    if (key === "camera") {
      selectCamera(n);
      return;
    }
    if (key === "kind") kindFilter = n - 1;
    else if (key === "cam") camFilter = n - 1;
    else if (key === "object") {
      if (n) selectGroup(objectNames()[n - 1]);
      else {
        cancelDrag();
        panel();
      }
      return;
    } else options[key] = n;
    if (key === "left" && options.right === n) options.right = (n + 1) % 3;
    if (key === "right" && options.left === n) options.left = (n + 2) % 3;
    updateTime();
    panel();
  };
  el.querySelectorAll("[data-number]").forEach(bindNumber);
  if (section === "Events")
    el.querySelector(".event-list")?.addEventListener("focusin", (e) => {
      if (keyboard) e.target.scrollIntoView({ block: "nearest" });
    });
}
function syncNumber(id, value) {
  const el = $('[data-number="' + id + '"]');
  if (el && el !== document.activeElement) el.value = knobs.get(id).fmt(value);
}
function syncTime() {
  if (!$("#calendar")) return;
  if ($("#calendar") !== document.activeElement) $("#calendar").value = dateInput(cursor());
  [hour, 60, 1].forEach((u, i) => syncNumber("time" + i, Math.floor(cursor() / u) % (i ? 60 : 24)));
}
let gesture = 0;
function bindNumber(input) {
  input.onfocus = () => gesture++;
  const key = input.dataset.number,
    { min, max, step, reset, apply, fmt } = knobs.get(key);
  let origin,
    value,
    dragged = false,
    initial = input.value;
  function write(n, typed = false) {
    if (!Number.isFinite(n)) return;
    if (key === "run") {
      options.running = false;
      const play = $('[data-act="run"]');
      if (play) play.textContent = "Play";
    }
    n = clamp(n, min, max);
    if (!typed) input.value = fmt(n);
    apply(n);
    invalidate();
  }
  input.oninput = () => {
    if (input.validity.valid) write(input.valueAsNumber, true);
  };
  input.onchange = input.onblur = () => {
    if (input.value !== initial) {
      const v = input.valueAsNumber;
      write(Number.isFinite(v) ? Number(fmt(v)) : Number(initial));
    }
    if (key.startsWith("time")) syncTime();
    initial = input.value;
  };
  // A tap followed by a short touch drag can also emit a double click.
  input.ondblclick = () => {
    if (!dragged) write(reset);
  };
  input.onpointerdown = (e) => {
    gesture++;
    dragged = false;
    origin = e.clientX;
    value = Number(input.value);
    input.setPointerCapture(e.pointerId);
  };
  input.onpointermove = (e) => {
    if (!input.hasPointerCapture(e.pointerId) || Math.abs(e.clientX - origin) < 3) return;
    dragged = true;
    if (options.full && phone.matches) {
      setSheet(false);
      input.scrollIntoView({ block: "center" });
    }
    write(value + Math.round((e.clientX - origin) / (e.shiftKey ? 8 : 2)) * step);
  };
}
function toggleExpert(value, remember = true) {
  if (!value) options.compare = false;
  if (value && phone.matches) {
    expanded = false;
    camerasShown = false;
    peek = null;
    document.body.classList.remove("cameras");
    pause();
    updateTime();
  }
  expert = value;
  if (remember) localStorage.setItem("expert", value ? "on" : "off");
  if (dialog.open) dialog.close();
  if (simulation) section = "Simulate";
  panel();
  if (phone.matches && $(".dock")) updateTime();
  if (!value && ["#expert", "#measure", "#compare", "#expert-simulate"].includes(location.hash))
    setHash(simulation ? "simulate" : "place");
  focusForKeys(value ? ".fold[aria-expanded=true]" : "[data-act=more]");
}
function control(a) {
  if (a === "expert" || a === "expert-close") {
    toggleExpert(!expert, a === "expert" || !phone.matches);
    return;
  }
  if (a.startsWith("fold-")) {
    const name = a.slice(5);
    activate(!phone.matches && section === name ? "" : name);
    return;
  }
  if (!pro()) return;
  selectedAction(a);
  releaseAction(a);
  if (a.startsWith("option-")) {
    const key = a.slice(7);
    options[key] = !options[key];
    panel(key === "compare");
  }
  const n = +a.split("-")[1];
  if (a.startsWith("projection-") || a.startsWith("nav-")) {
    options[a.startsWith("nav-") ? "blender" : "flat"] = !!n;
    panel();
  }
  if (a.startsWith("axis-")) {
    orbit = { ...natural, yaw: [0, 0, Math.PI / 2][n], pitch: [Math.PI / 2, 0.001, 0.001][n] };
    moved();
    invalidate();
  }
  if (a.startsWith("measure-")) {
    options.measure = modes[n];
    options.points = [];
    panel();
  }
  if (a.startsWith("measure-")) focusForKeys("#world");
  if (a === "clear-points") options.points = [];
  if (a === "remove-point") options.points.pop();
  if (a.startsWith("event-")) {
    pause();
    range(6 * hour, n - 3 * hour);
    expanded = !phone.matches;
    seek(n);
  }
  if (["previous", "next", "earlier", "later"].includes(a))
    stepTime(["previous", "earlier"].includes(a) ? -1 : 1, ["earlier", "later"].includes(a));
  if (a === "run") {
    options.running = !options.running;
    panel();
  }
  if (a === "run-step") {
    options.running = false;
    options.run += 0.1;
    panel();
  }
  invalidate();
}

function layers(model) {
  const m = model.material,
    u = m.uniforms;
  function paint(obj, alpha, plain = false) {
    if (!obj || !alpha) return;
    const mat = obj.material;
    mat.uniforms.mixAmount.value = alpha / 100;
    mat.uniforms.plain.value = plain ? 1 : 0;
    mat.transparent = alpha < 100;
    mat.wireframe = options.wire;
    renderer.render(obj, camera);
    mat.transparent = false;
    mat.wireframe = false;
    mat.uniforms.mixAmount.value = 1;
    mat.uniforms.plain.value = 0;
  }
  if (simulation) {
    paint(model, 100);
    return;
  }
  if (options.real) paint(model, options.realMix);
  if (options.mesh) paint(model, options.meshMix, true);
  if (options.model && hasModel()) {
    const key = current.id + "-sim";
    const copy = models.get(key);
    if (!copy) getModel(key);
    else {
      copy.material.uniforms.cut.value.copy(u.cut.value);
      paint(copy, options.modelMix);
    }
  }
}
const grid = new T.GridHelper(10, 20, 0xa9afad, 0x797d7d);
grid.rotation.x = Math.PI / 2;
grid.position.set(2.5, 2.5, 0.018);
grid.material.transparent = true;
grid.material.opacity = 0.42;
const comparing = () => pro() && !simulation && options.compare && hasModel();
function drawExpert() {
  if (drawing()) {
    const x = splitPosition();
    renderer.setScissorTest(true);
    renderer.setScissor(0, 0, x, height);
    renderRoom(room, orbit, stage());
    renderer.setScissor(x, 0, width - x, height);
    room.material.uniforms.plain.value = 2 + drawing().style;
    renderer.render(room.userData.ground ?? shadow, camera);
    renderer.render(room, camera);
    room.material.uniforms.plain.value = 0;
    renderer.setScissorTest(false);
    return;
  }
  if (!comparing()) {
    renderRoom(room, orbit, stage());
    return;
  }
  const a = models.get(datedKey(options.left)),
    b = models.get(datedKey(options.right));
  if (!a || !b) {
    getModel(datedKey(options.left));
    getModel(datedKey(options.right));
    renderRoom(room, orbit, stage());
    return;
  }
  const box = stage(),
    x = splitPosition();
  renderer.setScissorTest(true);
  renderer.setScissor(0, 0, x, height);
  renderRoom(a, orbit, box);
  renderer.setScissor(x, 0, width - x, height);
  renderRoom(b, orbit, box);
  renderer.setScissorTest(false);
}
const viewWidth = () =>
  phone.matches && width < height ? width : width - ($(".expert")?.offsetWidth || 0);
const splitPosition = () => Math.round((viewWidth() * options.split) / 100);
function project(v) {
  const p = v.clone().project(camera);
  return [((1 + p.x) * width) / 2, ((1 - p.y) * height) / 2];
}
function measureAt(e) {
  const onFloor = floorAt(e);
  const model = simMesh || room,
    cut = model.material.uniforms?.cut?.value;
  const hit = ray
    .intersectObject(model)
    .find(({ point: p }) => !cut || !((p.x < 0.31 && p.z > cut.x) || (p.y > 4.42 && p.z > cut.y)));
  const point = options.measure === "Area" ? onFloor : (hit?.point ?? onFloor);
  if (!point) return;
  if (options.measure !== "Area" && options.points.length === 2) options.points = [];
  options.points.push(point.clone());
  invalidate();
}
const pointKeys = () => section === "Measure" || (section === "Robot" && options.picking >= 0);
function crosshair() {
  const { x, y } = stage();
  return (options.reticle ??= { x, y });
}
function annotations() {
  const svg = $("#annotations");
  if (!svg || !pro()) return;
  const o = options,
    box = stage(),
    scale = $(".scale");
  scale.hidden = !o.scale;
  if (o.scale) {
    const ref = room.userData.framing?.center ?? focus;
    const a = project(ref),
      b = project(ref.clone().add(new T.Vector3(1, 0, 0).applyQuaternion(camera.quaternion)));
    const pixels = Math.hypot(a[0] - b[0], a[1] - b[1]);
    const metres = [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10].find((s) => pixels * s >= 46) ?? 1;
    scale.textContent = metres + " m";
    scale.style.width = pixels * metres + "px";
  }
  const split = $("#split");
  split.hidden = !comparing() && !drawing();
  let html = cameraOutline();
  if (!split.hidden) {
    split.value = o.split;
    split.style.width = viewWidth() + "px";
    const x = splitPosition();
    const captionX = clamp(x, 82, viewWidth() - 82);
    html = `<path d="M${x} ${phone.matches ? 66 : 83}V${height}"/>`;
    if (!drawing())
      for (const [dir, i] of [
        [-1, o.left],
        [1, o.right],
      ])
        html += `<text x="${captionX + dir * 41}" y="${Math.max(phone.matches ? 78 : 94, box.y - box.h * 0.4)}">${scanDates()[i]}</text>`;
  }
  if (section === "Robot" && simMesh) {
    const pts = routePoints().map(project);
    html +=
      '<polyline stroke-dasharray="4 4" points="' +
      pts.join(" ") +
      '"/>' +
      pts.map(([x, y]) => '<circle r="4" cx="' + x + '" cy="' + y + '"/>').join("");
  }
  if (section === "Measure") {
    const pts = o.points,
      P = pts.map(project),
      area = o.measure === "Area";
    let result = "";
    if (area && pts.length >= 3) {
      const sum = pts.reduce((v, a, i) => {
        const b = pts[(i + 1) % pts.length];
        return v + a.x * b.y - b.x * a.y;
      }, 0);
      result = (Math.abs(sum) / 2).toFixed(2) + " m²";
    } else if (!area && pts.length === 2) {
      const [a, b] = pts;
      result = (o.measure === "Height" ? Math.abs(a.z - b.z) : a.distanceTo(b)).toFixed(2) + " m";
      if (o.measure === "Height") P.splice(1, 0, project(new T.Vector3(a.x, a.y, b.z)));
    }
    if (P.length) {
      html += `<polyline points="${P.join(" ")}" />`;
      if (area && P.length >= 3) html += `<polygon points="${P.join(" ")}"/>`;
      for (const [x, y] of P) html += `<circle cx="${x}" cy="${y}" r="4"/>`;
      const mid = P.reduce((a, p) => [a[0] + p[0] / P.length, a[1] + p[1] / P.length], [0, 0]);
      if (result) html += `<text x="${mid[0]}" y="${mid[1] - 12}">${result}</text>`;
    }
    if ($("#result")) {
      $("#result").textContent = result || "—";
      $("#count").textContent = pts.length;
    }
  }
  if (pointKeys() && document.activeElement === canvas && keyboard) {
    const { x, y } = crosshair();
    html += '<path d="M' + x + " " + (y - 10) + 'v20m-10 -10h20"/>';
  }
  if (svg.innerHTML !== html) svg.innerHTML = html;
}
function objectNames() {
  return [
    ...new Set(
      simMesh.userData.parts
        .filter(
          (p) => p.count && !["floor", "rug", "shell", "pane", "art", "door"].includes(p.name),
        )
        .map((p) => groups[p.name] || p.name),
    ),
  ];
}
let turns = {};
function editObject(id, value) {
  if (!selected) return;
  const { indices, center, box, name } = selected;
  const attr = simMesh.geometry.attributes.position;
  const size = box.getSize(new T.Vector3());
  const angle = ((value - (turns[name] ?? 0)) * Math.PI) / 180;
  const axis = id.at(-1),
    ratio = value / Math.max(0.00001, size[axis]);
  const before = attr.array.slice();
  const v = new T.Vector3();
  for (const i of indices) {
    v.fromBufferAttribute(attr, i).sub(center);
    if (id === "turn") v.applyAxisAngle(camera.up, angle);
    else if (id.startsWith("size")) v[axis] *= ratio;
    else v[axis] += value - center[axis];
    v.add(center);
    attr.setXYZ(i, v.x, v.y, v.z);
  }
  if (!attr.array.some((v, i) => v !== before[i])) return;
  if (edits.at(-1)?.gesture !== gesture) edits.push({ before, turns: { ...turns }, name, gesture });
  if (edits.length > 24) edits.shift();
  if (id === "turn") turns[name] = value;
  attr.needsUpdate = true;
  simMesh.geometry.computeBoundingSphere();
  $(".sim-actions").hidden = false;
  selected = objectGroup(name);
  const dimensions = selected.box.getSize(new T.Vector3());
  for (const a of ["x", "y", "z"]) {
    syncNumber("size" + a, dimensions[a]);
    syncNumber("pos" + a, selected.center[a]);
  }
  selection.scale.set(dimensions.x * 0.61 + 0.1, dimensions.y * 0.61 + 0.1, 1);
  selection.position.set(selected.center.x, selected.center.y, 0.025);
  invalidate();
}
// Poses use metres in the scan's local coordinate system and degrees in the inspector.
function baseline(cam) {
  const [x, y, z] = cam.eye,
    v = new T.Vector3(...cam.target).sub(new T.Vector3(x, y, z));
  return {
    x,
    y,
    z,
    yaw: T.MathUtils.radToDeg(Math.atan2(v.y, v.x)),
    tilt: T.MathUtils.radToDeg(Math.atan2(v.z, Math.hypot(v.x, v.y))),
    lens: 61,
    delay: 125,
    fps: 24,
  };
}
function placed(model) {
  return mounts(model).map((cam, i) => {
    const p = current.calibration?.[i];
    if (!p) return cam;
    const eye = [p.x, p.y, p.z],
      yaw = T.MathUtils.degToRad(p.yaw),
      tilt = T.MathUtils.degToRad(p.tilt);
    const target = [
      p.x + Math.cos(yaw) * Math.cos(tilt),
      p.y + Math.sin(yaw) * Math.cos(tilt),
      p.z + Math.sin(tilt),
    ];
    return { eye, target, point: new T.Vector3(...eye), lens: p.lens, side: cam.side };
  });
}
function changedPose() {
  const tile = $(".feed canvas");
  if (tile) delete tile.dataset.key;
  invalidate();
}
function rememberPose(undo) {
  const stack = (current.history ??= []);
  if (stack.at(-1)?.gesture !== gesture) stack.push({ gesture, undo });
  if (stack.length > 40) stack.shift();
  const b = $("[data-act=undo-pose]");
  if (b) b.disabled = false;
}
function editPose(map, id, initial, key, value) {
  const before = map[id];
  if ((before ?? initial)[key] === value) return;
  rememberPose(() => (map[id] = before));
  map[id] = { ...(before ?? initial), [key]: value };
  if (key === "delay" && $("#last-picture"))
    $("#last-picture").textContent = lastPicture(id, value);
  if (key === "fps" && $("#bitrate"))
    $("#bitrate").textContent =
      (((connected(id, cursor()) ? [2.4, 1, 2.4, 4.8][options.quality] : 0) * value) / 24).toFixed(
        2,
      ) + " Mbit/s";
  changedPose();
}
function poseRows(map, id, initial, spec) {
  const data = map[id] ?? initial;
  return spec
    .map(([k, label, min, max, unit = "m", step = 0.01]) =>
      line(
        label,
        knob("pose" + k, label, data[k], min, max, step, unit, initial[k], (v) =>
          editPose(map, id, initial, k, v),
        ),
      ),
    )
    .join("");
}
const undoPose = () =>
  `<button data-act="undo-pose" ${current.history?.length ? "" : "disabled"}>Undo</button>`;
function lastPicture(i, delay) {
  const last = connected(i, cursor())
    ? cursor()
    : recordings[i].findLast(([, b]) => b < cursor())?.[1];
  if (!last) return "—";
  const t = last - delay / 1000;
  return dateAt(t) + " " + clockAt(t);
}
function cameraTool() {
  if (!feeds.length) return "";
  if (!room) return "";
  const i = options.camera,
    cam = mounts(room)[i];
  if (!cam) return "";
  const initial = baseline(cam);
  const p = current.calibration?.[i] ?? initial;
  const online = connected(i, cursor());

  const rate = ([2.4, 1, 2.4, 4.8][options.quality] * p.fps) / 24;
  return (
    line(
      "Camera",
      choose(
        "camera",
        "Camera",
        feeds.map((f) => f.name),
        i,
      ),
    ) +
    line("Connection", online ? "Online" : "Offline") +
    line("Last picture", `<output id="last-picture">${lastPicture(i, p.delay)}</output>`) +
    line("Fit", i ? "96% · 1.8 px" : "98% · 1.2 px") +
    line(
      "Stream",
      choose("quality", "Stream", ["Auto", "Low", "Medium", "High"], options.quality),
    ) +
    line("Rate", '<output id="bitrate">' + (online ? rate : 0).toFixed(2) + " Mbit/s</output>") +
    poseRows((current.calibration ??= {}), i, initial, [
      ["x", "Position X", -1, 6],
      ["y", "Position Y", -1, 6],
      ["z", "Height", 0, 4],
      ["yaw", "Direction", -180, 180, "°", 1],
      ["tilt", "Tilt", -88, 88, "°", 1],
      ["lens", "Lens", 20, 110, "°", 1],
      ["delay", "Delay", 0, 2000, "ms", 1],
      ["fps", "Frame rate", 1, 60, "fps", 1],
    ]) +
    line(
      "",
      button("enlarge", "Open") +
        undoPose() +
        button("save-pose", "Save") +
        button("cancel-pose", "Cancel"),
    )
  );
}
const identityPose = { x: 0, y: 0, z: 0, yaw: 0 };
function chosenScan() {
  const sorted = scanMarks().sort((a, b) => a.t - b.t);
  return sorted.findLast((m) => m.t <= cursor()) ?? sorted[0];
}
function scanTool() {
  const m = chosenScan();
  if (!m || !room || room.userData.photo) return button("scan", "Scan") + undoPose();
  const modelKey = hasModel() ? datedKey(dayIndex(m.t)) : current.model;
  const model = models.get(modelKey);
  if (model?.userData.photo) return button("scan", "Scan");
  if (!model) {
    getModel(modelKey).then(() => {
      if (section === "Scan" && pro()) panel();
    });
    return "";
  }
  const g = model.geometry,
    tex = model.material.uniforms.picture.value.image;
  const count = g.index ? g.index.count : g.attributes.position.count;
  const date = dateAt(m.t),
    dates = scans(current);
  return (
    line("Scan", choose("scanDate", "Scan date", dates, dates.indexOf(date))) +
    line("Time", clockAt(m.t)) +
    line("Length", Math.floor(m.length / 60) + " min " + (m.length % 60) + " s") +
    line("Coverage", (model.userData.framing ? 68 : Math.round(89 + 10 * noise(m.t))) + "%") +
    line("Triangles", (count / 3).toLocaleString("en-US")) +
    line("Texture", tex.width + " × " + tex.height + " px") +
    line("Size", (model.userData.bytes / 1e6).toFixed(2) + " MB") +
    line("Alignment error", (model.userData.framing ? 3.6 : 0.5 + noise(m.t)).toFixed(1) + " cm") +
    poseRows((current.offsets ??= {}), m.t, identityPose, [
      ["x", "Position X", -4, 4],
      ["y", "Position Y", -4, 4],
      ["z", "Height", -3, 3],
      ["yaw", "Turn", -180, 180, "°", 1],
    ]) +
    line("", undoPose() + button("transfer", "Move") + button("drop-scan", "Delete"))
  );
}
function resetPose(mesh) {
  if (!mesh || mesh.userData.photo) return;
  mesh.position.set(0, 0, 0);
  mesh.rotation.z = 0;
  mesh.updateMatrixWorld();
}
function alignScan() {
  if (!room || room.userData.photo || simulation || capturing) return;
  const p = current.offsets?.[chosenScan()?.t] ?? identityPose;
  const r = T.MathUtils.degToRad(p.yaw);
  const center = room.userData.framing?.center ?? focus;
  room.rotation.z = r;
  room.position
    .copy(center)
    .applyAxisAngle(camera.up, r)
    .negate()
    .add(center)
    .add(new T.Vector3(p.x, p.y, p.z));
  room.updateMatrixWorld();
}
function tapMount(e) {
  for (const [i, c] of [...document.querySelectorAll(".leaders circle")].entries()) {
    const box = c.getBoundingClientRect();
    if (box.width && Math.hypot(e.x - box.x - box.width / 2, e.y - box.y - box.height / 2) <= 22)
      return i + 1;
  }
  return 0;
}
function pickScene(e) {
  const mount = tapMount(e);
  if (mount) {
    selectCamera(mount - 1);
    return;
  }
  floorAt(e);
  if (ray.intersectObject(room).length) activate("Scan");
}
function selectCamera(i) {
  options.camera = i;
  options.savedMount = current.calibration?.[i];
  activate("Camera");
}
function cameraOutline() {
  if (section !== "Camera" || !room || !feeds.length || room.userData.photo) return "";
  const c = placed(room)[options.camera];
  const eye = new T.Vector3(...c.eye),
    aim = new T.Vector3(...c.target).sub(eye).normalize();
  const a = project(eye.clone().applyMatrix4(room.matrixWorld)),
    right = aim.clone().cross(camera.up).normalize(),
    up = right.clone().cross(aim);
  const h = Math.tan(((c.lens ?? 61) * Math.PI) / 360) * 0.75;
  const corners = [
    [-1, -1],
    [1, -1],
    [1, 1],
    [-1, 1],
  ].map(([x, y]) =>
    project(
      eye
        .clone()
        .addScaledVector(aim, 0.75)
        .addScaledVector(right, (x * h * 5) / 3)
        .addScaledVector(up, y * h)
        .applyMatrix4(room.matrixWorld),
    ),
  );
  return `<path d="M${corners.join("L")}Z${corners.map((b) => "M" + a + "L" + b).join("")}" opacity=".74"/>`;
}
function improveTool() {
  const n = options.method,
    factor = options.area ? [1, 0.2, 0.4, 0.7][options.area] : 1;
  return (
    line("Method", choose("method", "Method", ["Mesh", "Texture", "Model"], n)) +
    line("Area", choose("area", "Area", ["Whole place", "1 m", "2 m", "4 m"], options.area)) +
    line(
      "Keep improving",
      '<button data-act="toggle-keep" role="switch" aria-checked="' +
        !!current.keep +
        '" aria-label="Keep improving"><i></i></button>',
    ) +
    line("Price", "$" + Math.ceil([3, 9, 15][n] * factor)) +
    line("Time", Math.ceil([5, 20, 30][n] * factor) + " min") +
    line("", button("order", "Improve"))
  );
}
function exportTool() {
  const scan = chosenScan();
  if (!scan || room?.userData.photo) return button("scan", "Scan");
  return (
    line("Source", dateAt(scan.t)) +
    line(
      "Format",
      button("file-glb", "GLB") + button("file-usdz", "USDZ") + button("file-ply", "PLY"),
    )
  );
}
function selectedAction(a) {
  if (a === "enlarge") {
    openCamera(options.camera);
    return;
  }
  if (a === "undo-pose" && current.history?.length) {
    current.history?.pop()?.undo();
    changedPose();
    updateTime();
    panel();
  }
  if (a === "save-pose") {
    options.savedMount = current.calibration?.[options.camera];
    toast("Saved");
  }
  if (a === "cancel-pose") {
    const i = options.camera,
      before = current.calibration[i];
    gesture++;
    rememberPose(() => (current.calibration[i] = before));
    current.calibration[i] = options.savedMount;
    changedPose();
    panel();
  }
  if (a === "transfer" || a === "drop-scan") {
    const list = scans(current);
    scanIndex = list.indexOf(dateAt(chosenScan().t));
    if (a === "transfer") {
      act("move");
      return;
    }
    const i = scanIndex,
      date = list.splice(i, 1)[0];
    gesture++;
    rememberPose(() => list.splice(i, 0, date));
    updateTime();
    panel();
  }
  if (a.startsWith("file-")) downloadModel(a.slice(5));
}

// Store a single ASCII USD layer, uncompressed and 64-byte aligned, in a USDZ archive.
function usdArchive(text) {
  const bytes = new TextEncoder().encode(text);
  let crc = -1;
  for (const b of bytes) {
    crc ^= b;
    for (let i = 0; i < 8; i++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  const name = new TextEncoder().encode("place.usda");
  const size = bytes.length,
    central = 64 + size,
    tail = central + 46 + name.length;
  const data = new Uint8Array(tail + 22),
    v = new DataView(data.buffer);
  const u16 = (i, n) => v.setUint16(i, n, true),
    u32 = (i, n) => v.setUint32(i, n, true);
  u32(0, 0x04034b50);
  u16(4, 20);
  u16(12, 0x21);
  u32(14, ~crc);
  u32(18, size);
  u32(22, size);
  u16(26, name.length);
  const pad = 34 - name.length;
  u16(28, pad);
  data.set(name, 30);
  u16(30 + name.length, 0x1986);
  u16(32 + name.length, pad - 4);
  data.set(bytes, 64);
  u32(central, 0x02014b50);
  u16(central + 4, 20);
  data.set(data.subarray(4, 28), central + 6);
  data.set(name, central + 46);
  u32(tail, 0x06054b50);
  u16(tail + 8, 1);
  u16(tail + 10, 1);
  u32(tail + 12, tail - central);
  u32(tail + 16, central);
  return data;
}
function meshFile(obj, format) {
  const g = obj.geometry,
    pos = g.attributes.position,
    uv = g.attributes.uv,
    idx = g.index.array;
  const image = obj.material.uniforms.picture.value.image;
  const atlas = document.createElement("canvas");
  const w = (atlas.width = image.width),
    h = (atlas.height = image.height);
  const ctx = atlas.getContext("2d");
  ctx.drawImage(image, 0, 0);
  const pixels = ctx.getImageData(0, 0, w, h).data;
  const points = [],
    colors = [],
    faces = [];
  const usd = format === "usdz";
  for (let i = 0; i < pos.count; i++) {
    const p = [pos.getX(i), pos.getY(i), pos.getZ(i)];
    const pixel =
      4 *
      (Math.min(h - 1, Math.floor(uv.getY(i) * h)) * w +
        Math.min(w - 1, Math.floor(uv.getX(i) * w)));
    const rgb = [...pixels.subarray(pixel, pixel + 3)];
    if (usd) {
      points.push("(" + p.join(",") + ")");
      colors.push("(" + rgb.map((v) => Math.pow(v / 255, 2.2).toFixed(4)).join(",") + ")");
    } else points.push([...p, ...rgb].join(" "));
  }
  if (usd)
    return usdArchive(`#usda 1.0
(
 defaultPrim = "Place"
 metersPerUnit = 1
 upAxis = "Z"
)
def Mesh "Place"
{
 uniform token subdivisionScheme = "none"
 uniform bool doubleSided = true
 point3f[] points = [${points.join(",")}]
 int[] faceVertexCounts = [${Array(idx.length / 3)
   .fill(3)
   .join(",")}]
 int[] faceVertexIndices = [${idx.join(",")}]
 color3f[] primvars:displayColor = [${colors.join(",")}] (
  interpolation = "vertex"
 )
}
`);
  for (let i = 0; i < idx.length; i += 3)
    faces.push("3 " + idx[i] + " " + idx[i + 1] + " " + idx[i + 2]);
  return `ply
format ascii 1.0
element vertex ${pos.count}
property float x
property float y
property float z
property uchar red
property uchar green
property uchar blue
element face ${faces.length}
property list uchar int vertex_indices
end_header
${points.join("\n")}
${faces.join("\n")}
`;
}
async function downloadModel(format) {
  const scan = chosenScan();
  const obj = simMesh ?? (scan && hasModel() ? await getModel(datedKey(dayIndex(scan.t))) : room);
  if (!obj) return;
  const payload =
    format === "glb"
      ? new Blob([obj.userData.source], { type: "model/gltf-binary" })
      : new Blob([meshFile(obj, format)]);
  const a = document.createElement("a");
  a.href = URL.createObjectURL(payload);
  a.download = "place." + format;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}

const titleName = (name) => name.charAt(0).toUpperCase() + name.slice(1);
function simTool() {
  if (!simMesh) return button("build-model", "Build model");
  const names = objectNames(),
    o = options;
  let html = line(
    "Object",
    choose(
      "object",
      "Object",
      ["Select", ...names.map(titleName)],
      names.indexOf(selected?.name) + 1,
    ),
  );
  if (selected) {
    const size = selected.box.getSize(new T.Vector3());
    for (const type of ["Position", "Size"])
      for (const axis of ["x", "y", "z"]) {
        const label = type + " " + axis.toUpperCase(),
          isSize = type === "Size";
        const id = (isSize ? "size" : "pos") + axis;
        const value = isSize ? size[axis] : selected.center[axis];
        html += line(
          label,
          knob(id, label, value, isSize ? 0.01 : 0, isSize ? 8 : 6, 0.01, "m", value, (v) =>
            editObject(id, v),
          ),
        );
      }
    html += line(
      "Turn",
      knob("turn", "Turn", turns[selected.name] ?? 0, -360, 360, 1, "°", 0, (v) =>
        editObject("turn", v),
      ),
    );
  }
  return (
    html +
    (selected
      ? line("Visibility", button("hide-object", selected.center.z < 0 ? "Show" : "Hide"))
      : "") +
    (edits.length ? line("", button("discard", "Discard")) : "") +
    line("Robot", choose("robot", "Robot", ["Vacuum", "Rover", "Off"], o.robot)) +
    line("Speed", optionNumber("speed", "Robot speed", 0.1, 16, 0.1, "×")) +
    line("Run time", optionNumber("run", "Run time", 0, 3600, 0.1, "s")) +
    line("Collision shapes", toggle("boxes", "Collision shapes")) +
    line("Run", button("run", o.running ? "Pause" : "Play") + button("run-step", "Step"))
  );
}
const collisions = new T.Group();
function drawBoxes() {
  if (!options.boxes) return;
  const names = objectNames();
  while (collisions.children.length < names.length)
    collisions.add(new T.Box3Helper(new T.Box3(), 0xffffff));
  names.forEach((name, i) => collisions.children[i].box.copy(objectGroup(name).box));
  collisions.children.forEach((child, i) => (child.visible = i < names.length));
  renderer.render(collisions, camera);
}

window.onhashchange = route;
route();
// Project only retained triangles for the starting frame. Freeze that fit for
// subsequent orbit gestures, otherwise the scan would breathe as it turns.
function fitScan(scan, points) {
  pose(natural, { w: height, h: height, x: width / 2, y: height / 2 }, scan);
  camera.updateMatrixWorld();
  const clip = new T.Matrix4().multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
  const extents = new T.Box2(),
    v = new T.Vector3();
  for (const i of scan.indices) {
    v.fromArray(points, 3 * i).applyMatrix4(clip);
    extents.expandByPoint(new T.Vector2((v.x * width) / height, v.y));
  }
  const size = extents.getSize(new T.Vector2()),
    mid = extents.getCenter(new T.Vector2());
  const fit = Math.min(1.89 / size.x, 1.49 / size.y);
  scan.zoom *= fit;
  scan.offset = { x: (-mid.x * fit) / 2, y: (mid.y * fit) / 2 + 0.04 };
}

// Additional release controls. Local jobs never contact a service.
function drawingTool() {
  const o = options,
    pictures = (current.pictures ??= []),
    active = pictures[o.picture];
  return (
    line("Model", choose("style", "Drawing model", ["Atlas", "WorldVerse"], o.style)) +
    (feeds.length
      ? line(
          "Hidden camera",
          choose(
            "hiddenCamera",
            "Hidden camera",
            ["None", ...feeds.map((c) => c.name)],
            o.hiddenCamera,
          ),
        )
      : "") +
    line("Simulated", button("draw-view", active ? "Retry" : "Draw this view")) +
    (pictures.length
      ? line(
          "Earlier pictures",
          choose(
            "picture",
            "Earlier pictures",
            [...pictures.map((p, i) => (p.style ? "WorldVerse" : "Atlas") + " " + (i + 1)), "3D"],
            active ? o.picture : pictures.length,
          ),
        )
      : "") +
    (active
      ? line("Rating", choices(["Good", "Bad"], "rate", active.score)) +
        line("Split", optionNumber("split", "Split", 0, 100, 1, "%")) +
        line("", button("draw-back", "Back to 3D"))
      : "")
  );
}
const drawing = () =>
  pro() && !simulation && section === "Draw" && current.pictures?.[options.picture];
function recallDrawing() {
  const pic = current.pictures[options.picture];
  if (pic) {
    orbit = { ...pic.view };
    options.style = pic.style;
    options.hiddenCamera = pic.hidden;
    pause();
    seek(pic.time);
    moved();
  }
  panel();
}
function modelTool() {
  const o = options;
  return (
    line("Enabled", toggle("agent", "Enabled")) +
    (o.agent
      ? line("Run on", choose("host", "Run on", ["Computer", "Cloud"], o.host)) +
        line("Agent", choose("agentType", "Agent", ["Claude Code", "Codex"], o.agentType)) +
        (o.host
          ? ""
          : line(
              "Setup",
              choose("setup", "Setup", ["Kit", "MCP"], o.setup) + button("config", "Open"),
            )) +
        line(
          "Simulated",
          button("agent-job", o.jobActive ? "Stop" : o.started ? "Continue" : "Agree and start"),
        ) +
        (o.jobActive
          ? line(o.host ? "$0.00 of $5" : "Local", button("terminal", "Open terminal")) +
            line("Nudge", button("nudge", "Send"))
          : "")
      : "") +
    (current.versions ?? [])
      .map((v, i) => line("Version " + (i + 1), button("restore-version-" + i, "Restore")))
      .join("")
  );
}
function jobTool() {
  const o = options;
  return (
    line("Job", choose("job", "Job", ["Drive", "Walk", "Pick up"], o.job)) +
    (o.job === 2
      ? line("Object", choose("cargo", "Job object", objectNames().map(titleName), o.cargo))
      : "") +
    line("Set", choices(["Start", "Goal"], "target", o.picking)) +
    line(
      "Route",
      routePoints()
        .map((v) => v.x.toFixed(1) + ", " + v.y.toFixed(1))
        .join(" → ") + " m",
    ) +
    line("Run", button("drive", o.driving ? "Stop" : "Start")) +
    line("Time", optionNumber("run", "Run time", 0, 3600, 0.1, "s")) +
    line("Speed", optionNumber("speed", "Robot speed", 0.1, 16, 0.1, "×")) +
    line(
      "Result",
      o.miss ? button("miss", "Blocked · " + escapeText(o.miss)) : o.done ? "Done" : "—",
    )
  );
}
function routePoints() {
  const o = options;
  return [
    o.from ?? new T.Vector3(1, 0.7, 0),
    ...(o.job === 2 ? [objectGroup(objectNames()[o.cargo]).center.clone().setZ(0)] : []),
    o.goal ?? new T.Vector3(4, 0.7, 0),
  ];
}
function drive() {
  const o = options,
    pts = routePoints(),
    a = pts[0],
    b = pts.at(-1);
  const u = Math.min(o.run / 6, 1);
  const pos =
    pts.length === 2 ? a.lerp(b, u) : u < 0.5 ? a.lerp(pts[1], u * 2) : pts[1].lerp(b, 2 * u - 1);
  robot.position.copy(pos);
  robot.position.z = o.job === 1 ? 0.04 * Math.abs(Math.sin(10 * o.run)) : 0.014;
  robot.rotation.z = Math.atan2(b.y - a.y, b.x - a.x);
  if (!o.driving) return;
  for (const [name, box] of o.obstacles) {
    if (o.job === 2 && name === objectNames()[o.cargo]) continue;

    if (box.min.z < 0.2 && box.distanceToPoint(pos) < 0.12) {
      o.miss = name;
      break;
    }
  }
  if (u >= 1 || o.miss) {
    o.done = true;
    o.driving = false;
    o.running = false;
    panel();
  }
}
function releaseAction(a) {
  const o = options,
    n = Number(a.split("-").at(-1));
  if (a === "draw-view") {
    o.picture =
      current.pictures.push({
        view: { ...orbit },
        style: o.style,
        hidden: o.hiddenCamera,
        time: cursor(),
      }) - 1;
    panel();
  }
  if (a === "draw-back") {
    o.picture = -1;
    panel();
  }
  if (a.startsWith("rate-")) {
    drawing().score = n;
    panel();
  }
  if (a === "config")
    sheet(
      "Simulated",
      line(
        "Setup",
        '<output id="sample-text">' +
          (o.agentType ? "Codex" : "Claude Code") +
          " · " +
          (o.setup ? "MCP" : "Kit") +
          "</output>",
      ) + button("copy-local", "Copy", "", "full"),
    );
  if (a === "agent-job") {
    o.jobActive = !o.jobActive;
    o.started = true;
    panel();
  }
  if (a === "terminal")
    sheet(
      "Simulated",
      line("Agent", o.agentType ? "Codex" : "Claude Code") +
        line("Run", o.host ? "Cloud" : "Computer") +
        line("Nudge", escapeText(o.nudge ?? "—")),
    );
  if (a === "nudge") form("Nudge", "Send", "nudge");
  if (a.startsWith("restore-version-") || a === "discard") {
    const v = current.versions?.[n] ?? {
      points: current.saved ?? simMesh.userData.original,
      angles: current.turns,
    };
    const attr = simMesh.geometry.attributes.position;
    edits.push({ before: attr.array.slice(), turns: { ...turns } });
    attr.array.set(v.points);
    attr.needsUpdate = true;
    turns = { ...v.angles };
    simMesh.geometry.computeBoundingSphere();
    selected = null;
    highlight();
    $(".sim-actions").hidden = false;
    panel();
  }
  if (a === "hide-object") {
    gesture++;
    editObject("posz", selected.center.z < 0 ? selected.center.z + 10 : selected.center.z - 10);
    selected = null;
    highlight();
    panel();
  }
  if (a.startsWith("target-")) {
    o.picking = o.picking === n ? -1 : n;
    panel();
    focusForKeys("#world");
  }
  if (a === "drive") {
    o.driving = !o.driving;
    o.running = o.driving;
    o.done = false;
    o.miss = null;
    o.picking = -1;
    if (o.driving) {
      o.obstacles = objectNames().map((n) => [n, objectGroup(n).box]);
      o.run = 0;
      if (o.robot === 2) o.robot = 0;
    }
    panel();
  }
  if (a === "miss") selectGroup(o.miss);
}
function putTarget(e) {
  const p = floorAt(e);
  if (p) {
    options[options.picking ? "goal" : "from"] = p;
    options.picking = -1;
    options.done = false;
    options.miss = null;
    panel();
  }
}
