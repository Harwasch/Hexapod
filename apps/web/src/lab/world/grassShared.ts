/**
 * What the near blades (grass.ts) and the far cards (grassCards.ts) share: the baked area, the
 * camera-following grid's hash and height lookup, and the light on dry grass (sheen along the
 * blades, light through them, and the wind's gusts rolling across the field as colour).
 */
import { Vector3 } from "three";

/** The baked area: heights and colour for the grass, around the work. */
export const AREA = { x0: -340, z0: -300, size: 680 } as const;
export const HEIGHT_RES = 1024;
export const TINT_RES = 256;

/** Shared by every grass draw: the density the quality ladder allows (eased, see grass.ts). */
export const densityUniform = { value: 1 };
/** Where the grids are centred (the camera, set every frame). */
export const eyeUniform = { value: new Vector3(0, 40, 200) };

/**
 * Where the far cards stand, for the ground under them (ground.ts): near and far fades (m), and
 * the view elevation (sine) over which they lie down. All zero where a tier has no cards.
 */
export const carpetUniform = { value: [0, 0, 0, 0] as number[] };
export const carpetElevation = { value: [0.2, 0.42] as number[] };

/** Vertex helpers: needs uLabArea (x0, z0, texels per metre, texels per side) and uLabHeight. */
export const GRID_GLSL = /* glsl */ `
uniform vec4 uLabArea;
uniform sampler2D uLabHeight;
uniform sampler2D uLabTint;
uvec3 labPcg(uvec3 v) {
  v = v * 1664525u + 1013904223u;
  v.x += v.y * v.z; v.y += v.z * v.x; v.z += v.x * v.y;
  v ^= v >> 16u;
  v.x += v.y * v.z; v.y += v.z * v.x; v.z += v.x * v.y;
  return v;
}
float labHeightAt(vec2 xz) {
  vec2 t = (xz - uLabArea.xy) * uLabArea.z - 0.5;
  vec2 f = fract(t);
  ivec2 i = ivec2(floor(t));
  ivec2 last = ivec2(int(uLabArea.w) - 1);
  ivec2 i0 = clamp(i, ivec2(0), last);
  ivec2 i1 = clamp(i + 1, ivec2(0), last);
  float a = texelFetch(uLabHeight, i0, 0).r;
  float b = texelFetch(uLabHeight, ivec2(i1.x, i0.y), 0).r;
  float c = texelFetch(uLabHeight, ivec2(i0.x, i1.y), 0).r;
  float d = texelFetch(uLabHeight, i1, 0).r;
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
`;

/**
 * Light on a field of dry blades at world point p, seen along view (camera to p, normalised).
 * Needs WIND_GLSL and LAB_GLSL.
 *
 * labGust: 0..1, the wind's gust at p; brighter where it presses the blades over, so its bands
 * roll across the field as they do across a real one.
 * labSheen: anisotropic highlight of blades standing along the wind-bent stem (Kajiya-Kay): a
 * dry stem is a cylinder, so the sun glints off it in a band, not a spot.
 */
export const LIGHT_GLSL = /* glsl */ `
#ifndef LAB_GRASS_LIGHT
#define LAB_GRASS_LIGHT
float labGust(vec2 p) {
  vec2 w = labWind(p);
  return clamp((length(w) - 0.06) / 0.32, 0.0, 1.0);
}
float labSheen(vec2 p, vec3 view) {
  vec2 w = labWind(p);
  vec3 stem = normalize(vec3(w.x * 1.4, 1.0, w.y * 1.4));
  vec3 h = normalize(LAB_SUN_DIR - view);
  float th = dot(stem, h);
  float s = sqrt(max(1.0 - th * th, 0.0));
  // Seen from the shaded side, a stem only glints at its rim.
  return pow(s, 24.0) * (0.35 + 0.65 * max(dot(-view, LAB_SUN_DIR) * 0.5 + 0.5, 0.0));
}
#endif
`;
