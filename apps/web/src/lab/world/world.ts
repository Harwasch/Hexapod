/**
 * The hillside: terrain, grass, oaks and broom, built into a stage in time slices (no task
 * longer than about 10 ms on a desktop; phones are slower, but every step yields).
 */
import { Group, Vector3, type Mesh } from "three";
import { buildBroom, type LabBroom } from "./broom";
import type { Stage, Tier, World } from "./contracts";
import { Ground, Slicer } from "./ground";
import { buildGrass, grassCover, type Grass } from "./grass";
import { buildOaks, placeOaks, type OakSite } from "./oaks";
import type { Plan } from "./plan";
import type { LabStage } from "./stage";
import { wind } from "./wind";

/**
 * What the world offers beyond the contract. Call update(clock) every frame (it also picks the
 * broom's level of detail from the stage camera).
 */
export interface LabWorld extends World {
  broom: LabBroom;
  object: Group;
  terrain: Mesh;
  grass: Grass;
  oaks: readonly OakSite[];
  /** Height of the rendered ground (use it to sit things on the terrain mesh). */
  groundHeight(x: number, z: number): number;
  dispose(): void;
}

const SEGMENTS: Record<Tier, number> = { high: 512, mid: 320, low: 192 };

const isLabStage = (stage: Stage): stage is LabStage => "onQuality" in stage;

export async function buildWorld(stage: Stage, plan: Plan): Promise<LabWorld> {
  const { tier, scene, renderer, camera } = stage;
  const slicer = new Slicer(10);
  const object = new Group();
  object.name = "world";

  const ground = new Ground(SEGMENTS[tier]);
  await ground.fill(slicer);
  const oaks = placeOaks(tier, ground);
  await ground.bakeOcclusion(oaks, slicer);
  const terrain = await ground.build(grassCover, slicer);
  object.add(terrain);

  const grassGroup = new Group();
  grassGroup.name = "grass";
  object.add(grassGroup);
  const grass = await buildGrass(tier, ground, grassGroup, slicer);

  object.add(await buildOaks(tier, oaks, ground, slicer));
  const broom = await buildBroom(tier, plan, ground, slicer);
  object.add(broom.object);
  scene.add(object);

  if (isLabStage(stage)) {
    grass.setDensity(stage.density());
    stage.onQuality((density) => {
      grass.setDensity(density);
      stage.requestRender();
    });
  }
  // Compile every program now, not on the first frame: in parallel where the driver can
  // (compileAsync warns where it can't, so it only runs there).
  await slicer.now();
  if (renderer.extensions.has("KHR_parallel_shader_compile")) {
    await renderer.compileAsync(scene, camera);
  } else {
    renderer.compile(scene, camera);
  }
  stage.requestRender();

  const eye = new Vector3();
  return {
    broom,
    object,
    terrain,
    grass,
    oaks,
    groundHeight: (x, z) => ground.height(x, z),
    update(clock) {
      wind.uTime.value = clock;
      broom.lod(camera.getWorldPosition(eye));
    },
    dispose() {
      scene.remove(object);
      object.traverse((o) => {
        const mesh = o as Partial<Mesh>;
        mesh.geometry?.dispose();
        const material = mesh.material;
        if (Array.isArray(material)) material.forEach((m) => m.dispose());
        else material?.dispose();
      });
    },
  };
}
