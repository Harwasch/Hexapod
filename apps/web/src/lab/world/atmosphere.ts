/**
 * The air: one morning sun, a sky dome, and exponential height fog with sun in-scattering that
 * every material shares. The sky and the fog are written from the same constants and the same
 * GLSL, so the horizon and the haze on distant ridges are one colour.
 *
 * Colours here are linear (scene-referred) and go through ACES like everything else.
 */
import { BackSide, Color, ShaderChunk, ShaderMaterial, Vector3 } from "three";

/**
 * Golden hour: a summer sun about 16 degrees up in the west-north-west, raking across the
 * south-facing slope. The story looks north and west along the rows, so the chase starts into
 * the light (backlit grass, rims on the robot), the pull and the aerials are side-lit, and the
 * chase's end turns to face away from it.
 */
export const SUN_DIR = new Vector3(-0.92, 0.285, -0.27).normalize();
/** Direct sun colour (multiplied by the light's intensity): low, so deeper gold. */
export const SUN_COLOR = new Color(1.0, 0.68, 0.4);
export const SUN_INTENSITY = 5.0;
/** Haze away from the sun (warm grey: low light through dry-season dust), and the glow toward it. */
const HAZE = new Color(0.55, 0.54, 0.53);
const SUN_HAZE = new Color(1.0, 0.56, 0.18);
const ZENITH = new Color(0.04, 0.15, 0.5);
const HORIZON = new Color(0.31, 0.48, 0.74);
/** The warm glow low around a morning sun: gold, not white, so the sky there doesn't go grey. */
const GLOW = new Color(1.15, 0.82, 0.46);
/** The wide brightening around it, pale gold at this hour, so blue turns pale before gold. */
const BRIGHT = new Color(0.93, 0.8, 0.6);
/** Sunlit golden grass seen from above: the bounce in the environment map's lower half. */
const GROUND = new Color(0.36, 0.25, 0.1);

/** A warm band low all round the sky, strongest under the sun: the hour after sunrise. */
const DAWN = new Color(0.96, 0.78, 0.6);
/**
 * Aerial perspective: light scattered in by the air itself, whatever the height, blue away
 * from the sun. Extinction per metre is chromatic (blue goes first), so distance cools and
 * flattens a ridge before it fades it.
 */
const AIR = new Color(0.38, 0.48, 0.66);
const AIR_BETA = new Vector3(0.00018, 0.00026, 0.00042);

/** The name of the object the contact shade hangs from (the robot's body centre). */
export const CONTACT_OCCLUDER = "contact-occluder";

/** Fog density at the base height (per metre) and how fast it thins with height (per metre). */
export const FOG_DENSITY = 0.00038;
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
const vec3 LAB_GLOW = ${vec3(GLOW)};
const vec3 LAB_BRIGHT = ${vec3(BRIGHT)};
const vec3 LAB_DAWN = ${vec3(DAWN)};
const vec3 LAB_AIR = ${vec3(AIR)};
const vec3 LAB_AIR_BETA = ${vec3(AIR_BETA)};
const float LAB_FOG_BASE = ${FOG_DENSITY.toFixed(6)};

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
  return LAB_HAZE * (1.0 - 0.35 * pow(s, 3.0)) + LAB_SUN_HAZE * (pow(s, 3.0) * 0.36 + pow(s, 12.0) * 0.55 + pow(s, 64.0) * 0.75);
}

/** Air light along a view direction: sky blue, warming toward the sun. */
vec3 labAirColor(vec3 dir) {
  float s = max(dot(dir, LAB_SUN_DIR), 0.0);
  return LAB_AIR + LAB_SUN_HAZE * (pow(s, 4.0) * 0.22 + pow(s, 16.0) * 0.3);
}

/** The sky in a direction, seen from height y0 (no sun disc): gradient, then the same fog. */
vec3 labSkyColor(vec3 d, float y0, float density) {
  float s = max(dot(d, LAB_SUN_DIR), 0.0);
  float h = max(d.y, 0.0);
  vec3 sky = mix(LAB_HORIZON, LAB_ZENITH, pow(h, 0.5));
  // Mie glow: a gold that replaces the blue around the sun (adding orange to blue made grey),
  // strongest low in the sky, so overhead stays clear blue even looking sunward.
  float low = 1.0 - smoothstep(0.0, 0.75, h);
  // The low sky on the sun's side is warm and pale (blue mixed into the gold haze read lavender).
  sky = mix(sky, LAB_BRIGHT, pow(s, 4.0) * low * low * 0.6);
  sky = mix(sky, LAB_BRIGHT, pow(s, 28.0) * 0.5 * (0.35 + 0.65 * low));
  // At this hour the wide halo is gold, not white: the low sun lights the dust it shines through.
  sky = mix(sky, LAB_GLOW * 0.85, pow(s, 12.0) * 0.4 * low);
  sky = mix(sky, LAB_GLOW, clamp(pow(s, 90.0) * (0.35 + 0.45 * low) + pow(s, 320.0) * 0.45, 0.0, 1.0));
  sky += LAB_SUN_HAZE * pow(s, 200.0) * 0.6;
  // The low warm band, then the air's own blue haze down to the horizon (the same light the
  // far ridges fade into).
  sky = mix(sky, LAB_DAWN, exp(-h * 7.0) * (0.22 + 0.4 * pow(s, 2.0)));
  sky = mix(sky, labAirColor(d), exp(-h * 16.0) * 0.55);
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
  vec3 ray = p - cam;
  float dist = length(ray);
  vec3 dir = ray / max(dist, 1e-4);
  // Aerial perspective first, scaled with the haze the story asks for. It starts past the
  // first 250 m, so the subject keeps its colour and only the far ridges cool, and it thins
  // with the camera's height (the haze lies low: an aerial looks down through less of it).
  float air = max(dist - 250.0, 0.0) * exp(-max(cam.y, 0.0) * 0.004) * (density / LAB_FOG_BASE);
  vec3 through = exp(-LAB_AIR_BETA * air);
  color = color * through + labAirColor(dir) * (1.0 - through);
  color = mix(color, labFogColor(dir), labFogAmount(cam, p, density));
  float edge = smoothstep(900.0, 1260.0, max(abs(p.x), abs(p.z)));
  return mix(color, labSkyColor(dir, cam.y, density), edge);
}
#endif
`;

/**
 * Contact shade under the one subject that needs it (the robot): the sky a point sees past a
 * disc of radius A hung `fogColor.y - p.y` above it, so the ground and the grass under the
 * body darken and anything at or above the body does not.
 *
 * fogColor is not a colour here. The shaders never used it (labFogColor replaced it), and three
 * uploads it to every fogged material, the grass, oaks and robot included: the stage writes the
 * occluder's world position into scene.fog.color each frame (y far below when there is none).
 */
const CONTACT = /* glsl */ `
float labContact(vec3 p, vec3 c) {
  const float A2 = 0.28 * 0.28;
  vec3 q = c - p;
  float d2 = dot(q.xz, q.xz);
  float occ = A2 / (A2 + q.y * q.y + d2) * smoothstep(0.02, 0.1, q.y);
  return 1.0 - 0.8 * occ * (1.0 - smoothstep(0.36, 1.44, d2));
}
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
${CONTACT}
#endif
`;
// Fog is applied in linear HDR, before tone mapping, the way the sky mixes it.
const FOG_BEFORE_TONEMAPPING = `
#ifdef USE_FOG
{
  gl_FragColor.rgb *= labContact(vFogWorld, fogColor);
  gl_FragColor.rgb = labApplyFog(gl_FragColor.rgb, cameraPosition, vFogWorld, fogDensity);
}
#endif
`;
/**
 * The grade, after the tone curve and in every material, so it costs no pass: a touch less
 * saturation (ACES pushes yellows toward orange), a faint lifted black, cool shadows, and warm
 * mid-tones that fade out before the near-whites (the robot's shell), which stay neutral.
 */
const GRADE = /* glsl */ `
#if defined( TONE_MAPPING )
{
  vec3 c = clamp(gl_FragColor.rgb, 0.0, 1.0);
  float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
  c = mix(vec3(l), c, 0.96);
  c = c * 0.994 + 0.004;
  float shade = 1.0 - smoothstep(0.0, 0.3, l);
  float mids = smoothstep(0.12, 0.45, l) * (1.0 - smoothstep(0.62, 0.9, l));
  c += vec3(-0.005, 0.0, 0.01) * shade;
  c *= mix(vec3(1.0), vec3(1.035, 1.0, 0.94), mids);
  gl_FragColor.rgb = c;
}
#endif
`;

const PATCHED = [
  "fog_pars_vertex",
  "fog_vertex",
  "fog_pars_fragment",
  "fog_fragment",
  "tonemapping_fragment",
  "shadowmap_pars_fragment",
] as const;

/**
 * The shadow map follows the camera's subject and is re-aimed in steps: at its edge, shadows
 * would switch on and off with each step. They fade out over the outer tenth of it instead.
 */
const SHADOW_EDGE = `
float labShadowEdge(vec2 uv) {
  vec2 e = min(uv, 1.0 - uv);
  return smoothstep(0.0, 0.1, min(e.x, e.y));
}
`;
function fadeShadowEdges(chunk: string): string {
  const pcf = chunk.indexOf("SHADOWMAP_TYPE_PCF )");
  const ret = "return mix( 1.0, shadow, shadowIntensity );";
  const at = chunk.indexOf(ret, pcf);
  if (pcf < 0 || at < 0) return chunk;
  return (
    SHADOW_EDGE +
    chunk.slice(0, at) +
    "return mix( 1.0, shadow, shadowIntensity * labShadowEdge( shadowCoord.xy ) );" +
    chunk.slice(at + ret.length)
  );
}
/**
 * three's PCF takes 5 Vogel-disk taps turned per pixel by interleaved gradient noise: with so
 * few taps a penumbra reads as a fixed screen-space stipple. More taps (high tier) halve its
 * contrast for a few texture reads on shadow receivers only.
 */
function widenShadowTaps(chunk: string, taps: number): string {
  const start = chunk.indexOf(
    "shadow = (\n",
    chunk.indexOf("interleavedGradientNoise( gl_FragCoord.xy )"),
  );
  const end = chunk.indexOf(") * 0.2;", start);
  if (
    taps === 5 ||
    start < 0 ||
    end < 0 ||
    !chunk.slice(start, end).includes("vogelDiskSample( 4, 5, phi )")
  ) {
    return chunk;
  }
  const loop = `shadow = 0.0;
				for ( int i = 0; i < ${taps}; i ++ ) {
					shadow += texture( shadowMap, vec3( shadowCoord.xy + vogelDiskSample( i, ${taps}, phi ) * radius, shadowCoord.z ) );
				}
				shadow *= ${(1 / taps).toFixed(6)};`;
  return chunk.slice(0, start) + loop + chunk.slice(end + ") * 0.2;".length);
}
type Patched = (typeof PATCHED)[number];

let patches = 0;
let originals: Record<Patched, string> | null = null;

/**
 * Replaces three's distance fog with the lab's height fog in every material compiled after
 * this. Counted, so two stages on one page share it (the first one's shadow taps win); the
 * returned function undoes it.
 */
export function patchFogChunks(shadowTaps = 5): () => void {
  const chunks = ShaderChunk as unknown as Record<Patched, string>;
  if (patches++ === 0) {
    originals = Object.fromEntries(PATCHED.map((k) => [k, chunks[k]])) as Record<Patched, string>;
    chunks.fog_pars_vertex = FOG_PARS_VERTEX;
    chunks.fog_vertex = FOG_VERTEX;
    chunks.fog_pars_fragment = FOG_PARS_FRAGMENT;
    chunks.fog_fragment = "";
    chunks.tonemapping_fragment = FOG_BEFORE_TONEMAPPING + originals.tonemapping_fragment + GRADE;
    chunks.shadowmap_pars_fragment = fadeShadowEdges(
      widenShadowTaps(originals.shadowmap_pars_fragment, shadowTaps),
    );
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
    col = mix(col, vec3(0.92, 0.9, 0.87) + LAB_SUN_HAZE * pow(s, 6.0) * 0.25, wisp * 0.28 * (1.0 - 0.6 * pow(s, 8.0)));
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
