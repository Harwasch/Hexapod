/**
 * The air: one morning sun, a sky dome, and exponential height fog with sun in-scattering that
 * every material shares. The sky and the fog are written from the same constants and the same
 * GLSL, so the horizon and the haze on distant ridges are one colour.
 *
 * Colours here are linear (scene-referred) and go through ACES like everything else.
 */
import { BackSide, Color, ShaderChunk, ShaderMaterial, Vector3 } from "three";

/** Low morning sun from the east-south-east, raking across the south-facing slope. */
export const SUN_DIR = new Vector3(0.88, 0.4, 0.24).normalize();
/** Direct sun colour (multiplied by the light's intensity). */
export const SUN_COLOR = new Color(1.0, 0.78, 0.56);
export const SUN_INTENSITY = 3.9;
/** Haze away from the sun, and the warm glow added toward it. */
const HAZE = new Color(0.5, 0.53, 0.55);
const SUN_HAZE = new Color(0.85, 0.55, 0.28);
const ZENITH = new Color(0.075, 0.2, 0.52);
const HORIZON = new Color(0.36, 0.5, 0.68);
/** Sunlit golden grass seen from above: the bounce in the environment map's lower half. */
const GROUND = new Color(0.36, 0.25, 0.1);

/** Fog density at the base height (per metre) and how fast it thins with height (per metre). */
export const FOG_DENSITY = 0.0005;
const FOG_FALLOFF = 0.0105;
/** The fog colour three keeps in scene.fog; the shaders use labFogColor instead. */
export const FOG_COLOR = HAZE.clone();

const vec3 = (v: { r: number; g: number; b: number } | Vector3) =>
  v instanceof Vector3
    ? `vec3(${v.x.toFixed(5)}, ${v.y.toFixed(5)}, ${v.z.toFixed(5)})`
    : `vec3(${v.r.toFixed(5)}, ${v.g.toFixed(5)}, ${v.b.toFixed(5)})`;

/**
 * Shared GLSL: constants, a cheap 3D value noise, and the fog. Guarded so a material that
 * includes it next to the fog chunk compiles once.
 */
export const LAB_GLSL = /* glsl */ `
#ifndef LAB_COMMON
#define LAB_COMMON
const vec3 LAB_SUN_DIR = ${vec3(SUN_DIR)};
const vec3 LAB_SUN_COLOR = ${vec3(SUN_COLOR)};
const vec3 LAB_HAZE = ${vec3(HAZE)};
const vec3 LAB_SUN_HAZE = ${vec3(SUN_HAZE)};
const float LAB_FALLOFF = ${FOG_FALLOFF.toFixed(5)};
const vec3 LAB_ZENITH = ${vec3(ZENITH)};
const vec3 LAB_HORIZON = ${vec3(HORIZON)};

float labHash(vec3 p) {
  p = fract(p * 0.3183099 + 0.1);
  p *= 17.0;
  return fract(p.x * p.y * p.z * (p.x + p.y + p.z));
}
float labNoise(vec3 x) {
  vec3 i = floor(x);
  vec3 f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(mix(labHash(i), labHash(i + vec3(1, 0, 0)), f.x),
        mix(labHash(i + vec3(0, 1, 0)), labHash(i + vec3(1, 1, 0)), f.x), f.y),
    mix(mix(labHash(i + vec3(0, 0, 1)), labHash(i + vec3(1, 0, 1)), f.x),
        mix(labHash(i + vec3(0, 1, 1)), labHash(i + vec3(1, 1, 1)), f.x), f.y),
    f.z);
}

/** In-scattered light along a view direction: haze, warmer and brighter toward the sun. */
vec3 labFogColor(vec3 dir) {
  float s = max(dot(dir, LAB_SUN_DIR), 0.0);
  return LAB_HAZE + LAB_SUN_HAZE * (pow(s, 8.0) * 0.4 + pow(s, 48.0) * 0.7);
}

/** The sky in a direction, seen from height y0 (no sun disc): gradient, then the same fog. */
vec3 labSkyColor(vec3 d, float y0, float density) {
  float s = max(dot(d, LAB_SUN_DIR), 0.0);
  float h = max(d.y, 0.0);
  vec3 sky = mix(LAB_HORIZON, LAB_ZENITH, pow(h, 0.55));
  sky += LAB_SUN_HAZE * (pow(s, 6.0) * 0.16 + pow(s, 32.0) * 0.3);
  // Height fog integrated to infinity along the view ray.
  float depth = density * exp(-LAB_FALLOFF * y0) / (LAB_FALLOFF * max(d.y, 1e-4));
  return mix(sky, labFogColor(d), 1.0 - exp(-depth));
}

/** Exponential height fog integrated along the ray from the camera to a point. */
float labFogAmount(vec3 cam, vec3 p, float density) {
  vec3 d = p - cam;
  float dist = length(d);
  float k = LAB_FALLOFF * d.y;
  float shape = abs(k) > 1e-4 ? (1.0 - exp(-k)) / k : 1.0;
  float depth = density * exp(-LAB_FALLOFF * cam.y) * dist * shape;
  return 1.0 - exp(-depth);
}

/** Fog, then the last stretch before the terrain's edge (1.3 km out) fades into the sky. */
vec3 labApplyFog(vec3 color, vec3 cam, vec3 p, float density) {
  vec3 dir = normalize(p - cam);
  color = mix(color, labFogColor(dir), labFogAmount(cam, p, density));
  float edge = smoothstep(900.0, 1260.0, max(abs(p.x), abs(p.z)));
  return mix(color, labSkyColor(dir, cam.y, density), edge);
}
#endif
`;

const FOG_PARS_VERTEX = `
#ifdef USE_FOG
varying vec3 vFogWorld;
#endif
`;
// The inverse of a rigid view matrix is its transpose: world position from mvPosition, which
// already includes instancing and any vertex animation done before project_vertex.
const FOG_VERTEX = `
#ifdef USE_FOG
vFogWorld = transpose(mat3(viewMatrix)) * (mvPosition.xyz - viewMatrix[3].xyz);
#endif
`;
const FOG_PARS_FRAGMENT = `
#ifdef USE_FOG
uniform vec3 fogColor;
uniform float fogDensity;
varying vec3 vFogWorld;
${LAB_GLSL}
#endif
`;
// Fog is applied in linear HDR, before tone mapping, the way the sky mixes it.
const FOG_BEFORE_TONEMAPPING = `
#ifdef USE_FOG
{
  gl_FragColor.rgb = labApplyFog(gl_FragColor.rgb, cameraPosition, vFogWorld, fogDensity);
}
#endif
`;

const PATCHED = [
  "fog_pars_vertex",
  "fog_vertex",
  "fog_pars_fragment",
  "fog_fragment",
  "tonemapping_fragment",
] as const;
type Patched = (typeof PATCHED)[number];

let patches = 0;
let originals: Record<Patched, string> | null = null;

/**
 * Replaces three's distance fog with the lab's height fog in every material compiled after
 * this. Counted, so two stages on one page share it; the returned function undoes it.
 */
export function patchFogChunks(): () => void {
  const chunks = ShaderChunk as unknown as Record<Patched, string>;
  if (patches++ === 0) {
    originals = Object.fromEntries(PATCHED.map((k) => [k, chunks[k]])) as Record<Patched, string>;
    chunks.fog_pars_vertex = FOG_PARS_VERTEX;
    chunks.fog_vertex = FOG_VERTEX;
    chunks.fog_pars_fragment = FOG_PARS_FRAGMENT;
    chunks.fog_fragment = "";
    chunks.tonemapping_fragment = FOG_BEFORE_TONEMAPPING + originals.tonemapping_fragment;
  }
  let undone = false;
  return () => {
    if (undone) return;
    undone = true;
    if (--patches === 0 && originals) {
      Object.assign(chunks, originals);
      originals = null;
    }
  };
}

const SKY_VERTEX = /* glsl */ `
varying vec3 vLabDir;
void main() {
  vec4 world = modelMatrix * vec4(position, 1.0);
  vLabDir = world.xyz - cameraPosition;
  gl_Position = projectionMatrix * viewMatrix * world;
  gl_Position.z = gl_Position.w;
}
`;

const SKY_FRAGMENT = /* glsl */ `
uniform float uDensity;
uniform float uEnv;
varying vec3 vLabDir;
${LAB_GLSL}
const vec3 LAB_GROUND = ${vec3(GROUND)};

void main() {
  vec3 d = normalize(vLabDir);
  // The environment map is rendered from the origin; light it as if from the slope.
  float y0 = uEnv > 0.5 ? 30.0 : cameraPosition.y;
  float c = dot(d, LAB_SUN_DIR);
  float s = max(c, 0.0);
  vec3 col = labSkyColor(d, y0, uDensity);
  if (uEnv > 0.5) {
    col = mix(col, LAB_GROUND, smoothstep(0.0, -0.3, d.y));
  } else {
    // Thin high cirrus, streaked along the wind, gone well above the horizon so the horizon
    // still meets the fog exactly.
    vec2 plane = d.xz / (d.y + 0.08);
    vec2 streak = vec2(plane.x * 0.9 + plane.y * 0.35, plane.y * 2.6 - plane.x * 0.8);
    float wisp = labNoise(vec3(streak * 1.3, 0.5)) * 0.6 + labNoise(vec3(streak * 3.4, 2.5)) * 0.4;
    wisp = smoothstep(0.52, 0.9, wisp) * smoothstep(0.06, 0.3, d.y) * (1.0 - smoothstep(0.7, 1.0, d.y));
    col = mix(col, vec3(0.95, 0.92, 0.88) + LAB_SUN_HAZE * pow(s, 6.0) * 0.8, wisp * 0.32);
    // The disc (about 1.2 degrees across) and a tight corona: the only glow in the frame.
    float disc = smoothstep(0.99975, 0.99984, c);
    col += LAB_SUN_COLOR * (disc * 60.0 + pow(s, 2400.0) * 7.0 + pow(s, 320.0) * 0.8);
  }
  gl_FragColor = vec4(col, 1.0);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
  if (uEnv < 0.5) {
    // Dither the gradient: 8-bit banding is the first thing a big sky shows.
    gl_FragColor.rgb += (labHash(vec3(gl_FragCoord.xy, 3.7)) - 0.5) / 255.0;
  }
}
`;

/** The sky. `env` renders the version baked into the environment map: no disc, a warm ground. */
export function createSkyMaterial(env: boolean): ShaderMaterial {
  return new ShaderMaterial({
    name: env ? "lab-sky-env" : "lab-sky",
    uniforms: { uDensity: { value: FOG_DENSITY }, uEnv: { value: env ? 1 : 0 } },
    vertexShader: SKY_VERTEX,
    fragmentShader: SKY_FRAGMENT,
    side: BackSide,
    depthWrite: false,
    depthTest: false,
    fog: false,
  });
}
