import * as T from "three";
import type { Cutaway } from "../cutaway";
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
}

const blank = new T.DataTexture(new Uint8Array([128, 128, 128, 255]), 1, 1);
blank.needsUpdate = true;
const noDepth = new T.DataTexture(new Float32Array([0]), 1, 1, T.RedFormat, T.FloatType);
noDepth.needsUpdate = true;

const f = (v: number) => v.toFixed(4);
const slot = (i: number) => `
  {
    vec4 c = photoView[${i}] * vec4(vWorld, 1.0);
    float z = max(-c.z, 1e-4);
    vec2 uv = vec2(photoK[${i}].x * c.x / z + photoK[${i}].z, photoK[${i}].w - photoK[${i}].y * c.y / z);
    vec2 inner = clamp(uv, 0.0, 1.0);
    vec4 info = photoInfo[${i}];
    vec3 rgb = texture2D(photoMap[${i}], turned(inner, info.z)).rgb;
    float d = textureLod(photoDepth[${i}], inner, 0.0).r;
    float border = min(min(uv.x, 1.0 - uv.x), min(uv.y, 1.0 - uv.y));
    float seen = step(0.5, info.w) * step(${f(NEAR)}, -c.z) * step(-c.z, ${f(FAR)}) * step(0.0, border)
      * (d <= 0.0 ? 1.0 : step(z, d * ${f(1 + OCCLUDED_SHARE)} + ${f(OCCLUDED)}));
    float facing = abs(dot(normalize(mat3(photoView[${i}]) * normal), normalize(c.xyz)));
    float edge = smoothstep(0.0, ${f(EDGE)}, border);
    float detail = photoK[${i}].x * info.x / z * facing * info.y * edge;
    float w = seen * edge * pow(detail / 256.0, 4.0);
    sum += w * rgb;
    total += w;
  }`;

const vertexShader = `
varying vec3 vWorld;
void main() {
  vec3 transformed = vec3(position);
  #include <project_vertex>
  vWorld = (modelMatrix * vec4(transformed, 1.0)).xyz;
}`;

const fragmentShader = `
uniform sampler2D photoMap[${SLOTS}];
uniform sampler2D photoDepth[${SLOTS}];
uniform mat4 photoView[${SLOTS}];
uniform vec4 photoK[${SLOTS}];
uniform vec4 photoInfo[${SLOTS}];
uniform vec3 base;
varying vec3 vWorld;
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
  ${Array.from({ length: SLOTS }, (_, i) => slot(i)).join("")}
  vec3 shade = base * (0.62 + 0.38 * abs(normal.y));
  gl_FragColor = vec4(total > 1e-12 ? sum / total : shade, 1.0);
  #include <colorspace_fragment>
}`;

export function projected(cutaway: Cutaway | undefined, color: number) {
  const uniforms = {
    photoMap: { value: Array.from({ length: SLOTS }, () => blank as T.Texture) },
    photoDepth: { value: Array.from({ length: SLOTS }, () => noDepth as T.Texture) },
    photoView: { value: Array.from({ length: SLOTS }, () => new T.Matrix4()) },
    photoK: { value: Array.from({ length: SLOTS }, () => new T.Vector4()) },
    photoInfo: { value: Array.from({ length: SLOTS }, () => new T.Vector4()) },
    base: { value: new T.Color(color) },
  };
  const material = new T.ShaderMaterial({
    uniforms,
    vertexShader,
    fragmentShader,
    side: T.DoubleSide,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
  });
  cutaway?.apply(material);
  material.customProgramCacheKey = () => "real-projected";
  return {
    material,
    uniforms,
    bind(slots: readonly Slot[]) {
      for (let i = 0; i < SLOTS; i++) {
        const s = slots[i];
        uniforms.photoMap.value[i] = s?.map ?? blank;
        uniforms.photoDepth.value[i] = s?.depth ?? noDepth;
        if (s) uniforms.photoView.value[i]?.copy(s.view);
        uniforms.photoK.value[i]?.set(...(s?.k ?? [1, 1, 0.5, 0.5]));
        uniforms.photoInfo.value[i]?.set(s?.pixels ?? 0, s?.sharp ?? 0, s?.turn ?? 0, s ? 1 : 0);
      }
    },
  };
}
