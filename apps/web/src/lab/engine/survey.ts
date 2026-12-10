/**
 * The mapped overlay: fine contour lines and a survey grid draped on the swath, revealed row by
 * row behind the rover as the pass runs. Thin warm-white lines only; the pins carry the pink.
 */
import { BufferAttribute, BufferGeometry, Mesh, ShaderMaterial, Vector3, Vector4 } from "three";
import { SWATH } from "../world/terrain";

export interface Survey {
  mesh: Mesh;
  /**
   * Opacity 0..1; the reveal front (ground downhill of this z, larger z, is mapped); and the
   * disc it is drawn within, around (x, z) out to `radius` metres.
   */
  set(opacity: number, revealZ: number, x: number, z: number, radius: number): void;
}

const vertex = /* glsl */ `
  attribute float aHeight;
  varying vec3 vWorld;
  varying float vHeight;
  void main() {
    vec4 world = modelMatrix * vec4(position, 1.0);
    vWorld = world.xyz;
    vHeight = aHeight;
    vec4 clip = projectionMatrix * viewMatrix * world;
    // Pulled a little toward the camera in depth so grass tops do not slice the lines.
    clip.z -= 0.0015 * clip.w;
    gl_Position = clip;
  }
`;

const fragment = /* glsl */ `
  uniform float uOpacity;
  uniform float uReveal;
  uniform vec3 uInk;
  uniform vec3 uCenter;
  uniform vec4 uBounds;
  varying vec3 vWorld;
  varying float vHeight;

  // Antialiased lines one to two pixels wide, faded out where they would crowd closer than a
  // few pixels apart (grazing angles, far away), so the drape never turns into a solid sheet.
  float lines(float v, float width) {
    float w = max(fwidth(v), 1e-4);
    float d = abs(fract(v - 0.5) - 0.5) / w;
    return (1.0 - smoothstep(0.0, width, d)) * (1.0 - smoothstep(0.12, 0.3, w));
  }

  void main() {
    // The contours are the map: fine lines every metre of height, every fifth heavier. The
    // 10 m survey grid is only a whisper under them.
    float minor = lines(vHeight, 0.6) * 0.4;
    float major = lines(vHeight / 5.0, 1.05) * 0.85;
    float grid = max(lines(vWorld.x / 10.0, 0.5), lines(vWorld.z / 10.0, 0.5)) * 0.06;
    float ink = max(max(minor, major), grid);
    // Feathered edge: a drape, not a slab.
    float inside = min(min(vWorld.x - uBounds.x, uBounds.y - vWorld.x),
                       min(vWorld.z - uBounds.z, uBounds.w - vWorld.z));
    float edge = smoothstep(0.0, 6.0, inside);
    // Mapped: the rows already swept, drawn outward from the rover (uCenter.xy, radius .z).
    float around = 1.0 - smoothstep(uCenter.z - 8.0, uCenter.z, distance(vWorld.xz, uCenter.xy));
    float revealed = smoothstep(uReveal - 1.5, uReveal + 0.5, vWorld.z) * around;
    // The leading edge: a soft bright line where the map is being drawn.
    float front = exp(-pow((vWorld.z - uReveal) / 0.9, 2.0)) * (1.0 - step(uBounds.z + 0.5, uReveal)) * around;
    float a = (ink * revealed * 0.8 + front * 0.35) * edge * uOpacity;
    if (a < 0.004) discard;
    gl_FragColor = vec4(uInk * a, a);
    #include <colorspace_fragment>
  }
`;

/** `ink`: the line colour (linear RGB, 0..1), the scenario's map style. */
export function buildSurvey(
  height: (x: number, z: number) => number,
  ink: readonly [number, number, number] = [1, 0.96, 0.88],
): Survey {
  const pad = 2;
  const x0 = SWATH.x0 - pad;
  const x1 = SWATH.x1 + pad;
  const z0 = SWATH.z0 - pad;
  const z1 = SWATH.z1 + pad;
  const step = 1;
  const nx = Math.round((x1 - x0) / step) + 1;
  const nz = Math.round((z1 - z0) / step) + 1;
  const positions = new Float32Array(nx * nz * 3);
  const heights = new Float32Array(nx * nz);
  for (let j = 0; j < nz; j++) {
    for (let i = 0; i < nx; i++) {
      const x = x0 + i * step;
      const z = z0 + j * step;
      const y = height(x, z);
      const k = j * nx + i;
      positions.set([x, y + 0.5, z], k * 3);
      heights[k] = y;
    }
  }
  const index = new Uint32Array((nx - 1) * (nz - 1) * 6);
  let p = 0;
  for (let j = 0; j < nz - 1; j++) {
    for (let i = 0; i < nx - 1; i++) {
      const a = j * nx + i;
      index.set([a, a + nx, a + 1, a + 1, a + nx, a + nx + 1], p);
      p += 6;
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(positions, 3));
  geometry.setAttribute("aHeight", new BufferAttribute(heights, 1));
  geometry.setIndex(new BufferAttribute(index, 1));
  geometry.computeBoundingSphere();

  const uniforms = {
    uOpacity: { value: 0 },
    uReveal: { value: SWATH.z1 + 4 },
    uCenter: { value: new Vector3(0, 0, 0) },
  };
  const material = new ShaderMaterial({
    uniforms: {
      uOpacity: uniforms.uOpacity,
      uReveal: uniforms.uReveal,
      uCenter: uniforms.uCenter,
      uBounds: { value: new Vector4(SWATH.x0, SWATH.x1, SWATH.z0, SWATH.z1) },
      uInk: { value: new Vector3(...ink) },
    },
    vertexShader: vertex,
    fragmentShader: fragment,
    transparent: true,
    depthWrite: false,
    premultipliedAlpha: true,
  });
  const mesh = new Mesh(geometry, material);
  mesh.name = "survey";
  mesh.renderOrder = 5;
  mesh.visible = false;
  return {
    mesh,
    set(opacity, revealZ, x, z, radius) {
      uniforms.uOpacity.value = opacity;
      uniforms.uReveal.value = revealZ;
      uniforms.uCenter.value.set(x, z, radius);
      mesh.visible = opacity > 0.002;
    },
  };
}
