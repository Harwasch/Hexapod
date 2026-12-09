import {
  CustomBlending,
  BufferAttribute,
  BufferGeometry,
  CylinderGeometry,
  Group,
  InstancedMesh,
  Matrix4,
  MeshStandardMaterial,
  OneFactor,
  OneMinusSrcAlphaFactor,
  Points,
  Quaternion,
  ShaderMaterial,
  SphereGeometry,
  Vector2,
  Vector3,
} from "three";

import type { Pins, Tier } from "./contracts";
import type { Plan } from "./plan";

/** Pin geometry: a slim stake with a small pink head. */
export const PIN = { height: 0.55, pop: 0.35 } as const;

/** Scale of a pin `age` seconds after its plant came out: a short ease-out with a slight overshoot. */
export function pinScale(age: number): number {
  if (!(age >= 0)) return 0;
  const u = Math.min(1, age / PIN.pop);
  const c = 1.9;
  return 1 + (c + 1) * (u - 1) ** 3 + c * (u - 1) ** 2;
}

const vertex = /* glsl */ `
  attribute float aBorn;
  attribute float aSeed;
  uniform float uT;
  uniform float uClock;
  uniform float uSize;
  uniform float uScale;
  varying float vAlpha;
  void main() {
    float age = uT - aBorn;
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    if (age < 0.0) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      gl_PointSize = 0.0;
      vAlpha = 0.0;
      return;
    }
    float pop = smoothstep(0.0, 0.35, age);
    float flash = exp(-age * 2.2);
    float pulse = 0.82 + 0.18 * sin(uClock * 2.1 + aSeed * 6.283);
    float dist = max(-mv.z, 0.1);
    float px = uSize * uScale / dist * (pop + flash * 1.6);
    // Far away the glow stays a few pixels wide: a field of points of light from the air.
    gl_PointSize = clamp(px, 4.5 * pop, 48.0);
    vAlpha = pulse * (0.75 + flash) * pop * mix(1.0, 1.25, smoothstep(30.0, 300.0, dist));
    gl_Position = projectionMatrix * mv;
  }
`;

const fragment = /* glsl */ `
  uniform vec3 uColor;
  varying float vAlpha;
  void main() {
    vec2 p = gl_PointCoord * 2.0 - 1.0;
    float r2 = dot(p, p);
    if (r2 > 1.0) discard;
    float core = exp(-r2 * 14.0);
    float halo = exp(-r2 * 3.5) * (1.0 - r2);
    // Premultiplied: the core covers what is behind it, so the light stays pink over golden
    // grass; the halo mostly adds, a soft glow.
    vec3 c = uColor * (halo * 0.85 + core * 0.8) + vec3(1.0, 0.82, 0.9) * core * 0.25;
    float cover = clamp(core * 0.9 + halo * 0.35, 0.0, 1.0);
    gl_FragColor = vec4(c * vAlpha, cover * min(vAlpha, 1.0));
    #include <colorspace_fragment>
  }
`;

export function buildPins(plan: Plan, tier: Tier): Pins {
  const n = plan.targets.length;
  const object = new Group();
  object.name = "pins";
  const segs = tier === "low" ? 4 : 6;
  const stake = new CylinderGeometry(0.006, 0.008, PIN.height, segs);
  stake.translate(0, PIN.height / 2, 0);
  const head = new SphereGeometry(0.028, tier === "low" ? 6 : 10, tier === "low" ? 4 : 8);
  head.translate(0, PIN.height + 0.012, 0);
  const stakes = new InstancedMesh(
    stake,
    new MeshStandardMaterial({ color: "#d9d6cf", roughness: 0.35, metalness: 0.7 }),
    n,
  );
  const heads = new InstancedMesh(
    head,
    new MeshStandardMaterial({
      color: "#ff3d8b",
      emissive: "#ff3d8b",
      emissiveIntensity: 1.4,
      roughness: 0.35,
    }),
    n,
  );
  stakes.castShadow = tier !== "low";
  for (const mesh of [stakes, heads]) {
    mesh.frustumCulled = false;
    object.add(mesh);
  }

  const positions = new Float32Array(n * 3);
  const born = new Float32Array(n);
  const seeds = new Float32Array(n);
  plan.targets.forEach((target, i) => {
    positions.set([target.x, target.y + PIN.height + 0.02, target.z], i * 3);
    born[i] = Number.isFinite(target.pulledAt) ? target.pulledAt : 1e9;
    seeds[i] = (Math.sin(i * 12.9898) * 43758.5453) % 1;
  });
  const glowGeo = new BufferGeometry();
  glowGeo.setAttribute("position", new BufferAttribute(positions, 3));
  glowGeo.setAttribute("aBorn", new BufferAttribute(born, 1));
  glowGeo.setAttribute("aSeed", new BufferAttribute(seeds, 1));
  const uniforms = {
    uT: { value: 0 },
    uClock: { value: 0 },
    uSize: { value: tier === "low" ? 0.4 : 0.45 },
    uScale: { value: 500 },
    uColor: { value: new Vector3(1, 0.24, 0.545) },
  };
  const glow = new Points(
    glowGeo,
    new ShaderMaterial({
      uniforms,
      vertexShader: vertex,
      fragmentShader: fragment,
      blending: CustomBlending,
      blendSrc: OneFactor,
      blendDst: OneMinusSrcAlphaFactor,
      transparent: true,
      depthWrite: false,
    }),
  );
  glow.frustumCulled = false;
  glow.renderOrder = 10;
  glow.name = "pin-glow";
  const size = new Vector2();
  glow.onBeforeRender = (renderer, _scene, camera) => {
    renderer.getDrawingBufferSize(size);
    uniforms.uScale.value = size.y * 0.5 * (camera.projectionMatrix.elements[5] ?? 1);
  };
  object.add(glow);

  const m = new Matrix4();
  const q = new Quaternion();
  const p = new Vector3();
  const s = new Vector3();
  const tilt = new Quaternion();
  const axis = new Vector3();
  let lastT = Number.NaN;

  function update(t: number, clock: number) {
    uniforms.uT.value = t;
    uniforms.uClock.value = clock;
    if (t === lastT) return;
    lastT = t;
    let visible = 0;
    plan.targets.forEach((target, i) => {
      const k = pinScale(t - target.pulledAt);
      if (k > 0) visible++;
      // A slight, fixed lean per pin: hand-driven stakes are never quite plumb.
      const seed = seeds[i] ?? 0;
      axis.set(Math.cos(seed * 40), 0, Math.sin(seed * 40));
      tilt.setFromAxisAngle(axis, 0.06 * seed);
      q.copy(tilt);
      p.set(target.x, target.y - 0.04, target.z);
      s.set(k, k, k);
      m.compose(p, q, s);
      stakes.setMatrixAt(i, m);
      heads.setMatrixAt(i, m);
    });
    stakes.instanceMatrix.needsUpdate = true;
    heads.instanceMatrix.needsUpdate = true;
    stakes.visible = heads.visible = visible > 0;
  }
  update(0, 0);

  return { object, update };
}
