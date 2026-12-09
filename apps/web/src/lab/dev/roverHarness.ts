/**
 * Dev-only harness for the rover and pins (not in the production build): one deterministic
 * frame per URL. `?t=<sim seconds>&cam=chase|side|close|hero|top&tier=high|mid|low`.
 * `window.__labRender(t, cam, dt?)` re-renders for frame sequences: with `dt` the springs are
 * stepped from the previous frame instead of settled.
 */
import {
  ACESFilmicToneMapping,
  BackSide,
  Color,
  ConeGeometry,
  DirectionalLight,
  FogExp2,
  Group,
  HemisphereLight,
  IcosahedronGeometry,
  Mesh,
  MeshStandardMaterial,
  PCFShadowMap,
  PerspectiveCamera,
  PMREMGenerator,
  Scene,
  ShaderMaterial,
  SphereGeometry,
  SRGBColorSpace,
  Vector3,
  WebGLRenderer,
} from "three";

import type { Tier } from "../world/contracts";
import { buildPins } from "../world/pins";
import { makePlan, roverAt, type RoverState } from "../world/plan";
import { buildRover, triangleCount } from "../world/rover";
import { buildTerrain } from "../world/terrain";

declare global {
  interface Window {
    __labReady?: boolean;
    __labInfo?: Record<string, unknown>;
    __labRender?: (t: number, cam: string, dt?: number) => void;
  }
}

const params = new URLSearchParams(location.search);
const tier = (params.get("tier") ?? "high") as Tier;
const canvas = document.getElementById("c") as HTMLCanvasElement;
const renderer = new WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
renderer.setSize(innerWidth, innerHeight, false);
renderer.toneMapping = ACESFilmicToneMapping;
renderer.toneMappingExposure = 0.95;
renderer.outputColorSpace = SRGBColorSpace;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = PCFShadowMap;

const sunDir = new Vector3(0.55, 0.32, 0.77).normalize();
const sky = new Mesh(
  new SphereGeometry(4000, 32, 16),
  new ShaderMaterial({
    side: BackSide,
    depthWrite: false,
    uniforms: { uSun: { value: sunDir } },
    vertexShader: `varying vec3 vDir; void main(){ vDir = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }`,
    fragmentShader: `uniform vec3 uSun; varying vec3 vDir;
      void main(){
        float h = vDir.y;
        vec3 zenith = vec3(0.23,0.42,0.72);
        vec3 horizon = vec3(0.86,0.83,0.76);
        vec3 ground = vec3(0.42,0.36,0.27);
        vec3 c = mix(horizon, zenith, pow(clamp(h,0.0,1.0),0.55));
        c = mix(c, ground, smoothstep(0.0,-0.08,h));
        float s = max(dot(vDir,uSun),0.0);
        c += vec3(1.0,0.78,0.5)*(pow(s,8.0)*0.35 + pow(s,900.0)*30.0);
        gl_FragColor = vec4(c,1.0);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`,
  }),
);
const envScene = new Scene();
envScene.add(sky.clone());
const pmrem = new PMREMGenerator(renderer);
const env = pmrem.fromScene(envScene, 0.02).texture;

const scene = new Scene();
scene.environment = env;
scene.environmentIntensity = 1.0;
scene.add(sky);
scene.fog = new FogExp2(new Color("#cdc8bb"), 0.0016);
const sun = new DirectionalLight(new Color("#ffd8a8"), 3.2);
sun.castShadow = tier !== "low";
sun.shadow.mapSize.set(2048, 2048);
sun.shadow.radius = 4;
sun.shadow.bias = -0.0004;
sun.shadow.normalBias = 0.02;
scene.add(sun, sun.target);
scene.add(new HemisphereLight(new Color("#bcd2ee"), new Color("#8a6f45"), 0.5));

const terrain = buildTerrain(tier === "low" ? 220 : 380);
scene.add(terrain);

const plan = makePlan();
const rover = buildRover(tier);
scene.add(rover.object);
const pins = buildPins(plan, tier);
scene.add(pins.object);

// Stand-in broom so a pull reads: a green mound with yellow flecks, rooted at its target.
const bushGeo = new IcosahedronGeometry(0.13, 1);
const bushMat = new MeshStandardMaterial({ color: "#4d6b27", roughness: 0.85, flatShading: true });
const flowerMat = new MeshStandardMaterial({ color: "#e0bb2c", roughness: 0.7, flatShading: true });
const rootMat = new MeshStandardMaterial({ color: "#6d5233", roughness: 0.9 });
function makeBush(): Group {
  const g = new Group();
  for (let i = 0; i < 5; i++) {
    const m = new Mesh(bushGeo, i % 2 ? flowerMat : bushMat);
    m.position.set(Math.cos(i * 2.3) * 0.08, 0.3 + i * 0.1, Math.sin(i * 2.3) * 0.08);
    m.scale.set(0.9 - i * 0.08, 1.1, 0.9 - i * 0.08);
    m.castShadow = true;
    g.add(m);
  }
  const root = new Mesh(new ConeGeometry(0.06, 0.22, 6), rootMat);
  root.rotation.x = Math.PI;
  root.position.y = -0.06;
  g.add(root);
  const stem = new Mesh(new ConeGeometry(0.025, 0.4, 6), rootMat);
  stem.position.y = 0.18;
  g.add(stem);
  return g;
}
const bushes = plan.targets.map(() => {
  const b = makeBush();
  b.visible = false;
  scene.add(b);
  return b;
});

const camera = new PerspectiveCamera(40, innerWidth / innerHeight, 0.05, 6000);
const state = {} as RoverState;
const fwd = new Vector3();
const right = new Vector3();
const look = new Vector3();

function frame(t: number, cam: string, dt?: number) {
  roverAt(plan, t, state);
  const carried = rover.update(state, plan, t, dt ?? 0);
  if (dt === undefined) rover.settle();
  const c2 = dt === undefined ? rover.update(state, plan, t, 0) : carried;
  pins.update(t, t);
  const p = rover.object.position;
  plan.targets.forEach((target, i) => {
    const b = bushes[i];
    if (!b) return;
    const near = Math.hypot(target.x - p.x, target.z - p.z) < 30;
    b.visible = near && t < target.pulledAt - 0.2;
    b.position.set(target.x, target.y, target.z);
    b.rotation.set(0, target.turn, 0);
    b.scale.setScalar(target.scale);
  });
  if (c2) {
    const b = bushes[c2.target];
    if (b) {
      b.visible = true;
      b.position.copy(c2.root);
      b.rotation.set(c2.lean, 0, 0);
      b.scale.setScalar(c2.scale);
    }
  }

  fwd.set(Math.cos(state.heading), 0, -Math.sin(state.heading));
  right.set(Math.sin(state.heading), 0, Math.cos(state.heading));
  const target = state.pull ? plan.targets[state.pull.target] : undefined;
  const side = target ? Math.sign((target.x - p.x) * right.x + (target.z - p.z) * right.z) || 1 : 1;
  camera.fov = 38;
  switch (cam) {
    case "side":
      camera.position
        .copy(p)
        .addScaledVector(right, side * 4.4)
        .addScaledVector(fwd, 0.3);
      camera.position.y += 1.4;
      look.copy(p).addScaledVector(right, side * 0.5);
      look.y += 0.55;
      break;
    case "close":
      camera.position
        .copy(p)
        .addScaledVector(fwd, 2.1)
        .addScaledVector(right, side * 1.9);
      camera.position.y += 1.5;
      look
        .copy(p)
        .addScaledVector(fwd, 0.4)
        .addScaledVector(right, side * 0.4);
      look.y += 0.6;
      break;
    case "hero":
      camera.position.copy(p).addScaledVector(fwd, 2.6).addScaledVector(right, -2.2);
      camera.position.y += 0.9;
      look.copy(p).addScaledVector(fwd, -0.05);
      look.y += 0.5;
      camera.fov = 34;
      break;
    case "top":
      camera.position.set(p.x - 12, p.y + 75, p.z + 62);
      look.set(p.x - 34, p.y, p.z - 4);
      camera.fov = 40;
      break;
    default:
      camera.position.copy(p).addScaledVector(fwd, -3.6).addScaledVector(right, 1.2);
      camera.position.y += 2.0;
      look.copy(p).addScaledVector(fwd, 0.8);
      look.y += 0.4;
  }
  camera.aspect = innerWidth / innerHeight;
  if (camera.aspect < 0.8 && cam !== "top") {
    camera.fov *= 1.5;
  }
  camera.updateProjectionMatrix();
  camera.lookAt(look);
  const r = cam === "top" ? 60 : 4;
  sun.position.copy(cam === "top" ? look : p).addScaledVector(sunDir, 80);
  sun.target.position.copy(cam === "top" ? look : p);
  sun.shadow.camera.left = sun.shadow.camera.bottom = -r;
  sun.shadow.camera.right = sun.shadow.camera.top = r;
  sun.shadow.camera.near = 1;
  sun.shadow.camera.far = 200;
  sun.shadow.camera.updateProjectionMatrix();
  renderer.render(scene, camera);
  window.__labInfo = {
    t,
    phase: state.pull?.phase ?? null,
    carried: c2 ? { target: c2.target, lean: c2.lean } : null,
    triangles: triangleCount(rover.object),
    calls: renderer.info.render.calls,
  };
}

const firstPull = plan.segments.find((s) => s.kind === "pull");
const t = Number(params.get("t") ?? (firstPull ? firstPull.t0 + 1 : 10));
frame(t, params.get("cam") ?? "chase");
window.__labRender = frame;
window.__labInfo = { ...window.__labInfo, firstPull: firstPull?.t0 };
window.__labReady = true;
