/**
 * Golden summer grass: instanced tufts of tapered, curved blades. Densest along row 0, where
 * the cameras come down to the ground, then the swath, then a sparse ring that hands over to
 * the terrain colour. Fewer tufts are made up for with wider ones, so the cover reads the same
 * from the distance each zone is seen from.
 *
 * Tufts are bucketed into 24 m cells, one InstancedMesh each, so the camera culls what it
 * can't see; within a cell they're shuffled, so lowering `count` thins a cell evenly.
 */
import {
  BufferAttribute,
  BufferGeometry,
  Color,
  DoubleSide,
  Euler,
  InstancedMesh,
  Matrix4,
  MeshStandardMaterial,
  Quaternion,
  Vector3,
  type Object3D,
  type WebGLProgramParametersWithUniforms,
} from "three";
import type { Tier } from "./contracts";
import { type Ground, type Slicer } from "./ground";
import { clamp, noise, random, smooth } from "./noise";
import { rowZ } from "./plan";
import { matteFoliage } from "./kit";
import { wind, WIND_GLSL } from "./wind";
import { LAB_GLSL } from "./atmosphere";

const ROW0 = rowZ(0);

/** How much grass stands at a point, 0..1: 1 on row 0, about 0.2 on the swath. */
export function grassDensity(x: number, z: number): number {
  const row =
    (1 - smooth(3.5, 9, Math.abs(z - ROW0))) * (1 - smooth(0, 12, Math.max(-66 - x, x - 36, 0)));
  // An ellipse around the swath, not its rectangle: before the pass the field has no edges.
  const swath = (1 - smooth(0.75, 1.25, Math.hypot(x / 78, (z - 2) / 68))) * 0.12;
  const ring = (1 - smooth(70, 170, Math.hypot(x * 0.85, z - 10))) * 0.03;
  return Math.max(row, swath, ring);
}

/** Cover for darkening the ground under grass, 0..1. */
export const grassCover = (x: number, z: number) => clamp(grassDensity(x, z) * 3.5);

/**
 * Per tier: tufts, blades per tuft, segments per blade, how much wider tufts spread, blade
 * width, and the share of the sparse swath and ring kept (the rest go where cameras get low).
 * Fewer, broader blades on phones still read as a dense field; thin ones read as spikes.
 */
const COUNTS: Record<
  Tier,
  {
    tufts: number;
    blades: number;
    segments: number;
    widen: number;
    blade: number;
    sparse: number;
    droop: number;
  }
> = {
  high: { tufts: 90_000, blades: 8, segments: 3, widen: 1, blade: 1, sparse: 1, droop: 0 },
  mid: { tufts: 32_000, blades: 7, segments: 3, widen: 1.15, blade: 1.6, sparse: 0.6, droop: 0.15 },
  low: { tufts: 14_000, blades: 6, segments: 2, widen: 1.2, blade: 1.8, sparse: 0.4, droop: 0.3 },
};

export const grassCount = (tier: Tier) => COUNTS[tier].tufts;

/** One tuft at scale 1: about 0.6 m tall, blades curving outward from a 9 cm clump. */
function tuftGeometry(
  blades: number,
  segments: number,
  bladeWidth: number,
  droop = 0,
): BufferGeometry {
  const next = random(5);
  const perBlade = segments * 2 + 1;
  const positions = new Float32Array(blades * perBlade * 3);
  const normals = new Float32Array(blades * perBlade * 3);
  const heights = new Float32Array(blades * perBlade);
  const index: number[] = [];
  const out = new Vector3();
  const side = new Vector3();
  const normal = new Vector3();
  let v = 0;
  for (let b = 0; b < blades; b++) {
    const yaw = (b / blades) * Math.PI * 2 + next() * 0.9;
    const dir = new Vector3(Math.cos(yaw), 0, Math.sin(yaw));
    const r = 0.015 + next() * 0.075;
    const base = dir.clone().multiplyScalar(r);
    const height = 0.36 + next() * 0.42;
    const lean = 0.12 + next() * 0.4 + r * 2 + droop * 0.5;
    const curl = 0.15 + next() * 0.45 + droop;
    const width = (0.008 + next() * 0.008) * bladeWidth;
    side.set(-dir.z, 0, dir.x);
    const first = v;
    for (let s = 0; s <= segments; s++) {
      const t = s / segments;
      const tip = s === segments;
      const reach = height * (Math.sin(lean) * t + curl * t * t);
      const rise = height * Math.cos(lean) * t * (1 - 0.18 * curl * t);
      out.copy(base).addScaledVector(dir, reach);
      out.y = rise;
      // Faces outward and up: rounded, so a tuft shades like a soft clump, not cards.
      const tilt = Math.sin(lean) + 2 * curl * t;
      normal
        .copy(dir)
        .multiplyScalar(0.55)
        .add(new Vector3(0, 1 + tilt * 0.3, 0))
        .normalize();
      const w = tip ? 0 : width * (1 - t) ** 0.7;
      for (const sign of tip ? [0] : [-1, 1]) {
        positions[v * 3] = out.x + side.x * w * sign;
        positions[v * 3 + 1] = out.y;
        positions[v * 3 + 2] = out.z + side.z * w * sign;
        normals[v * 3] = normal.x;
        normals[v * 3 + 1] = normal.y;
        normals[v * 3 + 2] = normal.z;
        heights[v] = t;
        v++;
      }
    }
    for (let s = 0; s < segments; s++) {
      const a = first + s * 2;
      if (s === segments - 1) index.push(a, a + 1, a + 2);
      else index.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(positions, 3));
  geometry.setAttribute("normal", new BufferAttribute(normals, 3));
  geometry.setAttribute("aH", new BufferAttribute(heights, 1));
  geometry.setIndex(index);
  geometry.computeBoundingSphere();
  return geometry;
}

/**
 * Camera distances (m) over which grass hands over to the terrain: blades shorten to nothing
 * and their colour turns into the ground's, so from the air the swath shows no edge.
 */
const FADE: Record<Tier, [number, number]> = { high: [130, 235], mid: [110, 200], low: [90, 170] };

function grassMaterial(tier: Tier): MeshStandardMaterial {
  const material = new MeshStandardMaterial({
    name: "lab-grass",
    roughness: 0.9,
    envMapIntensity: 0.6,
    metalness: 0,
    side: DoubleSide,
  });
  material.onBeforeCompile = (shader: WebGLProgramParametersWithUniforms) => {
    shader.uniforms.uTime = wind.uTime;
    shader.uniforms.uLabFade = { value: FADE[tier] };
    shader.vertexShader = shader.vertexShader
      .replace(
        "#include <common>",
        `#include <common>
        ${WIND_GLSL}
        uniform vec2 uLabFade;
        attribute float aH;
        varying float vLabH;
        varying float vLabSparse;
        varying float vLabFar;
        varying vec3 vLabWorld;`,
      )
      .replace(
        "#include <begin_vertex>",
        `#include <begin_vertex>
        vec3 labRoot = instanceMatrix[3].xyz;
        // Hand over to the terrain with distance: the blade sinks into its root.
        float labDist = distance((modelMatrix * vec4(labRoot, 1.0)).xyz, cameraPosition);
        float labKeep = 1.0 - smoothstep(uLabFade.x, uLabFade.y, labDist);
        vLabFar = smoothstep(uLabFade.x * 0.35, uLabFade.x, labDist);
        transformed *= labKeep;
        float labHeight = transformed.y * length(instanceMatrix[1].xyz);
        vec2 labW = labWind(labRoot.xz);
        float labBend = aH * labHeight;
        vec3 labOffset = vec3(labW.x, -0.5 * dot(labW, labW), labW.y) * labBend;
        vLabH = aH;
        vLabSparse = smoothstep(1.3, 3.0, length(instanceMatrix[0].xyz));`,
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
    shader.fragmentShader = matteFoliage(shader.fragmentShader, 0.5)
      .replace(
        "#include <common>",
        `#include <common>
        ${LAB_GLSL}
        varying float vLabH;
        varying float vLabSparse;
        varying float vLabFar;
        varying vec3 vLabWorld;`,
      )
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>
        // Dark at the root (contact shadow in the tuft), bleached at the tips. Sparse, widened
        // tufts get less of it, so they melt into the ground instead of reading as stars.
        diffuseColor.rgb *= mix(mix(0.3, 0.72, vLabSparse), 1.08, smoothstep(0.0, 0.8, vLabH));
        diffuseColor.rgb = mix(diffuseColor.rgb, diffuseColor.rgb * vec3(1.1, 1.06, 0.9) + vec3(0.03, 0.025, 0.01), smoothstep(0.75, 1.0, vLabH) * 0.35);
        // Far off, the colour the terrain has there (its vertex colour is the ground's times this).
        diffuseColor.rgb *= mix(vec3(1.0), vec3(0.84, 0.74, 0.56), vLabFar);`,
      )
      .replace(
        "#include <normal_fragment_begin>",
        `#include <normal_fragment_begin>
        // Both faces of a blade take the same rounded normal.
        normal = normalize(vNormal);
        nonPerturbedNormal = normal;`,
      )
      .replace(
        "#include <emissivemap_fragment>",
        `#include <emissivemap_fragment>
        {
          // Light through the blades when looking toward the sun.
          vec3 labView = normalize(vLabWorld - cameraPosition);
          float labBack = pow(max(dot(labView, LAB_SUN_DIR), 0.0), 4.0);
          totalEmissiveRadiance += diffuseColor.rgb * LAB_SUN_COLOR * (labBack * 1.15 + 0.04) * vLabH;
          // Warm bounce from the sunlit field into the shaded side of the blades.
          totalEmissiveRadiance += diffuseColor.rgb * vec3(0.16, 0.11, 0.05) * (1.0 - vLabFar);
        }`,
      );
  };
  return material;
}

export interface Grass {
  object: Object3D;
  meshes: InstancedMesh[];
  /** Draws this fraction of the tier's tufts. */
  setDensity(fraction: number): void;
}

export async function buildGrass(
  tier: Tier,
  ground: Ground,
  parent: Object3D,
  slicer: Slicer,
): Promise<Grass> {
  const { tufts, blades, segments, widen, blade, sparse, droop } = COUNTS[tier];
  const geometry = tuftGeometry(blades, segments, blade, droop);
  const material = grassMaterial(tier);
  const next = random(23);
  const CELL = tier === "high" ? 24 : 36;
  const cells = new Map<number, number[]>();
  const box = { x0: -200, x1: 200, z0: -160, z1: 185 };
  let made = 0;
  let guard = 0;
  while (made < tufts && guard++ < tufts * 60) {
    const x = box.x0 + next() * (box.x1 - box.x0);
    const z = box.z0 + next() * (box.z1 - box.z0);
    const full = grassDensity(x, z);
    // The sparse field keeps `sparse` of its tufts (widened to match); row 0 keeps them all.
    const d = full < 0.5 ? full * sparse : full;
    if (next() > d) continue;
    const key = (Math.floor(x / CELL) + 64) * 1024 + Math.floor(z / CELL) + 64;
    let list = cells.get(key);
    if (!list) cells.set(key, (list = []));
    list.push(x, z, d);
    made++;
    await slicer.tick();
  }

  const color = new Color();
  const matrix = new Matrix4();
  const position = new Vector3();
  const quaternion = new Quaternion();
  const euler = new Euler();
  const scale = new Vector3();
  const meshes: InstancedMesh[] = [];
  for (const list of cells.values()) {
    const count = list.length / 3;
    // Shuffle so any prefix of the cell is an even thinning of it.
    for (let i = count - 1; i > 0; i--) {
      const j = Math.floor(next() * (i + 1));
      for (let c = 0; c < 3; c++) {
        const t = list[i * 3 + c] ?? 0;
        list[i * 3 + c] = list[j * 3 + c] ?? 0;
        list[j * 3 + c] = t;
      }
    }
    const mesh = new InstancedMesh(geometry, material, count);
    for (let i = 0; i < count; i++) {
      const x = list[i * 3] ?? 0;
      const z = list[i * 3 + 1] ?? 0;
      const d = list[i * 3 + 2] ?? 1;
      const thin = Math.min(Math.sqrt(1 / Math.max(d, 0.03)), 5.8);
      const wide = Math.min(thin ** 0.6 * widen, 4.5) * (0.8 + next() * 0.4);
      const tall = thin ** 0.3 * Math.sqrt(widen) * (0.7 + next() * 0.55);
      position.set(x, ground.height(x, z) - 0.03, z);
      euler.set((next() - 0.5) * 0.12, next() * Math.PI * 2, (next() - 0.5) * 0.12);
      quaternion.setFromEuler(euler);
      scale.set(wide, tall, wide);
      matrix.compose(position, quaternion, scale);
      mesh.setMatrixAt(i, matrix);
      ground.color(x, z, color);
      // Colour in patches (a metre or two across) as well as per tuft.
      const patch = noise(x * 0.35 + 3, z * 0.35 - 1) * 0.5 + noise(x * 1.1, z * 1.1 + 7) * 0.25;
      const shade = (0.84 + next() * 0.3) * (1 + patch * 0.32);
      color.multiplyScalar(shade);
      // A few paler, straw-dry tufts break up the field.
      if (next() < 0.14) color.lerp(new Color(0.86, 0.7, 0.4), 0.35);
      mesh.setColorAt(i, color);
      await slicer.tick();
    }
    mesh.computeBoundingSphere();
    mesh.receiveShadow = true;
    mesh.castShadow = false;
    mesh.name = "grass";
    mesh.userData.full = count;
    parent.add(mesh);
    meshes.push(mesh);
    await slicer.step();
  }
  return {
    object: parent,
    meshes,
    setDensity(fraction) {
      for (const mesh of meshes) {
        const full = mesh.userData.full as number;
        mesh.count = Math.max(1, Math.ceil(full * fraction));
      }
    },
  };
}
