/**
 * One wind for the whole hillside: rolling gusts that cross the slope in bands, and flutter on
 * top. Every animated material shares the same `uTime` uniform object, so World.update sets it
 * once.
 */
export const wind = { uTime: { value: 0 } };

export const WIND_GLSL = /* glsl */ `
#ifndef LAB_WIND
#define LAB_WIND
uniform float uTime;
const vec2 LAB_WIND_DIR = vec2(0.94, -0.34);
/** Horizontal offset per metre of height, for a plant rooted at p (world xz). */
vec2 labWind(vec2 p) {
  vec2 side = vec2(-LAB_WIND_DIR.y, LAB_WIND_DIR.x);
  float along = dot(p, LAB_WIND_DIR);
  float across = dot(p, side);
  float gust = sin(along * 0.085 - uTime * 1.6 + sin(across * 0.045) * 1.7) * 0.5 + 0.5;
  float envelope = sin(along * 0.021 - uTime * 0.37 + across * 0.016) * 0.5 + 0.5;
  gust = gust * gust * (0.3 + 0.7 * envelope);
  float flutter = sin(uTime * 5.3 + p.x * 1.9 + p.y * 2.7) + 0.5 * sin(uTime * 8.7 + p.x * 4.3 - p.y * 3.1);
  return LAB_WIND_DIR * (0.06 + 0.32 * gust + flutter * 0.018) + side * flutter * 0.03;
}
#endif
`;
