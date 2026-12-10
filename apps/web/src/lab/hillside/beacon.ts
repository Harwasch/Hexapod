/**
 * The rover's status light seen from the air: one pink point at the mast head, a fixed few
 * pixels across at any distance, so the eye can follow the rover down the descent. It is
 * the same pink as the pins: the light that marks the work.
 */
import { BufferAttribute, BufferGeometry, Points, ShaderMaterial, Vector3 } from "three";

export interface Beacon {
  object: Points;
  /** Strength 0..1 and the ambient clock (its slow pulse stops when paused). */
  set(strength: number, clock: number): void;
}

const vertex = /* glsl */ `
  uniform float uPx;
  void main() {
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
    gl_PointSize = uPx;
  }
`;

const fragment = /* glsl */ `
  uniform float uAlpha;
  uniform vec3 uColor;
  void main() {
    vec2 p = gl_PointCoord * 2.0 - 1.0;
    float r2 = dot(p, p);
    if (r2 > 1.0) discard;
    float core = exp(-r2 * 30.0);
    float halo = exp(-r2 * 3.2) * (1.0 - r2);
    vec3 c = uColor * (core * 1.6 + halo * 0.9) + vec3(1.0, 0.92, 0.9) * core * 0.9;
    float a = clamp(core + halo * 0.5, 0.0, 1.0) * uAlpha;
    gl_FragColor = vec4(c * uAlpha, a);
    #include <colorspace_fragment>
  }
`;

/** `at`: the mast head in the rover's frame. */
export function buildBeacon(at: { x: number; y: number; z: number }): Beacon {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(new Float32Array([at.x, at.y, at.z]), 3));
  const uniforms = {
    uPx: { value: 22 },
    uAlpha: { value: 0 },
    uColor: { value: new Vector3(1, 0.3, 0.42) },
  };
  const material = new ShaderMaterial({
    uniforms,
    vertexShader: vertex,
    fragmentShader: fragment,
    transparent: true,
    depthWrite: false,
    // Seen through the row-0 oak in front of the rover's start: a light through leaves.
    depthTest: false,
    premultipliedAlpha: true,
  });
  const object = new Points(geometry, material);
  object.name = "rover-beacon";
  object.frustumCulled = false;
  object.renderOrder = 11;
  object.visible = false;
  object.onBeforeRender = (renderer) => {
    // About 22 CSS pixels of glow around a 4 px core, whatever the pixel ratio.
    uniforms.uPx.value = 22 * renderer.getPixelRatio();
  };
  return {
    object,
    set(strength, clock) {
      const pulse = 0.82 + 0.18 * Math.sin(clock * 2.6);
      uniforms.uAlpha.value = strength * pulse;
      object.visible = strength > 0.004;
    },
  };
}
