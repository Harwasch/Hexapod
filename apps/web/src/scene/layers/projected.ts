import * as T from "three";
import type { Cutaway } from "../cutaway";
import { LIVE_FAR, LIVE_NEAR, LIVE_SLOTS } from "./liveLens";
import { EDGE, FAR, NEAR, OCCLUDED, OCCLUDED_SHARE } from "./projector";

/**
 * Projective texturing for one surface cell: the fragment shader projects its
 * world point into each of at most SLOTS photos, rejects points behind the
 * photo's own LiDAR depth, and blends the photos weighted by the detail each
 * puts there (projector.ts `density`) to the 4th power, so the sharpest photo
 * dominates and neighbours only blend near image borders. Uncovered surface
 * shows as shaded grey, like Shape.
 *
 * Why shader projection rather than baked atlases: the ARKit mesh has no UVs
 * and revises every couple of seconds, so a bake would re-unwrap and re-render
 * on every revision. Projection keeps every photo at full resolution, costs
 * nothing when a chunk revises (same photos, new triangles) and when a sharper
 * photo arrives (rebind uniforms). The cost is bounded per fragment: SLOTS
 * projections and 2 × SLOTS texture reads, in uniform control flow.
 */
export const SLOTS = 6;

export interface Slot {
  map: T.Texture;
  depth: T.Texture;
  view: T.Matrix4;
  k: readonly [number, number, number, number];
  /** Pixels along the sensor's u axis of the bound map. */
  pixels: number;
  sharp: number;
  /** Clockwise quarter turns of the stored image from the sensor frame. */
  turn: number;
  /** Live feeds have radial distortion. */
  radial?: T.Vector4;
  /** 0..1 while it fades in or out over what else is there. Negative: never see-through. */
  opacity?: number;
}

const blank = new T.DataTexture(new Uint8Array([128, 128, 128, 255]), 1, 1);
blank.needsUpdate = true;
const noDepth = new T.DataTexture(new Float32Array([0]), 1, 1, T.RedFormat, T.FloatType);
noDepth.needsUpdate = true;

const f = (v: number) => v.toFixed(4);
const slot = (i: number) => `
  {
    vec4 info = photoInfo[${i}];
    #ifdef LIVE_VIDEO
    if (info.w != 0.0) {
    #endif
    vec4 c = photoView[${i}] * vec4(vWorld, 1.0);
    float z = max(-c.z, 1e-4);
    vec2 ray = vec2(c.x, -c.y) / z;
    vec4 k = photoK[${i}];
    vec2 offset = k.xy * ray;
    vec2 uv = k.zw + offset;
    #ifdef LIVE_VIDEO
      // Inverse image warp: for each ideal ray fetch the raw distorted pixel.
      vec4 lens = radial[${i}];
      float r2 = dot(ray, ray);
      uv += offset * r2 * (lens.x + r2 * lens.y);
      vec2 depthUV = k.zw + offset / lens.w;
      depthUV.y = 1.0 - depthUV.y;
      float d = textureLod(photoDepth[${i}], depthUV, 0.0).r;
      float limit = -perspectiveDepthToViewZ(d, ${f(LIVE_NEAR)}, ${f(LIVE_FAR)});
      if (r2 > lens.z || d >= 1.0 || borderOf(depthUV) <= 0.0) limit = 0.0;
      vec3 rgb = sRGBTransferEOTF(textureLod(photoMap[${i}], uv, 0.0)).rgb;
    #else
      vec2 inner = clamp(uv, 0.0, 1.0);
      vec3 rgb = texture2D(photoMap[${i}], turned(inner, info.z)).rgb;
      float d = textureLod(photoDepth[${i}], inner, 0.0).r;
      float limit = d <= 0.0 ? farZ : d * ${f(1 + OCCLUDED_SHARE)} + ${f(OCCLUDED)};
    #endif
    float border = borderOf(uv);
    float seen = abs(info.w) * step(nearZ, -c.z) * step(-c.z, farZ) * step(z, limit);
    float facing = abs(dot(normalize(mat3(photoView[${i}]) * normal), normalize(c.xyz)));
    float edge = smoothstep(0.0, ${f(EDGE)}, border);
    float detail = k.x * info.x / z * facing * info.y * edge;
    float w = seen * edge * pow(detail / 256.0, 4.0);
    sum += w * rgb;
    total += w;
    #ifdef LIVE_VIDEO
      alpha = max(alpha, seen * edge);
    }
    #else
      // One going out and one coming in make one whole photo.
      alpha = min(1.0, alpha + (w > 0.0 ? (info.w < 0.0 ? 1.0 : info.w) : 0.0));
    #endif
  }`;

const vertexShader = `
varying vec3 vWorld;
void main() {
  vec3 transformed = vec3(position);
  #include <project_vertex>
  vWorld = (modelMatrix * vec4(transformed, 1.0)).xyz;
}`;

const fragmentShader = (count: number) => `
#ifdef LIVE_VIDEO
#include <packing>
uniform vec4 radial[${count}];
const float nearZ = ${f(LIVE_NEAR)}, farZ = ${f(LIVE_FAR)};
#else
const float nearZ = ${f(NEAR)}, farZ = ${f(FAR)};
#endif
uniform sampler2D photoMap[${count}];
uniform sampler2D photoDepth[${count}];
uniform mat4 photoView[${count}];
uniform vec4 photoK[${count}];
uniform vec4 photoInfo[${count}];
uniform vec3 base;
uniform float layerOpacity;
varying vec3 vWorld;
float borderOf(vec2 uv) {
  return min(min(uv.x, 1.0 - uv.x), min(uv.y, 1.0 - uv.y));
}
vec2 turned(vec2 uv, float t) {
  if (t > 2.5) return vec2(uv.y, 1.0 - uv.x);
  if (t > 1.5) return vec2(1.0 - uv.x, 1.0 - uv.y);
  if (t > 0.5) return vec2(1.0 - uv.y, uv.x);
  return uv;
}
void main() {
  vec3 normal = normalize(cross(dFdx(vWorld), dFdy(vWorld)));
  vec3 sum = vec3(0.0);
  float total = 0.0;
  float alpha = 0.0;
  ${Array.from({ length: count }, (_, i) => slot(i)).join("")}
  #ifdef LIVE_VIDEO
  if (total <= 1e-12) discard;
  gl_FragColor = vec4(sum / total, alpha);
  #else
  vec3 shade = base * (0.62 + 0.38 * abs(normal.y));
  // A photo fades in over bare surface as over another photo.
  gl_FragColor = vec4(total > 1e-12 ? mix(shade, sum / total, alpha) : shade, 1.0);
  #endif
  gl_FragColor.a *= layerOpacity;
  #include <colorspace_fragment>
}`;

const photos = fragmentShader(SLOTS);
const videos = fragmentShader(LIVE_SLOTS);

export function projected(cutaway: Cutaway | undefined, color: number, live = false) {
  const count = live ? LIVE_SLOTS : SLOTS;
  const uniforms = {
    radial: { value: Array.from({ length: live ? count : 0 }, () => new T.Vector4()) },
    photoMap: { value: Array.from({ length: count }, () => blank as T.Texture) },
    photoDepth: { value: Array.from({ length: count }, () => noDepth as T.Texture) },
    photoView: { value: Array.from({ length: count }, () => new T.Matrix4()) },
    photoK: { value: Array.from({ length: count }, () => new T.Vector4()) },
    photoInfo: { value: Array.from({ length: count }, () => new T.Vector4()) },
    layerOpacity: { value: 1 },
    base: { value: new T.Color(color) },
  };
  const material = new T.ShaderMaterial({
    uniforms,
    vertexShader,
    fragmentShader: live ? videos : photos,
    defines: live ? { LIVE_VIDEO: 1 } : {},
    transparent: live,
    forceSinglePass: live,
    depthWrite: !live,
    side: T.DoubleSide,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
  });
  cutaway?.apply(material);
  material.customProgramCacheKey = () => (live ? "live-projected" : "real-projected");
  return {
    material,
    uniforms,
    bind(slots: readonly Slot[]) {
      for (let i = 0; i < count; i++) {
        const s = slots[i];
        if (s?.radial) uniforms.radial.value[i]?.copy(s.radial);
        uniforms.photoMap.value[i] = s?.map ?? blank;
        uniforms.photoDepth.value[i] = s?.depth ?? noDepth;
        if (s) uniforms.photoView.value[i]?.copy(s.view);
        uniforms.photoK.value[i]?.set(...(s?.k ?? [1, 1, 0.5, 0.5]));
        uniforms.photoInfo.value[i]?.set(
          s?.pixels ?? 0,
          s?.sharp ?? 0,
          s?.turn ?? 0,
          s ? (s.opacity ?? 1) : 0,
        );
      }
    },
  };
}
