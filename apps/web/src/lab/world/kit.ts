/** Small helpers for modelling plants in code: merge parts with per-vertex colour and shaping. */
import {
  BufferAttribute,
  BufferGeometry,
  Color,
  CylinderGeometry,
  Matrix3,
  Matrix4,
  Quaternion,
  Vector3,
  type Camera,
  type WebGLProgramParametersWithUniforms,
  type WebGLRenderer,
} from "three";
import { WIND_GLSL, wind } from "./wind";

/** Shapes one vertex: may move p, bend n, and must set c. */
export type Shade = (p: Vector3, n: Vector3, c: Color) => void;

export class GeometryBuilder {
  private positions: number[] = [];
  private normals: number[] = [];
  private colors: number[] = [];
  private extra: number[] = [];
  private aux: number[] = [];
  private hasAux = false;
  private readonly p = new Vector3();
  private readonly n = new Vector3();
  private readonly c = new Color();
  private readonly normalMatrix = new Matrix3();

  /**
   * Adds a part, transformed, with each vertex shaded; `extra` fills the aLeaf attribute and
   * `aux`, if any part sets it, the vec4 aAux attribute (0 for parts that don't).
   */
  add(
    part: BufferGeometry,
    transform: Matrix4,
    shade: Shade,
    extra = 0,
    aux?: readonly [number, number, number, number],
  ): void {
    if (aux) this.hasAux = true;
    const geometry = part.index ? part.toNonIndexed() : part;
    const position = geometry.getAttribute("position");
    const normal = geometry.getAttribute("normal");
    this.normalMatrix.getNormalMatrix(transform);
    for (let i = 0; i < position.count; i++) {
      this.p.fromBufferAttribute(position, i).applyMatrix4(transform);
      this.n.fromBufferAttribute(normal, i).applyMatrix3(this.normalMatrix).normalize();
      shade(this.p, this.n, this.c);
      this.positions.push(this.p.x, this.p.y, this.p.z);
      this.normals.push(this.n.x, this.n.y, this.n.z);
      this.colors.push(this.c.r, this.c.g, this.c.b);
      this.extra.push(extra);
      this.aux.push(...(aux ?? [0, 0, 0, 0]));
    }
    if (geometry !== part) geometry.dispose();
    part.dispose();
  }

  build(): BufferGeometry {
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(new Float32Array(this.positions), 3));
    geometry.setAttribute("normal", new BufferAttribute(new Float32Array(this.normals), 3));
    geometry.setAttribute("color", new BufferAttribute(new Float32Array(this.colors), 3));
    geometry.setAttribute("aLeaf", new BufferAttribute(new Float32Array(this.extra), 1));
    if (this.hasAux) {
      geometry.setAttribute("aAux", new BufferAttribute(new Float32Array(this.aux), 4));
    }
    geometry.computeBoundingSphere();
    geometry.computeBoundingBox();
    return geometry;
  }
}

const UP = new Vector3(0, 1, 0);

/** World size of one pixel at 1 m from the camera (perspective), for every material that keeps thin things at least a pixel wide. */
export const labPixel = { value: 0.001 };

/** Keeps `labPixel` in step with the camera and canvas being drawn (call from onBeforeRender). */
export function trackPixel(renderer: WebGLRenderer, camera: Camera): void {
  // Only perspective views (the shadow pass's orthographic camera has p = 2 / height).
  if (camera.projectionMatrix.elements[15] !== 0) return;
  const p = camera.projectionMatrix.elements[5] ?? 1;
  labPixel.value = 2 / (p * Math.max(renderer.domElement.height, 1));
}

/** A tapered open tube from a to b, as a part and the transform that places it. */
export function limb(
  a: Vector3,
  b: Vector3,
  ra: number,
  rb: number,
  radial: number,
): [CylinderGeometry, Matrix4] {
  const dir = b.clone().sub(a);
  const length = dir.length();
  const geometry = new CylinderGeometry(rb, ra, length, radial, 1, true);
  geometry.translate(0, length / 2, 0);
  const q = new Quaternion().setFromUnitVectors(UP, dir.normalize());
  return [geometry, new Matrix4().compose(a, q, new Vector3(1, 1, 1))];
}

/**
 * Vertex sway for instanced plants: `weight` is a GLSL expression in `transformed` (local
 * position) and `aLeaf` giving metres of sway per unit of wind. Shadows and fog follow it.
 */
export function swayShader(shader: WebGLProgramParametersWithUniforms, weight: string): void {
  shader.uniforms.uTime = wind.uTime;
  shader.vertexShader = shader.vertexShader
    .replace(
      "#include <common>",
      `#include <common>
      ${WIND_GLSL}
      attribute float aLeaf;
      varying float vLabLeaf;
      varying vec3 vLabWorld;`,
    )
    .replace(
      "#include <begin_vertex>",
      `#include <begin_vertex>
      vec2 labW = labWind(instanceMatrix[3].xz + vec2(transformed.y * 0.7));
      float labScale = length(instanceMatrix[1].xyz);
      vec3 labOffset = vec3(labW.x, 0.0, labW.y) * (${weight}) * labScale;
      vLabLeaf = aLeaf;`,
    )
    .replace(
      "#include <project_vertex>",
      `vec4 mvPosition = instanceMatrix * vec4(transformed, 1.0);
      mvPosition.xyz += labOffset;
      vLabWorld = mvPosition.xyz;
      mvPosition = modelViewMatrix * mvPosition;
      gl_Position = projectionMatrix * mvPosition;`,
    )
    .replace(
      "#include <worldpos_vertex>",
      `#include <worldpos_vertex>
      #if defined( USE_ENVMAP ) || defined( DISTANCE ) || defined ( USE_SHADOWMAP ) || defined ( USE_TRANSMISSION ) || NUM_SPOT_LIGHT_COORDS > 0
      worldPosition.xyz += labOffset;
      #endif`,
    );
  shader.fragmentShader = matteFoliage(
    shader.fragmentShader.replace(
      "#include <common>",
      `#include <common>
    varying float vLabLeaf;
    varying vec3 vLabWorld;`,
    ),
  );
}

/**
 * Leaves and blades are rough, but Fresnel still turns their grazing faces into mirrors of
 * the bright sky, and a sun behind them into a white sheen on top (oaks looked frosted).
 * Foliage keeps a little of each.
 */
export function matteFoliage(fragmentShader: string, sheen = 0.2): string {
  return fragmentShader.replace(
    "#include <lights_fragment_end>",
    `#include <lights_fragment_end>
    reflectedLight.indirectSpecular *= 0.12;
    reflectedLight.directSpecular *= ${sheen.toFixed(2)};`,
  );
}

/**
 * Ragged leafy outlines: where a foliage blob turns away from the view, world-space noise
 * cuts holes, so crowns read as clumps of leaves instead of polygons. Needs swayShader's
 * vLabLeaf and vLabWorld; `scale` is clumps per metre.
 */
export function leafyEdges(fragmentShader: string, scale: number, amount: number): string {
  return fragmentShader.replace(
    "#include <clipping_planes_fragment>",
    `#include <clipping_planes_fragment>
    if (vLabLeaf > 0.5) {
      float labFacing = abs(dot(normalize(vNormal), normalize(vViewPosition)));
      float labHole = labNoise(vLabWorld * ${scale.toFixed(2)}) * 0.65 + labNoise(vLabWorld * ${(scale * 2.7).toFixed(2)}) * 0.35;
      if (labHole < (1.0 - labFacing) * ${amount.toFixed(2)} - 0.12) discard;
    }`,
  );
}

/**
 * A soft dark disc for contact shadows: rings of vertices with alpha falling from `core` at the
 * centre to 0 at the rim. Radius 1, flat on y = 0, vertex colours RGBA.
 */
export function contactDisc(rings: number, segments: number, core: number): BufferGeometry {
  const positions: number[] = [0, 0, 0];
  const colors: number[] = [0, 0, 0, core];
  const index: number[] = [];
  for (let r = 1; r <= rings; r++) {
    const t = r / rings;
    const alpha = core * (1 - t * t) ** 2;
    for (let s = 0; s < segments; s++) {
      const a = (s / segments) * Math.PI * 2;
      positions.push(Math.cos(a) * t, 0, Math.sin(a) * t);
      colors.push(0, 0, 0, alpha);
    }
  }
  for (let s = 0; s < segments; s++) index.push(0, 1 + ((s + 1) % segments), 1 + s);
  for (let r = 1; r < rings; r++) {
    const inner = 1 + (r - 1) * segments;
    const outer = 1 + r * segments;
    for (let s = 0; s < segments; s++) {
      const s1 = (s + 1) % segments;
      index.push(inner + s, inner + s1, outer + s, inner + s1, outer + s1, outer + s);
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(new Float32Array(positions), 3));
  geometry.setAttribute("color", new BufferAttribute(new Float32Array(colors), 4));
  geometry.setIndex(index);
  return geometry;
}
